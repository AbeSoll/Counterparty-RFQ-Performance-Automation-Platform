"""Bounded, read-only extraction of literal A:R manual quote logs."""
from __future__ import annotations

from datetime import date, datetime
from decimal import DecimalException
import hashlib
import json
import re

import openpyxl

from rfq_platform.application.manual_price_import import DuplicateRoundError, FIELDS, group_records, parse_manual_records
from rfq_platform.domain.rules import CANONICAL_CPS
from rfq_platform.infrastructure.manual_workbook_sync import _source_text
from .extractor import Package
from .models import CONTRACT_VERSION, ImportFailure, Limits


ADAPTER_VERSION = 'manual-quote-log-v1'
MAX_ROWS = 10_000
HEADER_SCAN_ROWS = 100
_HEADERS = {'A': 'Clip', 'E': 'Tenor', 'L': 'CP', 'Q': 'RFQ.T', 'R': 'RFQ.A'}
_SEPARATORS = re.compile(r'[\t\n\r\v\f\x1c-\x1e\x85\u2028\u2029]')


def _invalid_row(row, reason=None):
    # Parser errors can contain supplied business values. Never chain them.
    # A fixable gap names its fixed, value-free cause; anything else keeps the generic wording.
    detail = f': {reason}' if reason else ''
    failure = ImportFailure('INVALID_MANUAL_RECORD', f'Manual record requires confirmed literal inputs (row {row}){detail}.')
    failure.row, failure.reason = row, reason
    failure.__suppress_context__ = True
    return failure


# Fixed, value-free wording for data gaps an operator can fix in the sheet.
_REASONS = (
    ('Volume/Mo', 'Volume/Mo is blank or not a positive number'),
    ('initial premium', 'Prem.Init is blank or not a number'),
    ('final premium', 'Prem.Fin is blank or not a number'),
    ('Period needs', 'Tenor not recognised (use text such as Mar-27, Q2-27 or Mar-Dec27)'),
    ('RFQ.T and RFQ.A must', 'RFQ.T and RFQ.A (request and response times) are not valid times'),
    ('RFQ.T must', 'RFQ.T (request time) is not a valid time'),
    ('RFQ.A must', 'RFQ.A (response time) is not a valid time'),
    ('BBG Time must', 'BBG Time is not a valid time'),
    ('Unknown counterparty', 'CP is not one of the 15 panel counterparties'),
    ('Unconfirmed date', 'Date is blank or not a real date'),
)


def _reason(error):
    text = str(error)
    return next((label for key, label in _REASONS if key in text), None)


def _ranges(rows):
    spans, start, last = [], None, None
    for row in sorted(rows):
        if start is None:
            start = last = row
        elif row == last + 1:
            last = row
        else:
            spans.append((start, last))
            start = last = row
    if start is not None:
        spans.append((start, last))
    shown = ', '.join(str(a) if a == b else f'{a}-{b}' for a, b in spans[:8])
    return shown + (', …' if len(spans) > 8 else '')


_MONTH_FORMAT = re.compile(r'(\[\$-[0-9a-f]+\])?mmm{1,2}[-/ ]?y{2,4}')


def _month_tenor(cell, value):
    """Excel stores typed 'Mar-27' as 1-Mar-2027 formatted mmm-yy: accept exactly what is displayed."""
    if isinstance(value, (datetime, date)) and value.day == 1 and _MONTH_FORMAT.fullmatch((cell.number_format or '').lower()):
        return f'{value:%b}-{value:%y}'
    return value


def _present(value):
    return value is not None and (not isinstance(value, str) or bool(value.strip()))


def _literal(cell, row):
    value = cell.value
    if (cell.data_type in ('f', 'e') or isinstance(value, str)
            and (value.lstrip().startswith('=') or _SEPARATORS.search(value))):
        raise _invalid_row(row) from None
    return value


def _confirmed_day(value):
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    if isinstance(value, str):
        if re.fullmatch(r'\d{4}-\d{2}-\d{2}', value):
            return date.fromisoformat(value)
        if re.fullmatch(r'\d{2}/\d{2}/\d{4}', value):
            return datetime.strptime(value, '%d/%m/%Y').date()
    raise ValueError('Unconfirmed date')


def _record(raw, row_number):
    try:
        day = _confirmed_day(raw[2])
        raw[2] = day.isoformat()
        text = '\t'.join(_source_text(value, day) for value in raw)
        row, = parse_manual_records(text, year=day.year)
        if row['cp'] not in CANONICAL_CPS:
            raise ValueError('Unknown counterparty')
    except (ValueError, TypeError, OverflowError, DecimalException) as error:
        raise _invalid_row(row_number, _reason(error)) from None
    row.update(workbook_row=row_number, source_line=row_number)
    return row


def _reject_records_before_header(worksheet, header):
    if header <= 1:
        return
    for n, cells in enumerate(worksheet.iter_rows(min_row=1, max_row=header - 1,
                                                max_col=len(FIELDS)), 1):
        # CP labels and summary metrics are common above the raw table. Only a
        # complete literal record proves that selecting this header hides data.
        if not all(_present(cells[i].value) for i in (0, 2, 4, 7, 11, 16, 17)):
            continue
        try:
            _record([_literal(cell, n) for cell in cells], n)
        except ImportFailure:
            continue
        raise _invalid_row(n) from None


def _records(worksheet, header, last_row):
    context, records, fixable = None, [], []
    second_dealer = None
    # Do not trust a saved worksheet dimension to hide rows after a footer.
    worksheet.reset_dimensions()
    for n, cells in enumerate(worksheet.iter_rows(min_row=header + 1, max_row=last_row,
                                                max_col=len(FIELDS)), header + 1):
        if not any(_present(c.value) or c.data_type == 'f' for c in cells[11:]):
            if _present(cells[0].value):
                context = cells[:11]
            continue
        values = [_literal(cell, n) for cell in cells]
        second_dealer = None
        if _present(values[0]):
            context = cells[:11]
        elif context is not None and _present(values[1]) and not any(_present(v) for i, v in enumerate(values[:11]) if i != 1):
            # Two dealers can share one clip: a lone Dealer cell on a continuation row is that second dealer.
            second_dealer = str(values[1]).strip()[:40]
        elif any(_present(v) for v in values[:11]):
            fixable.append(_invalid_row(n, 'Row has Dealer/Date/Tenor details but no Clip number (add the Clip number or clear them)'))
            continue
        if context is None:
            raise _invalid_row(n) from None
        raw = [_literal(cell, n) for cell in context] + values[11:]
        raw[4] = _month_tenor(context[4], raw[4])
        try:
            records.append(_record(raw, n))
            if second_dealer:
                records[-1]['second_dealer'] = second_dealer
        except ImportFailure as failure:
            if getattr(failure, 'reason', None) is None:
                raise
            fixable.append(failure)
    if fixable:
        repeated = _repeated_round_note(records)
        if len(fixable) == 1 and repeated is None:
            raise fixable[0]
        groups = {}
        for failure in fixable:
            groups.setdefault(failure.reason, []).append(failure.row)
        detail = '; '.join(f'{reason}: {len(rows)} {"row" if len(rows) == 1 else "rows"} ({_ranges(rows)})'
                           for reason, rows in sorted(groups.items(), key=lambda item: -len(item[1])))
        count = len(fixable)
        message = f'{count} {"row needs" if count == 1 else "rows need"} fixing in the worksheet before import. {detail}.'
        raise ImportFailure('INVALID_MANUAL_RECORD', message + (f' Also: {repeated}' if repeated else '')) from None
    if not records:
        raise ImportFailure('INVALID_MANUAL_RECORD', 'No confirmed manual records were found.') from None
    return records


def _repeated_round_note(records):
    """Describe CP/structure repeats among the valid rows, or None; lets one report list every fix."""
    try:
        unique, _ = _deduplicate_records(records)
        group_records(unique)
    except DuplicateRoundError as duplicate:
        return _repeated_round_text(duplicate)
    except (ValueError, TypeError, OverflowError, DecimalException):
        return None
    return None


def _repeated_round_text(duplicate):
    return (f'Clips {", ".join(str(c) for c in duplicate.clips)} (rows {_ranges(duplicate.rows)}) repeat the same '
            'counterparty and structure inside one request round. Clips that share a counterparty RFQ.T time '
            'are treated as one round: give each RFQ its own RFQ.T, or remove the repeated rows.')


def _candidate(sheet_name, rows):
    identity = json.dumps({'adapter_version': ADAPTER_VERSION, 'sheet_name': sheet_name,
                           'manual_records': rows}, sort_keys=True, separators=(',', ':'), ensure_ascii=True)
    return {
        'candidate_id': hashlib.sha256(identity.encode('utf-8')).hexdigest(),
        'sheet_name': sheet_name, 'status': 'ready',
        # Header bridge only; downstream review owns structures and performance.
        'snapshot': {'date': rows[0]['business_date'], 'context': {'commodity': 'Brent (CO1)'},
                     'sent_at': {'value': min((r['requested_at'] for r in rows if r['requested_at']), default=None)},
                     'structures': [], 'responses': [], 'benchmarks': [], 'insights': []},
        'manual_records': rows, 'records': len(rows),
        'source_rows': [r['workbook_row'] for r in rows],
        'findings': [], 'provenance': {}, 'field_sources': {},
    }


def _deduplicate_records(records):
    """Skip exact source duplicates only; keep their physical row references."""
    seen, unique, duplicates = {}, [], []
    for row in records:
        semantic = {k: v for k, v in row.items() if k not in ('workbook_row', 'source_line', 'original_record', 'clip')}
        semantic['mandate_strike'] = row['original_record'].get('mandate_strike')
        signature = json.dumps(semantic, sort_keys=True, separators=(',', ':'))
        if signature in seen:
            duplicates.append(dict(workbook_row=row['workbook_row'], duplicate_of_row=seen[signature]))
        else:
            seen[signature] = row['workbook_row']
            unique.append(row)
    return unique, duplicates


def _header_help(grid, last_row):
    """Explain which required header labels are missing, using the closest row."""
    best_row, best_missing = None, list(_HEADERS.items())
    for n in range(1, min(HEADER_SCAN_ROWS, last_row) + 1):
        missing = [(col, label) for col, label in _HEADERS.items()
                   if grid.get(f'{col}{n}', {}).get('value') != label or grid[f'{col}{n}']['formula'] is not None]
        if len(missing) < len(best_missing):
            best_row, best_missing = n, missing
    expected = ', '.join(f'{label} (column {col})' for col, label in _HEADERS.items())
    if best_row is None or len(best_missing) == len(_HEADERS):
        return f'The selected worksheet has no supported manual header. Expected these labels in the first {HEADER_SCAN_ROWS} rows: {expected}.'
    found = ', '.join(f'{label} (column {col})' for col, label in best_missing)
    return f'Header row {best_row} is missing or has changed: {found}. Expected: {expected}.'


def extract_manual_workbook(path, limits=Limits(), sheet_name=None):
    """Extract the explicitly selected manual sheet without executing or importing it.

    A sole worksheet can be selected automatically. Every package member and
    every sheet's cell budget is checked before openpyxl opens the source.
    """
    package = Package(path, limits)
    grids = {}
    for sheet in package.sheets:
        grid = package.grid(sheet)
        if sheet_name is None or sheet.get('name') == sheet_name:
            grids[sheet.get('name')] = grid
    names = [sheet.get('name') for sheet in package.sheets]
    if sheet_name is None:
        if len(names) != 1:
            raise ImportFailure('SHEET_SELECTION_REQUIRED', 'Choose one manual worksheet explicitly.')
        sheet_name = names[0]
    if sheet_name not in names:
        raise ImportFailure('INVALID_SHEET_SELECTION', 'The selected worksheet is unavailable.')
    grid = grids[sheet_name]
    last_row = max((int(re.search(r'\d+$', ref)[0]) for ref in grid), default=0)
    if last_row > MAX_ROWS:
        raise ImportFailure('LIMIT_EXCEEDED', 'The manual worksheet exceeds the row limit.')
    header = next((n for n in range(1, min(HEADER_SCAN_ROWS, last_row) + 1)
                   if all(grid.get(f'{col}{n}', {}).get('value') == label
                          and grid[f'{col}{n}']['formula'] is None
                          for col, label in _HEADERS.items())), None)
    if header is None:
        raise ImportFailure('INVALID_MANUAL_LAYOUT', _header_help(grid, last_row))
    try:
        workbook = openpyxl.load_workbook(path, read_only=True, data_only=False,
                                          keep_links=False, keep_vba=False)
        try:
            if sheet_name not in [ws.title for ws in workbook.worksheets]:
                raise ImportFailure('INVALID_SHEET_SELECTION', 'The selected worksheet is unavailable.')
            _reject_records_before_header(workbook[sheet_name], header)
            records = _records(workbook[sheet_name], header, last_row)
        finally:
            workbook.close()
    except ImportFailure:
        raise
    except (ValueError, TypeError, KeyError, IndexError, OverflowError, DecimalException):
        raise ImportFailure('INVALID_PACKAGE', 'The workbook could not be read safely.') from None
    records, duplicate_rows = _deduplicate_records(records)
    try:
        groups = group_records(records)
    except DuplicateRoundError as duplicate:
        raise ImportFailure('INVALID_MANUAL_RECORD', _repeated_round_text(duplicate)) from None
    except (ValueError, TypeError, OverflowError, DecimalException):
        raise _invalid_row(records[-1]['workbook_row']) from None
    return {
        'contract_version': CONTRACT_VERSION, 'adapter_version': ADAPTER_VERSION,
        'mode': 'manual_log',
        'sheets': [{'name': name, 'type': 'manual_log' if name == sheet_name else 'reference'} for name in names],
        'candidates': [_candidate(sheet_name, rows) for rows in groups],
        'duplicate_source_rows': duplicate_rows,
        'can_commit': False,
    }
