"""
Inspect sheet structures and shared strings properly
"""
import zipfile
import xml.etree.ElementTree as ET

wb_path = r"instructions\FY2027 PCHP CP P&R Analysis.xlsx"

with zipfile.ZipFile(wb_path, 'r') as z:
    for name in z.namelist():
        if "sheet" in name or "workbook" in name:
            print(name)
            
    wb_xml = z.read("xl/workbook.xml")
    root = ET.fromstring(wb_xml)
    for elem in root.iter():
        if elem.tag.endswith("sheet"):
            print("Sheet Tag:", elem.tag, elem.attrib)
