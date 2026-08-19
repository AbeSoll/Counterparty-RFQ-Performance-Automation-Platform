import sys
sys.path.insert(0, ".")
import zipfile
import re
from excel_writer import RFQExcelWriter
from session_manager import SessionManager

sm = SessionManager()
aug = sm.get_monthly_sessions("2026-08")
writer = RFQExcelWriter()

master_out = writer.export_monthly_master("2026-08", aug)
z = zipfile.ZipFile(master_out)

s4 = z.read("xl/worksheets/sheet4.xml").decode("utf-8")
lines = s4.split("\n")

print("TOTAL LINES IN SHEET4:", len(lines))
for i, line in enumerate(lines[:10]):
    print(f"Line {i+1} (length {len(line)}): {line[:300]}")
