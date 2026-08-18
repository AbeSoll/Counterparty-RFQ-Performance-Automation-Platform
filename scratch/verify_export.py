"""
Verify the exported workbook content and formulas
"""
import glob
import zipfile
import xml.etree.ElementTree as ET

exports = sorted(glob.glob("exports/*.xlsx"))
latest_file = exports[-1]
print(f"Inspecting latest exported file: {latest_file}")

z = zipfile.ZipFile(latest_file)

# 1. Read workbook.xml to list sheets
wb_xml = z.read("xl/workbook.xml").decode("utf-8")
root = ET.fromstring(wb_xml)
sheets = [e.attrib for e in root.iter() if e.tag.endswith("sheet")]
print("\n--- Sheets in Exported Workbook ---")
for s in sheets:
    print(" ", s)

# 2. Find the new sheet XML
rels_xml = z.read("xl/_rels/workbook.xml.rels").decode("utf-8")
rels_root = ET.fromstring(rels_xml)
new_sheet_target = None
for rel in rels_root.iter():
    if rel.get("Id") == sheets[-1].get("{http://purl.oclc.org/ooxml/officeDocument/relationships}id"):
        new_sheet_target = "xl/" + rel.get("Target")
        break

print(f"\nNew Sheet Target: {new_sheet_target}")

# 3. Read shared strings
ss_root = ET.fromstring(z.read("xl/sharedStrings.xml"))
shared_strings = [si.find("{http://purl.oclc.org/ooxml/spreadsheetml/main}t").text or "" for si in ss_root.findall("{http://purl.oclc.org/ooxml/spreadsheetml/main}si")]

# 4. Dump key rows in the new sheet
sheet_root = ET.fromstring(z.read(new_sheet_target))

print("\n--- Key Rows in New Session Sheet ---")
for row in sheet_root.iter():
    if not row.tag.endswith("row"):
        continue
    r = int(row.get("r"))
    
    # Check rows 17 (Header 1), 20 (CITI in Block 1), 77 (Header 5), 80 (CITI in Block 5)
    if r in [17, 18, 19, 20, 77, 78, 79, 80]:
        cells = []
        for cell in row:
            if not cell.tag.endswith("c"):
                continue
            ref = cell.get("r", "")
            col = "".join(filter(str.isalpha, ref))
            t = cell.get("t", "")
            
            v_val = None
            f_val = None
            for child in cell:
                if child.tag.endswith("v"):
                    v_val = child.text
                elif child.tag.endswith("f"):
                    f_val = child.text
            
            val = ""
            if v_val is not None:
                val = shared_strings[int(v_val)] if t == "s" and int(v_val) < len(shared_strings) else v_val
            
            f_str = f" [FORMULA: ={f_val}]" if f_val else ""
            cells.append(f"{col}:{val}{f_str}")
        print(f"Row {r:3d}: " + " | ".join(cells[:7]))

z.close()
print("\n[OK] Verification finished successfully!")
