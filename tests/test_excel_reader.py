"""Excel ingestion regression tests for AM/PM session identity."""

import shutil
import tempfile
import unittest
from pathlib import Path

from excel_reader import RFQExcelReader
from excel_writer import RFQExcelWriter
from session_manager import SessionManager


class TestExcelReader(unittest.TestCase):
    def setUp(self):
        self.temp_dir = Path(tempfile.mkdtemp())

    def tearDown(self):
        shutil.rmtree(self.temp_dir, ignore_errors=True)

    def test_ingest_preserves_both_am_and_pm_sessions(self):
        workbook_path = self.temp_dir / "am_pm.xlsx"
        sessions = {
            "20991229-AM": {
                "session": {
                    "session_id": "20991229-AM",
                    "date": "2099-12-29",
                    "session_type": "AM",
                    "rfq_t": "10:00:00",
                },
                "approved_cps": {},
            },
            "20991229-PM": {
                "session": {
                    "session_id": "20991229-PM",
                    "date": "2099-12-29",
                    "session_type": "PM",
                    "rfq_t": "16:00:00",
                },
                "approved_cps": {},
            },
        }
        RFQExcelWriter().export_monthly_master("2099-12", sessions, workbook_path)

        manager = SessionManager(
            storage_dir=self.temp_dir / "sessions",
            write_json_backup=False,
        )
        imported = RFQExcelReader(workbook_path, manager).ingest_all_dated_sheets()
        imported_ids = {row["session_id"] for row in imported}

        self.assertIn("20991229-AM", imported_ids)
        self.assertIn("20991229-PM", imported_ids)
        self.assertIsNotNone(manager.load_session("20991229-AM"))
        self.assertIsNotNone(manager.load_session("20991229-PM"))


if __name__ == "__main__":
    unittest.main()
