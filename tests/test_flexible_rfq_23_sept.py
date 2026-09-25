"""Validation of real Bloomberg chat CP responses from 23-Sept.md.

Tests:
1. All 12 real CPs parse 16/16 requested structures.
2. Source block timestamps are retained for both CITI and MSCG, without clustering.
3. Leg-only quotes: MLI and NATIXIS provide both leg prices without explicit net premium;
   the system automatically calculates Net = Buy - Sell and allows seamless approval.
4. Cell-formatted quotes (ICBC) extract both net and leg prices.
5. Arithmetic mismatch detection (TOTSA 1-cent discrepancy) is flagged for front-office review.
"""
from decimal import Decimal
import sys
from pathlib import Path
import unittest

if str(Path(__file__).parent) not in sys.path:
    sys.path.insert(0, str(Path(__file__).parent))

from flexible_rfq_helpers import flexible_example
from rfq_platform.application.flexible_quotes import extract_quotes, approve_quotes
from rfq_platform.application.response_corpus import read_response_blocks

SEPT23_PATH = Path(__file__).resolve().parent.parent / "data/rfq-data-collection/23-Sept.md"


def load_23_sept_session():
    session, _ = flexible_example()
    session["date"] = "2026-09-23"
    for p in session["delivery_periods"]:
        p["delivery_months"] = [m.replace("2031", "2027") for m in p["delivery_months"]]
        p["label"] = p["label"].replace("31", "27")

    strikes = [("72", "62"), ("72", "65"), ("79", "69"), ("87", "77")]
    new_structures = []
    for p in session["delivery_periods"]:
        for b, s in strikes:
            new_structures.append({
                "structure_id": f"{p['period_id']}_{b}_{s}",
                "period_id": p["period_id"],
                "buy_put_strike": b,
                "sell_put_strike": s,
            })
    session["requested_structures"] = new_structures
    return session


def load_23_sept_cp_blocks():
    return {row['counterparty_label']: row['text'] for row in read_response_blocks(SEPT23_PATH)}


@unittest.skipUnless(SEPT23_PATH.is_file(), "Optional RFQ corpus absent; use run_isolated_qa.py --response-corpus")
class Test23SeptRealResponses(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.session = load_23_sept_session()
        cls.blocks = load_23_sept_cp_blocks()

    def test_all_12_cps_match_16_requested_structures(self):
        self.assertEqual(len(self.blocks), 12, "Expected 12 CPs in 23-Sept.md")
        for cp_name, raw_text in self.blocks.items():
            with self.subTest(counterparty=cp_name):
                res = extract_quotes(raw_text, self.session)
                matched = [c for c in res["candidates"] if c["mapping_status"] == "matched"]
                self.assertEqual(len(matched), 16, f"{cp_name} failed to match 16 structures")
                self.assertEqual(res["missing_structure_ids"], [], f"{cp_name} has missing structures")
                # Each structure ID is unique among matched candidates
                matched_ids = {c["structure_id"] for c in matched}
                self.assertEqual(len(matched_ids), 16)

    def test_timestamp_disparity_citi_vs_mscg(self):
        # CITI: Timestamps across 4 blocks range from 17:01:07 to 17:19:35 (span ~18 mins > 120s)
        # -> Must retain block-specific timestamps
        citi_res = extract_quotes(self.blocks["CITI"], self.session)
        citi_times = {c["period_label"]: c["quoted_at"] for c in citi_res["candidates"]}
        self.assertIn("17:01:07", citi_times["q1"])
        self.assertIn("17:13:21", citi_times["1H"])
        self.assertIn("17:15:49", citi_times["2H"])
        self.assertIn("17:19:35", citi_times["C27"])
        for c in citi_res["candidates"]:
            self.assertEqual(c["timestamp_basis"], "message_clock_on_rfq_date_MYT_review_required")

        # MSCG's nearby clocks remain source facts, not a clustering policy.
        mscg_res = extract_quotes(self.blocks["MSCG"], self.session)
        for c in mscg_res["candidates"]:
            expected = {'1q27': '17:06:16', '1h27': '17:06:26', '2h27': '17:07:11', 'cal27': '17:07:11'}
            self.assertIn(expected[c['period_label'].lower()], c["quoted_at"])
            self.assertEqual(c["timestamp_basis"], "message_clock_on_rfq_date_MYT_review_required")

    def test_auto_derived_net_for_leg_only_quotes_mli_and_natixis(self):
        # MLI quotes legs only: e.g. "72/62 ... 2.74/0.98"
        mli_res = extract_quotes(self.blocks["MLI"], self.session)
        for c in mli_res["candidates"]:
            v = c["values"]
            self.assertIsNotNone(v["buy_leg_premium"])
            self.assertIsNotNone(v["sell_leg_premium"])
            self.assertIsNone(v["net_premium"])
            expected_net = Decimal(v["buy_leg_premium"]) - Decimal(v["sell_leg_premium"])
            self.assertEqual(Decimal(c["calculated_net"]), expected_net)
            self.assertEqual(c["net_basis"], "derived_from_legs")
            self.assertEqual(c["arithmetic_status"], "derived_only")

        # NATIXIS quotes option chain legs: Buy 72P 2.68, Sell 62P 1.00
        natixis_res = extract_quotes(self.blocks["NATIXIS"], self.session)
        for c in natixis_res["candidates"]:
            v = c["values"]
            self.assertIsNotNone(v["buy_leg_premium"])
            self.assertIsNotNone(v["sell_leg_premium"])
            self.assertIsNone(v["net_premium"])
            expected_net = Decimal(v["buy_leg_premium"]) - Decimal(v["sell_leg_premium"])
            self.assertEqual(Decimal(c["calculated_net"]), expected_net)
            self.assertEqual(c["net_basis"], "derived_from_legs")
            self.assertEqual(c["arithmetic_status"], "derived_only")

        # Verify MLI and NATIXIS approve seamlessly with auto-derived net
        for cp_name in ("MLI", "NATIXIS"):
            with self.subTest(approving=cp_name):
                res = extract_quotes(self.blocks[cp_name], self.session)
                draft = dict(
                    raw_text=self.blocks[cp_name],
                    cp_name=cp_name,
                    rfq_a="17:00:00",
                    received_at="2026-09-23T17:00:00+08:00",
                    parsed_at="2026-09-23T17:05:00+08:00",
                    base_revision_id="rev-0",
                    result=res,
                )
                body = dict(
                    terms_confirmed=True,
                    review_note=f"Approved auto-derived net quotes for {cp_name}",
                    selections=[
                        dict(candidate_id=c["candidate_id"], structure_id=c["structure_id"])
                        for c in res["candidates"]
                    ],
                )
                approved = approve_quotes(draft, body, self.session, None, reviewer="trader1",
                                          reviewed_at="2026-09-23T17:40:00+08:00")
                self.assertEqual(len(approved["quotes"]), 16)
                self.assertEqual(approved["response_coverage"], "complete")
                self.assertTrue(all(q['net_premium'] is None and q['net_basis'] == 'derived_from_legs'
                                    for q in approved['quotes']))

    def test_natixis_and_icbc_preserve_each_period_swap_reference(self):
        expected = {'NATIXIS': {'P_Q1': '87.16', 'P_H1': '85.16', 'P_H2': '79.30', 'P_CAL': '82.23'},
                    'ICBC': {'P_Q1': '87.2', 'P_H1': '85.2', 'P_H2': '79.35', 'P_CAL': '82.28'}}
        period_by_id = {s['structure_id']: s['period_id'] for s in self.session['requested_structures']}
        for cp in expected:
            for q in extract_quotes(self.blocks[cp], self.session)['candidates']:
                with self.subTest(cp=cp, structure=q['structure_id']):
                    self.assertEqual(Decimal(q['values']['swap_ref']), Decimal(expected[cp][period_by_id[q['structure_id']]]))

    def test_icbc_cell_format_extracts_net_and_both_legs(self):
        # ICBC quotes "1.72 (2.65/0.93)" -> Net 1.72, Buy 2.65, Sell 0.93
        icbc_res = extract_quotes(self.blocks["ICBC"], self.session)
        for c in icbc_res["candidates"]:
            v = c["values"]
            self.assertIsNotNone(v["net_premium"])
            self.assertIsNotNone(v["buy_leg_premium"])
            self.assertIsNotNone(v["sell_leg_premium"])
            self.assertEqual(c["arithmetic_status"], "consistent")

    def test_totsa_arithmetic_mismatch_flagged_for_review(self):
        # TOTSA: q1-27 62/72 Net 1.71, low put 0.91, high put 2.63 (2.63 - 0.91 = 1.72 != 1.71)
        totsa_res = extract_quotes(self.blocks["totsa"], self.session)
        mismatched = [c for c in totsa_res["candidates"] if c["arithmetic_status"] == "mismatch"]
        self.assertGreater(len(mismatched), 0, "Expected at least 1 arithmetic mismatch in TOTSA")
        # System flags warning without breaking or guessing
        for c in mismatched:
            self.assertIn("Net and leg prices disagree; resolve before approval", c["warnings"])


if __name__ == "__main__":
    unittest.main()
