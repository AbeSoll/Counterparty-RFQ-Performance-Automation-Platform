import zipfile
import xml.etree.ElementTree as ET

namespaces = [
    ("", "http://purl.oclc.org/ooxml/spreadsheetml/main"),
    ("r", "http://purl.oclc.org/ooxml/officeDocument/relationships"),
    ("v", "urn:schemas-microsoft-com:vml"),
    ("mc", "http://schemas.openxmlformats.org/markup-compatibility/2006"),
    ("x14ac", "http://schemas.microsoft.com/office/spreadsheetml/2009/9/ac"),
    ("xr", "http://schemas.microsoft.com/office/spreadsheetml/2014/revision"),
    ("xr2", "http://schemas.microsoft.com/office/spreadsheetml/2015/revision2"),
    ("xr3", "http://schemas.microsoft.com/office/spreadsheetml/2016/revision3"),
]
for prefix, uri in namespaces:
    ET.register_namespace(prefix, uri)

z = zipfile.ZipFile("instructions/FY2027 PCHP CP P&R Analysis.xlsx")
base_xml = z.read("xl/worksheets/sheet4.xml").decode("utf-8")
root = ET.fromstring(base_xml)

serialized = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n' + ET.tostring(root, encoding="utf-8").decode("utf-8")
print("SERIALIZED FIRST 350 CHARS:")
print(serialized[:350])
print("\nIs '<ns0:' in serialized?", "<ns0:" in serialized)
print("Is '<worksheet' in serialized?", "<worksheet" in serialized)
