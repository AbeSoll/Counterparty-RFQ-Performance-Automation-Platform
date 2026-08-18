"""
Inspect 11_Aug_26 (sheet5.xml) to see standard layout of 11 Aug 2026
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

print("=" * 80)
print("  SHEET: 11_Aug_26 (sheet5.xml) DETAILED LAYOUT")
print("=" * 80)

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
        f_tag = None
        for child in cell:
            if child.tag.endswith("v"):
                v_tag = child.text
            elif child.tag.endswith("f"):
                f_tag = child.text
        
        val = ""
        if v_tag is not None:
            val = shared_strings[int(v_tag)] if t == "s" and int(v_tag) < len(shared_strings) else v_tag
        row_dict[col] = (val, f_tag)
    
    col_a = row_dict.get("A", ("", ""))[0]
    col_b = row_dict.get("B", ("", ""))[0]
    col_c = row_dict.get("C", ("", ""))[0]
    col_e = row_dict.get("E", ("", ""))[0]
    col_h = row_dict.get("H", ("", ""))[0]
    col_i = row_dict.get("I", ("", ""))[0]
    col_j = row_dict.get("J", ("", ""))[0]
    col_k = row_dict.get("K", ("", ""))[0]
    col_l = row_dict.get("L", ("", ""))[0]
    
    if col_a in ["1", "2", "3", "4", "5", "6", "7", "8"] or col_h.startswith("Jan") or col_h.startswith("Feb") or col_h.startswith("Mar") or col_h.startswith("Q1"):
        print(f"\n--- Structure Row {r:3d} ---")
        print(f"   A:{col_a} | B:{col_b} | C:{col_c} | E:{col_e} | H:{col_h} | BBG_I:{col_i} | BBG_J:{col_j} | BBG_K:{col_k}")
    
    if col_l:
        prem = row_dict.get("N", ("", ""))[0]
        swap = row_dict.get("O", ("", ""))[0]
        rfq_t = row_dict.get("Q", ("", ""))[0]
        rfq_a = row_dict.get("R", ("", ""))[0]
        f_s = row_dict.get("S", ("", ""))[1]
        f_t = row_dict.get("T", ("", ""))[1]
        f_w = row_dict.get("W", ("", ""))[1]
        print(f"   Row {r:3d}: CP={col_l:14s} N(Prem)={prem:6s} O(Swap)={swap:6s} Q(T)={rfq_t:10s} R(A)={rfq_a:10s} S_Formula={f_s} W_Formula={f_w}")

z.close()
