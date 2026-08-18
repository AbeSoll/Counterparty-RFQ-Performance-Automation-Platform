import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from datetime import datetime
from cp_parser import CPParserFactory

factory = CPParserFactory()

text = """
Tenor  Swap Ref  Bought Put Strike  5 USD Protection Sold Put Strike  Offer  10 USD Protection Sold Put Strike  Offer
Jan-27 74.18  74.00  69.00  2.56  64.00  4.43
Feb-27 73.72  73.70  68.70  2.55  63.70  4.47
Mar-27 73.32  73.30  68.30  2.49  63.30  4.43
Q127   73.74  73.70  68.70  2.54  63.70  4.45
"""

res = factory.parse("MACQ", text, rfq_a=datetime(2026, 8, 18, 16, 58, 33))
print("Quotes count:", len(res.quotes))
for q in res.quotes:
    print(" ", q)
