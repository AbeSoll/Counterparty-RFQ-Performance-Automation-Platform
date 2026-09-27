"""QA boundary tests for the analytics engine — Risk score 20.

Targets: Decimal arithmetic precision, ranking tie-breaks, shared wins,
missing-metric penalty, weight normalization, performance tier boundaries,
zero-quote handling, and edge cases that could silently corrupt official
ranking results used in Front Office decisions.

Uses only synthetic fixtures; no operational data is loaded.
"""
import math
import pytest
from copy import deepcopy
from decimal import Decimal

from analytics_engine import (
    _decimal,
    _float,
    _average,
    _rank_eq,
    calculate_monthly_summary,
    calculate_session_summary,
    format_seconds,
    performance_tier,
    response_seconds,
)
from rfq_platform.domain.rules import (
    OFFICIAL_RANKING_WEIGHTS,
    PRICE_TIE_TOLERANCE,
    SLOW_RESPONSE_SECONDS,
    TIER_1_MAX_SCORE,
    TIER_2_MAX_SCORE,
)


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

def _minimal_session(**overrides):
    base = {
        "session_id": "20260901-01",
        "date": "2026-09-01",
        "rfq_t": "10:00:00",
        "tenor_band_pairs": [
            {"tenor": "Jan27", "band": "-5"},
            {"tenor": "Feb27", "band": "-5"},
        ],
        "bbg_benchmarks": {
            "Jan27|-5": {"premium": 2.0, "atm_strike": 80.0, "lower_strike": 75.0},
            "Feb27|-5": {"premium": 2.0, "atm_strike": 80.0, "lower_strike": 75.0},
        },
    }
    base.update(overrides)
    return base


def _cp_response(rfq_a="10:05:00", premiums=None, synthetic=False):
    premiums = premiums or [2.0, 2.0]
    quotes = [
        {"tenor": "Jan27", "band": "-5", "premium": premiums[0], "is_synthetic": synthetic, "atm_strike": 80.0, "lower_strike": 75.0},
        {"tenor": "Feb27", "band": "-5", "premium": premiums[1], "is_synthetic": synthetic, "atm_strike": 80.0, "lower_strike": 75.0},
    ]
    return {"rfq_a": rfq_a, "quotes": quotes}


# ---------------------------------------------------------------------------
# Decimal precision
# ---------------------------------------------------------------------------

class TestDecimalPrecision:
    """Financial arithmetic must never use native float rounding."""

    @pytest.mark.parametrize("value,expected", [
        (None, None), ("", None), ("NaN", None), ("Inf", None),
        (True, None), (False, None),
        (0, Decimal("0")), ("0.0001", Decimal("0.0001")),
        (1.23, Decimal("1.23")), ("-3.50", Decimal("-3.50")),
    ])
    def test_decimal_conversion_edge_cases(self, value, expected):
        assert _decimal(value) == expected

    def test_float_rounding_uses_half_up_not_bankers(self):
        # 0.00025 rounds to 0.0003 under ROUND_HALF_UP (not 0.0002 bankers)
        result = _float(Decimal("0.00025"), digits=4)
        assert result == 0.0003

    def test_average_of_empty_returns_none(self):
        assert _average([]) is None

    def test_average_preserves_exact_decimal(self):
        result = _average([Decimal("1.001"), Decimal("1.003")])
        assert result == Decimal("1.002")


# ---------------------------------------------------------------------------
# Response time calculations
# ---------------------------------------------------------------------------

class TestResponseSeconds:
    def test_normal_response_time(self):
        assert response_seconds("10:00:00", "10:05:30") == 330

    def test_midnight_rollover(self):
        assert response_seconds("23:55:00", "00:05:00", "2026-09-01") == 600

    def test_both_none_returns_none(self):
        assert response_seconds(None, None) is None

    def test_sent_only_returns_none(self):
        assert response_seconds("10:00:00", None) is None

    def test_12h_format(self):
        result = response_seconds("4:00 PM", "4:05 PM", "2026-09-01")
        assert result == 300

    def test_iso_datetime_pair(self):
        result = response_seconds("2026-09-01T10:00:00", "2026-09-01T10:10:00")
        assert result == 600

    def test_format_seconds_edge_cases(self):
        assert format_seconds(None) == "—"
        assert format_seconds(0) == "00:00:00"
        assert format_seconds(3661) == "01:01:01"
        assert format_seconds(-5) == "00:00:00"


# ---------------------------------------------------------------------------
# Performance tier classification
# ---------------------------------------------------------------------------

class TestPerformanceTier:
    @pytest.mark.parametrize("score,tier", [
        (1, "Tier 1 (Leader)"),
        (3, "Tier 1 (Leader)"),
        (Decimal("3.0"), "Tier 1 (Leader)"),
        (Decimal("3.01"), "Tier 2 (Competitive)"),
        (5, "Tier 2 (Competitive)"),
        (7, "Tier 2 (Competitive)"),
        (Decimal("7.0"), "Tier 2 (Competitive)"),
        (Decimal("7.01"), "Tier 3 (Follower)"),
        (100, "Tier 3 (Follower)"),
        (None, "Inactive"),
        ("", "Inactive"),
        ("not a number", "Inactive"),
    ])
    def test_tier_boundary(self, score, tier):
        assert performance_tier(score) == tier


# ---------------------------------------------------------------------------
# Rank equality (shared-win engine)
# ---------------------------------------------------------------------------

class TestRankEquality:
    def test_ascending_with_ties(self):
        values = {"A": Decimal("1"), "B": Decimal("2"), "C": Decimal("1")}
        ranks = _rank_eq(values, ascending=True)
        assert ranks["A"] == 1
        assert ranks["C"] == 1
        assert ranks["B"] == 3

    def test_descending_with_ties(self):
        values = {"A": Decimal("3"), "B": Decimal("5"), "C": Decimal("5")}
        ranks = _rank_eq(values, ascending=False)
        assert ranks["B"] == 1
        assert ranks["C"] == 1
        assert ranks["A"] == 3

    def test_none_values_get_dash(self):
        values = {"A": Decimal("1"), "B": None}
        ranks = _rank_eq(values, ascending=True)
        assert ranks["A"] == 1
        assert ranks["B"] == "-"

    def test_all_none_all_get_dash(self):
        values = {"A": None, "B": None}
        ranks = _rank_eq(values, ascending=True)
        assert all(r == "-" for r in ranks.values())


# ---------------------------------------------------------------------------
# Session summary: core calculations
# ---------------------------------------------------------------------------

class TestSessionSummary:
    def test_single_cp_wins_all(self):
        session = _minimal_session()
        result = calculate_session_summary(session, {"ANZ": _cp_response()})
        rows = {r["cp_name"]: r for r in result["cp_summaries"]}
        assert rows["ANZ"]["win_count"] == 2
        assert rows["ANZ"]["coverage_pct"] == 100.0
        assert rows["ANZ"]["rank"] == 1

    def test_empty_approved_cps(self):
        session = _minimal_session()
        result = calculate_session_summary(session, {})
        assert result["ranking_status"] == "not_applicable_no_activity"
        assert result["best_quotes"] == {}

    def test_zero_premium_is_not_eligible(self):
        session = _minimal_session()
        response = _cp_response(premiums=[0, 2.0])
        result = calculate_session_summary(session, {"ANZ": response})
        rows = {r["cp_name"]: r for r in result["cp_summaries"]}
        assert rows["ANZ"]["quote_count"] == 1
        assert rows["ANZ"]["coverage_pct"] == 50.0

    def test_negative_premium_is_not_eligible(self):
        session = _minimal_session()
        response = _cp_response(premiums=[-1, 2.0])
        result = calculate_session_summary(session, {"ANZ": response})
        rows = {r["cp_name"]: r for r in result["cp_summaries"]}
        assert rows["ANZ"]["quote_count"] == 1

    def test_price_tie_within_tolerance(self):
        session = _minimal_session()
        approved = {
            "ANZ": _cp_response(premiums=[2.0, 2.0]),
            "BNP": _cp_response(premiums=[2.0 + float(PRICE_TIE_TOLERANCE), 2.0]),
        }
        result = calculate_session_summary(session, approved)
        best = result["best_quotes"]["Jan27|-5"]
        assert best["is_shared_win"]
        assert sorted(best["best_cps"]) == ["ANZ", "BNP"]

    def test_price_tie_beyond_tolerance(self):
        session = _minimal_session()
        spread = float(PRICE_TIE_TOLERANCE) + 0.0001
        approved = {
            "ANZ": _cp_response(premiums=[2.0, 2.0]),
            "BNP": _cp_response(premiums=[2.0 + spread, 2.0]),
        }
        result = calculate_session_summary(session, approved)
        best = result["best_quotes"]["Jan27|-5"]
        assert not best["is_shared_win"]
        assert best["best_cp"] == "ANZ"

    def test_synthetic_excluded_when_requested(self):
        session = _minimal_session()
        approved = {"ANZ": _cp_response(premiums=[2.0, 2.0], synthetic=True)}
        result = calculate_session_summary(session, approved, include_synthetic=False)
        rows = {r["cp_name"]: r for r in result["cp_summaries"]}
        assert rows["ANZ"]["quote_count"] == 0
        assert rows["ANZ"]["synthetic_excluded_count"] == 2

    def test_missing_metric_penalised_not_advantaged(self):
        session = _minimal_session()
        approved = {
            "ANZ": _cp_response(rfq_a=None, premiums=[2.0, 2.0]),  # no rfq_a → missing speed
            "BNP": _cp_response(rfq_a="10:01:00", premiums=[2.0, 2.0]),
        }
        insights = {"ANZ": 5, "BNP": 5}
        result = calculate_session_summary(session, approved, insight_scores=insights)
        rows = {r["cp_name"]: r for r in result["cp_summaries"]}
        assert rows["ANZ"]["rank_resp"] == "-"
        assert "responsiveness" in rows["ANZ"]["scoring_missing_pillars"]
        assert rows["BNP"]["rank"] < rows["ANZ"]["rank"] or rows["BNP"]["rank"] == rows["ANZ"]["rank"]

    def test_bbg_delta_calculation(self):
        session = _minimal_session(bbg_benchmarks={
            "Jan27|-5": {"premium": 2.0, "atm_strike": 80.0, "lower_strike": 75.0},
            "Feb27|-5": {"premium": 2.5, "atm_strike": 80.0, "lower_strike": 75.0},
        })
        approved = {"ANZ": _cp_response(premiums=[2.1, 2.6])}
        result = calculate_session_summary(session, approved)
        rows = {r["cp_name"]: r for r in result["cp_summaries"]}
        assert rows["ANZ"]["avg_delta_bbg"] == pytest.approx(0.1, abs=0.001)

    def test_slow_response_flag(self):
        slow_minutes = (SLOW_RESPONSE_SECONDS // 60) + 5
        slow_time = f"10:{slow_minutes:02d}:00"
        session = _minimal_session()
        approved = {"ANZ": _cp_response(rfq_a=slow_time)}
        result = calculate_session_summary(session, approved)
        rows = {r["cp_name"]: r for r in result["cp_summaries"]}
        assert rows["ANZ"]["is_slow"] is True

    def test_fast_response_not_flagged_slow(self):
        session = _minimal_session()
        approved = {"ANZ": _cp_response(rfq_a="10:01:00")}
        result = calculate_session_summary(session, approved)
        rows = {r["cp_name"]: r for r in result["cp_summaries"]}
        assert rows["ANZ"]["is_slow"] is False


# ---------------------------------------------------------------------------
# Weight normalization
# ---------------------------------------------------------------------------

class TestWeightNormalization:
    def test_configured_weights_sum_to_one(self):
        total = sum(OFFICIAL_RANKING_WEIGHTS.values())
        assert total == Decimal("1.0")

    def test_effective_weights_sum_to_one_with_insight(self):
        session = _minimal_session()
        approved = {"ANZ": _cp_response(), "BNP": _cp_response(rfq_a="10:02:00")}
        insights = {"ANZ": 5, "BNP": 3}
        result = calculate_session_summary(session, approved, insight_scores=insights)
        total = sum(result["effective_weights"].values())
        assert abs(total - 1.0) < 1e-10

    def test_effective_weights_sum_to_one_without_insight(self):
        session = _minimal_session()
        approved = {"ANZ": _cp_response(), "BNP": _cp_response(rfq_a="10:02:00")}
        result = calculate_session_summary(session, approved)
        total = sum(result["effective_weights"].values())
        assert abs(total - 1.0) < 1e-10
        assert "insight" not in result["effective_weights"]


# ---------------------------------------------------------------------------
# Ranking status states
# ---------------------------------------------------------------------------

class TestRankingStatus:
    def test_no_activity(self):
        session = _minimal_session()
        result = calculate_session_summary(session, {})
        assert result["ranking_status"] == "not_applicable_no_activity"

    def test_no_insight_provisional(self):
        session = _minimal_session()
        approved = {"ANZ": _cp_response()}
        result = calculate_session_summary(session, approved)
        assert result["ranking_status"] == "provisional_no_fo_insight"

    def test_partial_insight_provisional(self):
        session = _minimal_session()
        approved = {"ANZ": _cp_response(), "BNP": _cp_response(rfq_a="10:02:00")}
        result = calculate_session_summary(session, approved, insight_scores={"ANZ": 5})
        assert result["ranking_status"] == "provisional_incomplete_fo_insight"

    def test_complete_insight_official(self):
        session = _minimal_session()
        approved = {"ANZ": _cp_response(), "BNP": _cp_response(rfq_a="10:02:00")}
        result = calculate_session_summary(session, approved,
                                           insight_scores={"ANZ": 5, "BNP": 3})
        assert result["ranking_status"] == "official"


# ---------------------------------------------------------------------------
# Inactive CP handling
# ---------------------------------------------------------------------------

class TestInactiveCPHandling:
    def test_inactive_cp_has_dash_rank(self):
        session = _minimal_session()
        approved = {
            "ANZ": _cp_response(),
            "BNP": {"rfq_a": "10:02:00", "quotes": []},  # no eligible quotes
        }
        result = calculate_session_summary(session, approved)
        rows = {r["cp_name"]: r for r in result["cp_summaries"]}
        if "BNP" in rows and not rows["BNP"]["has_activity"]:
            assert rows["BNP"]["rank"] == "-"
            assert rows["BNP"]["performance_tier"] == "Inactive"
            assert rows["BNP"]["weighted_score"] == "-"


# ---------------------------------------------------------------------------
# Monthly summary
# ---------------------------------------------------------------------------

class TestMonthlySummary:
    def test_single_session_monthly(self):
        session = _minimal_session()
        approved = {"ANZ": _cp_response(), "BNP": _cp_response(rfq_a="10:02:00")}
        sessions = {"20260901-01": {"session": session, "approved_cps": approved}}
        result = calculate_monthly_summary("2026-09", sessions)
        assert result["session_count"] == 1
        assert result["month"] == "2026-09"
        assert len(result["rankings"]) >= 2

    def test_multi_session_accumulation(self):
        s1 = _minimal_session(session_id="20260901-01", date="2026-09-01")
        s2 = _minimal_session(session_id="20260902-01", date="2026-09-02")
        approved = {"ANZ": _cp_response()}
        sessions = {
            "20260901-01": {"session": s1, "approved_cps": approved},
            "20260902-01": {"session": s2, "approved_cps": approved},
        }
        result = calculate_monthly_summary("2026-09", sessions)
        assert result["session_count"] == 2
        ranking = next(r for r in result["rankings"] if r["cp_name"] == "ANZ")
        assert ranking["total_quotes"] == 4  # 2 quotes × 2 sessions

    def test_selected_session_filter(self):
        s1 = _minimal_session(session_id="20260901-01", date="2026-09-01")
        s2 = _minimal_session(session_id="20260902-01", date="2026-09-02")
        approved = {"ANZ": _cp_response()}
        sessions = {
            "20260901-01": {"session": s1, "approved_cps": approved},
            "20260902-01": {"session": s2, "approved_cps": approved},
        }
        result = calculate_monthly_summary("2026-09", sessions,
                                           selected_session_ids=["20260901-01"])
        assert result["session_count"] == 1
        assert result["selected_session_ids"] == ["20260901-01"]

    def test_empty_sessions(self):
        result = calculate_monthly_summary("2026-09", {})
        assert result["session_count"] == 0
        assert result["rankings"] == []
        assert result["ranking_status"] == "not_applicable_no_activity"


# ---------------------------------------------------------------------------
# Output field validation
# ---------------------------------------------------------------------------

class TestOutputFields:
    """Ensure summary outputs contain all required fields without NaN or Infinity."""

    def test_all_numeric_fields_are_finite(self):
        session = _minimal_session()
        approved = {"ANZ": _cp_response(), "BNP": _cp_response(rfq_a="10:02:00")}
        result = calculate_session_summary(session, approved,
                                           insight_scores={"ANZ": 5, "BNP": 3})
        for row in result["cp_summaries"]:
            for key, value in row.items():
                if isinstance(value, float):
                    assert math.isfinite(value), f"{row['cp_name']}.{key} = {value}"

    def test_weighted_score_present_on_active(self):
        session = _minimal_session()
        approved = {"ANZ": _cp_response()}
        result = calculate_session_summary(session, approved)
        for row in result["cp_summaries"]:
            if row["has_activity"]:
                assert isinstance(row["weighted_score"], (int, float))
                assert isinstance(row["rank"], int)
            else:
                assert row["weighted_score"] == "-"
                assert row["rank"] == "-"

    def test_canon_cp_name_in_output(self):
        session = _minimal_session()
        approved = {"bnp": _cp_response()}  # lowercase input
        result = calculate_session_summary(session, approved)
        cp_names = [r["cp_name"] for r in result["cp_summaries"]]
        assert "BNP" in cp_names
