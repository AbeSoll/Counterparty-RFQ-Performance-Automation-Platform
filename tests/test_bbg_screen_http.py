"""HTTP hand-off tests for Bloomberg screen automation; no desktop access."""
import copy
import hashlib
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


class TestBloombergScreenAutomationHTTP(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.manager = SessionManager(storage_dir=Path(self.temp.name), write_json_backup=False)
        session = {
            'session_id': '20260910-01', 'date': '2026-09-10', 'exercise_sequence': 1,
            'commodity': 'Brent (CO1)', 'rfq_t': '16:40:00',
            'tenor_band_pairs': [
                {'tenor': 'Jan27', 'band': '-5'},
                {'tenor': 'Feb27', 'band': '-10'},
            ],
            'bbg_benchmarks': {},
        }
        self.manager.save_session(session, {})
        names = ('session_manager', 'current_session', 'approved_cps', 'bbg_previews',
                 'bbg_screen_jobs', 'benchmark_workflow')
        self.originals = {name: getattr(web_app, name) for name in names}
        web_app.session_manager = self.manager
        web_app.current_session = SessionConfig.from_dict(session)
        web_app.approved_cps = {}
        web_app.bbg_previews = web_app.ParseDraftStore(900)
        web_app.bbg_screen_jobs = web_app.ParseDraftStore(4 * 60 * 60)
        web_app.benchmark_workflow = None
        self.sync_patch = patch.object(
            web_app.DashboardHandler, '_auto_sync_master', return_value={'status': 'test_only'}
        )
        self.sync = self.sync_patch.start()
        self.server = ThreadingHTTPServer(('127.0.0.1', 0), web_app.DashboardHandler)
        self.thread = threading.Thread(
            target=self.server.serve_forever, kwargs={'poll_interval': .01}, daemon=True
        )
        self.thread.start()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(3)
        self.sync_patch.stop()
        for name, value in self.originals.items():
            setattr(web_app, name, value)
        self.temp.cleanup()

    def context(self):
        stored = self.manager.load_session(web_app.current_session.session_id)
        return {
            'session_id': web_app.current_session.session_id,
            'expected_revision_id': stored['active_revision_id'],
            'expected_row_version': stored['row_version'],
        }

    def request_json(self, path, payload):
        body = json.dumps(payload).encode('utf-8')
        return self.request(path, body, {'Content-Type': 'application/json'})

    def request(self, path, body, headers):
        conn = http.client.HTTPConnection('127.0.0.1', self.server.server_port, timeout=5)
        try:
            conn.request('POST', path, body=body, headers=headers)
            response = conn.getresponse()
            raw = response.read()
            return response.status, json.loads(raw)
        finally:
            conn.close()

    def create_job(self):
        status, data = self.request_json('/api/bbg-screen-job', self.context())
        self.assertEqual(status, 200, data)
        return data['job']

    @staticmethod
    def result_for(job):
        rows = []
        for index, structure in enumerate(job['structures']):
            upper = 75.125 + index
            lower = upper - structure['width']
            raw = {
                'upper_strike': str(upper), 'lower_strike': str(lower),
                'premium': str(2.5 + index), 'swap_ref': str(75.25 + index),
                'valuation_time': '16:30:12', 'bop_id': f'BOPTEST{index + 1}',
            }
            rows.append({
                'tenor': structure['tenor'], 'band': structure['band'], 'status': 'ok',
                'source': 'SCREEN_AUTOMATION', 'upper_strike': upper,
                'lower_strike': lower, 'premium': 2.5 + index,
                'swap_ref': 75.25 + index, 'valuation_time': '16:30:12',
                'captured_at': '2026-09-10T08:31:00Z', 'bop_id': f'BOPTEST{index + 1}',
                'screenshot': f'{index + 1:03d}-{structure["tenor"]}-{structure["band"]}-after.png',
                'raw_values': raw,
            })
        return {
            'schema_version': 1, 'job_id': job['job_id'], 'job_token': job['job_token'],
            'source': 'SCREEN_AUTOMATION', 'completed_at': '2026-09-10T08:32:00Z',
            'context': job['context'], 'revision_tokens': job['revision_tokens'], 'rows': rows,
        }

    def upload_result(self, result, *, filename='result.json'):
        raw = json.dumps(result, separators=(',', ':')).encode('utf-8')
        boundary = '----rfq-screen-test-boundary'
        body = (
            f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="{filename}"\r\n'
            'Content-Type: application/json\r\n\r\n'
        ).encode('ascii') + raw + f'\r\n--{boundary}--\r\n'.encode('ascii')
        status, data = self.request(
            '/api/bbg-screen-result', body,
            {'Content-Type': f'multipart/form-data; boundary={boundary}'},
        )
        return status, data, hashlib.sha256(raw).hexdigest()

    def test_job_uses_exact_sparse_session_pairs_and_changes_no_rfq_data(self):
        before = copy.deepcopy(self.manager.load_session('20260910-01'))
        job = self.create_job()
        self.assertEqual(
            [(row['tenor'], row['band'], row['width']) for row in job['structures']],
            [('Jan27', '-5', 5.0), ('Feb27', '-10', 10.0)],
        )
        self.assertEqual(job['context']['rfq_date'], '2026-09-10')
        self.assertTrue(job['job_token'])
        self.assertFalse(job['save_deal'])
        self.assertEqual(self.manager.load_session('20260910-01'), before)

    def test_capture_only_result_with_blank_bop_is_accepted_for_review(self):
        job = self.create_job()
        result = self.result_for(job)
        for row in result['rows']:
            row['bop_id'] = ''
            row['raw_values']['bop_id'] = ''
        status, preview, _ = self.upload_result(result)
        self.assertEqual(status, 200, preview)
        self.assertEqual(preview['benchmarks']['Jan27|-5']['bop_id'], '')

    def test_valid_result_is_preview_only_with_server_file_evidence(self):
        job = self.create_job()
        result = self.result_for(job)
        status, preview, file_hash = self.upload_result(result)
        self.assertEqual(status, 200, preview)
        self.assertTrue(preview['complete'])
        self.assertEqual(preview['source'], 'SCREEN_AUTOMATION')
        self.assertTrue(preview['preview_id'])
        row = preview['benchmarks']['Jan27|-5']
        self.assertEqual(row['valuation_at'], '2026-09-10T16:30:12+08:00')
        self.assertEqual(row['source'], 'SCREEN_AUTOMATION')
        self.assertEqual(row['provenance']['screenshot'], '001-Jan27--5-after.png')
        self.assertEqual(row['provenance']['result_file_sha256'], file_hash)
        self.assertEqual(row['provenance']['raw_values']['premium'], '2.5')
        self.assertEqual(self.manager.load_session('20260910-01')['session']['bbg_benchmarks'], {})
        self.sync.assert_not_called()

    def test_reviewed_result_saves_and_preserves_screen_provenance(self):
        job = self.create_job()
        status, preview, _ = self.upload_result(self.result_for(job))
        self.assertEqual(status, 200, preview)
        payload = {
            **self.context(), 'benchmarks': preview['benchmarks'],
            'preview_id': preview['preview_id'],
        }
        status, saved = self.request_json('/api/bbg-benchmark', payload)
        self.assertEqual(status, 200, saved)
        row = saved['benchmarks']['Jan27|-5']
        self.assertEqual(row['source'], 'SCREEN_AUTOMATION')
        self.assertEqual(row['provenance']['job_id'], job['job_id'])
        self.assertEqual(row['provenance']['capture_method'], 'clipboard_and_screen')
        self.sync.assert_called_once()

    def test_unknown_stale_and_invalid_results_are_rejected(self):
        job = self.create_job()
        cases = []
        unknown = self.result_for(job)
        unknown['job_token'] = 'A' * 24
        cases.append((unknown, 409))
        wrong_width = self.result_for(job)
        wrong_width['rows'][0]['lower_strike'] += 1
        cases.append((wrong_width, 422))
        missing = self.result_for(job)
        missing['rows'].pop()
        cases.append((missing, 422))
        for payload, expected_status in cases:
            with self.subTest(expected_status=expected_status):
                status, _, _ = self.upload_result(payload)
                self.assertEqual(status, expected_status)

        # A legitimate result is stale after another benchmark mutation.
        stale = self.result_for(job)
        manual = {
            'Jan27|-5': {'tenor': 'Jan27', 'band': '-5', 'atm_strike': 75,
                         'lower_strike': 70, 'premium': 2.5, 'swap_ref': 75,
                         'timestamp': '16:30:00', 'bop_id': 'BOPMANUAL'}
        }
        status, _ = self.request_json('/api/bbg-benchmark', {**self.context(), 'benchmarks': manual})
        self.assertEqual(status, 200)
        status, data, _ = self.upload_result(stale)
        self.assertEqual(status, 409, data)

    def test_upload_requires_one_json_file_and_incomplete_preview_cannot_save(self):
        status, data = self.request(
            '/api/bbg-screen-result', b'{}', {'Content-Type': 'application/json'}
        )
        self.assertEqual(status, 400, data)
        job = self.create_job()
        status, data, _ = self.upload_result(self.result_for(job), filename='result.txt')
        self.assertEqual(status, 400, data)

        context = self.context()
        preview_id = web_app.bbg_previews.put({
            'context': context, 'source': 'SCREEN_AUTOMATION', 'complete': False,
            'benchmarks': {'Jan27|-5': {'validation_status': 'incomplete'}},
        })
        status, data = self.request_json('/api/bbg-benchmark', {
            **context, 'preview_id': preview_id,
            'benchmarks': {'Jan27|-5': {'premium': 2.5}},
        })
        self.assertEqual((status, data['code']), (422, 'BBG_PREVIEW_INCOMPLETE'))


if __name__ == '__main__':
    unittest.main()
