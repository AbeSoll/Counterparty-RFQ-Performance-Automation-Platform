import sys
sys.path.insert(0, ".")
import zipfile
import xml.etree.ElementTree as ET
from excel_writer import RFQExcelWriter
from session_manager import SessionManager

sm = SessionManager()
writer = RFQExcelWriter()

sess_6 = sm.load_session("20260806-PM")
out_6 = writer.export_session(sess_6["session"], sess_6["approved_cps"])
print("Single day export generated:", out_6)

z = zipfile.ZipFile(out_6)
for name in z.namelist():
    if name.endswith(".xml") or name.endswith(".rels"):
        try:
            ET.fromstring(z.read(name))
        except Exception as e:
            print("ERROR in", name, e)

print("Check sheet4.xml in day export:")
s4 = z.read("xl/worksheets/sheet4.xml").decode("utf-8")
print("  Starts with <?xml:", s4.startswith("<?xml"))
print("  Contains <worksheet:", "<worksheet" in s4)
print("  Contains <ns0::", "<ns0:" in s4)
print("  CALCCHAIN in zip:", "xl/calcChain.xml" in z.namelist())
