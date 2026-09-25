"""Shared filter state and async race guards without operational browser data."""
from pathlib import Path
import subprocess
import unittest

WEB = Path(__file__).resolve().parents[1] / 'web'


class TestAnalysisScopeUI(unittest.TestCase):
    def run_js(self, script):
        result = subprocess.run(['node', '-e', script, str(WEB)], capture_output=True, text=True, timeout=20)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_filter_sync_restore_url_encoding_and_guarded_edits(self):
        self.run_js(r'''
const fs=require('fs'),vm=require('vm'),path=require('path'),assert=require('assert');
function host() {
 const list={dataset:{},nodes:[],set innerHTML(s){this.nodes=[...s.matchAll(/data-analysis-cp="([^"]+)"/g)].map(m=>({dataset:{analysisCp:m[1]}}));},querySelectorAll(){return this.nodes;}};
 const nodes={'[data-cp-list]':list};
 return {dataset:{},classList:{toggle(){}},querySelector(s){return nodes[s]||(nodes[s]={});},addEventListener(type,fn){this[type]=fn;}};
}
const hosts=[host(),host()],events=[]; let allow=true,storage;
const window={location:{origin:'http://localhost'},dispatchEvent(e){events.push(e.type);return allow;}};
const context={window,URL,CustomEvent:class{constructor(type){this.type=type;}},
 document:{querySelectorAll:()=>hosts,addEventListener(){}},sessionStorage:{getItem:()=>null,setItem:(k,v)=>storage=v}};
vm.runInNewContext(fs.readFileSync(path.join(process.argv[1],'analysis_scope.js'),'utf8'),context);
const api=window.RFQAnalysisScope;
api.learn({available_cps:['ANZ','SCBB/S','CITI']},'daily');
const input=hosts[0].querySelector('[data-cp-list]').nodes.find(n=>n.dataset.analysisCp==='SCBB/S');
input.matches=()=>true;input.checked=false;hosts[0].change({target:input});
assert.equal(api.revision(),1);
assert.equal(api.url('/api/summary?include_synthetic=false'),'/api/summary?include_synthetic=false&exclude_cp=SCBB%2FS');
assert.equal(hosts[1].querySelector('[data-cp-list]').nodes.find(n=>n.dataset.analysisCp==='SCBB/S').checked,false);
assert(events.includes('rfq-analysis-change'));assert.equal(storage,'["SCBB/S"]');
allow=false;hosts[1].querySelector('[data-all-cps]').onclick();assert.equal(api.revision(),1);
allow=true;hosts[1].querySelector('[data-all-cps]').onclick();assert.equal(api.revision(),2);
assert.equal(api.url('/api/summary'),'/api/summary');
hosts[0].querySelector('[data-no-cps]').onclick();assert.equal(JSON.parse(storage).length,3);
assert(hosts[1].querySelector('[data-cp-list]').nodes.every(n=>!n.checked));
api.learn({available_cps:['NewCP','ANZ']},'analytics');
assert(hosts[1].querySelector('[data-cp-list]').nodes.find(n=>n.dataset.analysisCp==='NewCP').checked);
''')

    def test_out_of_order_summary_response_never_overwrites_new_rankings(self):
        self.run_js(r'''
const fs=require('fs'),vm=require('vm'),path=require('path'),assert=require('assert');
const app=fs.readFileSync(path.join(process.argv[1],'app.js'),'utf8');
const source=app.slice(app.indexOf('async function loadSummaryMatrix()'),app.indexOf('function metricSortLabel('));
const pending=[],renders=[];let revision=0;
const ctx={summaryRequestSequence:0,state:{session:{},insightDirtyCPs:new Set()},window:{RFQAnalysisScope:{revision:()=>revision,url:p=>p,learn(){}}},
 $:()=>({classList:{add(){},remove(){}}}),rfqFetch:()=>new Promise(resolve=>pending.push(resolve)),
 insightRationaleInput:null,insightSaveStatus:null,showToast(){throw Error('Unexpected error')},renderSummaryDashboard:data=>renders.push(data)};
vm.runInNewContext(source,ctx);
(async()=>{
 const old=ctx.loadSummaryMatrix();revision++;const fresh=ctx.loadSummaryMatrix();
 pending[1]({ok:true,json:async()=>({cp_summaries:['CITI']})});await fresh;
 pending[0]({ok:true,json:async()=>({cp_summaries:['ANZ','CITI']})});await old;
 assert.equal(renders.length,1);assert.deepEqual(renders[0].cp_summaries,['CITI']);
})().catch(e=>{console.error(e);process.exitCode=1});
''')

    def test_bloomberg_uses_single_canonical_layout(self):
        html = (WEB / 'index.html').read_text(encoding='utf-8')
        flexible = (WEB / 'flexible_benchmarks.js').read_text(encoding='utf-8')
        shared = (WEB / 'bbg_capture_panel.js').read_text(encoding='utf-8')
        self.assertEqual(html.count('class="bbg-capture-panel"'), 1)
        self.assertIn('RFQBloombergCapturePanel.flexibleHTML()', flexible)
        self.assertNotIn('class="bbg-pathway-card', flexible)
        self.assertIn("cloneNode(true)", shared)
        self.assertIn("'aria-labelledby'", shared)
        self.assertLess(html.index('src="bbg_capture_panel.js'), html.index('src="flexible_benchmarks.js'))


if __name__ == '__main__':
    unittest.main()
