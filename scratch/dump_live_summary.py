"""
Dump text and cells from Live_Summary and Aug_26
"""
import zipfile
import xml.etree.ElementTree as ET

wb_path = r"instructions\FY2027 PCHP CP P&R Analysis.xlsx"

with zipfile.ZipFile(wb_path, 'r') as z:
    # Read shared strings
    shared_strings = []
    if "xl/sharedStrings.xml" in z.namelist():
        ss_xml = z.read("xl/sharedStrings.xml")
        ss_root = ET.fromstring(ss_xml)
        for elem in ss_root.iter():
            if elem.tag.endswith("t") and elem.text:
                shared_strings.append(elem.text)

    def print_sheet(sheet_file, label):
        print(f"\n{'='*60}\n  {label} ({sheet_file})\n{'='*60}")
        xml_data = z.read(sheet_file)
        root = ET.fromstring(xml_data)
        for row in root.iter():
            if row.tag.endswith("row"):
                r_num = row.attrib.get("r")
                cells = []
                for c in row.iter():
                    if c.tag.endswith("c"):
                        r_coord = c.attrib.get("r")
                        t = c.attrib.get("t")
                        v = c.find(".//{*}v")
                        f = c.find(".//{*}f")
                        val = v.text if v is not None else ""
                        if t == "s" and val.isdigit() and int(val) < len(shared_strings):
                            val = shared_strings[int(val)]
                        formula = f" [={f.text}]" if f is not None else ""
                        cells.append(f"{r_coord}:{val}{formula}")
                if cells:
                    print(f"Row {r_num:3s}: " + " | ".join(cells[:8]))

    print_sheet("xl/worksheets/sheet3.xml", "Live_Summary")
