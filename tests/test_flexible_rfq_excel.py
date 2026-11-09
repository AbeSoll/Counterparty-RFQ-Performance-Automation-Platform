"""Phase 6: Multi-Structure Master Excel Export tests."""
import sys
import tempfile
import zipfile
from pathlib import Path
import unittest
from copy import deepcopy
from datetime import datetime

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

    def test_benchmark_time_is_not_replaced_by_request_time(self):
        wb = openpyxl.Workbook()
        ws = wb.active
        session = deepcopy(self.session)
        session['rfq_t'] = '2026-09-23T17:30:00+08:00'
        session['benchmarks'][0]['valuation_at'] = '2026-09-23T08:15:01Z'
        populate_flexible_sheet(ws, session, self.approved_cps, counterparties=['ANZ', 'CITI'])
        self.assertEqual(ws['K17'].value, datetime(2026, 9, 23, 16, 15, 1))
        self.assertIsNone(ws['K18'].value)
        self.assertEqual(ws['Q17'].value, datetime(2026, 9, 23, 17, 30))

    def test_missing_benchmark_time_stays_empty(self):
        wb = openpyxl.Workbook()
        session = deepcopy(self.session)
        session['rfq_t'] = '17:30:00'
        session['benchmarks'][0].pop('valuation_at')
        populate_flexible_sheet(wb.active, session, self.approved_cps, counterparties=['ANZ'])
        self.assertIsNone(wb.active['K17'].value)

    def test_missing_request_time_is_not_fabricated(self):
        wb = openpyxl.Workbook()
        session = deepcopy(self.session)
        session.pop('rfq_t', None)
        populate_flexible_sheet(wb.active, session, self.approved_cps, counterparties=['ANZ'])
        self.assertIsNone(wb.active['Q17'].value)
        self.assertEqual(wb.active['R17'].value, datetime(2026, 9, 23, 18, 19, 29))

    def test_explicit_missing_quote_time_does_not_inherit_another_quote_time(self):
        wb = openpyxl.Workbook()
        session = deepcopy(self.session)
        session['rfq_t'] = '17:30:00'
        responses = deepcopy(self.approved_cps)
        responses['ANZ']['quotes'][0]['quoted_at'] = None
        populate_flexible_sheet(wb.active, session, responses, counterparties=['ANZ'])
        self.assertIsNone(wb.active['R17'].value)

    def test_initial_premium_is_exported_when_recorded(self):
        wb = openpyxl.Workbook()
        session = deepcopy(self.session)
        session['rfq_t'] = '17:30:00'
        responses = deepcopy(self.approved_cps)
        responses['ANZ']['quotes'][0]['premium_initial'] = '1.91'
        populate_flexible_sheet(wb.active, session, responses, counterparties=['ANZ'])
        self.assertEqual(wb.active['M17'].value, 1.91)

    def test_uniform_monthly_volume_is_exported_without_guessing(self):
        wb = openpyxl.Workbook()
        session = deepcopy(self.session)
        session['rfq_t'] = '17:30:00'
        period_id = session['requested_structures'][0]['period_id']
        period = next(p for p in session['delivery_periods'] if p['period_id'] == period_id)
        period['monthly_quantities_bbl'] = ['250000'] * len(period['delivery_months'])
        populate_flexible_sheet(wb.active, session, self.approved_cps, counterparties=['ANZ'])
        self.assertEqual(wb.active['F17'].value, 250000)

    def test_export_uses_recorded_clip_dealer_and_mandate(self):
        wb = openpyxl.Workbook()
        session = deepcopy(self.session)
        session['rfq_t'] = '17:30:00'
        responses = deepcopy(self.approved_cps)
        responses['ANZ']['quotes'][0]['source_evidence'] = {
            'original_record': {'clip': '5', 'dealer': 'DS', 'mandate_premium': '1.23'}}
        populate_flexible_sheet(wb.active, session, responses, counterparties=['ANZ'])
        self.assertEqual(wb.active['A17'].value, 5)
        self.assertEqual(wb.active['B17'].value, 'DS')
        self.assertEqual(wb.active['G17'].value, 1.23)

    def test_unknown_clip_and_dealer_are_not_invented(self):
        wb = openpyxl.Workbook()
        session = deepcopy(self.session)
        session['rfq_t'] = '17:30:00'
        populate_flexible_sheet(wb.active, session, self.approved_cps, counterparties=['ANZ'])
        self.assertIsNone(wb.active['A17'].value)
        self.assertIsNone(wb.active['B17'].value)

    def test_excluded_benchmark_does_not_populate_comparison_formula(self):
        wb = openpyxl.Workbook()
        session = deepcopy(self.session)
        session['rfq_t'] = '17:30:00'
        responses = deepcopy(self.approved_cps)
        responses['ANZ']['quotes'][0]['benchmark_excluded'] = True
        populate_flexible_sheet(wb.active, session, responses, counterparties=['ANZ', 'CITI'])
        self.assertIsNone(wb.active['S17'].value)
        self.assertTrue(wb.active['S18'].value.startswith('='))

    def test_blocks_expand_beyond_template_with_matching_styles(self):
        wb = openpyxl.load_workbook(find_flexible_template())
        ws = wb['TemplateByDay']
        expected_styles = [[deepcopy(ws.cell(17 + i, c)._style) for c in range(1, 31)]
                           for i in range(15)]
        session = deepcopy(self.session)
        for i in range(16, 25):
            structure = deepcopy(session['requested_structures'][0])
            structure.update(structure_id=f'extra-{i}', buy_put_strike=str(100 + i))
            session['requested_structures'].append(structure)
        populate_flexible_sheet(ws, session, self.approved_cps)
        self.assertEqual(ws.max_row, 391)
        time_formats = {11: 'hh:mm:ss', 17: 'h:mm:ss', 18: 'h:mm:ss', 23: '[h]:mm:ss'}
        for row in range(257, 392):
            for col in range(1, 31):
                expected = deepcopy(expected_styles[(row - 17) % 15][col - 1])
                if col in time_formats:
                    expected.numFmtId = ws.cell(17 + (row - 17) % 15, col)._style.numFmtId
                self.assertEqual(ws.cell(row, col)._style, expected,
                                 ws.cell(row, col).coordinate)
            for col, number_format in time_formats.items():
                self.assertEqual(ws.cell(row, col).number_format, number_format,
                                 ws.cell(row, col).coordinate)
        self.assertIn('$W$391', ws['K6'].value)
        wb.close()

    def test_export_retains_quote_times_and_rollover_dates(self):
        wb = openpyxl.Workbook()
        ws = wb.active
        session = deepcopy(self.session)
        session.update(rfq_t='23:50:00', counterparties=['ANZ'])
        sid = session['requested_structures'][0]['structure_id']
        approved = {'ANZ': {'quotes': [{'structure_id': sid, 'net_premium': '1.83',
                                      'quoted_at': '2026-09-24T00:10:00+08:00'}]}}
        populate_flexible_sheet(ws, session, approved)
        self.assertEqual(ws['Q17'].value, datetime(2026, 9, 23, 23, 50))
        self.assertEqual(ws['R17'].value, datetime(2026, 9, 24, 0, 10))
        self.assertEqual((ws['R17'].value - ws['Q17'].value).total_seconds(), 1200)
        self.assertIn('dd/mm/yyyy', ws['R17'].number_format)
        self.assertIn('R17<Q17', ws['W17'].value)
        # A clock-only arrival uses the same rollover policy as the dashboard.
        approved['ANZ']['quotes'][0]['quoted_at'] = '00:10:00'
        populate_flexible_sheet(ws, session, approved)
        self.assertEqual(ws['R17'].value, datetime(2026, 9, 24, 0, 10))

    def test_export_does_not_flatten_multimessage_arrivals_to_first_response(self):
        wb = openpyxl.Workbook()
        ws = wb.active
        session = deepcopy(self.session)
        session.update(rfq_t='16:36:00', counterparties=['MSCG', 'SCBB/S'])
        sids = [s['structure_id'] for s in session['requested_structures'][:6]]
        clocks = {'MSCG': ['16:38:36'] * 3 + ['16:41:09'] * 3,
                  'SCBB/S': ['16:41:55'] * 4 + ['16:46:28'] * 2}
        approved = {cp: {'first_quoted_at': f'2026-09-23T{times[0]}+08:00',
                         'quotes': [{'structure_id': sid, 'net_premium': '2',
                                     'quoted_at': f'2026-09-23T{clock}+08:00'}
                                    for sid, clock in zip(sids, times)]}
                    for cp, times in clocks.items()}
        populate_flexible_sheet(ws, session, approved)
        for index, (cp, expected) in enumerate((('MSCG', 232.5), ('SCBB/S', 446))):
            gaps = [(ws.cell(17 + k * 15 + index, 18).value -
                     ws.cell(17 + k * 15 + index, 17).value).total_seconds() for k in range(6)]
            self.assertEqual(sum(gaps) / len(gaps), expected, cp)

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
            self.assertTrue(zipfile.is_zipfile(out_file))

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
            self.assertIsNone(ws.cell(17, 1).value)  # No recorded clip
            self.assertIsNone(ws.cell(17, 2).value)  # No recorded dealer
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
        original = source['Live_Summary']
        expected_cells = {c.coordinate: signature(c) for row in original for c in row
                          if c.value is not None}
        expected_formulas = {c.coordinate: c.value for row in original for c in row
                             if c.data_type == 'f'}
        original_layout = 'RFQ_ORIGINAL_LAYOUT_V2' in source.defined_names
        self.assertEqual(bool(expected_formulas), not original_layout)
        expected_merges = sorted(str(r) for r in original.merged_cells.ranges)
        source.close()
        # Keep this preservation fixture on the canonical fifteen-CP panel.
        # The roundtrip test separately verifies the MLI alias maps to MLIL.
        approved_cps = deepcopy(self.approved_cps)
        approved_cps['MLIL'] = approved_cps.pop('MLI')
        approved_cps['MLIL']['cp_name'] = 'MLIL'
        with tempfile.NamedTemporaryFile(suffix=".xlsx", delete=False) as tf:
            out_file = Path(tf.name)

        try:
            export_flexible_session_to_excel(
                self.session,
                approved_cps,
                output_path=out_file,
            )
            wb = openpyxl.load_workbook(out_file, data_only=False)
            self.assertIn("Live_Summary", wb.sheetnames)
            ws = wb["Live_Summary"]
            self.assertEqual({c.coordinate: c.value for row in ws for c in row
                              if c.data_type == 'f'}, expected_formulas)
            actual_cells = {c.coordinate: signature(c) for row in ws for c in row
                            if c.value is not None}
            if original_layout:
                # Original-format snapshots fill formerly blank result cells;
                # every original public label and its format must remain exact.
                self.assertEqual({ref: actual_cells[ref] for ref in expected_cells}, expected_cells)
                self.assertEqual(wb['RFQ_Report_Data']['B5'].value, 1)
                self.assertEqual(ws['B13'].value, 'CP')
            else:
                self.assertEqual(actual_cells, expected_cells)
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

