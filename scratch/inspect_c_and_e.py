import zipfile
import xml.etree.ElementTree as ET

z = zipfile.ZipFile("instructions/FY2027 PCHP CP P&R Analysis.xlsx")

# Shared strings
ss_root = ET.fromstring(z.read("xl/sharedStrings.xml").decode("utf-8"))
shared_strings = []
for si in ss_root:
    t_parts = [e.text for e in si.iter() if e.tag.endswith("t") and e.text]
    shared_strings.append("".join(t_parts))

def print_row_header(sheet_file, sheet_name):
    s = z.read(sheet_file).decode("utf-8")
    root = ET.fromstring(s)
    print(f"\n--- {sheet_name} ({sheet_file}) ---")
    for r in [17, 32, 47, 62, 77, 92, 107, 122]:
        cells = {}
        for c in root.iter():
            if c.tag.endswith("c") and c.get("r") in [f"A{r}", f"B{r}", f"C{r}", f"E{r}", f"H{r}", f"I{r}", f"J{r}", f"K{r}"]:
                ref = c.get("r")
                t = c.get("t")
                v = [ch.text for ch in c if ch.tag.endswith("v")]
                val = ""
                if v:
                    if t == "s":
                        idx = int(v[0])
                        val = shared_strings[idx] if idx < len(shared_strings) else f"str_{idx}"
                    else:
                        val = v[0]
                cells[ref] = (c.attrib, val)
        print(f"Row {r}:", cells)

print_row_header("xl/worksheets/sheet3.xml", "TemplateByDay")
print_row_header("xl/worksheets/sheet5.xml", "6_Aug_26")
print_row_header("xl/worksheets/sheet6.xml", "11_Aug_26")
