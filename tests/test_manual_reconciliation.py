"""Synthetic-only workbook reconciliation, revision and precision proof."""
from contextlib import closing
from copy import deepcopy
from datetime import date, datetime, time
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from database import SQLiteSessionRepository
from rfq_platform.application.manual_price_import import parse_manual_records, plan_import
from rfq_platform.application.manual_reconciliation import manual_datasets, reconcile_records
from rfq_platform.application.manual_workbook_sync import plan_workbook_sync
from rfq_platform.application.flexible_comparison import calculate_flexible_summary, flexible_dashboard_metrics
from rfq_platform.application.flexible_history import flexible_history
from rfq_platform.infrastructure.manual_price_import import apply_manual_plans
from rfq_platform.infrastructure.manual_workbook_sync import _source_text
from tests.test_manual_price_import import synthetic_row, synthetic_text

DATASET = 'c' * 64
WORKBOOK = 'd' * 64
STAMP = '2030-10-03T10:00:00+08:00'


def fixture(*raw_rows):
    records = parse_manual_records(synthetic_text(*raw_rows), year=2030)
    plans = plan_import(records, {}, source_sha256=DATASET, reviewed_at=STAMP)
    existing = {p['session_id']: p['payload'] for p in plans}
    for i, r in enumerate(records):
        r['workbook_row'] = 17+i
    return records, existing


def sync(records, existing):
    return plan_workbook_sync(records, existing, dataset_id=DATASET,
        workbook_sha256=WORKBOOK, source_file='SYNTHETIC.xlsx', sheet='SYNTHETIC', reviewed_at=STAMP)


def ready(records, existing):
    return {p['session_id']: p['payload'] for p in sync(records, existing)}


class ReconciliationTests(unittest.TestCase):
    def test_old_cp_and_old_benchmark_never_enter_recorded_scope(self):
        records, existing = fixture(synthetic_row(price='6'), synthetic_row(cp='CITI', price='7'))
        p = next(iter(existing.values()))
        q = deepcopy(p['approved_cps']['ANZ']['quotes'][0])
        q.update(net_premium='1', source_evidence={})
        p['approved_cps']['BNP'] = dict(cp_name='BNP', quotes=[q])
        sid = q['structure_id']
        p['session']['benchmarks'] = [dict(structure_id=sid, net_premium='2',
            valuation_at='2030-10-01T23:58:00+08:00', source='SYNTHETIC',
            terms_confirmed=True, review_status='approved', reviewed_by='SYNTHETIC', reviewed_at=STAMP)]
        sessions = ready(records, existing)
        before = deepcopy(sessions)
        result = reconcile_records(sessions, DATASET)
        self.assertEqual([r['cp'] for r in result['records']], ['ANZ', 'CITI'])
        self.assertEqual([r['delta_vs_best'] for r in result['records']], ['0', '1'])
        self.assertTrue(all(r['delta_vs_bbg'] is None for r in result['records']))
        self.assertEqual(sessions, before)

    def test_order_basis_is_included_only_in_explicit_reconciliation(self):
        records, existing = fixture(synthetic_row(kind='Order', price='5'), synthetic_row(cp='CITI', price='6'))
        sessions = ready(records, existing)
        p = next(iter(sessions.values()))
        result = reconcile_records(sessions, DATASET)
        self.assertEqual(result['order_basis_records'], 1)
        order = next(r for r in result['records'] if r['cp'] == 'ANZ')
        self.assertEqual(order['quote_type'], 'Order')
        self.assertEqual(order['review_status'], 'needs_review')
        self.assertEqual(order['delta_vs_best'], '0')
        normal = calculate_flexible_summary(p['session'], p['approved_cps'])
        self.assertEqual(normal['total_quotes_count'], 1)
        self.assertEqual(p['approved_cps']['ANZ']['quotes'][0]['review_status'], 'needs_review')

    def test_quote_weighted_mean_and_equal_per_rfq_remain_distinct(self):
        records, existing = fixture(synthetic_row(price='6', benchmark='5'),
            synthetic_row(clip='2', tenor='Q1-31', price='8', benchmark='5'),
            synthetic_row(clip='3', sent='01:20:00', arrived='01:21:00', price='15', benchmark='5'))
        sessions = ready(records, existing)
        reconciliation = reconcile_records(sessions, DATASET)
        self.assertEqual(reconciliation['rows'][0]['mean_vs_bbg'], '4.666666666666666666666666667')
        performance = flexible_history(sessions)
        self.assertEqual(performance['method']['weighting'], 'equal_per_eligible_quote')
        self.assertEqual(performance['method']['observation_weighting'], 'equal_per_rfq_after_equal_per_structure')
        self.assertAlmostEqual(performance['rows'][0]['delta'], 4.666666666666667)
        self.assertEqual(reconciliation['rows'][0]['quote_count'], 3)

    def test_cp_filter_applies_before_best_and_does_not_write(self):
        records, existing = fixture(synthetic_row(price='5'), synthetic_row(cp='CITI', price='6'))
        sessions = ready(records, existing)
        before = deepcopy(sessions)
        result = reconcile_records(sessions, DATASET, excluded_cps=['ANZ'])
        self.assertEqual(result['records'][0]['delta_vs_best'], '0')
        self.assertEqual(result['record_count'], 1)
        self.assertTrue(result['analysis_scope']['filtered'])
        self.assertEqual(sessions, before)

    def test_excel_rank_preserves_ties_and_skips_the_next_position(self):
        records, existing = fixture(synthetic_row(price='5'), synthetic_row(cp='CITI',price='6'), synthetic_row(cp='BNP',price='5'))
        result=reconcile_records(ready(records,existing),DATASET)
        self.assertEqual({r['cp']:r['rank_vs_best'] for r in result['rows']},{'ANZ':1,'BNP':1,'CITI':3})

    def test_refreshes_and_outright_spread_are_not_cross_compared(self):
        records, existing = fixture(synthetic_row(price='9'),
            synthetic_row(clip='2', strike='40', price='4'),
            synthetic_row(clip='3', sent='01:30:00', arrived='01:32:00', price='2'))
        result = reconcile_records(ready(records, existing), DATASET)
        self.assertTrue(all(r['delta_vs_best'] == '0' for r in result['records']))
        self.assertIsNone(result['records'][1]['sell'])

    def test_precise_timestamps_and_new_mandate_preserve_source_evidence(self):
        records, existing = fixture(synthetic_row(sent='23:56:00', arrived='00:02:00'))
        records[0].update(requested_at='2030-10-01T23:56:52+08:00', quoted_at='2030-10-02T00:02:28+08:00', mandate_premium='6')
        p = sync(records, existing)[0]
        self.assertEqual(p['timestamp_records_corrected'], 1)
        self.assertEqual(p['mandate_records_corrected'], 1)
        q = p['payload']['approved_cps']['ANZ']['quotes'][0]
        self.assertEqual(q['source_evidence']['original_record']['rfq_t'], '23:56:00')
        self.assertEqual(q['edit_history'][-1]['requested_at'], '2030-10-01T23:56:00+08:00')
        rec = reconcile_records({p['session_id']: p['payload']}, DATASET)['records'][0]
        self.assertEqual(rec['response_seconds'], 336)
        self.assertEqual(rec['mandate_premium'], '6')
        self.assertEqual(p['payload']['session']['date'], '2030-10-01')

    def test_sync_retry_does_not_add_history_or_reapprove_orders(self):
        records, existing = fixture(synthetic_row(kind='Order'))
        sessions = ready(records, existing)
        plan = sync(records, sessions)[0]
        self.assertEqual(plan['action'], 'no_change')
        self.assertEqual(plan['payload'], next(iter(sessions.values())))

    def test_population_price_type_and_economics_drift_require_review(self):
        records, existing = fixture(synthetic_row())
        for update in ({'premium_final': '99'}, {'quote_type': 'Live'}, {'buy': '45'}, {'cp': 'CITI'}):
            changed = deepcopy(records)
            changed[0].update(update)
            with self.subTest(update=update), self.assertRaises(ValueError):
                sync(changed, existing)
        with self.assertRaises(ValueError):
            sync([], existing)

    def test_duplicate_workbook_row_and_unavailable_dataset_fail(self):
        records, existing = fixture(synthetic_row(), synthetic_row(cp='CITI'))
        sessions = ready(records, existing)
        with self.assertRaises(ValueError):
            reconcile_records(sessions, 'a'*64)
        p = next(iter(sessions.values()))
        p['approved_cps']['CITI']['quotes'][0]['source_evidence']['manual_workbook']['workbook_row']=17
        with self.assertRaises(ValueError):
            reconcile_records(sessions, DATASET)

    def test_metrics_gateway_requires_history_and_defaults_to_performance(self):
        records, existing = fixture(synthetic_row())
        sessions=ready(records, existing)
        p=next(iter(sessions.values()))
        normal=flexible_dashboard_metrics(p['session'],p['approved_cps'],{'scope':['history']},sessions)
        self.assertNotEqual(normal.get('mode'),'manual_reconciliation')
        self.assertEqual(len(normal['manual_datasets']),1)
        actual=flexible_dashboard_metrics(p['session'],p['approved_cps'],
            {'scope':['history'],'reconcile_source':[DATASET]},sessions)
        self.assertEqual(actual['mode'],'manual_reconciliation')
        for query in ({'reconcile_source':[DATASET]}, {'scope':['history'],'reconcile_source':[DATASET,DATASET]}):
            with self.assertRaises(ValueError):
                flexible_dashboard_metrics(p['session'],p['approved_cps'],query,sessions)

    def test_workbook_reader_preserves_seconds_and_actual_dates(self):
        day=date(2030,10,1)
        self.assertEqual(_source_text(time(1,2,28),day),'2030-10-02T01:02:28+08:00')
        self.assertEqual(_source_text(datetime(2030,10,1,1,2,28),day),'2030-10-01T01:02:28+08:00')


class ReconciliationTransactionTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name)
        self.db=self.root/'synthetic.db'
        self.repo=SQLiteSessionRepository(self.db,enable_flexible_structures=True)

    def test_revision_backup_preservation_and_retry(self):
        records, existing=fixture(synthetic_row())
        p=next(iter(existing.values()))
        self.repo.save(p['session'],p['approved_cps'])
        before=self.repo.load(p['session']['session_id'])
        plans=sync(records,{p['session']['session_id']:before})
        backup=apply_manual_plans(plans,self.db,self.root/'backups',reason='SYNTHETIC workbook repair',backup_label='manual-workbook-reconciliation')
        after=self.repo.load(p['session']['session_id'])
        self.assertNotEqual(after['active_revision_id'],before['active_revision_id'])
        self.assertEqual(len(self.repo.list()),1)
        with closing(sqlite3.connect(backup)) as db:
            self.assertEqual(db.execute('SELECT active_revision_id FROM rfq_sessions').fetchone()[0],before['active_revision_id'])
        self.assertIsNone(apply_manual_plans(sync(records,{p['session']['session_id']:after}),self.db,self.root/'backups',reason='retry'))

    def test_late_failure_rolls_back_all_revisions(self):
        records, existing=fixture(synthetic_row(),synthetic_row(clip='2',sent='01:20:00',arrived='01:21:00'))
        for p in existing.values():
            self.repo.save(p['session'],p['approved_cps'])
        existing={sid:self.repo.load(sid) for sid in existing}
        plans=sync(records,existing)
        original=self.repo._append_revision
        calls=[]
        def fail(repo,*args,**kwargs):
            calls.append(1)
            if len(calls)==2:
                raise ValueError('SYNTHETIC late failure')
            return original(*args,**kwargs)
        with patch.object(SQLiteSessionRepository,'_append_revision',fail),self.assertRaises(ValueError):
            apply_manual_plans(plans,self.db,self.root/'backups',reason='SYNTHETIC')
        self.assertEqual({sid:self.repo.load(sid)['active_revision_id'] for sid in existing},
            {sid:p['active_revision_id'] for sid,p in existing.items()})


if __name__=='__main__':
    unittest.main()
