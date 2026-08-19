import zipfile
import xml.etree.ElementTree as ET

z = zipfile.ZipFile("instructions/FY2027 PCHP CP P&R Analysis.xlsx")

# Inspect TemplateByDay (sheet3.xml)
s3 = z.read("xl/worksheets/sheet3.xml").decode("utf-8")
root = ET.fromstring(s3)

# Let's read shared strings
ss_root = ET.fromstring(z.read("xl/sharedStrings.xml").decode("utf-8"))
shared_strings = []
for si in ss_root:
    t_parts = [e.text for e in si.iter() if e.tag.endswith("t") and e.text]
    shared_strings.append("".join(t_parts))

print("TOTAL ROWS IN TemplateByDay:", len([r for r in root.iter() if r.tag.endswith("row")]))

# Print first 50 cells
print("\nFIRST 40 CELLS IN TemplateByDay:")
for row in root.iter():
    if not row.tag.endswith("row"):
        continue
    r_idx = int(row.get("r", 0))
    if r_idx in [16, 17, 18, 19, 31, 32, 33, 46, 47, 48]:
        cells = []
        for cell in row:
            ref = cell.get("r", "")
            t = cell.get("t", "")
            f = [ch.text for ch in cell if ch.tag.endswith("f")]
            v = [ch.text for ch in cell if ch.tag.endswith("v")]
            
            val_str = ""
            if v:
                if t == "s":
                    idx = int(v[0])
                    val_str = f"'{shared_strings[idx]}'" if idx < len(shared_strings) else f"str_idx_{idx}"
                else:
                    val_str = v[0]
            
            f_str = f" FORMULA={f[0]}" if f else ""
            cells.append(f"{ref}: {val_str}{f_str}")
        print(f"Row {r_idx}:", ", ".join(cells))
