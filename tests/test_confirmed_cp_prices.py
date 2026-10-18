"""Synthetic-only regression proof for explicit CP price confirmation."""
from contextlib import closing
from copy import deepcopy
from pathlib import Path
import json
import sqlite3
import tempfile
import unittest
import subprocess
from unittest.mock import patch

from database import SQLiteSessionRepository
from rfq_platform.domain.quote_review import performance_quote_eligible
from rfq_platform.application.flexible_comparison import calculate_flexible_summary, flexible_dashboard_metrics
from rfq_platform.application.flexible_history import calculate_flexible_cumulative, flexible_history
from rfq_platform.application.manual_workbook_sync import plan_cp_price_confirmation
from rfq_platform.infrastructure.manual_price_import import apply_manual_plans
from tests.test_manual_price_import import synthetic_row
from tests.test_manual_reconciliation import DATASET, WORKBOOK, STAMP, fixture, ready


def confirm(records, sessions, rows=None):
    return plan_cp_price_confirmation(records, sessions, dataset_id=DATASET,
        confirmed_rows=rows or [r['workbook_row'] for r in records if r['quote_type'] == 'Order'],
        workbook_sha256=WORKBOOK, source_file='SYNTHETIC.xlsx', sheet='SYNTHETIC',
        reviewer='SYNTHETIC reviewer', reviewed_at=STAMP)


class ConfirmedPriceEligibilityTests(unittest.TestCase):
    def test_review_not_quote_type_controls_eligibility(self):
        for label in ('Indic', 'Live', 'Order', 'order', ' ORDER '):
            with self.subTest(label=label):
                row = dict(quote_type=label, review_status='approved', terms_confirmed=True)
                self.assertTrue(performance_quote_eligible(row))
                for fields in (dict(review_status='needs_review'), dict(review_status='rejected'),
                        dict(review_status='unreviewed'), dict(terms_confirmed=False), dict(is_synthetic=True),
                        dict(pricing_basis='unverified_order_basis'), dict(pricing_basis='front_office_target'),
                        dict(pricing_basis='executed_trade')):
                    self.assertFalse(performance_quote_eligible(dict(row, **fields)))
        self.assertTrue(performance_quote_eligible({}))
        for row in (None, [], dict(quote_type='Order'), dict(quote_type='order', review_status='approved'),
                    dict(quote_type='Order', terms_confirmed=True)):
            self.assertFalse(performance_quote_eligible(row))

    def test_confirmed_order_enters_daily_package_cumulative_history_and_pairwise(self):
        records, initial = fixture(synthetic_row(kind='Order', price='5.000001', benchmark='5'),
            synthetic_row(cp='CITI', price='5.000002', benchmark='5'))
        sessions = ready(records, initial)
        before = deepcopy(sessions)
        plans = confirm(records, sessions)
        self.assertEqual(len(plans), 1)
        changed = {p['session_id']: p['payload'] for p in plans}
        self.assertEqual(sessions, before)
        p = next(iter(changed.values()))
        s, cps = p['session'], p['approved_cps']
        order = cps['ANZ']['quotes'][0]
        self.assertEqual(order['quote_type'], 'Order')
        self.assertEqual(order['net_premium'], '5.000001')
        self.assertEqual(order['pricing_basis'], 'confirmed_cp_quote')
        self.assertTrue(performance_quote_eligible(order))
        self.assertEqual(cps['ANZ']['coverage']['direct_count'], 1)
        self.assertEqual(calculate_flexible_summary(s, cps)['total_quotes_count'], 2)
        package = flexible_dashboard_metrics(s, cps, {'scope': 'package'})
        self.assertEqual(next(r for r in package['rankings'] if r['cp_name']=='ANZ')['quote_count'], 1)
        cumulative = calculate_flexible_cumulative(changed)
        anz = next(r for r in cumulative['rankings'] if r['cp_name']=='ANZ')
        self.assertEqual((anz['best_quote_count'], anz['total_quotes']), (1, 1))
        self.assertEqual(next(r for r in cumulative['rankings'] if r['cp_name']=='CITI')['best_quote_count'], 0)
        history = flexible_history(changed)
        self.assertEqual(next(r for r in history['rows'] if r['cp']=='ANZ')['best_wins'], 1)
        self.assertEqual(history['pairwise']['ANZ']['CITI']['shared_sessions'], 1)
        self.assertEqual(confirm(records, changed), [])
        # No source values, source messages, timestamps, benchmarks, or other CPs change.
        old = next(iter(before.values()))
        self.assertEqual(s, old['session'])
        self.assertEqual(cps['CITI'], old['approved_cps']['CITI'])
        for field in ('net_premium','premium_initial','premium_final','swap_ref','requested_at','quoted_at','received_at'):
            self.assertEqual(order.get(field), old['approved_cps']['ANZ']['quotes'][0].get(field))
        self.assertEqual(order['source_evidence']['original_record'], old['approved_cps']['ANZ']['quotes'][0]['source_evidence']['original_record'])

    def test_stale_source_unreviewed_targets_and_ambiguous_selection_stop(self):
        records, initial = fixture(synthetic_row(kind='Order'), synthetic_row(cp='CITI',price='8'))
        sessions = ready(records, initial)
        for rows in ([], [17,17], [999], [18]):
            with self.subTest(rows=rows), self.assertRaises(ValueError):
                plan_cp_price_confirmation(records,sessions,dataset_id=DATASET,confirmed_rows=rows,
                    workbook_sha256=WORKBOOK,source_file='SYNTHETIC.xlsx',sheet='SYNTHETIC',reviewer='SYNTHETIC',reviewed_at=STAMP)
        for field, value in [('net_premium','99'),('premium_final','99'),('quote_type','Live'),
                ('requested_at','2030-10-02T01:00:00+08:00'),('review_status','rejected'),
                ('pricing_basis','front_office_target'),('pricing_basis','executed_trade'),('is_synthetic',True)]:
            altered = deepcopy(sessions)
            q = next(iter(altered.values()))['approved_cps']['ANZ']['quotes'][0]
            q[field] = value
            with self.subTest(field=field,value=value), self.assertRaises(ValueError):
                confirm(records, altered)
        with self.assertRaises(ValueError):
            confirm(records[:-1], sessions)

    def test_export_includes_only_the_confirmed_order_without_changing_its_label(self):
        import openpyxl
        from rfq_platform.application.flexible_excel import populate_flexible_sheet
        records, initial = fixture(synthetic_row(kind='Order', price='5.000001'),
            synthetic_row(cp='CITI',price='6'))
        sessions = ready(records,initial)
        pending = next(iter(sessions.values()))
        confirmed = confirm(records,sessions)[0]['payload']
        wb = openpyxl.Workbook()
        try:
            for p, eligible in ((pending,False),(confirmed,True)):
                ws = wb.active
                populate_flexible_sheet(ws,p['session'],p['approved_cps'],counterparties=['ANZ','CITI'])
                self.assertEqual(ws['P17'].value,'Order')
                self.assertEqual(ws['N17'].value,5.000001 if eligible else None)
                self.assertEqual(ws['R17'].value is not None, eligible)
                self.assertEqual(ws['N18'].value,6)
        finally:
            wb.close()

    def test_saved_frontend_status_and_latency_follow_confirmation(self):
        script = r'''
const fs=require('fs'),vm=require('vm'),assert=require('assert');
const panel={innerHTML:'',replaceChildren(){this.innerHTML='';}};
const ctx={window:{},document:{getElementById(){return panel;}}};
vm.runInNewContext(fs.readFileSync('./web/date_format.js','utf8'),ctx);
vm.runInNewContext(fs.readFileSync('./web/flexible_quotes.js','utf8'),ctx);
const ui=ctx.window.RFQFlexibleQuotes;
const session={date:'2030-10-01',rfq_t:'2030-10-01T23:57:00+08:00',
  requested_structures:[{structure_id:'s',period_id:'p',buy_put_strike:'40',sell_put_strike:'30'}],
  delivery_periods:[{period_id:'p',label:'Jan31'}]};
const base={structure_id:'s',quote_type:'Order',net_premium:'5.000001',
  requested_at:'2030-10-02T01:10:00+08:00',quoted_at:'2030-10-02T01:12:00+08:00'};
for(const label of ['Indic','Live','Order','order',' ORDER ']) {
 const q={...base,quote_type:label,review_status:'approved',terms_confirmed:true};
 assert.equal(ui.averageQuoteLatency({quotes:[q]},session),'+2m 0s');
 for(const fields of [{review_status:'needs_review'},{review_status:'rejected'},
   {terms_confirmed:false},{terms_confirmed:'true'},{pricing_basis:'unverified_order_basis'},
   {pricing_basis:'front_office_target'},{pricing_basis:'executed_trade'},{is_synthetic:true}]) {
   assert.equal(ui.averageQuoteLatency({quotes:[{...q,...fields}]},session),'—');
 }
}
for(const q of [base,{...base,review_status:'approved'},{...base,terms_confirmed:true}])
 assert.equal(ui.averageQuoteLatency({quotes:[q]},session),'—');
const record={cp_name:'SYNTHETIC',quotes:[{...base,review_status:'approved',terms_confirmed:true}]};
const before=JSON.stringify(record);
ui.saved(record,session);
assert(panel.innerHTML.includes('Order · confirmed CP quote'));
assert(panel.innerHTML.includes('approval-status is-ready'));
assert(!panel.innerHTML.includes('not a CP quote'));
assert(!panel.innerHTML.includes('Review pending'));
assert.equal(JSON.stringify(record),before);
record.quotes[0].review_status='needs_review';
ui.saved(record,session);
assert(panel.innerHTML.includes('Order · review pending'));
assert(panel.innerHTML.includes('approval-status is-review'));
assert(panel.innerHTML.includes('review-badge review'));
assert(panel.innerHTML.includes('excluded from CP price comparisons'));
'''
        result = subprocess.run(['node','-e',script],cwd=Path(__file__).resolve().parents[1],capture_output=True,text=True,timeout=20)
        self.assertEqual(result.returncode,0,result.stdout+result.stderr)


class ConfirmedPriceTransactionTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.db = self.root / 'SYNTHETIC.db'
        self.repo = SQLiteSessionRepository(self.db, enable_flexible_structures=True)
        self.records, initial = fixture(synthetic_row(kind='Order'),
            synthetic_row(kind='Order', clip='2', sent='01:20:00',arrived='01:21:00'))
        for p in ready(self.records, initial).values():
            self.repo.save(p['session'],p['approved_cps'])
        self.before = {s['session_id']:self.repo.load(s['session_id']) for s in self.repo.list()}

    def test_atomic_backup_revision_retry_and_preservation(self):
        plans = confirm(self.records, self.before)
        backup = apply_manual_plans(plans,self.db,self.root/'backups',reason='SYNTHETIC CP confirmation',backup_label='manual-workbook-reconciliation')
        after = {sid:self.repo.load(sid) for sid in self.before}
        self.assertEqual(confirm(self.records, after), [])
        self.assertEqual(len(self.repo.list()), len(self.before))
        with closing(sqlite3.connect(backup)) as db:
            self.assertEqual(db.execute('PRAGMA integrity_check').fetchall(), [('ok',)])
            old = {sid:json.loads(raw) for sid,raw in db.execute('SELECT s.session_id,r.snapshot_json FROM rfq_sessions s JOIN rfq_revisions r ON r.revision_id=s.active_revision_id')}
        for sid,p in after.items():
            self.assertNotEqual(p['active_revision_id'],self.before[sid]['active_revision_id'])
            self.assertEqual(p['session'],self.before[sid]['session'])
            self.assertFalse(performance_quote_eligible(old[sid]['approved_cps']['ANZ']['quotes'][0]))
            self.assertTrue(performance_quote_eligible(p['approved_cps']['ANZ']['quotes'][0]))

    def test_failure_rolls_back_all_reviews(self):
        plans = confirm(self.records,self.before)
        original = SQLiteSessionRepository._append_revision
        calls = []
        def fail(repo,*args,**kwargs):
            calls.append(1)
            if len(calls)==2:
                raise ValueError('SYNTHETIC late failure')
            return original(repo,*args,**kwargs)
        with patch.object(SQLiteSessionRepository,'_append_revision',fail),self.assertRaises(ValueError):
            apply_manual_plans(plans,self.db,self.root/'backups',reason='SYNTHETIC rollback proof')
        self.assertEqual({sid:self.repo.load(sid)['active_revision_id'] for sid in self.before},
            {sid:p['active_revision_id'] for sid,p in self.before.items()})


if __name__ == '__main__':
    unittest.main()
