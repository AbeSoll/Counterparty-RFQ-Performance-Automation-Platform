"""Node-based regression proof for historical controls and price evidence markup."""
from pathlib import Path
import shutil
import subprocess
import unittest


ROOT = Path(__file__).resolve().parents[1]
HARNESS = r'''
const assert = require('node:assert/strict'), fs = require('node:fs'), vm = require('node:vm');
const path = require('node:path'), root = process.argv[1];
const source = fs.readFileSync(path.join(root, 'web/treasury_dashboard.js'), 'utf8');
function dashboard(search = '') {
  const nodes = new Map(), requests = [], chartCalls = [], boxCalls = [];
  class Element {
    constructor(id) {
      this.id = id; this.value = ''; this.textContent = ''; this.title = '';
      this.hidden = false; this.disabled = false; this.options = []; this.attrs = {};
      this.handlers = {}; this.style = {}; this.dataset = {}; this.html = ''; this.inputs = [];
      const classes = new Set();
      this.classList = {toggle(c, on) {on ? classes.add(c) : classes.delete(c);},
        contains: c => classes.has(c), add: c => classes.add(c), remove: c => classes.delete(c)};
      this.parentElement = {hidden: false, clientWidth: 800, textContent: '', insertAdjacentHTML() {}};
    }
    set innerHTML(html) {
      this.html = html;
      if (html.includes('<option')) {
        this.options = [...html.matchAll(/<option value="([^"]*)"[^>]*>(.*?)<\/option>/gs)]
          .map(m => ({value: m[1], textContent: m[2]}));
        this.value = this.options[0]?.value || '';
      }
      for (const m of html.matchAll(/<select[^>]*id="([^"]+)"[^>]*>(.*?)<\/select>/gs)) {
        node(m[1]).innerHTML = m[2];
      }
      this.inputs = [...html.matchAll(/<input[^>]*data-history-session-id="([^"]+)"[^>]*>/gs)].map(m => {
        const input = new Element('checkbox-' + m[1]);
        input.dataset.historySessionId = m[1]; input.parentElement = this;
        return input;
      });
    }
    get innerHTML() {return this.html;}
    get selectedOptions() {return this.options.filter(o => o.value === this.value);}
    setAttribute(key, value) {this.attrs[key] = String(value);}
    getAttribute(key) {return this.attrs[key] ?? null;}
    removeAttribute(key) {delete this.attrs[key];}
    addEventListener(type, fn) {(this.handlers[type] ||= []).push(fn);}
    fire(type, target = this) {
      for (const fn of this.handlers[type] || []) fn({target});
      return new Promise(resolve => setImmediate(resolve));
    }
    querySelector() {return null;}
    querySelectorAll(selector) {return selector === '[data-history-session-id]' ? this.inputs : [];}
    replaceChildren() {this.html = '';}
    contains(child) {return this.inputs.includes(child);}
    focus() {document.activeElement = this;}
  }
  function node(id) {if (!nodes.has(id)) nodes.set(id, new Element(id)); return nodes.get(id);}
  const document = {getElementById: node, querySelectorAll: () => [],
    documentElement: {getAttribute: () => 'light'}};
  const location = {search, href: 'http://localhost/analytics' + search};
  const window = {location, history: {replaceState(_state, _unused, url) {
    const parsed = new URL(url, location.href); location.href = parsed.href; location.search = parsed.search;
  }}};
  class Chart {
    constructor(canvas, config) {this.canvas = canvas; this.data = config.data; this.config = config;
      chartCalls.push({id: canvas.id, ...config});}
    destroy() {}
  }
  window.Chart = Chart;
  const context = {window, document, Chart, URL, URLSearchParams, console,
    RFQDates: require(path.join(root, 'web/date_format.js')),
    RFQStructureSorting: require(path.join(root, 'web/structure_sorting.js')),
    getComputedStyle: () => ({getPropertyValue: () => '#0284c7'}),
    ResizeObserver: class {observe() {} disconnect() {}},
    fetch: async url => {
      requests.push({url, metric: window.test.metric(), premiumHidden: node('tdMetricPremium').hidden,
        badge: node('tdContext').textContent, title: node('tdContextChip').title});
      return {ok: true, json: async () => context.response};
    }};
  const expose = `window.test = {historical, pairwiseEvidenceHtml, exportVisibleCsv,
    metric: () => activeMetric, setMetric: value => activeMetric = value,
    setSubview: value => activeHistorySubView = value};
    renderBoxPlotCanvas = (...args) => window.boxCalls.push(args);`;
  window.boxCalls = boxCalls;
  vm.runInNewContext(source.slice(0, source.lastIndexOf('})();')) + expose + '})();', context);
  return {window, node, nodes, context, requests, chartCalls, boxCalls};
}
function session(flexible = false) {
  const base = {session_id: '20261011-01', date: '2026-10-11', rfq_t: '16:00:00',
    tenors: ['Jan27'], bands: ['-5']};
  return flexible ? {...base, structure_schema_version: 2,
    delivery_periods: [{period_id: 'jan', label: 'Jan27', delivery_months: ['2027-01'], monthly_quantities_bbl: ['100000']}],
    requested_structures: [{structure_id: 'spread', period_id: 'jan', product: 'BRENT_APO_PUT_SPREAD',
      buy_put_strike: '72', sell_put_strike: '62'}]} : base;
}
function result(flexible = false) {
  const row = {cp: 'ANZ', isda_category: 'ISDA', source: 'Quoted', premium: 1.2,
    delta: -.1, raw_delta: '-0.123456789', delta_best: 0, raw_delta_best: '0',
    samples: 1, best_samples: 1, premium_samples: 1, seconds: 300, median_seconds: 300, p90_seconds: 300};
  const dist = {n: 1, min: -.1, q1: -.1, median: -.1, q3: -.1, max: -.1, iqr: 0,
    outliers: [], points: [-.1], is_box_eligible: false};
  return {rfqs: 1, rows: [{...row, distribution_bbg: dist, distribution_best: {...dist, points: [0], median: 0}}],
    observations: [{...row, session_id: '20261011-01', date: '2026-10-11'}],
    premium_comparable: false, premium_unavailable_reason: 'Blocked historical premium reason',
    structure_schema_version: flexible ? 2 : 1, pairwise: {}, active_pairwise_cps: ['ANZ'],
    history_scope: {excluded_other_type_sessions: 2}, structure_choices: [{key: 'exact', label: 'Jan27 · 72/62 · 100,000 bbl/month'}],
    selected_structure_key: 'exact', scope: {tenor: 'Jan27', band: '-5'}, manual_datasets: [],
    available_sessions: [session(flexible)], selected_session_ids: ['20261011-01'],
    benchmark: {premium: null, atm_strike: null, lower_strike: null, timestamp: null}};
}
'''


@unittest.skipUnless(shutil.which('node'), 'Node.js is required for frontend unit tests')
class HistoricalControlsUiTests(unittest.TestCase):
    def run_node(self, script):
        completed = subprocess.run(
            [shutil.which('node'), '-e', HARNESS + '\n(async () => {\n' + script
             + '\n})().catch(error => {console.error(error); process.exitCode = 1;});', str(ROOT)],
            capture_output=True, text=True, encoding='utf-8', timeout=30,
        )
        self.assertEqual(completed.returncode, 0, completed.stdout + completed.stderr)

    def test_historical_price_table_formats_original_aggregate_once(self):
        self.run_node(r'''
const ui=dashboard(),data=result(true);
data.rows[0].delta=.005;data.rows[0].raw_delta='0.00496';
ui.window.test.historical(data);
const html=ui.node('tdResults').innerHTML;
assert(html.includes('>0.00</span>'));
assert(!html.includes('>+0.01</span>'));
assert.equal(data.rows[0].delta,.005); // Never mutate the server result.
const chart=ui.chartCalls.find(c=>c.id==='tdPrices');
assert.equal(chart.data.datasets[0].data[0],.00496);
''')

    def test_presets_default_to_session_month_and_preserve_selection_across_views(self):
        self.run_node(r'''
for (const flexible of [false, true]) {
  const ui = dashboard('?view=history');
  const sessions = [session(flexible), {...session(flexible), session_id:'20261010-01'}];
  ui.context.response = {...result(flexible), available_sessions:sessions};
  await ui.window.TreasuryDashboard.render(session(flexible));
  let params = new URL(ui.requests.at(-1).url, 'http://localhost').searchParams;
  assert.equal(params.get('period'), 'monthly'); assert.equal(params.get('month'), '2026-10');
  assert.equal(ui.node('tdPeriodPanel').hidden, false);
  assert.equal(ui.node('tdPeriodMonthField').hidden, false);
  assert.equal(ui.node('tdFromField').hidden, true);
  assert.doesNotMatch(ui.node('analyticsTab').innerHTML, /tdHistorySession/);
  const checkbox = ui.node('tdHistoryRfqList').inputs[1]; checkbox.checked = false;
  ui.node('tdHistoryRfqList').scrollTop = 37; checkbox.focus();
  await ui.node('tdHistoryRfqList').fire('change', checkbox);
  assert.equal(ui.node('tdHistoryRfqList').inputs[1], checkbox);
  assert.equal(ui.context.document.activeElement, checkbox);
  assert.equal(ui.node('tdHistoryRfqList').scrollTop, 37);
  for (const subview of ['rankings', 'distribution', 'pairwise']) {
    ui.window.test.setSubview(subview);
    await ui.window.TreasuryDashboard.render();
    params = new URL(ui.requests.at(-1).url, 'http://localhost').searchParams;
    assert.equal(params.get('session_ids'), '20261011-01');
  }
  for (const scope of ['mtd','ytd','custom']) {
    ui.node('tdPeriodScope').value = scope;
    await ui.node('tdPeriodScope').fire('change');
    params = new URL(ui.requests.at(-1).url, 'http://localhost').searchParams;
    assert.equal(params.get('period'), scope); assert.equal(params.has('session_ids'), false);
    assert.equal(ui.node('tdPeriodAsOfField').hidden, scope === 'custom');
    assert.equal(ui.node('tdFromField').hidden, scope !== 'custom');
    if (scope !== 'custom') assert.equal(params.get('date_to'), '2026-10-11');
  }
  ui.node('tdScope').value = 'daily'; await ui.node('tdScope').fire('change');
  assert.equal(ui.node('tdPeriodPanel').hidden, true);
  params = new URL(ui.requests.at(-1).url, 'http://localhost').searchParams;
  assert.equal(params.get('scope'), 'daily'); assert.equal(params.has('period'), false);
}
''')

    def test_empty_selection_never_requests_or_displays_all_rfqs(self):
        self.run_node(r'''
const ui = dashboard('?view=history'); ui.context.response = result(true);
await ui.window.TreasuryDashboard.render(session(true));
const checkbox = ui.node('tdHistoryRfqList').inputs[0]; checkbox.checked = false;
const count = ui.requests.length;
await ui.node('tdHistoryRfqList').fire('change', checkbox);
assert.equal(ui.requests.length, count);
assert.match(ui.node('tdResults').innerHTML, /No RFQs selected/);
assert.equal(ui.node('tdMethodBody').innerHTML, '');
assert.equal(ui.node('tdHistorySelectionLabel').textContent, 'No RFQs selected');
await ui.node('tdHistorySelectAll').fire('click');
assert.equal(ui.requests.length, count+1);
assert.match(ui.node('tdStatus').textContent, /^Updated /);
''')

    def test_mode_filter_does_not_renumber_the_main_session_picker_label(self):
        self.run_node(r'''
const ui=dashboard('?view=history');
const selected={...session(true),session_id:'20261011-02',exercise_sequence:2};
ui.context.response={...result(true),available_sessions:[selected]};
ui.context.rfqDropdownLabel=s=>`${s.date} RFQ ${s.display_sequence||s.exercise_sequence}`;
ui.window.RFQSessionDropdown={withDisplaySequences:()=>{throw Error('Do not renumber a filtered catalogue');}};
await ui.window.TreasuryDashboard.render(selected);
assert.match(ui.node('tdHistoryRfqList').textContent+ui.node('tdHistoryRfqList').innerHTML,/RFQ 2/);
''')

    def test_period_change_discards_stale_response_and_rejects_invalid_range(self):
        self.run_node(r'''
const ui = dashboard('?view=history'); ui.context.response = result(true);
await ui.window.TreasuryDashboard.render(session(true));
let release; const gate = new Promise(resolve => release=resolve);
const fetch = ui.context.fetch;
ui.context.fetch = async url => { const response=await fetch(url); await gate; return response; };
const stale = ui.window.TreasuryDashboard.render();
ui.node('tdPeriodMonth').value = '2026-09';
await ui.node('tdPeriodMonth').fire('input');
release(); await stale;
assert.equal(ui.node('tdResults').innerHTML, '');
assert.doesNotMatch(ui.node('tdStatus').textContent, /^Updated /);
ui.context.fetch = fetch;
await ui.node('tdPeriodMonth').fire('change');
assert.equal(new URL(ui.requests.at(-1).url,'http://localhost').searchParams.get('month'), '2026-09');
ui.node('tdPeriodScope').value='custom'; ui.node('tdFrom').value='2026-10-20'; ui.node('tdTo').value='2026-10-01';
const count=ui.requests.length; await ui.node('tdPeriodScope').fire('change');
assert.equal(ui.requests.length, count);
assert.match(ui.node('tdResults').innerHTML, /From on or before To/);
''')

    def test_reference_metadata_never_adds_controls_or_requests(self):
        self.run_node(r'''
assert.doesNotMatch(source, /tdReconcile|reconcile_source|manual_reconciliation|Excel|workbook/i);
for (const flexible of [false, true]) {
  for (const view of ['history', 'daily']) {
    const ui = dashboard(`?view=${view}&from=2026-10-01&to=2026-10-11&reconcile_source=${'c'.repeat(64)}`);
    const reference = {source_sha256: 'c'.repeat(64), source_file: 'AUDIT_ONLY<&>.xlsx',
      sheet: 'Audit reference', records: 1};
    ui.context.response = {...result(flexible), manual_datasets: [reference]};
    await ui.window.TreasuryDashboard.render(session(flexible));
    assert.equal(ui.requests.length, 1);
    const params = new URL(ui.requests[0].url, 'http://localhost').searchParams;
    assert.equal(params.get('scope'), view);
    assert(!params.has('reconcile_source'));
    assert.equal(params.has(view === 'history' ? 'structure_key' : 'structure_id'), flexible);
    assert.equal(ui.node('tdExactScopeField').hidden, !flexible || view !== 'history');
    assert(![...ui.nodes.keys()].some(id => /Reconcile|AnalyticsWarning/.test(id)));
    for (const id of ['analyticsTab', 'tdResults', 'tdMethodBody', 'tdContext']) {
      const text = ui.node(id).innerHTML + ui.node(id).textContent;
      assert.doesNotMatch(text, /Analysis basis|Excel|workbook|Audit reference|AUDIT_ONLY|reconcil/i);
    }
    if (view === 'history') {
      assert.match(ui.node('analyticsTab').innerHTML, /<details id="tdMoreFilters"/);
      assert.match(ui.node('analyticsTab').innerHTML, /Choose RFQs/);
      assert.doesNotMatch(ui.node('analyticsTab').innerHTML, /tdHistorySession/);
      assert.match(ui.node('tdResults').innerHTML, /Historical Counterparty Performance Breakdown/);
      assert.match(ui.node('tdResults').innerHTML, /Equal per RFQ/);
    }
  }
}
''')

    def test_history_filters_metrics_and_pairwise_ignore_reference_metadata(self):
        self.run_node(r'''
for (const flexible of [false, true]) {
  const ui = dashboard('?view=history&from=2026-10-01&to=2026-10-11');
  ui.context.response = {...result(flexible), manual_datasets: [{source_file: 'AUDIT_ONLY.xlsx'}],
    available_sessions: [session(flexible), {...session(flexible), session_id:'20261010-01'}], active_pairwise_cps: ['ANZ', 'BNP'],
    pairwise: {ANZ: {BNP: {shared_sessions: 1, wins: 1, losses: 0, ties: 0, win_rate_pct: 100,
      price_difference_convention: 'A_MINUS_B', matched_quote_count: 1, median_advantage: '-0.1'}}}};
  await ui.window.TreasuryDashboard.render(session(flexible));
  assert.match(ui.node('tdHistoryRfqList').innerHTML, /20261011-01/);
  const removed = ui.node('tdHistoryRfqList').inputs[1]; removed.checked = false;
  await ui.node('tdHistoryRfqList').fire('change', removed);
  assert.equal(ui.requests.length, 2);
  let params = new URL(ui.requests.at(-1).url, 'http://localhost').searchParams;
  assert.equal(params.get('session_ids'), '20261011-01');
  assert.equal(params.has('structure_key'), flexible);
  if (flexible) assert.equal(params.get('structure_key'), 'exact');
  else {assert.equal(params.get('tenor'), 'Jan27'); assert.equal(params.get('band'), '-5');}
  const requestsBeforeMetric = ui.requests.length;
  await ui.node('tdMetricBest').fire('click');
  assert.equal(ui.requests.length, requestsBeforeMetric);
  assert.equal(ui.window.test.metric(), 'best');
  assert.match(ui.node('tdResults').innerHTML, /Mean Δ vs Best/);
  ui.window.test.setSubview('pairwise');
  await ui.window.TreasuryDashboard.render();
  assert.equal(ui.node('tdMetricField').hidden, true);
  assert.match(ui.node('tdResults').innerHTML, /Quote Evidence Inspector/);
  assert.match(ui.node('tdResults').innerHTML, /data-pair-a="ANZ"/);
  assert.equal(ui.node('tdHistorySelectionLabel').textContent, '1 of 2 RFQs');
  ui.node('tdFrom').value = '2026-10-02';
  await ui.node('tdFrom').fire('change');
  params = new URL(ui.requests.at(-1).url, 'http://localhost').searchParams;
  assert.equal(params.get('from'), '2026-10-02');
  assert.equal(params.get('to'), '2026-10-11');
  assert(!params.has('session_ids'));
  if (flexible) assert.equal(params.get('structure_key'), '');
  assert.equal(ui.node('tdHistorySelectionLabel').textContent, 'All 2 RFQs');
  assert(ui.requests.every(request => !new URL(request.url, 'http://localhost').searchParams.has('reconcile_source')));
}
''')

    def test_history_with_missing_or_empty_reference_metadata_renders_normally(self):
        self.run_node(r'''
for (const flexible of [false, true]) {
  for (const metadata of [undefined, [], null]) {
    const ui = dashboard('?view=history&from=2026-10-01&to=2026-10-11');
    ui.context.response = result(flexible);
    if (metadata === undefined) delete ui.context.response.manual_datasets;
    else ui.context.response.manual_datasets = metadata;
    await ui.window.TreasuryDashboard.render(session(flexible));
    assert.match(ui.node('tdStatus').textContent, /^Updated /);
    assert.match(ui.node('tdResults').innerHTML, /Mean Δ vs BBG/);
    assert.match(ui.node('tdMethodBody').innerHTML, /Equal per RFQ/);
    assert(!ui.nodes.has('tdAnalyticsWarning'));
    assert.doesNotMatch(ui.node('analyticsTab').innerHTML, /Restart the RFQ server/);
    assert.equal(ui.requests.length, 1);
  }
}
''')

    def test_empty_history_and_request_failures_recover_without_reference_controls(self):
        self.run_node(r'''
for (const flexible of [false, true]) {
  const ui = dashboard('?view=history&from=2026-10-01&to=2026-10-11');
  const empty = {...result(flexible), rfqs: 0, rows: [], observations: [], active_pairwise_cps: [],
    available_sessions: [], structure_choices: [], selected_structure_key: '',
    manual_datasets: [{source_file: 'AUDIT_ONLY.xlsx'}]};
  ui.context.response = empty;
  await ui.window.TreasuryDashboard.render(session(flexible));
  assert.match(ui.node('tdStatus').textContent, /^Updated /);
  assert.match(ui.node('tdResults').innerHTML, /No eligible price observations are available/);
  assert.match(ui.node('tdHistoryRfqList').innerHTML, /No saved RFQs/);
  if (flexible) assert.equal(ui.node('tdExactScope').innerHTML, '<option value="">All structures</option>');
  for (const failure of ['api', 'http', 'network']) {
    if (failure === 'api') ui.context.response = {error: 'History unavailable <scope>'};
    const fetch = ui.context.fetch;
    if (failure === 'http') ui.context.fetch = async () => ({ok: false, json: async () => ({})});
    if (failure === 'network') ui.context.fetch = async () => {throw Error('Network unavailable <scope>');};
    await ui.window.TreasuryDashboard.render();
    assert.match(ui.node('tdStatus').textContent, /^Error: /);
    const html = ui.node('tdResults').innerHTML;
    assert.match(html, /role="alert"/);
    assert.match(html, failure === 'http' ? /Analytics request failed/ : /unavailable &lt;scope&gt;/);
    assert(!html.includes('<scope>'));
    assert.equal(ui.node('tdMethodBody').innerHTML, '');
    assert(![...ui.nodes.keys()].some(id => /Reconcile|AnalyticsWarning/.test(id)));
    ui.context.fetch = fetch;
    ui.context.response = result(flexible);
    await ui.window.TreasuryDashboard.render();
    assert.match(ui.node('tdStatus').textContent, /^Updated /);
    assert.match(ui.node('tdResults').innerHTML, /Mean Δ vs BBG/);
  }
  assert(ui.requests.every(request => !new URL(request.url, 'http://localhost').searchParams.has('reconcile_source')));
}
''')

    def test_history_loading_clears_old_results_and_keeps_normal_controls(self):
        self.run_node(r'''
const ui = dashboard('?view=history&from=2026-10-01&to=2026-10-11');
ui.context.response = {...result(true), manual_datasets: [{source_file: 'AUDIT_ONLY.xlsx'}],
  available_sessions: [session(true)]};
await ui.window.TreasuryDashboard.render(session(true));
let release;
const gate = new Promise(resolve => release = resolve), fetch = ui.context.fetch;
ui.context.fetch = async url => {const response = await fetch(url); await gate; return response;};
const pending = ui.window.TreasuryDashboard.render();
assert.equal(ui.node('tdStatus').textContent, 'Loading…');
assert.equal(ui.node('tdResults').innerHTML, '');
assert.equal(ui.node('tdMethodBody').innerHTML, '');
assert.equal(ui.node('tdExactScopeField').hidden, false);
assert.equal(ui.node('tdMoreFilters').hidden, false);
assert.equal(ui.node('tdHistorySelectionLabel').textContent, 'All 1 RFQs');
assert.equal(ui.node('tdFrom').value, '2026-10-01');
assert.equal(ui.node('tdTo').value, '2026-10-11');
assert(![...ui.nodes.keys()].some(id => /Reconcile|AnalyticsWarning/.test(id)));
release(); await pending;
assert.match(ui.node('tdStatus').textContent, /^Updated /);
assert.match(ui.node('tdResults').innerHTML, /Mean Δ vs BBG/);
assert(!new URL(ui.requests.at(-1).url, 'http://localhost').searchParams.has('reconcile_source'));
''')

    def test_reference_metadata_does_not_change_normal_csv_export(self):
        self.run_node(r'''
const ui = dashboard('?view=history');
ui.context.response = {...result(true), manual_datasets: [{source_file: 'AUDIT_ONLY.xlsx'}],
  records: [{cp: 'REFERENCE_ONLY', premium_final: '123.456789'}]};
await ui.window.TreasuryDashboard.render(session(true));
const rows = [['Counterparty', 'Mean Δ vs BBG'], ['ANZ', '-0.12']]
  .map(values => ({cells: values.map(innerText => ({innerText}))}));
let csv, filename, clicks = 0, revoked;
ui.context.document.querySelector = () => ({querySelectorAll: () => rows});
ui.context.document.createElement = () => ({click() {clicks++; filename = this.download;}, remove() {}});
ui.context.document.body = {appendChild() {}};
ui.context.Blob = class {constructor(parts) {csv = parts.join('');}};
ui.context.URL = {createObjectURL: () => 'blob:history', revokeObjectURL: url => revoked = url};
ui.context.setTimeout = fn => fn();
ui.window.test.exportVisibleCsv();
assert.equal(clicks, 1);
assert.match(filename, /^treasury-analytics-history-\d{4}-\d{2}-\d{2}\.csv$/);
assert.match(csv, /"Mode","history"/);
assert.match(csv, /"Counterparty","Mean Δ vs BBG"\r\n"ANZ","-0.12"/);
assert.doesNotMatch(csv, /REFERENCE_ONLY|AUDIT_ONLY|Analysis basis|reconcil|Workbook records/i);
assert.equal(revoked, 'blob:history');
ui.context.response = {error: 'History unavailable'};
await ui.window.TreasuryDashboard.render();
ui.window.test.exportVisibleCsv();
assert.equal(clicks, 1);
''')

    def test_atm_and_flexible_history_reset_premium_before_fetch_and_render(self):
        self.run_node(r'''
for (const flexible of [false, true]) {
  const ui = dashboard('?view=history&metric=premium&from=2026-10-01&to=2026-10-11');
  ui.context.response = result(flexible);
  await ui.window.TreasuryDashboard.render(session(flexible));
  assert.equal(ui.requests[0].metric, 'bbg');
  assert.equal(ui.requests[0].premiumHidden, true);
  assert.equal(ui.window.test.metric(), 'bbg');
  assert.equal(ui.node('tdMetricPremium').hidden, true);
  assert.equal(ui.node('tdMetricPremium').disabled, true);
  assert.equal(ui.node('tdMetricHint').hidden, true);
  assert.equal(ui.node('tdMetricHint').textContent, '');
  assert.equal(ui.node('tdMetricBbg').getAttribute('aria-pressed'), 'true');
  assert.equal(new URL(ui.window.location.href).searchParams.get('metric'), 'bbg');
  assert.match(ui.node('tdResults').innerHTML, /Mean Δ vs BBG/);
  const params = new URL(ui.requests[0].url, 'http://localhost').searchParams;
  assert.equal(params.get('scope'), 'history');
  assert.equal(params.has('structure_key'), flexible);
  assert.equal(params.has('tenor'), !flexible);
  ui.window.test.setMetric('premium');
  ui.window.test.historical(ui.context.response); // direct/cached renderer also defends stale selection
  assert.equal(ui.window.test.metric(), 'bbg');
  ui.node('tdMetricPremium').fire('click');
  assert.equal(ui.window.test.metric(), 'bbg');
}
''')

    def test_history_badge_keeps_accessible_date_and_exact_structure_context(self):
        self.run_node(r'''
for (const flexible of [false, true]) {
  const ui = dashboard('?view=history&from=2026-10-01&to=2026-10-11');
  ui.context.response = result(flexible);
  await ui.window.TreasuryDashboard.render(session(flexible));
  const chip = ui.node('tdContextChip'), label = flexible ? 'Flexible' : 'ATM';
  assert.equal(ui.node('tdContext').textContent, label);
  assert.equal(ui.requests[0].badge, label);
  assert.match(chip.title, /01-10-2026 to 11-10-2026/);
  assert.match(chip.title, flexible ? /Jan27 · 72\/62 · 100,000 bbl\/month/ : /Jan27 · USD5\/bbl wide/);
  assert.match(chip.title, /2 RFQ\(s\) of the other type excluded/);
  assert.equal(chip.getAttribute('aria-label'), chip.title);
  assert.equal(chip.getAttribute('tabindex'), '0');
}
''')

    def test_supported_history_metrics_keep_raw_values_samples_and_sample_details(self):
        self.run_node(r'''
for (const flexible of [false, true]) {
  const ui = dashboard('?view=history&metric=best');
  ui.context.response = result(flexible);
  await ui.window.TreasuryDashboard.render(session(flexible));
  assert.equal(ui.window.test.metric(), 'best');
  let bars = ui.chartCalls.filter(c => c.id === 'tdPrices').at(-1);
  assert.equal(bars.data.datasets[0].data[0], 0);
  assert.equal(bars.data.labels[0], 'ANZ (n=1)');
  assert.match(ui.node('tdResults').innerHTML, /Mean Δ vs Best/);
  ui.node('tdMetricBbg').fire('click');
  bars = ui.chartCalls.filter(c => c.id === 'tdPrices').at(-1);
  assert.equal(bars.data.datasets[0].data[0], -.123456789);
  assert.equal(ui.node('tdMetricBbg').getAttribute('aria-pressed'), 'true');
  assert.match(ui.node('tdResults').innerHTML, /Early sample \(&lt;5 RFQs\)/);
  ui.window.test.setSubview('distribution'); ui.window.test.historical(ui.context.response);
  const html = ui.node('tdResults').innerHTML;
  assert.match(html, /Strip Plot \(n&lt;5\)/);
  assert.match(html, /prevent misleading quartile interpretation/);
  assert.equal(ui.boxCalls.at(-1)[2], false); assert.equal(ui.boxCalls.at(-1)[3], false);
  if (flexible) assert.match(html, /coverage may differ/);
}
''')

    def test_history_removes_duplicate_paragraphs_and_premium_shortcut_but_keeps_coverage_failure(self):
        self.run_node(r'''
for (const flexible of [false, true]) {
  const ui = dashboard('?view=history');
  ui.context.response = result(flexible);
  ui.context.response.rows[0].delta = null; ui.context.response.rows[0].raw_delta = null;
  ui.context.response.observations[0].delta = null; ui.context.response.observations[0].raw_delta = null;
  ui.context.response.premium_comparable = true;
  await ui.window.TreasuryDashboard.render(session(flexible));
  let html = ui.node('tdResults').innerHTML;
  assert.match(html, /quoted CP\/RFQ records are available/);
  assert.match(html, /none are eligible for Bloomberg comparison/);
  assert.match(html, /deployment-warning/);
  assert(!html.includes('RFQs only.')); assert(!html.includes('Limited history: fewer than five'));
  assert(!html.includes('data-switch-metric="premium"')); assert(!html.includes('Blocked historical premium reason'));
  ui.node('tdMetricBest').fire('click');
  assert.match(ui.node('tdResults').innerHTML, /Mean Δ vs Best/);
}
''')

    def test_daily_controls_badge_and_premium_survive_history_round_trip(self):
        self.run_node(r'''
for (const flexible of [false, true]) {
  const ui = dashboard('?view=daily&metric=premium');
  ui.context.response = result(flexible);
  await ui.window.TreasuryDashboard.render(session(flexible));
  const expected = `${flexible ? 'Flexible' : 'Standard / ATM'} · RFQ 11102026-01 · 11-10-2026 (16:00:00 MYT)`;
  assert.match(ui.node('tdStatus').textContent, /^Updated /);
  assert.equal(ui.node('tdContext').textContent, expected);
  assert.equal(ui.window.test.metric(), 'premium');
  assert.equal(ui.node('tdMetricPremium').hidden, false);
  assert.equal(ui.node('tdMetricPremium').disabled, false);
  assert.match(ui.node('analyticsTab').innerHTML, /<option value="daily">Selected RFQ<\/option>/);
  assert.match(ui.node('tdResults').innerHTML, /Selected RFQ ·/);
  assert.match(ui.node('tdResults').innerHTML, /Direct Quoted Premiums by Counterparty/);
  ui.node('tdScope').value = 'history'; await ui.window.TreasuryDashboard.render();
  assert.equal(ui.requests.at(-1).metric, 'bbg');
  ui.node('tdScope').value = 'daily'; await ui.window.TreasuryDashboard.render();
  assert.equal(ui.node('tdContext').textContent, expected);
  assert.equal(ui.node('tdContextChip').title, 'Active RFQ details');
  assert.equal(ui.node('tdContextChip').getAttribute('tabindex'), null);
  assert.equal(ui.node('tdContextChip').getAttribute('aria-label'), null);
  assert.equal(ui.node('tdMetricPremium').hidden, false);
  ui.node('tdMetricPremium').fire('click'); assert.equal(ui.window.test.metric(), 'premium');
  ui.node('tdMetricBbg').fire('click'); assert.equal(ui.window.test.metric(), 'bbg');
  ui.node('tdMetricBest').fire('click'); assert.equal(ui.window.test.metric(), 'best');
  ui.context.response.rows[0].delta = null; ui.context.response.rows[0].raw_delta = null;
  ui.node('tdMetricBbg').fire('click');
  assert.match(ui.node('tdResults').innerHTML, /data-switch-metric="premium"/);
}
''')

    def test_pairwise_price_hooks_use_unrounded_differences_and_exact_structure_prices(self):
        self.run_node(r'''
const ui = dashboard();
const quote = (label, advantage, a, b) => ({label, advantage,
  a: {premium: a, quoted_at: '2026-10-11T16:05:00+08:00'},
  b: {premium: b, quoted_at: '2026-10-11T16:10:00+08:00'}});
const quotes = [quote('Jan27 · 72/62', '-0.0011', '1.0000', '1.0011'),
  quote('Feb27 · 72/62', '0.0011', '1.0011', '1.0000'),
  quote('Mar27 · 72/62', '0', '1.0', '1.0'), quote('Q127 · 72/62', null, '1.0', null)];
const row = {session_id: '20261011-01', advantage: '0.0011', shared_count: 4,
  structure_labels: quotes.map(q => q.label), matched_quotes: quotes,
  time_gap_seconds: 300, quote_time_difference_seconds: -300,
  max_abs_gap_seconds: 300, timestamp_coverage: {matched: 4, total: 4}};
const pair = {price_difference_convention: 'A_MINUS_B', shared_sessions: 1,
  quote_time_difference_convention: 'A_MINUS_B',
  matched_quote_count: 4, wins: 1, losses: 0, ties: 0,
  median_advantage: '-0.0011', mean_advantage: '0.0011', evidence: [row]};
const render = pair => ui.window.test.pairwiseEvidenceHtml(pair, 'ANZ', 'BNP');
const html = render(pair);
assert.match(html, /Median price difference<\/span><strong class="pbi-price-difference" data-tone="cheaper"/);
assert.match(html, /Mean price difference<\/span><strong class="pbi-price-difference" data-tone="dearer"/);
assert.match(html, /data-label="Price difference: A − B"><span class="pbi-price-difference" data-tone="dearer"/);
const cards = [...html.matchAll(/<article class="pbi-quote-observation">(.*?)<\/article>/gs)].map(m => m[1]);
assert.equal(cards.length, 4);
for (const card of cards) assert.match(card, /<strong class="pbi-quote-structure">/);
assert.match(cards[0], /pbi-price-difference" data-tone="cheaper"/);
assert.match(cards[1], /pbi-price-difference" data-tone="dearer"/);
assert.match(cards[2], /pbi-price-difference" data-tone="tie"/);
assert.match(cards[3], /pbi-price-difference" data-tone="unavailable"/);
const prices = card => [...card.matchAll(/<span class="pbi-quote-price"([^>]*)>/g)].map(m => m[1]);
assert.match(prices(cards[0])[0], /data-tone="cheaper"/); assert.match(prices(cards[0])[1], /data-tone="dearer"/);
assert.match(prices(cards[1])[0], /data-tone="dearer"/); assert.match(prices(cards[1])[1], /data-tone="cheaper"/);
assert(prices(cards[2]).every(attrs => attrs.includes('data-tone="tie"')));
assert(prices(cards[3]).every(attrs => !attrs.includes('data-tone=')));
assert.match(cards[0], /ANZ is cheaper than BNP/); assert.match(cards[1], /ANZ is more expensive than BNP/);
assert.match(cards[0], /ANZ has a lower premium than BNP/);
for (const match of html.matchAll(/<\w+ class="pbi-price-difference"[^>]+>/g)) {
  assert.match(match[0], /title="[^\"]*ANZ[^\"]*BNP[^\"]*USD\/bbl/);
  assert.match(match[0], /aria-label=/);
}
assert.match(html, /Early sample: fewer than 5 shared RFQs/);
assert.match(html, /not independent samples/);
assert.match(html, /<td data-label="Quote timing">ANZ quoted 5m 00s earlier on average<\/td>/);
assert.match(html, /<span>RFQ.A: 11-10-2026 16:05:00 MYT<\/span>/);
// 1.002 - 1.001 in binary floats is above 0.001; the exact backend tie wins.
const boundary = quote('Apr27 · 72/62', '0.001', '1.002', '1.001');
const boundaryHtml = render({...pair, evidence: [{...row, matched_quotes: [boundary]}]});
const boundaryCard = [...boundaryHtml.matchAll(/<article class="pbi-quote-observation">(.*?)<\/article>/gs)][0][1];
assert(prices(boundaryCard).every(attrs => attrs.includes('data-tone="tie"')));
const missingDifference = render({...pair, evidence: [{...row,
  matched_quotes: [quote('May27 · 72/62', null, '1.0', '1.2')]}]});
const missingCard = [...missingDifference.matchAll(/<article class="pbi-quote-observation">(.*?)<\/article>/gs)][0][1];
assert(prices(missingCard).every(attrs => !attrs.includes('data-tone=')));
for (const [value, tone] of [[-.001, 'tie'], [.001, 'tie'], [-.0009, 'tie'], [.0009, 'tie'],
  [-.0011, 'cheaper'], [.0011, 'dearer'], [null, 'unavailable'], ['', 'unavailable']]) {
  const output = render({...pair, median_advantage: value});
  assert.match(output,
    new RegExp('Median price difference</span><strong class="pbi-price-difference" data-tone="' + tone + '"'));
  if (tone === 'unavailable') assert.match(output, /data-tone="unavailable"[^>]*>— USD\/bbl<\/strong>/);
}
const escaped = ui.window.test.pairwiseEvidenceHtml(pair, 'ANZ"<', 'BNP&');
assert(!escaped.includes('ANZ"<')); assert(escaped.includes('ANZ&quot;&lt;'));
''')

    def test_pairwise_quote_timing_is_plain_language_and_version_safe(self):
        self.run_node(r'''
const ui = dashboard();
const row = {session_id: '20261001-01', advantage: .03, shared_count: 3,
  structure_labels: ["Q1'27 · 72/62"], quote_time_difference_seconds: 3009,
  time_gap_seconds: -3009, max_abs_gap_seconds: 3009,
  timestamp_coverage: {matched: 1, total: 3}, matched_quotes: [{label: "Q1'27 · 72/62",
    advantage: '.03', a: {premium: '1.5', quoted_at: '2026-10-01T17:00:09+08:00'},
    b: {premium: '1.47', quoted_at: '2026-10-01T16:10:00+08:00'}}]};
const pair = {price_difference_convention: 'A_MINUS_B', quote_time_difference_convention: 'A_MINUS_B',
  shared_sessions: 1, matched_quote_count: 3, wins: 0, losses: 1, ties: 0,
  median_advantage: .03, mean_advantage: .03, evidence: [row]};
const render = (value, changes = {}) => ui.window.test.pairwiseEvidenceHtml(
  {...pair, ...changes, evidence: [{...row, quote_time_difference_seconds: value}]}, 'BNP', 'SCBB/S');
for (const [value, text] of [[3009, 'BNP quoted 50m 09s later on average'],
  [-3009, 'BNP quoted 50m 09s earlier on average'], [0, 'No average timing difference'],
  ['3009', 'BNP quoted 50m 09s later on average'], [.2, 'BNP quoted less than 1s later on average'],
  [-.2, 'BNP quoted less than 1s earlier on average']]) {
  const html = render(value);
  assert(html.includes(`<td data-label="Quote timing">${text}</td>`));
  assert(!html.includes('Matched quote gap: B − A'));
  assert(!html.includes('Positive gap means'));
  assert.match(html, /A − B; positive means A later, negative means A earlier/);
  assert.match(html, /Timed structures: 1 \/ 3/);
  assert.match(html, /Largest arrival gap: 50m 09s/);
  assert.match(html, /individual quote orders may differ/);
  assert.match(html, /SCBB\/S/);
  assert.match(html, /RFQ.A: 01-10-2026 17:00:09 MYT/);
}
const reverse = ui.window.test.pairwiseEvidenceHtml({...pair,
  evidence: [{...row, quote_time_difference_seconds: -3009}]}, 'SCBB/S', 'BNP');
assert(reverse.includes('SCBB/S quoted 50m 09s earlier on average'));
for (const convention of [undefined, 'B_MINUS_A']) {
  const html = render(3009, {quote_time_difference_convention: convention});
  assert.match(html, /role="alert">Quote timing unavailable/);
  assert(!html.includes('BNP quoted 50m'));
  assert.match(html, /1.50 USD\/bbl/); // Price evidence remains available.
  assert.match(html, /RFQ.A: 01-10-2026 17:00:09 MYT/);
}
const legacy = ui.window.test.pairwiseEvidenceHtml({...pair,
  quote_time_difference_convention: undefined,
  evidence: [{...row, quote_time_difference_seconds: undefined}]}, 'BNP', 'SCBB/S');
assert.match(legacy, /Quote timing unavailable/); assert(!legacy.includes('quoted 50m'));
for (const value of [null, undefined, '', 'bad', Infinity, NaN]) {
  const html = ui.window.test.pairwiseEvidenceHtml({...pair,
    evidence: [{...row, quote_time_difference_seconds: value, time_gap_seconds: null}]}, 'BNP', 'SCBB/S');
  assert(!html.includes('data-label="Quote timing"'));
  assert.match(html, /colspan="4"/); assert.match(html, /Quote timing column is omitted/);
  assert(!html.includes('No average timing difference'));
}
const missingRow = ui.window.test.pairwiseEvidenceHtml({...pair,
  evidence: [row, {...row, session_id: '20261002-01', quote_time_difference_seconds: null, time_gap_seconds: null}]}, 'BNP', 'SCBB/S');
assert(missingRow.includes('<td data-label="Quote timing">—</td>'));
const escaped = ui.window.test.pairwiseEvidenceHtml(pair, 'BNP"<', 'SCBB/S&');
assert(escaped.includes('BNP&quot;&lt; quoted 50m 09s later on average')); assert(!escaped.includes('BNP"<'));
assert.match(fs.readFileSync(path.join(root, 'web/index.html'), 'utf8'), /treasury_dashboard\.js\?v=[^"'\s>]+/);
''')


if __name__ == '__main__':
    unittest.main()
