"""Excel ingestion regression tests for deterministic exercise identity."""

import shutil
import tempfile
import unittest
import zipfile
from pathlib import Path

from excel_reader import PROTECTED_WORKBOOK_ERROR, RFQExcelReader, WorkbookValidationError
from excel_writer import RFQExcelWriter
from session_manager import SessionManager


class TestExcelReader(unittest.TestCase):
    def test_direct_ingest_is_retired_without_creating_sessions(self):
        manager = SessionManager(storage_dir=self.temp_dir / 'same-date-sessions', write_json_backup=False)
        with self.assertRaisesRegex(WorkbookValidationError, 'staged import'):
            RFQExcelReader(self.temp_dir / 'unknown.xlsx', manager).ingest_all_dated_sheets()
        self.assertEqual(manager.list_sessions(), [])
    def setUp(self):
        self.temp_dir = Path(tempfile.mkdtemp())

    def tearDown(self):
        shutil.rmtree(self.temp_dir, ignore_errors=True)

    def test_retired_ingest_cannot_restore_deleted_rfqs(self):
        manager = SessionManager(storage_dir=self.temp_dir / 'sessions', write_json_backup=False)
        manager.save_session({'session_id':'20991229-01','date':'2099-12-29','exercise_sequence':1}, {})
        manager.delete_session('20991229-01')
        for _ in range(2):
            with self.assertRaises(WorkbookValidationError):
                RFQExcelReader(self.temp_dir / 'old.xlsx', manager).ingest_all_dated_sheets()
        self.assertIsNone(manager.load_session('20991229-01'))
    def test_prevalidation_accepts_ooxml_zip_package(self):
        workbook_path = self.temp_dir / "valid.xlsx"
        with zipfile.ZipFile(workbook_path, "w") as workbook_zip:
            workbook_zip.writestr("[Content_Types].xml", "<Types/>")
            workbook_zip.writestr("xl/workbook.xml", "<workbook/>")
            workbook_zip.writestr("xl/_rels/workbook.xml.rels", "<Relationships/>")

        RFQExcelReader(workbook_path)._validate_ooxml_workbook()

    def test_prevalidation_rejects_mip_protected_workbook_with_clear_error(self):
        workbook_path = self.temp_dir / "protected.xlsx"
        workbook_path.write_bytes(
            bytes.fromhex("D0 CF 11 E0 A1 B1 1A E1")
            + "EncryptedPackage".encode("utf-16le")
            + "DRMEncryptedDataSpace".encode("utf-16le")
            + "LabelInfo".encode("utf-16le")
        )

        reader = RFQExcelReader(workbook_path)
        with self.assertLogs("excel_reader", level="ERROR") as captured:
            with self.assertRaisesRegex(WorkbookValidationError, PROTECTED_WORKBOOK_ERROR):
                reader._validate_ooxml_workbook()

        log_output = "\n".join(captured.output)
        self.assertIn(str(workbook_path.resolve()), log_output)
        self.assertIn("signature=D0 CF 11 E0 A1 B1 1A E1", log_output)
        self.assertIn("detected_type=Microsoft MIP/IRM-protected Office document", log_output)
        self.assertNotIn("File is not a zip file", log_output)


if __name__ == "__main__":
    unittest.main()
