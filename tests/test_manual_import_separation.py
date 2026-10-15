"""Synthetic evidence-preserving basket separation and atomic rollback proof."""
from contextlib import closing
from copy import deepcopy
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from database import SQLiteSessionRepository
from rfq_platform.application.manual_import_separation import plan_separation
from rfq_platform.application.manual_price_import import plan_import
from rfq_platform.application.manual_reconciliation import reconcile_records
from rfq_platform.infrastructure.manual_import_separation import separate_manual_basket
from tests.test_manual_price_import import synthetic_row
from tests.test_manual_reconciliation import DATASET, STAMP, fixture, sync


class SeparationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.path = self.root/'synthetic.db'
        self.repo = SQLiteSessionRepository(self.path, enable_flexible_structures=True)
        self.records, initial = fixture(synthetic_row(), synthetic_row(cp='CITI', kind='Order', price='8'))
        old = deepcopy(next(iter(initial.values())))
        old['session'].pop('manual_price_import')
        for response in old['approved_cps'].values():
            response['source_messages'] = []
            response['raw_text'] = 'SYNTHETIC existing response'
            for quote in response['quotes']:
                quote['source_evidence'] = {}
                quote.update(quote_type='Indic', review_status='approved', terms_confirmed=True)
        old['approved_cps']['BNP'] = deepcopy(old['approved_cps']['ANZ'])
        old['approved_cps']['BNP']['cp_name'] = 'BNP'
        self.sid = old['session']['session_id']
        self.repo.save(old['session'], old['approved_cps'])
        self.baseline = self.repo.load(self.sid)
        self.backup = self.root/'before-import.db'
        with closing(sqlite3.connect(self.path)) as db, closing(sqlite3.connect(self.backup)) as backup:
            db.backup(backup)
        imported = plan_import(self.records, {self.sid:self.baseline}, source_sha256=DATASET, reviewed_at=STAMP)[0]['payload']
        imported = sync(self.records, {self.sid:imported})[0]['payload']
        self.repo.save(imported['session'], imported['approved_cps'])
        self.current = self.repo.load(self.sid)

    def separate(self, apply=False):
        return separate_manual_basket(self.path, self.backup, self.root/'backups',
            source_session_id=self.sid, dataset_id=DATASET, apply=apply)

    def test_dry_run_no_writes_then_evidence_preservation_and_filter(self):
        dry = self.separate()
        self.assertFalse(dry['applied'])
        self.assertEqual(dry['records'], 2)
        self.assertEqual(self.repo.load(self.sid)['active_revision_id'], self.current['active_revision_id'])
        actual = self.separate(True)
        restored = self.repo.load(self.sid)
        moved = self.repo.load(actual['destination_session_id'])
        self.assertEqual(restored['approved_cps'], self.baseline['approved_cps'])
        for key, value in self.baseline['session'].items():
            self.assertEqual(restored['session'][key], value)
        self.assertEqual(restored['insight_ratings'], self.baseline['insight_ratings'])
        for cp in ('ANZ', 'CITI'):
            self.assertEqual(moved['approved_cps'][cp]['quotes'], self.current['approved_cps'][cp]['quotes'])
            self.assertEqual(moved['approved_cps'][cp]['source_messages'], self.current['approved_cps'][cp]['source_messages'])
        order = moved['approved_cps']['CITI']['quotes'][0]
        self.assertEqual(order['review_status'], 'needs_review')
        self.assertEqual(order['quote_type'], 'Order')
        self.assertEqual(moved['session']['benchmarks'], [])
        self.assertEqual(reconcile_records({actual['destination_session_id']:moved}, DATASET)['record_count'], 2)
        self.assertEqual(reconcile_records({self.sid:restored, actual['destination_session_id']:moved}, DATASET)['record_count'], 2)
        self.assertEqual(len(self.repo.list_revisions(self.sid)['revisions']), len(self.repo.list_revisions(actual['destination_session_id'])['revisions'])+2)
        with closing(sqlite3.connect(actual['backup'])) as backup:
            self.assertEqual(backup.execute('SELECT active_revision_id FROM rfq_sessions WHERE session_id=?',(self.sid,)).fetchone()[0],self.current['active_revision_id'])

    def test_retry_does_not_add_revisions_or_remerge_source(self):
        first = self.separate(True)
        sessions = {s['session_id']:self.repo.load(s['session_id']) for s in self.repo.list()}
        heads = {sid:p['active_revision_id'] for sid,p in sessions.items()}
        retry = self.separate(True)
        self.assertFalse(retry['applied'])
        self.assertEqual(retry['records'],2)
        self.assertEqual(retry['actions'],['no_change','no_change'])
        self.assertEqual({sid:self.repo.load(sid)['active_revision_id'] for sid in heads}, heads)
        plans = plan_import(self.records, sessions, source_sha256=DATASET, reviewed_at=STAMP)
        self.assertEqual(plans[0]['action'],'no_change')
        self.assertEqual(plans[0]['session_id'],first['destination_session_id'])

    def test_unrelated_term_and_response_edits_abort(self):
        for target, field in (('session','commodity'),('response','confidence')):
            current=deepcopy(self.current)
            if target=='session':current['session'][field]='SYNTHETIC different'
            else:current['approved_cps']['ANZ'][field]=999
            with self.subTest(target=target),self.assertRaisesRegex(ValueError,'changed'):
                plan_separation({self.sid:current},self.baseline,source_session_id=self.sid,dataset_id=DATASET,next_sequence=2)

    def test_late_failure_rolls_back_source_restoration_and_destination(self):
        original=SQLiteSessionRepository._append_revision
        calls=[]
        def fail(repo,*args,**kwargs):
            calls.append(1)
            if len(calls)==2:raise ValueError('SYNTHETIC late failure')
            return original(repo,*args,**kwargs)
        with patch.object(SQLiteSessionRepository,'_append_revision',fail), self.assertRaisesRegex(ValueError,'late failure'):
            self.separate(True)
        self.assertEqual(len(self.repo.list()),1)
        self.assertEqual(self.repo.load(self.sid)['active_revision_id'],self.current['active_revision_id'])

    def test_missing_destination_on_retry_requires_review(self):
        result=self.separate(True)
        restored=self.repo.load(self.sid)
        with self.assertRaisesRegex(ValueError,'missing'):
            plan_separation({self.sid:restored},self.baseline,source_session_id=self.sid,dataset_id=DATASET,next_sequence=3)

    def test_later_response_or_quote_time_corrections_are_not_overwritten(self):
        for field in ('rfq_a','received_at','first_quoted_at','quoted_at','requested_at'):
            current=deepcopy(self.current)
            response=current['approved_cps']['ANZ']
            if field in ('quoted_at','requested_at'):
                response['quotes'][0][field]='2030-10-03T04:00:00+08:00'
                if field=='quoted_at':
                    response.update(rfq_a='2030-10-03T04:00:00+08:00',received_at='2030-10-03T04:00:00+08:00',first_quoted_at='2030-10-03T04:00:00+08:00')
            else:response[field]='2030-10-03T04:00:00+08:00'
            with self.subTest(field=field),self.assertRaisesRegex(ValueError,'timestamp changed'):
                plan_separation({self.sid:current},self.baseline,source_session_id=self.sid,dataset_id=DATASET,next_sequence=2)

    def test_separated_panel_does_not_use_a_new_directory_classification(self):
        with patch('rfq_platform.infrastructure.manual_price_import.directory',side_effect=AssertionError('Directory must not replace frozen panel')):
            result=self.separate(True)
        dest=self.repo.load(result['destination_session_id'])
        for cp,profile in dest['session']['counterparty_snapshot'].items():
            self.assertEqual(profile,self.current['session']['counterparty_snapshot'][cp])


if __name__=='__main__':
    unittest.main()
