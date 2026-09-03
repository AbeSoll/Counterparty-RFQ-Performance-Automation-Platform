"""Excel ingestion regression tests for deterministic exercise identity."""

import shutil
import tempfile
import unittest
from pathlib import Path

from excel_reader import RFQExcelReader
from excel_writer import RFQExcelWriter
from session_manager import SessionManager


class TestExcelReader(unittest.TestCase):
    def test_same_date_rfq_sheets_ingest_as_separate_sessions(self):
        workbook_path = self.temp_dir / "same-date.xlsx"
        sessions = {
            "20991230-01": {
                "session": {"session_id": "20991230-01", "date": "2099-12-30", "exercise_sequence": 1},
                "approved_cps": {},
            },
            "20991230-02": {
                "session": {"session_id": "20991230-02", "date": "2099-12-30", "exercise_sequence": 2},
                "approved_cps": {},
            },
        }
        RFQExcelWriter().export_monthly_master("2099-12", sessions, workbook_path)
        manager = SessionManager(storage_dir=self.temp_dir / "same-date-sessions", write_json_backup=False)

        imported = RFQExcelReader(workbook_path, manager).ingest_all_dated_sheets()

        expected_ids = {"20991230-01", "20991230-02"}
        self.assertEqual(
            {row["session_id"] for row in imported if row["date"] == "2099-12-30"},
            expected_ids,
        )
        self.assertEqual(
            {row["session_id"] for row in manager.list_sessions() if row["date"] == "2099-12-30"},
            expected_ids,
        )

    def setUp(self):
        self.temp_dir = Path(tempfile.mkdtemp())

    def tearDown(self):
        shutil.rmtree(self.temp_dir, ignore_errors=True)

    def test_repeated_ingest_updates_in_place_and_restores_soft_deleted_rows(self):
        workbook_path = self.temp_dir / "exercises.xlsx"
        sessions = {
            "20991229-01": {
                "session": {
                    "session_id": "20991229-01",
                    "date": "2099-12-29",
                    "exercise_sequence": 1,
                    "rfq_t": "10:00:00",
                    "bbg_benchmarks": {
                        "Jan27|-5": {"premium": 2.5, "dealer": "AE"}
                    },
                },
                "approved_cps": {},
            },
        }
        RFQExcelWriter().export_monthly_master("2099-12", sessions, workbook_path)

        manager = SessionManager(
            storage_dir=self.temp_dir / "sessions",
            write_json_backup=False,
        )
        reader = RFQExcelReader(workbook_path, manager)
        first_import = reader.ingest_all_dated_sheets()
        imported_ids = {row["session_id"] for row in first_import}
        first_count = len(manager.list_sessions())

        self.assertIn("20991229-01", imported_ids)
        self.assertTrue(all(row["action"] == "created" for row in first_import))

        second_import = reader.ingest_all_dated_sheets()
        self.assertEqual(len(manager.list_sessions()), first_count)
        self.assertEqual(
            {row["session_id"] for row in second_import},
            imported_ids,
        )
        self.assertTrue(all(row["action"] == "updated" for row in second_import))

        first = manager.load_session("20991229-01")
        self.assertEqual(first["session"]["source_sheet_name"], "29_Dec_99_RFQ1")
        self.assertNotIn("dealer_by_structure", first["session"])
        self.assertNotIn("dealer", first["session"]["bbg_benchmarks"]["Jan27|-5"])

        self.assertTrue(manager.delete_session("20991229-01"))
        restored = reader.ingest_all_dated_sheets()
        restored_row = next(row for row in restored if row["session_id"] == "20991229-01")
        self.assertEqual(restored_row["action"], "restored")
        self.assertEqual(len(manager.list_sessions()), first_count)


if __name__ == "__main__":
    unittest.main()
