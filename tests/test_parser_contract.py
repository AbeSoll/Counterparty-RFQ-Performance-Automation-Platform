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
        "derived_count": 0,
        "total_count": 2,
        "expected_count": 2,
        "direct_ratio": 1.0,
        "total_ratio": 1.0,
        "missing_count": 0,
        "missing_keys": [],
    }
    assert payload["provenance"]["parse_context"]["rfq_date"] == "2027-08-11"
    assert "candidate_evaluations" in payload["diagnostics"]


def test_valid_extra_tenor_is_out_of_scope_not_a_parser_error():
    from cp_parser.factory import _audit_quotes
    from cp_parser.models import TenorQuote

    context = ParseContext(
        active_tenors=["Jan27"],
        active_bands=["-5"],
        expected_keys=["Jan27|-5"],
    )
    audited = _audit_quotes(
        [
            TenorQuote("Jan27", "-5", 80, 75, 2.5, 80),
            TenorQuote("Feb27", "-5", 79, 74, 2.4, 79),
        ],
        context,
    )

    assert [quote.tenor for quote in audited["quotes"]] == ["Jan27"]
    assert audited["invalid_count"] == 0
    assert audited["out_of_scope_count"] == 1
    assert audited["out_of_scope_quotes"][0]["tenor"] == "Feb27"


def test_identical_duplicate_tenor_band_is_collapsed_without_conflict():
    from cp_parser.factory import _audit_quotes
    from cp_parser.models import TenorQuote

    context = ParseContext(
        active_tenors=["Jan27"],
        active_bands=["-5"],
        expected_keys=["Jan27|-5"],
    )
    row = TenorQuote("Jan27", "-5", 80, 75, 2.5, 80)
    audited = _audit_quotes([row, TenorQuote("Jan27", "-5", 80, 75, 2.5, 80)], context)

    assert len(audited["quotes"]) == 1
    assert audited["duplicate_count"] == 1
    assert audited["conflict_count"] == 0


def test_cp_stated_quarterly_average_is_marked_synthetic():
    raw_text = "Q127 ref 79.50 (average)\n79.50/74.50 put spread offer = 2.60"
    context = ParseContext(
        active_tenors=["Q127"],
        active_bands=["-5"],
        expected_keys=["Q127|-5"],
    )

    result = CPParserFactory().parse("ICBC", raw_text, context=context)

    quote = result.get_quote("Q127", "-5")
    assert quote is not None
    assert quote.is_synthetic is True
    assert quote.strike_source == "cp_stated_average"
    assert quote.classification == "accepted_synthetic"


def test_ambiguous_width_is_not_silently_mapped_to_one_active_band():
    from cp_parser.factory import _audit_quotes
    from cp_parser.models import TenorQuote

    context = ParseContext(
        active_tenors=["Jan27"],
        active_bands=["-7", "-8"],
        band_widths={"-7": 7.0, "-8": 8.0},
        expected_keys=["Jan27|-7", "Jan27|-8"],
    )
    audited = _audit_quotes(
        [TenorQuote("Jan27", "other(7.5)", 80, 72.5, 2.5, 80)],
        context,
    )

    assert audited["quotes"] == []
    assert audited["ambiguous_count"] == 1
    assert audited["ambiguous_quotes"][0]["candidate_bands"] == ["-7", "-8"]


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


def test_atm_and_swap_ref_remain_distinct():
    """Verify that unrounded swap ref and ATM strike are preserved distinctly."""
    raw_text = "Jan27 80.50/75.50 @ 2.65 swap 80.65\nJan27 80.50/70.50 @ 4.60 swap 80.65"
    context = ParseContext(active_tenors=["Jan27"], active_bands=["-5", "-10"])
    result = CPParserFactory().parse("ANZ", raw_text, context=context)

    assert result.is_complete is True
    q5 = result.get_quote("Jan27", "-5")
    assert q5 is not None
    assert q5.atm_strike == 80.50
    assert q5.swap_ref == 80.65
    assert q5.lower_strike == 75.50


def test_multi_year_context_handles_future_year():
    """Dynamic context for FY2028 tenors extracts correctly without assuming 27."""
    raw_text = """
    Jan28: 82.00 / 77.00 @ 2.50, 82.00 / 72.00 @ 4.50
    Feb28: 81.50 / 76.50 @ 2.45, 81.50 / 71.50 @ 4.40
    Mar28: 81.00 / 76.00 @ 2.40, 81.00 / 71.00 @ 4.35
    """
    context = ParseContext(
        active_tenors=["Jan28", "Feb28", "Mar28", "Q128"],
        active_bands=["-5", "-10"],
        rfq_date="2027-08-11",
    )
    result = CPParserFactory().parse("UNIVERSAL", raw_text, context=context)
    assert result.is_complete is True
    # Q128 should be auto-synthesized from Jan28, Feb28, Mar28
    q1 = result.get_quote("Q128", "-5")
    assert q1 is not None
    assert q1.is_synthetic is True
    assert q1.atm_strike == 81.50  # mean(82, 81.5, 81)


def test_backend_validation_and_review_gate():
    """Test server-owned approval validation from web_app."""
    import pytest
    from web_app import (
        validate_approval_quotes,
        validate_review_gate,
        merge_approved_quotes,
        ApprovalValidationError,
    )

    active_tenors = ["Jan27", "Feb27"]
    active_bands = ["-5", "-10"]

    # 1. Reject zero quotes
    with pytest.raises(ApprovalValidationError):
        validate_approval_quotes([], active_tenors, active_bands)

    # 2. Reject invalid strike width (e.g. 80.0 - 72.0 = 8.0 for a -5 band)
    invalid_quotes = [
        {"tenor": "Jan27", "band": "-5", "atm_strike": 80.0, "lower_strike": 72.0, "premium": 2.5, "swap_ref": 80.0}
    ]
    with pytest.raises(ApprovalValidationError) as exc:
        validate_approval_quotes(invalid_quotes, active_tenors, active_bands)
    assert "strike width" in str(exc.value)

    # 3. Valid quotes clean pass
    valid_quotes = [
        {"tenor": "Jan27", "band": "-5", "atm_strike": 80.0, "lower_strike": 75.0, "premium": 2.5, "swap_ref": 80.0},
        {"tenor": "Jan27", "band": "-10", "atm_strike": 80.0, "lower_strike": 70.0, "premium": 4.5, "swap_ref": 80.0},
    ]
    cleaned, missing = validate_approval_quotes(valid_quotes, active_tenors, active_bands)
    assert len(cleaned) == 2
    assert "Feb27|-5" in missing

    # 4. Incomplete quotes require review acknowledgement
    with pytest.raises(ApprovalValidationError) as exc:
        validate_review_gate(cleaned, missing, {"review_acknowledged": False})
    assert "acknowledgement is required" in str(exc.value)

    # 5. Incomplete with acknowledgement and reason passes
    gate = validate_review_gate(
        cleaned,
        missing,
        {"review_acknowledged": True, "override_reason": "Approved partial quotes for urgent analysis"},
    )
    assert gate["status"] == "review_required"
    assert gate["review_acknowledged"] is True

    merged, modifications = merge_approved_quotes(valid_quotes, valid_quotes)
    assert merged[0]["premium_initial"] == "2.5"
    assert merged[0]["premium_final"] == "2.5"
    assert modifications == 0
    changed = [dict(quote, premium="2.5001") for quote in valid_quotes]
    merged, modifications = merge_approved_quotes(valid_quotes, changed)
    assert merged[0]["premium_final"] == "2.5001"
    assert modifications == 2
