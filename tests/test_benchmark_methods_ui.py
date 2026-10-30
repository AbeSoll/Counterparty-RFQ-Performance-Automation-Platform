"""One visible capture method, without changing prices, requests or saved terms."""
import shutil
import subprocess
import unittest
from html.parser import HTMLParser
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


class Elements(HTMLParser):
    def __init__(self, text):
        super().__init__()
        self.nodes = []
        self.feed(text)

    def handle_starttag(self, tag, attrs):
        self.nodes.append((tag, dict(attrs)))


class MethodMarkupTests(unittest.TestCase):
    def test_default_and_accessible_radio_labels_share_one_template(self):
        html = (ROOT / 'web/index.html').read_text(encoding='utf-8')
        nodes = Elements(html).nodes
        choices = [a for tag, a in nodes if tag == 'input' and 'data-method-choice' in a]
        self.assertEqual([a['value'] for a in choices], ['api', 'screen'])
        self.assertTrue(all(a['type'] == 'radio' and a['name'] == 'bbg-price-method' for a in choices))
        self.assertEqual([a['value'] for a in choices if 'checked' in a], ['screen'])
        labels = {a.get('for') for tag, a in nodes if tag == 'label'}
        self.assertTrue(all(a['id'] in labels for a in choices))
        panels = [a for _, a in nodes if 'data-method-panel' in a]
        self.assertEqual(sum(a.get('id') == 'bbgCapturePanel' for _, a in nodes), 1)
        self.assertEqual({a['data-method-panel'] for a in panels if 'hidden' not in a}, {'screen'})
        self.assertEqual({a['data-method-panel'] for a in panels}, {'screen', 'api'})
        css = (ROOT / 'web/styles.css').read_text(encoding='utf-8')
        self.assertIn('[data-method-panel][hidden] { display: none !important;', css)
        self.assertIn('input:focus-visible', css)
        shared = (ROOT / 'web/bbg_capture_panel.js').read_text(encoding='utf-8')
        self.assertIn("document.querySelector('#bbgCapturePanel')", shared)
        self.assertIn("'aria-describedby', 'for'", shared)
        self.assertIn("node.name = 'flex-bbg-price-method'", shared)
        for filename in ('web/app.js', 'web/flexible_benchmarks.js'):
            source = (ROOT / filename).read_text(encoding='utf-8')
            self.assertIn('RFQBloombergCapturePanel.mount(', source)
            self.assertIn("methodPicker.setBusy('api', value)", source)


@unittest.skipUnless(shutil.which('node'), 'Node is required for UI state checks')
class MethodInteractionTests(unittest.TestCase):
    def run_js(self, script):
        result = subprocess.run([shutil.which('node'), '-e', "const assert=require('assert');\n" + script],
                                cwd=ROOT, capture_output=True, text=True, timeout=20)
        self.assertEqual(result.returncode, 0, result.stderr)

    def panel_script(self, script):
        self.run_js("""
const stored=new Map(); global.localStorage={getItem:k=>stored.get(k),setItem:(k,v)=>stored.set(k,v)};
const methods=require('./web/bbg_capture_panel.js');
function panel() {
  const choices=['api','screen'].map(value=>({value,checked:false,disabled:false,
    addEventListener(type,fn){this[type]=fn;}}));
  const sections=choices.map(input=>({dataset:{methodPanel:input.value},hidden:false}));
  const status={textContent:''};
  const draft={net_premium:'1.234567890123456789',valuation_at:'2026-10-04T16:30:00.123456+08:00'};
  return {dataset:{},choices,sections,status,draft,
    querySelectorAll:s=>s==='[data-method-choice]'?choices:sections,querySelector:()=>status};
}
function visible(p){return p.sections.filter(s=>!s.hidden).map(s=>s.dataset.methodPanel);}
""" + script)

    def test_select_one_method_and_preserve_inputs_and_last_choice(self):
        self.panel_script("""
const p=panel(), before=JSON.stringify(p.draft), control=methods.mount(p);
assert.deepEqual(visible(p),['screen']);
for (const method of ['api','screen']) {
  assert(control.select(method)); assert.deepEqual(visible(p),[method]);
  assert.equal(p.choices.filter(r=>r.checked).length,1);
  assert.equal(JSON.stringify(p.draft),before);
}
assert.equal(control.select('invented'),false); assert.deepEqual(visible(p),['screen']);
p.choices[0].checked=true; p.choices[0].change();
assert.deepEqual(visible(p),['api']); assert.equal(stored.get('rfq.benchmark-method'),'api');
const flex=panel(); methods.mount(flex); assert.deepEqual(visible(flex),['api']);
assert.equal(methods.mount(p),control); // rebinding does not replace nodes or price drafts
methods.mount(flex).select('screen');
methods.mount(p,{canSwitch:()=>true}); assert.deepEqual(visible(p),['screen']);
assert.equal(JSON.stringify(p.draft),before); // schema switch follows the last method, not an old panel
control.setBusy('capture',true);
methods.mount(flex).select('api');
methods.mount(p,{canSwitch:()=>true}); assert.deepEqual(visible(p),['screen']); // never hide a busy panel
control.setBusy('capture',false);
const fs=require('fs'),vm=require('vm');
const source=fs.readFileSync('./web/flexible_benchmarks.js','utf8'),start=source.indexOf('  function mount(');
const reuse=source.slice(start,source.indexOf('    preview = null;',start))+'}';
const context={session_id:'rfq'},container={querySelector:s=>s==='[data-count]'?{}:p};
const sandbox={contextKey:JSON.stringify(context),busy:false,run:null,RFQBloombergCapturePanel:methods};
vm.createContext(sandbox);vm.runInContext(reuse,sandbox);
sandbox.mount(container,{context});assert.deepEqual(visible(p),['api']);
assert.equal(JSON.stringify(p.draft),before); // reused Flexible view follows the preference without rebuilding rows
""")

    def test_busy_locks_keep_current_panel_visible_until_all_operations_end(self):
        self.panel_script("""
const p=panel(), c=methods.mount(p);
c.setBusy('capture',true); c.setBusy('api',true);
assert(p.choices.every(r=>r.disabled)); assert.equal(c.select('screen'),false);
assert.deepEqual(visible(p),['screen']); assert.match(p.status.textContent,/stop capture before switching/);
c.setBusy('capture',false); assert(p.choices.every(r=>r.disabled));
c.setBusy('api',false); assert(p.choices.every(r=>!r.disabled));
assert(c.select('screen')); assert.deepEqual(visible(p),['screen']);
""")

    def test_live_capture_guard_and_viewer_navigation_do_not_change_prices(self):
        self.panel_script("""
const p=panel(); let active=true;
const c=methods.mount(p,{canSwitch:()=>!active});
assert.equal(c.select('api'),false); assert(p.choices.every(r=>r.disabled));
active=false; c.refresh(); assert(c.select('api'));
const before=JSON.stringify(p.draft);
c.configure({canSwitch:()=>true}); // view-only selection is not a financial write
assert(c.select('screen')); assert.equal(JSON.stringify(p.draft),before);
""")

    def test_unavailable_preference_storage_does_not_break_manual_or_capture_ui(self):
        self.run_js("""
global.localStorage={getItem(){throw Error('blocked')},setItem(){throw Error('blocked')}};
const methods=require('./web/bbg_capture_panel.js');
const inputs=['api','screen'].map(value=>({value,addEventListener(){}}));
const sections=inputs.map(i=>({dataset:{methodPanel:i.value}}));
const p={dataset:{},querySelector:()=>null,querySelectorAll:s=>s==='[data-method-choice]'?inputs:sections};
const c=methods.mount(p); assert(c.select('api')); assert.equal(p.dataset.method,'api');
""")

    def test_flexible_clone_remaps_root_id_not_only_descendants(self):
        self.run_js("""
function node(){return {id:'bbgCapturePanel',cloneNode:node,querySelectorAll:()=>[],
 get outerHTML(){return '<div id="'+this.id+'" class="bbg-capture-panel"></div>';}};}
global.document={querySelector:selector=>{assert.equal(selector,'#bbgCapturePanel');return node();}};
const methods=require('./web/bbg_capture_panel.js');
assert.equal(methods.flexibleHTML(),'<div id="flex-bbgCapturePanel" class="bbg-capture-panel"></div>');
""")

    def test_api_fetch_locks_and_releases_selector_on_success_and_failure(self):
        self.run_js("""
const api=require('./web/bop_benchmarks.js');
(async()=>{
 for (const complete of [true,false]) {
  const nodes={}, context={session_id:'rfq',expected_revision_id:'r1',expected_row_version:1};
  const root={querySelector:s=>nodes[s]||(nodes[s]={value:'__all__',textContent:'',dataset:{},setAttribute(){},options:[{value:'__all__',disabled:false}]})};
  let finish, applied=0; const busy=[];
  const options={context:()=>context,valid:()=>true,ticket:()=>({context}),onBusy:v=>busy.push(v),
   preview:()=>applied++,fetch:async(url,request)=>{
    assert.equal(url,'/api/bbg-api-prices'); const body=JSON.parse(request.body);
    if(body.action==='plan') return {ok:true,json:async()=>({available:true,errors:[],rows:[{key:'s1',label:'Jan27',mapping:{buy_bop_id:'BOPBUY',sell_bop_id:'BOPSELL'}}]})};
    assert.deepEqual(body.structure_ids,['s1']);
    return new Promise(resolve=>{finish=()=>resolve({ok:true,json:async()=>({context,complete,preview_id:'p1',count:1,benchmarks:{s1:{net_premium:'1.2345'}}})});});
   }};
  api.mount(root,options); await new Promise(setImmediate);
  const pending=nodes['[data-api-fetch]'].onclick();
  assert.deepEqual(busy,[true]); assert(nodes['[data-api-fetch]'].disabled);
  finish(); await pending;
  assert.deepEqual(busy,[true,false]); assert.equal(applied,Number(complete));
  if(!complete) assert.match(nodes['[data-api-status]'].textContent,/incomplete preview/);
 }
})().catch(e=>{console.error(e);process.exit(1)});
""")

    def test_standard_save_unlocks_selector_after_render_or_error(self):
        self.panel_script("""
const fs=require('fs'),vm=require('vm'),app=fs.readFileSync('./web/app.js','utf8');
const handler=app.slice(app.indexOf('async function handleSaveBbgBenchmarks()'),
 app.indexOf("if (typeof window !== 'undefined'",app.indexOf('async function handleSaveBbgBenchmarks()')));
const helper=app.slice(app.indexOf('function setBbgMethodBusy('),app.indexOf('let localBbgRun = null;'));
(async()=>{
 for(const ok of [true,false]) {
  const p=panel(), c=methods.mount(p); let finish, sandbox;
  const context={session_id:'rfq',expected_revision_id:'r1',expected_row_version:1};
  const rows={s1:{premium:'1.234567890123456789',timestamp:'16:30:00'}};
      sandbox={bbgSaveInFlight:false,localBbgStarting:false,localBbgPolling:null,bbgDraft:{context,rows},bbgPreview:null,revisionTokens:null,
   BloombergReview:{sameContext:()=>true,serialize:r=>r},
   state:{session:{structure_schema_version:1}},captureBbgDraft(){},bbgCurrentContext:()=>context,
   saveBbgBtn:{disabled:false},bbgTableBody:{querySelectorAll:()=>[]},showToast(){},
   $:selector=>{assert.equal(selector,'#bbgCapturePanel');return p;},
   renderBbgTable:()=>c.configure({canSwitch:()=>!sandbox.bbgSaveInFlight}),
   CustomEvent:class{},window:{RFQBloombergCapturePanel:methods,dispatchEvent(){},fetch:()=>new Promise(resolve=>{
    finish=()=>resolve({ok,status:500,json:async()=>ok?{benchmarks:rows,benchmark_count:1}:{error:'save failed'}});
   })}};
  c.configure({canSwitch:()=>!sandbox.bbgSaveInFlight});
  vm.createContext(sandbox);vm.runInContext(helper+handler,sandbox);
  const pending=sandbox.handleSaveBbgBenchmarks();
  assert(p.choices.every(r=>r.disabled)); finish(); await pending;
  assert.equal(sandbox.bbgSaveInFlight,false);assert(p.choices.every(r=>!r.disabled));
  assert(c.select('api')); // successful table re-render must not leave radios disabled
 }
})().catch(e=>{console.error(e);process.exit(1)});
""")
