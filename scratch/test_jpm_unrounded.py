"""
Test JPM unrounded swap ref derivation
"""
import sys
from pathlib import Path
from datetime import datetime

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from cp_parser import CPParserFactory

factory = CPParserFactory()

jpm_text = """
JP: 17:16:41

Tenor\tRef\tPut 1\tPut 2\tPremium
27-Jan\t74.67\t74.70\t69.70\t2.66
27-Jan\t74.67\t74.70\t64.70\t4.58
27-Feb\t74.20\t74.20\t69.20\t2.61
27-Feb\t74.20\t74.20\t64.20\t4.52
27-Mar\t73.78\t73.80\t68.80\t2.58
27-Mar\t73.78\t73.80\t63.80\t4.49
1Q27\t74.22\t74.20\t69.20\t2.61
1Q27\t74.22\t74.20\t64.20\t4.52
"""

res = factory.parse("JPM", jpm_text)
print("=== JPM Parsed Quotes ===")
for q in res.quotes:
    print(f"Tenor: {q.tenor:6s} | Band: {q.band:3s} | ATM: {q.atm_strike:6.2f} | Lower: {q.lower_strike:6.2f} | Prem: {q.premium:5.2f} | SwapRef: {q.swap_ref:6.2f}")
