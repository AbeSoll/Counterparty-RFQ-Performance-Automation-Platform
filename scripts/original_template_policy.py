"""Data-free export baseline retaining the reviewed original workbook formatting.

Only public cells authored from this specification are overlaid on the original
format grid. Source values, formulas, caches, names, objects and relationships
are never copied. Original theme/style parts are retained after format-only
review, not reconstructed by a spreadsheet-library round trip.
"""
from __future__ import annotations

import argparse
from copy import deepcopy
import hashlib
import io
import json
from pathlib import Path
import re
from decimal import Decimal
import sys
import xml.etree.ElementTree as ET
import zipfile

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts.repaired_template_policy import FILES, HEADERS, PANEL, letter, daily_cells, specification as v1_spec
from scripts.sanitize_release_templates import (
    MAIN, REL, DOCREL, CONTENT, _parts, _model, _normalize, _parse, _xml,
    _layout as _safe_layout, _coordinate, _value, _fail,
)

MARKER = 'RFQ_ORIGINAL_LAYOUT_V2'
DATA_SHEET = 'RFQ_Report_Data'
CP_COLUMNS = ('C', 'D', 'E', 'F', 'G', 'H', 'I', 'J', 'L', 'M', 'N', 'O', 'P', 'Q', 'R')
ROWS = {14: 'Against BBG', 15: 'Against Best', 16: 'Responsiveness',
        17: '# of quotes', 18: '# best quote', 19: 'BBG rank',
        20: 'Best rank', 21: 'Weighted score', 22: 'RANK'}
SOURCE_HASHES = (
    '0e26e5a966bd6e54ebd96cc94330d868d11dd9a7f62bcf2a13c9bbf83ad9f000',
    '536d515dfaa590dc5c8570f1e034777e5b1e3ce05c37db55357c25cc75243b4d',
)
FORMAT_HASHES = (
    ('0570b01974643dc6ff3a08b5cac9a688ea4626aabcca017037a6d1a80caafe55',
     '0c8f48efbaa9f9470fd12aea56b8b7f992d43343c84808b46a0d1738ca46c7ab'),
    ('538ef349fadc720f42c38721971611411b0b5be010bdf93a55e3b9c3ee353dbd',
     '0c8f48efbaa9f9470fd12aea56b8b7f992d43343c84808b46a0d1738ca46c7ab'),
)
LAYOUT_HASHES = (
    dict(zip(('FO_Checklist', 'TemplateFOComm', 'TemplateByDay', 'Live_Summary', 'Random', 'Order', DATA_SHEET), (
        '5db2b0bc7370e29a7ca2c87e31fbd8eb77eba8b2e091a3da72dde0eb8b020a24',
        'c227e1362029fd5fdf183d46aa597097f6a614b485871ef718b64ff4d27cacdd',
        'a74284f37dd2201a3b467d78ce3af53fbbbc747a43ab3e21d424b650f617b79b',
        '43d7288ca229caf4f1eb3b358ee2531c1e0b4f9d15fbc156353416dc4f902578',
        'eda845c2229f388f029b1c937179425a983311bc7863acbffb05455be818156b',
        'f4bc669876bf4038825b40ed892b0ba7e55ebc8b0b3096aa8cfcaa0a307c3d76',
        '77f564d34bd9921ab462bff2432b93885bb167a35136898c78b4e7a740ff3f6b'))),
    dict(zip(('FO_Checklist', 'TemplateFOComm', 'TemplateByDay', 'Live_Summary', 'Random', 'Order', DATA_SHEET, 'FlexiblePrototype'), (
        'b48260e9db456ee886d7c557309dbc450445f63748f82442f7cf0385e286bf3e',
        'a14ae00a2ba1af8ce1337963e7546b0ed6e25720c94c01b7ea7fa19248a201b2',
        'e533726db5157946b82a1a1620accb1b49a8655a463e52e46f256c3dd7b18428',
        'dbe09214199bb04a471fab7f838c4f1f064417a748fe082f7583688dad042620',
        '59f4e8d26f9ba84af34d7d8254511eb9f0afee394b35b16a4fb85780b9bae8e7',
        'c12c8c4ad98e6798ebb3c8066f1159f2507713e15d8276a55b04122220f636ab',
        'f4d4f236ceaebf52449b275b73e77c445aae221e83a521cc60db08a69eeb762e',
        'e533726db5157946b82a1a1620accb1b49a8655a463e52e46f256c3dd7b18428'))),
)


def _layout(node):
    node = deepcopy(node)
    # Font-descent is an optional Office extension, not an unqualified OOXML
    # property. Dropping this rendering hint avoids invalidating normal readers;
    # actual font, row height and column dimensions remain unchanged.
    for item in node.iter():
        for key in list(item.attrib):
            if key.rsplit('}', 1)[-1] == 'dyDescent':
                del item.attrib[key]
    return _safe_layout(node)


def specification(flexible=False):
    daily = daily_cells()
    daily.update({ref: ('s', label) for ref, label in {
        'A1': 'DONE', 'C3': 'CP', 'D2': 'ISDA CP', 'N2': 'NON-ISDA CP',
        'C4': 'Against BBG', 'C5': 'Against Best', 'C6': 'Responsiveness',
        'C7': '# of quotes', 'C8': 'RANK', 'B9': 'Active Mandate',
        'A10': 'VD', 'C10': '# best quote', 'A11': 'TODAY',
        'I14': 'don’t put NA', 'L14': 'list', 'M14': 'don’t put NA',
        'N14': 'don’t put NA', 'O14': 'NA = no swap recorded', 'P14': 'list',
        'R14': 'NA = no response', 'C15': 'Mandate', 'H15': 'BBG', 'O15': 'ATM',
        'S15': 'Competitiveness', 'V15': 'Elasticity', 'W15': 'Respnsvness',
        'X15': 'Trade ID', 'A16': 'Clip', 'B16': 'Dealer', 'C16': 'Date',
        'D16': 'Strike', 'E16': 'Tenor', 'F16': 'Volume/Mo', 'G16': 'Prem',
        'H16': 'Strike', 'I16': 'Prem', 'J16': 'Swap', 'K16': 'Time',
        'L16': 'CP', 'M16': 'Prem.Init', 'N16': 'Prem.Fin', 'O16': 'Swap',
        'P16': 'Type', 'Q16': 'RFQ.T', 'R16': 'RFQ.A', 'S16': 'vs BBG',
        'T16': 'vs Best', 'U16': 'vs Mand',
    }.items()})
    live = {'B2': ('s', 'Selected RFQs'), 'B3': ('s', 'Ranking status'),
            'B4': ('s', 'System export snapshot. Update RFQs in the application and export again.'),
            'B13': ('s', 'CP'), 'C12': ('s', 'ISDA CP'), 'N12': ('s', 'NON-ISDA CP')}
    live.update({f'B{r}': ('s', label) for r, label in ROWS.items()})
    live.update({f'{c}13': ('s', cp) for c, cp in zip(CP_COLUMNS, PANEL)})
    feed = v1_spec()[DATA_SHEET]
    feed['A1'] = ('s', MARKER)
    sheets = {
        'FO_Checklist': {'C3': ('s', 'Dealer'), 'D3': ('s', 'CP'), 'E3': ('s', 'Date')},
        'TemplateFOComm': {k: v for k, v in daily.items() if _coordinate(k)[1] <= 16},
        'TemplateByDay': daily, 'Live_Summary': live, 'Random': {}, 'Order': {},
        DATA_SHEET: feed,
    }
    if flexible:
        sheets['FlexiblePrototype'] = deepcopy(daily)
    return sheets


def _zip(parts):
    stream = io.BytesIO()
    with zipfile.ZipFile(stream, 'w', zipfile.ZIP_DEFLATED) as archive:
        for path, data in sorted(parts.items()):
            info = zipfile.ZipInfo(path, date_time=(1980, 1, 1, 0, 0, 0))
            info.compress_type = zipfile.ZIP_DEFLATED
            archive.writestr(info, data)
    return stream.getvalue()


def _layout_digest(doc):
    skeleton = deepcopy(doc)
    for cell in skeleton.findall('.//{*}c'):
        cell[:] = []
        cell.attrib.pop('t', None)
    return hashlib.sha256(_xml(skeleton)).hexdigest()


def has_marker(parts):
    return any(n.get('name') == MARKER and n.text == '1'
               for n in _parse(parts['xl/workbook.xml']).findall('.//{*}definedName'))


def canonicalize(data, flexible=False):
    """Independently verify public content and cleared original-format parts."""
    parts = _parts(data)
    book, sheets, strings = _model(parts)
    expected = specification(flexible)
    if strings or [n for n, _ in sheets] != list(expected) or not has_marker(parts):
        _fail('Original-format template does not match the public contract')
    if (book.attrib or [n.tag.rsplit('}', 1)[-1] for n in book] != ['sheets', 'definedNames', 'calcPr']
            or book.find(f'{{{MAIN}}}calcPr').attrib != dict(calcId='0', fullCalcOnLoad='1', forceFullCalc='1', calcMode='auto')):
        _fail('Unexpected original-format workbook metadata')
    for index, sheet in enumerate(book.find(f'{{{MAIN}}}sheets'), 1):
        name = list(expected)[index-1]
        if sheet.attrib != dict(name=name, sheetId=str(index), state='hidden' if name == DATA_SHEET else 'visible',
                                **{f'{{{DOCREL}}}id': f'rId{index}'}):
            _fail('Unexpected original-format worksheet metadata')
    names = book.findall('.//{*}definedName')
    if len(names) != 1 or names[0].attrib != {'name': MARKER} or names[0].text != '1':
        _fail('Unexpected original-format workbook name')
    allowed = {'xl/styles.xml', 'xl/theme/theme1.xml', 'xl/workbook.xml',
               'xl/_rels/workbook.xml.rels', '_rels/.rels', '[Content_Types].xml'} | {
                   f'xl/worksheets/sheet{i}.xml' for i in range(1, len(expected)+1)}
    if set(parts) != allowed:
        _fail('Unexpected original-format template package carrier')
    for part, digest in zip(('xl/styles.xml', 'xl/theme/theme1.xml'), FORMAT_HASHES[int(flexible)]):
        if hashlib.sha256(parts[part]).hexdigest() != digest:
            _fail('Original formatting differs from the reviewed baseline')
    for name, doc in sheets:
        if _layout_digest(doc) != LAYOUT_HASHES[int(flexible)][name]:
            _fail('Unreviewed original-format layout or metadata payload')
        actual, seen = {}, set()
        for cell in doc.findall('.//{*}c'):
            ref = cell.get('r'); _coordinate(ref)
            if ref in seen or set(cell.attrib)-{'r', 's', 't'}:
                _fail('Invalid original-format template cell')
            seen.add(ref)
            if cell.get('t') not in (None, 'inlineStr'):
                _fail('Unexpected template cell type')
            if any(n.tag.rsplit('}', 1)[-1] not in {'c', 'f', 'v', 'is', 't'} for n in cell.iter()):
                _fail('Unexpected template cell payload')
            if any(n.attrib for n in cell.iter() if n is not cell):
                _fail('Unexpected template cell payload attributes')
            f = cell.find(f'{{{MAIN}}}f')
            if f is not None:
                if f.attrib or cell.find(f'{{{MAIN}}}v') is not None:
                    _fail('Template formulas cannot carry old caches')
                actual[ref] = ('f', f.text)
            else:
                kind, value = _value(cell, strings)
                if value not in (None, ''):
                    actual[ref] = (kind, value)
        if actual != expected[name]:
            _fail('Unexpected original-format template contents or formulas')
        for node in doc:
            tag = node.tag.rsplit('}', 1)[-1]
            if tag in {'sheetPr', 'dimension', 'sheetViews', 'sheetFormatPr', 'cols',
                       'mergeCells', 'printOptions', 'pageMargins', 'pageSetup'}:
                _layout(node)
            elif tag not in {'sheetData', 'sheetProtection', 'autoFilter', 'conditionalFormatting'}:
                _fail('Unreviewed template worksheet feature')
        for rule in doc.findall(f'{{{MAIN}}}conditionalFormatting'):
            if any(n.tag.rsplit('}', 1)[-1] not in {'conditionalFormatting', 'cfRule', 'colorScale', 'cfvo', 'color'}
                   or (n.text or '').strip() for n in rule.iter()):
                _fail('Unreviewed conditional-formatting payload')
            if any(n.get('type') not in {'min', 'max'} or 'val' in n.attrib for n in rule.findall('.//{*}cfvo')):
                _fail('Unreviewed conditional-formatting threshold')
        # Relationship-bearing objects and original history links never survive.
        for node in doc.iter():
            if any(k.startswith('{'+DOCREL+'}') for k in node.attrib):
                _fail('Unexpected original-format worksheet relationship')
        for tag in ('hyperlinks', 'drawing', 'legacyDrawing', 'extLst', 'headerFooter', 'tableParts', 'dataValidations'):
            if doc.find(f'{{{MAIN}}}{tag}') is not None:
                _fail('Unreviewed template feature')
    links = _parse(parts['xl/_rels/workbook.xml.rels'])
    expected_links = {(f'rId{i}', DOCREL+'/worksheet', f'worksheets/sheet{i}.xml') for i in range(1, len(expected)+1)} | {
        ('styles', DOCREL+'/styles', 'styles.xml'), ('theme', DOCREL+'/theme', 'theme/theme1.xml')}
    if (len(links) != len(expected_links) or any(set(r.attrib) != {'Id', 'Type', 'Target'} for r in links)
            or {(r.get('Id'), r.get('Type'), r.get('Target')) for r in links} != expected_links):
        _fail('Unreviewed template package relationship')
    controls = ('xl/workbook.xml', 'xl/_rels/workbook.xml.rels', '_rels/.rels', '[Content_Types].xml')
    for part in controls + tuple(n for n in parts if n.startswith('xl/worksheets/')):
        if _xml(_parse(parts[part])) != parts[part]:
            _fail('Noncanonical XML metadata or namespace payload')
    root_links = _parse(parts['_rels/.rels'])
    if (root_links.attrib or len(root_links) != 1 or root_links[0].attrib !=
            dict(Id='workbook', Type=DOCREL+'/officeDocument', Target='xl/workbook.xml') or len(root_links[0])):
        _fail('Unreviewed package root relationship')
    types = _parse(parts['[Content_Types].xml'])
    expected_types = {
        ('Default', (('ContentType', 'application/vnd.openxmlformats-package.relationships+xml'), ('Extension', 'rels'))),
        ('Default', (('ContentType', 'application/xml'), ('Extension', 'xml'))),
        ('Override', (('ContentType', 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml'), ('PartName', '/xl/workbook.xml'))),
        ('Override', (('ContentType', 'application/vnd.openxmlformats-officedocument.spreadsheetml.styles+xml'), ('PartName', '/xl/styles.xml'))),
        ('Override', (('ContentType', 'application/vnd.openxmlformats-officedocument.theme+xml'), ('PartName', '/xl/theme/theme1.xml'))),
    } | {('Override', (('ContentType', 'application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml'),
                       ('PartName', f'/xl/worksheets/sheet{i}.xml'))) for i in range(1, len(expected)+1)}
    if (types.attrib or len(types) != len(expected_types) or any(len(n) or (n.text or '').strip() for n in types)
            or {(n.tag.rsplit('}', 1)[-1], tuple(sorted(n.attrib.items()))) for n in types} != expected_types):
        _fail('Unreviewed package content type')
    if _zip(parts) != data and _parts(_zip(parts)) != parts:
        _fail('Original-format template is not a cleared canonical package')
    return data


def _set(cell, content):
    cell[:] = []
    cell.attrib.pop('t', None)
    if content is None:
        return
    kind, value = content
    if kind == 's':
        cell.set('t', 'inlineStr')
        ET.SubElement(ET.SubElement(cell, f'{{{MAIN}}}is'), f'{{{MAIN}}}t').text = value
    else:
        ET.SubElement(cell, f'{{{MAIN}}}' + ('f' if kind == 'f' else 'v')).text = value


def _styles(parts):
    """Keep original font/fill/border/theme indices; add only needed formats."""
    styles = _normalize(_parse(parts['xl/styles.xml']))
    # No source cell data is in these two format parts. They are accepted only
    # from the exact locally reviewed originals, never from an arbitrary input.
    for parent in styles.iter():
        for key in list(parent.attrib):
            if key.startswith('{http://schemas.openxmlformats.org/markup-compatibility/2006}'):
                # All optional extension payloads are cleared below. Retaining
                # Ignorable prefixes after XML normalization makes Excel reject
                # otherwise valid style parts because those prefixes are gone.
                del parent.attrib[key]
        for child in list(parent):
            if child.tag.rsplit('}', 1)[-1] == 'extLst':
                parent.remove(child)
    formats = styles.find(f'{{{MAIN}}}numFmts')
    if formats is None:
        formats = ET.Element(f'{{{MAIN}}}numFmts', count='0')
        styles.insert(0, formats)
    xfs = styles.find(f'{{{MAIN}}}cellXfs')
    next_fmt = max([163] + [int(f.get('numFmtId')) for f in formats]) + 1
    ids = {}
    for code in ('0.00', '0', '[hh]:mm:ss', 'hh:mm:ss'):
        existing = next((f.get('numFmtId') for f in formats if f.get('formatCode') == code), None)
        if existing is None:
            existing = str(next_fmt); next_fmt += 1
            ET.SubElement(formats, f'{{{MAIN}}}numFmt', numFmtId=existing, formatCode=code)
        ids[code] = existing
    formats.set('count', str(len(formats)))
    cache = {}
    def styled(index, code):
        key = str(index), code
        if key not in cache:
            xf = deepcopy(xfs[int(index)])
            xf.set('numFmtId', ids[code]); xf.set('applyNumberFormat', '1')
            cache[key] = str(len(xfs)); xfs.append(xf)
        return cache[key]
    return styles, styled


def build(raw, original, flexible=False):
    """Overlay Artifact Tool-authored public contents onto original format grids."""
    if hashlib.sha256(original).hexdigest() != SOURCE_HASHES[int(flexible)]:
        _fail('Original template differs from the reviewed format source')
    source_parts = _parts(original)
    _, sources, _ = _model(source_parts)
    source_map = {name.replace('TemplateByDaily', 'TemplateByDay').replace('Live Summary', 'Live_Summary'):
                  doc for name, doc in sources}
    if 'FO_Checklist' not in source_map:
        # The two original copies use a different spelling for this helper.
        source_map['FO_Checklist'] = sources[0][1]
    raw_parts = _parts(raw)
    _, authored, strings = _model(raw_parts)
    expected = specification(flexible)
    if [n for n, _ in authored] != list(expected):
        _fail('Authored original-format worksheets differ from the public specification')
    for name, doc in authored:
        actual = {}
        for cell in doc.findall('.//{*}c'):
            ref = cell.get('r')
            formula = cell.find(f'{{{MAIN}}}f')
            if formula is not None:
                actual[ref] = ('f', formula.text)
            else:
                kind, value = _value(cell, strings)
                if value not in (None, ''):
                    actual[ref] = (kind, value)
        if actual != expected[name]:
            _fail('Authored template contains missing or unexpected contents')
    styles, styled = _styles(source_parts)
    output = {}
    book = ET.Element(f'{{{MAIN}}}workbook')
    sheets = ET.SubElement(book, f'{{{MAIN}}}sheets')
    names = ET.SubElement(book, f'{{{MAIN}}}definedNames')
    ET.SubElement(names, f'{{{MAIN}}}definedName', name=MARKER).text = '1'
    ET.SubElement(book, f'{{{MAIN}}}calcPr', calcId='0', fullCalcOnLoad='1', forceFullCalc='1', calcMode='auto')
    rels = ET.Element(f'{{{REL}}}Relationships')
    types = ET.Element(f'{{{CONTENT}}}Types')
    ET.SubElement(types, f'{{{CONTENT}}}Default', Extension='rels', ContentType='application/vnd.openxmlformats-package.relationships+xml')
    ET.SubElement(types, f'{{{CONTENT}}}Default', Extension='xml', ContentType='application/xml')
    def override(path, content):
        ET.SubElement(types, f'{{{CONTENT}}}Override', PartName='/'+path, ContentType=content)
    override('xl/workbook.xml', 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml')
    override('xl/styles.xml', 'application/vnd.openxmlformats-officedocument.spreadsheetml.styles+xml')
    override('xl/theme/theme1.xml', 'application/vnd.openxmlformats-officedocument.theme+xml')
    for index, (name, content) in enumerate(expected.items(), 1):
        source = (source_map['TemplateByDay'] if name == 'FlexiblePrototype' else
                  dict(authored)[name] if name == DATA_SHEET else source_map[name])
        doc = ET.Element(f'{{{MAIN}}}worksheet')
        for tag in ('sheetPr', 'dimension', 'sheetViews', 'sheetFormatPr', 'cols'):
            node = source.find(f'{{{MAIN}}}{tag}')
            if node is not None:
                doc.append(_layout(node))
        body = ET.SubElement(doc, f'{{{MAIN}}}sheetData')
        rows, cells = {}, {}
        for old in source.findall(f'{{{MAIN}}}sheetData/{{{MAIN}}}row'):
            number = int(old.get('r'))
            row = _layout(ET.Element(f'{{{MAIN}}}row', old.attrib)); body.append(row); rows[number] = row
            for c in old:
                ref = c.get('r'); _coordinate(ref)
                cell = ET.SubElement(row, f'{{{MAIN}}}c', r=ref, s=c.get('s', '0'))
                cells[ref] = cell
        for ref, value in content.items():
            if ref not in cells:
                _, number = _coordinate(ref)
                if number not in rows:
                    rows[number] = ET.SubElement(body, f'{{{MAIN}}}row', r=str(number))
                cells[ref] = ET.SubElement(rows[number], f'{{{MAIN}}}c', r=ref, s='0')
            _set(cells[ref], value)
        # Presentation-only formats; retain every other component of the
        # original cell style (including Museo font, fill, border, alignment).
        for ref, cell in cells.items():
            col, row = _coordinate(ref)
            code = None
            if name in ('TemplateByDay', 'FlexiblePrototype', 'TemplateFOComm'):
                if 4 <= col <= 18 and row in (4, 5) or row >= 17 and col in (7, 9, 13, 14, 19, 20, 21):
                    code = '0.00'
                elif row == 6 and 4 <= col <= 18 or row >= 17 and col == 23:
                    code = '[hh]:mm:ss'
                elif row >= 17 and col in (11, 17, 18):
                    code = 'hh:mm:ss'
            elif name == 'Live_Summary' and 3 <= col <= 18 and 14 <= row <= 22:
                code = '[hh]:mm:ss' if row == 16 else '0.00' if row in (14, 15, 21) else '0'
            elif name == DATA_SHEET and col == 5 and row >= 9:
                code = '[hh]:mm:ss'
            if code:
                cell.set('s', styled(cell.get('s', '0'), code))
        for row in rows.values():
            row[:] = sorted(row, key=lambda c: _coordinate(c.get('r'))[0])
        body[:] = sorted(body, key=lambda r: int(r.get('r')))
        if name in ('Live_Summary', DATA_SHEET):
            ET.SubElement(doc, f'{{{MAIN}}}sheetProtection', sheet='1', objects='1', scenarios='1')
        for tag in ('autoFilter', 'mergeCells'):
            node = source.find(f'{{{MAIN}}}{tag}')
            if node is not None:
                if tag == 'autoFilter':
                    ET.SubElement(doc, f'{{{MAIN}}}autoFilter', ref=node.get('ref'))
                else:
                    doc.append(_layout(node))
        # Keep original public category fills; native color-scale rules contain
        # only min/max colors, not business thresholds or string formulas.
        for rule in source.findall(f'{{{MAIN}}}conditionalFormatting'):
            if (all(n.tag.rsplit('}', 1)[-1] in {'conditionalFormatting', 'cfRule', 'colorScale', 'cfvo', 'color'}
                    for n in rule.iter()) and all(n.get('type') in {'min', 'max'} and 'val' not in n.attrib
                    for n in rule.findall('.//{*}cfvo'))):
                doc.append(deepcopy(rule))
        for tag in ('printOptions', 'pageMargins', 'pageSetup'):
            node = source.find(f'{{{MAIN}}}{tag}')
            if node is not None:
                doc.append(_layout(node))
        part = f'xl/worksheets/sheet{index}.xml'
        output[part] = _xml(doc)
        state = 'hidden' if name == DATA_SHEET else 'visible'
        ET.SubElement(sheets, f'{{{MAIN}}}sheet', name=name, sheetId=str(index), state=state,
                      attrib={f'{{{DOCREL}}}id': f'rId{index}'})
        ET.SubElement(rels, f'{{{REL}}}Relationship', Id=f'rId{index}', Type=DOCREL+'/worksheet', Target=f'worksheets/sheet{index}.xml')
        override(part, 'application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml')
    output['xl/styles.xml'] = _xml(styles)
    theme = source_parts['xl/theme/theme1.xml'].replace(
        b'http://purl.oclc.org/ooxml/drawingml/main',
        b'http://schemas.openxmlformats.org/drawingml/2006/main')
    # Strict DrawingML stores percentages as "95%"; transitional uses 95000.
    # Normalize the encoding, not the appearance, when the workbook is converted.
    theme = re.sub(rb'="(-?\d+(?:\.\d+)?)%"',
                   lambda m: b'="'+str(int(Decimal(m[1].decode())*1000)).encode()+b'"', theme)
    output['xl/theme/theme1.xml'] = theme
    ET.SubElement(rels, f'{{{REL}}}Relationship', Id='styles', Type=DOCREL+'/styles', Target='styles.xml')
    ET.SubElement(rels, f'{{{REL}}}Relationship', Id='theme', Type=DOCREL+'/theme', Target='theme/theme1.xml')
    root_rels = ET.Element(f'{{{REL}}}Relationships')
    ET.SubElement(root_rels, f'{{{REL}}}Relationship', Id='workbook', Type=DOCREL+'/officeDocument', Target='xl/workbook.xml')
    output.update({'xl/workbook.xml': _xml(book), 'xl/_rels/workbook.xml.rels': _xml(rels),
                   '_rels/.rels': _xml(root_rels), '[Content_Types].xml': _xml(types)})
    return _zip(output)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--write-spec', type=Path)
    parser.add_argument('--raw', type=Path)
    parser.add_argument('--originals', type=Path)
    parser.add_argument('--output', type=Path)
    args = parser.parse_args()
    if args.write_spec:
        with args.write_spec.open('x', encoding='utf-8') as f:
            json.dump({'schema_version': 1, 'workbooks': [
                {'filename': name, 'sheets': specification(i == 1)} for i, name in enumerate(FILES)]}, f)
    else:
        if args.output.exists():
            parser.error('Use a new output directory')
        prepared = {name: build((args.raw/name).read_bytes(), (args.originals/name).read_bytes(), i == 1)
                    for i, name in enumerate(FILES)}
        (args.output/'templates').mkdir(parents=True)
        receipt = {'schema_version': 1, 'baseline': 'original-layout-v2', 'files': {}}
        for name, data in prepared.items():
            (args.output/'templates'/name).write_bytes(data)
            receipt['files']['templates/'+name] = hashlib.sha256(data).hexdigest()
        (args.output/'template-clearance.json').write_text(json.dumps(receipt, indent=2)+'\n', encoding='utf-8')
        print(json.dumps(receipt))


if __name__ == '__main__':
    main()
