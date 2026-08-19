import zipfile
import xml.etree.ElementTree as ET

z = zipfile.ZipFile("instructions/FY2027 PCHP CP P&R Analysis.xlsx")
s4 = z.read("xl/worksheets/sheet4.xml").decode("utf-8")
root = ET.fromstring(s4)

print("ROW 17 (Header) CELLS:")
for c in root.iter():
    if c.tag.endswith("c") and c.get("r", "").endswith("17"):
        v = [ch.text for ch in c if ch.tag.endswith("v")]
        print(f"  {c.get('r')}: attrib={c.attrib}, val={v}")

print("\nROW 18 (CITI) CELLS:")
for c in root.iter():
    if c.tag.endswith("c") and c.get("r", "").endswith("18"):
        v = [ch.text for ch in c if ch.tag.endswith("v")]
        print(f"  {c.get('r')}: attrib={c.attrib}, val={v}")
