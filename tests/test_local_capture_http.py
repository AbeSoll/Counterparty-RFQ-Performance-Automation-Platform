import os
from unittest.mock import patch
from test_bbg_screen_http import TestBloombergScreenAutomationHTTP
import web_app


class FakeRunner:
    def __init__(self): self.job = None; self.result = None
    def start(self, job):
        self.job = job
        return {'run_id': 'r1', 'state': 'running', 'context': job['context']}
    def completed_result(self, run_id):
        if run_id != 'r1': raise ValueError('Wrong run')
        return self.result
    def stop(self, run_id): return {'state': 'stopped', 'run_id': run_id}


class LocalCaptureHTTPTests(TestBloombergScreenAutomationHTTP):
    def setUp(self):
        super().setUp()
        self.runner = FakeRunner()
        self.runner_patch = patch.object(web_app, 'get_local_capture_runner', return_value=self.runner)
        self.runner_patch.start()
    def tearDown(self):
        self.runner_patch.stop()
        super().tearDown()
    def capture(self, path, body, **headers):
        import json
        return self.request('/api/bbg-capture/'+path, json.dumps(body).encode(),
                            {'Content-Type': 'application/json', 'X-RFQ-Capture': '1', **headers})
    def test_capture_requires_consent_same_origin_and_operator(self):
        status, _ = self.capture('start', self.context())
        self.assertEqual(status, 422)
        status, _ = self.capture('start', {**self.context(), 'desktop_confirmed': True}, Origin='https://untrusted.example')
        self.assertEqual(status, 403)
        with patch.dict(os.environ, {'RFQ_VIEWER_MODE': '1'}):
            status, _ = self.capture('start', {**self.context(), 'desktop_confirmed': True})
            self.assertEqual(status, 403)
        self.assertIsNone(self.runner.job)
    def test_capture_stages_review_and_does_not_save(self):
        before = self.manager.load_session(web_app.current_session.session_id)
        status, data = self.capture('start', {**self.context(), 'desktop_confirmed': True})
        self.assertEqual(status, 202, data)
        self.assertFalse(self.runner.job['save_deal'])
        self.runner.result = self.result_for(self.runner.job)
        status, preview = self.capture('preview', {**self.context(), 'run_id': 'r1'})
        self.assertEqual(status, 200, preview)
        self.assertTrue(preview['complete'])
        self.assertEqual(self.manager.load_session(web_app.current_session.session_id), before)
    def test_stale_and_partial_capture_rejected(self):
        status, data = self.capture('start', {**self.context(), 'desktop_confirmed': True})
        self.assertEqual(status, 202, data)
        self.runner.result = self.result_for(self.runner.job)
        self.runner.result['rows'][0]['status'] = 'partial'
        status, _ = self.capture('preview', {**self.context(), 'run_id': 'r1'})
        self.assertEqual(status, 422)
        self.runner.result = self.result_for(self.runner.job)
        self.runner.result['revision_tokens']['expected_row_version'] += 1
        status, _ = self.capture('preview', {**self.context(), 'run_id': 'r1'})
        self.assertEqual(status, 409)

    def test_actual_atm_adapter_result_stages_all_rows_without_saving(self):
        import tempfile
        from pathlib import Path
        import bbg_ovml_bot as bot
        from test_bbg_ovml_bot import FakeController, coordinates
        before = self.manager.load_session(web_app.current_session.session_id)
        status, data = self.capture('start', {**self.context(), 'desktop_confirmed': True})
        self.assertEqual(status, 202, data)
        controller = FakeController({(7, 7): '2.123456', (8, 8): '87.036', (9, 9): '17:30:00'})
        with tempfile.TemporaryDirectory() as temporary:
            self.runner.result = bot.execute_job(self.runner.job, job_path=Path(temporary)/'job.json',
                coords=coordinates(), controller=controller, output_root=Path(temporary)/'out')
            self.assertEqual(self.runner.result['status'], 'completed')
            status, preview = self.capture('preview', {**self.context(), 'run_id': 'r1'})
        self.assertEqual(status, 200, preview)
        self.assertTrue(preview['complete'])
        self.assertEqual(set(preview['benchmarks']), {'Jan27|-5', 'Feb27|-10'})
        self.assertEqual(self.manager.load_session(web_app.current_session.session_id), before)
        self.assertNotIn((11, 11), controller.clicked)
