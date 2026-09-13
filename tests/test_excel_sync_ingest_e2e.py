"""
tests/test_excel_sync_ingest_e2e.py — Comprehensive End-to-End Test for Excel Sync & Ingestion
"""
import unittest
import shutil
import tempfile
from pathlib import Path
from excel_writer import RFQExcelWriter, find_template_workbook
from excel_reader import RFQExcelReader
from session_manager import SessionManager
from import_helpers import reviewed_import


class TestExcelSyncIngestE2E(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.mkdtemp()
        self.db_path = Path(self.temp_dir) / "test_rfq.db"
        self.session_manager = SessionManager(self.db_path)

        # Copy canonical template to temp path
        self.template_src = find_template_workbook()
        self.test_master_xlsx = Path(self.temp_dir) / "FY2027 PCHP CP P&R Analysis.xlsx"
        shutil.copy(self.template_src, self.test_master_xlsx)

    def tearDown(self):
        shutil.rmtree(self.temp_dir, ignore_errors=True)

    def test_template_workbook_exists_and_resolves(self):
        """Verify the master template workbook exists in templates/ directory."""
        template_path = find_template_workbook()
        self.assertTrue(template_path.exists(), f"Template not found: {template_path}")
        self.assertIn("templates", str(template_path).lower())

    def test_ingest_all_dated_sheets_and_sync_roundtrip(self):
        """Test full cycle: Ingest master Excel -> modify session -> Sync back to Master -> Ingest again."""
        reader = RFQExcelReader(self.test_master_xlsx, self.session_manager)
        ingest_results = reviewed_import(self.session_manager, self.test_master_xlsx, 'roundtrip-first')['items']

        self.assertGreater(len(ingest_results), 0, "Should ingest at least 1 dated sheet from template")
        sheet_names = [p["session"]["source_sheet_name"] for p in self.session_manager.get_monthly_sessions("2026-08").values()]
        self.assertIn("11 Aug 26", sheet_names)

        # Verify ingested session in database
        aug11_session = self.session_manager.get_session_by_date("2026-08-11")
        self.assertIsNotNone(aug11_session)
        self.assertGreater(len(aug11_session["approved_cps"]), 0)

        # Sync month back to master Excel using writer
        writer = RFQExcelWriter(self.test_master_xlsx)
        monthly_sessions = self.session_manager.get_monthly_sessions("2026-08")
        insight_scores = self.session_manager.get_month_insight_scores(monthly_sessions)

        sync_result = writer.sync_month_to_master(
            "2026-08",
            monthly_sessions,
            master_path=self.test_master_xlsx,
            insight_scores=insight_scores,
        )

        self.assertTrue(sync_result.get("success"), f"Sync failed: {sync_result}")
        self.assertFalse(sync_result.get("locked"))

        # Re-ingest the synced master Excel to verify roundtrip fidelity
        reingest_reader = RFQExcelReader(self.test_master_xlsx, self.session_manager)
        reingest_results = reviewed_import(self.session_manager, self.test_master_xlsx, 'roundtrip-second')['items']

        self.assertEqual(len(reingest_results), len(ingest_results))
        for r in reingest_results:
            self.assertIn(r["action"], ("revision", "no_change", "skip"))


if __name__ == "__main__":
    unittest.main()
