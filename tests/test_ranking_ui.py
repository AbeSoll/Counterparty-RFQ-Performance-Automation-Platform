import json
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


class TestRankingUI(unittest.TestCase):
    def test_ranking_module_is_loaded_before_application(self):
        html = (ROOT / "web" / "index.html").read_text(encoding="utf-8")
        script = (ROOT / "web" / "app.js").read_text(encoding="utf-8")
        daily_render = script[script.index("function renderSummaryDashboard"):script.index("function defaultCumulativeMonth")]
        matrix_render = script[script.index("function renderDimensionMatrixTable"):script.index("function renderMonthlyCumulativeDashboard")]

        self.assertLess(html.index("ranking.js"), html.index("app.js"))
        self.assertIn("rankByMetric(rankings, state.metricSortMode, true)", script)
        self.assertIn('id="dailyMetricSort"', html)
        self.assertNotIn("state.metricSortMode", daily_render)
        self.assertNotIn("state.metricSortMode", matrix_render)
        self.assertNotIn("getSortedMonthlyRankings(rankings)", matrix_render)
        self.assertIn(
            "const filteredSummaries = sortByMetric(allSummaries, state.dailyMetricSortMode, false)",
            script,
        )
        self.assertIn("getDimensionSortedMonthlyRankings(rankings, dim)", script)
        self.assertIn("rankByDimension(rankings, dim)", script)
        self.assertIn("quoteWeightedAverage(metrics, 'raw_avg_delta_bbg', 'avg_delta_bbg')", script)
        self.assertIn("quoteWeightedAverage(metrics, 'raw_avg_delta_best', 'avg_delta_best')", script)
        self.assertIn("getWeightedMonthlyRankings(rankings)", script)
        self.assertIn("sortByMetric(rankings, 'overall', true)", script)

    def test_cumulative_and_dimension_rankings_are_independent(self):
        node = shutil.which("node")
        cscript = shutil.which("cscript")
        if not node and not cscript:
            self.skipTest("Node.js or Windows Script Host is required for frontend unit tests")

        daily = [
            {"cp_name": "ANZ", "rank": 1, "avg_delta_best": 0.2, "avg_delta_bbg": -0.1, "win_count": 1, "responsiveness_sec": 300, "coverage_pct": 100},
            {"cp_name": "BNP", "rank": 2, "avg_delta_best": 0.1, "avg_delta_bbg": 0.2, "win_count": 3, "responsiveness_sec": 600, "coverage_pct": 80},
            {"cp_name": "CITI", "rank": 3, "avg_delta_best": 0.3, "avg_delta_bbg": 0.1, "win_count": 2, "responsiveness_sec": 120, "coverage_pct": 90},
        ]
        monthly = [
            {"cp_name": "ANZ", "has_activity": True, "rank": 2, "raw_weighted_score": 2.0, "weighted_score": 2.0, "avg_delta_best": 0.2, "avg_delta_bbg": -0.1, "best_quote_count": 1, "avg_speed_minutes": 5, "coverage_pct": 100, "total_quotes": 9},
            {"cp_name": "BNP", "has_activity": True, "rank": 1, "raw_weighted_score": 1.5, "weighted_score": 1.5, "avg_delta_best": 0.1, "avg_delta_bbg": 0.2, "best_quote_count": 3, "avg_speed_minutes": 10, "coverage_pct": 80, "total_quotes": 5},
            {"cp_name": "CITI", "has_activity": True, "rank": 2, "raw_weighted_score": 2.0, "weighted_score": 2.0, "avg_delta_best": 0.3, "avg_delta_bbg": 0.1, "best_quote_count": 2, "avg_speed_minutes": 2, "coverage_pct": 90, "total_quotes": 7},
            {"cp_name": "ICBC", "has_activity": False, "rank": "-", "raw_weighted_score": "-", "weighted_score": "-", "avg_delta_best": None, "avg_delta_bbg": None, "best_quote_count": 0, "avg_speed_minutes": None, "coverage_pct": 0, "total_quotes": 0},
        ]
        assertions = """
function assertEqual(actual, expected, label) {
  if (JSON.stringify(actual) !== JSON.stringify(expected)) {
    throw new Error(label + ': expected ' + JSON.stringify(expected) + ', got ' + JSON.stringify(actual));
  }
}
function assertClose(actual, expected, label) {
  if (Math.abs(actual - expected) > 1e-15) {
    throw new Error(label + ': expected ' + expected + ', got ' + actual);
  }
}
var daily = DAILY_ROWS;
var monthly = MONTHLY_ROWS;
assertEqual(RFQRanking.sortByMetric(monthly, 'overall', true).map(function (r) { return r.cp_name; }), ['BNP', 'ANZ', 'CITI', 'ICBC'], 'overall uses raw weighted score');
assertEqual(RFQRanking.rankByMetric(monthly, 'overall', true), {BNP: 1, ANZ: 2, CITI: 2, ICBC: null}, 'overall preserves backend competition ranks');
assertEqual(RFQRanking.rankByMetric(monthly, 'best', true), {BNP: 1, ANZ: 2, CITI: 3, ICBC: null}, 'monthly best ranks');
assertEqual(RFQRanking.rankByMetric(monthly, 'wins', true), {BNP: 1, CITI: 2, ANZ: 3, ICBC: null}, 'monthly wins ranks');
assertEqual(RFQRanking.rankByMetric(monthly, 'bbg', true), {ANZ: 1, CITI: 2, BNP: 3, ICBC: null}, 'monthly BBG ranks');
assertEqual(RFQRanking.sortByMetric(monthly, 'coverage', true).map(function (r) { return r.cp_name; }), ['ANZ', 'CITI', 'BNP', 'ICBC'], 'monthly coverage order');
assertEqual(RFQRanking.rankByMetric(monthly, 'coverage', true), {ANZ: 1, CITI: 2, BNP: 3, ICBC: null}, 'monthly coverage ranks');
assertEqual(RFQRanking.rankByMetric(monthly, 'responsiveness', true), {CITI: 1, ANZ: 2, BNP: 3, ICBC: null}, 'monthly responsiveness ranks');
assertEqual(RFQRanking.sortByDimension(monthly, 'resp').map(function (r) { return r.cp_name; }), ['CITI', 'ANZ', 'BNP', 'ICBC'], 'matrix responsiveness order');
assertEqual(RFQRanking.rankByDimension(monthly, 'resp'), {CITI: 1, ANZ: 2, BNP: 3, ICBC: null}, 'matrix responsiveness ranks');
assertEqual(RFQRanking.sortByDimension(monthly, 'wins').map(function (r) { return r.cp_name; }), ['BNP', 'CITI', 'ANZ', 'ICBC'], 'matrix wins order');
assertEqual(RFQRanking.rankByDimension(monthly, 'rfqs'), {ANZ: 1, CITI: 2, BNP: 3, ICBC: null}, 'matrix RFQ ranks');
var grouped = [monthly[0], monthly[2], monthly[1], monthly[3]];
assertEqual(RFQRanking.rankByMetric(grouped, 'best', true), {BNP: 1, ANZ: 2, CITI: 3, ICBC: null}, 'grouping does not change ranks');
assertEqual(RFQRanking.rankByDimension(grouped, 'resp'), {CITI: 1, ANZ: 2, BNP: 3, ICBC: null}, 'matrix grouping does not change ranks');
var tiedWins = [
  {cp_name: 'ANZ', has_activity: true, best_quote_count: 2},
  {cp_name: 'BNP', has_activity: true, best_quote_count: 2},
  {cp_name: 'CITI', has_activity: true, best_quote_count: 1}
];
assertEqual(RFQRanking.rankByMetric(tiedWins, 'wins', true), {ANZ: 1, BNP: 1, CITI: 3}, 'equal wins share competition rank');
assertEqual(RFQRanking.rankByDimension(tiedWins, 'wins'), {ANZ: 1, BNP: 1, CITI: 3}, 'dimension wins match weighted-table ties');
var precisionRows = [
  {cp_name: 'ANZ', has_activity: true, avg_delta_best: 0.0001, raw_avg_delta_best: 0.000149, avg_delta_bbg: 0.0001, raw_avg_delta_bbg: 0.000149},
  {cp_name: 'BNP', has_activity: true, avg_delta_best: 0.0001, raw_avg_delta_best: 0.000101, avg_delta_bbg: 0.0001, raw_avg_delta_bbg: 0.000101}
];
assertEqual(RFQRanking.sortByMetric(precisionRows, 'best', true).map(function (r) { return r.cp_name; }), ['BNP', 'ANZ'], 'cumulative best uses raw values');
assertEqual(RFQRanking.rankByMetric(precisionRows, 'bbg', true), {BNP: 1, ANZ: 2}, 'cumulative BBG rank uses raw values');
assertEqual(RFQRanking.rankByDimension(precisionRows, 'best'), {BNP: 1, ANZ: 2}, 'matrix rank uses raw values');
var rawWeighted = RFQRanking.quoteWeightedAverage([
  {quote_count: 2, avg_delta_best: 0.0001, raw_avg_delta_best: 0.000149},
  {quote_count: 1, avg_delta_best: 0.0001, raw_avg_delta_best: 0.000101}
], 'raw_avg_delta_best', 'avg_delta_best');
assertClose(rawWeighted, ((0.000149 * 2) + 0.000101) / 3, 'matrix aggregation uses raw values');
""".replace("DAILY_ROWS", json.dumps(daily)).replace("MONTHLY_ROWS", json.dumps(monthly))

        ranking_path = ROOT / "web" / "ranking.js"
        if node:
            javascript = (
                f"const RFQRanking = require({json.dumps(str(ranking_path))});\n"
                + assertions
            )
            completed = subprocess.run(
                [node, "-e", javascript], cwd=ROOT, capture_output=True, text=True, check=False
            )
        else:
            escaped_path = str(ranking_path).replace("\\", "\\\\")
            javascript = f"""
var fso = new ActiveXObject('Scripting.FileSystemObject');
var source = fso.OpenTextFile('{escaped_path}', 1).ReadAll();
eval(source);
{assertions}
"""
            with tempfile.TemporaryDirectory(dir=ROOT) as temp_dir:
                runner = Path(temp_dir) / "ranking_test.js"
                runner.write_text(javascript, encoding="utf-8")
                completed = subprocess.run(
                    [cscript, "//Nologo", str(runner)],
                    cwd=ROOT,
                    capture_output=True,
                    text=True,
                    check=False,
                )

        self.assertEqual(completed.returncode, 0, completed.stdout + completed.stderr)


if __name__ == "__main__":
    unittest.main()
