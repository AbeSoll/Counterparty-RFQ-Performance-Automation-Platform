import unittest
import zipfile
import xml.etree.ElementTree as ET
import re
import tempfile
from pathlib import Path

from excel_writer import RFQExcelWriter


class TestExcelExport(unittest.TestCase):
    def test_clock_only_responses_use_the_shared_rollover_policy(self):
        from decimal import Decimal
        from workbook_values import excel_time

        sent = excel_time('12:00:00', '2026-10-01', arrival=True)
        early = Decimal(excel_time('11:59:00', '2026-10-01', arrival=True, sent=sent))
        self.assertLess(early, Decimal(sent))
        sent = excel_time('2026-10-02T23:59:00+08:00', '2026-10-01', arrival=True)
        overnight = Decimal(excel_time('00:01:00', '2026-10-01', arrival=True, sent=sent))
        self.assertGreater(overnight, Decimal('2'))

    def test_explicit_missing_atm_quote_time_stays_empty(self):
        from excel_writer import DEFAULT_STRUCTURE_BLOCKS, CANONICAL_15_CPS, CP_ROW_OFFSETS
        from tests.flexible_rfq_helpers import legacy_example
        from workbook_values import session_inputs

        session, responses = legacy_example()
        responses['ANZ']['quotes'][0]['quoted_at'] = None
        cells = session_inputs(session, responses, DEFAULT_STRUCTURE_BLOCKS, CANONICAL_15_CPS, CP_ROW_OFFSETS)
        self.assertIsNone(cells['R17'][1])

    def test_same_day_rfqs_use_approved_sheet_names(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            output_path = Path(tmp_dir) / "same_day.xlsx"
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
            RFQExcelWriter().export_monthly_master("2099-12", sessions, output_path)
            with zipfile.ZipFile(output_path) as workbook:
                workbook_xml = workbook.read("xl/workbook.xml").decode("utf-8")
            self.assertIn('name="30_Dec_99_RFQ1"', workbook_xml)
            self.assertIn('name="30_Dec_99_RFQ2"', workbook_xml)

    def test_new_session_sheet_preserves_template_namespaces(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            output_path = Path(tmp_dir) / "rfq_export.xlsx"
            session = {
                "session_id": "20991231-01",
                "date": "2099-12-31",
                "exercise_sequence": 1,
                "rfq_t": "16:40:21",
                "tenors": ["Jan27", "Feb27", "Mar27", "Q127"],
                "bands": ["-5", "-10"],
                "bbg_benchmarks": {},
            }

            RFQExcelWriter().export_session(session, {}, output_path)

            with zipfile.ZipFile(output_path) as workbook:
                sheet_names = [name for name in workbook.namelist() if name.startswith("xl/worksheets/sheet")]
                sheet_xml_name = max(
                    sheet_names,
                    key=lambda name: int(re.search(r"/sheet(\d+)\.xml$", name).group(1)),
                )
                sheet_xml = workbook.read(sheet_xml_name)

            root = ET.fromstring(sheet_xml)
            root_text = sheet_xml.decode("utf-8", errors="strict")

            self.assertTrue(root.tag.endswith("worksheet"))
            self.assertNotIn("ns0:", root_text)

    def test_exported_day_sheet_is_valid_excel_workbook(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            output_path = Path(tmp_dir) / "rfq_day_export.xlsx"
            session = {
                "session_id": "20260818-01",
                "date": "2026-08-18",
                "exercise_sequence": 1,
                "rfq_t": "16:40:21",
                "bbg_benchmarks": {
                    "Jan27|-5": {"atm_strike": 80.63, "lower_strike": 75.63, "premium": 2.71, "swap_ref": 80.63, "timestamp": "16:34:59"},
                    "Jan27|-10": {"atm_strike": 80.63, "lower_strike": 70.63, "premium": 4.75, "swap_ref": 80.63, "timestamp": "16:34:59"},
                },
            }
            approved = {
                "CITI": {
                    "cp_name": "CITI",
                    "rfq_a": "2026-08-18T16:54:31",
                    "quotes": [
                        {"tenor": "Jan27", "band": "-5", "premium": 2.71, "swap_ref": 80.63},
                        {"tenor": "Jan27", "band": "-10", "premium": 4.75, "swap_ref": 80.63},
                    ],
                }
            }

            RFQExcelWriter().export_session(session, approved, output_path)

            with zipfile.ZipFile(output_path) as z:
                wb_xml = z.read("xl/workbook.xml").decode("utf-8")
                self.assertIn('name="18_Aug_26_RFQ1"', wb_xml)
                self.assertNotIn("ns0:", wb_xml)


if __name__ == "__main__":
    unittest.main()
