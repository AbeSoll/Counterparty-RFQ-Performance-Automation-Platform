"""Check Phase 0 reference data, not production parser support.

The source maps are hand-authored cell coordinates for synthetic examples. A
future parser test must pass only raw text and RFQ context to the parser and
compare its output with this corpus; it must never give it these source maps.
No application imports, databases, live quotes or Bloomberg access are needed.
"""
from collections import Counter
from datetime import datetime
from decimal import Decimal
import json
from pathlib import Path
import unittest


FIXTURES = Path(__file__).parent / "fixtures" / "flexible_rfq"


class TestFlexibleRFQFixtureContract(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.corpus = json.loads((FIXTURES / "contract-corpus.json").read_text(encoding="utf-8"))
        request = cls.corpus["request"]
        cls.periods = {row["id"]: row for row in request["periods"]}
        cls.pairs = {row["id"]: row for row in request["strike_pairs"]}
        cls.structures = {row["id"]: row for row in request["structures"]}
        cls.expected = {row["structure_id"]: row for row in cls.corpus["expected_quotes"]}
        cls.layouts = {row["id"]: row for row in cls.corpus["layouts"]}
        cls.variants = {row["id"]: row for row in cls.corpus["variants"]}
        cls.raw = {
            key: (FIXTURES / layout["raw_file"]).read_text(encoding="utf-8")
            for key, layout in cls.layouts.items()
        }

    def variant_text(self, variant_id):
        case = self.variants[variant_id]
        return self.raw[case["base_layout"]].replace(
            case["replace"]["old"], case["replace"]["new"], 1
        )

    def assert_price(self, raw, expected):
        self.assertEqual(Decimal(raw.removeprefix("$")), Decimal(expected))

    def test_examples_are_marked_synthetic_and_unverified_as_clipboard_evidence(self):
        self.assertEqual(self.corpus["provenance"]["kind"], "synthetic")
        self.assertFalse(self.corpus["provenance"]["verbatim_clipboard_verified"])
        self.assertFalse(self.corpus["provenance"]["fo_signoff_recorded"])
        for raw in self.raw.values():
            self.assertTrue(raw.startswith("SYNTHETIC "))

    def test_period_schedules_are_explicit_unique_and_chronological(self):
        self.assertEqual(len(self.periods), len(self.corpus["request"]["periods"]))
        expected_lengths = {"P_Q1": 3, "P_H1": 6, "P_H2": 6, "P_CAL": 12}
        for period_id, period in self.periods.items():
            months = period["delivery_months"]
            self.assertEqual(months, sorted(set(months)))
            self.assertEqual(len(months), expected_lengths[period_id])
            for month in months:
                self.assertEqual(datetime.strptime(month, "%Y-%m").strftime("%Y-%m"), month)
        self.assertEqual(
            self.periods["P_H1"]["delivery_months"] + self.periods["P_H2"]["delivery_months"],
            self.periods["P_CAL"]["delivery_months"],
        )
        self.assertFalse(self.corpus["request"]["execution_recorded"])

    def test_request_and_oracle_have_sixteen_unique_structures(self):
        self.assertEqual(len(self.corpus["request"]["structures"]), 16)
        self.assertEqual(len(self.structures), 16)
        self.assertEqual(len(self.corpus["expected_quotes"]), 16)
        self.assertEqual(set(self.expected), set(self.structures))
        for layout in self.layouts.values():
            self.assertEqual(layout["expected_quote_count"], len(self.expected))
        economic_keys = set()
        for structure in self.structures.values():
            period = self.periods[structure["period_id"]]
            pair = self.pairs[structure["strike_pair_id"]]
            economic_keys.add((tuple(period["delivery_months"]),
                               Decimal(pair["buy_put_strike"]), Decimal(pair["sell_put_strike"])))
        self.assertEqual(len(economic_keys), 16)

    def test_same_width_pairs_remain_three_different_quotes_per_period(self):
        widths = Counter()
        for structure in self.structures.values():
            pair = self.pairs[structure["strike_pair_id"]]
            width = Decimal(pair["buy_put_strike"]) - Decimal(pair["sell_put_strike"])
            self.assertGreater(width, 0)
            widths[(structure["period_id"], width)] += 1
        for period_id in self.periods:
            self.assertEqual(widths[(period_id, Decimal("10"))], 3)
            self.assertEqual(widths[(period_id, Decimal("7"))], 1)

    def test_reference_prices_are_decimal_strings_and_all_legs_reconcile(self):
        for row in self.expected.values():
            for field in ("net_premium", "buy_leg_premium", "sell_leg_premium", "swap_ref"):
                self.assertIsInstance(row[field], str)
                self.assertTrue(Decimal(row[field]).is_finite())
                self.assertGreater(Decimal(row[field]), 0)
            self.assertEqual(Decimal(row["buy_leg_premium"]) - Decimal(row["sell_leg_premium"]),
                             Decimal(row["net_premium"]))

    def test_shared_synthetic_leg_prices_are_consistent_in_each_period(self):
        observed = {}
        for structure_id, row in self.expected.items():
            structure = self.structures[structure_id]
            pair = self.pairs[structure["strike_pair_id"]]
            for direction in ("buy", "sell"):
                key = (structure["period_id"], Decimal(pair[f"{direction}_put_strike"]))
                price = Decimal(row[f"{direction}_leg_premium"])
                self.assertEqual(observed.setdefault(key, price), price)

    def test_tenor_row_matrix_cells_match_the_oracle(self):
        layout = self.layouts["tenor_rows"]
        source = layout["source_map"]
        lines = self.raw[layout["id"]].splitlines()
        header = lines[source["tenor_header_line"] - 1].split("\t")
        for structure_id, quote in self.expected.items():
            structure = self.structures[structure_id]
            pair_id = structure["strike_pair_id"]
            pair = self.pairs[pair_id]
            cells = lines[source["period_lines"][structure["period_id"]] - 1].split("\t")
            self.assertEqual(cells[0], source["period_labels"][structure["period_id"]])
            self.assertEqual(header[source["pair_columns"][pair_id]],
                             f"{pair['buy_put_strike']}p/{pair['sell_put_strike']}p")
            self.assert_price(cells[source["pair_columns"][pair_id]], quote["net_premium"])
            self.assert_price(cells[source["swap_column"]], quote["swap_ref"])
        self.assertEqual(lines[source["time_line"] - 1], source["time"])

    def test_transposed_strike_matrix_cells_match_the_oracle(self):
        layout = self.layouts["strike_rows"]
        source = layout["source_map"]
        lines = self.raw[layout["id"]].splitlines()
        header = lines[source["tenor_header_line"] - 1].split("\t")
        swap = lines[source["swap_line"] - 1].split("\t")
        for structure_id, quote in self.expected.items():
            structure = self.structures[structure_id]
            pair = self.pairs[structure["strike_pair_id"]]
            cells = lines[source["pair_lines"][structure["strike_pair_id"]] - 1].split("\t")
            column = source["period_columns"][structure["period_id"]]
            self.assertEqual(header[column], source["period_labels"][structure["period_id"]])
            self.assertEqual(cells[0], f"{pair['buy_put_strike']}/{pair['sell_put_strike']}")
            self.assert_price(cells[column], quote["net_premium"])
            self.assert_price(swap[column], quote["swap_ref"])
        self.assertEqual(lines[source["time_line"] - 1], source["time"])

    def test_tenor_blocks_have_net_then_sold_leg_then_bought_leg(self):
        layout = self.layouts["tenor_blocks_with_legs"]
        source = layout["source_map"]
        lines = self.raw[layout["id"]].splitlines()
        for structure_id, quote in self.expected.items():
            structure = self.structures[structure_id]
            pair_id = structure["strike_pair_id"]
            block = source["period_blocks"][structure["period_id"]]
            cells = lines[block["first_quote_line"] + source["pair_row_offsets"][pair_id] - 1].split()
            expected = {**self.pairs[pair_id], **quote}
            for field, column in source["columns"].items():
                self.assert_price(cells[column], expected[field])
            self.assertEqual(lines[block["tenor_line"] - 1],
                             f"{block['raw_tenor']} (swap ref {quote['swap_ref']})")
            self.assertEqual(lines[block["time_line"] - 1],
                             f"{block['time']} [ Net Prem Lower Put Higher Put")
        self.assertEqual(source["columns"]["net_premium"], 2)
        self.assertEqual(source["columns"]["buy_leg_premium"], 4)

    def test_per_block_timestamps_and_missing_legs_are_explicit(self):
        blocks = self.layouts["tenor_blocks_with_legs"]["source_map"]["period_blocks"]
        self.assertEqual(len({block["time"] for block in blocks.values()}), 4)
        for block in blocks.values():
            datetime.strptime(block["time"], "%H:%M:%S")
        self.assertFalse(self.layouts["tenor_rows"]["leg_values_present"])
        self.assertFalse(self.layouts["strike_rows"]["leg_values_present"])
        self.assertTrue(self.layouts["tenor_blocks_with_legs"]["leg_values_present"])
        self.assertIsNone(self.corpus["expected_output_rules"]["missing_leg_values"])

    def test_confirmed_net_only_policy_still_requires_human_review(self):
        decision = self.corpus["business_decisions"]["net_only_quotes"]
        self.assertEqual(decision["state"], "confirmed_by_user")
        self.assertTrue(self.corpus["expected_output_rules"]["net_only_eligible_after_review"])
        self.assertEqual(self.corpus["expected_output_rules"]["approval"], "requires_human_review")
        # A policy confirmation is not FO sign-off on these synthetic examples.
        self.assertFalse(self.corpus["provenance"]["fo_signoff_recorded"])

    def test_variant_edits_are_unambiguous_and_reference_existing_structures(self):
        for case in self.variants.values():
            with self.subTest(case=case["id"]):
                raw = self.raw[case["base_layout"]]
                self.assertEqual(raw.count(case["replace"]["old"]), 1)
                self.assertNotEqual(self.variant_text(case["id"]), raw)
                for field in ("affected_structure_ids", "missing_structure_ids"):
                    self.assertLessEqual(set(case["expected"].get(field, [])), set(self.structures))

    def test_mismatch_variant_really_disagrees_by_thirty_cents(self):
        case = self.variants["net_leg_disagreement"]
        fields = case["replace"]["new"].split()
        quoted_net = Decimal(fields[2])
        calculated_net = Decimal(fields[4]) - Decimal(fields[3])
        self.assertEqual(quoted_net, Decimal(case["expected"]["quoted_net"]))
        self.assertEqual(calculated_net, Decimal(case["expected"]["calculated_net"]))
        self.assertEqual(quoted_net - calculated_net, Decimal("0.30"))
        self.assertEqual(case["expected"]["status"], "needs_review")

    def test_partial_variant_contains_twelve_quotes_and_four_missing_ids(self):
        case = self.variants["partial_response"]
        rows = self.variant_text(case["id"]).splitlines()[3:]
        self.assertEqual(sum(len(row.split("\t")) - 2 for row in rows), 12)
        missing = case["expected"]["missing_structure_ids"]
        self.assertEqual(len(missing), 4)
        self.assertEqual({self.structures[key]["period_id"] for key in missing}, {"P_CAL"})
        self.assertEqual(case["expected"]["quote_count"] + len(missing), len(self.structures))

    def test_conflicting_occurrences_are_both_arithmetically_valid(self):
        case = self.variants["duplicate_conflict"]
        rows = [line.split() for line in case["replace"]["new"].splitlines()]
        self.assertEqual(rows[0][:2], rows[1][:2])
        self.assertNotEqual(rows[0][2], rows[1][2])
        for row in rows:
            self.assertEqual(Decimal(row[4]) - Decimal(row[3]), Decimal(row[2]))
        self.assertFalse(case["expected"]["silently_choose_last"])

    def test_extra_pair_has_same_width_but_is_not_requested(self):
        case = self.variants["unrequested_same_width_pair"]
        pair = case["expected"]["outside_pair"]
        self.assertEqual(Decimal(pair["buy_put_strike"]) - Decimal(pair["sell_put_strike"]),
                         Decimal("10"))
        self.assertNotIn((pair["buy_put_strike"], pair["sell_put_strike"]),
                         {(p["buy_put_strike"], p["sell_put_strike"]) for p in self.pairs.values()})


if __name__ == "__main__":
    unittest.main()
