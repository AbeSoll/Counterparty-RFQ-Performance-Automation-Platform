"""Loopback-only manual import contract, run with a disposable application root."""
from copy import deepcopy
from datetime import date, time
import http.client
from http.server import ThreadingHTTPServer
import io
import json
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch

import openpyxl

from workbook_import.service import WorkbookImportService
from test_manual_extract import HEADERS, synthetic_row


def log_bytes():
    workbook = openpyxl.Workbook()
    sheet = workbook.active
    sheet.title = 'SYNTHETIC'
    sheet.append(HEADERS)
    sheet.append(synthetic_row(C=date(2030, 10, 1), Q=time(23, 57), R=time(0, 3), P='Order'))
    stream = io.BytesIO()
    workbook.save(stream)
    workbook.close()
    return stream.getvalue()


class ManualLogHTTPTests(unittest.TestCase):
    def setUp(self):
        import web_app
        from session_manager import SessionManager
        self.web = web_app
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        root = Path(self.temp.name)
        manager = SessionManager(storage_dir=root/'sessions', db_path=root/'test.db', write_json_backup=False)
        self.service = WorkbookImportService(manager.db_path, root/'sources')
        self.patch = patch.multiple(web_app, session_manager=manager, workbook_import_service=self.service,
                                    approved_cps={}, current_session=deepcopy(web_app.current_session))
        self.patch.start()
        self.addCleanup(self.patch.stop)
        self.env = patch.dict('os.environ', {'RFQ_ENABLE_WORKBOOK_IMPORT': '0', 'RFQ_VIEWER_MODE': '0', 'RFQ_ONEDRIVE_PUBLISH': '0'})
        self.env.start()
        self.addCleanup(self.env.stop)
        self.server = ThreadingHTTPServer(('127.0.0.1', 0), web_app.DashboardHandler)
        self.thread = threading.Thread(target=self.server.serve_forever, kwargs={'poll_interval': .01}, daemon=True)
        self.thread.start()
        self.addCleanup(self.close_server)

    def close_server(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(5)

    def request(self, method, path, body=None, headers=None):
        connection = http.client.HTTPConnection('127.0.0.1', self.server.server_port, timeout=10)
        try:
            connection.request(method, path, body, headers or {})
            response = connection.getresponse()
            raw = response.read()
            return response.status, json.loads(raw) if response.getheader('Content-Type', '').startswith('application/json') else raw
        finally:
            connection.close()

    def post(self, path, body, **headers):
        return self.request('POST', path, json.dumps(body), {'Content-Type': 'application/json', **headers})

    def upload(self, data=None):
        data = log_bytes() if data is None else data
        body = (b'--manual-test\r\nContent-Disposition: form-data; name="file"; filename="SYNTHETIC.xlsx"\r\n'
                b'Content-Type: application/vnd.openxmlformats-officedocument.spreadsheetml.sheet\r\n\r\n'
                + data + b'\r\n--manual-test--\r\n')
        status, source = self.request('POST', '/api/manual-import/sources', body,
                                     {'Content-Type': 'multipart/form-data; boundary=manual-test'})
        self.assertEqual(status, 201)
        self.assertEqual(source['sheet_names'], ['SYNTHETIC'])
        return source

    def preview(self):
        source = self.upload()
        status, preview = self.post('/api/manual-import/previews', {'source_id': source['source_id']})
        self.assertEqual(status, 201)
        return preview

    def test_manual_workflow_does_not_enable_legacy_recovery(self):
        status, limits = self.request('GET', '/api/manual-import/sources')
        self.assertEqual(status, 200)
        self.assertEqual(limits['max_upload_bytes'], 25*1024*1024)
        self.assertNotIn('sources', limits)
        self.assertEqual(self.request('GET', '/api/workbook-sources')[0], 403)
        status, html = self.request('GET', '/manual-import')
        self.assertEqual(status, 200)
        self.assertIn(b'manual_import.js', html)

    def test_atm_uses_normal_upload_commit_retry_and_rollback_endpoints(self):
        from test_atm_upload import atm_cells
        from test_workbook_import import workbook_bytes
        source = self.upload(workbook_bytes(atm_cells(), sheet_name='SYNTHETIC'))
        status, preview = self.post('/api/manual-import/previews', {'source_id': source['source_id']})
        self.assertEqual(status, 201)
        self.assertEqual(preview['mode'], 'atm_sheet')
        self.assertEqual(self.web.session_manager.list_sessions(), [])
        url = '/api/manual-import/previews/' + preview['preview_id']
        status, reviewed = self.post(url+'/decisions', {'expected_version':preview['version'], 'automatic':True})
        self.assertEqual(status, 200)
        self.assertTrue(reviewed['can_commit'])
        body = {'preview_id':preview['preview_id'], 'expected_version':reviewed['version']}
        status, result = self.post('/api/manual-import/batches', body, **{'Idempotency-Key':'synthetic-atm-http'})
        self.assertEqual(status, 201)
        self.assertEqual(result['mode'], 'atm_sheet')
        self.assertEqual(len(self.web.session_manager.list_sessions()), 1)
        status, retry = self.post('/api/manual-import/batches', body, **{'Idempotency-Key':'synthetic-atm-http'})
        self.assertEqual(status, 200)
        self.assertTrue(retry['replayed'])
        batch_url = '/api/manual-import/batches/' + result['batch_id']
        self.assertEqual(self.request('GET', batch_url)[0], 200)
        status, rollback = self.post(batch_url+'/rollback-preview', {})
        self.assertEqual(status, 200)
        self.assertTrue(rollback['can_rollback'])
        status, undone = self.post(batch_url+'/rollback', {'rollback_token':rollback['rollback_token'], 'reason':'Synthetic ATM undo'},
                                  **{'Idempotency-Key':'synthetic-atm-http-undo'})
        self.assertEqual(status, 200)
        self.assertEqual(undone['state'], 'rolled_back')
        self.assertEqual(self.web.session_manager.list_sessions(), [])

    def test_full_manual_commit_retry_and_rollback(self):
        preview = self.preview()
        self.assertEqual(self.web.session_manager.list_sessions(), [])

        candidate, = preview['candidates']
        status, review = self.post('/api/manual-import/previews/'+preview['preview_id']+'/decisions', {
            'expected_version': preview['version'], 'confirm_manual_terms': True,
            'decisions': [{'candidate_id': candidate['candidate_id'], 'action': 'create', 'confirmed_order_rows': [2]}]})
        self.assertEqual(status, 200)
        self.assertTrue(review['can_commit'])
        body = {'preview_id': preview['preview_id'], 'expected_version': review['version']}
        status, batch = self.post('/api/manual-import/batches', body, **{'Idempotency-Key': 'SYNTHETIC-manual-http'})
        self.assertEqual(status, 201)
        status, repeated = self.post('/api/manual-import/batches', body, **{'Idempotency-Key': 'SYNTHETIC-manual-http'})
        self.assertEqual(status, 200)
        self.assertTrue(repeated['replayed'])
        self.assertEqual(len(self.web.session_manager.list_sessions()), 1)
        sid = batch['items'][0]['session_id']
        saved = self.web.session_manager.load_session(sid)
        quote = saved['approved_cps']['ANZ']['quotes'][0]
        self.assertEqual(quote['net_premium'], '7.123456789')
        self.assertEqual(quote['quoted_at'], '2030-10-02T00:03:00+08:00')
        self.assertTrue(quote['terms_confirmed'])
        status, rollback = self.post('/api/manual-import/batches/'+batch['batch_id']+'/rollback-preview', {})
        self.assertEqual(status, 200)
        self.assertTrue(rollback['can_rollback'])
        status, reversed_batch = self.post('/api/manual-import/batches/'+batch['batch_id']+'/rollback',
            {'rollback_token': rollback['rollback_token'], 'reason': 'Synthetic reversal'},
            **{'Idempotency-Key': 'SYNTHETIC-manual-rollback'})
        self.assertEqual(status, 200)
        self.assertEqual(reversed_batch['state'], 'rolled_back')
        self.assertEqual(self.web.session_manager.list_sessions(), [])

    def test_simple_import_prepares_server_defaults_without_confirming_order(self):
        preview = self.preview()
        self.assertEqual(preview['automatic_summary']['create'], 1)
        self.assertEqual(self.web.session_manager.list_sessions(), [])
        status, ready = self.post('/api/manual-import/previews/'+preview['preview_id']+'/decisions', {
            'expected_version': preview['version'], 'automatic': True, 'confirm_manual_terms': True})
        self.assertEqual(status, 200)
        self.assertTrue(ready['can_commit'])
        self.assertEqual(self.web.session_manager.list_sessions(), [])
        status, batch = self.post('/api/manual-import/batches', {
            'preview_id': ready['preview_id'], 'expected_version': ready['version']},
            **{'Idempotency-Key': 'SYNTHETIC-simple-http'})
        self.assertEqual(status, 201)
        self.assertEqual(batch['automatic_summary']['create'], 1)
        saved = self.web.session_manager.load_session(batch['items'][0]['session_id'])
        quote = saved['approved_cps']['ANZ']['quotes'][0]
        self.assertFalse(quote['terms_confirmed'])
        self.assertEqual(quote['quoted_at'], '2030-10-02T00:03:00+08:00')

    def test_viewer_cannot_read_or_write_manual_staging(self):
        with patch.dict('os.environ', {'RFQ_VIEWER_MODE': '1'}):
            self.assertEqual(self.request('GET', '/api/manual-import/sources')[0], 403)
            self.assertEqual(self.post('/api/manual-import/previews', {})[0], 403)

    def test_cross_origin_and_malformed_inputs_are_rejected(self):
        self.assertEqual(self.post('/api/manual-import/previews', {}, Origin='https://other.example')[0], 403)
        self.assertEqual(self.post('/api/manual-import/previews', {})[0], 400)
        self.assertEqual(self.request('POST', '/api/manual-import/sources', b'bad', {'Content-Type': 'text/plain'})[0], 400)
        self.assertEqual(self.post('/api/manual-import/sources/register-current', {})[0], 404)
        self.assertEqual(self.post('/api/manual-import/batches/'+'a'*32+'/export', {})[0], 404)

    def test_manual_namespace_cannot_commit_legacy_preview(self):
        from test_workbook_import import workbook_bytes
        source = self.service.upload(io.BytesIO(workbook_bytes()), 'SYNTHETIC-legacy.xlsx')
        legacy = self.service.create_preview(source['source_id'])
        pid = legacy['preview_id']
        self.assertEqual(self.request('GET', '/api/manual-import/previews/'+pid)[0], 404)
        self.assertEqual(self.post('/api/manual-import/previews/'+pid+'/decisions', {'expected_version': 1})[0], 404)
        self.assertEqual(self.post('/api/manual-import/batches', {'preview_id': pid, 'expected_version': 1},
                                   **{'Idempotency-Key': 'SYNTHETIC-forbidden'})[0], 404)


if __name__ == '__main__':
    unittest.main()
