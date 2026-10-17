"""Offline browser-function proof of export routing and stale-scope protection."""
from pathlib import Path
import shutil
import subprocess
import unittest


@unittest.skipUnless(shutil.which('node'), 'Node required')
class CumulativeExportUITests(unittest.TestCase):
    def test_routing_cutoffs_empty_selection_and_download_races(self):
        script = r'''
const fs=require('node:fs'),vm=require('node:vm'),assert=require('node:assert/strict');
const source=fs.readFileSync(process.argv[1], 'utf8');
let cumulative=true, pending=false, error=false, cpRevision=0;
const nodes=new Map();
nodes.set('#btnViewMonthlyCumulative',{classList:{contains:()=>cumulative}});
nodes.set('#monthlyCumulativeViewContainer',{classList:{contains:k=>k==='analysis-pending'?pending:error}});
for (const [id,value] of [['cumulativeScope','monthly'],['monthlyMonthPicker','2026-09'],['cumulativeAsOf','2026-09-15'],
  ['cumulativeDateFrom','2026-08-31'],['cumulativeDateTo','2026-09-15'],['flexCumulativeStructurePicker','']]) nodes.set('#'+id,{value});
const calls=[],clicks=[],toasts=[];
const context={console,URLSearchParams,monthlyRequestSequence:1,revisionTokens:{},
  window:{RFQAnalysisScope:{url:x=>x+'?cp='+cpRevision,revision:()=>cpRevision}},
  state:{session:{session_id:'synthetic',date:'2026-09-15',structure_schema_version:2},
    monthlySelectedSessionIds:new Set(['synthetic']),cumulativeSelectionKey:'scope',lastMonthlyData:{report_id:'a'.repeat(32)}},
  $:key=>nodes.get(key),showToast:(...v)=>toasts.push(v),setTimeout:()=>{},
  URL:{createObjectURL:()=>'/synthetic-blob',revokeObjectURL(){}},
  document:{createElement:()=>({click(){clicks.push(this.download)},remove(){}}),body:{appendChild(){}}},
  rfqFetch:async url=>{calls.push(url);return {ok:true,blob:async()=>({size:1}),headers:{get:()=>''}}}
};
vm.createContext(context);
for(const name of ['defaultCumulativeDate','defaultCumulativeMonth','cumulativeRequestState','cumulativeFingerprint',
 'cumulativeExportProblem','syncMasterExcelExport','handleExportMasterExcel']) {
 const match=source.match(new RegExp('^(?:async )?function '+name+'\\([^]*?^}', 'm'));
 assert.ok(match,name);vm.runInContext(match[0],context);
}
function ready(){context.state.lastMonthlyData={report_id:'a'.repeat(32)};context.state.lastMonthlyFingerprint=context.cumulativeFingerprint();}
(async()=>{
 ready();await context.handleExportMasterExcel();assert.equal(calls.pop(),'/api/export-cumulative-excel?report_id='+'a'.repeat(32));
 assert.equal(clicks.length,1);
 for(const schema of [1,2]) {cumulative=false;context.state.session.structure_schema_version=schema;await context.handleExportMasterExcel();
 assert.equal(calls.pop(),'/api/export-excel?session_id=synthetic');}
 cumulative=true;ready();pending=true;await context.handleExportMasterExcel();assert.equal(calls.length,0);pending=false;
 ready();cpRevision++;await context.handleExportMasterExcel();assert.equal(calls.length,0);
 ready();context.state.monthlySelectedSessionIds.clear();await context.handleExportMasterExcel();assert.equal(calls.length,0);
 context.state.monthlySelectedSessionIds.add('synthetic');
 for(const scope of ['mtd','ytd']){nodes.get('#cumulativeScope').value=scope;const request=context.cumulativeRequestState();
 assert.equal(request.monthStr,'2026-09');assert.equal(request.dateTo,'2026-09-15');}
 nodes.get('#cumulativeScope').value='custom';const request=context.cumulativeRequestState();assert.equal(request.dateFrom,'2026-08-31');
 assert.equal(request.dateTo,'2026-09-15');
 ready();let resolve;context.rfqFetch=url=>{calls.push(url);return new Promise(r=>resolve=r)};
 const count=clicks.length, download=context.handleExportMasterExcel();cpRevision++;
 resolve({ok:true,blob:async()=>({size:1}),headers:{get:()=>''}});await download;
 assert.equal(clicks.length,count);assert.match(toasts.at(-1)[0],/Selection changed/);
})().catch(e=>{console.error(e);process.exitCode=1});
'''
        root = Path(__file__).resolve().parents[1]
        completed = subprocess.run([shutil.which('node'), '-e', script, str(root/'web/app.js')],
                                   capture_output=True, text=True, timeout=30)
        self.assertEqual(completed.returncode, 0, completed.stdout+completed.stderr)
