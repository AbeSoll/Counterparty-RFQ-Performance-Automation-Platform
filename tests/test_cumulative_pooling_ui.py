"""Isolated Node proof for flexible cumulative pooling and legacy fallbacks."""
from pathlib import Path
import shutil
import subprocess
import unittest


ROOT = Path(__file__).resolve().parents[1]
HARNESS = r"""
const assert = require('node:assert/strict');
const fs = require('node:fs'), path = require('node:path'), vm = require('node:vm');
const root = process.argv[1];
const source = fs.readFileSync(path.join(root, 'web/app.js'), 'utf8');
const nodes = new Map();
const context = {
  quoteWeightedAverage: require(path.join(root, 'web/ranking.js')).quoteWeightedAverage,
  state: {session: {structure_schema_version: 2}},
  $: selector => nodes.get(selector),
};
vm.createContext(context);
function extract(name) {
  const definition = source.match(new RegExp('^function ' + name + '\\([^]*?^}', 'm'));
  assert.ok(definition, name + ' must remain extractable');
  vm.runInContext(definition[0], context);
}
extract('getDimensionRows');
function rows(sessions, mode = 'month') {
  return JSON.parse(JSON.stringify(context.getDimensionRows(sessions, mode)));
}
function session(date, cp_metrics, session_id = date) {
  return {date, session_id, cp_metrics};
}
function pooled(overrides = {}) {
  return {
    quote_count: 1, win_count: 0,
    raw_delta_bbg_sum: '0', bbg_quote_count: 0,
    raw_delta_best_sum: '0', competitive_quote_count: 0,
    raw_response_seconds_sum: '0', response_observation_count: 0,
    ...overrides,
  };
}
function close(actual, expected, tolerance = 1e-12) {
  assert.equal(typeof actual, 'number');
  assert.ok(Math.abs(actual - expected) < tolerance, `${actual} != ${expected}`);
}
"""


@unittest.skipUnless(shutil.which("node"), "Node.js is required for frontend unit tests")
class TestCumulativePoolingUI(unittest.TestCase):
    def run_node(self, assertions):
        completed = subprocess.run(
            [shutil.which("node"), "-e", HARNESS + assertions, str(ROOT)],
            cwd=ROOT, capture_output=True, text=True, check=False, timeout=30,
        )
        self.assertEqual(completed.returncode, 0, completed.stdout + completed.stderr)

    def test_month_pools_original_observations_with_independent_denominators(self):
        self.run_node(r"""
const input = [
  session('2026-10-01', {A: pooled({quote_count: 2, win_count: 1,
    raw_delta_bbg_sum: '-0.21', bbg_quote_count: 1,
    raw_delta_best_sum: '0.4', competitive_quote_count: 2,
    raw_response_seconds_sum: '61.123456', response_observation_count: 1,
    raw_avg_delta_bbg: -0.21, raw_avg_delta_best: 0.2,
    raw_avg_speed_minutes: 61.123456 / 60})}),
  session('2026-10-02', {A: pooled({quote_count: 8, win_count: 2,
    raw_delta_bbg_sum: '0.9', bbg_quote_count: 3,
    raw_delta_best_sum: '2.4', competitive_quote_count: 4,
    raw_response_seconds_sum: '186.750001', response_observation_count: 3,
    raw_avg_delta_bbg: 0.3, raw_avg_delta_best: 0.6,
    raw_avg_speed_minutes: 186.750001 / 3 / 60})}),
  // Many quotes, but none eligible for any of these metrics.
  session('2026-10-03', {A: pooled({quote_count: 50})}),
];
const before = JSON.stringify(input);
const result = rows(input)[0].cp_metrics.A;
close(result.avg_delta_bbg, 0.69 / 4);
close(result.avg_delta_best, 2.8 / 6);
close(result.raw_avg_delta_bbg, result.avg_delta_bbg);
close(result.raw_avg_delta_best, result.avg_delta_best);
close(result.speed_minutes, 247.873457 / 4 / 60);
close(result.raw_avg_speed_minutes, result.speed_minutes);
assert.equal(result.raw_delta_bbg_sum, '0.69');
assert.equal(result.bbg_quote_count, 4);
assert.equal(result.raw_delta_best_sum, '2.8');
assert.equal(result.competitive_quote_count, 6);
assert.equal(result.raw_response_seconds_sum, '247.873457');
assert.equal(result.response_observation_count, 4);
assert.equal(result.quote_count, 60);
assert.equal(result.win_count, 3);
assert.equal(JSON.stringify(input), before);
""")

    def test_zero_counts_are_missing_and_zero_sums_are_valid_observations(self):
        self.run_node(r"""
const result = rows([
  session('2026-10-01', {
    missing: pooled({quote_count: 9, raw_avg_delta_bbg: 10,
      raw_avg_delta_best: 20, raw_avg_speed_minutes: 30}),
    zero: pooled({bbg_quote_count: 1, competitive_quote_count: 1,
      response_observation_count: 1}),
    bestOnly: pooled({raw_delta_best_sum: '0.3', competitive_quote_count: 1}),
  }),
])[0].cp_metrics;
for (const field of ['avg_delta_bbg', 'avg_delta_best', 'speed_minutes']) {
  assert.equal(result.missing[field], null);
  assert.equal(result.zero[field], 0);
}
assert.equal(result.missing.bbg_quote_count, 0);
assert.equal(result.missing.raw_delta_bbg_sum, '0');
assert.equal(result.bestOnly.avg_delta_bbg, null);
assert.equal(result.bestOnly.avg_delta_best, 0.3);
assert.equal(result.bestOnly.speed_minutes, null);
""")

    def test_decimal_totals_and_fractional_seconds_are_not_rounded_early(self):
        self.run_node(r"""
const result = rows([
  session('2026-10-01', {A: pooled({raw_delta_bbg_sum: '0.100000000000000001',
    bbg_quote_count: 1, raw_delta_best_sum: '0.0000149', competitive_quote_count: 1,
    raw_response_seconds_sum: '61.499999', response_observation_count: 1})}),
  session('2026-10-02', {A: pooled({raw_delta_bbg_sum: '0.200000000000000002',
    bbg_quote_count: 1, raw_delta_best_sum: '0.0000101', competitive_quote_count: 1,
    raw_response_seconds_sum: '61.499999', response_observation_count: 1})}),
  session('2026-10-03', {A: pooled({raw_delta_bbg_sum: '-0.3', bbg_quote_count: 1})}),
])[0].cp_metrics.A;
assert.equal(result.raw_delta_bbg_sum, '0.000000000000000003');
close(result.avg_delta_bbg, 1e-18, 1e-33);
assert.equal(result.raw_delta_best_sum, '0.000025');
close(result.avg_delta_best, 0.0000125);
assert.equal(result.raw_response_seconds_sum, '122.999998');
close(result.speed_minutes * 60, 61.499999);
extract('formatMinutesAsTime');
extract('roundHalfUp');
extract('formatCumulativeDelta');
assert.equal(context.formatMinutesAsTime(result.speed_minutes), '00:01:01');
assert.equal(context.formatCumulativeDelta(result.avg_delta_best), '0.00');
""")

    def test_standard_and_atm_legacy_payloads_keep_existing_averages(self):
        self.run_node(r"""
for (const cp of ['Standard', 'ATM']) {
  const result = rows([
    session('2026-10-01', {[cp]: {quote_count: 2, win_count: 1,
      raw_avg_delta_bbg: 0.111111, avg_delta_bbg: 99,
      raw_avg_delta_best: 0.333333, avg_delta_best: 99,
      raw_avg_speed_minutes: 61.25 / 60, speed_minutes: 99}}),
    session('2026-10-02', {[cp]: {quote_count: 8, win_count: 2,
      avg_delta_bbg: 0.9, avg_delta_best: 0.6, speed_minutes: 3}}),
    session('2026-10-03', {[cp]: {quote_count: 50, win_count: 0,
      avg_delta_bbg: null, avg_delta_best: null, speed_minutes: null}}),
    session('2026-10-04', {[cp]: {quote_count: 0, win_count: 0,
      avg_delta_bbg: 90, avg_delta_best: 90, speed_minutes: 90}}),
  ])[0].cp_metrics[cp];
  close(result.avg_delta_bbg, (0.111111 * 2 + 0.9 * 8) / 10);
  close(result.avg_delta_best, (0.333333 * 2 + 0.6 * 8) / 10);
  close(result.speed_minutes, (61.25 / 60 + 3) / 2);
  assert.equal(result.quote_count, 60);
  assert.equal(result.win_count, 3);
  for (const key of ['raw_delta_bbg_sum', 'bbg_quote_count', 'raw_delta_best_sum',
    'competitive_quote_count', 'raw_response_seconds_sum', 'response_observation_count']) {
    assert.equal(key in result, false);
  }
}
assert.ok(source.includes("quoteWeightedAverage(metrics, 'raw_avg_delta_bbg', 'avg_delta_bbg')"));
assert.ok(source.includes("quoteWeightedAverage(metrics, 'raw_avg_delta_best', 'avg_delta_best')"));
""")

    def test_each_metric_uses_its_own_new_fields_or_legacy_fallback(self):
        self.run_node(r"""
const result = rows([
  session('2026-10-01', {A: {quote_count: 2,
    raw_delta_bbg_sum: '0.1', bbg_quote_count: 1,
    avg_delta_best: 0.2, speed_minutes: 1}}),
  session('2026-10-02', {A: {quote_count: 8,
    raw_delta_bbg_sum: '0.9', bbg_quote_count: 3,
    avg_delta_best: 0.6, speed_minutes: 3}}),
])[0].cp_metrics.A;
assert.equal(result.avg_delta_bbg, 0.25);
assert.equal(result.raw_delta_bbg_sum, '1');
assert.equal(result.bbg_quote_count, 4);
close(result.avg_delta_best, (0.2 * 2 + 0.6 * 8) / 10);
assert.equal(result.speed_minutes, 2);
assert.equal('competitive_quote_count' in result, false);
assert.equal('response_observation_count' in result, false);
""")

    def test_date_rows_month_boundaries_and_counterparties_remain_separate(self):
        self.run_node(r"""
const input = [
  session('2026-11-01', {A: pooled({raw_delta_bbg_sum: '0.9', bbg_quote_count: 1})}),
  session('2026-10-02', {B: pooled({raw_delta_bbg_sum: '-0.4', bbg_quote_count: 2})}),
  session('2026-10-01', {A: pooled({raw_delta_bbg_sum: '0.2', bbg_quote_count: 1})}),
];
assert.strictEqual(context.getDimensionRows(input, 'date'), input);
assert.deepEqual(rows(input).map(row => row.date), ['2026-10', '2026-11']);
assert.deepEqual(Object.keys(rows(input)[0].cp_metrics).sort(), ['A', 'B']);
assert.equal(rows(input)[0].cp_metrics.A.avg_delta_bbg, 0.2);
assert.equal(rows(input)[0].cp_metrics.B.avg_delta_bbg, -0.2);
assert.equal(rows(input)[1].cp_metrics.A.avg_delta_bbg, 0.9);
assert.deepEqual(rows([]), []);
""")

    def test_flexible_method_note_and_kpi_tooltips_describe_pooled_observations(self):
        self.run_node(r"""
extract('updateSummaryMethodNote');
let cumulative = true;
nodes.set('#summaryMethodNote', {});
nodes.set('#btnViewMonthlyCumulative', {classList: {contains: () => cumulative}});
context.updateSummaryMethodNote(true);
assert.equal(nodes.get('#summaryMethodNote').textContent,
  'Average across eligible quotes · Indicative performance, not a package price.');
cumulative = false;
context.updateSummaryMethodNote(true);
assert.match(nodes.get('#summaryMethodNote').textContent, /^Session averages/);
context.updateSummaryMethodNote(false);
assert.match(nodes.get('#summaryMethodNote').textContent, /^Indicative RFQ pricing/);

extract('renderMonthlyCumulativeDashboard');
for (const name of ['syncCumulativeScopeControls', 'syncAllSortGroupButtons',
  'renderMonthlySessionFilters', 'renderFlexCumulativeStructurePicker',
  'renderMonthlyScoringTable', 'renderMonthlyHorizontalComparison', 'renderDimensionMatrixTable']) {
  context[name] = () => {};
}
nodes.set('#marketAvgDeltaCard', {});
nodes.set('#marketAvgSpeedCard', {});
context.renderMonthlyCumulativeDashboard({structure_schema_version: 2, period_label: 'Selected range'});
const deltaTitle = nodes.get('#marketAvgDeltaCard').title;
const speedTitle = nodes.get('#marketAvgSpeedCard').title;
assert.match(deltaTitle, /pooled original eligible quote deltas/i);
assert.match(deltaTitle, /matching exact-structure Bloomberg/i);
assert.match(speedTitle, /pooled original eligible timed observations/i);
for (const title of [deltaTitle, speedTitle]) {
  assert.doesNotMatch(title, /equal RFQ|panel means|within each RFQ/i);
  assert.match(title, /selected date\/session range/i);
}
""")


if __name__ == "__main__":
    unittest.main()
