import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from cp_parser import CPParserFactory
from cp_parser.universal_parser import UniversalAdaptiveParser
from cp_parser.parsers.table_parsers import CITIParser

text = """
Month\tATM Strike\tLower Put\tPremium
Jan\t80.63\t75.63\t2.71
Jan\t80.63\t70.63\t4.75
Feb\t79.70\t74.70\t2.68
Feb\t79.70\t69.70\t4.70
Mar\t79.05\t74.05\t2.60
Mar\t79.05\t69.05\t4.59
Q1\t79.80\t74.80\t2.67
Q1\t79.80\t69.80\t4.67
"""

print("CITIParser quotes:", len(CITIParser().parse(text).quotes))
print("Universal quotes:", len(UniversalAdaptiveParser().parse(text).quotes))
for q in UniversalAdaptiveParser().parse(text).quotes:
    print(" ", q)

print("Factory quotes:", len(CPParserFactory().parse("MSCG", text).quotes))
