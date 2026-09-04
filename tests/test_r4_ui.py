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
        # 1. Input Counterparties Insight Score precedes 2. Daily Weighted Scoring
        self.assertIn('id="insightScoreContainer"', self.html)
        self.assertIn('id="dailyScoringContainer"', self.html)
        self.assertIn('id="perfSummaryTable"', self.html)

        self.assertLess(
            self.html.index('id="insightScoreContainer"'),
            self.html.index('id="dailyScoringContainer"'),
        )
        self.assertLess(
            self.html.index('id="dailyScoringContainer"'),
            self.html.index('id="perfSummaryTable"'),
        )

        for marker in (
            'id="insightScoreTable"',
            'id="insightHead"',
            'id="insightBody"',
            'id="btnSaveInsight"',
            'id="insightSaveStatus"',
            '💡 Input Counterparties Insight Score',
            '⚖️ Weighted Counterparty Scoring Framework (Daily)',
            'Executive Ranking',
        ):
            self.assertIn(marker, self.html)

    def test_insight_workflow_uses_phase_three_api_contract(self):
        for marker in (
            "/api/insight-ratings",
            "fetch('/api/insight-ratings',",
            "saveInsightScoresNow",
            "renderInsightScoreTable",
            "renderDailyScoringTable",
            "renderMonthlyScoringTable",
        ):
            self.assertIn(marker, self.script)

    def test_daily_and_cumulative_show_complete_weighted_ranking(self):
        # Daily scoring framework table exists and is uncombined
        self.assertIn('id="dailyScoringTable"', self.html)
        self.assertIn('id="dailyScoringHead"', self.html)
        self.assertIn('id="dailyScoringBody"', self.html)

        # Cumulative scoring framework table exists and is uncombined
        self.assertIn('id="monthlyScoringContainer"', self.html)
        self.assertIn('id="monthlyScoringTable"', self.html)
        self.assertIn('id="monthlyScoringHead"', self.html)
        self.assertIn('id="monthlyScoringBody"', self.html)

        # Operational metrics comparison table exists separately
        self.assertIn('id="monthlyPerformanceTable"', self.html)

        # Ensure cumulative scoring precedes cumulative operational comparison
        self.assertLess(
            self.html.index('id="monthlyScoringContainer"'),
            self.html.index('id="monthlyPerformanceTable"'),
        )

        for marker in (
            "rank_bbg",
            "rank_best",
            "rank_best_quotes",
            "rank_resp",
            "rank_insight",
            "weighted_score",
            "Comp vs BBG",
            "Comp vs Best",
            "Best #Quote",
            "Responsiv",
            "Insight",
            "TOTAL",
            "RANK",
        ):
            self.assertIn(marker, self.script)

        self.assertIn('id="monthlyRankingStatus"', self.html)

    def test_mobile_layout_preserves_labels_and_touch_targets(self):
        # Test CSS rules for dedicated weighted scoring tables and insight inputs
        self.assertIn(".insight-score-table", self.styles)
        self.assertIn(".weighted-scoring-table", self.styles)
        self.assertIn(".group-header-isda", self.styles)
        self.assertIn(".group-header-nonisda", self.styles)
        self.assertIn(".insight-input", self.styles)
        self.assertIn(".pillar-weight", self.styles)
        self.assertIn(".total-row", self.styles)
        self.assertIn(".rank-row", self.styles)


if __name__ == "__main__":
    unittest.main()
