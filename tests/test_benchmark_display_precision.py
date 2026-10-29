"""Benchmark display rounding must never alter the price sent to storage."""
import shutil
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

HARNESS = r"""
const assert = require('assert');
const fs = require('fs');
const vm = require('vm');
const fields = ['net_premium', 'buy_leg_premium', 'sell_leg_premium', 'swap_ref',
  'upper_avg_vol', 'lower_avg_vol', 'upper_volume_pct', 'lower_volume_pct', 'valuation_at'];
const exact = {structure_id:'s1', net_premium:'0.680027195923481',
  buy_leg_premium:'1.186364243027526', sell_leg_premium:'0.506337047104045',
  swap_ref:'93.871', valuation_at:'2026-10-05T20:50:00+08:00', source:'BOP_API'};
const nodes = new Map();
let row, apiOptions, sent, failSave = false;
const decode = value => value.replace(/&quot;/g, '"').replace(/&#39;/g, "'")
  .replace(/&amp;/g, '&').replace(/&lt;/g, '<').replace(/&gt;/g, '>');
const root = {
  set innerHTML(html) {
    this.html = html;
    const inputs = Object.fromEntries(fields.map(field => {
      const match = html.match(new RegExp('data-field="' + field + '"[\\s\\S]*?value="([^"]*)"'));
      const classes = new Set();
      return [field, {dataset:{field}, value:decode(match?.[1] || ''), title:'',
        classList:{add:c=>classes.add(c), remove:c=>classes.delete(c), contains:c=>classes.has(c)},
        matches:s=>s === '[data-field]', closest:()=>row}];
    }));
    row = {dataset:{id:'s1', periodId:'jan', pair:'72/65', sortIndex:'0'},
      querySelector(selector) {
        const field = selector.match(/data-field="([^"]+)"/)?.[1];
        return field ? inputs[field] : nodes.get(selector);
      }};
    nodes.set('[data-status-cell]', {innerHTML:''});
  },
  querySelector(selector) {
    if (selector.includes('tr[data-id=')) return row;
    if (!nodes.has(selector)) nodes.set(selector, {value:'', checked:false, textContent:''});
    return nodes.get(selector);
  },
  querySelectorAll(selector) {
    if (selector === '.flex-review-table tbody tr[data-id]') return [row];
    if (selector === '[data-save]') return [this.querySelector('[data-save]')];
    return [];
  },
  addEventListener(type, handler) {this[type] = handler;}
};
const session = {structure_schema_version:2,
  delivery_periods:[{period_id:'jan', label:'Jan27', delivery_months:['2027-01']}],
  requested_structures:[{structure_id:'s1', period_id:'jan', buy_put_strike:'72', sell_put_strike:'65'}],
  benchmarks:[]};
const options = {session, context:{session_id:'test', expected_row_version:1}, confirm:async()=>true,
  fetch:async(path, request) => {
    assert.equal(path, '/api/bbg-benchmark');
    sent = JSON.parse(request.body);
    if (failSave) return {ok:false, json:async()=>({error:'Synthetic save failure'})};
    const deleted = sent.action === 'delete';
    return {ok:true, json:async()=>({benchmark_count:deleted ? 0 : 1,
      benchmarks:deleted ? [] : sent.benchmarks.map(q=>({...q, source:sent.preview_id ? 'BOP_API' : 'MANUAL'}))})};
  }};
const sandbox = {window:{dispatchEvent(){}}, CustomEvent:class{},
  RFQStructureSorting:{sortExactStructuresForDisplay:s=>s, sortPeriodsForDisplay:p=>p, isStandardPeriod:()=>true},
  RFQBloombergCapturePanel:{flexibleHTML:()=>'', mount:()=>({refresh(){}, setBusy(){}}),
    captureStatus:require('./web/bbg_capture_panel.js').captureStatus},
  RFQBopBenchmarks:{mount:(panel, config)=>{apiOptions=config;}}};
vm.runInNewContext(fs.readFileSync('./web/flexible_benchmarks.js', 'utf8'), sandbox);
const api = sandbox.window.RFQFlexibleBenchmarks;
const input = field => row.querySelector('[data-field="' + field + '"]');
const mount = (benchmarks=[]) => {session.benchmarks=benchmarks; api.reset(); api.mount(root, options);};
const capture = () => apiOptions.preview({structure_schema_version:2, complete:true, preview_id:'p1',
  count:1, benchmarks:{s1:{...exact}}}, apiOptions.ticket());
const edit = (field, value) => {const target=input(field); target.value=value; root.oninput({target});};
const focus = field => root.focusin({target:input(field)});
const blur = field => root.focusout({target:input(field)});
const save = () => root.querySelector('[data-save]').onclick();
"""


@unittest.skipUnless(shutil.which('node'), 'Node is required for benchmark UI checks')
class BenchmarkDisplayPrecisionTests(unittest.TestCase):
    def run_js(self, script):
        result = subprocess.run(
            [shutil.which('node'), '-e', HARNESS + '\n(async()=>{\n' + script
             + '\n})().catch(e=>{console.error(e);process.exit(1)});'],
            cwd=ROOT, capture_output=True, text=True, timeout=20,
        )
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_capture_save_and_reload_display_two_decimals_but_submit_exact_prices(self):
        self.run_js(r"""
mount(); capture();
assert.equal(input('net_premium').value, '0.68');
assert.equal(input('buy_leg_premium').value, '1.19');
assert.equal(input('sell_leg_premium').value, '0.51');
assert.equal(input('swap_ref').value, '93.871'); // three-decimal swap display keeps an exact 3dp value
await save();
for (const field of ['net_premium','buy_leg_premium','sell_leg_premium'])
  assert.equal(sent.benchmarks[0][field], exact[field]);
assert.equal(sent.benchmarks[0].valuation_at, exact.valuation_at);
assert.match(nodes.get('[data-status-cell]').innerHTML, />API</);
mount(session.benchmarks);
assert.equal(input('net_premium').value, '0.68');
assert.equal(input('buy_leg_premium').value, '1.19');
assert.equal(input('sell_leg_premium').value, '0.51');
await save();
assert.equal(sent.benchmarks[0].net_premium, exact.net_premium);
""")

    def test_swap_reference_displays_three_decimals_and_submits_exact_value(self):
        self.run_js(r"""
exact.swap_ref = '93.76433333333333';
mount([exact]);
assert.equal(input('swap_ref').value, '93.764');
focus('swap_ref');
assert.equal(input('swap_ref').value, '93.76433333333333');
blur('swap_ref');
assert.equal(input('swap_ref').value, '93.764');
await save();
assert.equal(sent.benchmarks[0].swap_ref, '93.76433333333333');
""")

    def test_volatility_is_separate_from_allocation_and_preserves_exact_evidence(self):
        self.run_js(r"""
mount([{...exact, upper_volume_pct:'45', lower_volume_pct:'55'}]);
exact.upper_avg_vol = '32.1234567890123456789'; exact.lower_avg_vol = '104.876543210987654321';
exact.provenance={monthly_values:[{month:'2027-01',upper_avg_vol:'32.1234567890123456789',lower_avg_vol:'104.876543210987654321'}]};
capture();
assert.equal(input('upper_avg_vol').value, '32.12');
assert.equal(input('lower_avg_vol').value, '104.88');
assert.equal(input('upper_avg_vol').dataset.exactValue, exact.upper_avg_vol);
assert.equal(input('lower_avg_vol').dataset.exactValue, exact.lower_avg_vol);
assert.equal(input('upper_volume_pct').value, '45');
assert.equal(input('lower_volume_pct').value, '55');
assert(root.html.includes('BUY VOL (%)') && root.html.includes('SELL VOL (%)'));
assert(!root.html.includes('UPPER PUT VOL %'));
assert(!root.html.includes('bbg-month-vol'));
assert(!root.html.includes('2027-01'));
await save();
for (const f of ['upper_avg_vol','lower_avg_vol']) assert.equal(sent.benchmarks[0][f], exact[f]);
assert.equal(sent.benchmarks[0].upper_volume_pct, '45');
mount(session.benchmarks);
assert.equal(input('upper_avg_vol').value, '32.12');
assert.equal(input('upper_avg_vol').dataset.exactValue, exact.upper_avg_vol);
assert.equal(input('lower_volume_pct').value, '55');
edit('upper_avg_vol', '31.123456789'); await save();
assert.equal(sent.benchmarks[0].upper_avg_vol, '31.123456789');
assert.equal(sent.benchmarks[0].upper_volume_pct, '45');
""")

    def test_focus_and_blur_without_edit_do_not_change_exact_prices_or_invalidate_ticket(self):
        self.run_js(r"""
mount([exact]);
const ticket = apiOptions.ticket();
focus('net_premium');
assert.equal(input('net_premium').value, exact.net_premium);
blur('net_premium');
assert.equal(input('net_premium').value, '0.68');
assert(apiOptions.valid(ticket)); // presentation-only focus/blur is not a quote revision
assert(!input('net_premium').classList.contains('modified'));
await save();
assert.equal(sent.benchmarks[0].net_premium, exact.net_premium);
""")

    def test_manual_edit_preserves_typed_precision_and_rounds_only_after_blur(self):
        self.run_js(r"""
mount([exact]);
focus('buy_leg_premium');
edit('buy_leg_premium', '1.234567890123456789');
assert.equal(input('buy_leg_premium').value, '1.234567890123456789');
blur('buy_leg_premium');
assert.equal(input('buy_leg_premium').value, '1.23');
await save();
assert.equal(sent.benchmarks[0].buy_leg_premium, '1.234567890123456789');
assert.equal(sent.benchmarks[0].net_premium, exact.net_premium);
// Explicitly entering the displayed rounded value IS a manual economic change.
edit('net_premium', '0.68'); blur('net_premium'); await save();
assert.equal(sent.benchmarks[0].net_premium, '0.68');
""")

    def test_restore_and_clear_do_not_resurrect_hidden_price_precision(self):
        self.run_js(r"""
mount([exact]); edit('net_premium', '0.99'); blur('net_premium');
root.querySelector('[data-restore]').onclick();
assert.equal(input('net_premium').value, '0.68');
await save(); assert.equal(sent.benchmarks[0].net_premium, exact.net_premium);
await root.click({target:{closest:()=>({dataset:{deleteId:'s1',label:'Jan27 · 72/65'}})}});
// Delegated event invokes async delete; let the confirmed request complete.
await new Promise(setImmediate);
for (const field of fields) assert.equal(input(field).value, '');
assert(root.querySelector('[data-save]').disabled);
edit('net_premium', '0'); edit('valuation_at', '205000'); blur('net_premium');
assert.equal(input('net_premium').value, '0.00');
await save();
assert.equal(sent.benchmarks[0].net_premium, '0');
assert.equal(sent.benchmarks[0].buy_leg_premium, null);
assert.equal(sent.benchmarks[0].sell_leg_premium, null);
""")

    def test_save_while_editing_and_blank_optional_legs_preserve_exact_values(self):
        self.run_js(r"""
mount([{...exact, buy_leg_premium:null, sell_leg_premium:null}]);
assert.equal(input('buy_leg_premium').value, '');
assert.equal(input('sell_leg_premium').value, '');
focus('net_premium');
edit('net_premium', '0.9876543210987654321');
await save(); // keyboard save need not have blurred the focused price first
assert.equal(sent.benchmarks[0].net_premium, '0.9876543210987654321');
assert.equal(sent.benchmarks[0].buy_leg_premium, null);
assert.equal(sent.benchmarks[0].sell_leg_premium, null);
assert.equal(input('net_premium').value, '0.99');
assert.equal(input('buy_leg_premium').value, '');
""")

    def test_failed_save_keeps_exact_draft_and_invalid_input_for_validation(self):
        self.run_js(r"""
mount(); capture(); failSave=true; await save();
assert.match(root.querySelector('[data-status]').textContent, /Synthetic save failure/);
assert.equal(input('net_premium').value, '0.68');
assert.equal(session.benchmarks.length, 0);
assert.equal(sent.benchmarks[0].net_premium, exact.net_premium);
edit('net_premium', '-'); blur('net_premium');
assert.equal(input('net_premium').value, '-'); // never turn invalid/partial text into NaN or zero
edit('net_premium', '0x10'); blur('net_premium');
assert.equal(input('net_premium').value, '0x10'); // invalid decimal must not look like a valid price
failSave=false; edit('net_premium', exact.net_premium); blur('net_premium'); await save();
assert.equal(sent.benchmarks[0].net_premium, exact.net_premium);
""")
