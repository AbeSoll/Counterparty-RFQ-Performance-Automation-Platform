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
    flexible_dashboard_metrics,
    compare_structure,
    format_delta,
)
from rfq_platform.domain.structures import DeliveryPeriod, PutSpreadStructure, preset_months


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

    def test_quote_can_be_compared_with_peers_without_a_benchmark(self):
        sid = self.structure.structure_id
        quotes = {'ANZ': {'quotes': [dict(structure_id=sid, net_premium='1.50', benchmark_excluded=True)]},
                  'CITI': {'quotes': [dict(structure_id=sid, net_premium='1.60')]}}
        result = compare_structure(self.structure, self.period, quotes, dict(structure_id=sid, net_premium='1.40'))
        rows = {row['cp_name']: row for row in result['leaderboard']}
        self.assertEqual(len(rows), 2)
        self.assertIsNone(rows['ANZ']['delta_vs_bbg'])
        self.assertEqual(rows['ANZ']['delta_vs_best'], '+0.00')
        self.assertEqual(rows['CITI']['delta_vs_bbg'], '+0.2')
        self.assertIsNone(result['best_delta_vs_bbg'])

    def test_session_average_uses_structure_deltas_and_reports_coverage(self):
        ids = [s['structure_id'] for s in self.session['requested_structures']]
        self.session['benchmarks'] = [dict(structure_id=ids[0], net_premium='1.7'),
                                      dict(structure_id=ids[1], net_premium='5')]
        approved = {'ANZ': {'quotes': [dict(structure_id=ids[0], net_premium='1.83'),
                                      dict(structure_id=ids[1], net_premium='5.2'),
                                      dict(structure_id=ids[2], net_premium='3')]},
                    'CITI': {'quotes': [dict(structure_id=ids[0], net_premium='1.79')]}}
        summary = calculate_flexible_summary(self.session, approved)
        anz = next(c for c in summary['cp_summaries'] if c['cp_name'] == 'ANZ')
        self.assertAlmostEqual(anz['raw_avg_delta_bbg'], .165)  # mean(.13, .20), not mean premiums
        self.assertEqual(anz['bbg_observation_count'], 2)  # missing benchmark is not zero
        self.assertEqual(anz['quote_count'], 3)
        self.assertEqual(anz['requested_quote_count'], 16)
        self.assertAlmostEqual(anz['raw_avg_delta_best'], .04 / 3)

    def test_equal_quotes_share_rank_and_best_count(self):
        sid = self.structure.structure_id
        quotes = {cp: {'quotes': [dict(structure_id=sid, net_premium=net)]}
                  for cp, net in [('ANZ','2'), ('CITI','2'), ('MSCG','2.01')]}
        summary = calculate_flexible_summary(self.session, quotes)
        rows = summary['structures'][0]['leaderboard']
        self.assertEqual([r['rank'] for r in rows], [1,1,3])
        self.assertEqual([r['is_best'] for r in rows], [True,True,False])
        self.assertEqual(summary['best_quotes'][sid]['best_cps'], ['ANZ','CITI'])
        self.assertTrue(summary['best_quotes'][sid]['is_shared_win'])
        daily = flexible_dashboard_metrics(self.session, quotes, {'structure_id': sid})
        self.assertEqual(daily['best_cps'], ['ANZ', 'CITI'])

    def test_leg_calculation_never_relabels_supplied_net_or_invents_legs(self):
        sid = self.structure.structure_id
        rows = compare_structure(self.structure, self.period, {
            'ANZ': {'quotes': [dict(structure_id=sid, buy_leg_premium='0.3', sell_leg_premium='0.2')]},
            'CITI': {'quotes': [dict(structure_id=sid, net_premium='0')]},
            'MSCG': {'quotes': [dict(structure_id=sid, buy_leg_premium='0', sell_leg_premium='0')]},
        })['leaderboard']
        by_cp = {r['cp_name']: r for r in rows}
        self.assertEqual(by_cp['ANZ']['calculated_net'], '0.1')
        self.assertIsNone(by_cp['ANZ']['quoted_net'])
        self.assertEqual(by_cp['CITI']['effective_net'], '0')
        self.assertIsNone(by_cp['CITI']['calculated_net'])
        self.assertIsNone(by_cp['CITI']['buy_leg_premium'])
        self.assertEqual(by_cp['MSCG']['effective_net'], '0')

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

    def test_compare_structure_volume_allocation_and_barrel_calculations(self):
        sid = self.structure.structure_id
        period_with_qty = DeliveryPeriod("p_qty", "Q1'27", preset_months("Q127"), monthly_quantities_bbl=["500000", "500000", "500000"])
        approved = {
            "ANZ": {
                "quotes": [{
                    "structure_id": sid,
                    "net_premium": "2.00",
                    "buy_leg_premium": "2.50",
                    "sell_leg_premium": "0.50",
                    "upper_volume_allocation_pct": "50",
                    "lower_volume_allocation_pct": "50",
                }]
            }
        }
        bm = {
            "structure_id": sid,
            "net_premium": "1.95",
            "upper_volume_allocation_pct": "60",
            "lower_volume_allocation_pct": "40",
            "valuation_at": "2026-09-23T16:30:00+08:00",
        }
        comp = compare_structure(self.structure, period_with_qty, approved, bm)
        self.assertEqual(comp["default_monthly_quantity_bbl"], "500000")

        # Candidate quote verification
        row = comp["leaderboard"][0]
        self.assertEqual(row["upper_volume_allocation_pct"], "50")
        self.assertEqual(row["lower_volume_allocation_pct"], "50")
        self.assertEqual(row["upper_leg_barrels"], "250000")
        self.assertEqual(row["lower_leg_barrels"], "250000")
        self.assertEqual(row["default_monthly_quantity_bbl"], "500000")

        # BBG benchmark verification
        bbg = comp["bbg_benchmark"]
        self.assertEqual(bbg["upper_volume_allocation_pct"], "60")
        self.assertEqual(bbg["lower_volume_allocation_pct"], "40")
        self.assertEqual(bbg["upper_leg_barrels"], "300000")
        self.assertEqual(bbg["lower_leg_barrels"], "200000")
        self.assertEqual(bbg["default_monthly_quantity_bbl"], "500000")

    def test_calculate_flexible_summary_populates_barrels_and_volume_allocations(self):
        # Attach quantities to periods in self.session
        self.session["delivery_periods"][0]["monthly_quantities_bbl"] = ["500000", "500000", "500000"]
        ids = [s["structure_id"] for s in self.session["requested_structures"]]
        approved = {
            "CITI": {
                "quotes": [{
                    "structure_id": ids[0],
                    "net_premium": "2.10",
                    "upper_volume_allocation_pct": "50",
                    "lower_volume_allocation_pct": "50",
                }]
            }
        }
        summary = calculate_flexible_summary(self.session, approved)
        s0 = summary["structures"][0]
        self.assertEqual(s0["default_monthly_quantity_bbl"], "500000")
        self.assertEqual(s0["leaderboard"][0]["upper_leg_barrels"], "250000")
        self.assertEqual(s0["leaderboard"][0]["lower_leg_barrels"], "250000")

    def test_package_scope_includes_five_pillar_ranking_attributes(self):
        ids = [s["structure_id"] for s in self.session["requested_structures"]]
        self.session["benchmarks"] = [
            {"structure_id": ids[0], "net_premium": "1.70", "swap_ref": "85.00"}
        ]
        approved = {
            "ANZ": {"quotes": [{"structure_id": ids[0], "net_premium": "1.75"}], "first_quoted_at": "2026-09-23T17:00:00+08:00"},
            "CITI": {"quotes": [{"structure_id": ids[0], "net_premium": "1.72"}], "first_quoted_at": "2026-09-23T16:55:00+08:00"},
        }
        res = flexible_dashboard_metrics(self.session, approved, query={"scope": "package"})
        self.assertEqual(res["scope"]["mode"], "package")
        # Package scoring uses the same frozen panel and inactive-row rules as
        # the official summary, rather than silently dropping non-responders.
        official = calculate_flexible_summary(self.session, approved)
        self.assertEqual(len(res["rankings"]), len(official["cp_summaries"]))
        self.assertEqual(sum(row['has_activity'] for row in res['rankings']), 2)
        self.assertEqual([row['cp_name'] for row in res['rankings']],
                         [row['cp_name'] for row in official['cp_summaries']])
        top_cp = res["rankings"][0]
        self.assertIn("rank_bbg", top_cp)
        self.assertIn("rank_best", top_cp)
        self.assertIn("rank_wins", top_cp)
        self.assertIn("rank_resp", top_cp)
        self.assertIn("weighted_score", top_cp)
        self.assertIn("performance_tier", top_cp)


if __name__ == "__main__":
    unittest.main()
