"""
Test MACQ single-row 7-column format
"""
import sys
from pathlib import Path
from datetime import datetime

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from cp_parser.normalizers import extract_table_rows, clean_price, normalize_tenor, split_table_line

raw_text = """
Tenor\tSwap Ref\tBought Put Strike\t5 USD Protection Sold Put Strike\tOffer\t10 USD Protection Sold Put Strike\tOffer
Jan-27\t74.18\t74.00\t69.00\t2.56\t64.00\t4.43
Feb-27\t73.72\t73.70\t68.70\t2.55\t63.70\t4.47
Mar-27\t73.32\t73.30\t68.30\t2.49\t63.30\t4.43
Q127\t73.74\t73.70\t68.70\t2.54\t63.70\t4.45
"""

rows = extract_table_rows(raw_text, skip_header=True)
print(f"Extracted {len(rows)} rows:")
for r in rows:
    print(r)
