import zipfile
import re
from pathlib import Path
from datetime import datetime
import xml.etree.ElementTree as ET

from session_manager import SessionManager

sm = SessionManager()
aug = sm.get_monthly_sessions("2026-08")
template_path = Path("instructions/FY2027 PCHP CP P&R Analysis.xlsx")

sessions_to_export = [
    (data["session"], data.get("approved_cps", {}))
    for data in aug.values()
]

# Let's run our clean exporter
out_path = Path("instructions/exports/FY2027_PCHP_CP_PR_Master_2026_08_CLEAN.xlsx")
out_path.parent.mkdir(exist_ok=True)

with zipfile.ZipFile(template_path, "r") as zin:
    # Read shared strings
    ss_content = zin.read("xl/sharedStrings.xml").decode("utf-8")
    root = ET.fromstring(ss_content)
    shared_strings = []
    for si in root.iter():
        if si.tag.endswith("t"):
            shared_strings.append(si.text or "")

    base_sheet_xml = zin.read("xl/worksheets/sheet5.xml").decode("utf-8")
    wb_xml = zin.read("xl/workbook.xml").decode("utf-8")
    wb_rels_xml = zin.read("xl/_rels/workbook.xml.rels").decode("utf-8")
    content_types_xml = zin.read("[Content_Types].xml").decode("utf-8")

    rel_map = {}
    for m in re.finditer(r'<Relationship Id="([^"]+)"[^>]*Target="([^"]+)"', wb_rels_xml):
        rel_map[m.group(1)] = m.group(2)

    sheet_map = {}
    for m in re.finditer(r'<sheet [^>]*name="([^"]+)"[^>]*r:id="([^"]+)"', wb_xml):
        name = m.group(1)
        rid = m.group(2)
        if rid in rel_map:
            sheet_map[name] = rel_map[rid]

    all_sheet_nums = [int(m) for m in re.findall(r'sheet(\d+)\.xml', str(zin.namelist()))]
    max_sheet_num = max(all_sheet_nums) if all_sheet_nums else 8

    all_rids = [int(m) for m in re.findall(r'rId(\d+)', wb_rels_xml)]
    max_rid_num = max(all_rids) if all_rids else 12

    print("Initial Sheet map:", sheet_map)
    print("Max sheet num:", max_sheet_num, "Max rid:", max_rid_num)
