"""Local capture fixtures and retired-route checks; no desktop access."""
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

    @staticmethod
    def result_for(job):
        rows = []
        for index, structure in enumerate(job['structures']):
            upper = 75.125 + index
            lower = upper - structure['width']
            raw = {
                'upper_strike': str(upper), 'lower_strike': str(lower),
                'premium': str(2.5 + index), 'swap_ref': str(upper),
                'valuation_time': '16:30:12', 'bop_id': f'BOPTEST{index + 1}',
            }
            rows.append({
                'tenor': structure['tenor'], 'band': structure['band'], 'status': 'ok',
                'source': 'SCREEN_AUTOMATION', 'upper_strike': upper,
                'lower_strike': lower, 'premium': 2.5 + index,
                'swap_ref': upper, 'valuation_time': '16:30:12',
                'captured_at': '2026-09-10T08:31:00Z', 'bop_id': f'BOPTEST{index + 1}',
                'screenshot': f'{index + 1:03d}-{structure["tenor"]}-{structure["band"]}-after.png',
                'raw_values': raw,
            })
        return {
            'schema_version': 1, 'job_id': job['job_id'], 'job_token': job['job_token'],
            'source': 'SCREEN_AUTOMATION', 'completed_at': '2026-09-10T08:32:00Z',
            'context': job['context'], 'revision_tokens': job['revision_tokens'], 'rows': rows,
        }

    def test_removed_file_transfer_routes_are_unavailable(self):
        before = self.manager.load_session(self.context()['session_id'])
        for path in ('/api/bbg-screen-job', '/api/bbg-screen-result'):
            status, _ = self.request_json(path, self.context())
            self.assertEqual(status, 404)
        self.assertEqual(before, self.manager.load_session(self.context()['session_id']))
