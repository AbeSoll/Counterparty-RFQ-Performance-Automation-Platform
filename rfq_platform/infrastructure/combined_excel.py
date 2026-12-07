"""Append selected RFQ detail without resaving any existing worksheet or style.

The caller supplies the already generated clean-v2 report, never a template or
working workbook. Financial metrics belong to the saved report. Flexible inputs
belong to its populated daily sheets; standard inputs use the existing mapper.
"""
from __future__ import annotations

from collections.abc import Mapping
from copy import deepcopy
from decimal import Decimal
import os
from pathlib import Path, PurePosixPath
import re
import tempfile
import xml.etree.ElementTree as ET
from rfq_platform.infrastructure.safe_xml import fromstring as safe_fromstring
from zipfile import ZIP_DEFLATED, ZipFile

from release_workbook import (
    MAIN, DOCREL, REL, NS, ORIGINAL_MARKER, FEED_SHEET,
    _cell_text, _cells, _rows, _set_value, _sheet_part, _validated_report_metrics,
)
from rfq_platform.domain.counterparties import session_directory
from rfq_platform.domain.rules import canonical_cp_name, session_tenor_band_pairs
from workbook_values import excel_date, numeric, session_inputs, structure_blocks


_MAX_ROWS = 1_048_576
_COLS = tuple([chr(i) for i in range(65, 91)] + ['AA', 'AB', 'AC', 'AD'])
_CELL_REF = re.compile(r'(?<![A-Za-z0-9_!])(?P<col>\$?[A-Z]{1,3})(?P<abs>\$?)(?P<row>[1-9]\d*)(?![A-Za-z0-9_(])')
_HELPERS = {'FO_Checklist', 'TemplateFOComm', 'TemplateByDay', 'TemplateByDaily',
            'Live_Summary', 'Random', 'Order', FEED_SHEET, 'FlexiblePrototype'}


def _xml(data):
    # Do not expand entities in a package that is meant to be a generated report.
    if re.search(br'<!\s*(?:DOCTYPE|ENTITY)\b', data, re.I):
        raise ValueError('Combined RFQ report does not support XML entities')
    return safe_fromstring(data)


def _plans(payloads, metrics):
    if not isinstance(payloads, Mapping) or not payloads:
        raise ValueError('Combined RFQ report requires a nonempty saved selection')
    sessions, plans, exercises = [], [], set()
    for sid, payload in payloads.items():
        if not isinstance(payload, Mapping) or not isinstance(payload.get('session'), Mapping):
            raise ValueError('Combined RFQ payloads require session mappings')
        session = payload['session']
        if not isinstance(sid, str) or not sid.strip() or session.get('session_id') != sid:
            raise ValueError('Combined RFQ payload keys must match RFQ identifiers')
        responses = payload.get('approved_cps', {})
        if not isinstance(responses, Mapping):
            raise ValueError('Combined RFQ responses must be mappings')
        sequence = session.get('exercise_sequence', 1)
        sequence = 1 if sequence is None else sequence
        if isinstance(sequence, bool) or not isinstance(sequence, int) or sequence < 1:
            raise ValueError('Combined RFQ exercise sequences must be positive integers')
        exercise = (session.get('date'), sequence)
        if exercise in exercises:
            raise ValueError('Duplicate RFQ date/exercise_sequence in combined selection')
        exercises.add(exercise)
        snapshot = session.get('counterparty_snapshot')
        if snapshot is not None and not isinstance(snapshot, Mapping):
            raise ValueError('Combined RFQ counterparty snapshots must be mappings')
        panel = list(session_directory(session))
        if (any(not isinstance(cp, str) or not cp.strip() for cp in panel)
                or len({canonical_cp_name(cp) for cp in panel}) != len(panel)):
            raise ValueError('Combined RFQ panels require unique nonempty counterparties')
        approved = {}
        for cp, response in responses.items():
            name = canonical_cp_name(cp)
            if name not in {canonical_cp_name(p) for p in panel} or name in approved:
                raise ValueError('Combined RFQ responses must belong to the selected frozen panel')
            if not isinstance(response, Mapping):
                raise ValueError('Combined RFQ responses must be mappings')
            approved[name] = response
        flexible = session.get('structure_schema_version', 1) == 2
        if flexible:
            from rfq_platform.domain.structures import validate_request
            _, structures = validate_request(session.get('delivery_periods'), session.get('requested_structures'))
            blocks = [{'header_row': 17 + i * max(15, len(panel)), 'structure': s}
                      for i, s in enumerate(structures)]
        else:
            from excel_writer import DEFAULT_STRUCTURE_BLOCKS
            pairs = session_tenor_band_pairs(session)
            if not pairs:
                raise ValueError('Combined RFQ report requires requested structures')
            active = {(p['tenor'].lower(), numeric(p['band'])) for p in pairs}
            blocks = [b for b in structure_blocks(session, DEFAULT_STRUCTURE_BLOCKS)
                      if (b['tenor'].lower(), numeric(b['band'])) in active]
            if len(blocks) != len(active):
                raise ValueError('Combined RFQ report cannot omit requested structures')
        sessions.append((session, responses))
        plans.append(dict(session=session, approved=approved, panel=panel, blocks=blocks,
                          flexible=flexible, sequence=sequence))
    validated, label = _validated_report_metrics(sessions, metrics)
    count = sum(len(p['panel']) * len(p['blocks']) for p in plans)
    if not count:
        raise ValueError('No counterparties remain in the combined RFQ selection')
    if 16 + count > _MAX_ROWS:
        raise ValueError('All RFQs exceeds the Excel worksheet row limit; select fewer RFQs')
    return sorted(plans, key=lambda p: (p['session']['date'], p['sequence'], p['session']['session_id'])), validated, label, count


def _source_package(path, plans, metrics, label):
    with ZipFile(path) as archive:
        infos = archive.infolist()
        names = [i.filename for i in infos]
        if len(names) != len(set(names)):
            raise ValueError('Combined RFQ report contains duplicate ZIP parts')
        for info in infos:
            name = info.filename
            if (name.startswith('/') or '\\' in name or ':' in name
                    or '..' in PurePosixPath(name).parts or info.flag_bits & 1
                    or 'vbaproject' in name.casefold() or name.startswith('xl/externalLinks/')):
                raise ValueError('Combined RFQ report contains an unsafe package part')
        parts = {i.filename: archive.read(i) for i in infos}
        comment = archive.comment
    for name, data in parts.items():
        if name.endswith(('.xml', '.rels')):
            _xml(data)
    book = _xml(parts['xl/workbook.xml'])
    rels = _xml(parts['xl/_rels/workbook.xml.rels'])
    markers = [n for n in book.findall('s:definedNames/s:definedName', NS)
               if n.get('name') == ORIGINAL_MARKER]
    if (len(markers) != 1 or markers[0].get('localSheetId') is not None
            or (markers[0].text or '').strip() != '1'):
        raise ValueError('Combined RFQ report requires the clean_v2 original layout')
    sheets = book.findall('s:sheets/s:sheet', NS)
    sheet_names = [s.get('name', '') for s in sheets]
    if (len({n.casefold() for n in sheet_names}) != len(sheets)
            or 'all rfqs' in {n.casefold() for n in sheet_names}
            or len({s.get('sheetId') for s in sheets}) != len(sheets)
            or len({r.get('Id') for r in rels}) != len(rels)):
        raise ValueError('Combined RFQ report contains duplicate worksheet metadata')
    if any(r.get('TargetMode') == 'External' for r in rels):
        raise ValueError('Combined RFQ report must not contain external workbook relationships')
    paths = {name: _sheet_part(book, rels, name, parts) for name in sheet_names}
    if len(set(paths.values())) != len(paths):
        raise ValueError('Combined RFQ report worksheets must use separate parts')
    strings = []
    if 'xl/sharedStrings.xml' in parts:
        strings = [''.join(t.text or '' for t in si.findall('.//s:t', NS))
                   for si in _xml(parts['xl/sharedStrings.xml'])]
    feed = _rows(_xml(parts[paths[FEED_SHEET]]))
    def feed_text(ref, row):
        return _cell_text(_cells(feed[row])[ref], strings)
    if (feed_text('B7', 7) != ', '.join(metrics['selected_session_ids'])
            or feed_text('B5', 5) != str(metrics['session_count'])
            or feed_text('B2', 2) != label):
        raise ValueError('Combined RFQ workbook metadata does not match the saved report selection')
    if 'Live_Summary' not in paths:
        raise ValueError('Combined RFQ report requires its existing Live_Summary')
    allowed = set(_HELPERS)
    from datetime import date
    for plan in plans:
        session = plan['session']
        day = date.fromisoformat(session['date'])
        base = f"{day.day} {day.strftime('%b')} {day.strftime('%y')}"
        if plan['flexible']:
            candidates = [base if plan['sequence'] == 1 else base + f" RFQ{plan['sequence']}"]
        else:
            from excel_writer import rfq_sheet_name
            candidates = [rfq_sheet_name(session)]
            if plan['sequence'] == 1:
                candidates += [base, base.replace(' ', '_')]
        matches = [n for n in candidates if n in paths]
        if len(matches) != 1:
            raise ValueError('Combined RFQ selection requires exactly one generated daily sheet per RFQ')
        plan['source'] = _xml(parts[paths[matches[0]]])
        plan['rows'] = _rows(plan['source'])
        allowed.add(matches[0])
        allowed.update((day.strftime('%b_%y'), day.strftime('%b %y'),
                        f"Quotes_{session['date'].replace('-', '')}_{plan['sequence']}"))
    if set(sheet_names) - allowed:
        raise ValueError('Combined RFQ report contains a worksheet outside the saved selection')
    return infos, parts, comment, book, rels, strings


def _format_style(styles, base, kind):
    xfs = styles.find('s:cellXfs', NS)
    formats = {n.get('numFmtId'): n.get('formatCode', '').lower()
               for n in styles.findall('s:numFmts/s:numFmt', NS)}
    formats.update({'2': '0.00', '4': '#,##0.00', '14': 'mm-dd-yy',
                    '21': 'h:mm:ss', '22': 'm/d/yy h:mm', '46': '[h]:mm:ss'})
    def matches(xf):
        code = formats.get(xf.get('numFmtId'), '')
        if kind == 'datetime':
            return all(token in code for token in ('d', 'y', 'h', 'mm', 'ss'))
        if kind == 'date':
            return 'd' in code and 'y' in code and 'h' not in code
        return bool(re.search(r'0\.00(?!0)', code))
    base = int(base)
    if not 0 <= base < len(xfs):
        raise ValueError('Combined RFQ source has an invalid cell style')
    if matches(xfs[base]):
        return str(base)
    candidates = [i for i, xf in enumerate(xfs) if matches(xf)]
    # Prefer an existing format variant of the original body style, preserving
    # its font, fill, border and alignment. Never append to styles.xml here.
    def distance(i):
        original, candidate = deepcopy(xfs[base]), deepcopy(xfs[i])
        for xf in (original, candidate):
            for name in ('numFmtId', 'applyNumberFormat'):
                xf.attrib.pop(name, None)
        return (ET.tostring(original) != ET.tostring(candidate),
                sum(xfs[base].get(k) != xfs[i].get(k) for k in ('fontId', 'fillId', 'borderId')), i)
    if candidates and distance(min(candidates, key=distance))[0] is False:
        return str(min(candidates, key=distance))
    # Standard daily tabs may contain clock-only formats. Add a format variant
    # for the new sheet without changing any existing style or its index.
    code = {'date': 'dd/mm/yyyy', 'datetime': 'dd/mm/yyyy hh:mm:ss', 'money': '0.00'}[kind]
    formats_node = styles.find('s:numFmts', NS)
    if formats_node is None:
        raise ValueError('Combined RFQ source requires its original number formats')
    fmt_id = next((n.get('numFmtId') for n in formats_node if n.get('formatCode') == code), None)
    if fmt_id is None:
        fmt_id = str(max([163] + [int(n.get('numFmtId')) for n in formats_node]) + 1)
        ET.SubElement(formats_node, f'{{{MAIN}}}numFmt', numFmtId=fmt_id, formatCode=code)
        formats_node.set('count', str(len(formats_node)))
    variant = deepcopy(xfs[base])
    variant.set('numFmtId', fmt_id)
    variant.set('applyNumberFormat', '1')
    xfs.append(variant)
    xfs.set('count', str(len(xfs)))
    return str(len(xfs) - 1)


def _extended_styles(original, styles):
    """Append only new format variants; retain every original style byte."""
    before = _xml(original)
    result = original
    for local in ('numFmts', 'cellXfs'):
        old, new = before.find('s:' + local, NS), styles.find('s:' + local, NS)
        if len(old) == len(new):
            continue
        for child in list(new)[len(old):]:
            result = _append(result, local, child)
        pattern = rb'(<(?:[\w]+:)?' + local.encode() + rb'\b[^>]*\bcount=")[0-9]+(")'
        result, count = re.subn(pattern, lambda m: m[1] + str(len(new)).encode() + m[2], result, count=1)
        if count != 1:
            raise ValueError('Combined RFQ source has invalid style counts')
    return result


def _translate_formula(formula, mapping, old_start, old_end):
    def replace(match):
        row = int(match['row'])
        if row not in mapping:
            if old_start <= row <= old_end:
                raise ValueError('Combined RFQ formula references an excluded counterparty row')
            return match[0]
        return match['col'] + match['abs'] + str(mapping[row])
    # A1-like literal text must remain literal, and explicit cross-sheet links
    # still refer to the unchanged original sheet. Absolute block rows move too.
    chunks = re.split(r'("(?:[^"]|"")*")', formula)
    return ''.join(chunk if i % 2 else _CELL_REF.sub(replace, chunk)
                   for i, chunk in enumerate(chunks))


def _copy_cell(cell, ref, mapping, start, end, strings):
    result = deepcopy(cell) if cell is not None else ET.Element(f'{{{MAIN}}}c')
    result.set('r', ref)
    formula = result.find('s:f', NS)
    if formula is not None:
        if formula.attrib:
            raise ValueError('Combined RFQ source contains an unsupported shared/array formula')
        formula.text = _translate_formula(formula.text or '', mapping, start, end)
        for cached in result.findall('s:v', NS):
            result.remove(cached)
        result.attrib.pop('t', None)
    elif result.get('t') == 's':
        _set_value(result, _cell_text(result, strings))
    elif result.get('t', 'n') == 'n' and result.find('s:v', NS) is not None:
        value = result.findtext('s:v', namespaces=NS)
        if value is not None and not Decimal(value).is_finite():
            raise ValueError('Combined RFQ numeric cells must be finite')
    return result


def _worksheet(plans, metrics, parts, strings, date1904, count):
    prototype = plans[0]['source']
    styles = _xml(parts['xl/styles.xml'])
    root = ET.Element(f'{{{MAIN}}}worksheet')
    ET.SubElement(root, f'{{{MAIN}}}dimension', ref=f'A1:AE{16 + count}')
    views = ET.SubElement(root, f'{{{MAIN}}}sheetViews')
    view = ET.SubElement(views, f'{{{MAIN}}}sheetView', workbookViewId='0', showGridLines='0')
    ET.SubElement(view, f'{{{MAIN}}}pane', ySplit='16', topLeftCell='A17', activePane='bottomLeft', state='frozen')
    ET.SubElement(view, f'{{{MAIN}}}selection', pane='bottomLeft', activeCell='A17', sqref='A17')
    sheet_format = prototype.find('s:sheetFormatPr', NS)
    if sheet_format is not None:
        root.append(deepcopy(sheet_format))
    cols = ET.SubElement(root, f'{{{MAIN}}}cols')
    definitions = prototype.findall('s:cols/s:col', NS)
    for i in range(1, 32):
        source = next((c for c in definitions if int(c.get('min')) <= i <= int(c.get('max'))), None)
        attrs = dict(source.attrib) if source is not None else {'width': '12', 'customWidth': '1'}
        attrs.update(min=str(i), max=str(i))
        if i in (3, 17, 18, 31):
            attrs.update(width=str(15 if i == 3 else 23 if i in (17, 18) else 30), customWidth='1')
            attrs.pop('hidden', None)
        ET.SubElement(cols, f'{{{MAIN}}}col', attrs)
    data = ET.SubElement(root, f'{{{MAIN}}}sheetData')
    header_rows = plans[0]['rows']
    for number, text in ((1, 'All RFQs'), (2, metrics['period_label'])):
        row = ET.SubElement(data, f'{{{MAIN}}}row', r=str(number))
        original = _cells(header_rows[number]).get(f'A{number}') if number in header_rows else None
        cell = deepcopy(original) if original is not None else ET.Element(f'{{{MAIN}}}c', r=f'A{number}')
        _set_value(cell, text)
        row.append(cell)
    for number in (15, 16):
        if number not in header_rows:
            raise ValueError('Combined RFQ source requires original header rows 15 and 16')
        row = deepcopy(header_rows[number])
        for cell in list(row):
            if re.sub(r'\d+', '', cell.get('r', '')) not in _COLS:
                row.remove(cell)
        extra = ET.SubElement(row, f'{{{MAIN}}}c', r=f'AE{number}',
                              s=_cells(header_rows[number]).get(f'L{number}').get('s', '0'))
        _set_value(extra, 'RFQ ID' if number == 16 else None)
        data.append(row)
    following = 17
    for plan in plans:
        session, panel, blocks = plan['session'], plan['panel'], plan['blocks']
        if not panel:
            continue
        updates = {}
        if not plan['flexible']:
            dynamic = [{**b, 'header_row': following + i * len(panel)} for i, b in enumerate(blocks)]
            cps = [canonical_cp_name(cp) for cp in panel]
            updates = session_inputs(session, plan['approved'], dynamic, cps,
                                     {cp: i for i, cp in enumerate(cps)}, date1904=date1904)
        for block in blocks:
            start, end = following, following + len(panel) - 1
            old = block['header_row']
            old_end = old + (max(15, len(panel)) if plan['flexible'] else 15) - 1
            source_header = _cells(plan['rows'][old])
            source_rows = {n: _cells(plan['rows'][n]) for n in range(old, old_end + 1) if n in plan['rows']}
            lookup = {}
            for n, cells in source_rows.items():
                cp_cell = cells.get(f'L{n}')
                cp = canonical_cp_name(_cell_text(cp_cell, strings)) if cp_cell is not None else ''
                if cp:
                    if cp in lookup:
                        raise ValueError('Combined RFQ daily source contains duplicate counterparty rows')
                    lookup[cp] = n
            selected_rows = []
            for i, cp in enumerate(panel):
                source_number = old + i if plan['flexible'] else lookup.get(canonical_cp_name(cp))
                if plan['flexible'] and lookup.get(canonical_cp_name(cp)) != source_number:
                    raise ValueError('Flexible RFQ daily row order must match its frozen counterparty snapshot')
                selected_rows.append(source_number)
            mapping = {n: start + i for i, n in enumerate(selected_rows) if n is not None}
            mapping.update({old: start, old_end: end})
            for i, cp in enumerate(panel):
                number, source_number = start + i, selected_rows[i]
                cells = source_rows.get(source_number, {})
                # Unknown standard CPs take only styles from the original body.
                style_number = source_number if source_number is not None else old + min(i, 14)
                style_cells = source_rows.get(style_number, source_header)
                row_attrs = dict(plan['rows'].get(style_number, plan['rows'][old]).attrib)
                row_attrs.update(r=str(number), spans='1:31')
                row_attrs.pop('hidden', None)
                row = ET.SubElement(data, f'{{{MAIN}}}row', row_attrs)
                row_mapping = {**mapping, **({source_number: number} if source_number is not None else {})}
                for col in _COLS:
                    source_cell = (source_header.get(f'{col}{old}') if col in _COLS[:11]
                                   else cells.get(f'{col}{source_number}'))
                    cell = _copy_cell(source_cell, f'{col}{number}', row_mapping, old, old_end, strings)
                    style = style_cells.get(f'{col}{style_number}')
                    if source_cell is None and style is not None:
                        cell.set('s', style.get('s', '0'))
                    update_ref = f'{col}{start if col in _COLS[:11] else number}'
                    if update_ref in updates:
                        kind, value = updates[update_ref]
                        _set_value(cell, Decimal(value) if kind == 'n' and value is not None else value)
                    if col == 'C':
                        _set_value(cell, Decimal(excel_date(session['date'], date1904)))
                        cell.set('s', _format_style(styles, cell.get('s', '0'), 'date'))
                    elif col == 'L':
                        _set_value(cell, cp)
                    elif col in ('Q', 'R'):
                        if not plan['flexible']:
                            value = updates.get(f'{col}{number}', ('n', None))[1]
                            _set_value(cell, Decimal(excel_date(session['date'], date1904)) + Decimal(value)
                                       if value is not None else None)
                        cell.set('s', _format_style(styles, cell.get('s', '0'), 'datetime'))
                    elif col in ('D', 'G', 'I', 'J', 'M', 'N', 'O', 'S', 'T', 'U'):
                        cell.set('s', _format_style(styles, cell.get('s', '0'), 'money'))
                    if col in ('S', 'T', 'W'):
                        _set_value(cell, None)
                        formula = {'S': f'IF(OR(N{number}="",I${start}=""),"",N{number}-I${start})',
                                   'T': f'IF(N{number}="","",N{number}-MIN(N${start}:N${end}))',
                                   'W': f'IF(OR(R{number}="NA",R{number}="",Q{number}=""),"",IF(R{number}<Q{number},"",R{number}-Q{number}))'}[col]
                        ET.SubElement(cell, f'{{{MAIN}}}f').text = formula
                    row.append(cell)
                identity = ET.SubElement(row, f'{{{MAIN}}}c', r=f'AE{number}',
                                         s=row.find(f"s:c[@r='L{number}']", NS).get('s', '0'))
                _set_value(identity, session['session_id'])
            following = end + 1
    ET.SubElement(root, f'{{{MAIN}}}autoFilter', ref=f'A16:AE{following - 1}')
    original_merges = prototype.findall('s:mergeCells/s:mergeCell', NS)
    if original_merges:
        merges = ET.SubElement(root, f'{{{MAIN}}}mergeCells')
        for merge in original_merges:
            bounds = re.findall(r'[A-Z]+(\d+)', merge.get('ref', ''))
            if bounds and all(int(n) in (15, 16) for n in bounds):
                merges.append(deepcopy(merge))
        merges.set('count', str(len(merges)))
    return ET.tostring(root, encoding='utf-8', xml_declaration=True), _extended_styles(parts['xl/styles.xml'], styles)


def _append(data, local, child):
    root = _xml(data)
    namespace = root.tag.split('}', 1)[0][1:] if root.tag.startswith('{') else ''
    # OPC metadata readers reject prefixed Override/Relationship elements even
    # though a generic XML reader accepts them. Inherit the original default
    # namespace and retain every original package byte.
    element = deepcopy(child)
    if namespace and element.tag.startswith('{' + namespace + '}'):
        for node in element.iter():
            if node.tag.startswith('{' + namespace + '}'):
                node.tag = node.tag.split('}', 1)[1]
        opening = re.search(rb'<(?![!?])[^>]+>', data)[0]
        if b'xmlns="' + namespace.encode() + b'"' not in opening:
            element.set('xmlns', namespace)
    raw = ET.tostring(element, encoding='utf-8')
    closing = re.compile(rb'</(?:[\w]+:)?' + local.encode() + rb'\s*>')
    matches = list(closing.finditer(data))
    if len(matches) != 1:
        raise ValueError('Combined RFQ package metadata has unsupported markup')
    match = matches[0]
    return data[:match.start()] + raw + data[match.start():]


def attach_combined_sheet(output_path, payloads, report_metrics):
    """Atomically append All RFQs, returning the supplied path unchanged in type.

    Existing worksheets, theme, feed, summary and calculation parts are copied
    byte for byte. New number-format variants are appended without modifying
    existing style definitions or indices.
    """
    plans, metrics, label, count = _plans(payloads, report_metrics)
    path = Path(output_path)
    if path.is_symlink() or not path.is_file() or path.suffix.lower() != '.xlsx':
        raise ValueError('Combined RFQ attachment requires an existing generated XLSX output')
    temporary = None
    try:
        infos, parts, comment, book, rels, strings = _source_package(path, plans, metrics, label)
        date1904 = any(n.get('date1904') in ('1', 'true') for n in book.findall('s:workbookPr', NS))
        worksheet, styles = _worksheet(plans, metrics, parts, strings, date1904, count)
        number = 1 + max((int(m[1]) for name in parts
                          if (m := re.fullmatch(r'xl/worksheets/sheet(\d+)\.xml', name))), default=0)
        part = f'xl/worksheets/sheet{number}.xml'
        existing_rids = {r.get('Id') for r in rels}
        rid_number = 1
        while f'rId{rid_number}' in existing_rids:
            rid_number += 1
        rid = f'rId{rid_number}'
        sheet_id = 1 + max(int(s.get('sheetId')) for s in book.findall('s:sheets/s:sheet', NS))
        sheet = ET.Element(f'{{{MAIN}}}sheet', name='All RFQs', sheetId=str(sheet_id))
        sheet.set(f'{{{DOCREL}}}id', rid)
        updates = {
            'xl/styles.xml': styles,
            'xl/workbook.xml': _append(parts['xl/workbook.xml'], 'sheets', sheet),
            'xl/_rels/workbook.xml.rels': _append(parts['xl/_rels/workbook.xml.rels'], 'Relationships',
                ET.Element(f'{{{REL}}}Relationship', Id=rid, Type=DOCREL + '/worksheet', Target=f'worksheets/sheet{number}.xml')),
            '[Content_Types].xml': _append(parts['[Content_Types].xml'], 'Types',
                ET.Element('{http://schemas.openxmlformats.org/package/2006/content-types}Override',
                           PartName='/' + part, ContentType='application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml')),
        }
        mode = path.stat().st_mode
        with tempfile.NamedTemporaryFile(prefix=f'.{path.name}.', suffix='.tmp', dir=path.parent, delete=False) as stream:
            temporary = Path(stream.name)
            with ZipFile(stream, 'w') as target:
                target.comment = comment
                for info in infos:
                    target.writestr(info, updates.get(info.filename, parts[info.filename]))
                target.writestr(part, worksheet, compress_type=ZIP_DEFLATED)
            stream.flush()
            os.fsync(stream.fileno())
        temporary.chmod(mode)
        os.replace(temporary, path)
        temporary = None
        return output_path
    except (KeyError, ET.ParseError) as exc:
        raise ValueError('Combined RFQ report has missing or invalid clean package metadata') from exc
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)
