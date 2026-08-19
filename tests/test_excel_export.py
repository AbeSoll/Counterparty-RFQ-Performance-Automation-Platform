import zipfile
import xml.etree.ElementTree as ET
import re

from excel_writer import RFQExcelWriter


def test_new_session_sheet_preserves_template_namespaces(tmp_path):
    output_path = tmp_path / "rfq_export.xlsx"
    session = {
        "date": "2099-12-31",
        "session_type": "AM",
        "rfq_t": "16:40:21",
        "tenors": ["Jan27", "Feb27", "Mar27", "Q127"],
        "bands": ["-5", "-10"],
        "bbg_benchmarks": {},
    }

    RFQExcelWriter().export_session(session, {}, output_path)

    with zipfile.ZipFile(output_path) as workbook:
        sheet_names = [name for name in workbook.namelist() if name.startswith("xl/worksheets/sheet")]
        sheet_xml_name = max(
            sheet_names,
            key=lambda name: int(re.search(r"/sheet(\d+)\.xml$", name).group(1)),
        )
        sheet_xml = workbook.read(sheet_xml_name)

    root = ET.fromstring(sheet_xml)
    root_text = sheet_xml.decode("utf-8", errors="strict")

    assert root.tag.endswith("worksheet")
    assert 'xmlns:x14ac="http://schemas.microsoft.com/office/spreadsheetml/2009/9/ac"' in root_text
    assert 'xmlns:xr2="http://schemas.microsoft.com/office/spreadsheetml/2015/revision2"' in root_text
    assert 'xmlns:xr3="http://schemas.microsoft.com/office/spreadsheetml/2016/revision3"' in root_text