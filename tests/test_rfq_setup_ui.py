"""Display-only setup cleanup: schedules and revision-bound identities stay intact."""
from pathlib import Path
import subprocess
import unittest

WEB = Path(__file__).resolve().parents[1] / 'web'


class TestRFQSetupUI(unittest.TestCase):
    def test_monthly_settlement_choice_only_applies_to_new_structures(self):
        html = (WEB / 'index.html').read_text(encoding='utf-8')
        self.assertIn('for="flexSettlementBasis"', html)
        script = r'''
const fs=require('fs'),vm=require('vm'),assert=require('assert');
const app=fs.readFileSync(process.argv[1],'utf8');
const source=app.slice(app.indexOf('function buildRequestedStructures('),app.indexOf('let flexPreviewDebounceTimer'));
let selection='monthly_strip';
const existing={structure_id:'old',period_id:'p',buy_put_strike:'72',sell_put_strike:'65',quote_basis:'CUSTOM_KEEP',settlement_convention:'KEEP'};
const context={$:()=>({value:selection}),state:{isCreatingSession:false,session:{requested_structures:[existing]}},
 flexComposerState:{periods:[{period_id:'p'}],strikePairs:[{buy_put_strike:'72',sell_put_strike:'65'},{buy_put_strike:'87',sell_put_strike:'77'}],
 selectedKeys:new Set(['p|72|65','p|87|77'])}};
vm.runInNewContext(source,context);
let rows=context.buildRequestedStructures();
assert.equal(rows[0].quote_basis,'CUSTOM_KEEP');assert.equal(rows[0].structure_id,'old');
assert.equal(rows[1].quote_basis,'MONTHLY_STRIP');assert.equal(rows[1].settlement_convention,'INDEPENDENT_MONTHLY');
selection='whole_period';rows=context.buildRequestedStructures();
assert.equal(rows[0].settlement_convention,'KEEP');assert.equal(rows[1].quote_basis,'WHOLE_PERIOD_APO');
selection='';rows=context.buildRequestedStructures();assert.equal(rows[1].quote_basis,undefined);
context.state.isCreatingSession=true;selection='monthly_strip';rows=context.buildRequestedStructures();
assert.equal(rows[0].quote_basis,'MONTHLY_STRIP');assert.notEqual(rows[0].structure_id,'old');
'''
        result = subprocess.run(['node', '-e', script, str(WEB / 'app.js')], capture_output=True, text=True, timeout=20)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_cumulative_picker_groups_choices_and_preserves_selection(self):
        script = r'''
const fs=require('fs'),vm=require('vm'),assert=require('assert');
const app=fs.readFileSync(process.argv[1],'utf8');
const source=[
  app.slice(app.indexOf('function invalidateCumulativeReport('),app.indexOf('function cumulativeExportProblem(')),
  app.slice(app.indexOf('function renderFlexCumulativeStructurePicker('),app.indexOf('// Export Handlers (Excel)'))
].join('\n');
let picker, loads=0, exportSyncs=0;
const element=tag=>({tag,style:{},children:[],value:'',
  set innerHTML(value){this.children=[];this.value='';},
  appendChild(child){this.children.push(child);if(child.id)picker=child;},
  addEventListener(event,fn){this[event]=fn;}});
const container=element('div');
const context={$:id=>id==='#flexCumulativeStructureFilter'?container:id==='#flexCumulativeStructurePicker'?picker:null,
  monthlyRequestSequence:0,state:{lastMonthlyData:{report_id:'synthetic'},lastMonthlyFingerprint:'synthetic',monthlyLoading:true},
  syncMasterExcelExport:()=>exportSyncs++,
  document:{createElement:element},loadMonthlyCumulativeSummary:()=>loads++};
vm.runInNewContext(source,context);
const choices=["Q1'27","1H'27","2H'27","Cal'27"].flatMap((period,i)=>
  ['72/62','72/65','79/69','87/77'].map((pair,j)=>({key:`${i}-${j}`,period_label:period,
    buy_put_strike:pair.split('/')[0],sell_put_strike:pair.split('/')[1],
    label:`${period} · ${pair} Put Spread`,cross_session_comparable:i!==0})));
context.renderFlexCumulativeStructurePicker({structure_choices:choices,selected_structure_key:'1-2'});
assert.deepEqual(picker.children.map(g=>g.label),["Q1'27","1H'27","2H'27","Cal'27"]);
assert(picker.children.every(g=>g.tag==='optgroup'&&g.children.length===4));
assert.equal(picker.children[0].children[0].textContent,'72/62 Put Spread');
assert(picker.children[1].children[2].selected);
const original=picker; picker.value='2-1';
context.renderFlexCumulativeStructurePicker({structure_choices:choices});
assert.strictEqual(picker,original);
assert(picker.children[2].children[1].selected);
picker.input();
assert.equal(context.monthlyRequestSequence,1);
assert.strictEqual(context.state.lastMonthlyData,null);
assert.equal(context.state.lastMonthlyFingerprint,'');
assert.equal(context.state.monthlyLoading,false);
assert.equal(exportSyncs,1);assert.equal(loads,0);
picker.change(); assert.equal(loads,1);
assert(picker.style.cssText.includes('max-width:100%'));
context.renderFlexCumulativeStructurePicker({structure_choices:[]});
assert.equal(container.style.display,'none');
'''
        result = subprocess.run(['node', '-e', script, str(WEB / 'app.js')], capture_output=True, text=True, timeout=20)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_flexible_summary_view_switcher_is_visible_and_operational(self):
        html = (WEB / 'index.html').read_text(encoding='utf-8')
        css = (WEB / 'styles.css').read_text(encoding='utf-8')
        app = (WEB / 'app.js').read_text(encoding='utf-8')
        self.assertIn('id="summaryViewModeBar"', html)
        self.assertIn('id="btnViewSingleDate"', html)
        self.assertIn('id="btnViewMonthlyCumulative"', html)
        self.assertNotIn('.summary-flexible #summaryViewModeBar { display: none !important; }', css)
        self.assertIn("monthPicker.value = session.date.slice(0, 7);", app)
        script = r'''
const fs=require('fs'),vm=require('vm'),assert=require('assert');
const app=fs.readFileSync(process.argv[1],'utf8');
const source=app.slice(app.indexOf('function defaultCumulativeDate('),app.indexOf('async function loadMonthlyCumulativeSummary('));
const element=()=>({style:{display:''},value:'',dataset:{},classList:{values:new Set(),add(x){this.values.add(x)},remove(x){this.values.delete(x)},contains(x){return this.values.has(x)}},addEventListener(){}});
const nodes=Object.fromEntries(['#btnViewSingleDate','#btnViewMonthlyCumulative','#singleDateViewContainer','#monthlyCumulativeViewContainer','#monthlyMonthPicker','#cumulativeAsOf','#exportMonthlyExcelBtn'].map(id=>[id,element()]));
let loads=0;
const context={state:{session:{session_id:'synthetic',date:'2026-09-24'},monthlySelectedSessionIds:new Set(),hiddenMonthlyRows:new Set()},$:(id)=>nodes[id]||null,window:{},loadMonthlyCumulativeSummary:()=>loads++};
vm.runInNewContext(source,context);
context.initViewModeSwitcher();
nodes['#btnViewMonthlyCumulative'].onclick();
assert.equal(nodes['#singleDateViewContainer'].style.display,'none');
assert.equal(nodes['#monthlyCumulativeViewContainer'].style.display,'block');
assert.equal(nodes['#monthlyMonthPicker'].value,'2026-09');
assert.equal(nodes['#cumulativeAsOf'].value,'2026-09-24');
assert.equal(nodes['#cumulativeAsOf'].dataset.initialized,'true');
assert(nodes['#btnViewMonthlyCumulative'].classList.contains('active'));
assert.equal(loads,1);
nodes['#exportMonthlyExcelBtn'].disabled=true;
nodes['#btnViewSingleDate'].onclick();
assert.equal(nodes['#singleDateViewContainer'].style.display,'block');
assert.equal(nodes['#monthlyCumulativeViewContainer'].style.display,'none');
assert(nodes['#btnViewSingleDate'].classList.contains('active'));
assert.equal(nodes['#exportMonthlyExcelBtn'].disabled,false);
assert.equal(nodes['#exportMonthlyExcelBtn'].title,'Export this RFQ workbook.');
context.state.session={date:'2026-10-02',structure_schema_version:2};
nodes['#monthlyMonthPicker'].value='';
nodes['#btnViewMonthlyCumulative'].onclick();
assert.equal(nodes['#monthlyMonthPicker'].value,'2026-10');
assert.equal(loads,2);
'''
        result = subprocess.run(['node', '-e', script, str(WEB / 'app.js')], capture_output=True, text=True, timeout=20)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_merged_app_uses_new_comparison_contract_and_matching_versions(self):
        import re
        app = (WEB / 'app.js').read_text(encoding='utf-8')
        server = (WEB.parent / 'web_app.py').read_text(encoding='utf-8')
        self.assertIn('RFQFlexibleComparison.mount({data, summaries:', app)
        self.assertNotIn('RFQFlexibleComparison.mount(planningSummaryTableContainer', app)
        self.assertIn('insight_scores=insight_scores', server)
        self.assertEqual(re.search(r"FRONTEND_VERSION = '([^']+)'", app)[1],
                         re.search(r'DEPLOYMENT_VERSION = "([^"]+)"', server)[1])

    def test_legacy_month_normalization_retained_without_free_form_tenor_ui(self):
        script = r'''
const fs=require('fs'),vm=require('vm'),assert=require('assert');
const app=fs.readFileSync(process.argv[1],'utf8');
const source=app.slice(app.indexOf('function normalizeMonthTokens('),app.indexOf('function handleAddCustomFlexStrike('));
const context={}; vm.runInNewContext(source,context);
const actual=Array.from(context.normalizeMonthTokens('July, Jan27; March 2027-02, January, 7/2027','2027'));
assert.deepEqual(actual,['2027-01','2027-02','2027-03','2027-07']);
// New tenor creation is preset-only; retaining this pure helper must not
// bring back the removed free-form controls or rewrite historical schedules.
assert(!app.includes('function handleAddCustomFlexPeriod('));
const html=fs.readFileSync(process.argv[1].replace(/app\.js$/,'index.html'),'utf8');
assert(!html.includes('id="newFlexPeriodMonths"'));
'''
        result = subprocess.run(['node', '-e', script, str(WEB / 'app.js')], capture_output=True, text=True, timeout=20)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_accessible_setup_and_shared_disclosures(self):
        html = (WEB / 'index.html').read_text(encoding='utf-8')
        app = (WEB / 'app.js').read_text(encoding='utf-8')
        css = (WEB / 'styles.css').read_text(encoding='utf-8')
        self.assertIn('<details class="composer-custom composer-settlement-details">', html)
        self.assertIn('for="newFlexBuyStrike"', html)
        self.assertIn('for="newFlexSellStrike"', html)
        self.assertIn('aria-label="Remove ${escHtml(p.label)}"', app)
        self.assertIn('aria-label="Request ${escHtml(p.label)}', app)
        self.assertNotIn('Legacy 8-structure format', html)
        self.assertNotIn('Requested Structures Matrix &amp; Sparsity Selection', html)
        self.assertIn('dialog.cp-dialog {\n  margin: auto;', css)
        self.assertIn('max-height: none; overflow-x: auto;', css)
        self.assertEqual(html.count('<details class="comparison-disclosure"'), 2)

    def test_settlement_help_is_compact_and_full_payoff_details_are_collapsed(self):
        import re
        html = (WEB / 'index.html').read_text(encoding='utf-8')
        section = html.split('<div class="composer-settlement">', 1)[1].split('<!-- 3. Requested Structures', 1)[0]
        collapsed, details = section.split('<details ', 1)
        self.assertEqual(collapsed.count('<label '), 1)
        self.assertIn('>Settlement basis</label>', collapsed)
        self.assertNotIn('How does the option settle?', section)
        self.assertIn('aria-describedby="flexSettlementHint flexSettlementScope"', collapsed)
        self.assertIn('role="status" aria-live="polite"', collapsed)
        self.assertIn('Applies to new structures only. Existing terms stay unchanged.', collapsed)
        self.assertEqual(re.findall(r'<option value="([^"]*)"', collapsed), ['', 'monthly_strip', 'whole_period'])
        self.assertNotIn(' open', details.split('>', 1)[0])
        self.assertIn("<summary>What's the difference?</summary>", details)
        self.assertIn('Q1 has three monthly settlements', details)
        self.assertIn('Q1 has one settlement', details)
        self.assertIn('Do not average monthly premiums to price a whole-period option.', details)
        css_version = re.search(r'styles\.css\?v=([^"\s]+)', html)[1]
        script_version = re.search(r'app\.js\?v=([^"\s]+)', html)[1]
        self.assertTrue(css_version)
        self.assertEqual(css_version, script_version)

    def test_settlement_summary_tracks_selection_and_render_without_changing_terms(self):
        script = r'''
const fs=require('fs'),vm=require('vm'),assert=require('assert');
const app=fs.readFileSync(process.argv[1],'utf8');
const source=app.slice(app.indexOf('function updateFlexSettlementHelp('),app.indexOf('function renderFlexPeriodTags('));
let handler, previews=0, renders=0;
const selection={value:'',addEventListener(type,fn){assert.equal(type,'change');handler=fn;}};
const hint={textContent:''};
const terms={quote_basis:'CUSTOM_KEEP',settlement_convention:'KEEP',structure_id:'existing'};
const context={$:id=>id==='#flexSettlementBasis'?selection:id==='#flexSettlementHint'?hint:null,
 state:{session:{requested_structures:[terms]}},scheduleFlexPreview:()=>previews++,
 renderFlexPeriodTags:()=>renders++,renderFlexStrikeTags:()=>renders++,renderFlexMatrix:()=>renders++};
vm.runInNewContext(source,context);
const start=app.indexOf("$('#flexSettlementBasis')?.addEventListener('change'");
vm.runInNewContext(app.slice(start,app.indexOf('\n  });',start)+7),context);
assert.equal(previews,0);
for(const [value,text] of [['','New structures have unconfirmed settlement terms.'],
 ['monthly_strip','Each month settles separately. Q1 = 3 monthly settlements.'],
 ['whole_period','One option settles over the entire period. Q1 = 1 settlement.']]) {
 selection.value=value;const before=previews;handler();
 assert.equal(hint.textContent,text);assert.equal(previews,before+1);assert.equal(selection.value,value);
 // Initial/new and saved RFQ loaders both render the composer without firing change.
 hint.textContent='stale';context.renderFlexibleComposer();
 assert.equal(hint.textContent,text);assert.equal(previews,before+1);
}
assert.equal(renders,9);
assert.deepEqual(context.state.session.requested_structures,[terms]);
assert.equal(terms.quote_basis,'CUSTOM_KEEP');assert.equal(terms.settlement_convention,'KEEP');
selection.value='unknown';context.updateFlexSettlementHelp();
assert.equal(hint.textContent,'New structures have unconfirmed settlement terms.');
context.$=()=>null;context.updateFlexSettlementHelp();
'''
        result = subprocess.run(['node', '-e', script, str(WEB / 'app.js')], capture_output=True, text=True, timeout=20)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_benchmark_short_labels_keep_custom_schedule_and_valuation(self):
        script = r'''
const fs=require('fs'),path=require('path'),vm=require('vm'),assert=require('assert');
const sorting=require(path.join(process.argv[1],'structure_sorting.js'));
const html=fs.readFileSync(path.join(process.argv[1],'index.html'),'utf8');
const shared=html.slice(html.indexOf('<div id="bbgCapturePanel" class="bbg-capture-panel">'),html.indexOf('<section id="bbgPreviewPanel"'));
const context={window:{},RFQStructureSorting:sorting,RFQBopBenchmarks:{mount:()=>{}},RFQBloombergCapturePanel:{mount:()=>({refresh(){},setBusy(){}}),flexibleHTML:()=>shared.replace('id="importBbgAutomationResultBtn"','data-import-trigger')}};
vm.runInNewContext(fs.readFileSync(path.join(process.argv[1],'flexible_benchmarks.js'),'utf8'),context);
const api=context.window.RFQFlexibleBenchmarks;
const nodes={};
const root={innerHTML:'',querySelector(s){return nodes[s]||(nodes[s]={checked:false});},querySelectorAll(){return [];}};
const months=(start,count)=>Array.from({length:count},(_,i)=>`2027-${String(start+i).padStart(2,'0')}`);
const periods=[{period_id:'cal',label:"Cal'27",delivery_months:months(1,12)},
 {period_id:'h2',label:'2H27',delivery_months:months(7,6)},
 {period_id:'q1',label:'Q127',delivery_months:months(1,3)},
 {period_id:'h1',label:'1H27',delivery_months:months(1,6)},
 {period_id:'custom',label:'Winter <test>',delivery_months:['2027-01','2027-12']}];
const structures=periods.map(p=>({structure_id:p.period_id,period_id:p.period_id,buy_put_strike:'72',sell_put_strike:'62'}));
const session={delivery_periods:periods,requested_structures:structures,benchmarks:[]};
const original=JSON.stringify(session);
api.mount(root,{context:{session_id:'test',revision:1},session,readOnly:false});
const output=root.innerHTML;
const order=[...output.matchAll(/<tr data-id="([^"]+)"/g)].map(x=>x[1]);
assert.deepEqual(order,['q1','h1','h2','custom','cal']);
const row=id=>output.split(`<tr data-id="${id}"`)[1].split('</tr>')[0];
assert(!row('cal').includes('2027-01'));
assert(!row('h2').includes('2027-07'));
assert(row('custom').includes('<summary>Custom schedule</summary>'));
assert(row('custom').includes('2027-01, 2027-12'));
assert(row('custom').includes('Winter &lt;test&gt;'));
assert(output.includes('HH:MM:SS'));
assert.equal((output.match(/data-field="valuation_at"/g)||[]).length,5);
assert.equal(JSON.stringify(session),original);
assert(output.includes('bbg-pathway-card--primary'));
assert(output.includes('bbg-pathway-card--secondary'));
assert(output.includes('python bbg_ovml_bot.py run-job job.json'));
assert(output.includes('data-import-trigger'));
assert(!output.includes('data-use'));
assert(output.includes('data-filter-tenor'));
assert(output.includes('data-filter-pair'));
assert(output.includes('data-sort-header'));
assert.equal((output.match(/data-save/g)||[]).length,1);
assert(nodes['[data-run]'].disabled); // desktop readiness is not confirmed
root.querySelector('[data-ready]').checked=true; root.onchange({target:{matches:()=>false}});
assert(!nodes['[data-run]'].disabled); // all requested structures are included by default
api.mount(root,{context:{session_id:'test',revision:2},session,readOnly:true});
assert(nodes['[data-run]'].disabled);
assert(nodes['[data-import-trigger]'].disabled);
'''
        result = subprocess.run(['node', '-e', script, str(WEB)], capture_output=True, text=True, timeout=20)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_quantity_default_field_in_composer(self):
        html = (WEB / 'index.html').read_text(encoding='utf-8')
        app = (WEB / 'app.js').read_text(encoding='utf-8')
        self.assertIn('id="flexDefaultQty"', html)
        self.assertIn('id="flexCumulativeStructureFilter"', html)
        self.assertIn('renderFlexCumulativeStructurePicker', app)
        script = r'''
const fs=require('fs'),path=require('path'),vm=require('vm'),assert=require('assert');
const app=fs.readFileSync(process.argv[1],'utf8');
const tenorPresets=fs.readFileSync(path.join(path.dirname(process.argv[1]),'tenor_presets.js'),'utf8');
const source=app.slice(app.indexOf('function resolvePresetPeriod('),app.indexOf('function addFlexPeriod('));
const context={RFQTenorPresets:{exactPeriod:(p,y)=>({label:p+"'27",delivery_months:['2027-01','2027-02','2027-03']})}};

// 1. With explicit custom default quantity
context.$=(id)=>id==='#flexDefaultQty'?{value:'750000'}:id==='#flexPresetYear'?{value:'2027'}:null;
vm.runInNewContext(source,context);
const periodWithQty=context.resolvePresetPeriod('Q1','2026-09-24');
assert.deepEqual(periodWithQty.monthly_quantities_bbl,['750000','750000','750000']);

// 2. Default fallback when flexDefaultQty is empty
context.$=(id)=>id==='#flexPresetYear'?{value:'2027'}:null;
vm.runInNewContext(source,context);
const periodDefault=context.resolvePresetPeriod('Q1','2026-09-24');
assert.deepEqual(periodDefault.monthly_quantities_bbl,['500000','500000','500000']);
'''
        result = subprocess.run(['node', '-e', script, str(WEB / 'app.js')], capture_output=True, text=True, timeout=20)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)


if __name__ == '__main__':
    unittest.main()
