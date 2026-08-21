"""
test_multi_format.py — Comprehensive Multi-Format & Dynamic Pattern Switching Tests
===================================================================================
Tests that the parser engine gracefully handles counterparty format changes
(e.g., CITI sending free-text, MSCG sending tables, non-standard delimiters, etc.).
"""
import sys
import unittest
from pathlib import Path
from datetime import datetime

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from cp_parser import CPParserFactory
from cp_parser.factory import _round_half_up

factory = CPParserFactory()


def test_financial_rounding_uses_half_up():
    assert _round_half_up("1.2345", 3) == 1.235

def test_citi_switches_to_freetext():
    """CITI normally sends a table, but today sends free-text like MSCG."""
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
    res = factory.parse("CITI", text, rfq_a=datetime(2026, 8, 18, 16, 54, 31))
    assert res.cp_name == "CITI"
    assert len(res.quotes) == 8
    assert res.confidence >= 0.85
    assert res.is_complete is True


def test_mscg_switches_to_tsv_table():
    """MSCG normally sends free-text, but today sends a TSV table like CITI."""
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
    res = factory.parse("MSCG", text, rfq_a=datetime(2026, 8, 18, 16, 54, 31))
    assert res.cp_name == "MSCG"
    assert len(res.quotes) == 8
    assert res.is_complete is True


def test_anz_switches_to_slash_shorthand():
    """ANZ sends compact slash shorthand notation."""
    text = """
    Jan27 75.63/80.63 P 2.70
    Jan27 70.63/80.63 P 4.72
    Feb27 74.70/79.70 P 2.66
    Feb27 69.70/79.70 P 4.68
    Mar27 74.05/79.05 P 2.58
    Mar27 69.05/79.05 P 4.56
    Q127 74.80/79.80 P 2.65
    Q127 69.80/79.80 P 4.65
    """
    res = factory.parse("ANZ", text, rfq_a=datetime(2026, 8, 18, 16, 54, 31))
    assert res.cp_name == "ANZ"
    assert len(res.quotes) == 8
    assert res.is_complete is True


def test_macq_7column_single_row():
    """MACQ sends 7-column single-row table with both -5 and -10 bands."""
    text = """
    Tenor  Swap Ref  Bought Put Strike  5 USD Protection Sold Put Strike  Offer  10 USD Protection Sold Put Strike  Offer
    Jan-27 74.18  74.00  69.00  2.56  64.00  4.43
    Feb-27 73.72  73.70  68.70  2.55  63.70  4.47
    Mar-27 73.32  73.30  68.30  2.49  63.30  4.43
    Q127   73.74  73.70  68.70  2.54  63.70  4.45
    """
    res = factory.parse("MACQ", text, rfq_a=datetime(2026, 8, 18, 16, 58, 33))
    assert res.cp_name == "MACQ"
    assert len(res.quotes) == 8
    assert res.is_complete is True
    
    # Check Feb27 quotes
    q_feb5 = res.get_quote("Feb27", "-5")
    assert q_feb5 is not None
    assert q_feb5.premium == 2.55
    assert q_feb5.atm_strike == 73.70
    assert q_feb5.lower_strike == 68.70
    assert q_feb5.swap_ref == 73.72

    q_feb10 = res.get_quote("Feb27", "-10")
    assert q_feb10 is not None
    assert q_feb10.premium == 4.47
    assert q_feb10.atm_strike == 73.70
    assert q_feb10.lower_strike == 63.70


def test_totsa_labeled_format():
    """TOTSA sends custom colon-labeled message format."""
    text = """
    Jan27: ATM 80.63, Lower 75.63, Prem 2.71
    Jan27: ATM 80.63, Lower 70.63, Prem 4.75
    Feb27: ATM 79.70, Lower 74.70, Prem 2.68
    Feb27: ATM 79.70, Lower 69.70, Prem 4.70
    Mar27: ATM 79.05, Lower 74.05, Prem 2.60
    Mar27: ATM 79.05, Lower 69.05, Prem 4.59
    Q1-27: ATM 79.80, Lower 74.80, Prem 2.67
    Q1-27: ATM 79.80, Lower 69.80, Prem 4.67
    """
    res = factory.parse("TOTSA", text, rfq_a=datetime(2026, 8, 18, 16, 54, 31))
    assert res.cp_name == "TOTSA"
    assert len(res.quotes) == 8
    assert res.is_complete is True


def test_jpm_unrounded_swap_ref_exact_strikes():
    """JPM provides unrounded Ref (74.67) but rounded Put 1/2 (74.70/69.70). Strikes must follow Ref without rounding."""
    text = """
    JP: 17:16:41

    Tenor  Ref     Put 1   Put 2   Premium
    27-Jan 74.67   74.70   69.70   2.66
    27-Jan 74.67   74.70   64.70   4.58
    27-Feb 74.20   74.20   69.20   2.61
    27-Feb 74.20   74.20   64.20   4.52
    27-Mar 73.78   73.80   68.80   2.58
    27-Mar 73.78   73.80   63.80   4.49
    1Q27   74.22   74.20   69.20   2.61
    1Q27   74.22   74.20   64.20   4.52
    """
    res = factory.parse("JPM", text, rfq_a=datetime(2026, 8, 18, 17, 16, 41))
    assert res.cp_name == "JPM"
    assert len(res.quotes) == 8

    # Verify Jan27 uses unrounded 74.67 and 69.67 / 64.67
    q_jan5 = res.get_quote("Jan27", "-5")
    assert q_jan5 is not None
    assert q_jan5.atm_strike == 74.67
    assert q_jan5.lower_strike == 69.67
    assert q_jan5.swap_ref == 74.67
    assert q_jan5.premium == 2.66

    q_jan10 = res.get_quote("Jan27", "-10")
    assert q_jan10 is not None
    assert q_jan10.atm_strike == 74.67
    assert q_jan10.lower_strike == 64.67
    assert q_jan10.swap_ref == 74.67

    # Verify Mar27 uses unrounded 73.78 and 68.78
    q_mar5 = res.get_quote("Mar27", "-5")
    assert q_mar5.atm_strike == 73.78
    assert q_mar5.lower_strike == 68.78

    # Verify Q127 uses unrounded 74.22 and 69.22
    q_q15 = res.get_quote("Q127", "-5")
    assert q_q15.atm_strike == 74.22
    assert q_q15.lower_strike == 69.22


def test_contextual_10_wide_with_same_atm_strikes():
    """ANZ sends $5 wide with explicit strikes, followed by '$10 wide PS with same ATM strikes as above'."""
    text = """
    17:03:35 Indic ICE BRENT APO PS
    Jan27 74/69 @ 2.66
    Feb27 73.50/68.50 @ 2.62
    Mar27 73/68 @ 2.56

    $10 wide PS with same ATM strikes as above
    Jan27 4.50
    Feb27 4.42
    Mar27 4.35
    """
    res = factory.parse("ANZ", text, rfq_a=datetime(2026, 8, 18, 17, 3, 35), active_tenors=["Jan27", "Feb27", "Mar27", "Q127"])
    assert res.cp_name == "ANZ"
    assert len(res.quotes) == 8

    # Verify -5 band quotes
    q_jan5 = res.get_quote("Jan27", "-5")
    assert q_jan5 is not None
    assert q_jan5.atm_strike == 74.0
    assert q_jan5.lower_strike == 69.0
    assert q_jan5.premium == 2.66

    # Verify -10 band quotes (inherited ATM and calculated -10 lower strike)
    q_jan10 = res.get_quote("Jan27", "-10")
    assert q_jan10 is not None
    assert q_jan10.atm_strike == 74.0
    assert q_jan10.lower_strike == 64.0
    assert q_jan10.premium == 4.50

    q_feb10 = res.get_quote("Feb27", "-10")
    assert q_feb10 is not None
    assert q_feb10.atm_strike == 73.50
    assert q_feb10.lower_strike == 63.50
    assert q_feb10.premium == 4.42

    q_mar10 = res.get_quote("Mar27", "-10")
    assert q_mar10 is not None
    assert q_mar10.atm_strike == 73.0
    assert q_mar10.lower_strike == 63.0
    assert q_mar10.premium == 4.35

    # Verify synthesized Q127
    q_q15 = res.get_quote("Q127", "-5")
    assert q_q15 is not None
    assert q_q15.is_synthetic is True
    assert round(q_q15.premium, 3) == 2.613


if __name__ == "__main__":
    print("Running Multi-Format Adaptive Parser Tests...")
    test_citi_switches_to_freetext()
    print("[PASS] CITI switched to free-text")
    test_mscg_switches_to_tsv_table()
    print("[PASS] MSCG switched to TSV table")
    test_anz_switches_to_slash_shorthand()
    print("[PASS] ANZ switched to slash shorthand")
    test_macq_7column_single_row()
    print("[PASS] MACQ 7-column single-row table")
    test_jpm_unrounded_swap_ref_exact_strikes()
    print("[PASS] JPM unrounded Swap Ref exact strike derivation")
    test_contextual_10_wide_with_same_atm_strikes()
    print("[PASS] Contextual $10 wide section with inherited ATM strikes")
    test_totsa_labeled_format()
    print("[PASS] TOTSA custom labeled format")
    print("\n[ALL MULTI-FORMAT ADAPTIVE TESTS PASSED!]")
