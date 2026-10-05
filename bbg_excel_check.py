"""Read-only BOP/Excel comparison for the FO Option Refresh template.

This adapter prepares a two-leg reference-data request. Returned values are
diagnostic evidence, never an approved RFQ benchmark.
"""
from __future__ import annotations

import copy
import re
from datetime import date, datetime, timezone
from decimal import Decimal, InvalidOperation, localcontext
from pathlib import Path

from openpyxl import load_workbook
from openpyxl.utils import get_column_letter

from bbg_client import json_value


def _number(value):
    if value is None or isinstance(value, bool):
        return None
    try:
        number = Decimal(str(value))
    except (InvalidOperation, ValueError):
        return None
    return number if number.is_finite() else None


def _subtract(left, right):
    # Preserve all source digits, including values beyond Decimal's default
    # context. JSON carries decimal strings rather than rounded floats.
    with localcontext() as context:
        context.prec = max(28, sum(len(v.as_tuple().digits) + abs(v.as_tuple().exponent)
                                   for v in (left, right)) + 2)
        return left - right


def _formula(cell):
    value = getattr(cell.value, "text", cell.value)
    return str(value or "").upper().replace("$", "").replace(" ", "")


def _require_formula(sheet, address, *expected):
    if _formula(sheet[address]) not in expected:
        raise ValueError(f"Option Refresh!{address}: unsupported formula; check the template layout.")


def _comparison_report(path, sheet, values, month, legs, swap_cell, swap_display,
                       net_cell, calculated_cell, warnings):
    addresses = [swap_cell, *(leg["raw_premium_cell"] for leg in legs),
                 swap_display, *(leg["display_cell"] for leg in legs), net_cell, calculated_cell]
    snapshots = {cell: json_value(values[cell].value) for cell in addresses}
    if any(_number(values[cell].value) is None for cell in addresses[:-1]):
        warnings.append("Saved Excel price caches include missing/error values; refresh and save on the Bloomberg laptop for comparison.")
    return {"generated_at": datetime.now(timezone.utc).isoformat(),
            "workbook": str(path), "sheet": sheet.title, "month": month,
            "legs": legs, "fields": ["FXOPT_PREMIUM", "FXOPT_FORWARD"],
            "swap_cell": swap_cell, "swap_display_cell": swap_display, "net_cell": net_cell,
            "excel_formulas": {cell: getattr(sheet[cell].value, "text", sheet[cell].value)
                               for cell in addresses}, "excel_cached_values": snapshots,
            "excel_calculated_at": snapshots[calculated_cell], "source_valuation_at": None,
            "request_prepared": True, "request_complete": False,
            "mapping_verified": False, "ready_to_save": False,
            "warnings": [*warnings, "Excel NOW() is calculation time; BOP terms, premium units, sign and valuation time still require verification."],
            "errors": []}


def _prepare_current_layout(path, sheet, values, month, strikes):
    """Inspect the C2/D2, AH:AK source layout; never guess moved formulas."""
    months = [r for r in range(5, 17)
              if isinstance(sheet.cell(r, 2).value, (date, datetime))
              and sheet.cell(r, 2).value.strftime("%Y-%m") == month]
    if len(months) != 1:
        raise ValueError(f"Expected exactly one source row for {month} in B5:B16.")
    row, columns = months[0], []
    for strike in strikes:
        matches = [c for c in range(4, 8) if _number(sheet.cell(4, c).value) == strike]
        if len(matches) != 1:
            raise ValueError(f"Strike {strike} must appear exactly once in D4:G4.")
        columns.append(matches[0])
    if columns[0] != 4 or columns[1] not in (5, 6):
        raise ValueError("This layout supports the displayed spreads buying D4 and selling E4 or F4.")
    output_row = row + 1
    if (sheet[f"I{output_row}"].value != sheet[f"B{row}"].value
            or sheet[f"AG{row}"].value != sheet[f"B{row}"].value):
        raise ValueError("Source month and displayed month differ; check the template layout.")
    legs, warnings = [], []
    for role, strike, col in zip(("buy", "sell"), strikes, columns):
        raw_col = get_column_letter(col)
        source_col = get_column_letter(col + 30)
        source_cell, security_cell = f"{source_col}{row}", f"{source_col}{row + 14}"
        identifier = str(sheet[source_cell].value or "").strip().upper()
        if not re.fullmatch(r"BOP[A-Z0-9]+", identifier):
            raise ValueError(f"{source_cell} must contain a BOP identifier, not a formula or empty cell.")
        if _number(sheet[f"{source_col}4"].value) != strike:
            raise ValueError(f"Strike headers disagree at {source_cell}.")
        _require_formula(sheet, security_cell, f'={source_cell}&"COMDTY"')
        raw_cell = f"{raw_col}{row}"
        _require_formula(sheet, raw_cell, f"=_XLL.BDP({security_cell},D2)",
                         f"=BDP({security_cell},D2)")
        display_col = {4: "N", 5: "P", 6: "Q"}[col]
        display_cell = f"{display_col}{output_row}"
        _require_formula(sheet, f"{display_col}5", f"={raw_col}4")
        formula = _formula(sheet[display_cell])
        if formula not in (f"={raw_cell}", f"=-{raw_cell}"):
            raise ValueError(f"{display_cell}: unsupported leg sign formula.")
        duplicates = [f"{get_column_letter(c)}{r}" for r in range(5, 17)
                      for c in range(34, 38)
                      if str(sheet.cell(r, c).value or "").strip().upper() == identifier]
        if len(duplicates) > 1:
            warnings.append(f"{identifier} is reused in {', '.join(duplicates)}; verify its delivery terms.")
        legs.append({"role": role, "strike": str(strike), "security": identifier + " Comdty",
                     "identifier_cell": source_cell, "security_cell": security_cell,
                     "raw_premium_cell": raw_cell, "display_cell": display_cell,
                     "display_multiplier": -1 if formula.startswith("=-") else 1})
    if legs[0]["security"] == legs[1]["security"]:
        raise ValueError("Different strikes cannot use the same BOP identifier.")
    swap_cell, swap_display = f"C{row}", f"J{output_row}"
    _require_formula(sheet, swap_cell, f"=_XLL.BDP({legs[0]['security_cell']},C2)",
                     f"=BDP({legs[0]['security_cell']},C2)")
    _require_formula(sheet, swap_display, f"={swap_cell}")
    net_col = {5: "U", 6: "T"}[columns[1]]
    net_cell = f"{net_col}{output_row}"
    sell_display_col = {5: "P", 6: "Q"}[columns[1]]
    _require_formula(sheet, f"{net_col}5", f'=N5&"-"&{sell_display_col}5')
    _require_formula(sheet, net_cell, f"={legs[0]['display_cell']}-{legs[1]['display_cell']}")
    _require_formula(sheet, "E3", "=NOW()")
    return _comparison_report(path, sheet, values, month, legs, swap_cell, swap_display,
                              net_cell, "E3", warnings)


def prepare_excel_check(workbook_path, month="2027-01", buy_strike="72", sell_strike="65"):
    """Resolve identifiers and formulas locally without refreshing the workbook."""
    if not re.fullmatch(r"\d{4}-(?:0[1-9]|1[0-2])", month):
        raise ValueError("Month must be YYYY-MM.")
    strikes = [_number(buy_strike), _number(sell_strike)]
    if any(v is None or v <= 0 for v in strikes) or strikes[0] <= strikes[1]:
        raise ValueError("Bought strike must be greater than sold strike, both positive numbers.")
    path = Path(workbook_path).resolve()
    workbook = load_workbook(path, data_only=False)
    cached = None
    try:
        cached = load_workbook(path, data_only=True)
        if "Option Refresh" not in workbook.sheetnames:
            raise ValueError("Workbook has no Option Refresh sheet.")
        sheet, values = workbook["Option Refresh"], cached["Option Refresh"]
        if sheet["C2"].value == "FXOPT_FORWARD" and sheet["D2"].value == "FXOPT_PREMIUM":
            if sheet["I2"].value == "FXOPT_FORWARD" and sheet["J2"].value == "FXOPT_PREMIUM":
                raise ValueError("Ambiguous Option Refresh layout: both C2/D2 and I2/J2 contain field headers.")
            return _prepare_current_layout(path, sheet, values, month, strikes)
        if sheet["I2"].value != "FXOPT_FORWARD" or sheet["J2"].value != "FXOPT_PREMIUM":
            raise ValueError("Expected FXOPT_FORWARD and FXOPT_PREMIUM fields in C2/D2 or I2/J2.")
        months = [row for row in range(5, 17)
                  if isinstance(sheet.cell(row, 2).value, (date, datetime))
                  and sheet.cell(row, 2).value.strftime("%Y-%m") == month]
        if len(months) != 1:
            raise ValueError(f"Expected exactly one source row for {month} in B5:B16.")
        row = months[0]
        columns = []
        for strike in strikes:
            matches = [col for col in range(3, 7) if _number(sheet.cell(4, col).value) == strike]
            if len(matches) != 1:
                raise ValueError(f"Strike {strike} must appear exactly once in C4:F4.")
            columns.append(matches[0])
        # The supplied template's spread outputs all buy the first strike.
        if columns[0] != 3 or columns[1] <= 3:
            raise ValueError("This template's spread outputs require the bought strike from C4.")
        output_row = row + 1
        if sheet.cell(output_row, 15).value != sheet.cell(row, 2).value:
            raise ValueError("Source month and displayed month differ; check the template layout.")
        legs = []
        warnings = []
        for role, strike, col in zip(("buy", "sell"), strikes, columns):
            source_cell = f"{get_column_letter(col)}{row}"
            identifier = str(sheet[source_cell].value or "").strip().upper()
            if not re.fullmatch(r"BOP[A-Z0-9]+", identifier):
                raise ValueError(f"{source_cell} must contain a BOP identifier, not a formula or empty cell.")
            security_cell = f"{get_column_letter(col)}{row + 14}"
            _require_formula(sheet, security_cell, f'={source_cell}&"COMDTY"')
            raw_cell = f"{get_column_letter(col + 7)}{row}"
            _require_formula(sheet, raw_cell,
                             f"=_XLL.BDP({security_cell},J2)", f"=BDP({security_cell},J2)")
            if _number(sheet.cell(4, col + 7).value) != strike:
                raise ValueError(f"Strike headers disagree at {source_cell}.")
            display_cell = f"{get_column_letter(col + 14)}{output_row}"
            _require_formula(sheet, f"{get_column_letter(col + 14)}5",
                             f"={get_column_letter(col + 7)}4")
            formula = _formula(sheet[display_cell])
            if formula not in (f"={raw_cell}", f"=-{raw_cell}"):
                raise ValueError(f"{display_cell}: unsupported leg sign formula.")
            duplicates = [f"{get_column_letter(c)}{r}" for r in range(5, 17)
                          for c in range(3, 7)
                          if str(sheet.cell(r, c).value or "").strip().upper() == identifier]
            if len(duplicates) > 1:
                warnings.append(f"{identifier} is reused in {', '.join(duplicates)}; verify its delivery terms.")
            legs.append({"role": role, "strike": str(strike), "security": identifier + " Comdty",
                         "identifier_cell": source_cell, "security_cell": security_cell,
                         "raw_premium_cell": raw_cell, "display_cell": display_cell,
                         "display_multiplier": -1 if formula.startswith("=-") else 1})
        if legs[0]["security"] == legs[1]["security"]:
            raise ValueError("Different strikes cannot use the same BOP identifier.")
        swap_cell, swap_display = f"I{row}", f"P{output_row}"
        _require_formula(sheet, swap_cell,
                         f"=_XLL.BDP({legs[0]['security_cell']},I2)",
                         f"=BDP({legs[0]['security_cell']},I2)")
        _require_formula(sheet, swap_display, f"={swap_cell}")
        net_cell = f"{get_column_letter(columns[1] + 17)}{output_row}"
        _require_formula(sheet, net_cell, f"={legs[0]['display_cell']}-{legs[1]['display_cell']}")
        return _comparison_report(path, sheet, values, month, legs, swap_cell, swap_display,
                                  net_cell, "K3", warnings)
    finally:
        workbook.close()
        if cached is not None:
            cached.close()


def fetch_excel_check(prepared, client):
    """Fetch existing IDs and reproduce the inspected Excel sign/arithmetic."""
    report = copy.deepcopy(prepared)
    response = client.reference_data([leg["security"] for leg in report["legs"]],
                                     report["fields"], overrides={})
    report["api_response"] = response
    report["retrieved_at"] = response.get("retrieved_at")
    report["errors"].extend(response.get("errors", []))
    rows = {key.upper(): value for key, value in response.get("securities", {}).items()}
    display = {}
    raw_values = {}
    for leg in report["legs"]:
        data = rows.get(leg["security"].upper(), {})
        if data.get("security_error"):
            report["errors"].append(f"{leg['security']}: {data['security_error']}")
        for field, error in data.get("field_errors", {}).items():
            report["errors"].append(f"{leg['security']} / {field}: {error}")
        premium = _number(data.get("fields", {}).get("FXOPT_PREMIUM"))
        if premium is None or data.get("security_error") or data.get("field_errors", {}).get("FXOPT_PREMIUM"):
            report["errors"].append(f"{leg['security']}: no valid FXOPT_PREMIUM.")
        else:
            raw_values[leg["raw_premium_cell"]] = premium
            display[leg["display_cell"]] = premium.copy_negate() if leg["display_multiplier"] == -1 else premium
    upper = rows.get(report["legs"][0]["security"].upper(), {})
    swap = _number(upper.get("fields", {}).get("FXOPT_FORWARD"))
    if swap is None or upper.get("security_error") or upper.get("field_errors", {}).get("FXOPT_FORWARD"):
        report["errors"].append("Bought leg: no valid FXOPT_FORWARD.")
    else:
        raw_values[report["swap_cell"]] = swap
        display[report["swap_display_cell"]] = swap
    if not response.get("complete") or not response.get("response_received"):
        report["errors"].append("Bloomberg request did not complete; partial values are diagnostic only.")
    report["request_complete"] = not report["errors"]
    if report["request_complete"]:
        display[report["net_cell"]] = _subtract(display[report["legs"][0]["display_cell"]],
                                               display[report["legs"][1]["display_cell"]])
    report["api_raw_values"] = {cell: str(value) for cell, value in raw_values.items()}
    report["excel_formula_results"] = {cell: str(value) for cell, value in display.items()}
    report["cache_comparison"] = []
    for cell, value in {**raw_values, **display}.items():
        cached = _number(report["excel_cached_values"].get(cell))
        report["cache_comparison"].append({"cell": cell, "api_value": str(value),
                                           "excel_cached_value": report["excel_cached_values"].get(cell),
                                           "difference": str(_subtract(value, cached)) if cached is not None else None})
    report["warnings"].extend(response.get("warnings", []))
    report["warnings"].append("Cached Excel values and the API request may have different valuation times; differences do not establish parity.")
    return report
