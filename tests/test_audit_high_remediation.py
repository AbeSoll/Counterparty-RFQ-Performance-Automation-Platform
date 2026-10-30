"""Regression evidence for EX-02, PB-01, FE-01, FE-04 and FE-22."""
from copy import deepcopy
from pathlib import Path
import subprocess
import unittest

import openpyxl
from analytics_engine import calculate_session_summary
from dashboard_metrics import comparison
from rfq_platform.application.flexible_excel import populate_flexible_sheet
try:
    from tests import test_flexible_rfq_excel as excel_fixture
except ImportError:
    import test_flexible_rfq_excel as excel_fixture


class TestAuditHighRemediation(unittest.TestCase):
    def test_bbg_eligibility_is_identical_across_consumers(self):
        quote = dict(tenor='Jan27', band='-5', premium=2, atm_strike=80, lower_strike=75)
        benchmark = dict(premium=1, atm_strike=80, lower_strike=75)
        cases = [({}, {}, True), ({'atm_strike': None}, {}, False),
                 ({}, {'lower_strike': None}, False), ({'atm_strike': 'NaN'}, {}, False),
                 ({'atm_strike': 75, 'lower_strike': 80}, {}, False),
                 ({}, {'lower_strike': 74}, False),
                 ({'atm_strike': '80.0001', 'lower_strike': '75.0001'}, {}, True),
                 ({'atm_strike': '80.0002', 'lower_strike': '75.0002'}, {}, False),
                 ({'is_synthetic': True}, {}, False)]
        cases += [({'strike_source': source}, {}, False)
                  for source in ('inferred', 'assumed', 'rfq_context', 'benchmark')]
        for changes, bm_changes, eligible in cases:
            with self.subTest(changes=changes, benchmark=bm_changes):
                session = dict(date='2030-01-01', tenors=['Jan27'], bands=['-5'],
                               counterparties=['ANZ'], bbg_benchmarks={'Jan27|-5': dict(benchmark, **bm_changes)})
                approved = {'ANZ': {'quotes': [dict(quote, **changes)]}}
                original = deepcopy(approved)
                summary = calculate_session_summary(session, approved, include_synthetic=True)
                row = next(r for r in summary['cp_summaries'] if r['cp_name'] == 'ANZ')
                self.assertEqual(row['avg_delta_bbg'], 1.0 if eligible else None)
                dashboard = comparison({'session': session, 'approved_cps': approved}, 'Jan27', '-5')
                self.assertEqual(dashboard['rows'][0]['comparable'], eligible)
                self.assertEqual(approved, original)

    def test_export_clears_unused_slots_and_supports_larger_panels(self):
        fixture = excel_fixture.TestFlexibleExcelExport()
        fixture.setUp()
        for count in (3, 17):
            with self.subTest(count=count):
                ws = openpyxl.Workbook().active
                for address in ('N20', 'M17', 'V17', 'G3', 'R10', 'N300'):
                    ws[address] = 'OLD QUOTE'
                session = deepcopy(fixture.session)
                session['requested_structures'] = session['requested_structures'][:2]
                cps = ['ANZ'] + [f'CP{i}' for i in range(1, count)]
                populate_flexible_sheet(ws, session, fixture.approved_cps, counterparties=cps)
                self.assertFalse(any(c.value == 'OLD QUOTE' for row in ws for c in row))
                self.assertEqual(ws.max_row, 16 + 2 * max(15, count))
                self.assertEqual(ws.cell(17 + max(15, count), 12).value, 'ANZ')
                self.assertEqual(ws.cell(17, 14).value, 1.83)
                if count == 3:
                    self.assertIsNone(ws['N20'].value)
                    self.assertIsNone(ws['G3'].value)

    def test_frontend_failures_preserve_state_and_benchmark_tokens(self):
        script = r'''
const fs=require('fs'), vm=require('vm'), assert=require('assert');
const app=fs.readFileSync('web/app.js','utf8');
function fn(name){
  const start=app.search(new RegExp('^(?:async )?function '+name+'\\(', 'm'));
  const tail=app.slice(start);
  if(name==='rfqFetch') return tail.slice(0,tail.indexOf('\nconst state ='));
  const next=tail.slice(1).search(/^(?:async )?function /m);
  return next<0?tail:tail.slice(0,next+1);
}
(async()=>{
  for(const name of ['handleResetSession','loadSessionList','loadSessionData']) {
    for(const response of [{ok:false,status:500,json:async()=>({})},
      {ok:false,status:409,json:async()=>({error:'Revision conflict'})},
      {ok:true,status:200,json:async()=>({error:'Rejected'})},
      {ok:true,status:200,json:async()=>{throw Error('Invalid JSON');}}]) {
      const toasts=[];
      const s={state:{session:{bbg_benchmarks:{original:1}},approvedCPs:{ANZ:{}}},
        showConfirmDialog:async()=>true, rfqFetch:async()=>response,
        showToast:(...x)=>toasts.push(x), console:{error(){}},updateMasterSyncBadge(){},
        invalidateCumulativeReport(){},syncMasterExcelExport(){}};
      vm.createContext(s);vm.runInContext(fn(name),s); await s[name]();
      assert.equal(s.state.session.bbg_benchmarks.original,1);
      assert(s.state.approvedCPs.ANZ); assert(toasts.some(t=>t[1]==='error'));
      assert(!toasts.some(t=>t[1]==='success'));
    }
  }
  const s={state:{lastSummaryData:{},summaryLoadedFor:'a',bbgPaintKey:'a'},
    revisionTokens:{session_id:'a',expected_revision_id:'r1',expected_row_version:1},
    revisionMutations:new Set(['/api/bbg-benchmark']), window:{fetch:async(url,options)=>{
      s.sent=JSON.parse(options.body);
      return {ok:true,clone:()=>({json:async()=>({revision_tokens:{session_id:'a',expected_revision_id:'r2'}})})};
    }}};
  vm.createContext(s);vm.runInContext(fn('rfqFetch'),s);
  await s.rfqFetch('/api/bbg-benchmark',{method:'POST',body:JSON.stringify({benchmarks:{}})});
  assert.equal(s.sent.expected_revision_id,'r1');
  assert.equal(s.state.lastSummaryData,null);
  assert.equal(s.state.summaryLoadedFor,'');
  assert.equal(s.revisionTokens.expected_revision_id,'r1'); // Handler owns adoption after context check.
  await s.rfqFetch('/api/bbg-benchmark',{method:'POST',body:JSON.stringify({expected_revision_id:'old'})});
  assert.equal(s.sent.expected_revision_id,'old'); // Never rebind stale draft to latest revision.
  const b=require('./web/bloomberg.js');
  for(const outcome of ['saved','switched','conflict']) {
    const context={session_id:'a',expected_revision_id:'r1',expected_row_version:1};
    const row={atm_strike:80,lower_strike:75,premium:1,swap_ref:80,timestamp:'16:00:00'};
    let finish;
    const h={BloombergReview:b,revisionTokens:{...context},revisionMutations:s.revisionMutations,
      state:{session:{session_id:'a',bbg_benchmarks:{original:1}}},bbgDraft:{context,rows:{'Jan27|-5':row}},
      bbgPreview:null,bbgSaveInFlight:false,localBbgStarting:false,localBbgPolling:null,saveBbgBtn:{},bbgTableBody:{querySelectorAll:()=>[]},setBbgMethodBusy(){},
      bbgCurrentContext:()=>h.revisionTokens,captureBbgDraft(){},renderBbgTable(){},showToast(){},
      CustomEvent:class{},window:{dispatchEvent(){},fetch:()=>new Promise(r=>{finish=r;})}};
    vm.createContext(h);vm.runInContext(fn('rfqFetch')+fn('handleSaveBbgBenchmarks'),h);
    const pending=h.handleSaveBbgBenchmarks();
    if(outcome==='switched') h.revisionTokens={session_id:'b',expected_revision_id:'other'};
    const data={benchmarks:{saved:1},revision_tokens:{...context,expected_revision_id:'r2'}};
    finish({ok:outcome!=='conflict',status:409,json:async()=>data,clone:()=>({json:async()=>data})});
    await pending;
    assert.equal(h.state.session.bbg_benchmarks.saved,outcome==='saved'?1:undefined);
    assert.equal(h.revisionTokens.expected_revision_id,outcome==='saved'?'r2':outcome==='switched'?'other':'r1');
  }
})().catch(e=>{console.error(e);process.exit(1);});
'''
        result = subprocess.run(['node', '-e', script], cwd=Path(__file__).resolve().parents[1],
                                capture_output=True, text=True, timeout=30)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
