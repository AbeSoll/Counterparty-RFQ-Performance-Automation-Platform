"""Offline Node proof that Executive Analytics formats original values only once."""
from pathlib import Path
import runpy
import shutil
import subprocess
import unittest


ROOT = Path(__file__).resolve().parents[1]
# Reuse the DOM/Chart doubles without changing the existing controls tests.
HARNESS = runpy.run_path(str(ROOT / 'tests/test_historical_controls_ui.py'))['HARNESS']
HARNESS = HARNESS.replace(
    'window.test = {historical, pairwiseEvidenceHtml, exportVisibleCsv,',
    'window.test = {daily, historical, pairwiseEvidenceHtml, exportVisibleCsv, '
    'renderBoxPlotCanvas, renderMethodDetails, num, signed,',
)
FIXTURES = r'''
function fixture(flexible) {
  const data = result(flexible);
  const base = data.rows[0];
  data.premium_comparable = true;
  data.best_cps = ['CITI']; data.best_premium = 5.005; data.raw_best_premium = '5.00495';
  data.method = {weighting: 'equal_per_eligible_quote'};
  data.rows = [
    {...base, cp: 'ANZ', premium: 5.005, raw_premium: '5.00496',
      mean_premium: 5.005, raw_mean_premium: '5.00496', delta: .005, raw_delta: '0.00496',
      delta_best: .0001, raw_delta_best: '0.00001', is_best: false, rank: 2,
      seconds: 3661.4, median_seconds: 3661.4, p90_seconds: 7322.4},
    {...base, cp: 'CITI', premium: 5.005, raw_premium: '5.00495',
      mean_premium: 5.005, raw_mean_premium: '5.00495', delta: .005, raw_delta: '0.00495',
      delta_best: 0, raw_delta_best: '0', is_best: true, rank: 1,
      seconds: .4, median_seconds: .4, p90_seconds: 60.6},
  ];
  data.observations = data.rows.map(row => ({...row, session_id: '20261011-01', date: '2026-10-11'}));
  return data;
}
function setup(flexible, metric = 'bbg') {
  const ui = dashboard();
  ui.window.TreasuryDashboard.session = session(flexible);
  ui.node('tdTenor').innerHTML = '<option value="Jan27">Jan27</option>';
  ui.node('tdBand').innerHTML = '<option value="-5">USD5/bbl wide</option>';
  ui.window.test.setMetric(metric);
  return ui;
}
function rows(html) {return [...html.matchAll(/<tr data-cp="([^"]+)">(.*?)<\/tr>/gs)];}
function rowHtml(html, cp) {return rows(html).find(row => row[1] === cp)?.[2] || '';}
function latestChart(ui, id) {return ui.chartCalls.filter(chart => chart.id === id).at(-1);}
function assertOrder(ui, labels = ['CITI', 'ANZ']) {
  assert.deepEqual(Array.from(latestChart(ui, 'tdPrices').data.labels, label => label.split(' ')[0]), labels);
  assert.deepEqual(rows(ui.node('tdResults').innerHTML).slice(0, labels.length).map(row => row[1]), labels);
}
'''


@unittest.skipUnless(shutil.which('node'), 'Node.js is required for frontend proof')
class ExecutiveCalculationIntegrityUiTests(unittest.TestCase):
    def run_node(self, script):
        completed = subprocess.run(
            [shutil.which('node'), '-e', HARNESS + FIXTURES + '\n' + script, str(ROOT)],
            capture_output=True, text=True, encoding='utf-8', timeout=30,
        )
        self.assertEqual(completed.returncode, 0, completed.stdout + completed.stderr)

    def test_daily_raw_values_agree_across_chart_table_and_kpis_in_both_modes(self):
        self.run_node(r'''
for (const flexible of [false, true]) for (const metric of ['bbg', 'best', 'premium']) {
  const ui = setup(flexible, metric), data = fixture(flexible), original = JSON.stringify(data);
  ui.window.test.daily(data);
  assertOrder(ui);
  const html = ui.node('tdResults').innerHTML, anz = rowHtml(html, 'ANZ');
  assert.doesNotMatch(anz, /(?:5\.01|\+0\.01)/);
  assert.match(anz, /5\.00/);
  assert.match(html, /CITI · (?:Indicative quote|comparison not implied)/);
  const chart = latestChart(ui, 'tdPrices');
  assert.equal(chart.data.datasets[0].data[0], metric === 'premium' ? 5.00495 : metric === 'best' ? 0 : .00495);
  const scatter = latestChart(ui, 'tdLatency');
  assert.match(scatter.options.scales.x.title.text, /minutes/i);
  assert.equal(scatter.data.datasets[0].data.find(p => p.cp === 'ANZ').x, 3661.4 / 60);
  assert.equal(scatter.data.datasets[0].data.find(p => p.cp === 'ANZ').y,
    metric === 'premium' ? 5.00496 : metric === 'best' ? .00001 : .00496);
  assert.equal(JSON.stringify(data), original);
}
''')

    def test_exact_order_and_spread_survive_number_precision_and_missing_rows(self):
        self.run_node(r'''
for (const flexible of [false, true]) for (const metric of ['bbg', 'best', 'premium']) {
  const ui = setup(flexible, metric), data = fixture(flexible);
  for (const [i, row] of data.rows.entries()) {
    const suffix = i === 0 ? '2' : '1';
    row.raw_premium = '5.004950000000000000000' + suffix;
    row.raw_delta = '0.004950000000000000000' + suffix;
    row.raw_delta_best = i === 0 ? '0.0000000000000000000001' : '0';
  }
  data.rows.unshift({cp: 'MISSING', source: 'Unavailable', premium: null, delta: null, delta_best: null});
  ui.window.test.daily(data);
  assertOrder(ui);
  assert.equal(rows(ui.node('tdResults').innerHTML).at(-1)[1], 'MISSING');
}
const ui = setup(false, 'premium'), data = fixture(false);
data.rows[0].raw_premium = '5.00994'; data.rows[0].premium = 5.01;
data.rows[1].raw_premium = '5.00496';
ui.window.test.daily(data);
assert.match(ui.node('tdResults').innerHTML, /Quoted Premium Range[\s\S]*?pbi-kpi-value">0\.00 USD\/bbl/);
''')

    def test_daily_best_uses_backend_winner_flags_and_keeps_the_actual_delta(self):
        self.run_node(r'''
for (const flexible of [false, true]) {
  const ui = setup(flexible, 'best'), data = fixture(flexible);
  ui.window.test.daily(data);
  let html = ui.node('tdResults').innerHTML;
  assert.doesNotMatch(rowHtml(html, 'ANZ'), /\(Best\)|best-win/);
  assert.match(rowHtml(html, 'CITI'), /0\.00 \(Best\)/);
  delete data.rows[1].is_best;
  ui.window.test.daily(data);
  assert.match(rowHtml(ui.node('tdResults').innerHTML, 'CITI'), /\(Best\)/);
  // A backend tie is authoritative, but its nonzero spread must still display.
  data.rows[0].is_best = true; data.rows[0].raw_delta_best = '0.00501';
  ui.window.test.daily(data);
  assert.match(rowHtml(ui.node('tdResults').innerHTML, 'ANZ'), /\+0\.01 \(Best\)/);
}
''')

    def test_historical_raw_order_and_mean_labels_preserve_rfq_trends(self):
        self.run_node(r'''
for (const flexible of [false, true]) for (const metric of ['bbg', 'best']) {
  const ui = setup(flexible, metric), data = fixture(flexible), original = JSON.stringify(data);
  ui.window.test.historical(data);
  assertOrder(ui);
  const html = ui.node('tdResults').innerHTML;
  assert.doesNotMatch(rowHtml(html, 'ANZ'), /\+0\.01|\(Best\)|best-win/);
  assert.doesNotMatch(rowHtml(html, 'CITI'), /\(Best\)|best-win/);
  assert.match(html, /Each eligible quote has equal weight/);
  assert.match(html, /Historical averaging[\s\S]*?Equal per quote/);
  const trend = latestChart(ui, 'tdTrend');
  assert.equal(trend.data.labels.length, 1);
  assert.equal(trend.data.datasets.find(ds => ds.label === 'ANZ').data[0],
    metric === 'best' ? .00001 : .00496);
  assert.doesNotMatch(ui.node('tdObservations').innerHTML, /\(Best\)|best-win|\+0\.01/);
  assert.equal(JSON.stringify(data), original);
  // Do not imply that a legacy equal-RFQ response has already been pooled.
  data.method.weighting = 'equal_per_rfq_after_equal_per_structure';
  ui.window.test.historical(data);
  assert.doesNotMatch(ui.node('tdResults').innerHTML, /Each eligible quote has equal weight/);
}
''')

    def test_historical_exact_decimal_order_in_all_metrics(self):
        self.run_node(r'''
for (const flexible of [false, true]) for (const metric of ['bbg', 'best', 'premium']) {
  const ui = setup(flexible, metric), data = fixture(flexible);
  for (const [i, row] of data.rows.entries()) {
    const value = '0.004950000000000000000' + (i === 0 ? '2' : '1');
    row.raw_delta = value; row.raw_delta_best = value; row.raw_mean_premium = value;
  }
  data.rows.unshift({cp: 'MISSING', delta: null, delta_best: null, mean_premium: null});
  ui.window.test.historical(data);
  assertOrder(ui);
  assert.equal(rows(ui.node('tdResults').innerHTML).at(-1)[1], 'MISSING');
}
''')

    def test_raw_distribution_drives_summary_canvas_and_tooltip_once(self):
        self.run_node(r'''
for (const flexible of [false, true]) for (const metric of ['bbg', 'best', 'premium']) {
  const ui = setup(flexible, metric), data = fixture(flexible);
  const dist = {n: 1, min: .005, q1: .005, median: .005, q3: .005, max: .005,
    iqr: 0, lower_whisker: .005, upper_whisker: .005, points: [.005], outliers: [],
    raw_min: '0.00496', raw_q1: '0.00496', raw_median: '0.00496', raw_q3: '0.00496',
    raw_max: '0.00496', raw_iqr: '0', raw_lower_whisker: '0.00496', raw_upper_whisker: '0.00496',
    raw_points: ['0.00496'], raw_outliers: [], is_box_eligible: false};
  for (const row of data.rows) row['distribution_' + (metric === 'bbg' ? 'bbg' : metric)] = dist;
  const original = JSON.stringify(data);
  ui.window.test.setSubview('distribution'); ui.window.test.historical(data);
  assert.doesNotMatch(rowHtml(ui.node('tdResults').innerHTML, 'ANZ'), /\+0\.01/);
  const canvas = ui.node('tdBoxPlot'), texts = [], arcs = [], tooltip = {style: {}};
  const ctx = new Proxy({}, {get: (_obj, name) => name === 'fillText' ? (...args) => texts.push(args)
    : name === 'arc' ? (...args) => arcs.push(args) : () => {}, set: () => true});
  canvas.getContext = () => ctx;
  canvas.getBoundingClientRect = () => ({left: 0, top: 0, width: 800, height: 400});
  canvas.parentElement.style = {}; canvas.parentElement.querySelector = () => tooltip;
  ui.window.test.renderBoxPlotCanvas('tdBoxPlot', data.rows, metric === 'premium', metric === 'best');
  assert(arcs.length > 0);
  canvas.onmousemove({clientX: 100, clientY: 100});
  assert.doesNotMatch(tooltip.innerHTML, /\+0\.01/);
  assert.match(tooltip.innerHTML, /0\.00/);
  assert.equal(JSON.stringify(data), original);
}
''')

    def test_response_durations_and_fractional_absolute_arrival_evidence(self):
        self.run_node(r'''
for (const flexible of [false, true]) {
  const ui = setup(flexible), data = fixture(flexible);
  data.rows[0].arrival = '2026-10-12T00:00:00.400+08:00';
  ui.window.test.daily(data);
  assert.match(rowHtml(ui.node('tdResults').innerHTML, 'ANZ'), /01:01:01/);
  assert.match(rowHtml(ui.node('tdResults').innerHTML, 'ANZ'), /12-10-2026 00:00:00 MYT/);
  ui.window.test.historical(data);
  const html = ui.node('tdResults').innerHTML;
  assert.match(html, /Median response \(HH:MM:SS\)/);
  assert.match(html, /P90 response \(HH:MM:SS\)/);
  assert.match(rowHtml(html, 'ANZ'), /01:01:01[\s\S]*02:02:02/);
  assert.match(rowHtml(html, 'CITI'), /00:00:00[\s\S]*00:01:01/);
  const pair = {shared_sessions: 1, wins: 0, losses: 0, ties: 1, matched_quote_count: 1,
    price_difference_convention: 'A_MINUS_B', quote_time_difference_convention: 'A_MINUS_B',
    evidence: [{session_id: '20261011-01', shared_count: 1, advantage: 0,
      time_gap_seconds: .4, quote_time_difference_seconds: 0}]};
  let evidence = ui.window.test.pairwiseEvidenceHtml(pair, 'ANZ', 'CITI');
  assert.match(evidence, /No average timing difference/);
  assert.doesNotMatch(evidence, /quoted .* (?:earlier|later) on average/);
  pair.evidence[0].quote_time_difference_seconds = -.4;
  evidence = ui.window.test.pairwiseEvidenceHtml(pair, 'ANZ', 'CITI');
  assert.match(evidence, /less than 1s earlier/);
  assert.doesNotMatch(evidence, /quoted 0s/);
}
''')

    def test_pairwise_raw_differences_do_not_change_rfq_outcomes_or_tolerance(self):
        self.run_node(r'''
const ui = setup(false), data = fixture(false);
const pair = {shared_sessions: 3, wins: 1, losses: 1, ties: 1, matched_quote_count: 7,
  median_advantage: .005, mean_advantage: -.005,
  raw_median_advantage: '0.00496', raw_mean_advantage: '-0.00496',
  price_difference_convention: 'A_MINUS_B', quote_time_difference_convention: 'A_MINUS_B',
  evidence: [{session_id: '20261011-01', shared_count: 7, advantage: .005, raw_advantage: '0.00496',
    matched_quotes: [{label: 'Jan27 · 72/67', advantage: .001, raw_advantage: '0.0010000000000000000001',
      a: {premium: 5.005, raw_premium: '5.00496'}, b: {premium: 5.003, raw_premium: '5.00396'}}]}]};
const html = ui.window.test.pairwiseEvidenceHtml(pair, 'ANZ', 'CITI');
assert.match(html, /1 won · 1 lost · 1 tied/);
assert.doesNotMatch(html, /[+-]0\.01|5\.01/);
assert.match(html, /data-tone="dearer"/);
pair.evidence[0].matched_quotes[0].raw_advantage = '0.001';
assert.match(ui.window.test.pairwiseEvidenceHtml(pair, 'ANZ', 'CITI'), /data-tone="tie"/);
for (const mode of ['median', 'mean']) {
  data.pairwise = {ANZ: {CITI: pair}};
  ui.window.test.setSubview('pairwise');
  // Set the existing metric mode through the evaluated closure, without controls.
  const matrixSource = source.replace("activePairwiseMode = 'winrate'", "activePairwiseMode = '" + mode + "'");
  assert(matrixSource.length > 0);
}
''')

    def test_decimal_rounding_has_no_epsilon_or_intermediate_quantization(self):
        self.run_node(r'''
const ui = setup(false), api = ui.window.test;
for (const [value, expected] of [['0.0049999999999999999999', '0.00'],
  ['0.005', '0.01'], ['-0.005', '-0.01'], ['5.00496', '5.00'], ['5.005', '5.01'],
  ['4.96e-3', '0.00'], ['9.999999999999999999999', '10.00'], ['0', '0.00']]) {
  assert.equal(api.num(value), expected, value);
}
assert.equal(api.signed('0.00496'), '0.00');
assert.equal(api.signed('-0.00496'), '0.00');
''')

    def test_existing_control_inventory_has_no_new_aggregation_switch(self):
        self.run_node(r'''
for (const flexible of [false, true]) {
  const ui = setup(flexible), data = fixture(flexible);
  ui.window.test.historical(data);
  const html = ui.node('tdResults').innerHTML;
  assert.deepEqual([...html.matchAll(/data-subview="([^"]+)"/g)].map(m => m[1]),
    ['rankings', 'distribution', 'pairwise']);
  assert.doesNotMatch(html, /<(?:button|select|input)[^>]*(?:weighting|aggregation|pooled|quote-weight)/i);
  assert(![...ui.nodes.keys()].some(id => /Weighting|Aggregation|Pooled/i.test(id)));
}
''')


if __name__ == '__main__':
    unittest.main()
