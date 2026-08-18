"""
Dump the 8 structure blocks in 11_Aug_26
"""
import zipfile
import xml.etree.ElementTree as ET

z = zipfile.ZipFile("FY2027 PCHP CP P&R Analysis.xlsx")

ss_root = ET.fromstring(z.read("xl/sharedStrings.xml"))
shared_strings = []
for si in ss_root.iter():
    if si.tag.endswith("t"):
        shared_strings.append(si.text or "")

root = ET.fromstring(z.read("xl/worksheets/sheet5.xml"))

structures = []
for row in root.iter():
    if not row.tag.endswith("row"):
        continue
    r = int(row.get("r"))
    
    row_dict = {}
    for cell in row:
        if not cell.tag.endswith("c"):
            continue
        ref = cell.get("r", "")
        col = "".join(filter(str.isalpha, ref))
        t = cell.get("t", "")
        
        v_tag = None
        for child in cell:
            if child.tag.endswith("v"):
                v_tag = child.text
        
        val = ""
        if v_tag is not None:
            val = shared_strings[int(v_tag)] if t == "s" and int(v_tag) < len(shared_strings) else v_tag
        row_dict[col] = val
    
    col_a = row_dict.get("A", "")
    col_h = row_dict.get("H", "")
    col_e = row_dict.get("E", "")
    col_i = row_dict.get("I", "")
    col_j = row_dict.get("J", "")
    col_l = row_dict.get("L", "")
    
    if col_a in ["1", "2", "3", "4", "5", "6", "7", "8"] or col_h:
        print(f"Row {r:3d}: A={col_a:2s} | Tenor={col_h:15s} | Strike={col_e:15s} | BBG_Prem={col_i:6s} | BBG_Swap={col_j:6s} | CP={col_l}")

z.close()
