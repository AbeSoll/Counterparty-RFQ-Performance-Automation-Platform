"""
tests/test_monthly_excel_export.py — Unit test for Monthly Master Excel generation
"""
import tempfile
import unittest
import zipfile
import xml.etree.ElementTree as ET
from pathlib import Path
import sys
import json

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from excel_writer import export_monthly_to_excel
from analytics_engine import calculate_monthly_summary
from session_manager import SessionManager


class TestMonthlyExcelExport(unittest.TestCase):

    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.sm = SessionManager(storage_dir=Path(self.temp.name),write_json_backup=False)
        for path in (Path(__file__).resolve().parent.parent/'data'/'sessions').glob('*.json'):
            payload=json.loads(path.read_text(encoding='utf-8'))
            session=payload.get('session',{})
            if session.get('date') in ('2026-08-06','2026-08-11') and not self.sm.get_session_by_date(session['date']):
                self.sm.save_session(session,payload.get('approved_cps',{}))

    def test_export_monthly_master(self):
        aug_sessions = self.sm.get_monthly_sessions("2026-08")
        self.assertGreaterEqual(len(aug_sessions), 2)

        with tempfile.NamedTemporaryFile(suffix=".xlsx", delete=False) as tmp:
            tmp_path = Path(tmp.name)

        try:
            out_file = export_monthly_to_excel("2026-08", aug_sessions, output_path=tmp_path)
            self.assertTrue(out_file.exists())
            self.assertGreater(out_file.stat().st_size, 10000)

            # Inspect generated zip archive
            with zipfile.ZipFile(out_file, "r") as z:
                wb_xml = z.read("xl/workbook.xml").decode("utf-8")
                # Ensure dated sheets exist in workbook
                self.assertIn("6_Aug_26", wb_xml)
                self.assertIn("11_Aug_26", wb_xml)
                self.assertIn('fullCalcOnLoad="1"', wb_xml)
                
                # Live_Summary must be preserved identically from template
                from excel_writer import RFQExcelWriter
                writer = RFQExcelWriter()
                with zipfile.ZipFile(writer.template_path, "r") as z_tpl:
                    orig_live_summary = z_tpl.read("xl/worksheets/sheet4.xml")
                
                live_summary_xml = z.read("xl/worksheets/sheet4.xml")
                self.assertEqual(orig_live_summary, live_summary_xml)
        finally:
            if tmp_path.exists():
                tmp_path.unlink()


if __name__ == "__main__":
    unittest.main()
