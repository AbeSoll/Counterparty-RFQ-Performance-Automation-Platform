"""BOP comparison uses Excel's actual identifiers, sign and unrounded values."""
from __future__ import annotations

import copy
import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

from openpyxl import Workbook

import bbg_diagnostics
from bbg_excel_check import fetch_excel_check, prepare_excel_check


class ExcelCheckTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.path = Path(self.directory.name) / "template.xlsx"
        book = Workbook()
        sheet = book.active
        sheet.title = "Option Refresh"
        sheet["I2"], sheet["J2"] = "FXOPT_FORWARD", "FXOPT_PREMIUM"
        sheet["K3"] = "=NOW()"
        for col, strike in zip("CDEF", (72, 65, 62, 59)):
            sheet[f"{col}4"] = strike
        for source, raw, display, strike in zip("CDEF", "JKLM", "QRST", (72, 65, 62, 59)):
            sheet[f"{source}5"] = f"BOP_JAN_{strike}".replace("_", "")
            sheet[f"{source}19"] = f'={source}5&" Comdty"'
            sheet[f"{raw}4"] = strike
            sheet[f"{raw}5"] = f"=_xll.BDP({source}19,$J$2)"
            sheet[f"{display}5"] = f"={raw}4"
            sheet[f"{display}6"] = f"={'' if display == 'Q' else '-'}{raw}5"
        sheet["B5"] = sheet["O6"] = datetime(2027, 1, 1)
        sheet["I5"], sheet["P6"], sheet["U6"] = "=_xll.BDP(C19,$I$2)", "=I5", "=$Q6-R6"
        sheet["V6"], sheet["W6"] = "=$Q6-S6", "=$Q6-T6"
        book.save(self.path)
        book.close()

    def prepare(self):
        return prepare_excel_check(self.path)

    def provider(self, report, buy="1.482345678901234567890123456789", sell="-0.621", swap="91.820"):
        class Provider:
            def reference_data(self, securities, fields, overrides=None):
                self.request = (securities, fields, overrides)
                return copy.deepcopy(self.response)
        provider = Provider()
        provider.response = {
            "complete": True, "response_received": True, "errors": [], "warnings": [],
            "retrieved_at": "2026-10-04T00:00:00+00:00", "securities": {
                report["legs"][0]["security"].lower(): {"fields": {"FXOPT_PREMIUM": buy, "FXOPT_FORWARD": swap}},
                report["legs"][1]["security"].lower(): {"fields": {"FXOPT_PREMIUM": sell}},
            },
        }
        return provider

    def mutate(self, callback):
        from openpyxl import load_workbook
        book = load_workbook(self.path)
        callback(book.active)
        book.save(self.path)
        book.close()

    def current_layout(self):
        book = Workbook()
        sheet = book.active
        sheet.title = "Option Refresh"
        sheet["C2"], sheet["D2"], sheet["E3"] = "FXOPT_FORWARD", "FXOPT_PREMIUM", "=NOW()"
        for raw, source, strike in zip("DEFG", ("AH", "AI", "AJ", "AK"), (72, 65, 62, 59)):
            sheet[f"{raw}4"] = sheet[f"{source}4"] = strike
        for raw, display in zip("DEF", "NPQ"):
            sheet[f"{display}5"] = f"={raw}4"
        sheet["T5"], sheet["U5"] = '=N5&"-"&Q5', '=N5&"-"&P5'
        for month in range(1, 13):
            row, output = month + 4, month + 5
            sheet[f"B{row}"] = sheet[f"AG{row}"] = sheet[f"I{output}"] = datetime(2027, month, 1)
            for raw, source, strike in zip("DEFG", ("AH", "AI", "AJ", "AK"), (72, 65, 62, 59)):
                sheet[f"{source}{row}"] = f"BOPM{month:02d}K{strike}"
                sheet[f"{source}{row + 14}"] = f'={source}{row}&" Comdty"'
                sheet[f"{raw}{row}"] = f"=_xll.BDP({source}{row + 14},$D$2)"
            sheet[f"C{row}"] = f"=_xll.BDP(AH{row + 14},$C$2)"
            sheet[f"J{output}"] = f"=C{row}"
            for raw, display in zip("DEF", "NPQ"):
                sheet[f"{display}{output}"] = f"={'' if display == 'N' else '-'}{raw}{row}"
            sheet[f"T{output}"], sheet[f"U{output}"] = f"=N{output}-Q{output}", f"=N{output}-P{output}"
        book.save(self.path)
        book.close()

    def test_current_layout_resolves_ids_signs_and_keeps_workbook_unchanged(self):
        self.current_layout()
        before = self.path.read_bytes()
        report = self.prepare()
        self.assertEqual(self.path.read_bytes(), before)
        self.assertEqual([r['identifier_cell'] for r in report['legs']], ['AH5', 'AI5'])
        self.assertEqual([r['security_cell'] for r in report['legs']], ['AH19', 'AI19'])
        self.assertEqual([r['raw_premium_cell'] for r in report['legs']], ['D5', 'E5'])
        self.assertEqual([r['display_multiplier'] for r in report['legs']], [1, -1])
        self.assertEqual(report['swap_cell'], 'C5')
        self.assertEqual(report['swap_display_cell'], 'J6')
        self.assertEqual(report['excel_formulas']['E3'], '=NOW()')
        result = fetch_excel_check(report, self.provider(report))
        self.assertEqual(result['excel_formula_results']['U6'], '0.861345678901234567890123456789')
        self.assertFalse(result['ready_to_save'])
        self.assertFalse(result['mapping_verified'])
        self.assertIsNone(result['source_valuation_at'])
        self.assertEqual(self.path.read_bytes(), before)

    def test_current_layout_resolves_both_spreads_for_every_month(self):
        self.current_layout()
        for month in range(1, 13):
            for strike, net, display in ((65, 'U', 'P'), (62, 'T', 'Q')):
                with self.subTest(month=month, strike=strike):
                    report = prepare_excel_check(self.path, f'2027-{month:02d}', '72', str(strike))
                    self.assertEqual(report['net_cell'], f'{net}{month + 5}')
                    self.assertEqual(report['legs'][1]['display_cell'], f'{display}{month + 5}')
                    result = fetch_excel_check(report, self.provider(report, buy='1.48', sell='0.62'))
                    self.assertEqual(result['excel_formula_results'][report['net_cell']], '2.10')

    def test_current_layout_rejects_moved_mismatched_or_ambiguous_formulas(self):
        for cell, value in [('C2', 'UNKNOWN'), ('AH4', 73), ('N5', '=E4'),
                            ('U5', '=N5&"-"&Q5'), ('E5', '=_xll.BDP(AH19,$D$2)'),
                            ('AI19', '=AH5&" Comdty"'), ('P6', '=E5+1'),
                            ('U6', '=N6+P6'), ('C5', '=_xll.BDP(AI19,$C$2)'),
                            ('J6', '=D5'), ('E3', '=TODAY()'),
                            ('AG5', datetime(2027, 2, 1)), ('I6', datetime(2027, 2, 1)),
                            ('AI5', 'BOPM01K72')]:
            with self.subTest(cell=cell):
                self.current_layout()
                self.mutate(lambda s: setattr(s[cell], 'value', value))
                with self.assertRaises(ValueError):
                    self.prepare()
        self.current_layout()
        self.mutate(lambda s: (setattr(s['I2'], 'value', 'FXOPT_FORWARD'),
                               setattr(s['J2'], 'value', 'FXOPT_PREMIUM')))
        with self.assertRaisesRegex(ValueError, 'Ambiguous'):
            self.prepare()

    def test_current_layout_warns_on_reused_monthly_ids_without_fixing_them(self):
        self.current_layout()
        self.mutate(lambda s: setattr(s['AJ12'], 'value', s['AJ11'].value))
        report = prepare_excel_check(self.path, '2027-07', '72', '62')
        self.assertIn('AJ11, AJ12', ' '.join(report['warnings']))
        self.assertFalse(report['mapping_verified'])
        self.assertEqual(report['legs'][1]['security'], 'BOPM07K62 Comdty')

    def test_current_layout_rejects_uninspected_spread_outputs(self):
        self.current_layout()
        with self.assertRaisesRegex(ValueError, 'displayed spreads'):
            prepare_excel_check(self.path, '2027-01', '72', '59')

    def test_prepare_resolves_actual_ids_and_does_not_change_workbook(self):
        before = self.path.read_bytes()
        report = self.prepare()
        self.assertEqual(self.path.read_bytes(), before)
        self.assertEqual([leg["security"] for leg in report["legs"]],
                         ["BOPJAN72 Comdty", "BOPJAN65 Comdty"])
        self.assertEqual([leg["display_multiplier"] for leg in report["legs"]], [1, -1])
        self.assertFalse(report["ready_to_save"])
        self.assertFalse(report["mapping_verified"])
        self.assertIsNone(report["source_valuation_at"])

    def test_live_values_keep_exact_precision_and_excel_leg_sign(self):
        report = self.prepare()
        original = copy.deepcopy(report)
        provider = self.provider(report)
        result = fetch_excel_check(report, provider)
        self.assertEqual(report, original)
        self.assertEqual(provider.request, (["BOPJAN72 Comdty", "BOPJAN65 Comdty"],
                                            ["FXOPT_PREMIUM", "FXOPT_FORWARD"], {}))
        self.assertTrue(result["request_complete"])
        self.assertEqual(result["api_raw_values"]["K5"], "-0.621")
        self.assertEqual(result["excel_formula_results"]["R6"], "0.621")
        self.assertEqual(result["excel_formula_results"]["U6"], "0.861345678901234567890123456789")
        self.assertFalse(result["ready_to_save"])
        self.assertFalse(result["mapping_verified"])
        self.assertIsNone(result["source_valuation_at"])

    def test_positive_lower_source_is_not_silently_absolute_normalized(self):
        report = self.prepare()
        result = fetch_excel_check(report, self.provider(report, buy="1.48", sell="0.62"))
        self.assertEqual(result["excel_formula_results"]["R6"], "-0.62")
        self.assertEqual(result["excel_formula_results"]["U6"], "2.10")
        self.assertFalse(result["ready_to_save"])

    def test_zero_is_numeric_but_missing_nonfinite_boolean_and_errors_are_not(self):
        report = self.prepare()
        for value in (None, "#NAME?", "NaN", "Infinity", True, ""):
            with self.subTest(value=value):
                result = fetch_excel_check(report, self.provider(report, sell=value))
                self.assertFalse(result["request_complete"])
                self.assertNotIn("U6", result["excel_formula_results"])
        result = fetch_excel_check(report, self.provider(report, buy="0", sell="0", swap="0"))
        self.assertTrue(result["request_complete"])
        self.assertEqual(result["excel_formula_results"]["U6"], "0")

    def test_partial_responses_and_field_errors_do_not_make_a_net_benchmark(self):
        report = self.prepare()
        for failure in ("incomplete", "field_error", "security_error", "missing_security"):
            provider = self.provider(report)
            row = provider.response["securities"][report["legs"][1]["security"].lower()]
            if failure == "incomplete":
                provider.response["complete"] = False
            elif failure == "missing_security":
                provider.response["securities"].pop(report["legs"][1]["security"].lower())
            else:
                row["field_errors" if failure == "field_error" else "security_error"] = (
                    {"FXOPT_PREMIUM": "Not entitled"} if failure == "field_error" else "Unknown BOP")
            with self.subTest(failure=failure):
                result = fetch_excel_check(report, provider)
                self.assertFalse(result["request_complete"])
                self.assertNotIn("U6", result["excel_formula_results"])
                self.assertTrue(result["errors"])

    def test_duplicate_ids_warn_and_same_id_across_strikes_is_rejected(self):
        self.mutate(lambda s: s.__setitem__("D6", "BOPJAN65"))
        self.assertTrue(any("D5, D6" in warning for warning in self.prepare()["warnings"]))
        self.mutate(lambda s: s.__setitem__("D5", "BOPJAN72"))
        with self.assertRaisesRegex(ValueError, "same BOP identifier"):
            self.prepare()

    def test_layout_changes_are_rejected_before_request(self):
        self.mutate(lambda s: s.__setitem__("U6", "=$Q6+R6"))
        with self.assertRaisesRegex(ValueError, "unsupported formula"):
            self.prepare()

    def test_invalid_month_strikes_or_unavailable_month_are_rejected(self):
        for options in ({"month": "2027-13"}, {"month": "2027-02"},
                        {"buy_strike": "65", "sell_strike": "72"},
                        {"buy_strike": "NaN"}, {"sell_strike": "60"}):
            with self.subTest(options=options), self.assertRaises(ValueError):
                prepare_excel_check(self.path, **options)

    def test_offline_cli_never_creates_client_and_saves_report_exclusively(self):
        output = Path(self.directory.name) / "evidence.json"
        with patch.object(bbg_diagnostics, "BloombergClient", side_effect=AssertionError("Offline only")):
            with redirect_stdout(io.StringIO()) as stdout:
                code = bbg_diagnostics.main(["--excel-check", str(self.path), "--output", str(output)])
            self.assertEqual(code, 0)
            result = json.loads(stdout.getvalue())
            self.assertEqual(result["report_path"], str(output.resolve()))
            saved = output.read_bytes()
            with redirect_stdout(io.StringIO()):
                self.assertEqual(bbg_diagnostics.main(["--excel-check", str(self.path), "--output", str(output)]), 2)
            self.assertEqual(output.read_bytes(), saved)

    def test_live_cli_uses_workbook_fields_and_propagates_failure(self):
        report = self.prepare()
        provider = self.provider(report, sell=None)
        output = Path(self.directory.name) / "failed.json"
        with patch.object(bbg_diagnostics, "BloombergClient", return_value=provider), \
                patch.object(bbg_diagnostics, "load_bloomberg_config", return_value=({"overrides": {}}, [])), \
                redirect_stdout(io.StringIO()) as stdout:
            code = bbg_diagnostics.main(["--excel-check", str(self.path), "--live", "--output", str(output)])
        self.assertEqual(code, 2)
        self.assertFalse(json.loads(stdout.getvalue())["request_complete"])
        self.assertTrue(output.exists())

    def test_excel_config_overrides_are_not_silently_applied(self):
        output = Path(self.directory.name) / "overrides.json"
        with patch.object(bbg_diagnostics, "BloombergClient", side_effect=AssertionError("No request")), \
                patch.object(bbg_diagnostics, "load_bloomberg_config", return_value=({"overrides": {"STRIKE": "99"}}, [])), \
                redirect_stdout(io.StringIO()):
            code = bbg_diagnostics.main(["--excel-check", str(self.path), "--live", "--output", str(output)])
        self.assertEqual(code, 2)


if __name__ == "__main__":
    unittest.main()
