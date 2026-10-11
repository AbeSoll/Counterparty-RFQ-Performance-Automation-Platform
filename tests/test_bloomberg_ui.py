"""Terminal-free regression checks for benchmark review and RFQ draft binding."""
import shutil
import subprocess
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


@unittest.skipUnless(shutil.which("node"), "Node.js is required for frontend unit tests")
class TestBloombergReview(unittest.TestCase):
    def run_js(self, script):
        completed = subprocess.run(
            [shutil.which("node"), "-e", "const assert = require('assert'); const b = require('./web/bloomberg.js');\n" + script],
            cwd=ROOT, capture_output=True, text=True, check=False,
        )
        self.assertEqual(completed.returncode, 0, completed.stderr)

    def test_source_survives_unchanged_save_and_manual_edits_keep_origin(self):
        self.run_js(r"""
const baseline = {source: 'BLPAPI', bop_id: 'BOP1 Comdty', atm_strike: 75,
  lower_strike: 70, swap_ref: 74.9, premium: 0, timestamp: '16:40:00',
  provenance: {security: 'BOP1 Comdty', retrieved_at: '2026-09-07T08:40:00Z'},
  validation_status: 'ready'};
const values = Object.fromEntries(b.fields.map(field => [field, String(baseline[field])]));
values.premium = '0.000';
const unchanged = b.editedRow(baseline, values);
assert.strictEqual(unchanged.source, 'BLPAPI');
assert.deepStrictEqual(unchanged.provenance, baseline.provenance);
assert.strictEqual(b.editedRow(baseline, {...values, premium: '1'}).source, 'MANUAL_EDIT');
assert.strictEqual(b.editedRow(baseline, values).source, 'BLPAPI');
unchanged.provenance.security = 'changed locally';
assert.strictEqual(baseline.provenance.security, 'BOP1 Comdty');
""")

    def test_incomplete_unverified_and_stale_previews_cannot_be_applied(self):
        self.run_js(r"""
const context = b.context({session_id: 'rfq-a', expected_revision_id: 'r1', expected_row_version: 1});
const preview = {context, preview_id: 'p1', complete: true, benchmarks: {'Jan27|-5': {premium: 0, validation_status: 'ready'}}};
assert.strictEqual(b.canApply(preview, context), true);
assert.strictEqual(b.canApply({...preview, complete: false}, context), false);
for (const validation_status of ['incomplete', 'unverified']) {
  assert.strictEqual(b.canApply({...preview, benchmarks: {'Jan27|-5': {validation_status}}}, context), false);
}
for (const changed of [{session_id:'rfq-b'}, {expected_revision_id:'r2'}, {expected_row_version:2}]) {
  assert.throws(() => b.applyPreview(preview, {...context, ...changed}, {}));
}
""")

    def test_api_application_preserves_zero_and_never_fills_missing_values(self):
        self.run_js(r"""
const context = b.context({session_id:'rfq-a', expected_revision_id:'r1', expected_row_version:1});
const item = {source:'BLPAPI', bop_id:'BOP1', atm_strike:75.125, lower_strike:69.9,
  premium:0, swap_ref:74.8, validation_status:'ready'};
const preview = {context, preview_id:'p1', complete:true, benchmarks:{'Jan27|-5':item}};
const rows = b.applyPreview(preview, context, {'Jan27|-5':{timestamp:'16:34:59',premium:2.5}, 'Jan27|-10':{premium:3}});
assert.strictEqual(rows['Jan27|-5'].premium, 0);
assert.strictEqual(rows['Jan27|-5'].timestamp, '');
assert.strictEqual(rows['Jan27|-5'].atm_strike, 75.125);
assert.strictEqual(rows['Jan27|-5'].lower_strike, 69.9);
assert.strictEqual(rows['Jan27|-5'].swap_ref, 74.8);
assert.strictEqual(rows['Jan27|-10'].premium, 3);
assert.strictEqual(b.valueText(null), '');
assert.strictEqual(b.valueText(0), '0');
""")

    def test_identifier_assignment_clears_old_prices_and_requires_review(self):
        self.run_js(r"""
const context = b.context({session_id:'rfq-a', expected_revision_id:'r1', expected_row_version:1});
const preview = {context, preview_id:'p1', source:'BOP_ID_LIST', success:true, complete:false,
  errors:[], benchmarks:{'Jan27|-5':{source:'BOP_ID_ASSIGNED',bop_id:'BOP2'}}};
assert.strictEqual(b.canApply(preview, context), true);
const rows = b.applyPreview(preview, context, {'Jan27|-5':{premium:2,swap_ref:75,timestamp:'16:00:00'},'Jan27|-10':{premium:3}});
assert.strictEqual(rows['Jan27|-5'].bop_id, 'BOP2');
for (const field of [...b.numericFields,'timestamp']) assert.strictEqual(rows['Jan27|-5'][field], '');
assert.strictEqual(rows['Jan27|-10'].premium, 3);
assert.strictEqual(b.canApply({...preview, errors:['Ambiguous identifiers']}, context), false);
assert.throws(() => b.serialize(rows));
""")

    def test_save_requires_actual_values_and_time_and_preserves_zero(self):
        self.run_js(r"""
const row = {bop_id:'BOP1',atm_strike:'75',lower_strike:'70',premium:'0',swap_ref:'74.9',timestamp:'16:40:00'};
const saved = b.serialize({'Jan27|-5':row, 'Jan27|-10':{}});
assert.strictEqual(saved['Jan27|-5'].premium, 0);
assert.deepStrictEqual(Object.keys(saved), ['Jan27|-5']);
for (const changed of [{premium:''}, {premium:'NaN'}, {swap_ref:null}, {timestamp:''}, {timestamp:'25:00:00'}]) {
  assert.throws(() => b.serialize({'Jan27|-5':{...row,...changed}}));
}
""")

    def test_late_local_capture_cannot_replace_another_rfqs_draft(self):
        self.run_js(r"""
const fs = require('fs');
const vm = require('vm');
const app = fs.readFileSync('./web/app.js','utf8');
const handler = app.slice(app.indexOf('async function reviewLocalCapture()'),app.indexOf('function calcLatency('));
(async () => {
  for (const change of ['session','revision','inputs']) {
    const context = b.context({session_id:'rfq-a',expected_revision_id:'r1',expected_row_version:1});
    let finish;
    const sandbox = {BloombergReview:b, localBbgRun:{context,tableVersion:0,run_id:'run1'}, bbgSaveInFlight:false, bbgDraft:{context,rows:{'Jan27|-5':{bop_id:'BOP1'}}},
      bbgRequestSerial:0, bbgTableVersion:0, bbgPreview:null, current:{...context}, captureBbgDraft:()=>{},
      bbgCurrentContext:()=>sandbox.current, renderBbgPreview:()=>{}, showToast:()=>{},
      $:()=>({value:'', classList:{add(){},remove(){}}}),
      localCaptureRequest:()=>new Promise(resolve=>{finish=resolve;})};
    vm.createContext(sandbox); vm.runInContext(handler,sandbox);
    const pending = sandbox.reviewLocalCapture();
    if(change==='session') sandbox.current={...context,session_id:'rfq-b'};
    if(change==='revision') sandbox.current={...context,expected_row_version:2};
    if(change==='inputs') sandbox.bbgTableVersion++;
    finish({...context,success:true,complete:true,preview_id:'p1',benchmarks:{}});
    await pending;
    assert.strictEqual(sandbox.bbgPreview,null);
  }
})().catch(error=>{console.error(error);process.exit(1);});
""")

    def test_source_timestamp_is_preserved_through_apply_and_save(self):
        self.run_js(r"""
const context=b.context({session_id:'rfq-a',expected_revision_id:'r1',expected_row_version:1});
for (const timestamp of ['2026-09-07T16:40:12.123456+08:00','2026-09-07T08:40:12Z','2026-09-07 16:40:12', '16:40:12.123456+08:00','07/09/2026 16:40:12']) {
  const row={source:'BLPAPI',validation_status:'ready',atm_strike:75,lower_strike:70,premium:0,swap_ref:74.9,timestamp};
  const preview={context,preview_id:'p1',complete:true,benchmarks:{'Jan27|-5':row}};
  const applied=b.applyPreview(preview,context,{});
  const saved=b.serialize(applied);
  assert.strictEqual(saved['Jan27|-5'].timestamp,timestamp);
  assert.strictEqual(saved['Jan27|-5'].source,'BLPAPI');
}
assert.strictEqual(b.validTimestamp('31/02/2026 16:40:00'),false);
assert.strictEqual(b.validTimestamp('2026-02-31T16:40:00Z'),false);
assert.strictEqual(b.validTimestamp('09/07/2026'),false);
""")

    def test_late_save_does_not_replace_current_session_or_revision_tokens(self):
        self.run_js(r"""
const fs = require('fs');
const vm = require('vm');
const app = fs.readFileSync('./web/app.js','utf8');
const handler = app.slice(app.indexOf('async function handleSaveBbgBenchmarks()'),app.indexOf('function renderBbgPreview()'));
(async()=>{
  const context=b.context({session_id:'rfq-a',expected_revision_id:'r1',expected_row_version:1});
  const row={atm_strike:75,lower_strike:70,premium:0,swap_ref:74.9,timestamp:'16:40:00'};
  let finish, sent;
  const sandbox={BloombergReview:b,bbgSaveInFlight:false,localBbgStarting:false,localBbgPolling:null,
    bbgDraft:{context,preview_id:'p1',rows:{'Jan27|-5':row}},
    current:{...context},revisionTokens:{...context},state:{session:{bbg_benchmarks:{untouched:true}}},
    bbgCurrentContext:()=>sandbox.current,captureBbgDraft:()=>{},showToast:()=>{},
    saveBbgBtn:{disabled:false},bbgTableBody:{querySelectorAll:()=>[]},setBbgMethodBusy:()=>{},
    window:{fetch:(url,options)=>{sent=JSON.parse(options.body);return new Promise(resolve=>{finish=resolve;});}}};
  vm.createContext(sandbox);vm.runInContext(handler,sandbox);
  const pending=sandbox.handleSaveBbgBenchmarks();
  assert.strictEqual(sent.session_id,'rfq-a');assert.strictEqual(sent.expected_row_version,1);assert.strictEqual(sent.preview_id,'p1');
  sandbox.current={...context,session_id:'rfq-b'};
  finish({ok:true,json:async()=>({benchmarks:{wrong:true},revision_tokens:{session_id:'rfq-a',expected_row_version:2}})});
  await pending;
  assert.strictEqual(sandbox.state.session.bbg_benchmarks.untouched,true);
  assert.strictEqual(sandbox.revisionTokens.expected_row_version,1);
})().catch(error=>{console.error(error);process.exit(1);});
""")

    def test_screen_automation_result_uses_file_upload_and_existing_preview_state(self):
        self.run_js(r"""
const fs = require('fs');
const vm = require('vm');
const app = fs.readFileSync('./web/app.js','utf8');
const handlers = app.slice(
  app.indexOf('async function handleDownloadBbgAutomationJob()'),
  app.indexOf('let localBbgRun = null;')
);
(async()=>{
  const context=b.context({session_id:'rfq-a',expected_revision_id:'r1',expected_row_version:1});
  const result={source:'SCREEN_AUTOMATION',job_id:'job-1',job_token:'token-12345678901234567890',
    context:{...context,rfq_date:'2026-09-10'},revision_tokens:{...context},rows:[]};
  const file={name:'result.json',size:100,text:async()=>JSON.stringify(result)};
  let request;
  class FakeFormData { constructor(){this.items=[];} append(...args){this.items.push(args);} }
  const button={disabled:false,classList:{add(){},remove(){}}};
  const status={textContent:''};
  const input={files:[file],value:'selected'};
  const sandbox={BloombergReview:b,FormData:FakeFormData,bbgSaveInFlight:false,
    bbgDraft:{context,rows:{}},bbgTableVersion:4,bbgRequestSerial:2,bbgPreview:null,
    ensureBbgDraft:()=>sandbox.bbgDraft,captureBbgDraft:()=>{},bbgCurrentContext:()=>context,
    renderBbgPreview:()=>{},showToast:()=>{},
    $:selector=>selector==='#bbgAutomationStatus'?status:selector==='#importBbgAutomationResultBtn'?button:input,
    window:{fetch:async(url,options)=>{request={url,options};return {ok:true,json:async()=>({
      source:'SCREEN_AUTOMATION',complete:true,preview_id:'preview-1',benchmarks:{},revision_tokens:context
    })};}}
  };
  vm.createContext(sandbox);vm.runInContext(handlers,sandbox);
  await sandbox.handleImportBbgAutomationResult({currentTarget:input});
  assert.strictEqual(request.url,'/api/bbg-screen-result');
  assert.strictEqual(request.options.method,'POST');
  assert.strictEqual(request.options.headers,undefined);
  assert.strictEqual(request.options.body.items[0][0],'file');
  assert.strictEqual(request.options.body.items[0][1],file);
  assert.strictEqual(sandbox.bbgPreview.source,'SCREEN_AUTOMATION');
  assert.strictEqual(sandbox.bbgPreview.preview_id,'preview-1');
  assert.strictEqual(input.value,'');
  assert.match(status.textContent,/review preview/);
})().catch(error=>{console.error(error);process.exit(1);});
""")

    def test_screen_automation_controls_and_review_language_are_present(self):
        html = (ROOT / 'web' / 'index.html').read_text(encoding='utf-8')
        app = (ROOT / 'web' / 'app.js').read_text(encoding='utf-8')
        for identifier in ('downloadBbgAutomationJobBtn', 'importBbgAutomationResultBtn',
                           'bbgAutomationResultFile', 'bbgAutomationStatus'):
            self.assertIn(f'id="{identifier}"', html)
        self.assertIn('python bbg_ovml_bot.py run-job', html)
        self.assertIn('/api/bbg-screen-job', app)
        self.assertIn('/api/bbg-screen-result', app)
        self.assertIn('No benchmark has been saved.', app)

    def test_standard_bloomberg_table_valuation_time_and_centering(self):
        html = (ROOT / 'web' / 'index.html').read_text(encoding='utf-8')
        app = (ROOT / 'web' / 'app.js').read_text(encoding='utf-8')
        css = (ROOT / 'web' / 'styles.css').read_text(encoding='utf-8')

        self.assertIn('Valuation Time (MYT)', html)
        self.assertNotIn('<th>Timestamp (K)</th>', html)
        self.assertIn('bbg-input-table', html)

        self.assertIn('placeholder="HH:MM:SS"', app)
        self.assertNotIn('placeholder="DD/MM/YYYY HH:MM:SS"', app)
        self.assertIn('title="Valuation time (MYT). Enter HH:MM:SS."', app)

        self.assertIn('.bbg-input-table th', css)
        self.assertIn('.bbg-input-table td', css)
        self.assertIn('.bbg-cell', css)


if __name__ == "__main__":
    unittest.main()
