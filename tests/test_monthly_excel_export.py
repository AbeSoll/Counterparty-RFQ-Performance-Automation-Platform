"""
tests/test_monthly_excel_export.py — Unit test for Monthly Master Excel generation
"""
import tempfile
import unittest
import zipfile
import xml.etree.ElementTree as ET
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from excel_writer import RFQExcelWriter, export_monthly_to_excel
from session_manager import SessionManager


class TestMonthlyExcelExport(unittest.TestCase):

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.sm = SessionManager(storage_dir=Path(self.temp.name), write_json_backup=False)
        for date in ("2026-08-06", "2026-08-11"):
            session = {
                "session_id": date.replace("-", "") + "-01",
                "date": date,
                "exercise_sequence": 1,
                "rfq_t": "16:40:00",
                "tenors": ["Jan27"],
                "bands": ["-5"],
                "bbg_benchmarks": {
                    "Jan27|-5": {
                        "premium": "2.60", "swap_ref": "80", "atm_strike": "80",
                        "lower_strike": "75", "timestamp": "16:39:00",
                    },
                },
            }
            approved = {
                "ANZ": {
                    "cp_name": "ANZ",
                    "rfq_a": date + "T16:42:00+08:00",
                    "quotes": [{"tenor": "Jan27", "band": "-5", "premium": "2.50", "swap_ref": "80",
                                "atm_strike": "80", "lower_strike": "75", "strike_source": "quoted"}],
                },
            }
            self.sm.save_session(session, approved)

    def test_export_monthly_master(self):
        aug_sessions = self.sm.get_monthly_sessions("2026-08")
        self.assertEqual(len(aug_sessions), 2)

        tmp_path = Path(self.temp.name) / "monthly_export.xlsx"
        out_file = export_monthly_to_excel("2026-08", aug_sessions, output_path=tmp_path)
        self.assertTrue(out_file.exists())

        with zipfile.ZipFile(out_file, "r") as z:
            self.assertIsNone(z.testzip())
            wb_xml = z.read("xl/workbook.xml").decode("utf-8")
            sheet_names = [s.attrib["name"] for s in ET.fromstring(wb_xml).iter() if s.tag.endswith("}sheet")]
            self.assertIn("6_Aug_26_RFQ1", sheet_names)
            self.assertIn("11_Aug_26_RFQ1", sheet_names)
            self.assertIn("RFQ_Report_Data", sheet_names)
            self.assertIn('fullCalcOnLoad="1"', wb_xml)

            # Keep original presentation layout; only owned snapshot values change.
            writer = RFQExcelWriter()
            with zipfile.ZipFile(writer.template_path, "r") as z_tpl:
                orig_live_summary = z_tpl.read("xl/worksheets/sheet4.xml")

            live_summary_xml = z.read("xl/worksheets/sheet4.xml")
            original = ET.fromstring(orig_live_summary)
            live = ET.fromstring(live_summary_xml)
            for tag in ('sheetPr', 'sheetViews', 'sheetFormatPr', 'cols', 'mergeCells',
                        'conditionalFormatting', 'pageMargins', 'pageSetup'):
                expected = [ET.tostring(n) for n in original if n.tag.endswith('}'+tag)]
                actual = [ET.tostring(n) for n in live if n.tag.endswith('}'+tag)]
                self.assertEqual(actual, expected, tag)
            cells = {c.get('r'): c for c in live.findall('.//{*}c')}
            self.assertAlmostEqual(float(cells['C14'].find('{*}v').text), -0.1)
            self.assertEqual(float(cells['C17'].find('{*}v').text), 2)


if __name__ == "__main__":
    unittest.main()
