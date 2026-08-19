import sys
sys.path.insert(0, ".")
import zipfile
import re
import xml.etree.ElementTree as ET

# Register all namespaces
OPENXML_NAMESPACES = [
    ("", "http://purl.oclc.org/ooxml/spreadsheetml/main"),
    ("r", "http://purl.oclc.org/ooxml/officeDocument/relationships"),
    ("v", "urn:schemas-microsoft-com:vml"),
    ("mc", "http://schemas.openxmlformats.org/markup-compatibility/2006"),
    ("x14", "http://schemas.microsoft.com/office/spreadsheetml/2009/9/main"),
    ("x14ac", "http://schemas.microsoft.com/office/spreadsheetml/2009/9/ac"),
    ("x15", "http://schemas.microsoft.com/office/spreadsheetml/2010/11/main"),
    ("x15ac", "http://schemas.microsoft.com/office/spreadsheetml/2010/11/ac"),
    ("x16r2", "http://schemas.microsoft.com/office/spreadsheetml/2015/02/main"),
    ("xcalcf", "http://schemas.microsoft.com/office/spreadsheetml/2018/calcfeatures"),
    ("xdr", "http://purl.oclc.org/ooxml/drawingml/spreadsheetDrawing"),
    ("a", "http://purl.oclc.org/ooxml/drawingml/main"),
    ("a14", "http://schemas.microsoft.com/office/drawing/2010/main"),
    ("a16", "http://schemas.microsoft.com/office/drawing/2014/main"),
    ("xr", "http://schemas.microsoft.com/office/spreadsheetml/2014/revision"),
    ("xr2", "http://schemas.microsoft.com/office/spreadsheetml/2015/revision2"),
    ("xr3", "http://schemas.microsoft.com/office/spreadsheetml/2016/revision3"),
    ("xr6", "http://schemas.microsoft.com/office/spreadsheetml/2016/revision6"),
    ("xr10", "http://schemas.microsoft.com/office/spreadsheetml/2016/revision10"),
]
for prefix, uri in OPENXML_NAMESPACES:
    ET.register_namespace(prefix, uri)

z = zipfile.ZipFile("instructions/FY2027 PCHP CP P&R Analysis.xlsx")

# 1. Parse shared strings correctly
ss_root = ET.fromstring(z.read("xl/sharedStrings.xml").decode("utf-8"))
shared_strings = []
for si in ss_root:
    t_parts = []
    for elem in si.iter():
        if elem.tag.endswith("t") and elem.text:
            t_parts.append(elem.text)
    shared_strings.append("".join(t_parts))

print("Original shared string 0:", repr(shared_strings[0]))
print("Original shared string 1:", repr(shared_strings[1]))
print("Original shared string count:", len(shared_strings))
