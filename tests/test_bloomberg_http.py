"""Bloomberg preview/save contract; run in an isolated checkout like other HTTP tests."""
import copy
import http.client
import json
import tempfile
import threading
import unittest
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

import web_app
from cp_parser.models import SessionConfig
from session_manager import SessionManager


KEY = 'Jan27|-5'
READING = {'tenor': 'Jan27', 'band': '-5', 'premium': 0, 'atm_strike': 75.125,
           'lower_strike': 70.125, 'swap_ref': 75.2, 'timestamp': '16:30:00',
           'bop_id': 'BOP1', 'source': 'BLPAPI', 'validation_status': 'ready',
           'valuation_at': '2026-09-07T16:30:00+08:00',
           'validation_errors': [], 'provenance': {'field_map': {'premium': 'VERIFIED_FIELD'},
               'raw_values': {'VERIFIED_FIELD': 0}, 'mapping_verified': True,
               'retrieved_at': '2026-09-07T08:31:00+00:00', 'valuation_timezone': 'Asia/Kuala_Lumpur'}}


class TestBloombergHTTP(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.manager = SessionManager(storage_dir=Path(self.temp.name), write_json_backup=False)
        session = {'session_id': '20260907-01', 'date': '2026-09-07', 'exercise_sequence': 1,
                   'commodity': 'Brent (CO1)', 'rfq_t': '16:40:00',
                   'tenor_band_pairs': [{'tenor': 'Jan27', 'band': '-5'}], 'bbg_benchmarks': {}}
        self.manager.save_session(session, {})
        self.originals = {name: getattr(web_app, name) for name in
                          ('session_manager', 'current_session', 'approved_cps', 'bbg_previews')}
        web_app.session_manager = self.manager
        web_app.current_session = SessionConfig.from_dict(session)
        web_app.approved_cps = {}
        web_app.bbg_previews = web_app.ParseDraftStore(900)
        self.extractor_patch = patch.object(web_app, 'BloombergBOPExtractor')
        self.extractor = self.extractor_patch.start().return_value
        self.result = {'success': True, 'complete': True, 'benchmarks': {KEY: copy.deepcopy(READING)},
                       'source': 'BLPAPI', 'errors': [], 'warnings': []}
        self.extractor.extract_from_api.side_effect = lambda *a, **kw: copy.deepcopy(self.result)
        self.extractor.check_connection.return_value = {'available': False, 'connected': False, 'reason': 'SDK unavailable'}
        self.extractor.parse_raw_bop_input.return_value = {'success': False, 'complete': False, 'benchmarks': {}, 'error': 'No table'}
        self.sync_patch = patch.object(web_app.DashboardHandler, '_auto_sync_master', return_value={'status': 'test_only'})
        self.sync = self.sync_patch.start()
        self.server = ThreadingHTTPServer(('127.0.0.1', 0), web_app.DashboardHandler)
        self.thread = threading.Thread(target=self.server.serve_forever, kwargs={'poll_interval': .01}, daemon=True)
        self.thread.start()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(3)
        self.sync_patch.stop()
        self.extractor_patch.stop()
        for name, value in self.originals.items():
            setattr(web_app, name, value)
        self.temp.cleanup()

    def context(self):
        sid = web_app.current_session.session_id
        stored = self.manager.load_session(sid)
        return {'session_id': sid, 'expected_revision_id': stored['active_revision_id'],
                'expected_row_version': stored['row_version']}

    def request(self, path, payload=None):
        conn = http.client.HTTPConnection('127.0.0.1', self.server.server_port, timeout=5)
        try:
            conn.request('POST' if payload is not None else 'GET', path,
                         body=json.dumps(payload) if payload is not None else None,
                         headers={'Content-Type': 'application/json'})
            response = conn.getresponse()
            return response.status, json.loads(response.read())
        finally:
            conn.close()

    def fetch(self, **extra):
        return self.request('/api/bbg-bop-extract', {**self.context(), 'mode': 'api', 'bop_map': {KEY: 'BOP1'}, **extra})

    def save(self, benchmarks, preview_id=None, **extra):
        return self.request('/api/bbg-benchmark', {**self.context(), 'benchmarks': benchmarks,
                            'preview_id': preview_id, **extra})

    def test_fetch_only_creates_preview_and_save_preserves_server_evidence(self):
        before = self.context()
        status, preview = self.fetch()
        self.assertEqual(status, 200)
        self.assertEqual(self.context(), before)
        self.assertEqual(self.manager.load_session(before['session_id'])['session']['bbg_benchmarks'], {})
        incoming = copy.deepcopy(preview['benchmarks'])
        incoming[KEY]['provenance'] = {'forged': True}
        status, saved = self.save(incoming, preview['preview_id'])
        self.assertEqual(status, 200, saved)
        self.assertEqual(saved['benchmarks'][KEY]['provenance'], READING['provenance'])
        stored = self.manager.load_session(before['session_id'])['session']['bbg_benchmarks'][KEY]
        self.assertEqual(float(stored['premium']), 0)
        self.assertEqual(stored['source'], 'BLPAPI')
        self.assertEqual(stored['provenance'], READING['provenance'])
        self.assertNotEqual(self.context(), before)
        self.sync.assert_called_once()

    def test_manual_edit_records_original_evidence_and_changes(self):
        _, preview = self.fetch()
        incoming = copy.deepcopy(preview['benchmarks'])
        incoming[KEY]['premium'] = 2.75
        status, saved = self.save(incoming, preview['preview_id'])
        self.assertEqual(status, 200, saved)
        row = saved['benchmarks'][KEY]
        self.assertEqual(row['source'], 'MANUAL_EDIT')
        self.assertEqual(row['provenance']['raw_values'], READING['provenance']['raw_values'])
        self.assertEqual(row['provenance']['manual_edits'][0]['changes']['premium'], {'before': 0, 'after': 2.75})

    def test_unverified_preview_cannot_be_approved_by_changing_client_flags(self):
        self.result['benchmarks'][KEY]['validation_status'] = 'unverified'
        self.result['complete'] = False
        _, preview = self.fetch()
        incoming = copy.deepcopy(preview['benchmarks'])
        incoming[KEY]['validation_status'] = 'ready'
        incoming[KEY]['source'] = 'MANUAL'
        incoming[KEY]['premium'] = 2.75
        status, _ = self.save(incoming, preview['preview_id'])
        self.assertEqual(status, 422)
        self.sync.assert_not_called()

    def test_existing_provenance_survives_save_without_client_metadata(self):
        _, preview = self.fetch()
        _, first = self.save(preview['benchmarks'], preview['preview_id'])
        plain = {k: v for k, v in first['benchmarks'][KEY].items() if k not in ('source', 'provenance', 'validation_status', 'validation_errors')}
        status, saved = self.save({KEY: plain})
        self.assertEqual(status, 200)
        self.assertEqual(saved['benchmarks'][KEY]['provenance'], READING['provenance'])
        self.assertEqual(saved['benchmarks'][KEY]['source'], 'BLPAPI')

    def test_missing_preview_cannot_forge_bloomberg_source(self):
        status, _ = self.save({KEY: READING})
        self.assertEqual(status, 422)

    def test_expired_preview_requires_refetch(self):
        _, preview = self.fetch()
        web_app.bbg_previews.clear()
        status, data = self.save(preview['benchmarks'], preview['preview_id'])
        self.assertEqual((status, data['code']), (409, 'BBG_PREVIEW_EXPIRED'))

    def test_stale_preview_cannot_attach_to_current_revision(self):
        _, preview = self.fetch()
        self.save({KEY: self.manual_reading(1.25)})
        status, data = self.save(preview['benchmarks'], preview['preview_id'])
        self.assertEqual((status, data['code']), (409, 'RFQ_CONFLICT'))

    def test_api_errors_do_not_silently_parse_paste(self):
        self.extractor.extract_from_api.side_effect = TimeoutError('Diagnostic timeout')
        status, data = self.fetch(raw_input='Jan27\t-5\t75\t70\t2.5\t75\t16:30:00\tBOP1')
        self.assertEqual(status, 200)
        self.assertFalse(data['success'])
        self.assertIn('Diagnostic timeout', data['error'])
        self.extractor.parse_raw_bop_input.assert_not_called()

    def test_paste_never_contacts_bloomberg(self):
        self.fetch(mode='paste', raw_input='BOP1')
        self.extractor.check_connection.assert_not_called()
        self.extractor.extract_from_api.assert_not_called()
        self.extractor.parse_raw_bop_input.assert_called_once()

    def test_malformed_context_mode_and_structures_are_rejected(self):
        self.assertEqual(self.fetch(expected_row_version=-1)[0], 409)
        self.assertEqual(self.fetch(mode='auto')[0], 400)
        self.assertEqual(self.fetch(bop_map={'Feb27|-10': 'BOP2'})[0], 422)
        self.assertEqual(self.fetch(bop_map=['BOP1'])[0], 400)

    def test_invalid_prices_and_structures_do_not_save(self):
        for benchmarks in ({KEY: {'premium': 'NaN'}}, {KEY: {'premium': True}},
                           {'Feb27|-5': {'premium': 1}}, {KEY: {'tenor': 'Feb27', 'premium': 1}}):
            with self.subTest(benchmarks=benchmarks):
                self.assertEqual(self.save(benchmarks)[0], 422)
        self.sync.assert_not_called()

    def test_waiting_for_bloomberg_does_not_lock_session_and_late_result_is_rejected(self):
        entered, release = threading.Event(), threading.Event()
        def slow(*args, **kwargs):
            entered.set()
            release.wait(4)
            return copy.deepcopy(self.result)
        self.extractor.extract_from_api.side_effect = slow
        replies = []
        thread = threading.Thread(target=lambda: replies.append(self.fetch()))
        thread.start()
        try:
            self.assertTrue(entered.wait(2))
            self.assertEqual(self.request('/api/session')[0], 200)
            self.assertEqual(self.request('/api/bbg-status')[0], 503)
            self.assertEqual(self.save({KEY: self.manual_reading(1.25)})[0], 200)
        finally:
            release.set()
            thread.join(5)
        self.assertEqual(replies[0][0], 409)
        self.assertEqual(replies[0][1]['code'], 'RFQ_CONFLICT')

    @staticmethod
    def manual_reading(premium):
        return {field: premium if field == 'premium' else READING[field] for field in
                ('tenor', 'band', 'premium', 'atm_strike', 'lower_strike', 'swap_ref', 'timestamp', 'bop_id')}

    def test_invalid_manual_edits_cannot_bypass_browser_validation(self):
        _, preview = self.fetch()
        for change in ({'premium': ''}, {'lower_strike': 100}, {'timestamp': '25:00:00'},
                       {'timestamp': '08/09/2026 16:30:00'}):
            with self.subTest(change=change):
                row = {**preview['benchmarks'][KEY], **change}
                status, data = self.save({KEY: row}, preview['preview_id'])
                self.assertEqual(status, 422, data)

    def test_day_first_manual_timestamp_saves_canonical_instant(self):
        row = {**self.manual_reading(2.5), 'timestamp': '07/09/2026 16:30:00'}
        status, data = self.save({KEY: row})
        self.assertEqual(status, 200, data)
        self.assertEqual(data['benchmarks'][KEY]['valuation_at'], '2026-09-07T16:30:00+08:00')
        stored = self.manager.load_session(self.context()['session_id'])
        self.assertEqual(stored['session']['bbg_benchmarks'][KEY]['valuation_at'], '2026-09-07T16:30:00+08:00')

    def test_api_valuation_for_other_rfq_day_is_preview_only(self):
        self.result['benchmarks'][KEY]['valuation_at'] = '2026-09-08T00:30:00+08:00'
        _, preview = self.fetch()
        self.assertFalse(preview['complete'])
        self.assertEqual(preview['benchmarks'][KEY]['validation_status'], 'incomplete')
        self.assertEqual(self.save(preview['benchmarks'], preview['preview_id'])[0], 422)


if __name__ == '__main__':
    unittest.main()
