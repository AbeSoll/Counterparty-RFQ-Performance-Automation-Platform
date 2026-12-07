"""ATM through the normal upload route; only disposable SQLite and fixtures."""
from copy import deepcopy
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from database import SQLiteSessionRepository
from workbook_import.commit import commit_preview
from workbook_import.models import ImportFailure
from workbook_import.operator_excel import ADAPTER_VERSION
from workbook_import.rollback import preview_rollback, execute_rollback
from workbook_import.service import WorkbookImportService
from test_workbook_import import known_cells, workbook_bytes


def atm_cells(**changes):
    return {**known_cells(), 'O15': 'ATM', **changes}


class AtmUploadTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.repo = SQLiteSessionRepository(self.root/'test.db', enable_flexible_structures=True)
        self.service = WorkbookImportService(self.repo.db_path, self.root/'sources')

    def preview(self, cells=None, name='6_Sep_26_RFQ1'):
        source = self.service.upload(io.BytesIO(workbook_bytes(atm_cells() if cells is None else cells, sheet_name=name)), 'SYNTHETIC.xlsx')
        return self.service.create_preview(source['source_id'], ADAPTER_VERSION)

    def review(self, preview, **options):
        return self.service.save_decisions(preview['preview_id'], dict(expected_version=preview['version'], automatic=True, **options))

    def commit(self, preview):
        return commit_preview(self.service, preview['preview_id'], preview['version'], 'atm-test-'+preview['preview_id'])

    def snapshot(self, sid):
        with self.service.store.connection() as db:
            return json.loads(db.execute('SELECT snapshot_json FROM rfq_revisions r JOIN rfq_sessions s ON s.active_revision_id=r.revision_id WHERE s.session_id=?', (sid,)).fetchone()[0])

    def test_detect_commit_exact_values_duplicate_retry_and_undo(self):
        preview = self.preview()
        self.assertEqual(preview['mode'], 'atm_sheet')
        self.assertEqual(self.repo.list(), [])
        self.assertEqual(preview['automatic_summary']['create'], 1)
        reviewed = self.review(preview)
        self.assertTrue(reviewed['can_commit'])
        batch = self.commit(reviewed)
        self.assertEqual(batch['mode'], 'atm_sheet')
        sid = batch['items'][0]['session_id']
        saved = self.snapshot(sid)
        q = saved['approved_cps']['ANZ']['quotes'][0]
        self.assertEqual(q['premium'], '2.45001')
        self.assertEqual(q['atm_strike'], '74.9')
        self.assertEqual(q['lower_strike'], '68.9')
        self.assertNotEqual(saved['session'].get('structure_schema_version'), 2)
        self.assertIn('ANZ', saved['session']['counterparty_snapshot'])
        self.assertTrue(self.commit(reviewed)['replayed'])
        self.assertEqual(self.preview()['automatic_summary']['duplicate'], 1)
        rollback = preview_rollback(self.service, batch['batch_id'])
        self.assertTrue(rollback['can_rollback'])
        execute_rollback(self.service, batch['batch_id'], rollback['rollback_token'], 'Synthetic undo', 'atm-undo-test')
        self.assertEqual(self.repo.list(), [])

    def test_formula_cache_requires_confirmation_and_preserves_synthetic(self):
        preview = self.preview(atm_cells(N17={'formula':'AVERAGE(M17,M18)', 'value':'2.45001'}))
        self.assertEqual(preview['automatic_summary']['formula_results'], 1)
        self.assertEqual(preview['automatic_summary']['synthetic_quotes'], 1)
        reviewed = self.review(preview)
        self.assertFalse(reviewed['can_commit'])
        with self.assertRaises(ImportFailure):
            self.commit(reviewed)
        reviewed = self.review(reviewed, confirm_formula_results=True)
        self.assertTrue(reviewed['can_commit'])
        batch = self.commit(reviewed)
        q = self.snapshot(batch['items'][0]['session_id'])['approved_cps']['ANZ']['quotes'][0]
        self.assertTrue(q['is_synthetic'])

    def test_missing_or_external_formula_is_held_even_if_confirmed(self):
        for value in ({'formula':'AVERAGE(M17,M18)', 'value':None}, {'formula':'[other.xlsx]S!A1', 'value':'2.4'}):
            with self.subTest(kind='missing' if value['value'] is None else 'external'):
                preview = self.preview(atm_cells(N17=value))
                self.assertEqual(preview['automatic_summary']['attention'], 1)
                self.assertEqual(preview['automatic_summary']['importable'], 0)

    def test_conflicting_price_time_or_strike_is_held_not_replaced(self):
        sid = self.commit(self.review(self.preview()))['items'][0]['session_id']
        before = self.snapshot(sid)
        for changes in ({'N17':'2.45002'}, {'R17':'10:02:01'}, {'O17':'74.8'}):
            with self.subTest(field=next(iter(changes))):
                preview = self.preview(atm_cells(**changes))
                self.assertEqual(preview['automatic_summary']['attention'], 1)
                self.assertEqual(preview['automatic_summary']['importable'], 0)
        self.assertEqual(self.snapshot(sid), before)

    def test_append_preserves_existing_chat_review_and_scores(self):
        sid = self.commit(self.review(self.preview()))['items'][0]['session_id']
        prior = self.repo.load(sid)
        prior['approved_cps']['ANZ'].update(raw_text='Synthetic retained evidence', reviewed_by='Synthetic reviewer')
        self.repo.save(prior['session'], prior['approved_cps'])
        self.repo.save_insight_scores(sid, {'ANZ':dict(score='3.25', rationale='Synthetic')})
        before = self.snapshot(sid)
        preview = self.preview(atm_cells(N18='2.5', O18='75', P18='Indic', R18='10:03:00'))
        self.assertEqual(preview['automatic_summary']['append'], 1)
        self.commit(self.review(preview))
        after = self.snapshot(sid)
        self.assertEqual(after['approved_cps']['ANZ'], before['approved_cps']['ANZ'])
        self.assertEqual(after['session'], before['session'])
        self.assertEqual(after['insight_ratings'], before['insight_ratings'])
        self.assertIn('BNP', after['approved_cps'])

    def test_distinct_request_creates_separate_rfq_and_deleted_match_is_held(self):
        sid = self.commit(self.review(self.preview()))['items'][0]['session_id']
        preview = self.preview(atm_cells(Q17='11:00:00', R17='11:02:00'))
        self.assertEqual(preview['automatic_summary']['create'], 1)
        self.assertNotEqual(self.commit(self.review(preview))['items'][0]['session_id'], sid)
        self.repo.delete(sid)
        self.assertEqual(self.preview()['automatic_summary']['attention'], 1)

    def test_monthly_summary_is_rejected(self):
        with self.assertRaises(ImportFailure) as error:
            self.preview(name='Sep 26')
        self.assertEqual(error.exception.code, 'SUMMARY_SHEET')

    def test_explicit_replacement_decisions_and_corrections_are_rejected(self):
        preview = self.preview()
        for body in ({'decisions':[{'candidate_id':preview['candidates'][0]['candidate_id'], 'action':'create'}]},
                     {'corrections':[{}]}, {'confirm_formula_results':'true'}):
            with self.subTest(field=next(iter(body))), self.assertRaises(ImportFailure):
                self.review(preview, **body)

    def test_new_atm_inherits_flexible_scores(self):
        from test_manual_log_import import workbook_bytes as log_bytes, synthetic_row
        from datetime import date
        source = self.service.upload(io.BytesIO(log_bytes([synthetic_row(C=date(2026,9,5), E='Jan27')])), 'SYNTHETIC.xlsx')
        flexible = self.service.create_preview(source['source_id'], 'manual-quote-log-v1', sheet_name='SYNTHETIC')
        flexible = self.service.save_decisions(flexible['preview_id'], dict(expected_version=flexible['version'], automatic=True, confirm_manual_terms=True))
        sid = self.commit(flexible)['items'][0]['session_id']
        self.repo.save_insight_scores(sid, {'ANZ':dict(score='3.75', rationale='Synthetic')})
        target = self.commit(self.review(self.preview()))['items'][0]['session_id']
        self.assertEqual(self.repo.load_insight_scores(target)['ANZ']['score'], 3.75)

    def test_append_new_structure_preserves_existing_quotes_and_benchmark(self):
        sid = self.commit(self.review(self.preview()))['items'][0]['session_id']
        before = self.snapshot(sid)
        cells = atm_cells()
        for ref, value in list(cells.items()):
            row = int(''.join(filter(str.isdigit, ref)))
            if row >= 17:
                cells[''.join(filter(str.isalpha, ref)) + str(row + 15)] = value
        cells['E32'] = 'May-28'
        preview = self.preview(cells)
        self.assertEqual(preview['automatic_summary']['append'], 1)
        self.commit(self.review(preview))
        after = self.snapshot(sid)
        self.assertEqual(after['approved_cps']['ANZ']['quotes'][0], before['approved_cps']['ANZ']['quotes'][0])
        self.assertEqual(len(after['approved_cps']['ANZ']['quotes']), 2)
        for key, benchmark in before['session']['bbg_benchmarks'].items():
            self.assertEqual(after['session']['bbg_benchmarks'][key], benchmark)
        self.assertEqual(self.preview(cells)['automatic_summary']['duplicate'], 1)

    def test_stale_review_cannot_commit_after_another_rfq_changes(self):
        reviewed = self.review(self.preview())
        self.commit(self.review(self.preview(atm_cells(Q17='11:00:00', R17='11:02:00'))))
        with self.assertRaises(ImportFailure) as error:
            self.commit(reviewed)
        self.assertEqual(error.exception.code, 'TARGETS_CHANGED')
        self.assertEqual(len(self.repo.list()), 1)

    def test_transaction_failure_rolls_back_then_same_key_retry_succeeds(self):
        reviewed = self.review(self.preview())
        append_revision = SQLiteSessionRepository._append_revision

        def fail_after_write(repository, *args, **kwargs):
            append_revision(repository, *args, **kwargs)
            raise RuntimeError('Synthetic interrupted import')

        with patch.object(SQLiteSessionRepository, '_append_revision', new=fail_after_write):
            with self.assertRaisesRegex(RuntimeError, 'Synthetic interrupted import'):
                self.commit(reviewed)
        self.assertEqual(self.repo.list(), [])
        with self.service.store.connection() as db:
            self.assertEqual(db.execute('SELECT count(*) FROM import_batches').fetchone()[0], 0)
        batch = self.commit(reviewed)
        self.assertEqual(batch['counts']['create'], 1)
        self.assertTrue(self.commit(reviewed)['replayed'])

    def test_saved_formula_confirmation_is_reset_when_matches_refresh(self):
        preview = self.preview(atm_cells(N17={'formula':'AVERAGE(M17,M18)', 'value':'2.45001'}))
        reviewed = self.review(preview, confirm_formula_results=True)
        self.assertTrue(reviewed['can_commit'])
        refreshed = self.service.save_decisions(reviewed['preview_id'], dict(expected_version=reviewed['version'], refresh_matches=True))
        self.assertFalse(refreshed['confirm_formula_results'])
        self.assertFalse(self.review(refreshed)['can_commit'])

    def test_generic_swap_and_malformed_flexible_do_not_become_atm(self):
        with self.assertRaises(ImportFailure):
            self.preview(known_cells())
        from test_manual_log_import import workbook_bytes as log_bytes, synthetic_row
        # A genuinely malformed Flexible log is rejected, never reinterpreted as ATM.
        source = self.service.upload(io.BytesIO(log_bytes([synthetic_row(F='abc')])), 'SYNTHETIC.xlsx')
        with self.assertRaises(ImportFailure):
            self.service.create_preview(source['source_id'], ADAPTER_VERSION)
        # A blank Volume/Mo is valid operator input: it stays a manual log and is not mistaken for ATM.
        source = self.service.upload(io.BytesIO(log_bytes([synthetic_row(F=None)])), 'SYNTHETIC.xlsx')
        preview = self.service.create_preview(source['source_id'], ADAPTER_VERSION)
        self.assertEqual(preview['mode'], 'manual_log')

    def test_unavailable_counterparty_rolls_back_import(self):
        reviewed = self.review(self.preview())
        with patch('counterparty_store.directory', return_value={}):
            with self.assertRaises(ImportFailure) as error:
                self.commit(reviewed)
        self.assertEqual(error.exception.code, 'COUNTERPARTY_UNAVAILABLE')
        self.assertEqual(self.repo.list(), [])
