import zipfile
import re
import xml.etree.ElementTree as ET

z = zipfile.ZipFile("instructions/FY2027 PCHP CP P&R Analysis.xlsx")
wb_xml = z.read("xl/workbook.xml").decode("utf-8")
wb_rels_xml = z.read("xl/_rels/workbook.xml.rels").decode("utf-8")

rel_map = {}
for m in re.finditer(r'<Relationship Id="([^"]+)"[^>]*Target="([^"]+)"', wb_rels_xml):
    rel_map[m.group(1)] = m.group(2)

print("SHEETS IN WORKBOOK:")
for m in re.finditer(r'<sheet [^>]*name="([^"]+)"[^>]*sheetId="([^"]+)"[^>]*r:id="([^"]+)"', wb_xml):
    name = m.group(1)
    sid = m.group(2)
    rid = m.group(3)
    target = rel_map.get(rid, "UNKNOWN")
    print(f"  name={name:<20} sheetId={sid:<4} r:id={rid:<6} target={target}")
