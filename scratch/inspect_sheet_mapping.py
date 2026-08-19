import zipfile
import re

z = zipfile.ZipFile("instructions/FY2027 PCHP CP P&R Analysis.xlsx")
wb_xml = z.read("xl/workbook.xml").decode("utf-8")
wb_rels_xml = z.read("xl/_rels/workbook.xml.rels").decode("utf-8")

rel_map = {}
for m in re.finditer(r'<Relationship Id="([^"]+)"[^>]*Target="([^"]+)"', wb_rels_xml):
    rel_map[m.group(1)] = m.group(2)

sheet_map = {}
for m in re.finditer(r'<sheet [^>]*name="([^"]+)"[^>]*r:id="([^"]+)"', wb_xml):
    name = m.group(1)
    rid = m.group(2)
    target = rel_map.get(rid, "")
    sheet_map[name] = target

print("SHEET MAPPING IN TEMPLATE:")
for name, target in sheet_map.items():
    print(f"  '{name}' -> xl/{target}")
