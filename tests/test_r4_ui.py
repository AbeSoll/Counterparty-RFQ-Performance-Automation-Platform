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
            '💡 Input Counterparties Market Insight Score',
            'id="insightRationaleInput"',
            '⚖️ Weighted Counterparty Scoring Framework (Daily)',
            'Session Performance Summary',
        ):
            self.assertIn(marker, self.html)

    def test_insight_workflow_uses_phase_three_api_contract(self):
        for marker in (
            "/api/insight-ratings",
            "rfqFetch('/api/insight-ratings',",
            "saveInsightScoresNow",
            "renderInsightScoreTable",
            "renderDailyScoringTable",
            "renderMonthlyScoringTable",
            "state.insightDirtyCPs",
            "source_type === 'inherited'",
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
            "Comp vs Bloomberg Benchmark",
            "Comp vs Best",
            "Best Quote Won",
            "Responsiveness",
            "Market Insight",
            "TOTAL",
            "RANK",
        ):
            self.assertIn(marker, self.script)

        self.assertIn('id="monthlyRankingStatus"', self.html)

    def test_table_sort_controls_are_scoped_and_premium_precision_is_preserved(self):
        daily_scoring = self.html.index('id="dailyScoringContainer"')
        daily_sort = self.html.index('id="dailyMetricSort"')
        daily_operational = self.html.index('id="perfSummaryTable"')
        monthly_scoring = self.html.index('id="monthlyScoringContainer"')
        monthly_sort = self.html.index('id="monthlyMetricSort"')
        monthly_operational = self.html.index('id="monthlyPerformanceTable"')

        self.assertLess(daily_scoring, daily_sort)
        self.assertLess(daily_sort, daily_operational)
        self.assertLess(monthly_scoring, monthly_sort)
        self.assertLess(monthly_sort, monthly_operational)
        self.assertIn("getWeightedMonthlyRankings(rankings)", self.script)
        self.assertIn("sortByMetric(allSummaries, 'overall', false)", self.script)
        self.assertIn("sortByMetric(allSummaries, 'best', false)", self.script)
        self.assertIn("formatActualNumber(match.premium)", self.script)
        self.assertIn("formatActualNumber(bbg[key] && bbg[key].premium)", self.script)

    def test_insight_input_is_unbounded_and_group_divider_is_rendered(self):
        self.assertIn('type="number" step="any" class="insight-input"', self.script)
        self.assertNotIn('min="0" max=', self.script)
        self.assertIn("Higher scores rank better", self.html)
        self.assertIn("cp === nonIsdaList[0] ? ' isda-group-boundary'", self.script)
        self.assertIn(".insight-score-table .isda-group-boundary", self.styles)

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
        self.assertIn(".weight-column", self.styles)
        self.assertIn("#matrixTable th", self.styles)

    def test_correction_algorithm_seven_items(self):
        # 1. 15 Canonical CPs always guaranteed & ISDA/Non-ISDA centered with palang divider
        self.assertIn("getCanonical15Summaries", self.script)
        self.assertIn("group-header-isda\" style=\"text-align:center;\"", self.script)
        self.assertIn("group-header-nonisda\" style=\"text-align:center;\"", self.script)
        self.assertIn("border-left: 3.5px solid", self.styles)

        # 2. Exact full pillar names and automatic WT% sort
        for pillar_name in ("Best Quote Won", "Responsiveness", "Market Insight"):
            self.assertIn(pillar_name, self.script)
        self.assertIn("sortByMetric(allSummaries, 'overall', false)", self.script)

        # 3. Dedicated Daily Sort dropdown and centered cells
        self.assertIn('id="dailyMetricSort"', self.html)
        self.assertIn("#perfSummaryTable th:first-child", self.styles)

        # 4. Matrix table: cheapest first, centered headers/cells, unrounded decimals
        self.assertIn("sortByMetric(allSummaries, 'best', false)", self.script)
        self.assertIn('<th style="text-align:center;">Tenor</th>', self.script)
        self.assertIn("parts[1].length <= 6", self.script)

        # 5. Cumulative 1st table: locked to overall WT% rank and displays best quotes
        self.assertIn("sortByMetric(rankings, 'overall', true)", self.script)
        self.assertIn("rankQuoteDisp", self.script)

        # 6. Cumulative 2nd table: isolated sort dropdown
        self.assertIn('id="monthlyMetricSort"', self.html)

        # 7. Ranking ties matching WT table
        ranking_js = (WEB / "ranking.js").read_text(encoding="utf-8")
        self.assertIn("getBackendRank", ranking_js)
        self.assertIn("rank_wins", ranking_js)

    def test_category_view_switchers_present_in_daily_and_cumulative(self):
        # Daily view Category switcher
        self.assertIn('id="allCpSortGroup"', self.html)
        self.assertIn('id="btnSortOverall"', self.html)
        self.assertIn('id="btnSortIsdaFirst"', self.html)
        self.assertIn("All Category", self.html)
        self.assertIn("Group by ISDA", self.html)

        # Cumulative view Category switcher
        self.assertIn('id="monthlySortGroup"', self.html)
        self.assertIn('id="btnMonthlySortOverall"', self.html)
        self.assertIn('id="btnMonthlySortIsdaFirst"', self.html)

        # JS wiring
        self.assertIn("state.allCpSortMode", self.script)
        self.assertIn("syncAllSortGroupButtons", self.script)


if __name__ == "__main__":
    unittest.main()
