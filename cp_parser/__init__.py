"""
cp_parser — Counterparty RFQ Response Parser Engine
=====================================================
Parses Bloomberg Chat messages from all 15+ counterparties into
a standardised CPQuote structure, ready for Excel population.

Usage:
    from cp_parser import CPParserFactory

    factory = CPParserFactory()
    result  = factory.parse("CITI", raw_text, rfq_a_timestamp)

    print(result.is_complete)   # True if all 8 quotes parsed
    print(result.confidence)    # 0.0–1.0
    for q in result.quotes:
        print(q.tenor, q.band, q.premium, q.swap_ref)
"""

from cp_parser.factory import CPParserFactory
from cp_parser.models import CPQuote, ParseContext, TenorQuote

__all__ = ["CPParserFactory", "CPQuote", "ParseContext", "TenorQuote"]
__version__ = "2.1.0"
