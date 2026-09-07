"""
test_cp_parsers.py
==================
Unit tests for all 15 CP parsers using verbatim sample data
taken from real Bloomberg Chat screenshots (Aug 6 & 11, 2026).

Run:
    python -m pytest tests/test_cp_parsers.py -v
or:
    python tests/test_cp_parsers.py
"""
from __future__ import annotations

import io
import os
import sys

# Force UTF-8 output so emoji/special chars don't crash on Windows console
if sys.platform == "win32" and hasattr(sys.stdout, "reconfigure"):
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from cp_parser import CPParserFactory

from cp_parser.models import EXPECTED_BANDS, EXPECTED_TENORS

factory = CPParserFactory()

# ===========================================================================
# Helper
# ===========================================================================
def run_test(cp: str, text: str, label: str = "") -> None:
    result = factory.parse(cp, text)
    status = "✅ PASS" if result.is_complete and result.confidence >= 0.7 else "⚠️  PARTIAL"
    if result.parse_errors:
        status = "❌ ERRORS"
    tag = f"[{label}]" if label else ""
    print(f"\n{'='*60}")
    print(f"  {cp} {tag}  {status}")
    print('='*60)
    print(result.summary())


# ===========================================================================
# ANZ  —  both bands in one row per tenor  (Aug 11, 2026)
# ===========================================================================
ANZ_TEXT = """Oct26 Brent Ref\t$89.84\t\t$5 Put Spread\t\t\t\t$10 Put Spr...
Tenor\tSwap Ref\tClient buy ATM Put Strike\tClient sell \tPut Strike\tNet Premium\tClient sell \tPut Strike\tNet Premium
Jan-27\t$80.50\t$80.50\t$75.50\t\t$2.77\t$70.50\t\t$4.80
Feb-27\t$79.50\t$79.50\t$74.50\t\t$2.80\t$69.50\t\t$4.78
Mar-27\t$79.00\t$79.00\t$74.00\t\t$2.80\t$69.00\t\t$4.76
Q127\t$80.00\t$80.00\t$75.00\t\t$2.80\t$70.00\t\t$4.83"""


# ===========================================================================
# BNP  —  dual row per tenor, spread as ATM/Lower  (Aug 11, 2026)
# ===========================================================================
BNP_TEXT = """tenor\tswap ref\tput spread\toffer
Jan-27\t80.65\t80.65/75.65\t2.76
Feb-27\t79.72\t79.72/74.72\t2.71
Mar-27\t78.92\t78.92/73.92\t2.63
Jan27-Mar27\t79.77\t79.77/74.77\t2.7
Jan-27\t80.65\t80.65/70.65\t4.8
Feb-27\t79.72\t79.72/69.72\t4.72
Mar-27\t78.92\t78.92/68.92\t4.61
Jan27-Mar27\t79.77\t79.77/69.77\t4.71"""


# ===========================================================================
# CITI  —  dual row per tenor  (Aug 11, 2026)
# ===========================================================================
CITI_TEXT = """Month\tATM Strike\tLower Put\tPremium
Jan\t80.63\t75.63\t2.71
Jan\t80.63\t70.63\t4.75
Feb\t79.70\t74.70\t2.68
Feb\t79.70\t69.70\t4.70
Mar\t79.05\t74.05\t2.60
Mar\t79.05\t69.05\t4.59
Q1\t79.80\t74.80\t2.67
Q1\t79.80\t69.80\t4.67"""


# ===========================================================================
# CIMB  —  single row, no strikes  (Aug 11, 2026)
# ===========================================================================
CIMB_TEXT = """Swap Ref\t+5 OTM\t+10 OTM
Jan-27\t80.78\t2.672\t4.544
Feb-27\t79.84\t2.662\t4.524
Mar-27\t79.04\t2.705\t4.514
Q127\t79.95\t2.65\t4.62"""


# ===========================================================================
# JPM  —  dual row, reversed tenor notation  (Aug 11, 2026)
# ===========================================================================
JPM_TEXT = """Tenor\tRef\tPut 1\tPut 2\tPremium
27-Jan\t80.77\t80.80\t75.80\t2.68
27-Jan\t80.77\t80.80\t70.80\t4.74
27-Feb\t79.84\t79.80\t74.80\t2.63
27-Feb\t79.84\t79.80\t69.80\t4.66
27-Mar\t79.03\t79.00\t74.00\t2.59
27-Mar\t79.03\t79.00\t69.00\t4.59
1Q27\t79.88\t79.90\t74.90\t2.63
1Q27\t79.88\t79.90\t69.90\t4.66"""


# ===========================================================================
# MACQ  —  dual row, inverted buy/sell terminology  (Aug 11, 2026)
# ===========================================================================
MACQ_TEXT = """Tenor\tSwap Ref\tSell Put Strike\tBuy Put Strike\tPremium (USD/BBL)
Jan-27\t80.6\t75.6\t80.6\t2.65
Jan-27\t80.6\t70.6\t80.6\t4.72
Feb-27\t79.7\t74.7\t79.7\t2.61
Feb-27\t79.7\t69.7\t79.7\t4.66
Mar-27\t79.0\t74.0\t79.0\t2.60
Mar-27\t79.0\t69.0\t79.0\t4.60
Q127\t79.9\t74.9\t79.9\t2.64
Q127\t79.9\t69.9\t79.9\t4.65"""


# ===========================================================================
# MLIL (BofA)  —  free text block format  (Aug 11, 2026)
# ===========================================================================
MLIL_TEXT = """jan x80.85
81/76 ... 2.81
81/71 ... 4.91

feb x79.85
80/75 ... 2.78
80/70 ... 4.85

mar x79.05
79/74 ... 2.68
79/69 ... 4.69

q1 x79.95
80/75 ... 2.75
80/70 ... 4.80"""


# ===========================================================================
# MS/MSCG  —  comma-separated inline  (Aug 6, 2026)
# ===========================================================================
MS_TEXT = """jan27 74/64 4.5 offer, feb27 74/64 4.56 offer, mar27 73/63 4.39 offer, q127 74/64 4.56 offer
jan27 74/69 2.61 offer, feb27 74/69 2.62 offer, mar27 73/68 2.52 offer, q127 74/69 2.62 offer
refs jan27 74.27, feb27 73.81, mar27 73.4, q127 73.83"""


# ===========================================================================
# NATIXIS  —  single row, no strikes  (Aug 11, 2026)
# ===========================================================================
NATIXIS_TEXT = """Swap\tATM - 5 usd PS\tATM -10 PS
Jan-27\t80.7\t2.69\t4.75
Feb-27\t79.76\t2.65\t4.69
Mar-27\t78.96\t2.6\t4.62
Q127\t79.81\t2.65\t4.69"""


# ===========================================================================
# SCB (compact — Aug 11, 2026)
# ===========================================================================
SCB_COMPACT_TEXT = """$5 ps\t$10ps\tSwap
Jan-27\t2.62\t4.67\t80.79
Feb-27\t2.59\t4.63\t79.85
Mar-27\t2.51\t4.49\t79.05
Q127\t2.57\t4.59\t79.90"""


# ===========================================================================
# SCB (date-range — Aug 6, 2026) — two tables sent consecutively
# ===========================================================================
SCB_DATERANGE_TEXT = """01-Jan-27\t31-Mar-27\t74.00\t69.00\t2.50
01-Jan-27\t31-Jan-27\t74.50\t69.50\t2.55
01-Feb-27\t28-Feb-27\t74.00\t69.00\t2.50
01-Mar-27\t31-Mar-27\t73.50\t68.50\t2.46
01-Jan-27\t31-Mar-27\t74.00\t64.00\t4.37
01-Jan-27\t31-Jan-27\t74.50\t64.50\t4.42
01-Feb-27\t28-Feb-27\t74.00\t64.00\t4.38
01-Mar-27\t31-Mar-27\t73.50\t63.50\t4.31"""


# ===========================================================================
# SUMITOMO  —  single row, no strikes  (Aug 11, 2026)
# ===========================================================================
SUMI_TEXT = """Tenor\tSwap\tATM - 5 PS\tATM -10 PS
Jan-27\t74.23\t2.62\t4.54
Feb-27\t73.77\t2.58\t4.48
Mar-27\t73.37\t2.54\t4.43
Q127\t73.79\t2.58\t4.48"""


# ===========================================================================
# TOTSA  —  two OTM-5 / OTM-10 blocks  (Aug 11, 2026)
# ===========================================================================
TOTSA_TEXT = """Brent AOP put spread

Petronas buy ATM put and sell Put OTM-5
jan-27 80.80/75.80    2.59
feb-27 79.85/74.85    2.54
mar-27 79/74          2.60
q1-27 79.85/74.85     2.53

Petronas buy ATM put and sell Put OTM-10
jan-27 80.80/70.80    4.52
feb-27 79.85/69.85    4.46
mar-27 79/69          4.58
q1-27 79.85/69.85     4.44
Ref is ATM strike
indic"""


# ===========================================================================
# ENGIE  —  "buy X put, sell Y put" format  (Aug 6, 2026)
# ===========================================================================
ENGIE_TEXT = """Jan27 buy 74.25 put, sell 69.25 put: 2.75
Jan27 buy 74.25 put, sell 64.25 put: 4.63
Feb27 buy 73.80 put, sell 68.80 put: 2.78
Feb27 buy 73.80 put, sell 63.80 put: 4.74
Mar27 buy 73.40 put, sell 68.40 put: 2.79
Mar27 buy 73.40 put, sell 63.40 put: 4.79
Q127 buy 73.80 put, sell 68.80 put: 2.85
Q127 buy 73.80 put, sell 63.80 put: 4.80"""


# ===========================================================================
# ICBC  —  per-tenor blocks with ref  (Aug 6, 2026)
# ===========================================================================
ICBC_TEXT = """Jan27 ref 74.35
74.35/69.35 put spread = 2.60 offer
74.35/64.35 put spread = 4.49 offer

Feb27 ref 73.85
73.85/68.85 put spread = 2.57 offer
73.85/63.85 put spread = 4.46 offer

Mar27 ref 73.45
73.45/68.45 put spread = 2.53 offer
73.45/63.45 put spread = 4.41 offer

Q127 ref 73.85
73.85/68.85 put spread = 2.56 offer
73.85/63.85 put spread = 4.45 offer"""


# ===========================================================================
# MERCURIA  —  compact ATM/$5/$10  (Aug 11, 2026)
# ===========================================================================
MERC_TEXT = """ATM\t$5PS\t$10PS
Jan\t80.70\t2.65\t4.75
Feb\t79.75\t2.60\t4.65
Mar\t79.00\t2.54\t4.56
Q1\t79.80\t2.59\t4.64"""


# ===========================================================================
# Main test runner
# ===========================================================================
if __name__ == "__main__":
    tests = [
        ("ANZ",     ANZ_TEXT,          "Aug11"),
        ("BNP",     BNP_TEXT,          "Aug11"),
        ("CITI",    CITI_TEXT,         "Aug11"),
        ("CIMB",    CIMB_TEXT,         "Aug11"),
        ("JPM",     JPM_TEXT,          "Aug11"),
        ("MACQ",    MACQ_TEXT,         "Aug11"),
        ("MLIL",    MLIL_TEXT,         "Aug11"),
        ("MSCG",    MS_TEXT,           "Aug6"),
        ("NATIXIS", NATIXIS_TEXT,      "Aug11"),
        ("SCBB",    SCB_COMPACT_TEXT,  "Aug11-compact"),
        ("SCBB",    SCB_DATERANGE_TEXT,"Aug6-daterange"),
        ("SUMI",    SUMI_TEXT,         "Aug11"),
        ("TOTSA",   TOTSA_TEXT,        "Aug11"),
        ("ENGIE",   ENGIE_TEXT,        "Aug6"),
        ("ICBC",    ICBC_TEXT,         "Aug6"),
        ("MERC",    MERC_TEXT,         "Aug11"),
    ]

    print("\n" + "="*60)
    print("  CP RESPONSE PARSER — TEST SUITE")
    print("  Source: Real Bloomberg Chat screenshots Aug 6 & 11, 2026")
    print("="*60)

    passed = 0
    partial = 0
    failed = 0

    for cp, text, label in tests:
        result = factory.parse(cp, text)
        ok = result.is_complete and result.confidence >= 0.7 and not result.parse_errors
        if ok:
            passed += 1
            status = "[PASS]"
        elif result.quote_count > 0:
            partial += 1
            status = "[PART]"
        else:
            failed += 1
            status = "[FAIL]"

        print(f"\n{status}  {cp:10s} [{label:16s}]  "
              f"Quotes={result.quote_count}/8  "
              f"Confidence={result.confidence:.0%}")

        if result.parse_errors:
            for err in result.parse_errors:
                print(f"         ↳ {err}")

        # Show spot-check for first tenor
        q = result.get_quote("Jan27", "-5")
        if q:
            print(f"         Jan27 -5:  ATM={q.atm_strike}  "
                  f"Lower={q.lower_strike}  Prem={q.premium}  Swap={q.swap_ref}")

    print(f"\n{'='*60}")
    print(f"  RESULTS: {passed} passed | {partial} partial | {failed} failed"
          f"  (out of {len(tests)} tests)")
    print("="*60)

    # For pytest compatibility
    def test_all_cps_parse():
        for cp, text, label in tests:
            result = factory.parse(cp, text)
            assert result.quote_count >= 6, (
                f"{cp} [{label}]: only {result.quote_count}/8 quotes — "
                f"errors: {result.parse_errors}"
            )

    def test_factory_unknown_cp():
        result = factory.parse("FAKECORP", "some text")
        assert result.confidence == 0.0
        assert result.quote_count == 0
        assert result.parse_errors

    def test_tenor_normalisation():
        result = factory.parse("JPM", JPM_TEXT)
        tenors = {q.tenor for q in result.quotes}
        assert "Jan27" in tenors
        assert "Q127" in tenors

    def test_band_detection():
        result = factory.parse("CITI", CITI_TEXT)
        bands = {(q.tenor, q.band) for q in result.quotes}
        assert ("Jan27", "-5")  in bands
        assert ("Jan27", "-10") in bands
