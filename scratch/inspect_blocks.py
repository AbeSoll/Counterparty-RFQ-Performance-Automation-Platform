"""
Inspect all rows in 6_Aug_26 and TemplateFOComm with flexible tag matching
"""
import zipfile
import xml.etree.ElementTree as ET

z = zipfile.ZipFile("FY2027 PCHP CP P&R Analysis.xlsx")

ss_root = ET.fromstring(z.read("xl/sharedStrings.xml"))
shared_strings = []
for si in ss_root.iter():
    if si.tag.endswith("t"):
        shared_strings.append(si.text or "")

def get_row_data(sheet_path):
    root = ET.fromstring(z.read(sheet_path))
    rows_data = []
    for row in root.iter():
        if not row.tag.endswith("row"):
            continue
        r = row.get("r")
        row_dict = {}
        for cell in row:
            if not cell.tag.endswith("c"):
                continue
            ref = cell.get("r", "")
            col = "".join(filter(str.isalpha, ref))
            t = cell.get("t", "")
            
            # Find v and f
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
            row_dict[col] = (val, f_val)
        rows_data.append((int(r), row_dict))
    return rows_data

print("=" * 80)
print("  SHEET: 6_Aug_26 ROW MAPPING")
print("=" * 80)
for r, d in get_row_data("xl/worksheets/sheet4.xml"):
    # Look for structure headers
    col_a = d.get("A", ("", ""))[0]
    col_c = d.get("C", ("", ""))[0]
    col_h = d.get("H", ("", ""))[0]
    col_e = d.get("E", ("", ""))[0]
    col_l = d.get("L", ("", ""))[0]
    
    if col_a in ["1", "2", "3", "4", "5", "6", "7", "8"] and (col_h or col_e):
        print(f"\n[HEADER] Row {r:3d}: #{col_a} | Tenor={col_h} | Strike={col_e} | BBG_Prem={d.get('I', ('',''))[0]} | BBG_Swap={d.get('J', ('',''))[0]}")
    
    if col_l:
        prem = d.get("N", ("", ""))[0]
        swap = d.get("O", ("", ""))[0]
        rfq_a = d.get("R", ("", ""))[0]
        f_s = d.get("S", ("", ""))[1]
        print(f"  Row {r:3d}: CP={col_l:18s} Prem={prem:6s} Swap={swap:6s} RFQ.A={rfq_a:12s} S_Formula={f_s}")

print("\n" + "=" * 80)
print("  SHEET: TemplateFOComm ROW MAPPING")
print("=" * 80)
for r, d in get_row_data("xl/worksheets/sheet2.xml"):
    col_a = d.get("A", ("", ""))[0]
    col_c = d.get("C", ("", ""))[0]
    col_h = d.get("H", ("", ""))[0]
    col_e = d.get("E", ("", ""))[0]
    col_l = d.get("L", ("", ""))[0]
    
    if col_a in ["1", "2", "3", "4", "5", "6", "7", "8"] and (col_h or col_e):
        print(f"\n[HEADER] Row {r:3d}: #{col_a} | Tenor={col_h} | Strike={col_e}")
    if col_l:
        f_s = d.get("S", ("", ""))[1]
        print(f"  Row {r:3d}: CP={col_l:18s} S_Formula={f_s}")

z.close()
