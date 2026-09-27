"""Phase 6: Multi-Structure Master Excel Export tests."""
import os
import sys
import tempfile
from pathlib import Path
import unittest

if str(Path(__file__).parent) not in sys.path:
    sys.path.insert(0, str(Path(__file__).parent))

import openpyxl

from flexible_rfq_helpers import flexible_example
from rfq_platform.application.flexible_excel import (
    CANONICAL_15_CPS,
    export_flexible_session_to_excel,
    find_flexible_template,
    flexible_sheet_name,
    populate_flexible_sheet,
)


class TestFlexibleExcelExport(unittest.TestCase):
    def setUp(self):
        self.session, self.responses = flexible_example()
        self.session["session_id"] = "20260923-01"
        self.session["date"] = "2026-09-23"
        self.session["exercise_sequence"] = 1
        self.session["structure_schema_version"] = 2

        sids = [s["structure_id"] for s in self.session["requested_structures"]]
        self.session["benchmarks"] = [
            {
                "structure_id": sids[0],
                "net_premium": "1.70",
                "swap_ref": "87.204",
                "valuation_at": "2026-09-23T16:52:00+08:00",
            },
            {
                "structure_id": sids[1],
                "net_premium": "2.076",
                "swap_ref": "85.194",
                "valuation_at": "2026-09-23T16:52:00+08:00",
            }
        ]

        self.approved_cps = {
            "ANZ": {
                "cp_name": "ANZ",
                "first_quoted_at": "2026-09-23T18:19:29+08:00",
                "quotes": [
                    {
                        "structure_id": sids[0],
                        "net_premium": "1.83",
                        "swap_ref": "86.80",
                        "quoted_at": "2026-09-23T18:19:29+08:00",
                    }
                ]
            },
            "CITI": {
                "cp_name": "CITI",
                "first_quoted_at": "2026-09-23T17:01:07+08:00",
                "quotes": [
                    {
                        "structure_id": sids[0],
                        "net_premium": "1.79",
                        "swap_ref": "87.16",
                        "quoted_at": "2026-09-23T17:01:07+08:00",
                    },
                    {
                        "structure_id": sids[1],
                        "net_premium": "2.10",
                        "swap_ref": "85.20",
                        "quoted_at": "2026-09-23T17:01:07+08:00",
                    }
                ]
            },
            "MLI": {
                "cp_name": "MLI",
                "first_quoted_at": "2026-09-23T17:34:54+08:00",
                "quotes": [
                    {
                        "structure_id": sids[0],
                        "calculated_net": "1.76",
                        "buy_leg_premium": "2.74",
                        "sell_leg_premium": "0.98",
                        "swap_ref": "87.10",
                        "quoted_at": "2026-09-23T17:34:54+08:00",
                    }
                ]
            }
        }

    def test_flexible_sheet_name_formatting(self):
        name1 = flexible_sheet_name({"date": "2026-09-23", "exercise_sequence": 1})
        self.assertEqual(name1, "23 Sep 26")

        name2 = flexible_sheet_name({"date": "2026-09-23", "exercise_sequence": 2})
        self.assertEqual(name2, "23 Sep 26 RFQ2")

    def test_find_flexible_template(self):
        tmpl = find_flexible_template()
        self.assertTrue(tmpl.exists())
        self.assertTrue(tmpl.name.endswith(".xlsx"))

    def test_export_flexible_session_to_excel_roundtrip(self):
        with tempfile.NamedTemporaryFile(suffix=".xlsx", delete=False) as tf:
            out_file = Path(tf.name)

        try:
            generated = export_flexible_session_to_excel(
                self.session,
                self.approved_cps,
                output_path=out_file,
            )
            self.assertEqual(generated, out_file)
            self.assertTrue(out_file.exists())
            self.assertGreater(out_file.stat().st_size, 50000)

            # Load generated workbook and verify sheet structure
            wb = openpyxl.load_workbook(out_file, data_only=False)
            sheet_name = flexible_sheet_name(self.session)
            self.assertIn(sheet_name, wb.sheetnames)
            ws = wb[sheet_name]

            # Top Summary Table: Row 3 CP headers
            for idx, cp in enumerate(CANONICAL_15_CPS):
                c_idx = 4 + idx
                self.assertEqual(ws.cell(3, c_idx).value, cp)
                # Formula check for Against Best
                col_letter = openpyxl.utils.get_column_letter(c_idx)
                expected_f5 = f'=IFERROR(AVERAGEIF($L$17:$L$256,{col_letter}3,$T$17:$T$256),"")'
                self.assertEqual(ws.cell(5, c_idx).value, expected_f5)

            # Block 1 (Row 17): Structure 0
            self.assertEqual(ws.cell(17, 1).value, 1)  # Clip
            self.assertEqual(ws.cell(17, 2).value, "AM")
            self.assertEqual(ws.cell(17, 5).value, "Q1-31")
            self.assertEqual(ws.cell(17, 8).value, "80/70")
            self.assertEqual(ws.cell(17, 9).value, 1.70)  # BBG Prem
            self.assertEqual(ws.cell(17, 10).value, 87.204)  # BBG Swap

            # Row 17: ANZ in Col L
            self.assertEqual(ws.cell(17, 12).value, "ANZ")
            self.assertEqual(ws.cell(17, 14).value, 1.83)  # Prem.Fin
            self.assertEqual(ws.cell(17, 15).value, 86.80)  # Swap
            self.assertEqual(ws.cell(17, 19).value, '=IF(OR(N17="",I$17=""),"",N17-I$17)')
            self.assertEqual(ws.cell(17, 20).value, '=IF(N17="","",N17-MIN(N$17:N$31))')

            # Row 19: CITI
            self.assertEqual(ws.cell(19, 12).value, "CITI")
            self.assertEqual(ws.cell(19, 14).value, 1.79)
            self.assertEqual(ws.cell(19, 15).value, 87.16)

            # Row 23: MLIL (mapped from MLI alias)
            self.assertEqual(ws.cell(23, 12).value, "MLIL")
            self.assertEqual(ws.cell(23, 14).value, 1.76)  # calculated_net used

            # Row 18: BNP unquoted in this test -> N18 is None
            self.assertIsNone(ws.cell(18, 14).value)

        finally:
            if out_file.exists():
                try:
                    out_file.unlink()
                except Exception:
                    pass

    def test_export_with_dynamic_counterparties(self):
        with tempfile.NamedTemporaryFile(suffix=".xlsx", delete=False) as tf:
            out_file = Path(tf.name)

        try:
            custom_cps = ["ANZ", "CITI", "JPM"]
            generated = export_flexible_session_to_excel(
                self.session,
                self.approved_cps,
                output_path=out_file,
                counterparties=custom_cps,
            )
            self.assertEqual(generated, out_file)
            wb = openpyxl.load_workbook(out_file, data_only=False)
            ws = wb[flexible_sheet_name(self.session)]

            # Check header row 3 contains only the 3 counterparties
            for idx, cp in enumerate(custom_cps):
                self.assertEqual(ws.cell(3, 4 + idx).value, cp)
            # Verify rank formula references up to col F (D to F)
            self.assertIn("$D$5:$F$5", ws.cell(8, 4).value)
        finally:
            if out_file.exists():
                try:
                    out_file.unlink()
                except Exception:
                    pass

    def test_export_truncates_residual_rows_from_prototype(self):
        """EX-02: Verify that exporting a session with fewer structures deletes residual prototype rows."""
        with tempfile.NamedTemporaryFile(suffix=".xlsx", delete=False) as tf:
            out_file = Path(tf.name)

        try:
            truncated_session = dict(self.session)
            truncated_session["requested_structures"] = self.session["requested_structures"][:2]
            export_flexible_session_to_excel(
                truncated_session,
                self.approved_cps,
                output_path=out_file,
            )
            wb = openpyxl.load_workbook(out_file, data_only=False)
            ws = wb[flexible_sheet_name(truncated_session)]

            # 2 structures * 15 rows + 16 header rows = row 46
            self.assertEqual(ws.max_row, 46)
            # Ensure row 47 is empty / does not exist
            self.assertIsNone(ws.cell(47, 12).value)
        finally:
            if out_file.exists():
                try:
                    out_file.unlink()
                except Exception:
                    pass

    def test_flexible_live_summary_formula_integrity(self):
        """Compare exact cells/formulas, not merely a minimum formula count."""
        def signature(cell):
            value = cell.value
            # Array/data-table formulas are objects: compare their formula text,
            # ranges and attributes rather than Python object identity.
            if cell.data_type == 'f' and not isinstance(value, str):
                value = (type(value).__name__, vars(value))
            return value, cell.number_format
        source = openpyxl.load_workbook(find_flexible_template(), data_only=False)
        original = source['Live Summary']
        expected_cells = {c.coordinate: signature(c) for row in original for c in row
                          if c.value is not None}
        expected_merges = sorted(str(r) for r in original.merged_cells.ranges)
        source.close()
        with tempfile.NamedTemporaryFile(suffix=".xlsx", delete=False) as tf:
            out_file = Path(tf.name)

        try:
            export_flexible_session_to_excel(
                self.session,
                self.approved_cps,
                output_path=out_file,
            )
            wb = openpyxl.load_workbook(out_file, data_only=False)
            self.assertIn("Live Summary", wb.sheetnames)
            ws = wb["Live Summary"]
            formulas = sum(
                1 for row in ws.iter_rows(values_only=True)
                for cell in row if str(cell).startswith("=")
            )
            self.assertGreaterEqual(formulas, 2800)
            self.assertEqual({c.coordinate: signature(c) for row in ws for c in row
                              if c.value is not None}, expected_cells)
            self.assertEqual(sorted(str(r) for r in ws.merged_cells.ranges), expected_merges)
            wb.close()
        finally:
            if out_file.exists():
                try:
                    out_file.unlink()
                except Exception:
                    pass


if __name__ == "__main__":
    unittest.main()

