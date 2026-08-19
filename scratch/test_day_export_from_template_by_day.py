import sys
sys.path.insert(0, ".")
import zipfile
import re
import xml.etree.ElementTree as ET
from excel_writer import RFQExcelWriter
from session_manager import SessionManager

sm = SessionManager()

# Create or load session for 2026-08-18
session_data = {
    "date": "2026-08-18",
    "session_type": "AM",
    "commodity": "Brent (CO1)",
    "rfq_t": "16:40:22",
    "tenors": ["Jan27", "Feb27", "Mar27", "Q127"],
    "bands": ["-5", "-10"],
    "bbg_benchmarks": {
        "Jan27|-5": {"atm_strike": "74.715", "lower_strike": "69.715", "premium": "2.59", "swap_ref": "74.715", "timestamp": "16:35:00"},
        "Feb27|-5": {"atm_strike": "74.229", "lower_strike": "69.229", "premium": "2.54", "swap_ref": "74.229", "timestamp": "16:35:00"},
    }
}
approved_cps = {
    "ANZ": {
        "rfq_a": "17:03:35",
        "quotes": [
            {"tenor": "Jan27", "band": "-5", "premium": "2.66", "swap_ref": "74.00"},
            {"tenor": "Feb27", "band": "-5", "premium": "2.62", "swap_ref": "73.50"},
        ]
    },
    "CITI": {
        "rfq_a": "16:54:32",
        "quotes": [
            {"tenor": "Jan27", "band": "-5", "premium": "2.67", "swap_ref": "74.29"},
            {"tenor": "Feb27", "band": "-5", "premium": "2.65", "swap_ref": "73.83"},
        ]
    }
}

writer = RFQExcelWriter()

# Test 1: Single day export
day_out = writer.export_session(session_data, approved_cps)
print("Generated Day Export:", day_out)

z_day = zipfile.ZipFile(day_out)
# Check 18_Aug_26 sheet
# Find sheet name for 18_Aug_26
wb_xml = z_day.read("xl/workbook.xml").decode("utf-8")
print("Sheets in day export:", [m for m in re.findall(r'<sheet [^>]*name="([^"]+)"', wb_xml)])

# Check new sheet XML
s_new = None
for name in z_day.namelist():
    if name.startswith("xl/worksheets/sheet"):
        txt = z_day.read(name).decode("utf-8")
        if "2026-08-18" in txt:
            s_new = name
            break

print("Sheet containing 2026-08-18:", s_new)
assert s_new is not None, "New sheet for 2026-08-18 not found!"

# Check formulas in s_new
tree = ET.fromstring(z_day.read(s_new))
formulas = [ch.text for ch in tree.iter() if ch.tag.endswith("f") and ch.text]
print(f"Total formula elements in cloned sheet ({s_new}):", len(formulas))
print("Sample formulas:", formulas[:5])
