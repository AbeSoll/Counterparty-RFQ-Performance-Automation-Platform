"""
Test Context-Aware Sectional NLP Free-Text Parser
"""
import sys
import re
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from cp_parser.normalizers import normalize_tenor, clean_price, detect_band, safe_float
from cp_parser.models import TenorQuote

sample_text = """
17:03:35 Indic ICE BRENT APO PS
Jan27 74/69 @ 2.66
Feb27 73.50/68.50 @ 2.62
Mar27 73/68 @ 2.56

$10 wide PS with same ATM strikes as above
Jan27 4.50
Feb27 4.42
Mar27 4.35
"""

def parse_contextual_freetext(text: str):
    lines = [l.strip() for l in text.splitlines() if l.strip()]
    quotes = []
    
    # Track state
    current_band = None
    atm_memory = {}
    
    # Regex 1: Section header e.g. "$10 wide PS with same ATM strikes as above" or "$5 wide PS"
    re_section_10 = re.compile(r'(?i)(?:\$?\s*10(?:\s*usd|\$)?\s*(?:wide|protection|band|ps|put\s*spread)|(?:-10|\b10\b)\s*(?:wide|ps|put\s*spread))')
    re_section_5  = re.compile(r'(?i)(?:\$?\s*5(?:\s*usd|\$)?\s*(?:wide|protection|band|ps|put\s*spread)|(?:-5|\b5\b)\s*(?:wide|ps|put\s*spread))')
    
    # Regex 2: Slash strikes e.g. "Jan27 74/69 @ 2.66" or "Feb27 73.50/68.50 @ 2.62"
    re_slash = re.compile(
        r'(?i)\b([a-z]{3}[\s\-_]*\'?\d{0,2}|q[1-4][\s\-_]*\'?\d{0,2})'
        r'[\s\w\-\|\:,\(\)]*?'
        r'(\d{2,3}(?:\.\d{1,4})?)\s*[/\\-]\s*(\d{2,3}(?:\.\d{1,4})?)'
        r'[\s\w,a-z@:\(\)\$\/]*?'
        r'(\d{1,2}(?:\.\d{1,4})?)'
    )
    
    # Regex 3: Tenor + single price e.g. "Jan27 4.50" or "Jan27 @ 4.50" or "Jan27: 4.50"
    re_tenor_single = re.compile(
        r'(?i)^\s*([a-z]{3}[\s\-_]*\'?\d{0,2}|q[1-4][\s\-_]*\'?\d{0,2})'
        r'[\s:—–\-@\=]+'
        r'(\d{1,2}(?:\.\d{1,4})?)\s*$'
    )
    
    for line in lines:
        # Check section header
        if re_section_10.search(line):
            current_band = "-10"
            continue
        elif re_section_5.search(line):
            current_band = "-5"
            continue
            
        # 1. Try Slash strikes
        m_slash = re_slash.search(line)
        if m_slash:
            t_raw, k1_str, k2_str, prem_str = m_slash.groups()
            tenor = normalize_tenor(t_raw)
            if tenor:
                k1 = float(k1_str)
                k2 = float(k2_str)
                atm = max(k1, k2)
                lwr = min(k1, k2)
                prem = float(prem_str)
                band = detect_band(atm, lwr)
                atm_memory[tenor] = atm
                quotes.append(TenorQuote(tenor, band, atm, lwr, prem, atm))
                continue
                
        # 2. Try Tenor + Single Price (inherits ATM and band from section/memory)
        m_single = re_tenor_single.search(line)
        if m_single:
            t_raw, prem_str = m_single.groups()
            tenor = normalize_tenor(t_raw)
            if tenor:
                prem = float(prem_str)
                band = current_band or "-10"
                atm = atm_memory.get(tenor, 0.0)
                width = 5.0 if band == "-5" else 10.0
                lwr = round(atm - width, 4) if atm > 0 else 0.0
                quotes.append(TenorQuote(tenor, band, atm, lwr, prem, atm))
                continue

    return quotes

quotes = parse_contextual_freetext(sample_text)
print(f"Parsed {len(quotes)} quotes:")
for q in quotes:
    print(" ", q)
