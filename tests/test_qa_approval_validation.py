"""QA tests for approval validation, quote boundary rules, and business rules — Risk score 15.

Covers: approval binding (parse_id / rfq_revision matching), quote numeric
validation, premium ceiling, strike width enforcement, tenor/band matching,
and the review gate (Ready / Review Required / Blocked states).

Uses the validation functions directly with synthetic payloads.
"""
import math
import pytest

from web_app import (
    ApprovalContextError,
    ApprovalValidationError,
    validate_approval_binding,
    validate_approval_quotes,
    validate_review_gate,
    validate_tenor_band_pairs,
)
from rfq_platform.domain.rules import (
    canonical_cp_name,
    get_cp_classification,
    tenor_sort_key,
    band_sort_value,
    normalize_tenor_band_pairs,
    session_tenor_band_pairs,
    CP_ALIASES,
    CANONICAL_CPS,
)


# ---------------------------------------------------------------------------
# Canonical CP name resolution
# ---------------------------------------------------------------------------

class TestCanonicalCPNames:
    @pytest.mark.parametrize("alias,expected", [
        ("ANZ", "ANZ"), ("anz", "ANZ"), ("BNP", "BNP"), ("BNPP", "BNP"),
        ("CITI", "CITI"), ("CITIBANK", "CITI"), ("CIMB", "CIMB/I"),
        ("JPM", "JPM"), ("JP MORGAN", "JPM"), ("MACQ", "MACQ"),
        ("MACQUARIE", "MACQ"), ("MLIL", "MLIL"), ("BOFA", "MLIL"),
        ("MSCG", "MSCG"), ("MS", "MSCG"), ("MORGAN STANLEY", "MSCG"),
        ("SCB", "SCBB/S"), ("SCBB", "SCBB/S"), ("TOTSA", "TOTSA"),
        ("TOTAL", "TOTSA"), ("SUMI", "SUMI"), ("SUMITOMO", "SUMI"),
        ("MERC", "MERC"), ("MERCURIA", "MERC"), ("ICBC", "ICBC"),
    ])
    def test_alias_resolution(self, alias, expected):
        assert canonical_cp_name(alias) == expected

    def test_unknown_cp_preserved_as_uppercase(self):
        assert canonical_cp_name("newbank") == "NEWBANK"

    def test_none_returns_empty(self):
        assert canonical_cp_name(None) == ""

    def test_whitespace_stripped(self):
        assert canonical_cp_name("  anz  ") == "ANZ"


# ---------------------------------------------------------------------------
# CP classification
# ---------------------------------------------------------------------------

class TestCPClassification:
    @pytest.mark.parametrize("cp,expected", [
        ("TOTSA", "ISDA"), ("NATIXIS", "Non-ISDA"), ("SUMI", "Non-ISDA"),
        ("SCBB", "ISDA"), ("ENGIE", "Non-ISDA"), ("ICBC", "Non-ISDA"),
    ])
    def test_known_classification(self, cp, expected):
        assert get_cp_classification(cp) == expected

    def test_unknown_cp_is_unclassified(self):
        assert get_cp_classification("UNKNOWN_BANK") == "Unclassified"


# ---------------------------------------------------------------------------
# Tenor sorting
# ---------------------------------------------------------------------------

class TestTenorSorting:
    def test_monthly_before_quarterly(self):
        assert tenor_sort_key("Jan27") < tenor_sort_key("Q127")

    def test_month_ordering(self):
        assert tenor_sort_key("Jan27") < tenor_sort_key("Feb27") < tenor_sort_key("Mar27")

    def test_year_ordering(self):
        assert tenor_sort_key("Dec26") < tenor_sort_key("Jan27")

    def test_unknown_tenor_sorts_last(self):
        assert tenor_sort_key("Jan27") < tenor_sort_key("custom_tenor")

    def test_four_digit_year_sorts_same_as_two_digit(self):
        # The numeric year component is the same; only the display string differs
        key_4d = tenor_sort_key("Jan2027")
        key_2d = tenor_sort_key("Jan27")
        # Both resolve to year 2027, month index 0
        assert key_4d[:4] == key_2d[:4]  # (0, 2027, 0, 0) — same position


# ---------------------------------------------------------------------------
# Band sorting
# ---------------------------------------------------------------------------

class TestBandSorting:
    def test_numeric_bands(self):
        assert band_sort_value("-5") == 5.0
        assert band_sort_value("-10") == 10.0

    def test_non_numeric_band(self):
        assert band_sort_value("custom") == 999999.0


# ---------------------------------------------------------------------------
# Tenor-band pair normalization
# ---------------------------------------------------------------------------

class TestTenorBandPairs:
    def test_dict_format(self):
        pairs = normalize_tenor_band_pairs([
            {"tenor": "Feb27", "band": "-5"},
            {"tenor": "Jan27", "band": "-5"},
        ])
        assert pairs[0]["tenor"] == "Jan27"  # sorted
        assert pairs[1]["tenor"] == "Feb27"

    def test_string_format(self):
        pairs = normalize_tenor_band_pairs(["Jan27|-5", "Feb27|-5"])
        assert len(pairs) == 2

    def test_deduplication(self):
        pairs = normalize_tenor_band_pairs([
            {"tenor": "Jan27", "band": "-5"},
            {"tenor": "jan27", "band": "-5"},  # duplicate (case-insensitive)
        ])
        assert len(pairs) == 1

    def test_empty_returns_empty(self):
        assert normalize_tenor_band_pairs([]) == []
        assert normalize_tenor_band_pairs(None) == []

    def test_session_tenor_band_pairs_legacy(self):
        session = {"tenors": ["Jan27", "Feb27"], "bands": ["-5", "-10"]}
        pairs = session_tenor_band_pairs(session)
        assert len(pairs) == 4

    def test_session_tenor_band_pairs_explicit(self):
        session = {"tenor_band_pairs": [{"tenor": "Jan27", "band": "-5"}]}
        pairs = session_tenor_band_pairs(session)
        assert len(pairs) == 1


# ---------------------------------------------------------------------------
# Approval binding validation
# ---------------------------------------------------------------------------

class TestApprovalBinding:
    def _draft(self, **overrides):
        base = {"parse_id": "p1", "rfq_id": "20260901-01", "rfq_revision": "abc123"}
        base.update(overrides)
        return base

    def _body(self, **overrides):
        base = {"parse_id": "p1", "rfq_id": "20260901-01", "rfq_revision": "abc123"}
        base.update(overrides)
        return base

    def test_valid_binding_passes(self):
        validate_approval_binding(
            self._body(), self._draft(),
            current_rfq_id="20260901-01", current_rfq_revision="abc123"
        )

    def test_missing_parse_id_rejected(self):
        with pytest.raises(ApprovalContextError, match="parse_id"):
            validate_approval_binding(
                self._body(parse_id=""), self._draft(),
                current_rfq_id="20260901-01", current_rfq_revision="abc123"
            )

    def test_wrong_parse_id_rejected(self):
        with pytest.raises(ApprovalContextError, match="does not match"):
            validate_approval_binding(
                self._body(parse_id="wrong"), self._draft(),
                current_rfq_id="20260901-01", current_rfq_revision="abc123"
            )

    def test_rfq_changed_after_parse(self):
        with pytest.raises(ApprovalContextError, match="changed"):
            validate_approval_binding(
                self._body(), self._draft(),
                current_rfq_id="DIFFERENT-01", current_rfq_revision="abc123"
            )

    def test_rfq_revision_changed_after_parse(self):
        with pytest.raises(ApprovalContextError, match="changed"):
            validate_approval_binding(
                self._body(), self._draft(),
                current_rfq_id="20260901-01", current_rfq_revision="different"
            )


# ---------------------------------------------------------------------------
# Quote validation
# ---------------------------------------------------------------------------

class TestQuoteValidation:
    def _valid_quote(self, **overrides):
        base = {
            "tenor": "Jan27", "band": "-5",
            "premium": 2.5, "swap_ref": 80, "atm_strike": 80, "lower_strike": 75,
        }
        base.update(overrides)
        return base

    def test_valid_quotes_pass(self):
        quotes = [self._valid_quote()]
        cleaned, missing = validate_approval_quotes(quotes, ["Jan27"], ["-5"])
        assert len(cleaned) == 1
        assert cleaned[0]["premium"] == 2.5

    def test_premium_above_25_rejected(self):
        with pytest.raises(ApprovalValidationError, match="25"):
            validate_approval_quotes(
                [self._valid_quote(premium=25.0)], ["Jan27"], ["-5"]
            )

    def test_negative_premium_rejected(self):
        with pytest.raises(ApprovalValidationError, match="greater than zero"):
            validate_approval_quotes(
                [self._valid_quote(premium=-1.0)], ["Jan27"], ["-5"]
            )

    def test_nan_premium_rejected(self):
        with pytest.raises(ApprovalValidationError, match="finite"):
            validate_approval_quotes(
                [self._valid_quote(premium=float('nan'))], ["Jan27"], ["-5"]
            )

    def test_infinity_premium_rejected(self):
        with pytest.raises(ApprovalValidationError, match="finite"):
            validate_approval_quotes(
                [self._valid_quote(premium=float('inf'))], ["Jan27"], ["-5"]
            )

    def test_strike_width_mismatch_rejected(self):
        # Band -5 expects 5.0 width; giving 80-70=10 → mismatch
        with pytest.raises(ApprovalValidationError, match="strike width"):
            validate_approval_quotes(
                [self._valid_quote(lower_strike=70)], ["Jan27"], ["-5"]
            )

    def test_unknown_tenor_rejected(self):
        with pytest.raises(ApprovalValidationError, match="not active"):
            validate_approval_quotes(
                [self._valid_quote(tenor="Dec99")], ["Jan27"], ["-5"]
            )

    def test_duplicate_structure_rejected(self):
        with pytest.raises(ApprovalValidationError, match="Duplicate"):
            validate_approval_quotes(
                [self._valid_quote(), self._valid_quote()], ["Jan27"], ["-5"]
            )

    def test_missing_structures_reported(self):
        cleaned, missing = validate_approval_quotes(
            [self._valid_quote()],
            ["Jan27", "Feb27"], ["-5"]
        )
        assert any("Feb27" in m for m in missing)

    def test_empty_quotes_rejected(self):
        with pytest.raises(ApprovalValidationError, match="At least one"):
            validate_approval_quotes([], ["Jan27"], ["-5"])

    def test_boolean_premium_rejected(self):
        with pytest.raises(ApprovalValidationError, match="JSON number"):
            validate_approval_quotes(
                [self._valid_quote(premium=True)], ["Jan27"], ["-5"]
            )

    def test_market_value_above_500_rejected(self):
        with pytest.raises(ApprovalValidationError, match="market-value range"):
            validate_approval_quotes(
                [self._valid_quote(atm_strike=500, lower_strike=495)], ["Jan27"], ["-5"]
            )


# ---------------------------------------------------------------------------
# Tenor-band pair validation
# ---------------------------------------------------------------------------

class TestTenorBandPairValidation:
    def test_valid_pairs(self):
        pairs = validate_tenor_band_pairs([
            {"tenor": "Jan27", "band": "-5"},
            {"tenor": "Feb27", "band": "-5"},
        ])
        assert len(pairs) == 2

    def test_non_array_rejected(self):
        with pytest.raises(ApprovalValidationError, match="array"):
            validate_tenor_band_pairs("not an array")

    def test_empty_rejected(self):
        with pytest.raises(ApprovalValidationError, match="At least one"):
            validate_tenor_band_pairs([])

    def test_non_numeric_band_rejected(self):
        with pytest.raises(ApprovalValidationError, match="numeric"):
            validate_tenor_band_pairs([{"tenor": "Jan27", "band": "abc"}])


# ---------------------------------------------------------------------------
# Review gate
# ---------------------------------------------------------------------------

class TestReviewGate:
    def test_zero_quotes_blocked(self):
        with pytest.raises(ApprovalValidationError, match="Zero-quote"):
            validate_review_gate([], [], {})

    def test_complete_parse_ready(self):
        quotes = [{"tenor": "Jan27", "band": "-5", "premium": 2.5}]
        result = validate_review_gate(quotes, [], {})
        assert result["status"] in ("ready", "review_required")

    def test_missing_structures_flagged(self):
        quotes = [{"tenor": "Jan27", "band": "-5", "premium": 2.5}]
        missing = ["Feb27|-5"]
        # Missing structures require acknowledgement
        with pytest.raises(ApprovalValidationError, match="Review acknowledgement"):
            validate_review_gate(quotes, missing, {})
        # With acknowledgement and reason, it should pass
        result = validate_review_gate(quotes, missing, {
            "review_acknowledged": True,
            "review_reasons": ["Intentionally partial coverage"]
        })
        assert result["status"] == "review_required"
        assert len(result["missing_keys"]) > 0
