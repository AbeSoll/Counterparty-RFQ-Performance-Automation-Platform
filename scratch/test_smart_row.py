"""
Test universal classification logic on MACQ, CITI, ANZ, CIMB, BNP, etc.
"""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from cp_parser.normalizers import normalize_tenor, safe_float, split_table_line, detect_band
from cp_parser.models import TenorQuote

def parse_row_smart(line: str):
    tokens = split_table_line(line)
    if len(tokens) < 2:
        return []
    
    tenor = None
    tenor_idx = -1
    for idx, tok in enumerate(tokens):
        t = normalize_tenor(tok)
        if t:
            tenor = t
            tenor_idx = idx
            break
    if not tenor:
        return []
    
    nums = []
    for idx, tok in enumerate(tokens):
        if idx == tenor_idx:
            continue
        p = safe_float(tok)
        if p is not None:
            nums.append(p)
            
    strikes = [n for n in nums if n >= 30.0]
    prems   = [n for n in nums if 0.01 <= n < 25.0]
    
    quotes = []
    if len(prems) >= 2:
        # Dual band in 1 row (like MACQ 7-col, ANZ, CIMB, SUMI)
        # Typically prems[0] is -5 and prems[1] is -10
        prem5 = min(prems[0], prems[1])
        prem10 = max(prems[0], prems[1])
        
        # Sort strikes descending: [swap/atm, atm, lwr5, lwr10]
        sorted_s = sorted(strikes, reverse=True)
        atm = sorted_s[0] if len(sorted_s) >= 1 else 0.0
        # If first strike was swap and second is very close, e.g. 74.18 and 74.00:
        swap = sorted_s[0]
        if len(sorted_s) >= 2 and abs(sorted_s[0] - sorted_s[1]) < 1.0:
            swap = sorted_s[0]
            atm = sorted_s[1]
            
        lower_strikes = [s for s in sorted_s if s < atm - 1.0]
        lwr5 = lower_strikes[0] if len(lower_strikes) >= 1 else (atm - 5.0)
        lwr10 = lower_strikes[-1] if len(lower_strikes) >= 2 else (atm - 10.0)
        
        quotes.append(TenorQuote(tenor, "-5", atm, lwr5, prem5, swap))
        quotes.append(TenorQuote(tenor, "-10", atm, lwr10, prem10, swap))
    elif len(prems) == 1:
        prem = prems[0]
        if len(strikes) >= 2:
            s_max = max(strikes[:2])
            s_min = min(strikes[:2])
            swap = strikes[2] if len(strikes) >= 3 else s_max
            band = detect_band(s_max, s_min)
            quotes.append(TenorQuote(tenor, band, s_max, s_min, prem, swap))
        elif len(strikes) == 1:
            atm = strikes[0]
            line_str = " ".join(tokens)
            band = "-10" if ("-10" in line_str or "10" in line_str and "5" not in line_str) else "-5"
            lwr = atm - (10.0 if band == "-10" else 5.0)
            quotes.append(TenorQuote(tenor, band, atm, lwr, prem, atm))
            
    return quotes

# Test MACQ 7-column
macq_lines = [
    "Jan-27\t74.18\t74.00\t69.00\t2.56\t64.00\t4.43",
    "Feb-27\t73.72\t73.70\t68.70\t2.55\t63.70\t4.47",
    "Mar-27\t73.32\t73.30\t68.30\t2.49\t63.30\t4.43",
    "Q127\t73.74\t73.70\t68.70\t2.54\t63.70\t4.45",
]

print("=== MACQ 7-Col Test ===")
for l in macq_lines:
    for q in parse_row_smart(l):
        print(" ", q)

# Test CITI 4-column
citi_lines = [
    "Jan\t80.63\t75.63\t2.71",
    "Jan\t80.63\t70.63\t4.75",
]
print("\n=== CITI Test ===")
for l in citi_lines:
    for q in parse_row_smart(l):
        print(" ", q)
