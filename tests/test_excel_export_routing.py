"""Regression coverage for flexible and legacy Excel routes in a mixed month."""
import http.client
import io
import json
import sys
import tempfile
import threading
import unittest
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

import openpyxl

sys.path.insert(0, str(Path(__file__).parent))
from flexible_rfq_helpers import flexible_example, legacy_example
from cp_parser.models import SessionConfig
from rfq_platform.application.flexible_excel import (
    CANONICAL_15_CPS,
    export_flexible_session_to_excel,
    flexible_sheet_name,
)
from rfq_platform.application.structure_composer import StructureWorkflowPending
from session_manager import SessionManager
import web_app


class TestExcelExportRouting(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        root = Path(self.temp.name)
        self.manager = SessionManager(storage_dir=root / "sessions", db_path=root / "rfq.db", write_json_backup=False)
        self.flexible, self.flex_approved = flexible_example()
        self.flexible.update(session_id="20260923-01", date="2026-09-23", exercise_sequence=1)
        self.flexible_next = dict(self.flexible, session_id="20260924-01", date="2026-09-24")
        self.legacy, self.legacy_approved = legacy_example()
        self.legacy.update(session_id="20260922-01", date="2026-09-22", exercise_sequence=1)
        self.manager.save_session(self.flexible, self.flex_approved)
        self.manager.save_session(self.flexible_next, self.flex_approved)
        self.manager.save_session(self.legacy, self.legacy_approved)

        self.originals = (web_app.session_manager, web_app.current_session, web_app.approved_cps)
        web_app.session_manager = self.manager
        web_app.current_session = SessionConfig.from_dict(self.flexible)
        web_app.approved_cps = self.flex_approved
        self.addCleanup(self._restore_globals)

        self.flex_path = root / "flexible.xlsx"
        self.legacy_path = root / "legacy.xlsx"
        book = openpyxl.Workbook()
        book.save(self.legacy_path)
        book.close()
        self.monthly_calls = []
        self.exported_insights = []

        def flexible_export(session, approved, **kwargs):
            self.exported_insights.append(kwargs.get('insight_scores'))
            return export_flexible_session_to_excel(session, approved, output_path=self.flex_path, **kwargs)

        def monthly_export(month, sessions, **kwargs):
            self.monthly_calls.append((month, set(sessions)))
            return self.legacy_path

        flex_patch = patch("rfq_platform.application.flexible_excel.export_flexible_session_to_excel", side_effect=flexible_export)
        monthly_patch = patch("web_app.export_monthly_to_excel", side_effect=monthly_export)
        flex_patch.start()
        monthly_patch.start()
        self.addCleanup(flex_patch.stop)
        self.addCleanup(monthly_patch.stop)

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), web_app.DashboardHandler)
        self.thread = threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True)
        self.thread.start()
        self.addCleanup(self._stop_server)

    def _restore_globals(self):
        web_app.session_manager, web_app.current_session, web_app.approved_cps = self.originals

    def _stop_server(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(3)

    def request(self, path):
        conn = http.client.HTTPConnection("127.0.0.1", self.server.server_port, timeout=30)
        conn.request("GET", path)
        response = conn.getresponse()
        result = (response.status, dict(response.getheaders()), response.read())
        conn.close()
        return result

    def test_monthly_scope_can_be_read_without_disabling_default_guard(self):
        with self.assertRaises(StructureWorkflowPending):
            self.manager.get_monthly_sessions("2026-09")
        self.assertEqual(set(self.manager.get_monthly_sessions("2026-09", strict=False)),
                         {self.legacy["session_id"], self.flexible["session_id"], self.flexible_next["session_id"]})

    def test_export_routes_forward_saved_insights(self):
        ratings = {'ANZ': 4, 'BNP': 2}
        self.manager.save_insight_scores(self.flexible['session_id'], ratings)
        expected = self.manager.load_session(self.flexible['session_id'])['insight_ratings']
        for path in (
            f'/api/export-excel?session_id={self.flexible["session_id"]}',
            f'/api/export-monthly-excel?month=2026-09&session_ids={self.flexible["session_id"]}',
        ):
            status, _, _ = self.request(path)
            self.assertEqual(status, 200)
            self.assertEqual(self.exported_insights[-1], expected)
        self.manager.save_insight_scores(self.legacy['session_id'], ratings)
        expected = self.manager.load_session(self.legacy['session_id'])['insight_ratings']
        with patch('web_app.export_session_to_excel', return_value=self.legacy_path) as exporter:
            status, _, _ = self.request(f'/api/export-excel?session_id={self.legacy["session_id"]}')
            self.assertEqual(status, 200)
            self.assertEqual(exporter.call_args.kwargs['insight_scores'], expected)

    def test_flexible_session_downloads_valid_15_cp_workbook(self):
        for session in (self.flexible, self.flexible_next):
            for path in (
                f'/api/export-excel?session_id={session["session_id"]}',
                f'/api/export-monthly-excel?month=2026-09&session_ids={session["session_id"]}',
            ):
                status, headers, body = self.request(path)
                self.assertEqual(status, 200, body[:500])
                self.assertIn('.xlsx', headers['Content-Disposition'])
                workbook = openpyxl.load_workbook(io.BytesIO(body), data_only=False)
                sheet = workbook[flexible_sheet_name(session)]
                self.assertEqual([sheet.cell(3, col).value for col in range(4, 19)], CANONICAL_15_CPS)
                self.assertTrue(str(sheet.cell(5, 4).value).startswith('=IFERROR('))
                workbook.close()
        self.assertEqual(self.monthly_calls, [])

    def test_legacy_monthly_export_ignores_other_flexible_sessions(self):
        for suffix, excluded in (
            (f'&session_ids={self.legacy["session_id"]}', '0'),
            ('', '2'),
        ):
            status, headers, body = self.request('/api/export-monthly-excel?month=2026-09' + suffix)
            self.assertEqual(status, 200, body[:500])
            self.assertEqual(headers['X-RFQ-Excluded-Flexible-Sessions'], excluded)
            self.assertTrue(body.startswith(b'PK'))
            self.assertEqual(self.monthly_calls[-1], ('2026-09', {self.legacy['session_id']}))

    def test_mixed_selection_returns_clear_conflict_not_server_error(self):
        ids = f'{self.legacy["session_id"]},{self.flexible["session_id"]}'
        status, _, body = self.request(f'/api/export-monthly-excel?month=2026-09&session_ids={ids}')
        self.assertEqual(status, 409)
        self.assertIn('one session at a time', json.loads(body)['error'])
        self.assertEqual(self.monthly_calls, [])

    def test_real_single_and_monthly_routes_never_add_unselected_history(self):
        from excel_writer import export_monthly_to_excel,rfq_sheet_name
        from scripts.repaired_template_policy import specification
        with patch.dict('os.environ',{'RFQ_EXPORT_TEMPLATE':'','RFQ_FLEXIBLE_EXPORT_TEMPLATE':''}):
            for session in (self.legacy,self.flexible,self.flexible_next):
                flexible=session.get('structure_schema_version')==2
                selected=flexible_sheet_name(session) if flexible else rfq_sheet_name(session)
                allowed=set(specification(flexible))|{selected}
                if not flexible:allowed.add('Sep_26')
                for path in (
                    f'/api/export-excel?session_id={session["session_id"]}',
                    f'/api/export-monthly-excel?month=2026-09&session_ids={session["session_id"]}',
                ):
                    with self.subTest(flexible=flexible,path=path),patch('web_app.export_monthly_to_excel',side_effect=export_monthly_to_excel):
                        status,_,body=self.request(path)
                        self.assertEqual(status,200)
                        book=openpyxl.load_workbook(io.BytesIO(body),data_only=False)
                        try:
                            self.assertEqual(set(book.sheetnames),allowed)
                            self.assertEqual(book['RFQ_Report_Data']['B7'].value,session['session_id'])
                            self.assertEqual(book['RFQ_Report_Data']['B5'].value,1)
                        finally:book.close()
