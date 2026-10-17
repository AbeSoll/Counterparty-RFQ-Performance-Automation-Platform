"""Public, versioned release-template specification. No business files are read.

This intentionally new baseline does not attempt to reconstruct historical
workbook dependencies. Its protected summary reads an export-time backend feed.
Legacy template clearance remains a separate, unchanged contract.
"""
from __future__ import annotations

import argparse
from copy import deepcopy
from decimal import Decimal
import hashlib
import io
import json
from pathlib import Path
import sys
import xml.etree.ElementTree as ET
import zipfile

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

MARKER = 'RFQ_RELEASE_TEMPLATE_V1'
DATA_SHEET = 'RFQ_Report_Data'
ROLES = ('FO_Checklist', 'TemplateFOComm', 'TemplateByDay', 'Live_Summary', 'Random', 'Order')
PANEL = ('ANZ', 'BNP', 'CITI', 'CIMB/I', 'JPM', 'MACQ', 'MLIL', 'MSCG',
         'SCBB/S', 'TOTSA', 'NATIXIS', 'ENGIE', 'SUMI', 'MERC', 'ICBC')
HEADERS = ('Counterparty', 'Class', 'Mean delta vs BBG (USD/bbl)', 'Mean delta vs Best (USD/bbl)',
           'Mean response', 'Quotes', 'Best quotes', 'BBG rank', 'Best rank',
           'Wins rank', 'Response rank', 'FO Insight', 'FO rank', 'Weighted score',
           'Overall rank', 'Coverage (%)', 'Win rate (%)')
META = ('Scope', 'Ranking status', 'Calculation version', 'Recorded RFQs', 'Weighting', 'RFQs')
FILES = ('export_template_v1.xlsx', 'FY2027 PCHP CP P&R Analysis.xlsx')


def letter(number):
    result = ''
    while number:
        number, digit = divmod(number - 1, 26)
        result = chr(65 + digit) + result
    return result


def daily_cells():
    cells = {'A1': ('s', 'RFQ quote details')}
    for ref, label in {'C4': 'Mean delta vs BBG', 'C5': 'Mean delta vs Best',
                       'C6': 'Mean response', 'C7': 'Quotes', 'C8': 'Rank vs Best',
                       'C10': 'Best quotes', 'A16': 'Clip', 'C16': 'RFQ date',
                       'E16': 'Tenor', 'H16': 'Strikes / band', 'I16': 'BBG premium',
                       'J16': 'BBG swap', 'K16': 'BBG time', 'L16': 'CP',
                       'N16': 'Net premium', 'O16': 'CP swap', 'P16': 'Quote type',
                       'Q16': 'RFQ.T', 'R16': 'RFQ.A', 'S16': 'Delta vs BBG',
                       'T16': 'Delta vs Best', 'W16': 'Response'}.items():
        cells[ref] = ('s', label)
    for index, cp in enumerate(PANEL, 4):
        col = letter(index)
        cells[f'{col}3'] = ('s', cp)
        for row, source in ((4, 'S'), (5, 'T'), (6, 'W')):
            cells[f'{col}{row}'] = ('f', f'IFERROR(AVERAGEIF($L$17:$L$136,{col}3,${source}$17:${source}$136),"")')
        cells[f'{col}7'] = ('f', f'COUNTIFS($L$17:$L$136,{col}3,$N$17:$N$136,"<>")')
        cells[f'{col}8'] = ('f', f'IF({col}5="","",RANK({col}5,$D$5:$R$5,1))')
        cells[f'{col}10'] = ('f', f'COUNTIFS($L$17:$L$136,{col}3,$T$17:$T$136,0,$N$17:$N$136,"<>")')
    for block in range(8):
        start = 17 + block * 15
        cells[f'A{start}'] = ('n', str(block % 4 + 1))
        for offset, cp in enumerate(PANEL):
            row = start + offset
            cells[f'L{row}'] = ('s', cp)
            cells[f'S{row}'] = ('f', f'IF(OR(N{row}="",I${start}=""),"",N{row}-I${start})')
            cells[f'T{row}'] = ('f', f'IF(N{row}="","",N{row}-MIN(N${start}:N${start+14}))')
            cells[f'W{row}'] = ('f', f'IF(OR(R{row}="NA",R{row}="",Q{row}=""),"",IF(R{row}<Q{row},"",R{row}-Q{row}))')
    return cells


def specification(flexible=False):
    daily = daily_cells()
    summary = {'A1': ('s', 'RFQ performance summary'),
               'A7': ('s', 'System export snapshot. Update RFQs in the application and export again.')}
    feed = {'A1': ('s', MARKER)}
    for row, label in enumerate(META, 2):
        feed[f'A{row}'] = ('s', label)
        if row < 7:
            summary[f'A{row}'] = ('s', label)
            summary[f'B{row}'] = ('f', f'IF(\'{DATA_SHEET}\'!B{row}="","",\'{DATA_SHEET}\'!B{row})')
    for index, header in enumerate(HEADERS, 1):
        col = letter(index)
        summary[f'{col}8'] = feed[f'{col}8'] = ('s', header)
        for row in range(9, 24):
            source = f"'{DATA_SHEET}'!{col}{row}"
            summary[f'{col}{row}'] = ('f', f'IF({source}="","",{source})')
    sheets = {
        'FO_Checklist': {'A1': ('s', 'RFQ checklist'),
                         'A3': ('s', 'Review parsed quotes before approval.'),
                         'A4': ('s', 'Review benchmark values before saving.')},
        'TemplateFOComm': {'A1': ('s', 'RFQ communication')},
        'TemplateByDay': daily,
        'Live_Summary': summary,
        'Random': {'A1': ('s', 'Calculation reference'),
                   'A3': ('s', 'Performance and ranks are calculated by the application.')},
        'Order': {'A1': ('s', 'Order evidence')},
        DATA_SHEET: feed,
    }
    if flexible:
        sheets['FlexiblePrototype'] = deepcopy(daily)
    return sheets


def has_marker(parts):
    from scripts.sanitize_release_templates import _parse
    root = _parse(parts['xl/workbook.xml'])
    return any(n.get('name') == MARKER and n.text == '1'
               for n in root.findall('.//{*}definedName'))


def canonicalize(data, flexible=False):
    """Require exact public cells/formulas, strip carriers and emit canonical OOXML."""
    from scripts.sanitize_release_templates import (
        _parts, _model, _formulas, _value, _styles, _normalize, _parse,
        _layout, _coordinate, _xml, MAIN, REL, DOCREL, CONTENT, _fail,
    )
    parts = _parts(data)
    _, sheets, strings = _model(parts)
    expected = specification(flexible)
    if [name for name, _ in sheets] != list(expected):
        _fail('Repaired template worksheets differ from the public contract')
    styles_root = _normalize(_parse(parts['xl/styles.xml']))
    # Artifact Tool's default font uses an Office theme. Resolve only known
    # public palette indexes, then discard the complete theme package.
    palette = ('FFFFFFFF', 'FF000000', 'FFEEECE1', 'FF1F497D', 'FF4F81BD',
               'FFC0504D', 'FF9BBB59', 'FF8064A2', 'FF4BACC6', 'FFF79646',
               'FF0000FF', 'FF800080')
    for item in styles_root.iter():
        if item.tag.endswith('}name') and item.get('val') == 'Carlito':
            # The bundled authoring engine's known default. Active cells were
            # explicitly authored in Arial; normalize the unused default too.
            item.set('val', 'Arial')
        if item.tag.endswith('}numFmt') and item.get('formatCode') == '[h]:mm:ss':
            item.set('formatCode', '[hh]:mm:ss')
        if 'theme' in item.attrib:
            value = item.attrib.pop('theme')
            if not value.isdecimal() or not 0 <= int(value) < len(palette):
                _fail('Unknown repaired-template theme index')
            item.set('rgb', palette[int(value)])
    styles, style_count = _styles(_xml(styles_root))
    output = {'xl/styles.xml': styles}
    book = ET.Element(f'{{{MAIN}}}workbook')
    sheet_list = ET.SubElement(book, f'{{{MAIN}}}sheets')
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
    for index, (name, source) in enumerate(sheets, 1):
        formulas = _formulas(source)
        actual, styles_by_ref = {}, {}
        for cell in source.findall('.//{*}c'):
            ref = cell.get('r', '')
            _coordinate(ref)
            if ref in styles_by_ref:
                _fail('Duplicate repaired-template cell')
            style = cell.get('s', '0')
            if not style.isdecimal() or not 0 <= int(style) < style_count:
                _fail('Invalid repaired-template style')
            styles_by_ref[ref] = style
            if ref in formulas:
                formula, attrs = formulas[ref]
                if attrs:
                    _fail('Array/shared metadata is not part of the repaired contract')
                actual[ref] = ('f', formula)
            else:
                kind, value = _value(cell, strings)
                if value not in (None, ''):
                    actual[ref] = (kind, value)
        if set(actual) != set(expected[name]):
            _fail('Repaired template contains missing or unexpected content')
        for ref, (kind, value) in expected[name].items():
            found = actual[ref]
            if kind == 'n':
                if found[0] != 'n' or Decimal(found[1]) != Decimal(value):
                    _fail('Repaired template numeric input differs from its public contract')
            elif found != (kind, value):
                _fail('Repaired template value or formula differs from its public contract')
        doc = ET.Element(f'{{{MAIN}}}worksheet')
        for tag in ('sheetPr', 'dimension', 'sheetViews', 'sheetFormatPr', 'cols'):
            if tag == 'dimension':
                boundary = ('A1:AD136' if name in {'TemplateByDay', 'FlexiblePrototype'}
                            else 'A1:Q23' if name in {'Live_Summary', DATA_SHEET} else 'A1:H8')
                ET.SubElement(doc, f'{{{MAIN}}}dimension', ref=boundary)
                continue
            node = source.find(f'{{{MAIN}}}{tag}')
            if node is not None:
                doc.append(_layout(node))
        body = ET.SubElement(doc, f'{{{MAIN}}}sheetData')
        rows = {}
        for oldrow in source.findall(f'{{{MAIN}}}sheetData/{{{MAIN}}}row'):
            row_number = int(oldrow.get('r'))
            _coordinate('A'+str(row_number))
            if row_number in rows:
                _fail('Duplicate repaired-template row')
            row = _layout(ET.Element(f'{{{MAIN}}}row', oldrow.attrib))
            body.append(row)
            rows[row_number] = row
        for ref, style in sorted(styles_by_ref.items(), key=lambda item: (_coordinate(item[0])[1], _coordinate(item[0])[0])):
            col, row_number = _coordinate(ref)
            row = rows.get(row_number)
            if row is None:
                row = ET.SubElement(body, f'{{{MAIN}}}row', r=str(row_number))
                rows[row_number] = row
            cell = ET.SubElement(row, f'{{{MAIN}}}c', r=ref, s=style)
            value = expected[name].get(ref)
            if value is None:
                continue
            kind, text = value
            if kind == 'f':
                ET.SubElement(cell, f'{{{MAIN}}}f').text = text
            elif kind == 'n':
                ET.SubElement(cell, f'{{{MAIN}}}v').text = text
            else:
                cell.set('t', 'inlineStr')
                ET.SubElement(ET.SubElement(cell, f'{{{MAIN}}}is'), f'{{{MAIN}}}t').text = text
        body[:] = sorted(body, key=lambda row: int(row.get('r')))
        if name in {'Live_Summary', DATA_SHEET}:
            # Prevent accidental edits to backend-generated report results.
            # This is worksheet edit protection, not access control/encryption.
            ET.SubElement(doc, f'{{{MAIN}}}sheetProtection', sheet='1', objects='1', scenarios='1')
        for tag in ('mergeCells', 'pageMargins', 'pageSetup', 'printOptions'):
            node = source.find(f'{{{MAIN}}}{tag}')
            if node is not None:
                doc.append(_layout(node))
        target=f'xl/worksheets/sheet{index}.xml'
        output[target]=_xml(doc)
        ET.SubElement(sheet_list, f'{{{MAIN}}}sheet', name=name, sheetId=str(index), attrib={f'{{{DOCREL}}}id':f'rId{index}'})
        ET.SubElement(rels, f'{{{REL}}}Relationship', Id=f'rId{index}', Type=DOCREL+'/worksheet', Target=f'worksheets/sheet{index}.xml')
        override(target, 'application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml')
    ET.SubElement(rels, f'{{{REL}}}Relationship', Id='styles', Type=DOCREL+'/styles', Target='styles.xml')
    root_rels=ET.Element(f'{{{REL}}}Relationships')
    ET.SubElement(root_rels,f'{{{REL}}}Relationship',Id='workbook',Type=DOCREL+'/officeDocument',Target='xl/workbook.xml')
    output.update({'xl/workbook.xml':_xml(book),'xl/_rels/workbook.xml.rels':_xml(rels),
                   '_rels/.rels':_xml(root_rels),'[Content_Types].xml':_xml(types)})
    stream=io.BytesIO()
    with zipfile.ZipFile(stream,'w',zipfile.ZIP_DEFLATED) as archive:
        for path,content in sorted(output.items()):
            info=zipfile.ZipInfo(path,date_time=(1980,1,1,0,0,0))
            info.compress_type=zipfile.ZIP_DEFLATED
            archive.writestr(info,content)
    return stream.getvalue()


def prepare_repaired_templates(raw_root, destination):
    destination=Path(destination)
    if destination.exists() or destination.is_symlink():
        raise ValueError('Use a new repaired-template destination')
    packages={name:canonicalize((Path(raw_root)/name).read_bytes(),index==1)
              for index,name in enumerate(FILES)}
    for index,name in enumerate(FILES):
        if canonicalize(packages[name],index==1)!=packages[name]:
            raise ValueError('Repaired-template normalization is not stable')
    (destination/'templates').mkdir(parents=True)
    receipt={'schema_version':1,'baseline':'system-export-v1','files':{}}
    for name,data in packages.items():
        (destination/'templates'/name).write_bytes(data)
        receipt['files']['templates/'+name]=hashlib.sha256(data).hexdigest()
    (destination/'template-clearance.json').write_text(json.dumps(receipt,indent=2)+'\n',encoding='utf-8')
    return receipt


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--write-spec',type=Path)
    parser.add_argument('--raw',type=Path)
    parser.add_argument('--output',type=Path)
    args=parser.parse_args()
    if args.write_spec:
        spec={'schema_version':1,'workbooks':[
            {'filename':name,'sheets':specification(index==1)} for index,name in enumerate(FILES)]}
        with args.write_spec.open('x',encoding='utf-8') as output:
            json.dump(spec,output)
    elif args.raw and args.output:
        print(json.dumps(prepare_repaired_templates(args.raw,args.output)))
    else:
        parser.error('Use --write-spec, or --raw with --output')


if __name__=='__main__':
    main()
