"""
Debug multi-format parsing for CITI free-text
"""
import sys
from pathlib import Path
from datetime import datetime

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from cp_parser import CPParserFactory
from cp_parser.parsers.table_parsers import CITIParser
from cp_parser.universal_parser import UniversalAdaptiveParser

text = """
Jan27 Put Spread 80.63/75.63 @ 2.71
Jan27 Put Spread 80.63/70.63 @ 4.75
Feb27 Put Spread 79.70/74.70 @ 2.68
Feb27 Put Spread 79.70/69.70 @ 4.70
Mar27 Put Spread 79.05/74.05 @ 2.60
Mar27 Put Spread 79.05/69.05 @ 4.59
Q1-27 Put Spread 79.80/74.80 @ 2.67
Q1-27 Put Spread 79.80/69.80 @ 4.67
"""

print("--- CITIParser direct ---")
citi_p = CITIParser()
q1 = citi_p.parse(text)
print(f"Quotes: {len(q1.quotes)}, Conf: {q1.confidence}, Errors: {q1.parse_errors}")

print("\n--- UniversalAdaptiveParser direct ---")
u_p = UniversalAdaptiveParser()
q2 = u_p.parse(text)
print(f"Quotes: {len(q2.quotes)}, Conf: {q2.confidence}, Errors: {q2.parse_errors}")
for q in q2.quotes:
    print(" ", q)

print("\n--- Factory.parse ---")
f = CPParserFactory()
q3 = f.parse("CITI", text)
print(f"Quotes: {len(q3.quotes)}, Conf: {q3.confidence}")
