"""Select the established ATM template or Flexible log without guessing prices."""
import re

from rfq_platform.domain.rules import CANONICAL_CPS, canonical_cp_name
from .classification import classify_and_extract_sheet, find_gcem_header_rows, is_reference_sheet
from .extractor import Package, SheetReader
from .manual_extract import extract_manual_workbook
from .models import CONTRACT_VERSION, ImportFailure, Limits

ADAPTER_VERSION = 'operator-excel-v1'
FRONT_OFFICE_MODES = ('manual_log', 'atm_sheet')


def extract_operator_workbook(path, limits=Limits(), sheet_name=None):
    package = Package(path, limits)
    if sheet_name is None:
        if len(package.sheets) != 1:
            raise ImportFailure('SHEET_SELECTION_REQUIRED', 'Choose the worksheet containing your RFQs.')
        sheet_name = package.sheets[0].get('name')
    selected = None
    # Validate every sheet's resource budget, including unselected worksheets.
    for index, sheet in enumerate(package.sheets, 1):
        grid = package.grid(sheet)
        if sheet.get('name') == sheet_name:
            selected = index, sheet, grid
    if selected is None:
        raise ImportFailure('INVALID_SHEET_SELECTION', 'The selected worksheet is unavailable.')
    index, sheet, grid = selected
    headers = find_gcem_header_rows(grid)
    starts = [int(ref[1:]) for ref, cell in grid.items()
              if re.fullmatch(r'E\d+', ref) and headers and int(ref[1:]) > headers[0]
              and cell.get('value') not in (None, '')]
    # Both source formats say "ATM" above the CP columns. The original ATM
    # template also has fixed full-panel blocks and no monthly quantities.
    # A missing quantity in an ordinary Flexible log must not trigger fallback.
    atm = (len(headers) == 1 and bool(starts)
           and str(grid.get(f'O{headers[0]-1}', {}).get('value') or '').strip().upper() == 'ATM'
           and all(all(canonical_cp_name(grid.get(f'L{row+i}', {}).get('value')) == cp
                       for i, cp in enumerate(CANONICAL_CPS)) for row in starts)
           and not any((cell.get('value') not in (None, '') or cell.get('formula') is not None)
                       for ref, cell in grid.items() if re.fullmatch(r'F\d+', ref)
                       and int(ref[1:]) > headers[0]))
    if not atm:
        return extract_manual_workbook(path, limits, sheet_name)
    if is_reference_sheet(sheet_name)[0]:
        raise ImportFailure('SUMMARY_SHEET', 'Choose an individual ATM RFQ worksheet. Monthly summaries repeat those records.')
    reader = SheetReader(sheet_name, grid, package.date1904)
    sheet_info, candidates = classify_and_extract_sheet(reader, index, sheet)
    if not candidates:
        raise ImportFailure('INVALID_ATM_LAYOUT', 'Use the original ATM RFQ worksheet with its headers and counterparty rows.')
    for candidate in candidates:
        candidate['records'] = sum(len(r['quotes']) for r in candidate['snapshot']['responses'])
    return dict(contract_version=CONTRACT_VERSION, adapter_version=ADAPTER_VERSION,
                mode='atm_sheet', sheets=[sheet_info], candidates=candidates,
                confirm_formula_results=False, can_commit=False)
