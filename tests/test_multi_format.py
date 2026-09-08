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


def test_icbc_context_blocks_accept_offer_before_equals():
    """ICBC may place ``offer`` before the equals sign and tenor on a header line."""
    text = """ICBC 17:38:33
    17:38:33 ICE Brent indics

    Jan27 ref 80.65
    80.65/75.65 put spread offer = 2.65
    80.65/70.65 put spread offer = 4.67

    Feb27 ref 79.70
    79.70/74.70 put spread offer = 2.62
    79.70/69.70 put spread offer = 4.63

    Mar27 ref 78.90
    78.90/73.90 put spread offer = 2.58
    78.90/68.90 put spread offer = 4.57

    Q127 ref 79.75
    79.75/74.75 put spread offer = 2.62
    79.75/69.75 put spread offer = 4.62
    """
    result = factory.parse("ICBC", text)

    assert result.is_complete is True
    assert result.quote_count == 8
    assert result.confidence == 0.95
    assert result.parse_errors == []

    jan5 = result.get_quote("Jan27", "-5")
    q110 = result.get_quote("Q127", "-10")
    assert jan5 is not None
    assert (jan5.atm_strike, jan5.lower_strike, jan5.premium, jan5.swap_ref) == (
        80.65,
        75.65,
        2.65,
        80.65,
    )
    assert q110 is not None
    assert (q110.atm_strike, q110.lower_strike, q110.premium) == (79.75, 69.75, 4.62)


def test_context_blocks_accept_reference_and_compact_ps_variants():
    text = """Ref Jan-27: $80.65
    $80.65 × $75.65 PS @ $2.65
    $80.65 / $70.65 PS: $4.67 offer
    """
    result = factory.parse("ICBC", text, expected=2, active_tenors=["Jan27"])

    assert result.quote_count == 2
    assert result.is_complete is True
    assert {quote.band for quote in result.quotes} == {"-5", "-10"}


def test_reference_lines_are_not_misclassified_as_quotes():
    """A fallback parser must not turn reference prices into premiums."""
    text = """ICBC 17:38:33
    Jan27 ref 80.65
    Feb27 ref 79.70
    Mar27 ref 78.90
    Q127 ref 79.75
    """
    result = factory.parse("ICBC", text)

    assert result.quote_count == 0
    assert result.confidence == 0.0
    assert any("No financially coherent" in error for error in result.parse_errors)


def test_inline_reference_matrix_is_available_to_every_counterparty():
    """Compact refs + two inline quotes is a universal fallback, not a CP-only rule."""
    text = """17:36:15 refs
    jan 80.65, feb 79.73, mar 78.94, 1q27 79.78

    jan 80.5/70.5 4.69 offer, 80.5/75.5 2.66 offer
    feb 79.5/69.5 4.59 offer, 79.5/74.5 2.59 offer
    mar 79/69, 4.6 offer, 79/74 2.59 offer
    1q27 79.5/69.5 4.59 offer, 79.5/74.5 2.60 offer
    """

    for cp_name in ("MSCG", "ICBC", "CITI", "ANZ"):
        result = factory.parse(cp_name, text)
        assert result.quote_count == 8, cp_name
        assert result.confidence == 0.95, cp_name
        assert result.parse_errors == [], cp_name

        jan10 = result.get_quote("Jan27", "-10")
        mar5 = result.get_quote("Mar27", "-5")
        q15 = result.get_quote("Q127", "-5")
        assert jan10 is not None
        assert (jan10.atm_strike, jan10.lower_strike, jan10.premium, jan10.swap_ref) == (
            80.5,
            70.5,
            4.69,
            80.65,
        )
        assert mar5 is not None
        assert (mar5.atm_strike, mar5.lower_strike, mar5.premium, mar5.swap_ref) == (
            79.0,
            74.0,
            2.59,
            78.94,
        )
        assert q15 is not None
        assert q15.swap_ref == 79.78


def test_transposed_swap_premium_matrix_synthesizes_missing_quarter():
    """Tenors may be columns while swap and band premiums are rows."""
    text = """17:46:25

              Jan-27  Feb-27  Mar-27
    Swap ref   80.8    79.82   79.01
    ATM-5      2.68    2.62    2.5
    ATM-10     4.72    4.59    4.47
    """
    result = factory.parse("SUMI", text)

    assert result.quote_count == 8
    # Six premiums were directly quoted; Q127 is derived from the three
    # monthly rows, so confidence must remain below full direct coverage.
    assert result.confidence == 0.8
    assert result.parse_errors == []

    feb10 = result.get_quote("Feb27", "-10")
    assert feb10 is not None
    assert (feb10.atm_strike, feb10.lower_strike, feb10.premium, feb10.swap_ref) == (
        79.82,
        69.82,
        4.59,
        79.82,
    )

    q15 = result.get_quote("Q127", "-5")
    q110 = result.get_quote("Q127", "-10")
    assert q15 is not None and q15.is_synthetic is True
    assert (q15.atm_strike, q15.lower_strike, q15.premium) == (79.88, 74.88, 2.6)
    assert q110 is not None and q110.is_synthetic is True
    assert (q110.atm_strike, q110.lower_strike) == (79.88, 69.88)
    assert abs(q110.premium - ((4.72 + 4.59 + 4.47) / 3)) < 1e-14


def test_ms_swap_reference_dual_premium_rows_collapse_duplicate_and_mark_derived_strikes():
    text = """16:56:29
    Swap ref +5 OTM +10 OTM
    Jan-27 82.61 2.66 4.61
    Feb-27 81.46 2.64 4.58
    Feb-27 81.46 2.64 4.58
    Mar-27 80.52 2.59 4.52
    1Q27 81.53 2.63 4.58
    """
    result = factory.parse("MSCG", text)

    assert result.quote_count == 8
    assert result.is_complete is True
    assert result.diagnostics["duplicate_quote_count"] == 2
    assert result.parse_errors == []
    assert result.coverage["direct_count"] == 0
    assert result.coverage["derived_count"] == 8
    assert all(
        quote.strike_source == "derived_from_configured_width"
        for quote in result.quotes
    )


def test_ms_dual_premium_header_maps_custom_seven_and_ten_widths():
    from cp_parser import ParseContext

    text = """Swap ref +7 OTM +10 OTM
    Jan-27 82.61 2.66 4.61
    Feb-27 81.46 2.64 4.58
    Mar-27 80.52 2.59 4.52
    1Q27 81.53 2.63 4.58
    """
    context = ParseContext(
        active_tenors=["Jan27", "Feb27", "Mar27", "Q127"],
        active_bands=["-7", "-10"],
        expected_keys=[
            "Jan27|-7", "Jan27|-10", "Feb27|-7", "Feb27|-10",
            "Mar27|-7", "Mar27|-10", "Q127|-7", "Q127|-10",
        ],
    )

    result = factory.parse("MSCG", text, context=context)

    assert result.is_complete is True
    assert {quote.band for quote in result.quotes} == {"-7", "-10"}
    assert all(abs(quote.atm_strike - quote.lower_strike) in {7.0, 10.0} for quote in result.quotes)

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


def test_bnpp_alias_uses_bnp_parser():
    text = """
    tenor\tswap ref\tput spread\toffer
    Jan-27\t80.65\t80.65/75.65\t2.76
    Jan-27\t80.65\t80.65/70.65\t4.80
    Feb-27\t79.72\t79.72/74.72\t2.71
    Feb-27\t79.72\t79.72/69.72\t4.72
    Mar-27\t78.92\t78.92/73.92\t2.63
    Mar-27\t78.92\t78.92/68.92\t4.61
    Jan27-Mar27\t79.77\t79.77/74.77\t2.70
    Jan27-Mar27\t79.77\t79.77/69.77\t4.71
    """
    res = factory.parse("BNPP", text, rfq_a=datetime(2026, 8, 24, 16, 52, 3))
    assert res.cp_name == "BNP"
    assert len(res.quotes) == 8
    assert res.is_complete is True


def test_mlil_alternate_ps_format_uses_atm_as_swap_ref():
    text = """
    MLIL
    Jan'27
    82/77ps .../2.61
    82/72ps .../4.50
    Feb'27
    81/76ps .../2.59
    81/71ps .../4.42
    Mar'27
    80/75ps .../2.55
    80/70ps .../4.42
    Q1'27
    81/76ps .../2.59
    81/71ps .../4.48
    """
    res = factory.parse("MLIL", text, rfq_a=datetime(2026, 8, 24, 16, 56, 38))
    assert len(res.quotes) == 8
    assert res.is_complete is True
    quote = res.get_quote("Jan27", "-5")
    assert quote.atm_strike == 82.0
    assert quote.swap_ref == 82.0


def test_anz_compact_format_keeps_first_slash_value_as_atm():
    text = """
    Jan27 82.50/77.50 & 72.50 2.63 & 4.52
    Feb27 81.75/76.75 & 71.75 2.59 & 4.42
    Mar27 80.75/75.75 & 70.75 2.55 & 4.42
    Q127 81.80/76.80 & 71.80 2.59 & 4.48
    """
    res = factory.parse("ANZ", text, rfq_a=datetime(2026, 8, 24, 17, 4, 59))
    assert len(res.quotes) == 8
    assert res.is_complete is True
    quote = res.get_quote("Jan27", "-10")
    assert quote.atm_strike == 82.50
    assert quote.lower_strike == 72.50
    assert quote.swap_ref == 82.50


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
