"""Regression tests for the RFQ parser's audit and configuration contract."""

from cp_parser import CPParserFactory, ParseContext


def test_parse_context_preserves_raw_text_and_exposes_contract_fields():
    raw_text = """\nJan28 ref 81.25
81.25/76.25 put spread offer = 2.55
81.25/71.25 put spread offer = 4.48
\n"""
    context = ParseContext(
        active_tenors=["Jan28"],
        active_bands=["-5", "-10"],
        rfq_date="2027-08-11",
        commodity="Brent (CO1)",
    )

    result = CPParserFactory().parse("ICBC", raw_text, context=context)
    payload = result.to_dict()

    assert result.raw_text == raw_text
    assert result.is_complete is True
    assert payload["parser_version"]
    assert payload["selected_strategy"]
    assert payload["coverage"] == {
        "direct_count": 2,
        "synthetic_count": 0,
        "total_count": 2,
        "expected_count": 2,
        "direct_ratio": 1.0,
        "total_ratio": 1.0,
        "missing_count": 0,
        "missing_keys": [],
    }
    assert payload["provenance"]["parse_context"]["rfq_date"] == "2027-08-11"
    assert "candidate_evaluations" in payload["diagnostics"]


def test_configured_nonstandard_band_is_validated_by_its_width():
    raw_text = "\nJan28 81/74 @ 3.25\n"
    context = ParseContext(
        active_tenors=["Jan28"],
        active_bands=["-7"],
        band_widths={"-7": 7.0},
    )

    result = CPParserFactory().parse("ANZ", raw_text, context=context)

    assert result.is_complete is True
    assert result.raw_text == raw_text
    quote = result.get_quote("Jan28", "-7")
    assert quote is not None
    assert (quote.atm_strike, quote.lower_strike, quote.premium) == (81.0, 74.0, 3.25)


def test_conflicting_duplicate_is_surfaced_in_structured_diagnostics():
    raw_text = """Jan28 ref 81.25
81.25/76.25 put spread offer = 2.55
81.25/76.25 put spread offer = 2.75
"""
    context = ParseContext(active_tenors=["Jan28"], active_bands=["-5"])

    result = CPParserFactory().parse("ICBC", raw_text, context=context)

    conflicts = result.diagnostics["candidate_conflicts"]
    assert any(conflict["key"] == "Jan28|-5" for conflict in conflicts)
    assert result.confidence < 0.95


def test_synthetic_completion_does_not_receive_full_direct_confidence():
    raw_text = """          Jan-27  Feb-27  Mar-27
Swap ref   80.8    79.82   79.01
ATM-5      2.68    2.62    2.5
ATM-10     4.72    4.59    4.47
"""

    result = CPParserFactory().parse("SUMI", raw_text)

    assert result.is_complete is True
    assert result.coverage["direct_count"] == 6
    assert result.coverage["synthetic_count"] == 2
    assert result.confidence == 0.8
    assert result.confidence < 0.95


def test_expected_key_coverage_not_quote_list_length_drives_completeness():
    raw_text = "Jan28 81/76 @ 2.55\nJan28 81/76 @ 2.55"
    context = ParseContext(
        active_tenors=["Jan28"],
        active_bands=["-5", "-10"],
    )

    result = CPParserFactory().parse("ANZ", raw_text, context=context)

    assert result.is_complete is False
    assert result.coverage["missing_keys"] == ["Jan28|-10"]

