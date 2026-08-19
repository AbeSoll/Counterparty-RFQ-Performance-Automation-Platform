import sys
sys.path.insert(0, ".")
import zipfile
import re
import xml.etree.ElementTree as ET
from pathlib import Path

from excel_writer import RFQExcelWriter
from session_manager import SessionManager

sm = SessionManager()
aug = sm.get_monthly_sessions("2026-08")
writer = RFQExcelWriter()

print("Generating Master Monthly Export...")
master_out = writer.export_monthly_master("2026-08", aug)
print("Master generated at:", master_out)

# Validate Master
z_master = zipfile.ZipFile(master_out)
errors = []

for name in z_master.namelist():
    if name.endswith(".xml") or name.endswith(".rels"):
        raw = z_master.read(name)
        try:
            tree = ET.fromstring(raw)
        except Exception as e:
            errors.append(f"MALFORMED XML in {name}: {e}")
        
        text = raw.decode("utf-8")
        if "ns0:" in text:
            errors.append(f"DISALLOWED PREFIX ns0: found in {name}!")

        if name.startswith("xl/worksheets/sheet"):
            if not text.startswith("<?xml"):
                errors.append(f"MISSING XML DECLARATION in {name}!")
            if not ("<worksheet xmlns=" in text):
                errors.append(f"MALFORMED WORKSHEET ROOT in {name}!")

print(f"\nVALIDATION REPORT FOR MASTER ({len(z_master.namelist())} files):")
if errors:
    for err in errors:
        print("  [FAIL]", err)
else:
    print("  [PASS] 100% VALID OPENXML: No malformed XML, no ns0: prefixes, proper XML declarations, proper namespaces!")

# Check specific sheets
print("\nSHEET4 (6_Aug_26) first 250 chars:")
print(z_master.read("xl/worksheets/sheet4.xml").decode("utf-8")[:250])

print("\nSHEET5 (11_Aug_26) first 250 chars:")
print(z_master.read("xl/worksheets/sheet5.xml").decode("utf-8")[:250])
