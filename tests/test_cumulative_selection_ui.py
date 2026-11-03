"""Regression proof: report reloads must not silently re-include excluded RFQs."""
from pathlib import Path
import shutil
import subprocess
import unittest

ROOT = Path(__file__).resolve().parents[1]


@unittest.skipUnless(shutil.which('node'), 'Node required')
class CumulativeSelectionUI(unittest.TestCase):
    def test_scope_restoration_is_exact_and_storage_failures_are_nonblocking(self):
        script = r'''
const fs=require('node:fs'),vm=require('node:vm'),assert=require('node:assert/strict');
const source=fs.readFileSync(process.argv[1],'utf8'),stored=new Map();
let blocked=false;
const storage={getItem:k=>{if(blocked)throw Error('blocked');return stored.get(k)||null},setItem:(k,v)=>{if(blocked)throw Error('blocked');stored.set(k,v)}};
function fresh(schema=2) {
  const nodes=new Map(Object.entries({cumulativeScope:'monthly',monthlyMonthPicker:'2026-11',cumulativeAsOf:'2026-11-02',cumulativeDateFrom:'',cumulativeDateTo:''}).map(([id,value])=>['#'+id,{value,dataset:{}}]));
  const ctx={window:{sessionStorage:storage},$:id=>nodes.get(id),sessionPickerData:[{session_id:'a'},{session_id:'b'},{session_id:'c'}],
    state:{session:{date:'2026-11-02',structure_schema_version:schema},cumulativeSelectionKey:'',monthlySelectedSessionIds:new Set(),monthlyAvailableSessions:[{session_id:'a'},{session_id:'b'},{session_id:'c'}]}};
  vm.createContext(ctx);
  for (const name of ['defaultCumulativeDate','defaultCumulativeMonth','cumulativeRequestState','readCumulativePreferences','rememberCumulativeSelection','restoreCumulativeControls','restoreCumulativeSelection']) {
    const match=source.match(new RegExp('^function '+name+'\\([^]*?^}', 'm'));assert.ok(match,name);vm.runInContext(match[0],ctx);
  }
  ctx.nodes=nodes;return ctx;
}
function range(ctx,from='2026-09-28',to='2026-10-09') {
  ctx.nodes.get('#cumulativeScope').value='custom';ctx.nodes.get('#cumulativeDateFrom').value=from;ctx.nodes.get('#cumulativeDateTo').value=to;
  return ctx.cumulativeRequestState();
}
let ctx=fresh(),request=range(ctx);
ctx.state.cumulativeSelectionKey=request.key;ctx.state.monthlySelectedSessionIds=new Set(['b','c']);ctx.rememberCumulativeSelection();
// A fresh page restores the period, view and exact subset before its first request.
ctx=fresh();assert.equal(ctx.restoreCumulativeControls(),true);request=ctx.cumulativeRequestState();ctx.restoreCumulativeSelection(request);
assert.equal(ctx.nodes.get('#cumulativeDateFrom').value,'2026-09-28');assert.equal(ctx.nodes.get('#cumulativeDateTo').value,'2026-10-09');
assert.deepEqual([...ctx.state.monthlySelectedSessionIds],['b','c']);
// A hidden month changed by another active RFQ cannot change a custom range's identity.
ctx.nodes.get('#monthlyMonthPicker').value='2026-08';assert.equal(ctx.cumulativeRequestState().key,request.key);
// Another range and another structure mode do not inherit the exclusion.
let other=fresh();other.restoreCumulativeSelection(range(other,'2026-10-01','2026-10-31'));assert.equal(other.state.cumulativeSelectionKey,'');
other=fresh(1);other.restoreCumulativeSelection(range(other));assert.equal(other.state.cumulativeSelectionKey,'');
// Session switches clear memory, but the saved subset is recoverable.
ctx.state.cumulativeSelectionKey='';ctx.state.monthlySelectedSessionIds=new Set();ctx.restoreCumulativeSelection(ctx.cumulativeRequestState());
assert.deepEqual([...ctx.state.monthlySelectedSessionIds],['b','c']);
// Explicit Select all supersedes the saved exclusion and admits new RFQs.
ctx.state.monthlySelectedSessionIds=new Set(['a','b','c']);ctx.rememberCumulativeSelection();
other=fresh();other.restoreCumulativeControls();other.sessionPickerData.push({session_id:'new'});other.restoreCumulativeSelection(other.cumulativeRequestState());
assert.equal(other.state.cumulativeSelectionKey,'');
// An explicit empty choice, including a deleted subset, never becomes All.
ctx.state.monthlySelectedSessionIds=new Set();ctx.rememberCumulativeSelection();
other=fresh();other.restoreCumulativeControls();other.restoreCumulativeSelection(other.cumulativeRequestState());
assert.equal(other.state.monthlySelectedSessionIds.size,0);assert.equal(other.state.cumulativeSelectionKey,other.cumulativeRequestState().key);
ctx.state.monthlySelectedSessionIds=new Set(['gone']);ctx.rememberCumulativeSelection();
other=fresh();other.restoreCumulativeControls();other.restoreCumulativeSelection(other.cumulativeRequestState());assert.equal(other.state.monthlySelectedSessionIds.size,0);
// Choosing the selected-RFQ view remains a deliberate choice after reload.
ctx.rememberCumulativeSelection('single');other=fresh();assert.equal(other.restoreCumulativeControls(),false);
// Broken/blocked storage cannot break ordinary analysis or inject invalid selections.
stored.set('rfq.analysis.cumulative.v1','{broken');other=fresh();assert.equal(other.restoreCumulativeControls(),false);other.restoreCumulativeSelection(range(other));
blocked=true;other=fresh();assert.equal(other.restoreCumulativeControls(),false);request=range(other);other.state.cumulativeSelectionKey=request.key;other.rememberCumulativeSelection();
assert.equal(other.state.cumulativeSelectionKey,request.key);
// A late cumulative response must not undo a newer switch to Single RFQ.
blocked=false;stored.clear();
ctx=fresh();request=range(ctx);ctx.state.cumulativeSelectionKey=request.key;ctx.state.monthlySelectedSessionIds=new Set(['b','c']);ctx.rememberCumulativeSelection();
const view={active:true};
ctx.nodes.set('#btnViewMonthlyCumulative',{classList:{contains:()=>view.active}});
ctx.nodes.set('#monthlyCumulativeViewContainer',{classList:{add(){},remove(){}}});
ctx.monthlyRequestSequence=0;ctx.revisionTokens={};ctx.URLSearchParams=URLSearchParams;
ctx.invalidateCumulativeReport=()=>ctx.monthlyRequestSequence++;
ctx.syncCumulativeScopeControls=ctx.updateSummaryMethodNote=ctx.syncMasterExcelExport=ctx.renderMonthlyCumulativeDashboard=()=>{};
ctx.cumulativeAvailableSessions=data=>data.available_sessions;
ctx.showToast=message=>{throw Error(message)};
for(const name of ['cumulativeFingerprint','loadMonthlyCumulativeSummary']) {
  const match=source.match(new RegExp('^(?:async )?function '+name+'\\([^]*?^}', 'm'));assert.ok(match,name);vm.runInContext(match[0],ctx);
}
let finish;
ctx.rfqFetch=()=>new Promise(resolve=>{finish=resolve});
(async()=>{
  const pending=ctx.loadMonthlyCumulativeSummary();
  view.active=false;ctx.rememberCumulativeSelection('single');
  assert.equal(ctx.readCumulativePreferences().active.view,'single');
  finish({ok:true,json:async()=>({available_sessions:ctx.state.monthlyAvailableSessions,selected_session_ids:['b','c'],analysis_scope:{visible_cps:['A']}})});
  await pending;
  assert.equal(ctx.readCumulativePreferences().active.view,'single');
  assert.equal(fresh().restoreCumulativeControls(),false);
})().catch(error=>{console.error(error);process.exitCode=1});
'''
        result = subprocess.run([shutil.which('node'), '-e', script, str(ROOT/'web/app.js')], cwd=ROOT, capture_output=True, text=True, timeout=30)
        self.assertEqual(result.returncode, 0, result.stdout+result.stderr)


if __name__ == '__main__':
    unittest.main()
