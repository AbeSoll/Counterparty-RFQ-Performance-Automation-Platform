"""Phase 5: Live comparison and financial ranking tests for flexible RFQs."""
from decimal import Decimal
import json
from pathlib import Path
import sys
import unittest

if str(Path(__file__).parent) not in sys.path:
    sys.path.insert(0, str(Path(__file__).parent))

from flexible_rfq_helpers import flexible_example
from rfq_platform.application.flexible_comparison import (
    calculate_flexible_summary,
    compare_structure,
    format_delta,
)
from rfq_platform.domain.structures import DeliveryPeriod, PutSpreadStructure


class TestFlexibleComparison(unittest.TestCase):
    def setUp(self):
        self.session, self.responses = flexible_example()
        # Ensure schema 2 session
        self.session["structure_schema_version"] = 2
        self.period = DeliveryPeriod.from_dict(self.session["delivery_periods"][0])
        self.structure = PutSpreadStructure.from_dict(self.session["requested_structures"][0])

    def test_format_delta_positive_negative_zero_none(self):
        self.assertIsNone(format_delta(None))
        self.assertEqual(format_delta(Decimal("0")), "+0.00")
        self.assertEqual(format_delta(Decimal("0.00")), "+0.00")
        self.assertEqual(format_delta(Decimal("0.15")), "+0.15")
        self.assertEqual(format_delta(Decimal("-0.25")), "-0.25")

    def test_single_structure_ranking_lowest_net_wins(self):
        # 3 CPs: CITI (1.75), ANZ (1.70), SCBB (1.80)
        quotes_by_cp = {
            "CITI": {
                "first_quoted_at": "2026-09-23T17:05:00+08:00",
                "response_coverage": "complete",
                "quotes": [{
                    "structure_id": self.structure.structure_id,
                    "net_premium": "1.75",
                    "buy_leg_premium": "2.70",
                    "sell_leg_premium": "0.95",
                    "swap_ref": "87.16",
                    "quoted_at": "2026-09-23T17:05:00+08:00",
                    "net_basis": "cp_supplied",
                }],
            },
            "ANZ": {
                "first_quoted_at": "2026-09-23T17:08:00+08:00",
                "response_coverage": "complete",
                "quotes": [{
                    "structure_id": self.structure.structure_id,
                    "net_premium": "1.70",
                    "buy_leg_premium": None,
                    "sell_leg_premium": None,
                    "swap_ref": "86.80",
                    "quoted_at": "2026-09-23T17:08:00+08:00",
                    "net_basis": "cp_supplied",
                }],
            },
            "SCBB": {
                "first_quoted_at": "2026-09-23T17:10:00+08:00",
                "response_coverage": "complete",
                "quotes": [{
                    "structure_id": self.structure.structure_id,
                    "net_premium": "1.80",
                    "buy_leg_premium": None,
                    "sell_leg_premium": None,
                    "swap_ref": "87.12",
                    "quoted_at": "2026-09-23T17:10:00+08:00",
                    "net_basis": "cp_supplied",
                }],
            },
        }

        bm = {
            "structure_id": self.structure.structure_id,
            "net_premium": "1.72",
            "swap_ref": "87.00",
            "valuation_at": "2026-09-23T16:30:00+08:00",
        }

        res = compare_structure(self.structure, self.period, quotes_by_cp, bm)

        self.assertEqual(res["quoted_count"], 3)
        self.assertEqual(res["best_cp"], "ANZ")
        self.assertEqual(res["best_net"], "1.7")
        self.assertEqual(res["best_delta_vs_bbg"], "-0.02")  # 1.70 - 1.72 = -0.02 (better than benchmark)
        self.assertTrue(res["is_competitive"])

        lb = res["leaderboard"]
        self.assertEqual(len(lb), 3)

        # Rank 1: ANZ
        self.assertEqual(lb[0]["rank"], 1)
        self.assertEqual(lb[0]["cp_name"], "ANZ")
        self.assertEqual(lb[0]["effective_net"], "1.7")
        self.assertEqual(lb[0]["delta_vs_best"], "+0.00")
        self.assertEqual(lb[0]["delta_vs_bbg"], "-0.02")
        self.assertTrue(lb[0]["is_best"])

        # Rank 2: CITI
        self.assertEqual(lb[1]["rank"], 2)
        self.assertEqual(lb[1]["cp_name"], "CITI")
        self.assertEqual(lb[1]["effective_net"], "1.75")
        self.assertEqual(lb[1]["delta_vs_best"], "+0.05")
        self.assertEqual(lb[1]["delta_vs_bbg"], "+0.03")  # 1.75 - 1.72 = +0.03
        self.assertFalse(lb[1]["is_best"])

        # Rank 3: SCBB
        self.assertEqual(lb[2]["rank"], 3)
        self.assertEqual(lb[2]["cp_name"], "SCBB")
        self.assertEqual(lb[2]["effective_net"], "1.8")
        self.assertEqual(lb[2]["delta_vs_best"], "+0.1")
        self.assertEqual(lb[2]["delta_vs_bbg"], "+0.08")  # 1.80 - 1.72 = +0.08

    def test_missing_bbg_benchmark_leaves_delta_null(self):
        quotes_by_cp = {
            "CITI": {
                "quotes": [{
                    "structure_id": self.structure.structure_id,
                    "net_premium": "1.75",
                }]
            }
        }
        res = compare_structure(self.structure, self.period, quotes_by_cp, benchmark=None)
        self.assertFalse(res["bbg_benchmark"]["available"])
        self.assertIsNone(res["best_delta_vs_bbg"])
        self.assertIsNone(res["leaderboard"][0]["delta_vs_bbg"])

    def test_single_cp_quote_is_not_false_competitive_win(self):
        quotes_by_cp = {
            "CITI": {
                "quotes": [{
                    "structure_id": self.structure.structure_id,
                    "net_premium": "1.75",
                }]
            }
        }
        res = compare_structure(self.structure, self.period, quotes_by_cp, benchmark=None)
        self.assertFalse(res["is_competitive"])
        self.assertEqual(res["quoted_count"], 1)
        self.assertTrue(res["leaderboard"][0]["is_sole_quote"])
        self.assertFalse(res["leaderboard"][0]["is_best"])

    def test_derived_net_quotes_participate_in_comparison(self):
        # MLI quotes legs only, net is derived
        quotes_by_cp = {
            "MLI": {
                "quotes": [{
                    "structure_id": self.structure.structure_id,
                    "net_premium": None,
                    "calculated_net": "1.76",
                    "net_basis": "derived_from_legs",
                    "buy_leg_premium": "2.74",
                    "sell_leg_premium": "0.98",
                }]
            }
        }
        res = compare_structure(self.structure, self.period, quotes_by_cp, benchmark=None)
        self.assertEqual(res["quoted_count"], 1)
        lb_item = res["leaderboard"][0]
        self.assertEqual(lb_item["effective_net"], "1.76")
        self.assertIsNone(lb_item["quoted_net"])
        self.assertEqual(lb_item["calculated_net"], "1.76")
        self.assertEqual(lb_item["net_basis"], "derived_from_legs")
        self.assertEqual(lb_item["buy_leg_premium"], "2.74")
        self.assertEqual(lb_item["sell_leg_premium"], "0.98")

    def test_calculate_flexible_summary_full_session(self):
        # 16 structures session with 2 CPs
        sids = [s["structure_id"] for s in self.session["requested_structures"]]
        approved_cps = {
            "CITI": {
                "first_quoted_at": "2026-09-23T17:01:00+08:00",
                "response_coverage": "complete",
                "quotes": [{"structure_id": sid, "net_premium": "2.00", "quoted_at": "2026-09-23T17:01:00+08:00"} for sid in sids],
            },
            "ANZ": {
                "first_quoted_at": "2026-09-23T17:05:00+08:00",
                "response_coverage": "partial",
                "quotes": [{"structure_id": sids[0], "net_premium": "1.90", "quoted_at": "2026-09-23T17:05:00+08:00"}],
            }
        }
        self.session["benchmarks"] = [
            {"structure_id": sids[0], "net_premium": "1.95", "valuation_at": "2026-09-23T16:30:00+08:00"}
        ]

        summary = calculate_flexible_summary(self.session, approved_cps)
        self.assertEqual(summary["status"], "ready")
        self.assertEqual(summary["structures_count"], 16)
        self.assertEqual(summary["quoted_structures_count"], 16)
        self.assertEqual(summary["benchmarked_structures_count"], 1)
        self.assertEqual(summary["total_quotes_count"], 17)
        self.assertEqual(len(summary["structures"]), 16)

        # Structure 0: ANZ has 1.90, CITI has 2.00, BBG has 1.95
        s0 = summary["structures"][0]
        self.assertEqual(s0["best_cp"], "ANZ")
        self.assertEqual(s0["best_net"], "1.9")
        self.assertEqual(s0["best_delta_vs_bbg"], "-0.05")

        # Structure 1: Only CITI has 2.00, BBG is missing
        s1 = summary["structures"][1]
        self.assertEqual(s1["best_cp"], "CITI")
        self.assertEqual(s1["quoted_count"], 1)
        self.assertFalse(s1["is_competitive"])
        self.assertIsNone(s1["best_delta_vs_bbg"])

    def test_calculate_flexible_summary_with_list_input(self):
        sids = [s["structure_id"] for s in self.session["requested_structures"]]
        approved_list = [
            {
                "cp_name": "CITI",
                "first_quoted_at": "2026-09-23T17:01:00+08:00",
                "response_coverage": "complete",
                "quotes": [{"structure_id": sid, "net_premium": "2.00"} for sid in sids],
            },
            {
                "cp_name": "ANZ",
                "first_quoted_at": "2026-09-23T17:05:00+08:00",
                "response_coverage": "partial",
                "quotes": [{"structure_id": sids[0], "net_premium": "1.90"}],
            }
        ]
        summary = calculate_flexible_summary(self.session, approved_list)
        self.assertEqual(summary["status"], "ready")
        self.assertEqual(summary["panel_cp_count"], 2)
        self.assertEqual(len(summary["active_cps"]), 2)
        # ANZ won 1 competitive structure
        self.assertEqual(summary["active_cps"][0]["cp_name"], "ANZ")
        self.assertEqual(summary["active_cps"][0]["best_execution_count"], 1)


if __name__ == "__main__":
    unittest.main()
