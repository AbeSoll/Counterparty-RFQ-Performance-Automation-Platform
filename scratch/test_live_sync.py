import sys
sys.path.insert(0, ".")
import zipfile
import re
import xml.etree.ElementTree as ET
from excel_writer import RFQExcelWriter
from session_manager import SessionManager

sm = SessionManager()
writer = RFQExcelWriter()

sess_6 = sm.load_session("20260806-PM")
res = writer.sync_to_master(sess_6["session"], sess_6["approved_cps"])
print("LIVE SYNC RESULT:", res)

# Inspect the master workbook
z = zipfile.ZipFile("instructions/FY2027 PCHP CP P&R Analysis.xlsx")
print("\nSHEETS IN MASTER AFTER SYNC:")
wb_xml = z.read("xl/workbook.xml").decode("utf-8")
for m in re.finditer(r'<sheet [^>]*name="([^"]+)"', wb_xml):
    print("  Sheet:", m.group(1))

# Check 6_Aug_26 sheet
s5 = z.read("xl/worksheets/sheet5.xml").decode("utf-8")
tree = ET.fromstring(s5)
print("\nFormulas count in sheet5 (6_Aug_26):", len([c for c in tree.iter() if c.tag.endswith("f")]))
print("Is <?xml declaration present:", s5.startswith("<?xml"))
print("Is ns0: present in sheet5:", "ns0:" in s5)
print("Is calcChain in master:", "xl/calcChain.xml" in z.namelist())
