import zipfile
import re
import xml.etree.ElementTree as ET
from datetime import datetime
from pathlib import Path

# Let's inspect how to read a dated sheet from FY2027 PCHP CP P&R Analysis.xlsx
z = zipfile.ZipFile("instructions/FY2027 PCHP CP P&R Analysis.xlsx")

# 1. Read shared strings
ss_root = ET.fromstring(z.read("xl/sharedStrings.xml").decode("utf-8"))
shared_strings = []
for si in ss_root:
    t_parts = [e.text for e in si.iter() if e.tag.endswith("t") and e.text]
    shared_strings.append("".join(t_parts))

def read_sheet_to_session(sheet_path, sheet_name):
    root = ET.fromstring(z.read(sheet_path).decode("utf-8"))
    
    # Read cells by row
    grid = {}
    for row in root.iter():
        if not row.tag.endswith("row"):
            continue
        r = int(row.get("r"))
        grid[r] = {}
        for c in row:
            if not c.tag.endswith("c"):
                continue
            ref = c.get("r")
            col = "".join(filter(str.isalpha, ref))
            t = c.get("t", "")
            v = [ch.text for ch in c if ch.tag.endswith("v")]
            val = ""
            if v:
                if t == "s":
                    idx = int(v[0])
                    val = shared_strings[idx] if idx < len(shared_strings) else ""
                else:
                    val = v[0]
            grid[r][col] = val

    # Extract session date and slot from row 17
    date_val = grid.get(17, {}).get("C", "2026-08-06")
    slot_val = grid.get(17, {}).get("B", "AM")
    
    # Structure blocks
    blocks = [
        {"band": "-5",  "tenor": "Jan27", "header_row": 17},
        {"band": "-5",  "tenor": "Feb27", "header_row": 32},
        {"band": "-5",  "tenor": "Mar27", "header_row": 47},
        {"band": "-5",  "tenor": "Q127",  "header_row": 62},
        {"band": "-10", "tenor": "Jan27", "header_row": 77},
        {"band": "-10", "tenor": "Feb27", "header_row": 92},
        {"band": "-10", "tenor": "Mar27", "header_row": 107},
        {"band": "-10", "tenor": "Q127",  "header_row": 122},
    ]
    
    cp_offsets = {
        0: "ANZ", 1: "BNP", 2: "CITI", 3: "CIMB/I", 4: "JPM",
        5: "MACQ", 6: "MLIL", 7: "MSCG", 8: "SCBB/S", 9: "TOTSA",
        10: "NATIXIS", 11: "ENGIE", 12: "SUMI", 13: "MERC", 14: "ICBC"
    }

    bbg_benchmarks = {}
    cp_quotes = {cp: {"cp_name": cp, "quotes": [], "rfq_a": "17:00:00"} for cp in cp_offsets.values()}

    for blk in blocks:
        h = blk["header_row"]
        tenor = blk["tenor"]
        band = blk["band"]
        b_key = f"{tenor}|{band}"
        
        # BBG values
        strike_raw = grid.get(h, {}).get("H", "")
        prem = grid.get(h, {}).get("I", "")
        swap = grid.get(h, {}).get("J", "")
        time_str = grid.get(h, {}).get("K", "16:35:00")
        
        atm_s = "0"
        lwr_s = "0"
        if "/" in strike_raw:
            parts = strike_raw.split("/")
            atm_s = parts[0].strip()
            lwr_s = parts[1].replace("ATM", "").strip()
            
        bbg_benchmarks[b_key] = {
            "tenor": tenor,
            "band": band,
            "atm_strike": atm_s,
            "lower_strike": lwr_s,
            "premium": prem,
            "swap_ref": swap,
            "timestamp": time_str
        }
        
        # CP rows
        for offset, cp in cp_offsets.items():
            r = h + offset
            row_data = grid.get(r, {})
            cp_prem = row_data.get("N", "")
            cp_swap = row_data.get("O", "")
            rfq_a = row_data.get("R", "")
            
            if cp_prem:
                cp_quotes[cp]["quotes"].append({
                    "tenor": tenor,
                    "band": band,
                    "premium": float(cp_prem) if cp_prem else 0.0,
                    "swap_ref": float(cp_swap) if cp_swap else 0.0,
                    "quote_type": "Indic",
                })
                if rfq_a and rfq_a != "NA":
                    cp_quotes[cp]["rfq_a"] = rfq_a

    # Filter approved CPs that have at least 1 quote
    approved = {cp: data for cp, data in cp_quotes.items() if len(data["quotes"]) > 0}
    
    return {
        "date": date_val,
        "session_type": slot_val,
        "bbg_benchmarks": bbg_benchmarks,
        "approved_cps": approved,
    }

print("=== INGESTING 6_Aug_26 (sheet5.xml) ===")
res_6 = read_sheet_to_session("xl/worksheets/sheet5.xml", "6_Aug_26")
print(f"Date: {res_6['date']}, Session: {res_6['session_type']}")
print(f"BBG Benchmarks count: {len(res_6['bbg_benchmarks'])}")
print(f"Approved CPs found: {len(res_6['approved_cps'])} CPs ->", list(res_6["approved_cps"].keys()))
for cp, data in list(res_6["approved_cps"].items())[:3]:
    print(f"  {cp}: {len(data['quotes'])} quotes, RFQ.A={data['rfq_a']}")

print("\n=== INGESTING 11_Aug_26 (sheet6.xml) ===")
res_11 = read_sheet_to_session("xl/worksheets/sheet6.xml", "11_Aug_26")
print(f"Date: {res_11['date']}, Session: {res_11['session_type']}")
print(f"BBG Benchmarks count: {len(res_11['bbg_benchmarks'])}")
print(f"Approved CPs found: {len(res_11['approved_cps'])} CPs ->", list(res_11["approved_cps"].keys()))
