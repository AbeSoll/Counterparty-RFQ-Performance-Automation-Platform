"""Synthetic browser-JS proof of date retention and readable shift labels."""
from pathlib import Path
import shutil
import subprocess
import unittest

ROOT = Path(__file__).resolve().parents[1]


class SessionDatetimeUI(unittest.TestCase):
    def test_cumulative_rfqs_are_collapsed_and_keyboard_selection_survives_refresh(self):
        if not shutil.which('node'):
            self.skipTest('Node unavailable')
        script = r'''
const fs=require('fs'),vm=require('vm'),assert=require('assert');
const app=fs.readFileSync('./web/app.js','utf8');
const html=fs.readFileSync('./web/index.html','utf8');
assert.match(html,/<details id="monthlySessionSelection" class="rfq-selection">/);
assert(!/<details id="monthlySessionSelection"[^>]*\bopen/.test(html));
class Node {
 constructor(){this.children=[];this.dataset={};this.handlers={};this.scrollTop=0;this.textContent='';}
 set innerHTML(v){this.children=[];} get innerHTML(){return '';}
 append(...nodes){this.children.push(...nodes);}
 appendChild(node){this.children.push(node);}
 contains(node){return this.children.some(c=>c===node || c.contains(node));}
 addEventListener(k,f){this.handlers[k]=f;}
 focus(){doc.activeElement=this;}
}
const list=new Node(), summary=new Node(),doc={activeElement:null,createElement:()=>new Node()};
let refreshed=0;
const ctx={document:doc,window:{},RFQDates:require('./web/date_format.js'),sessionPickerData:[],
state:{session:{structure_schema_version:1},monthlySelectedSessionIds:new Set(['20301001-01','20301001-02'])},
$: id=>id==='#monthlySessionFilters'?list:id==='#monthlySessionSelectionLabel'?summary:null,
loadMonthlyCumulativeSummary:()=>refreshed++,rememberCumulativeSelection:()=>{},showToast:()=>{}};
vm.createContext(ctx);
vm.runInContext(app.slice(app.indexOf('function formatDateDDMMYYYY('),app.indexOf('function classificationMeta(')),ctx);
vm.runInContext(app.slice(app.indexOf('function cumulativeAvailableSessions('),app.indexOf('function updateSummaryMethodNote(')),ctx);
vm.runInContext(app.slice(app.indexOf('function renderMonthlySessionFilters('),app.indexOf('function getSortedMonthlyRankings(')),ctx);
const data={available_sessions:[{session_id:'20301001-01',date:'2030-10-01',exercise_sequence:1,rfq_t:'2030-10-02T01:00:00+08:00'},
{session_id:'20301001-02',date:'2030-10-01',exercise_sequence:2,rfq_t:'2030-10-02T02:00:00+08:00'}]};
ctx.renderMonthlySessionFilters(data);
assert.equal(summary.textContent,'All 2 RFQs');
assert.equal(list.children[0].children[1].textContent,'01 Oct 2030 · RFQ 1');
assert(!list.children[0].children[1].textContent.includes('Sent'));
assert(list.children[0].title.includes('02-10-2030 01:00:00'));
const checkbox=list.children[0].children[0]; checkbox.checked=false;checkbox.handlers.change();
assert.equal(refreshed,1);assert.equal(summary.textContent,'1 of 2 RFQs');
checkbox.focus();list.scrollTop=64;
ctx.renderMonthlySessionFilters(data);
assert.equal(doc.activeElement.dataset.sessionId,'20301001-01');
assert.equal(list.scrollTop,64);
assert.equal(list.children[0].children[0].checked,false);
assert.equal(list.children[1].children[0].checked,true);

// Mixed synthetic responses must only expose RFQs matching the active ATM/Flex mode.
const mixedSessions=[...data.available_sessions,
 {session_id:'flex-flag',date:'2030-10-01',is_flexible:true},
 {session_id:'flex-schema',date:'2030-10-01',structure_schema_version:2}];
for(const field of ['available_sessions','sessions']) {
 for(const [schema,expectedIds] of [[1,['20301001-01','20301001-02']],[2,['flex-flag','flex-schema']]]) {
  ctx.state.session={structure_schema_version:schema};
  ctx.state.monthlySelectedSessionIds=new Set(mixedSessions.map(s=>s.session_id));
  doc.activeElement=null;
  const response={[field]:mixedSessions};
  ctx.renderMonthlySessionFilters(response);
  assert.deepEqual(list.children.map(row=>row.children[0].dataset.sessionId),expectedIds);
  assert.equal(summary.textContent,'All 2 RFQs');
  const first=list.children[0].children[0],before=refreshed;
  first.checked=false;first.handlers.change();
  assert.equal(refreshed,before+1);assert.equal(summary.textContent,'1 of 2 RFQs');
  first.focus();list.scrollTop=64;
  ctx.renderMonthlySessionFilters(response);
  assert.equal(doc.activeElement.dataset.sessionId,expectedIds[0]);
  assert.equal(list.children[0].children[0].checked,false);
  assert.equal(list.children[1].children[0].checked,true);
  assert.equal(list.scrollTop,64);
 }
}
'''
        result=subprocess.run(['node','-e',script],cwd=ROOT,capture_output=True,text=True)
        self.assertEqual(result.returncode,0,result.stdout+result.stderr)

    def test_datetime_helpers_and_input_round_trip(self):
        if not shutil.which('node'):
            self.skipTest('Node unavailable')
        script = r'''
const fs=require('fs'),vm=require('vm'),assert=require('assert');
const dates=require('./web/date_format.js');
assert.equal(dates.timestamp('01:10:00','2030-10-02'),'2030-10-02T01:10:00+08:00');
assert.equal(dates.timestamp('25:10:00','2030-10-02'),'');
assert.equal(dates.timestamp('01:10:00','2030-02-30'),'');
assert.equal(dates.isoDate('2030-10-01T17:10:00Z'),'2030-10-02');
assert.equal(dates.responseInstant('01:12:00','2030-10-01','2030-10-02T01:10:00+08:00').toISOString(),'2030-10-01T17:12:00.000Z');
assert.equal(dates.responseInstant('00:03:00','2030-10-01','23:57:00').toISOString(),'2030-10-01T16:03:00.000Z');
const app=fs.readFileSync('./web/app.js','utf8');
const source=app.slice(app.indexOf('function setTimestampInputs('),app.indexOf('function extractTimestampFromText('));
const ctx={RFQDates:dates,state:{session:{date:'2030-10-01',rfq_t:'2030-10-02T01:10:00+08:00'}}};
vm.createContext(ctx);
vm.runInContext(app.slice(app.indexOf('function formatTimeString('),app.indexOf('function setTimestampInputs(')),ctx);
vm.runInContext(source,ctx);
const clock={value:'',dataset:{}},day={value:''};
ctx.setTimestampInputs(clock,day,'2030-10-01T17:10:00.123Z');
assert.equal(day.value,'2030-10-02');
assert.equal(clock.value,'01:10:00');
assert.equal(ctx.timestampInputValue(clock,day),'2030-10-01T17:10:00.123Z');
clock.value='01:11:00';
assert.equal(ctx.timestampInputValue(clock,day),'2030-10-02T01:11:00+08:00');
assert.equal(ctx.arrivalActualDate('01:12:00'),'2030-10-02');
'''
        result = subprocess.run(['node', '-e', script], cwd=ROOT, capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_labels_and_per_quote_response_latency(self):
        if not shutil.which('node'):
            self.skipTest('Node unavailable')
        script = r'''
const fs=require('fs'),vm=require('vm'),assert=require('assert');
const dates=require('./web/date_format.js');
const app=fs.readFileSync('./web/app.js','utf8');
const ctx={RFQDates:dates,sessionPickerData:[],window:{},document:{getElementById(){return null}}};
vm.createContext(ctx);
vm.runInContext(fs.readFileSync('./web/session_dropdown.js','utf8'),ctx);
vm.runInContext(app.slice(app.indexOf('function formatDateDDMMYYYY('),app.indexOf('function classificationMeta(')),ctx);
const label=ctx.rfqDropdownLabel({session_id:'20301001-02',date:'2030-10-01',exercise_sequence:2,rfq_t:'2030-10-02T01:10:00+08:00',activity_date_to:'2030-10-02'});
assert.equal(label,'01 Oct 2030 · RFQ 2');
assert(!label.includes('Sent'));
assert(!label.includes('NS'));
const details=ctx.rfqSessionDetails({session_id:'20301001-02',date:'2030-10-01',exercise_sequence:2,rfq_t:'2030-10-02T01:10:00+08:00',activity_date_to:'2030-10-02'});
assert(details.includes('NS'));
assert(details.includes('02-10-2030 01:10:00'));
vm.runInContext(fs.readFileSync('./web/flexible_quotes.js','utf8'),ctx);
const average=ctx.window.RFQFlexibleQuotes.averageQuoteLatency;
assert.equal(average({quotes:[{requested_at:'2030-10-02T01:10:00+08:00',quoted_at:'2030-10-02T01:12:00+08:00'}]},{date:'2030-10-01',rfq_t:'23:57:00'}),'+2m 0s');
assert.equal(average({quotes:[{quote_type:'Order',quoted_at:'2030-10-02T01:12:00+08:00'}]},{date:'2030-10-01',rfq_t:'23:57:00'}),'—');
'''
        result = subprocess.run(['node', '-e', script], cwd=ROOT, capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)


if __name__ == '__main__':
    unittest.main()
