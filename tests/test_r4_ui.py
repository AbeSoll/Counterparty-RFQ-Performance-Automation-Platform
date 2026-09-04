import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
WEB = ROOT / "web"


class TestR4UI(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.html = (WEB / "index.html").read_text(encoding="utf-8")
        cls.script = (WEB / "app.js").read_text(encoding="utf-8")
        cls.styles = (WEB / "styles.css").read_text(encoding="utf-8")

    def test_insight_maintenance_precedes_daily_ranking(self):
        self.assertLess(
            self.html.index('id="insightPanel"'),
            self.html.index('id="perfSummaryTable"'),
        )
        for marker in (
            'id="insightRatingsBody"',
            'id="insightRaterInput"',
            'id="insightCompletionStatus"',
            'Score (0-5)',
            'Source RFQ',
            'Best #Quote (total wins)',
        ):
            self.assertIn(marker, self.html)

    def test_insight_workflow_uses_phase_three_api_contract(self):
        for marker in (
            "/api/insight-ratings?session_id=",
            "fetch('/api/insight-ratings',",
            "fetch('/api/insight-ratings/reset',",
            "rated_by: insightRaterInput",
            "ratings: { [cp]: { score, rationale } }",
            "source_type",
            "source_session_id",
            "rationale is required when overriding an inherited score",
            "refreshRankingsAfterInsightChange",
        ):
            self.assertIn(marker, self.script)

    def test_daily_and_cumulative_show_complete_weighted_ranking(self):
        for marker in (
            "rank_bbg",
            "rank_best",
            "rank_best_quotes",
            "rank_resp",
            "rank_insight",
            "weighted_score",
            "Final Rank",
            "Insight Score (0-5)",
        ):
            self.assertIn(marker, self.script)
        self.assertIn('<option value="overall" selected>Final weighted rank</option>', self.html)
        self.assertIn('id="dailyRankingStatus"', self.html)
        self.assertIn('id="monthlyRankingStatus"', self.html)
        self.assertIn("Provisional ranking", self.script)
        self.assertIn("Official ranking", self.script)

    def test_mobile_layout_preserves_labels_and_touch_targets(self):
        self.assertIn('data-label="Counterparty"', self.script)
        self.assertIn('data-label="Rationale"', self.script)
        self.assertIn("@media (max-width: 700px)", self.styles)
        self.assertIn("content: attr(data-label)", self.styles)
        self.assertIn("min-height: 44px", self.styles)
        self.assertIn(".weighted-ranking-table th:first-child", self.styles)


if __name__ == "__main__":
    unittest.main()
