import json
import unittest
from copy import deepcopy
from pathlib import Path

from analytics_engine import (
    calculate_monthly_summary,
    calculate_session_summary,
    response_seconds,
)
from business_rules import get_cp_classification


ROOT = Path(__file__).resolve().parents[1]


class TestAnalyticsEngine(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.aug11 = json.loads(
            (ROOT / "data" / "sessions" / "20260811.json").read_text(encoding="utf-8")
        )

    def test_aug11_daily_golden_results(self):
        result = calculate_session_summary(
            self.aug11["session"], self.aug11["approved_cps"]
        )
        rows = {row["cp_name"]: row for row in result["cp_summaries"]}

        self.assertEqual(result["cp_summaries"][0]["cp_name"], "TOTSA")
        self.assertEqual(rows["TOTSA"]["win_count"], 6)
        self.assertEqual(rows["SUMI"]["win_count"], 2)
        self.assertAlmostEqual(rows["TOTSA"]["avg_delta_bbg"], -0.0448, places=4)
        self.assertAlmostEqual(rows["TOTSA"]["avg_delta_best"], 0.0263, places=4)
        self.assertEqual(rows["TOTSA"]["responsiveness_str"], "00:16:29")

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

    def test_synthetic_quotes_are_excluded_by_default(self):
        payload = deepcopy(self.aug11)
        payload["approved_cps"]["TOTSA"]["quotes"][0]["is_synthetic"] = True
        result = calculate_session_summary(payload["session"], payload["approved_cps"])
        row = next(r for r in result["cp_summaries"] if r["cp_name"] == "TOTSA")
        self.assertEqual(row["quote_count"], 7)
        self.assertEqual(row["synthetic_excluded_count"], 1)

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

    def test_partial_fo_insight_is_excluded_to_prevent_unrated_advantage(self):
        result = calculate_monthly_summary(
            "2026-08",
            {"20260811-01": self.aug11},
            insight_scores={"TOTSA": 5},
        )
        self.assertEqual(result["ranking_status"], "provisional_incomplete_fo_insight")
        self.assertNotIn("insight", result["effective_weights"])
        self.assertEqual(result["insight_completion"]["rated_active_cps"], 1)

    def test_classification_matches_current_workbook_layout(self):
        self.assertEqual(get_cp_classification("TOTSA"), "ISDA")
        self.assertEqual(get_cp_classification("NATIXIS"), "Non-ISDA")
        self.assertEqual(get_cp_classification("SCBB"), "ISDA")


if __name__ == "__main__":
    unittest.main()
