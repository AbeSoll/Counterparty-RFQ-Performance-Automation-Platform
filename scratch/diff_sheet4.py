import sys
sys.path.insert(0, ".")
import zipfile
import re
import xml.etree.ElementTree as ET

from excel_writer import RFQExcelWriter
from session_manager import SessionManager

# Original template sheet4
z_orig = zipfile.ZipFile("instructions/FY2027 PCHP CP P&R Analysis.xlsx")
orig_xml = z_orig.read("xl/worksheets/sheet4.xml").decode("utf-8")

# Generated master sheet4
sm = SessionManager()
aug = sm.get_monthly_sessions("2026-08")
writer = RFQExcelWriter()
master_out = writer.export_monthly_master("2026-08", aug)

z_gen = zipfile.ZipFile(master_out)
gen_xml = z_gen.read("xl/worksheets/sheet4.xml").decode("utf-8")

# Let's inspect root attributes and top-level children
orig_root = ET.fromstring(orig_xml)
gen_root = ET.fromstring(gen_xml)

print("ORIG ROOT TAG:", orig_root.tag)
print("ORIG ROOT ATTRIB:", orig_root.attrib)
print("ORIG TOP CHILDREN:", [c.tag.split("}")[-1] for c in orig_root])

print("\nGEN ROOT TAG:", gen_root.tag)
print("GEN ROOT ATTRIB:", gen_root.attrib)
print("GEN TOP CHILDREN:", [c.tag.split("}")[-1] for c in gen_root])

# Check differences in children tags or order
orig_tags = [c.tag for c in orig_root]
gen_tags = [c.tag for c in gen_root]
print("\nTAGS EQUAL?", orig_tags == gen_tags)
if orig_tags != gen_tags:
    print("Orig tags:", orig_tags)
    print("Gen tags: ", gen_tags)

# Compare cell count and attributes
orig_cells = {c.get("r"): (c.attrib, [ch.tag for ch in c], [ch.text for ch in c if ch.text]) for c in orig_root.iter() if c.tag.endswith("c")}
gen_cells = {c.get("r"): (c.attrib, [ch.tag for ch in c], [ch.text for ch in c if ch.text]) for c in gen_root.iter() if c.tag.endswith("c")}

print(f"\nORIG CELLS COUNT: {len(orig_cells)}, GEN CELLS COUNT: {len(gen_cells)}")

# Check cells that changed
diffs = []
for ref, (g_attrib, g_children, g_texts) in gen_cells.items():
    if ref in orig_cells:
        o_attrib, o_children, o_texts = orig_cells[ref]
        if g_attrib != o_attrib or g_children != o_children or g_texts != o_texts:
            diffs.append((ref, "ORIG:", o_attrib, o_children, o_texts, "GEN:", g_attrib, g_children, g_texts))
    else:
        diffs.append((ref, "NEW CELL", g_attrib, g_children, g_texts))

print(f"TOTAL CELL DIFFS: {len(diffs)}")
for d in diffs[:20]:
    print(d)
