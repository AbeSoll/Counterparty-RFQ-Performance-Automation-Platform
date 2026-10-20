"""Decimal preview contract; browser interaction is checked separately."""
from pathlib import Path
from html.parser import HTMLParser
import subprocess
import unittest


class TestFlexibleQuoteUI(unittest.TestCase):
    def test_quote_time_dates_are_day_first_without_changing_stored_timestamps(self):
        script = r'''
const fs=require('fs'),vm=require('vm'),assert=require('assert'),path=require('path');
const panel={innerHTML:'',replaceChildren(){this.innerHTML='';}};
const ctx={window:{},document:{getElementById(){return panel;}}};
vm.runInNewContext(fs.readFileSync(path.join(path.dirname(process.argv[1]),'date_format.js'),'utf8'),ctx);
vm.runInNewContext(fs.readFileSync(process.argv[1],'utf8'),ctx);
const session={date:'2026-10-01',rfq_t:'23:50:00',requested_structures:[{structure_id:'s1',period_id:'p1',buy_put_strike:'72',sell_put_strike:'65'}],delivery_periods:[{period_id:'p1',label:'Jan27'}]};
for(const [timestamp,display] of [['2026-10-01T16:23:27+08:00','01-10-2026'],['2026-10-02T00:10:00+08:00','02-10-2026']]) {
 const record={cp_name:'JPM',quotes:[{structure_id:'s1',net_premium:'1.23456789',quoted_at:timestamp,timestamp_basis:'source_clock',review_status:'approved'}]};
 const before=JSON.stringify(record);
 ctx.window.RFQFlexibleQuotes.saved(record,session);
 assert(panel.innerHTML.includes(display+' · Source time'));
 assert(!panel.innerHTML.includes(timestamp.slice(0,10)));
 assert.equal(JSON.stringify(record),before);
}
'''
        result = subprocess.run(['node', '-e', script, str(Path(__file__).resolve().parents[1] / 'web/flexible_quotes.js')], capture_output=True, text=True, timeout=20)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_parser_actions_and_collapsible_counterparty_drawer(self):
        class SidebarTree(HTMLParser):
            void_tags = {'area', 'base', 'br', 'col', 'embed', 'hr', 'img', 'input', 'link', 'meta', 'param', 'source', 'track', 'wbr'}

            def __init__(self):
                super().__init__()
                self.stack, self.children, self.action_ids = [], [], set()
                self.history = {}

            def handle_starttag(self, tag, attrs):
                attrs = dict(attrs)
                if self.stack and 'panel-input' in self.stack[-1].get('class', '').split():
                    self.children.append(attrs)
                if any('parser-actions' in parent.get('class', '').split() for parent in self.stack):
                    self.action_ids.add(attrs.get('id'))
                if attrs.get('id') == 'historyList':
                    self.history = attrs
                if tag not in self.void_tags:
                    self.stack.append(attrs)

            def handle_endtag(self, tag):
                if tag not in self.void_tags and self.stack:
                    self.stack.pop()

        tree = SidebarTree()
        tree.feed((Path(__file__).resolve().parents[1] / 'web/index.html').read_text(encoding='utf-8'))
        self.assertEqual(len(tree.children), 4)
        self.assertIn('parser-actions', tree.children[3]['class'].split())
        self.assertFalse(any(child.get('id') == 'historyPanel' for child in tree.children))
        self.assertTrue({'parseBtn', 'clearBtn', 'manualQuotesBtn'} <= tree.action_ids)
        self.assertNotIn('manualQuotesHint', tree.action_ids)
        self.assertEqual(tree.history['aria-label'], 'Saved counterparties')
        css = (Path(__file__).resolve().parents[1] / 'web/workspace.css').read_text(encoding='utf-8')
        self.assertIn('counterparty-drawer-open .main-grid', css)
        self.assertIn('.counterparty-drawer.modal-backdrop', css)
        self.assertIn('scrollbar-gutter: stable', css)

    def test_manual_start_and_per_quote_time_are_available_without_parsing(self):
        root = Path(__file__).resolve().parents[1]
        html = (root / 'web/index.html').read_text(encoding='utf-8')
        app = (root / 'web/app.js').read_text(encoding='utf-8')
        self.assertIn('id="manualQuotesBtn"', html)
        self.assertIn("handleExactParse(true)", app)
        script = r'''
const fs=require('fs'),vm=require('vm'),assert=require('assert');
const panel={innerHTML:'',replaceChildren(){this.innerHTML='';}};
const ctx={window:{},document:{getElementById(){return panel;}}};
vm.runInNewContext(fs.readFileSync(process.argv[1],'utf8'),ctx);
const quotes=ctx.window.RFQFlexibleQuotes;
assert.equal(quotes.formatQuoteClock('1655'),'16:55:00');
assert.equal(quotes.formatQuoteClock('001036'),'00:10:36');
const session={date:'2026-10-02',rfq_t:'23:50:00',delivery_periods:[],requested_structures:[]};
assert.equal(quotes.averageQuoteLatency({quotes:[{quoted_at:'00:10:00'},{quoted_at:'2026-10-03T00:30:00+08:00'}]},session),'+30m 0s');
assert.equal(quotes.averageQuoteLatency({quotes:[{quoted_at:'23:49:40'}]},session),'—');
assert.equal(quotes.averageQuoteLatency({quotes:[{quoted_at:null}]},session),'—');
'''
        result = subprocess.run(['node', '-e', script, str(root / 'web/flexible_quotes.js')], capture_output=True, text=True, timeout=20)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_saved_quotes_are_click_editable_without_edit_gate(self):
        script = r'''
const fs=require('fs'),vm=require('vm'),assert=require('assert');
const buttons=[];
const panel={innerHTML:'',replaceChildren(){this.innerHTML='';},querySelectorAll(){return [];},appendChild(button){buttons.push(button);}};
const ctx={window:{},document:{getElementById(){return panel;},createElement(){return {style:{}};}}};
vm.runInNewContext(fs.readFileSync(process.argv[1],'utf8'),ctx);
const record={cp_name:'ANZ',rfq_a:'16:30:00',quotes:[{structure_id:'s1',net_premium:'2.1',effective_net:'2.1',review_status:'approved'}]};
const session={requested_structures:[{structure_id:'s1',period_id:'p1',buy_put_strike:'80',sell_put_strike:'70'}],delivery_periods:[{period_id:'p1',label:"Q1'31"}]};
ctx.window.RFQFlexibleQuotes.saved(record,session,{update(){},latency:'+5m 0s'});
for(const field of ['net_premium','buy_leg_premium','sell_leg_premium','swap_ref'])
  assert(panel.innerHTML.includes(`data-price="${field}"`));
assert(panel.innerHTML.includes('Response time'));
assert(panel.innerHTML.includes('+5m 0s'));
assert.equal(buttons.length,1);
assert.equal(buttons[0].disabled,true);
assert(!panel.innerHTML.includes('Click Edit'));
'''
        result = subprocess.run(['node', '-e', script, str(Path(__file__).resolve().parents[1] / 'web/flexible_quotes.js')],
                                capture_output=True, text=True, timeout=20)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_saved_table_is_compact_without_mutating_evidence(self):
        script = r'''
const fs = require('fs'), vm = require('vm'), assert = require('assert');
const panel = {innerHTML:'', replaceChildren(){this.innerHTML='';}};
const ctx = {window:{}, document:{getElementById(){return panel;}}};
vm.runInNewContext(fs.readFileSync(process.argv[1], 'utf8'), ctx);
const record = {cp_name:'ANZ', quotes:[{structure_id:'s1', effective_net:'2.1',
    net_basis:'derived_from_legs', buy_leg_premium:'3.25', sell_leg_premium:'1.15',
    upper_volume_pct:'50', lower_volume_pct:'50', review_status:'approved'}], raw_text:'source'};
const session = {requested_structures:[{structure_id:'s1',period_id:'p1',buy_put_strike:'80',sell_put_strike:'70'}],
    delivery_periods:[{period_id:'p1',label:'Q1 31'}]};
const before = JSON.stringify(record);
ctx.window.RFQFlexibleQuotes.saved(record, session);
assert.equal(JSON.stringify(record), before);
assert(panel.innerHTML.includes('<th>Net</th>'));
assert(!/VOL %|Supplied net|Calculated from legs/.test(panel.innerHTML));
assert.equal((panel.innerHTML.match(/stat-card__label/g)||[]).length,4);
assert(panel.innerHTML.includes('Approved'));
assert(panel.innerHTML.includes('Response time'));
assert(!panel.innerHTML.includes('Confidence'));
assert(panel.innerHTML.includes('Net derived from reviewed leg prices'));
assert(panel.innerHTML.includes('Saved source evidence'));
'''
        result = subprocess.run(['node', '-e', script, str(Path(__file__).resolve().parents[1] / 'web/flexible_quotes.js')],
                                capture_output=True, text=True, timeout=20)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_price_preview_is_exact_and_distinguishes_supplied_from_calculated(self):
        script = r'''
const fs = require('fs'), vm = require('vm'), assert = require('assert');
const ctx = {window:{}};
vm.runInNewContext(fs.readFileSync(process.argv[1], 'utf8'), ctx);
const summary = ctx.window.RFQFlexibleQuotes.priceSummary;
let s = summary({buy_leg_premium:'3.25',sell_leg_premium:'1.15'});
assert.equal(s.effective, '2.1');
assert.equal(s.label, 'Calculated from legs · no quoted net supplied');
assert.equal(s.blocked, false);
s = summary({net_premium:'0.1',buy_leg_premium:'0.3',sell_leg_premium:'0.2'});
assert.equal(s.label, 'Quoted net matches legs');
assert.equal(s.blocked, false);
s = summary({net_premium:'6',buy_leg_premium:'6.50',sell_leg_premium:'1.50'});
assert.equal(s.calculated, '5');
assert.equal(s.effective, '6');
assert.equal(s.blocked, false);
assert.equal(s.arithmetic_status, 'mismatch');
assert.equal(summary({buy_leg_premium:'0',sell_leg_premium:'0'}).effective, '0');
assert.equal(summary({net_premium:'0'}).blocked, false);
for (const values of [{}, {buy_leg_premium:'3'}, {net_premium:'NaN'}, {net_premium:'-1'},
    {net_premium:'1'+'0'.repeat(100)}, {buy_leg_premium:'1',sell_leg_premium:'2'}]) {
    assert.equal(summary(values).blocked, true);
}
s = summary({buy_leg_premium:'0.1234567890123456789012345678',sell_leg_premium:'0.0000000000000000000000000001'});
assert.equal(s.calculated, '0.1234567890123456789012345677');
// Auto-derivation checks for 2-out-of-3
let d1 = summary({net_premium:'1.53', buy_leg_premium:'2.29'});
assert.deepEqual(d1.derived, {field:'sell_leg_premium', value:'0.76'});
let d2 = summary({net_premium:'1.53', sell_leg_premium:'0.76'});
assert.deepEqual(d2.derived, {field:'buy_leg_premium', value:'2.29'});
let d3 = summary({buy_leg_premium:'2.29', sell_leg_premium:'0.76'});
assert.deepEqual(d3.derived, {field:'net_premium', value:'1.53'});
console.log('Exact decimal UI preview assertions passed');
'''
        result = subprocess.run(['node', '-e', script, str(Path(__file__).resolve().parents[1] / 'web/flexible_quotes.js')],
                                capture_output=True, text=True, timeout=20)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_render_table_matches_standard_mode_without_use_or_confirm_columns(self):
        script = r'''
const fs = require('fs'), vm = require('vm'), assert = require('assert');
const panel = {innerHTML:'', replaceChildren(){this.innerHTML='';}, querySelector(){return {appendChild(){}, querySelectorAll(){return [];}, addEventListener(){}};}, querySelectorAll(){return [];}};
const ctx = {window:{}, document:{getElementById(){return panel;}, createElement(){return {dataset:{}, appendChild(){}, querySelector(){return {dataset:{},value:'',textContent:'', title:''};}, querySelectorAll(){return [];}};}}};
vm.runInNewContext(fs.readFileSync(process.argv[1], 'utf8'), ctx);
const data = {cp_name:'ANZ', candidates:[{candidate_id:'c1', structure_id:'s1', mapping_status:'matched', conflict:false, warnings:[], source_lines:[7], period_label:"2H'27", buy_put_strike:'87', sell_put_strike:'77', values:{net_premium:'5.9'}}], source_lines:[{line:7, text:"2H27 87/77 5.9"}], unmapped_lines:[], expected_count:1};
const options = {session:{requested_structures:[{structure_id:'s1', period_id:'p1', buy_put_strike:'87', sell_put_strike:'77'}], delivery_periods:[{period_id:'p1', label:"2H'27"}]}, approve(){}};
ctx.window.RFQFlexibleQuotes.render(data, options);
assert(!panel.innerHTML.includes('<th>Use</th>'), 'Should not contain Use column header');
assert(!panel.innerHTML.includes('<th>Confirm</th>'), 'Should not contain Confirm column header');
assert(panel.innerHTML.includes('matrix-table-wrap parser-table-scroll'), 'Should use standard table scroll wrapper');
assert(panel.innerHTML.includes('Delivery Period · Strikes'), 'Should have standard title-cased header');
console.log('Flexi render parity assertions passed');
'''
        result = subprocess.run(['node', '-e', script, str(Path(__file__).resolve().parents[1] / 'web/flexible_quotes.js')],
                                capture_output=True, text=True, timeout=20)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_render_and_saved_tables_have_tenor_and_strike_pair_filters_and_sorting(self):
        script = r'''
const fs = require('fs'), vm = require('vm'), assert = require('assert');
const panel = {innerHTML:'', replaceChildren(){this.innerHTML='';}, querySelector(){return {appendChild(){}, querySelectorAll(){return [];}, addEventListener(){}};}, querySelectorAll(){return [];}};
const ctx = {window:{}, document:{getElementById(){return panel;}, createElement(){return {dataset:{}, appendChild(){}, querySelector(){return {dataset:{},value:'',textContent:'', title:''};}, querySelectorAll(){return [];}};}}};
vm.runInNewContext(fs.readFileSync(process.argv[1], 'utf8'), ctx);

// 1. Test render() table (Review Quotes)
const data = {
  cp_name:'ANZ',
  candidates:[{candidate_id:'c1', structure_id:'s1', mapping_status:'matched', conflict:false, warnings:[], source_lines:[1], period_label:"Q1'27", buy_put_strike:'72', sell_put_strike:'62', values:{net_premium:'1.83'}}],
  source_lines:[{line:1, text:"Q1'27 72/62 1.83"}],
  unmapped_lines:[],
  expected_count:1
};
const options = {
  session:{
    requested_structures:[{structure_id:'s1', period_id:'p1', buy_put_strike:'72', sell_put_strike:'62'}],
    delivery_periods:[{period_id:'p1', label:"Q1'27"}]
  },
  approve(){}
};
ctx.window.RFQFlexibleQuotes.render(data, options);
assert(panel.innerHTML.includes('data-filter-tenor'), 'render must include tenor filter');
assert(panel.innerHTML.includes('data-filter-pair'), 'render must include strike pair filter');
assert(panel.innerHTML.includes('data-filter-count'), 'render must include filter count element');
assert(panel.innerHTML.includes('data-sort-header'), 'render must include sort header');
assert(panel.innerHTML.includes('data-sort-indicator'), 'render must include sort indicator');
assert(panel.innerHTML.includes('All tenors'));
assert(panel.innerHTML.includes('All strike pairs'));

// 2. Test saved() table (Saved Quotes)
const record = {
  cp_name:'ANZ',
  quotes:[{structure_id:'s1', net_premium:'1.83', effective_net:'1.83', review_status:'approved'}],
  raw_text:'saved text'
};
ctx.window.RFQFlexibleQuotes.saved(record, options.session);
assert(panel.innerHTML.includes('data-filter-tenor'), 'saved must include tenor filter');
assert(panel.innerHTML.includes('data-filter-pair'), 'saved must include strike pair filter');
assert(panel.innerHTML.includes('data-filter-count'), 'saved must include filter count element');
assert(panel.innerHTML.includes('data-sort-header'), 'saved must include sort header');
assert(panel.innerHTML.includes('data-sort-indicator'), 'saved must include sort indicator');
assert(panel.innerHTML.includes('data-period-id="p1"'), 'saved row must carry data-period-id');
assert(panel.innerHTML.includes('data-pair="72/62"'), 'saved row must carry data-pair');
assert(panel.innerHTML.includes('data-sort-index="0"'), 'saved row must carry data-sort-index');
console.log('Flexi quote filter and sorting assertions passed');
'''
        result = subprocess.run(['node', '-e', script, str(Path(__file__).resolve().parents[1] / 'web/flexible_quotes.js')],
                                capture_output=True, text=True, timeout=20)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

