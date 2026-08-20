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

from excel_writer import export_monthly_to_excel
from analytics_engine import calculate_monthly_summary
from session_manager import SessionManager


class TestMonthlyExcelExport(unittest.TestCase):

    def setUp(self):
        self.sm = SessionManager()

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
                live_summary_xml = z.read("xl/worksheets/sheet4.xml").decode("utf-8")
                self.assertNotIn("#REF!", live_summary_xml)
                self.assertNotIn("<f", live_summary_xml)
                self.assertIn("Live Cross-Counterparty Comparison", live_summary_xml)
                self.assertIn("TOTSA", live_summary_xml)
                all_xml = "".join(
                    z.read(name).decode("utf-8", errors="ignore")
                    for name in z.namelist()
                    if name.endswith(".xml")
                )
                self.assertNotIn("#REF!", all_xml)

                root = ET.fromstring(live_summary_xml)
                cells = {
                    cell.get("r"): cell
                    for cell in root.iter()
                    if cell.tag.endswith("c")
                }

                def value(ref):
                    cell = cells[ref]
                    inline = "".join(
                        node.text or "" for node in cell.iter() if node.tag.endswith("t")
                    )
                    if inline:
                        return inline
                    return next(
                        (node.text for node in cell if node.tag.endswith("v")), None
                    )

                expected = calculate_monthly_summary("2026-08", aug_sessions)
                first = expected["rankings"][0]
                self.assertEqual(value("B20"), first["cp_name"])
                self.assertAlmostEqual(float(value("D20")), first["avg_delta_bbg"], places=4)
        finally:
            if tmp_path.exists():
                tmp_path.unlink()


if __name__ == "__main__":
    unittest.main()
