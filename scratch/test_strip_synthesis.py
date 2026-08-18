"""
Test Strip & Quarterly Auto-Synthesis Engine
"""
import sys
import re
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from cp_parser.models import TenorQuote

def get_constituent_tenors(strip_tenor: str) -> list[str]:
    m = re.match(r'^(?:Q([1-4])|([1-4])Q)(\d{2,4})?$', strip_tenor, re.IGNORECASE)
    if not m:
        return []
    q_num = int(m.group(1) or m.group(2))
    yr = m.group(3) or ""
    q_map = {
        1: ["Jan", "Feb", "Mar"],
        2: ["Apr", "May", "Jun"],
        3: ["Jul", "Aug", "Sep"],
        4: ["Oct", "Nov", "Dec"],
    }
    months = q_map.get(q_num, [])
    return [f"{m}{yr}" for m in months]

def auto_synthesize_strip_quotes(quotes: list[TenorQuote], active_tenors: list[str]) -> list[TenorQuote]:
    """
    If an active session tenor is a quarterly/strip (e.g. Q127) and the CP did not quote it directly,
    synthesizes it as the arithmetic average of its constituent months (e.g. Jan27, Feb27, Mar27).
    """
    quotes_by_key = {f"{q.tenor.lower()}|{q.band}": q for q in quotes}
    synthesized = list(quotes)
    
    # Identify unique bands present
    bands = sorted(list(set(q.band for q in quotes))) or ["-5", "-10"]
    
    for t in active_tenors:
        constituents = get_constituent_tenors(t)
        if not constituents:
            continue
            
        for band in bands:
            key = f"{t.lower()}|{band}"
            if key in quotes_by_key:
                continue # Already explicitly quoted
                
            # Check if all constituent monthly quotes exist
            c_quotes = [quotes_by_key.get(f"{c.lower()}|{band}") for c in constituents]
            if all(cq is not None for cq in c_quotes):
                avg_atm  = round(sum(cq.atm_strike for cq in c_quotes) / len(c_quotes), 2)
                avg_swap = round(sum(cq.swap_ref for cq in c_quotes) / len(c_quotes), 2)
                avg_prem = round(sum(cq.premium for cq in c_quotes) / len(c_quotes), 3)
                
                # Determine band width
                width = abs(c_quotes[0].atm_strike - c_quotes[0].lower_strike)
                lwr = round(avg_atm - width, 2)
                
                synth_quote = TenorQuote(
                    tenor=t,
                    band=band,
                    atm_strike=avg_atm,
                    lower_strike=lwr,
                    premium=avg_prem,
                    swap_ref=avg_swap,
                    quote_type=f"Avg ({constituents[0][:3]}-{constituents[-1][:3]})",
                )
                synthesized.append(synth_quote)
                quotes_by_key[key] = synth_quote
                
    return synthesized

# Test with ANZ parsed quotes (6 quotes)
anz_quotes = [
    TenorQuote("Jan27", "-5", 74.0, 69.0, 2.66, 74.0),
    TenorQuote("Jan27", "-10", 74.0, 64.0, 4.50, 74.0),
    TenorQuote("Feb27", "-5", 73.5, 68.5, 2.62, 73.5),
    TenorQuote("Feb27", "-10", 73.5, 63.5, 4.42, 73.5),
    TenorQuote("Mar27", "-5", 73.0, 68.0, 2.56, 73.0),
    TenorQuote("Mar27", "-10", 73.0, 63.0, 4.35, 73.0),
]

active_tenors = ["Jan27", "Feb27", "Mar27", "Q127"]
all_quotes = auto_synthesize_strip_quotes(anz_quotes, active_tenors)

print(f"Original: {len(anz_quotes)} quotes -> Synthesized: {len(all_quotes)} quotes")
for q in all_quotes:
    print(f"  {q.tenor:6s} {q.band:3s} | ATM={q.atm_strike:6.2f} | Lwr={q.lower_strike:6.2f} | Prem={q.premium:5.3f} | Swap={q.swap_ref:6.2f} | Type={q.quote_type}")
