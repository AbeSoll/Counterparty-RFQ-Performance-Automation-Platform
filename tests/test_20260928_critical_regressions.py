"""Midnight, multi-message latency, and evidence-label regressions."""
from copy import deepcopy
import shutil
import subprocess
import sys
from pathlib import Path
import unittest

sys.path.insert(0, str(Path(__file__).parent))
from flexible_rfq_helpers import flexible_example
from analytics_engine import response_seconds
from rfq_platform.domain.time import infer_response_datetime
from rfq_platform.application.flexible_comparison import calculate_flexible_summary
from rfq_platform.application.flexible_history import flexible_history
from rfq_platform.application.flexible_benchmarks import valuation_timestamp
from web_app import build_approved_record, parse_rfq_arrival_time


class CriticalRegressions(unittest.TestCase):
    def test_evening_blast_next_morning_and_clock_skew(self):
        self.assertEqual(infer_response_datetime('2026-09-23', '23:50:00', '00:10:00').isoformat(),
                         '2026-09-24T00:10:00+08:00')
        self.assertEqual(parse_rfq_arrival_time('00:10:00', '2026-09-23', '23:50:00').date().isoformat(),
                         '2026-09-24')
        self.assertEqual(response_seconds('23:50:00', '00:10:00', '2026-09-23'), 1200)
        self.assertIsNone(response_seconds('17:01:30', '17:01:00', '2026-09-23'))
        self.assertEqual(valuation_timestamp('00:10:00', '2026-09-23', '23:50:00', allow_clock=True),
                         '2026-09-24T00:10:00+08:00')
        arrival = parse_rfq_arrival_time('00:10:00', '2026-09-23', '23:50:00')
        approved = build_approved_record(cp_name='ANZ', arrival=arrival, quotes=[], draft={},
            review=dict(status='approved', review_acknowledged=True, review_reasons=[],
                        missing_keys=[], contains_synthetic=False), modifications=0)
        self.assertEqual(approved['received_at'], '2026-09-24T00:10:00+08:00')
        self.assertEqual(approved['rfq_a'], '00:10:00')

    def test_flexible_summary_averages_each_structure_timestamp(self):
        session, responses = flexible_example()
        session['rfq_t'] = '23:50:00'
        ids = [s['structure_id'] for s in session['requested_structures'][:2]]
        quotes = [dict(responses['ANZ']['quotes'][i], quoted_at=f'2030-09-25T00:{10+i*20:02d}:00+08:00')
                  for i in range(2)]
        summary = calculate_flexible_summary(session, {'ANZ': dict(responses['ANZ'], quotes=quotes)})
        anz = next(r for r in summary['cp_summaries'] if r['cp_name'] == 'ANZ')
        self.assertEqual(anz['quote_count'], 2)
        self.assertEqual(anz['responsiveness_sec'], 1800)  # 20m and 40m, not first response only

    def test_flexible_pairwise_evidence_is_economic_label(self):
        session, responses = flexible_example()
        one = deepcopy(responses['ANZ']['quotes'][0])
        two = dict(one, net_premium='1.90', buy_leg_premium=None, sell_leg_premium=None)
        payload = dict(session=session, approved_cps={
            'ANZ': dict(responses['ANZ'], quotes=[one]),
            'CITI': dict(responses['ANZ'], cp_name='CITI', quotes=[two]),
        })
        result = flexible_history({'one': payload})
        evidence = result['pairwise']['ANZ']['CITI']['evidence']
        self.assertEqual(len(evidence), 1)
        label = evidence[0]['structure_labels'][0]
        self.assertIn('·', label)
        self.assertIn('/', label)
        self.assertNotEqual(label, evidence[0]['structure_keys'][0])

    @unittest.skipUnless(shutil.which('node'), 'Node.js unavailable')
    def test_flexible_clock_format_and_excel_blob_download(self):
        script = r'''
const fs = require('fs'), vm = require('vm'), assert = require('assert');
const root = process.argv[1];
const flexible = fs.readFileSync(root + '/web/flexible_benchmarks.js', 'utf8')
  .replace('return {mount, reset:', 'return {mount, formatClock, reset:');
const flexContext = {window:{}};
vm.runInNewContext(flexible, flexContext);
assert.equal(flexContext.window.RFQFlexibleBenchmarks.formatClock('1655'), '16:55:00');
assert.equal(flexContext.window.RFQFlexibleBenchmarks.formatClock('1635'), '16:35:00');
assert.equal(flexContext.window.RFQFlexibleBenchmarks.formatClock('930'), '09:30:00');
assert.equal(flexContext.window.RFQFlexibleBenchmarks.formatClock('165500'), '16:55:00');
const source = fs.readFileSync(root + '/web/app.js', 'utf8');
const start = source.indexOf('async function handleExportMasterExcel()');
const end = source.indexOf('// Utility Helpers', start);
const code = source.slice(start, end);
let clicked = false, revoked = false, download = '', toasts = [], fetchedUrl = '', cumulative = true;
const context = {
  cumulativeRequestState: () => ({scope:'monthly', monthStr:'2026-09', key:'test'}),
  cumulativeFingerprint: () => 'test', cumulativeExportProblem: () => '', syncMasterExcelExport(){},
  monthlyRequestSequence: 1,
  $: () => ({classList:{contains:()=>cumulative}}),
  state: {session:{session_id:'synthetic'}, lastMonthlyData:{report_id:'a'.repeat(32)},
    cumulativeSelectionKey:'test', monthlySelectedSessionIds:new Set(['synthetic'])},
  URLSearchParams, Date, Blob,
  URL: {createObjectURL: () => 'blob:test', revokeObjectURL: () => {revoked = true;}},
  document: {createElement: () => ({click(){clicked = true; download = this.download;}, remove(){}}),
    body: {appendChild(){}}},
  window: {fetch: async (url) => {fetchedUrl = url; return {ok:true, headers:{get:()=> 'attachment; filename="RFQ_2026-09.xlsx"'},
    blob: async () => new Blob(['xlsx'])};}},
  showToast: (message, kind) => toasts.push(kind),
  setTimeout: fn => fn()
};
context.rfqFetch = (...args) => context.window.fetch(...args);
(async () => {
  await vm.runInNewContext(code + '\nhandleExportMasterExcel()', context);
  assert(clicked && revoked);
  assert.equal(fetchedUrl,'/api/export-cumulative-excel?report_id='+'a'.repeat(32));
  assert.equal(download, 'RFQ_2026-09.xlsx');
  assert.equal(toasts.at(-1), 'success');
  clicked = false; toasts = [];
  context.state.session = {structure_schema_version:2, session_id:'20260923-01'};
  cumulative = false;
  context.cumulativeRequestState = () => {throw Error('Flexible export must not read monthly scope');};
  context.window.fetch = async (url) => {fetchedUrl = url; return {ok:true,
    headers:{get:()=> 'attachment; filename="Flexible_20260923.xlsx"'},
    blob:async () => new Blob(['xlsx'])};};
  await vm.runInNewContext(code + '\nhandleExportMasterExcel()', context);
  assert.equal(fetchedUrl, '/api/export-excel?session_id=20260923-01');
  assert(clicked);
  assert.equal(download, 'Flexible_20260923.xlsx');
  clicked = false; toasts = [];
  context.window.fetch = async () => ({ok:false, status:500, json:async () => ({error:'Export unavailable'})});
  await vm.runInNewContext(code + '\nhandleExportMasterExcel()', context);
  assert(!clicked);
  assert.equal(toasts.at(-1), 'error');
})().catch(error => {console.error(error); process.exitCode = 1;});
'''
        result = subprocess.run(['node', '-e', script, str(Path(__file__).resolve().parents[1])],
                                capture_output=True, text=True, timeout=15)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)


if __name__ == '__main__':
    unittest.main()
