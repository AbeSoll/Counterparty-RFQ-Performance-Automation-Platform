"""Synthetic-only integration acceptance for reviewed manual workbook imports.

Every database, uploaded source, and temporary file belongs to a disposable
directory under outputs/qa-tmp/manual-log-agent. No application/server bootstrap
or production configuration is imported.
"""
from copy import deepcopy
from datetime import date, datetime, time, timedelta
import hashlib
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import openpyxl

from database import SQLiteSessionRepository
from rfq_platform.application.flexible_comparison import calculate_flexible_summary
from rfq_platform.domain.quote_review import performance_quote_eligible
from test_manual_extract import HEADERS, synthetic_row
from workbook_import.commit import commit_preview, get_batch
from workbook_import.models import ImportFailure
from workbook_import.rollback import execute_rollback, preview_rollback
from workbook_import.service import WorkbookImportService


ADAPTER = 'manual-quote-log-v1'
QA_TMP = Path(__file__).resolve().parents[1] / 'outputs' / 'qa-tmp' / 'manual-log-agent'
BUSINESS_TABLES = (
    'rfq_sessions', 'rfq_revisions', 'revision_structures', 'revision_responses',
    'revision_quotes', 'revision_benchmarks', 'revision_insights', 'revision_seals',
    'cp_responses', 'cp_quotes', 'bbg_benchmarks', 'fo_insight_ratings',
    'report_manifests', 'counterparties',
)


def workbook_bytes(rows=None, *, header_row=17, sheet='SYNTHETIC', reference=False):
    """Build a fresh literal-only workbook; never read a workbook from disk."""
    workbook = openpyxl.Workbook()
    try:
        worksheet = workbook.active
        worksheet.title = sheet
        worksheet.cell(1, 1, 'ENTIRELY SYNTHETIC INTEGRATION FIXTURE')
        for column, label in enumerate(HEADERS, 1):
            worksheet.cell(header_row, column, label)
        for number, values in enumerate(rows if rows is not None else [synthetic_row()], header_row + 1):
            for column, value in enumerate(values, 1):
                worksheet.cell(number, column, value)
        if reference:
            workbook.create_sheet('REFERENCE')['A1'] = 'SYNTHETIC REFERENCE ONLY'
        output = io.BytesIO()
        workbook.save(output)
        return output.getvalue()
    finally:
        workbook.close()


class ManualLogImportTests(unittest.TestCase):
    def setUp(self):
        QA_TMP.mkdir(parents=True, exist_ok=True)
        disposable = tempfile.TemporaryDirectory(prefix='synthetic-', dir=QA_TMP)
        self.addCleanup(disposable.cleanup)
        self.root = Path(disposable.name).resolve()
        self.db_path = self.root / 'synthetic.sqlite'
        self.service = WorkbookImportService(self.db_path, self.root / 'sources')
        self.repo = SQLiteSessionRepository(self.db_path, enable_flexible_structures=True)
        self.assertEqual(self.service.store.db_path.resolve(), self.db_path)
        self.assertEqual(self.repo.db_path.resolve(), self.db_path)

    def preview(self, rows=None, *, data=None, filename='synthetic.xlsx',
                sheet_name=None, **workbook_options):
        data = workbook_bytes(rows, **workbook_options) if data is None else data
        source = self.service.upload(io.BytesIO(data), filename)
        return self.service.create_preview(source['source_id'], ADAPTER, sheet_name=sheet_name)

    def decision(self, candidate, *, action=None, reason='Synthetic reviewed correction',
                 confirmed_order_rows=(), distinct_exercise=False):
        action = action or candidate['suggested_action']
        result = dict(candidate_id=candidate['candidate_id'], action=action,
                      reason=reason, distinct_exercise=distinct_exercise,
                      confirmed_order_rows=list(confirmed_order_rows))
        if action in ('revision', 'no_change'):
            target_id = candidate['suggested_target_session_id']
            target = next(t for t in candidate['target_options'] if t['session_id'] == target_id)
            result.update(target_session_id=target_id,
                          expected_target_token=target['target_token'],
                          expected_revision_id=target['active_revision_id'],
                          expected_row_version=target['row_version'])
        return result

    def review(self, preview, decisions=None, *, confirm=True):
        if decisions is None:
            decisions = [self.decision(c) for c in preview['candidates']]
        return self.service.save_decisions(preview['preview_id'], dict(
            expected_version=preview['version'], confirm_manual_terms=confirm,
            decisions=decisions))

    def commit(self, preview, key=None):
        self.assertTrue(preview['can_commit'], 'Synthetic review must be committable')
        return commit_preview(self.service, preview['preview_id'], preview['version'],
                              key or 'synthetic-' + preview['preview_id'])

    def import_rows(self, rows=None, *, confirmed_order_rows=()):
        preview = self.preview(rows)
        decisions = [self.decision(c, confirmed_order_rows=[
            n for n in confirmed_order_rows if n in c['source_rows']]) for c in preview['candidates']]
        return self.commit(self.review(preview, decisions))

    def business_state(self):
        with self.service.store.connection() as db:
            return {table: [tuple(row) for row in db.execute(f'SELECT * FROM {table} ORDER BY rowid')]
                    for table in BUSINESS_TABLES}

    def count(self, table):
        self.assertIn(table, BUSINESS_TABLES + ('import_batches', 'import_batch_items'))
        with self.service.store.connection() as db:
            return db.execute(f'SELECT count(*) FROM {table}').fetchone()[0]

    def head(self, session_id):
        with self.service.store.connection() as db:
            return dict(db.execute('SELECT * FROM rfq_sessions WHERE session_id=?', (session_id,)).fetchone())

    def revision(self, revision_id):
        with self.service.store.connection() as db:
            return dict(db.execute('SELECT * FROM rfq_revisions WHERE revision_id=?', (revision_id,)).fetchone())

    def content(self, payload):
        return {k: deepcopy(payload[k]) for k in (
            'snapshot_version', 'session', 'approved_cps', 'insight_ratings', 'business')}

    def assert_failure(self, code, operation, status=None):
        with self.assertRaises(ImportFailure) as caught:
            operation()
        self.assertEqual(caught.exception.code, code)
        if status is not None:
            self.assertEqual(caught.exception.status, status)

    def assert_review_blocked(self, preview):
        self.assertFalse(preview['can_commit'])
        self.assertTrue(any(c['review_errors'] for c in preview['candidates']))
        before = self.business_state()
        with self.assertRaises(ImportFailure) as caught:
            commit_preview(self.service, preview['preview_id'], preview['version'],
                           'blocked-' + preview['preview_id'])
        self.assertIn(caught.exception.code, ('PREVIEW_CONFLICT', 'REVIEW_REQUIRED'))
        self.assertEqual(self.business_state(), before)

    def rollback(self, batch):
        preview = preview_rollback(self.service, batch['batch_id'])
        self.assertTrue(preview['can_rollback'])
        return execute_rollback(self.service, batch['batch_id'], preview['rollback_token'],
                                'Synthetic reviewed reversal', 'reverse-' + batch['batch_id'])

    def mixed_batch(self):
        seed = [synthetic_row(), synthetic_row(A='2', Q=time(1, 10), R=time(1, 12))]
        initial = self.import_rows(seed)
        prior = {i['session_id']: self.repo.load(i['session_id']) for i in initial['items']}
        incoming = [seed[0], synthetic_row(A='2', Q=time(1, 10), R=time(1, 12), N='8.123456789'),
                    synthetic_row(A='3', C=date(2030, 10, 2)),
                    synthetic_row(A='4', C=date(2030, 10, 3))]
        preview = self.preview(incoming)
        actions = ['no_change', 'revision', 'create', 'skip']
        decisions = [self.decision(c, action=a) for c, a in zip(preview['candidates'], actions)]
        return self.commit(self.review(preview, decisions)), prior

    def test_preview_and_saved_review_leave_all_rfq_tables_unchanged(self):
        self.import_rows()
        before = self.business_state()
        preview = self.preview([synthetic_row(N='8.123456789')])
        self.assertEqual(self.business_state(), before)
        reviewed = self.review(preview)
        self.assertTrue(reviewed['can_commit'])
        self.assertEqual(self.business_state(), before)
        self.assertEqual(self.service.get_preview(preview['preview_id']), reviewed)

    def test_preview_preserves_physical_rows_raw_terms_and_separate_dates(self):
        child = [None] * 11 + synthetic_row(L='CITI', P='Live')[11:]
        preview = self.preview([synthetic_row(), [None] * 18, child], header_row=31)
        self.assertEqual(preview['mode'], 'manual_log')
        self.assertEqual(preview['adapter_version'], ADAPTER)
        self.assertFalse(preview['confirm_manual_terms'])
        self.assertFalse(preview['can_commit'])
        candidate, = preview['candidates']
        self.assertEqual(candidate['source_rows'], [32, 34])
        self.assertEqual(candidate['suggested_action'], 'create')
        for record, physical in zip(candidate['manual_records'], [32, 34]):
            self.assertEqual(record['workbook_row'], physical)
            self.assertEqual(record['source_line'], physical)
            self.assertEqual(record['business_date'], '2030-10-01')
            self.assertEqual(record['requested_at'], '2030-10-01T23:57:00+08:00')
            self.assertEqual(record['quoted_at'], '2030-10-02T00:03:00+08:00')
            self.assertEqual(record['original_record']['strikes'], '40/30')
            self.assertEqual(record['premium_final'], record['original_record']['premium_final'])
            self.assertNotIn('rank', record)
            self.assertNotIn('response_seconds', record)
        batch = self.commit(self.review(preview))
        item, = batch['items']
        saved = self.repo.load(item['session_id'])
        self.assertEqual(saved['session']['manual_log_import']['source_rows'], [32, 34])
        for cp, physical in [('ANZ', 32), ('CITI', 34)]:
            evidence = saved['approved_cps'][cp]['quotes'][0]['source_evidence']
            self.assertEqual(evidence['workbook_row'], physical)
            self.assertEqual(evidence['source_lines'], [physical])
            self.assertEqual(evidence['source_id'], preview['source_id'])
            self.assertEqual(evidence['sheet'], candidate['sheet_name'])
            self.assertEqual(evidence['source_sha256'], preview['source_sha256'])
            self.assertEqual(evidence['original_record']['strikes'], '40/30')

    def test_selected_sheet_and_standalone_copy_share_semantic_identity(self):
        rows = [synthetic_row(P='Order')]
        preview = self.preview(rows, reference=True, sheet_name='SYNTHETIC')
        batch = self.commit(self.review(preview, [self.decision(
            preview['candidates'][0], confirmed_order_rows=[18])]))
        sid = batch['items'][0]['session_id']
        before = self.repo.load(sid)
        copied = self.preview(rows, sheet='COPIED', filename='standalone-copy.xlsx')
        candidate, = copied['candidates']
        self.assertEqual(candidate['suggested_action'], 'no_change')
        self.assertEqual(candidate['suggested_target_session_id'], sid)
        result = self.commit(self.review(copied))
        self.assertEqual(result['items'][0]['action'], 'no_change')
        self.assertEqual(self.repo.load(sid), before)

    def test_all_quote_types_are_stored_but_pending_order_is_excluded(self):
        rows = [synthetic_row(P='Indic'), synthetic_row(L='CITI', P='Live'),
                synthetic_row(L='BNP', P='Order')]
        batch = self.import_rows(rows)
        payload = self.repo.load(batch['items'][0]['session_id'])
        cps = payload['approved_cps']
        self.assertEqual(set(cps), {'ANZ', 'CITI', 'BNP'})
        for cp, kind in [('ANZ', 'Indic'), ('CITI', 'Live'), ('BNP', 'Order')]:
            quote, = cps[cp]['quotes']
            self.assertEqual(quote['quote_type'], kind)
            self.assertEqual(quote['net_premium'], '7.123456789')
            self.assertEqual(performance_quote_eligible(quote), kind != 'Order')
        self.assertEqual(cps['BNP']['quotes'][0]['review_status'], 'needs_review')
        self.assertFalse(cps['BNP']['quotes'][0]['terms_confirmed'])
        self.assertEqual(calculate_flexible_summary(payload['session'], cps)['total_quotes_count'], 2)
        self.assertEqual(set(payload['session']['counterparty_snapshot']), set(cps))

    def test_only_explicitly_confirmed_order_rows_enter_performance(self):
        rows = [synthetic_row(P='Order'), synthetic_row(L='CITI', P='Order'),
                synthetic_row(L='BNP', P='Live')]
        batch = self.import_rows(rows, confirmed_order_rows=[18])
        payload = self.repo.load(batch['items'][0]['session_id'])
        anz = payload['approved_cps']['ANZ']['quotes'][0]
        citi = payload['approved_cps']['CITI']['quotes'][0]
        self.assertEqual(anz['quote_type'], 'Order')
        self.assertTrue(performance_quote_eligible(anz))
        self.assertEqual(anz['review_status'], 'approved')
        self.assertTrue(anz['terms_confirmed'])
        self.assertFalse(performance_quote_eligible(citi))
        self.assertEqual(calculate_flexible_summary(
            payload['session'], payload['approved_cps'])['total_quotes_count'], 2)

    def test_existing_pending_order_can_be_confirmed_by_a_reasoned_revision(self):
        rows = [synthetic_row(P='Order')]
        initial = self.import_rows(rows)
        item = initial['items'][0]
        frozen = self.revision(item['new_revision_id'])['snapshot_json']
        preview = self.preview(rows)
        candidate = preview['candidates'][0]
        self.assertEqual(candidate['suggested_action'], 'no_change')
        decision = self.decision(candidate, action='revision', confirmed_order_rows=[18])
        revised = self.commit(self.review(preview, [decision]))
        self.assertEqual(revised['items'][0]['action'], 'revision')
        self.assertTrue(performance_quote_eligible(
            self.repo.load(item['session_id'])['approved_cps']['ANZ']['quotes'][0]))
        self.assertEqual(self.revision(item['new_revision_id'])['snapshot_json'], frozen)

    def test_reuploads_renamed_and_reordered_preserve_approved_order_and_revision(self):
        rows = [synthetic_row(P='Order'), synthetic_row(L='CITI', P='Live')]
        data = workbook_bytes(rows)
        original = self.preview(data=data)
        decision = self.decision(original['candidates'][0], confirmed_order_rows=[18])
        batch = self.commit(self.review(original, [decision]))
        sid = batch['items'][0]['session_id']
        before = self.repo.load(sid)
        revisions = self.count('rfq_revisions')
        variants = [(data, 'renamed.xlsx'),
                    (workbook_bytes([rows[1], [None] * 18, rows[0]], header_row=25), 'reordered.xlsx')]
        for data, filename in variants:
            with self.subTest(variant=filename):
                preview = self.preview(data=data, filename=filename)
                candidate, = preview['candidates']
                self.assertEqual(candidate['suggested_action'], 'no_change')
                self.assertEqual(candidate['suggested_target_session_id'], sid)
                result = self.commit(self.review(preview))
                self.assertEqual(result['counts']['no_change'], 1)
                self.assertEqual(self.count('rfq_revisions'), revisions)
                self.assertEqual(self.repo.load(sid), before)
                self.assertTrue(performance_quote_eligible(before['approved_cps']['ANZ']['quotes'][0]))

    def test_exact_decimal_prices_swaps_and_quantities_survive_sqlite(self):
        rows = [synthetic_row(F='12.34567890123456789k', M='9.1234567890123456789',
                              N='8.1234567890123456789', O='57.9876543210987654321',
                              I='6.9876543210987654321', J='55.1234567890123456789'),
                synthetic_row(A='2', E='Q1-31', H='45/35', O='NA')]
        batch = self.import_rows(rows)
        payload = self.repo.load(batch['items'][0]['session_id'])
        quotes = {q['structure_id']: q for q in payload['approved_cps']['ANZ']['quotes']}
        structures = payload['session']['requested_structures']
        exact = next(q for q in quotes.values() if q['swap_ref'] is not None)
        self.assertEqual(exact['net_premium'], '8.1234567890123456789')
        self.assertEqual(exact['premium_initial'], '9.1234567890123456789')
        self.assertEqual(exact['premium_final'], '8.1234567890123456789')
        self.assertEqual(exact['swap_ref'], '57.9876543210987654321')
        benchmark = next(b for b in payload['session']['benchmarks'] if b['structure_id'] == exact['structure_id'])
        self.assertEqual(benchmark['net_premium'], '6.9876543210987654321')
        self.assertEqual(benchmark['swap_ref'], '55.1234567890123456789')
        period_id = next(s['period_id'] for s in structures if s['structure_id'] == exact['structure_id'])
        period = next(p for p in payload['session']['delivery_periods'] if p['period_id'] == period_id)
        self.assertEqual(period['monthly_quantities_bbl'], ['12345.67890123456789'])
        self.assertEqual(sum(q['swap_ref'] is None for q in quotes.values()), 1)
        with self.service.store.connection() as db:
            stored = db.execute('SELECT net_premium,swap_ref FROM revision_exact_quotes WHERE revision_id=? AND structure_id=?',
                                (batch['items'][0]['new_revision_id'], exact['structure_id'])).fetchone()
        self.assertEqual(tuple(stored), (exact['net_premium'], exact['swap_ref']))

    def test_night_and_year_crossing_keep_session_date_and_actual_iso_timestamps(self):
        rows = [synthetic_row(C=date(2030, 12, 31)),
                synthetic_row(A='2', C=date(2030, 12, 31), Q=time(1, 10), R=time(1, 12)),
                synthetic_row(A='3', C=date(2031, 1, 1),
                              Q=datetime(2031, 1, 1, 1, 10), R=datetime(2031, 1, 1, 1, 12))]
        batch = self.import_rows(rows)
        self.assertEqual(batch['counts']['create'], 3)
        payloads = [self.repo.load(i['session_id']) for i in batch['items']]
        self.assertEqual([p['session']['date'] for p in payloads], ['2030-12-31', '2030-12-31', '2031-01-01'])
        expected = [('2030-12-31T23:57:00+08:00', '2031-01-01T00:03:00+08:00', 360),
                    ('2031-01-01T01:10:00+08:00', '2031-01-01T01:12:00+08:00', 120),
                    ('2031-01-01T01:10:00+08:00', '2031-01-01T01:12:00+08:00', 120)]
        for payload, (sent, arrived, seconds) in zip(payloads, expected):
            quote = payload['approved_cps']['ANZ']['quotes'][0]
            self.assertEqual(quote['requested_at'], sent)
            self.assertEqual(quote['quoted_at'], arrived)
            self.assertEqual(datetime.fromisoformat(arrived) - datetime.fromisoformat(sent), timedelta(seconds=seconds))

    def test_multiple_clips_dates_and_refresh_rounds_remain_separate(self):
        rows = [synthetic_row(), synthetic_row(A='2', E='Q1-31'),
                synthetic_row(A='3', Q=time(1, 10), R=time(1, 12)),
                synthetic_row(A='4', C=date(2030, 10, 2))]
        preview = self.preview(rows)
        self.assertEqual([c['source_rows'] for c in preview['candidates']], [[18, 19], [20], [21]])
        batch = self.commit(self.review(preview))
        payloads = [self.repo.load(i['session_id']) for i in batch['items']]
        self.assertEqual(len({p['session']['session_id'] for p in payloads}), 3)
        self.assertEqual([len(p['session']['requested_structures']) for p in payloads], [2, 1, 1])
        self.assertEqual([p['session']['exercise_sequence'] for p in payloads], [1, 2, 1])

    def test_global_terms_confirmation_is_required_even_for_explicit_order_rows(self):
        preview = self.preview([synthetic_row(P='Order')])
        decision = self.decision(preview['candidates'][0], confirmed_order_rows=[18])
        unconfirmed = self.review(preview, [decision], confirm=False)
        self.assert_review_blocked(unconfirmed)
        approved = self.review(unconfirmed, [decision], confirm=True)
        self.commit(approved)

    def test_missing_global_confirmation_cannot_be_inferred_from_decisions(self):
        preview = self.preview()
        reviewed = self.service.save_decisions(preview['preview_id'], dict(
            expected_version=preview['version'], decisions=[self.decision(preview['candidates'][0])]))
        self.assertFalse(reviewed['confirm_manual_terms'])
        self.assert_review_blocked(reviewed)

    def test_duplicate_create_is_blocked_despite_distinct_round_claim(self):
        self.import_rows()
        preview = self.preview()
        candidate = preview['candidates'][0]
        self.assertEqual(candidate['suggested_action'], 'no_change')
        self.assertGreater(candidate['target_options'][0]['match_count'], 0)
        decision = self.decision(candidate, action='create', distinct_exercise=True)
        self.assert_review_blocked(self.review(preview, [decision]))

    def test_new_same_date_round_requires_explicit_distinct_round_and_reason(self):
        self.import_rows()
        preview = self.preview([synthetic_row(A='2', Q=time(1, 10), R=time(1, 12))])
        candidate = preview['candidates'][0]
        self.assertEqual(candidate['suggested_action'], 'create')
        decision = self.decision(candidate, reason='', distinct_exercise=False)
        reviewed = self.review(preview, [decision])
        self.assert_review_blocked(reviewed)
        decision.update(distinct_exercise=True, reason='Synthetic separate request round')
        result = self.commit(self.review(reviewed, [decision]))
        self.assertEqual(result['counts']['create'], 1)
        self.assertEqual(self.count('rfq_sessions'), 2)

    def test_correction_requires_reason_and_preserves_old_snapshot_other_cps_ratings_and_legs(self):
        rows = [synthetic_row(), synthetic_row(L='CITI'), synthetic_row(A='2', E='Q1-31')]
        initial = self.import_rows(rows)
        sid = initial['items'][0]['session_id']
        payload = self.repo.load(sid)
        quote = payload['approved_cps']['ANZ']['quotes'][0]
        quote.update(buy_leg_premium='10.0000000009', sell_leg_premium='2.8765432119')
        quote['submitted_values'] = {k: quote.get(k) for k in ('net_premium', 'buy_leg_premium', 'sell_leg_premium')}
        self.repo.save(payload['session'], payload['approved_cps'])
        self.repo.save_insight_scores(sid, {'ANZ': {'score': '4.123456789', 'rationale': 'Synthetic rating'}})
        before = self.repo.load(sid)
        old_head = self.head(sid)
        frozen = self.revision(old_head['active_revision_id'])
        preview = self.preview([synthetic_row(N='8.123456789')])
        candidate = preview['candidates'][0]
        self.assertEqual(candidate['suggested_action'], 'revision')
        decision = self.decision(candidate, reason='')
        reviewed = self.review(preview, [decision])
        self.assert_review_blocked(reviewed)
        decision['reason'] = 'Synthetic source correction verified'
        result = self.commit(self.review(reviewed, [decision]))
        item, = result['items']
        self.assertEqual(item['action'], 'revision')
        self.assertEqual(item['prior_revision_id'], old_head['active_revision_id'])
        self.assertNotEqual(item['new_revision_id'], item['prior_revision_id'])
        revision = self.revision(item['new_revision_id'])
        self.assertEqual(revision['predecessor_id'], item['prior_revision_id'])
        self.assertEqual(revision['reason'], decision['reason'])
        self.assertEqual(self.revision(old_head['active_revision_id']), frozen)
        after = self.repo.load(sid)
        self.assertEqual(after['approved_cps']['CITI'], before['approved_cps']['CITI'])
        self.assertEqual(after['insight_ratings'], before['insight_ratings'])
        self.assertEqual(after['session']['benchmarks'], before['session']['benchmarks'])
        self.assertEqual(after['session']['requested_structures'], before['session']['requested_structures'])
        old_quotes = {q['structure_id']: q for q in before['approved_cps']['ANZ']['quotes']}
        for quote in after['approved_cps']['ANZ']['quotes']:
            old = old_quotes[quote['structure_id']]
            if old['source_evidence']['workbook_row'] == 18:
                self.assertEqual(quote['net_premium'], '8.123456789')
                self.assertEqual(quote['buy_leg_premium'], old['buy_leg_premium'])
                self.assertEqual(quote['sell_leg_premium'], old['sell_leg_premium'])
            else:
                self.assertEqual(quote, old)

    def test_absent_incoming_benchmark_never_clears_saved_benchmark(self):
        initial = self.import_rows()
        sid = initial['items'][0]['session_id']
        before = self.repo.load(sid)['session']['benchmarks']
        preview = self.preview([synthetic_row(I=None, J=None, K=None, N='8.123456789')])
        result = self.commit(self.review(preview))
        self.assertEqual(result['items'][0]['action'], 'revision')
        self.assertEqual(self.repo.load(sid)['session']['benchmarks'], before)

    def test_no_change_cannot_hide_a_price_correction(self):
        self.import_rows()
        preview = self.preview([synthetic_row(N='8.123456789')])
        decision = self.decision(preview['candidates'][0], action='no_change')
        self.assert_review_blocked(self.review(preview, [decision]))

    def test_source_bytes_remain_immutable_through_review_commit_and_rollback(self):
        data = workbook_bytes([synthetic_row(P='Order')])
        preview = self.preview(data=data)
        path = self.service.store.ready_path(preview['source_id'])
        digest = hashlib.sha256(data).hexdigest()
        decision = self.decision(preview['candidates'][0], confirmed_order_rows=[18])
        reviewed = self.review(preview, [decision])
        self.assertEqual(path.read_bytes(), data)
        result = self.commit(reviewed)
        self.assertEqual(path.read_bytes(), data)
        self.rollback(result)
        self.assertEqual(path.read_bytes(), data)
        self.assertEqual(self.service.store.source(preview['source_id'])['sha256'], digest)

    def test_malicious_order_confirmations_reject_nonphysical_foreign_and_nonorder_rows(self):
        preview = self.preview([synthetic_row(P='Order'), synthetic_row(L='CITI', P='Indic'),
                                synthetic_row(A='2', L='BNP', P='Order', Q=time(1, 10), R=time(1, 12))])
        before = self.business_state()
        base = self.decision(preview['candidates'][0])
        invalid = [[18, 18], [19], [20], [17], [-1], [0], [999999], ['18'],
                   [18.0], [True], '18', None, {'18': True}]
        for index, rows in enumerate(invalid):
            with self.subTest(case=index):
                decision = dict(base, confirmed_order_rows=rows)
                self.assert_failure('INVALID_DECISION', lambda: self.review(preview, [decision]), 400)
                self.assertEqual(self.service.get_preview(preview['preview_id'])['version'], preview['version'])
                self.assertEqual(self.business_state(), before)

    def test_stale_preview_version_blocks_save_and_commit(self):
        preview = self.preview()
        reviewed = self.review(preview)
        before = self.business_state()
        self.assert_failure('PREVIEW_CONFLICT', lambda: self.review(preview), 409)
        self.assert_failure('PREVIEW_CONFLICT', lambda: commit_preview(
            self.service, preview['preview_id'], preview['version'], 'stale-preview-version'), 409)
        self.assertEqual(self.business_state(), before)
        self.commit(reviewed)

    def test_each_target_optimistic_token_is_required_and_checked(self):
        self.import_rows()
        preview = self.preview([synthetic_row(N='8.123456789')])
        candidate = preview['candidates'][0]
        valid = self.decision(candidate)
        for field, stale in [('expected_target_token', '0' * 64),
                             ('expected_revision_id', '0' * 32), ('expected_row_version', -1)]:
            for missing in (False, True):
                with self.subTest(field=field, missing=missing):
                    decision = dict(valid)
                    if missing:
                        decision.pop(field)
                    else:
                        decision[field] = stale
                    preview = self.review(preview, [decision])
                    self.assert_review_blocked(preview)
        self.commit(self.review(preview, [valid]))

    def test_changed_head_blocks_save_and_commit_and_refresh_resets_review(self):
        initial = self.import_rows()
        sid = initial['items'][0]['session_id']
        preview = self.preview([synthetic_row(N='8.123456789')])
        reviewed = self.review(preview)
        payload = self.repo.load(sid)
        payload['session']['synthetic_concurrent_edit'] = True
        self.repo.save(payload['session'], payload['approved_cps'])
        before = self.business_state()
        self.assert_failure('TARGETS_CHANGED', lambda: self.review(reviewed), 409)
        self.assert_failure('TARGETS_CHANGED', lambda: commit_preview(
            self.service, reviewed['preview_id'], reviewed['version'], 'stale-head-commit'), 409)
        self.assertEqual(self.business_state(), before)
        refreshed = self.service.save_decisions(reviewed['preview_id'], dict(
            expected_version=reviewed['version'], refresh_matches=True))
        self.assertEqual(refreshed['decisions'], [])
        self.assertFalse(refreshed['confirm_manual_terms'])
        self.assertFalse(refreshed['can_commit'])
        self.assertTrue(all(c['decision'] is None for c in refreshed['candidates']))
        self.commit(self.review(refreshed))

    def test_atomic_failure_after_second_revision_allows_same_key_retry_and_replay(self):
        preview = self.review(self.preview([synthetic_row(), synthetic_row(A='2', C=date(2030, 10, 2))]))
        before = self.business_state()
        original = SQLiteSessionRepository._append_revision
        calls = []

        def fail_after_second(repository, *args, **kwargs):
            result = original(repository, *args, **kwargs)
            calls.append(result)
            if len(calls) == 2:
                raise RuntimeError('Synthetic transaction interruption')
            return result

        key = 'synthetic-atomic-retry'
        with patch.object(SQLiteSessionRepository, '_append_revision', new=fail_after_second):
            with self.assertRaises(RuntimeError):
                self.commit(preview, key)
        self.assertEqual(len(calls), 2)
        self.assertEqual(self.business_state(), before)
        self.assertEqual(self.count('import_batches'), 0)
        self.assertEqual(self.count('import_batch_items'), 0)
        self.assertEqual(self.service.get_preview(preview['preview_id'])['state'], 'ready')
        result = self.commit(preview, key)
        committed = self.business_state()
        replay = commit_preview(self.service, preview['preview_id'], preview['version'], key)
        self.assertTrue(replay['replayed'])
        self.assertEqual({**result, 'replayed': True}, replay)
        self.assertEqual(self.business_state(), committed)
        self.assertEqual(self.count('import_batches'), 1)

    def test_idempotency_key_cannot_identify_a_different_preview(self):
        first = self.review(self.preview())
        self.commit(first, 'synthetic-key-collision')
        second = self.review(self.preview([synthetic_row(C=date(2030, 10, 2))]))
        before = self.business_state()
        self.assert_failure('IDEMPOTENCY_CONFLICT', lambda: commit_preview(
            self.service, second['preview_id'], second['version'], 'synthetic-key-collision'), 409)
        self.assertEqual(self.business_state(), before)

    def test_full_commit_shape_covers_create_revision_no_change_skip_and_evidence(self):
        batch, prior = self.mixed_batch()
        self.assertEqual(set(batch), {'batch_id', 'preview_id', 'database_status', 'output_status',
                                     'counts', 'items', 'replayed', 'mode'})
        self.assertEqual(batch['database_status'], 'committed')
        self.assertEqual(batch['output_status'], 'not_requested')
        self.assertEqual(batch['mode'], 'manual_log')
        self.assertFalse(batch['replayed'])
        self.assertEqual(batch['counts'], dict(create=1, revision=1, no_change=1, skip=1, undecided=0))
        self.assertEqual(get_batch(self.service, batch['batch_id']), batch)
        expected_keys = {'candidate_id', 'action', 'session_id', 'prior_revision_id', 'new_revision_id',
                         'before_row_version', 'after_row_version', 'reason'}
        preview = self.service.get_preview(batch['preview_id'])
        self.assertEqual(preview['state'], 'committed')
        for item in batch['items']:
            self.assertEqual(set(item), expected_keys)
            self.assertRegex(item['candidate_id'], r'^[a-f0-9]{64}$')
            action = item['action']
            if action == 'skip':
                for field in ('session_id', 'prior_revision_id', 'new_revision_id', 'before_row_version', 'after_row_version'):
                    self.assertIsNone(item[field])
                continue
            self.assertRegex(item['new_revision_id'], r'^[a-f0-9]{32}$')
            if action == 'no_change':
                self.assertEqual(item['prior_revision_id'], item['new_revision_id'])
                self.assertEqual(item['before_row_version'], item['after_row_version'])
                self.assertEqual(self.repo.load(item['session_id']), prior[item['session_id']])
                continue
            if action == 'create':
                self.assertIsNone(item['prior_revision_id'])
                self.assertIsNone(item['before_row_version'])
                self.assertGreater(item['after_row_version'], 0)
            else:
                self.assertNotEqual(item['prior_revision_id'], item['new_revision_id'])
                self.assertEqual(item['after_row_version'], item['before_row_version'] + 1)
            revision = self.revision(item['new_revision_id'])
            self.assertEqual(revision['batch_id'], batch['batch_id'])
            self.assertEqual(revision['source_id'], preview['source_id'])
            self.assertEqual(revision['candidate_id'], item['candidate_id'])
            payload = self.repo.load(item['session_id'])
            physical_row = 20 if action == 'create' else 19
            self.assertEqual(payload['approved_cps']['ANZ']['quotes'][0]['source_evidence']['workbook_row'], physical_row)

    def test_rollback_restores_prior_revisions_tombstones_creates_and_retains_history(self):
        batch, prior = self.mixed_batch()
        revisions = {i['new_revision_id']: self.revision(i['new_revision_id']) for i in batch['items'] if i['new_revision_id']}
        counts = {t: self.count(t) for t in ('rfq_revisions', 'revision_quotes', 'revision_benchmarks')}
        result = self.rollback(batch)
        self.assertEqual(result['state'], 'rolled_back')
        self.assertEqual(get_batch(self.service, batch['batch_id'])['state'], 'rolled_back')
        for item in batch['items']:
            sid = item['session_id']
            if item['action'] == 'create':
                self.assertIsNone(self.repo.load(sid))
                head = self.head(sid)
                self.assertIsNotNone(head['deleted_at'])
                self.assertIsNone(head['active_revision_id'])
                self.assertEqual(head['row_version'], item['after_row_version'] + 1)
            elif item['action'] in ('revision', 'no_change'):
                self.assertEqual(self.content(self.repo.load(sid)), self.content(prior[sid]))
                self.assertEqual(self.head(sid)['active_revision_id'], item['prior_revision_id'])
        for rid, frozen in revisions.items():
            self.assertEqual(self.revision(rid), frozen)
        for table, count in counts.items():
            self.assertEqual(self.count(table), count)

    def test_rollback_refuses_diverged_head_atomically_for_entire_batch(self):
        batch, _ = self.mixed_batch()
        changed = next(i for i in batch['items'] if i['action'] == 'revision')
        payload = self.repo.load(changed['session_id'])
        payload['session']['synthetic_later_edit'] = True
        self.repo.save(payload['session'], payload['approved_cps'])
        before = self.business_state()
        preview = preview_rollback(self.service, batch['batch_id'])
        self.assertFalse(preview['can_rollback'])
        self.assert_failure('ROLLBACK_BLOCKED', lambda: execute_rollback(
            self.service, batch['batch_id'], preview['rollback_token'],
            'Synthetic reviewed reversal', 'synthetic-blocked-rollback'), 409)
        self.assertEqual(self.business_state(), before)
        self.assertEqual(get_batch(self.service, batch['batch_id'])['database_status'], 'committed')

    def test_rollback_refuses_returned_head_when_row_version_has_advanced(self):
        self.import_rows()
        second = self.commit(self.review(self.preview([synthetic_row(N='8.123456789')])))
        third = self.commit(self.review(self.preview([synthetic_row(N='9.123456789')])))
        self.rollback(third)
        item = second['items'][0]
        self.assertEqual(self.head(item['session_id'])['active_revision_id'], item['new_revision_id'])
        self.assertGreater(self.head(item['session_id'])['row_version'], item['after_row_version'])
        before = self.business_state()
        preview = preview_rollback(self.service, second['batch_id'])
        self.assertFalse(preview['can_rollback'])
        self.assert_failure('ROLLBACK_BLOCKED', lambda: execute_rollback(
            self.service, second['batch_id'], preview['rollback_token'],
            'Synthetic reviewed reversal', 'synthetic-stale-row-rollback'), 409)
        self.assertEqual(self.business_state(), before)


    def test_additional_cp_is_a_revision_without_reclassifying_frozen_panel(self):
        initial = self.import_rows()
        sid = initial['items'][0]['session_id']
        before = self.repo.load(sid)
        preview = self.preview([synthetic_row(), synthetic_row(L='CITI')])
        batch = self.commit(self.review(preview))
        self.assertEqual(batch['items'][0]['action'], 'revision')
        after = self.repo.load(sid)
        self.assertEqual(set(after['approved_cps']), {'ANZ', 'CITI'})
        self.assertEqual(after['session']['counterparty_snapshot']['ANZ'], before['session']['counterparty_snapshot']['ANZ'])
        self.assertIn('CITI', after['session']['counterparty_snapshot'])
        self.assertEqual(after['approved_cps']['ANZ'], before['approved_cps']['ANZ'])

    def test_manual_correction_cannot_invent_known_settlement_terms(self):
        initial = self.import_rows()
        sid = initial['items'][0]['session_id']
        saved = self.repo.load(sid)
        saved['session']['requested_structures'][0]['settlement_convention'] = 'whole_period_option'
        self.repo.save(saved['session'], saved['approved_cps'])
        preview = self.preview([synthetic_row(N='8.123456789')])
        reviewed = self.review(preview)
        self.assert_review_blocked(reviewed)
        self.assertEqual(self.repo.load(sid)['approved_cps']['ANZ']['quotes'][0]['net_premium'], '7.123456789')

    def test_duplicate_economics_with_different_terms_require_normal_quote_editor(self):
        initial = self.import_rows()
        sid = initial['items'][0]['session_id']
        saved = self.repo.load(sid)
        original = saved['session']['requested_structures'][0]
        saved['session']['requested_structures'].append(dict(original,
            structure_id='other_settlement', settlement_convention='whole_period_option'))
        self.repo.save(saved['session'], saved['approved_cps'])
        preview = self.preview()
        candidate = preview['candidates'][0]
        target = candidate['target_options'][0]
        decision = dict(candidate_id=candidate['candidate_id'], action='revision', reason='Synthetic review',
            target_session_id=target['session_id'], expected_target_token=target['target_token'],
            expected_revision_id=target['active_revision_id'], expected_row_version=target['row_version'])
        self.assert_review_blocked(self.review(preview, [decision]))


if __name__ == '__main__':
    unittest.main()
