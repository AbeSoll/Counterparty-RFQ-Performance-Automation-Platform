import json
import unittest
from copy import deepcopy
from pathlib import Path

from analytics_engine import (
    calculate_monthly_summary,
    calculate_session_summary,
    performance_tier,
    response_seconds,
)
from business_rules import get_cp_classification


ROOT = Path(__file__).resolve().parents[1]


class TestAnalyticsEngine(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        golden = ROOT / "data" / "sessions" / "20260811.json"
        if not golden.exists():
            raise unittest.SkipTest("Private golden session data/sessions/20260811.json is not in this checkout")
        cls.aug11 = json.loads(golden.read_text(encoding="utf-8"))

    def test_aug11_daily_golden_results(self):
        result = calculate_session_summary(
            self.aug11["session"], self.aug11["approved_cps"]
        )
        rows = {row["cp_name"]: row for row in result["cp_summaries"]}

        self.assertEqual(result["cp_summaries"][0]["cp_name"], "MSCG")
        self.assertEqual(rows["TOTSA"]["win_count"], 6)
        self.assertEqual(rows["SUMI"]["win_count"], 2)
        self.assertAlmostEqual(rows["TOTSA"]["avg_delta_bbg"], -0.0448, places=4)
        self.assertAlmostEqual(rows["TOTSA"]["avg_delta_best"], 0.0263, places=4)
        self.assertEqual(rows["TOTSA"]["responsiveness_str"], "00:16:29")
        self.assertEqual(result["ranking_status"], "provisional_no_fo_insight")
        self.assertEqual(result["best_quote_pillar_basis"], "total_wins")
        self.assertEqual(rows["TOTSA"]["rank_best_quotes"], 1)

    def test_tied_best_quotes_are_shared_wins(self):
        payload = deepcopy(self.aug11)
        totsa = payload["approved_cps"]["TOTSA"]
        sumi = payload["approved_cps"]["SUMI"]
        sumi_quote = next(
            q for q in sumi["quotes"] if q["tenor"] == "Jan27" and q["band"] == "-5"
        )
        totsa_quote = next(
            q for q in totsa["quotes"] if q["tenor"] == "Jan27" and q["band"] == "-5"
        )
        sumi_quote["premium"] = totsa_quote["premium"]

        result = calculate_session_summary(payload["session"], payload["approved_cps"])
        best = result["best_quotes"]["Jan27|-5"]
        self.assertEqual(best["best_cps"], ["SUMI", "TOTSA"])
        self.assertTrue(best["is_shared_win"])

    def test_synthetic_quotes_are_included_by_default(self):
        payload = deepcopy(self.aug11)
        payload["approved_cps"]["TOTSA"]["quotes"][0]["is_synthetic"] = True
        # By default, auto-calculated quarterly quotes are included in ranking & evaluation
        result = calculate_session_summary(payload["session"], payload["approved_cps"])
        row = next(r for r in result["cp_summaries"] if r["cp_name"] == "TOTSA")
        self.assertEqual(row["quote_count"], 8)
        self.assertEqual(row["synthetic_excluded_count"], 0)
        self.assertEqual(row["synthetic_quote_count"], 1)
        self.assertEqual(result["synthetic_quote_count"], 1)

        # Can still be explicitly excluded if requested
        result_excluded = calculate_session_summary(
            payload["session"], payload["approved_cps"], include_synthetic=False
        )
        row_ex = next(r for r in result_excluded["cp_summaries"] if r["cp_name"] == "TOTSA")
        self.assertEqual(row_ex["quote_count"], 7)
        self.assertEqual(row_ex["synthetic_excluded_count"], 1)

    def test_daily_rank_uses_unrounded_metric(self):
        session = {
            "date": "2026-08-11",
            "rfq_t": "10:00:00",
            "tenors": ["Jan27", "Feb27"],
            "bands": ["-5"],
            "bbg_benchmarks": {
                "Jan27|-5": {"premium": 1, "atm_strike": 80, "lower_strike": 75},
                "Feb27|-5": {"premium": 1, "atm_strike": 80, "lower_strike": 75},
            },
        }
        approved = {
            "ANZ": {
                "rfq_a": "10:01:00",
                "quotes": [
                    {"tenor": "Jan27", "band": "-5", "premium": 1, "atm_strike": 80, "lower_strike": 75},
                    {"tenor": "Feb27", "band": "-5", "premium": 1.000298, "atm_strike": 80, "lower_strike": 75},
                ],
            },
            "BNP": {
                "rfq_a": "10:01:00",
                "quotes": [
                    {"tenor": "Jan27", "band": "-5", "premium": 1.000202, "atm_strike": 80, "lower_strike": 75},
                    {"tenor": "Feb27", "band": "-5", "premium": 1, "atm_strike": 80, "lower_strike": 75},
                ],
            },
        }
        result = calculate_session_summary(session, approved)
        # Both displayed averages round to 0.0001, but BNP's raw average is
        # lower and must rank first.
        self.assertEqual(result["cp_summaries"][0]["cp_name"], "BNP")
        self.assertEqual(result["cp_summaries"][0]["avg_delta_best"], 0.0001)
        self.assertEqual(result["cp_summaries"][1]["avg_delta_best"], 0.0001)

    def test_monthly_payload_preserves_raw_price_metrics_for_ui_analytics(self):
        session = {
            "session_id": "20260811-01",
            "date": "2026-08-11",
            "rfq_t": "10:00:00",
            "tenor_band_pairs": [
                {"tenor": "Jan27", "band": "-5"},
                {"tenor": "Feb27", "band": "-5"},
            ],
            "bbg_benchmarks": {
                "Jan27|-5": {"premium": 1},
                "Feb27|-5": {"premium": 1},
            },
        }
        approved = {
            "ANZ": {
                "rfq_a": "10:01:00",
                "quotes": [
                    {"tenor": "Jan27", "band": "-5", "premium": 1},
                    {"tenor": "Feb27", "band": "-5", "premium": 1.000298},
                ],
            },
            "BNP": {
                "rfq_a": "10:01:00",
                "quotes": [
                    {"tenor": "Jan27", "band": "-5", "premium": 1.000202},
                    {"tenor": "Feb27", "band": "-5", "premium": 1},
                ],
            },
        }

        # Precision is tested on comparable quotes, not quotes with missing terms.
        for benchmark in session['bbg_benchmarks'].values():
            benchmark.update(atm_strike=80, lower_strike=75)
        for cp in approved.values():
            for quote in cp['quotes']:
                quote.update(atm_strike=80, lower_strike=75)
        result = calculate_monthly_summary(
            "2026-08",
            {"20260811-01": {"session": session, "approved_cps": approved}},
        )
        session_metrics = result["sessions"][0]["cp_metrics"]
        rankings = {row["cp_name"]: row for row in result["rankings"]}

        self.assertEqual(session_metrics["ANZ"]["avg_delta_best"], 0.0001)
        self.assertEqual(session_metrics["BNP"]["avg_delta_best"], 0.0001)
        self.assertAlmostEqual(session_metrics["ANZ"]["raw_avg_delta_best"], 0.000149, places=12)
        self.assertAlmostEqual(session_metrics["BNP"]["raw_avg_delta_best"], 0.000101, places=12)
        self.assertAlmostEqual(rankings["ANZ"]["raw_avg_delta_bbg"], 0.000149, places=12)
        self.assertAlmostEqual(rankings["BNP"]["raw_avg_delta_bbg"], 0.000101, places=12)

    def test_response_time_handles_midnight_rollover(self):
        self.assertEqual(response_seconds("23:58:00", "00:03:00", "2026-08-11"), 300)

    def test_monthly_can_select_specific_days(self):
        sessions = {
            "20260811-01": self.aug11,
            "20260811-02": deepcopy(self.aug11),
        }
        result = calculate_monthly_summary(
            "2026-08", sessions, selected_session_ids=["20260811-01"]
        )
        self.assertEqual(result["session_count"], 1)
        self.assertEqual(result["summary"]["total_structures"], 8)
        self.assertEqual(result["selected_session_ids"], ["20260811-01"])

    def test_incomplete_fo_insight_keeps_ranking_provisional(self):
        result = calculate_monthly_summary(
            "2026-08",
            {"20260811-01": self.aug11},
            insight_scores={"TOTSA": 5},
        )
        self.assertEqual(result["ranking_status"], "provisional_incomplete_fo_insight")
        self.assertNotIn("insight", result["effective_weights"])
        self.assertIn("best_quotes", result["effective_weights"])
        self.assertAlmostEqual(sum(result["effective_weights"].values()), 1.0)
        self.assertTrue(result["insight_completion"]["enabled"])
        self.assertEqual(result["insight_completion"]["rated_active_cps"], 1)

    @staticmethod
    def _ranking_impact_payload():
        session = {
            "session_id": "20260830-01",
            "date": "2026-08-30",
            "rfq_t": "10:00:00",
            "tenor_band_pairs": [
                {"tenor": "Jan27", "band": "-5"},
                {"tenor": "Feb27", "band": "-5"},
                {"tenor": "Mar27", "band": "-5"},
            ],
            "bbg_benchmarks": {
                "Jan27|-5": {"premium": 1.0, "atm_strike": 80, "lower_strike": 75},
                "Feb27|-5": {"premium": 1.0, "atm_strike": 80, "lower_strike": 75},
                "Mar27|-5": {"premium": 1.1, "atm_strike": 80, "lower_strike": 75},
            },
        }
        approved = {
            "ANZ": {
                "rfq_a": "10:01:00",
                "quotes": [
                    {"tenor": "Jan27", "band": "-5", "premium": 1.0, "atm_strike": 80, "lower_strike": 75},
                    {"tenor": "Feb27", "band": "-5", "premium": 1.0, "atm_strike": 80, "lower_strike": 75},
                    {"tenor": "Mar27", "band": "-5", "premium": 1.1, "atm_strike": 80, "lower_strike": 75},
                ],
            },
            "BNP": {
                "rfq_a": "10:02:00",
                "quotes": [
                    {"tenor": "Mar27", "band": "-5", "premium": 1.0, "atm_strike": 80, "lower_strike": 75},
                ],
            },
        }
        return session, approved

    def test_best_quote_pillar_uses_total_wins_not_win_rate(self):
        session, approved = self._ranking_impact_payload()
        result = calculate_session_summary(
            session,
            approved,
            insight_scores={"ANZ": 5, "BNP": 1},
        )
        rows = {row["cp_name"]: row for row in result["cp_summaries"]}

        self.assertEqual(rows["ANZ"]["win_count"], 2)
        self.assertEqual(rows["ANZ"]["win_rate_pct"], 66.7)
        self.assertEqual(rows["BNP"]["win_count"], 1)
        self.assertEqual(rows["BNP"]["win_rate_pct"], 100.0)
        self.assertEqual(rows["ANZ"]["rank_best_quotes"], 1)
        self.assertEqual(rows["BNP"]["rank_best_quotes"], 2)
        self.assertEqual(rows["ANZ"]["rank"], 1)
        self.assertEqual(rows["BNP"]["rank"], 2)

    def test_daily_and_cumulative_use_same_approved_weights(self):
        session, approved = self._ranking_impact_payload()
        insights = {"ANZ": 5, "BNP": 1}
        daily = calculate_session_summary(
            session,
            approved,
            insight_scores=insights,
        )
        cumulative = calculate_monthly_summary(
            "2026-08",
            {session["session_id"]: {"session": session, "approved_cps": approved}},
            insight_scores=insights,
        )
        expected_weights = {
            "bbg": 0.2,
            "best": 0.2,
            "best_quotes": 0.2,
            "responsiveness": 0.3,
            "insight": 0.1,
        }

        self.assertEqual(daily["configured_weights"], expected_weights)
        self.assertEqual(daily["effective_weights"], expected_weights)
        self.assertEqual(cumulative["effective_weights"], expected_weights)
        self.assertEqual(daily["ranking_policy_version"], "r4-weighted-ranks-v1")
        self.assertEqual(cumulative["ranking_policy_version"], "r4-weighted-ranks-v1")
        self.assertEqual(daily["ranking_status"], "official")
        self.assertEqual(cumulative["ranking_status"], "official")

        daily_rows = {row["cp_name"]: row for row in daily["cp_summaries"]}
        self.assertEqual(len(daily_rows), 15)
        self.assertFalse(daily_rows["ICBC"]["has_activity"])
        self.assertEqual(daily_rows["ICBC"]["rank"], "-")
        cumulative_rows = {
            row["cp_name"]: row
            for row in cumulative["rankings"]
            if row["has_activity"]
        }
        for cp in ("ANZ", "BNP"):
            self.assertEqual(daily_rows[cp]["rank"], cumulative_rows[cp]["rank"])
            self.assertEqual(
                daily_rows[cp]["weighted_score"],
                cumulative_rows[cp]["weighted_score"],
            )

    def test_market_insight_accepts_unrestricted_decimals_and_higher_is_better(self):
        session, approved = self._ranking_impact_payload()
        result = calculate_session_summary(
            session,
            approved,
            insight_scores={"ANZ": 123.4567, "BNP": -8.25},
        )
        rows = {row["cp_name"]: row for row in result["cp_summaries"]}

        self.assertEqual(rows["ANZ"]["insight_score"], 123.4567)
        self.assertEqual(rows["BNP"]["insight_score"], -8.25)
        self.assertEqual(rows["ANZ"]["rank_insight"], 1)
        self.assertEqual(rows["BNP"]["rank_insight"], 2)

    def test_missing_metric_uses_worst_rank_instead_of_creating_advantage(self):
        session = {
            "date": "2026-08-30",
            "rfq_t": "10:00:00",
            "tenor_band_pairs": [{"tenor": "Jan27", "band": "-5"}],
            "bbg_benchmarks": {"Jan27|-5": {"premium": 1.0, "atm_strike": 80, "lower_strike": 75}},
        }
        approved = {
            "ANZ": {
                "quotes": [{"tenor": "Jan27", "band": "-5", "premium": 1.0, "atm_strike": 80, "lower_strike": 75}],
            },
            "BNP": {
                "rfq_a": "10:02:00",
                "quotes": [{"tenor": "Jan27", "band": "-5", "premium": 1.0, "atm_strike": 80, "lower_strike": 75}],
            },
        }
        result = calculate_session_summary(
            session,
            approved,
            insight_scores={"ANZ": 3, "BNP": 3},
        )
        rows = {row["cp_name"]: row for row in result["cp_summaries"]}

        self.assertEqual(result["missing_metric_policy"], "worst_active_rank")
        self.assertEqual(rows["ANZ"]["rank_resp"], "-")
        self.assertEqual(rows["ANZ"]["scoring_missing_pillars"], ["responsiveness"])
        self.assertEqual(rows["BNP"]["rank"], 1)
        self.assertEqual(rows["ANZ"]["rank"], 2)

    def test_classification_matches_current_workbook_layout(self):
        self.assertEqual(get_cp_classification("TOTSA"), "ISDA")
        self.assertEqual(get_cp_classification("NATIXIS"), "Non-ISDA")
        self.assertEqual(get_cp_classification("SCBB"), "ISDA")

    def test_performance_tier_boundaries(self):
        self.assertEqual(performance_tier(3), "Tier 1 (Leader)")
        self.assertEqual(performance_tier("3.01"), "Tier 2 (Competitive)")
        self.assertEqual(performance_tier(7), "Tier 2 (Competitive)")
        self.assertEqual(performance_tier("7.01"), "Tier 3 (Follower)")

    def test_pb01_strike_mismatch_excludes_benchmark_delta(self):
        """PB-01: Quotes with mismatched strikes must not compute benchmark deltas."""
        session = {
            "date": "2026-08-11",
            "rfq_t": "10:00:00",
            "tenors": ["Jan27"],
            "bands": ["-5"],
            "bbg_benchmarks": {
                "Jan27|-5": {
                    "premium": 1.0,
                    "atm_strike": 74.5,
                    "lower_strike": 69.5,
                },
            },
        }
        # ANZ has matching strikes; BNP has mismatched strikes
        approved = {
            "ANZ": {
                "rfq_a": "10:01:00",
                "quotes": [
                    {
                        "tenor": "Jan27",
                        "band": "-5",
                        "premium": 1.2,
                        "atm_strike": 74.5,
                        "lower_strike": 69.5,
                    },
                ],
            },
            "BNP": {
                "rfq_a": "10:01:00",
                "quotes": [
                    {
                        "tenor": "Jan27",
                        "band": "-5",
                        "premium": 1.1,
                        "atm_strike": 75.0,  # Mismatched strike!
                        "lower_strike": 70.0,
                    },
                ],
            },
        }
        result = calculate_session_summary(session, approved)
        rows = {row["cp_name"]: row for row in result["cp_summaries"]}

        # ANZ matched -> avg_delta_bbg is 0.2
        self.assertAlmostEqual(rows["ANZ"]["avg_delta_bbg"], 0.2, places=4)
        # BNP mismatched -> avg_delta_bbg is None (excluded!)
        self.assertIsNone(rows["BNP"]["avg_delta_bbg"])

    def test_pb01_band_width_mismatch_excludes_benchmark_delta(self):
        """PB-01: Quotes whose strike width differs from band width must not compute benchmark deltas."""
        session = {
            "date": "2026-08-11",
            "rfq_t": "10:00:00",
            "tenors": ["Jan27"],
            "bands": ["-5"],
            "bbg_benchmarks": {
                "Jan27|-5": {
                    "premium": 1.0,
                    "atm_strike": 75.0,
                    "lower_strike": 70.0,
                },
            },
        }
        approved = {
            "CITI": {
                "rfq_a": "10:01:00",
                "quotes": [
                    {
                        "tenor": "Jan27",
                        "band": "-5",
                        "premium": 1.05,
                        "atm_strike": 75.0,
                        "lower_strike": 67.0,  # Width is 8, not 5!
                    },
                ],
            },
        }
        result = calculate_session_summary(session, approved)
        row = result["cp_summaries"][0]
        self.assertIsNone(row["avg_delta_bbg"])


if __name__ == "__main__":
    unittest.main()

