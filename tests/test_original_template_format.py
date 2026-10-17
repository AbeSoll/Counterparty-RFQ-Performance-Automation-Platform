"""Original visual conventions plus data/scope isolation; no private values."""
from copy import copy, deepcopy
from pathlib import Path
from zipfile import ZipFile
import xml.etree.ElementTree as ET

import openpyxl
import pytest

from excel_writer import RFQExcelWriter, rfq_sheet_name
from rfq_platform.application.flexible_excel import export_flexible_session_to_excel, flexible_sheet_name
from scripts.original_template_policy import FILES, canonicalize, specification, _zip
from scripts.sanitize_release_templates import validate_release_templates
from tests.flexible_rfq_helpers import flexible_example, legacy_example

ROOT = Path(__file__).resolve().parents[1]
CLEAN = ROOT/'templates/clean_v2'
NS = {'s': 'http://schemas.openxmlformats.org/spreadsheetml/2006/main'}


@pytest.mark.parametrize('flexible', [False, True])
def test_both_original_format_assets_have_only_reviewed_public_contents(flexible):
    path = CLEAN/FILES[flexible]
    data = path.read_bytes()
    assert canonicalize(data, flexible) == data
    wb = openpyxl.load_workbook(path)
    try:
        assert wb.sheetnames == list(specification(flexible))
        assert wb['RFQ_Report_Data'].sheet_state == 'hidden'
        ws = wb['TemplateByDay']
        assert ws['A16'].value == 'Clip'
        assert ws['B16'].value == 'Dealer'
        assert ws['M16'].value == 'Prem.Init'
        assert ws['N16'].value == 'Prem.Fin'
        assert ws['C15'].value == 'Mandate'
        assert ws['H15'].value == 'BBG'
        assert ws['O15'].value == 'ATM'
        assert 'Museo Sans' in ws['N17'].font.name
        assert ws['N17'].number_format == '0.00'
        assert ws['W17'].number_format == '[hh]:mm:ss'
        assert {str(m) for m in ws.merged_cells.ranges} >= {'C15:G15', 'H15:K15', 'S15:U15'}
        assert ws.column_dimensions['A'].width == pytest.approx(8.58203125 if flexible else 8.69921875)
        assert wb['Live_Summary']['C16'].number_format == '[hh]:mm:ss'
    finally:
        wb.close()


@pytest.mark.parametrize('flexible', [False, True])
def test_populating_both_export_paths_preserves_original_visual_format(tmp_path, flexible):
    template = CLEAN/FILES[flexible]
    before = template.read_bytes()
    session, responses = flexible_example() if flexible else legacy_example()
    original = deepcopy((session, responses))
    output = tmp_path/'selected.xlsx'
    if flexible:
        export_flexible_session_to_excel(session, responses, output)
        name = flexible_sheet_name(session)
    else:
        RFQExcelWriter().export_session(session, responses, output)
        name = rfq_sheet_name(session)
    wb = openpyxl.load_workbook(output)
    ref = openpyxl.load_workbook(template)
    try:
        ws, proto = wb[name], ref['FlexiblePrototype' if flexible else 'TemplateByDay']
        for coord in ('A16', 'C15', 'H15', 'O15', 'M16', 'N16', 'N17', 'I17'):
            assert copy(ws[coord].font) == copy(proto[coord].font)
            assert copy(ws[coord].fill) == copy(proto[coord].fill)
            assert copy(ws[coord].border) == copy(proto[coord].border)
            assert copy(ws[coord].alignment) == copy(proto[coord].alignment)
            assert ws[coord].number_format == proto[coord].number_format
        assert {k: dict(v) for k, v in ws.column_dimensions.items()} == {
            k: dict(v) for k, v in proto.column_dimensions.items()}
        assert {str(m) for m in ws.merged_cells.ranges} == {str(m) for m in proto.merged_cells.ranges}
        for row in (1, 3, 15, 16, 17, 31):
            assert ws.row_dimensions[row].height == proto.row_dimensions[row].height
        assert wb.loaded_theme == ref.loaded_theme
        assert wb['Live_Summary']['B13'].value == 'CP'
        assert wb['Live_Summary']['C13'].value == 'ANZ'
    finally:
        wb.close(); ref.close()
    assert template.read_bytes() == before
    assert (session, responses) == original


@pytest.mark.parametrize('part', ['xl/worksheets/sheet3.xml', 'xl/styles.xml', 'xl/theme/theme1.xml'])
def test_clearance_rejects_unreviewed_values_and_format_carriers(part):
    with ZipFile(CLEAN/FILES[0]) as archive:
        parts = {n: archive.read(n) for n in archive.namelist()}
    if part.endswith('sheet3.xml'):
        root = ET.fromstring(parts[part])
        cell = root.find('.//s:c[@r="N17"]', NS)
        ET.SubElement(cell, '{'+NS['s']+'}v').text = '98765.4321'
        parts[part] = ET.tostring(root)
    else:
        parts[part] = parts[part].replace(b'Museo', b'PRIVATE_CANARY', 1) if 'styles' in part else parts[part]+b'<!--PRIVATE_CANARY-->'
    with pytest.raises(ValueError):
        canonicalize(_zip(parts))


def test_cleared_original_layout_assets_pass_independent_release_gate():
    receipt = validate_release_templates(CLEAN)
    assert len(receipt['files']) == 2


def test_flexible_list_response_api_preserves_identical_snapshot_results(tmp_path):
    session, responses = flexible_example()
    listed = [deepcopy(value) for value in responses.values()]
    original = deepcopy((session, responses, listed))
    paths = [tmp_path/'mapping.xlsx', tmp_path/'list.xlsx']
    for approved, path in zip((responses, listed), paths):
        export_flexible_session_to_excel(session, approved, path)
    books = [openpyxl.load_workbook(p) for p in paths]
    try:
        for sheet in ('Live_Summary', 'RFQ_Report_Data', flexible_sheet_name(session)):
            values = [tuple(tuple(c.value for c in row) for row in w[sheet]) for w in books]
            assert values[0] == values[1]
    finally:
        for w in books:
            w.close()
    assert (session, responses, listed) == original


@pytest.mark.parametrize('carrier', ['filter', 'workbook_metadata', 'cell_attribute', 'blank_cell_type'])
def test_independent_clearance_rejects_hidden_metadata_carriers(carrier):
    with ZipFile(CLEAN/FILES[0]) as archive:
        parts = {n: archive.read(n) for n in archive.namelist()}
    part = 'xl/workbook.xml' if carrier == 'workbook_metadata' else 'xl/worksheets/sheet3.xml'
    doc = ET.fromstring(parts[part])
    if carrier == 'workbook_metadata':
        ET.SubElement(doc, '{'+NS['s']+'}fileSharing', userName='PRIVATE_CANARY')
    elif carrier == 'filter':
        filt = doc.find('s:autoFilter', NS)
        if filt is None:
            filt = ET.SubElement(doc, '{'+NS['s']+'}autoFilter', ref='A16:X136')
        col = ET.SubElement(filt, '{'+NS['s']+'}filterColumn', colId='1')
        ET.SubElement(ET.SubElement(col, '{'+NS['s']+'}filters'), '{'+NS['s']+'}filter', val='PRIVATE_CANARY')
    elif carrier == 'cell_attribute':
        doc.find('.//s:c[@r="A1"]/s:is/s:t', NS).set('secret', 'PRIVATE_CANARY')
    else:
        doc.find('.//s:c[@r="N17"]', NS).set('t', 'PRIVATE_CANARY')
    parts[part] = ET.tostring(doc)
    with pytest.raises(ValueError):
        canonicalize(_zip(parts))
