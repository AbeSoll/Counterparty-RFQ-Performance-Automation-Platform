"""Synthetic-only regression proof for ATM eligibility, precision and timing."""

from copy import deepcopy
from decimal import Decimal
import json

import pytest

from analytics_engine import (
    _peer_eligible_cps,
    calculate_monthly_summary,
    calculate_session_summary,
    exact_response_seconds,
    response_seconds,
)


KEY = "Jan27|-5"


def _session(benchmarks=None):
    return {
        "session_id": "20261015-01",
        "date": "2026-10-15",
        "rfq_t": "10:00:00",
        "tenor_band_pairs": [{"tenor": "Jan27", "band": "-5"}],
        "bbg_benchmarks": benchmarks or {},
    }


def _response(premium="2.2", atm="80", lower="75", **quote_fields):
    return {
        "rfq_a": "10:01:00",
        "quotes": [{
            "tenor": "Jan27", "band": "-5", "premium": premium,
            "atm_strike": atm, "lower_strike": lower, **quote_fields,
        }],
    }


def _both(session, approved, **options):
    daily = calculate_session_summary(session, approved, **options)
    monthly = calculate_monthly_summary(
        "2026-10", {session["session_id"]: {
            "session": session, "approved_cps": approved,
        }}, **options,
    )
    return (
        daily,
        {row["cp_name"]: row for row in daily["cp_summaries"]},
        monthly,
        {row["cp_name"]: row for row in monthly["rankings"]},
    )


@pytest.mark.parametrize("bbg_price", ["2.5", None, "0", "-1", "NaN"])
def test_benchmark_terms_anchor_peer_pool_without_requiring_bbg_price(bbg_price):
    session = _session({KEY: {
        "premium": bbg_price, "atm_strike": "80", "lower_strike": "75",
    }})
    approved = {
        "ANZ": _response("2.2"),
        "BNP": _response("1.1", "70", "65"),
        "CITI": _response("2.4"),
    }
    original = deepcopy((session, approved))
    daily, rows, monthly, totals = _both(session, approved)

    assert daily["best_quotes"][KEY]["best_cps"] == ["ANZ"]
    assert daily["best_quotes"][KEY]["raw_best_premium"] == "2.2"
    for collection in (rows, totals, monthly["sessions"][0]["cp_metrics"]):
        assert collection["BNP"]["raw_avg_delta_best"] is None
        assert collection["BNP"]["raw_avg_delta_bbg"] is None
        assert collection["ANZ"]["raw_avg_delta_best"] == 0.0
        assert collection["CITI"]["raw_avg_delta_best"] == 0.2
    assert rows["BNP"]["quote_count"] == totals["BNP"]["total_quotes"] == 1
    assert rows["BNP"]["has_activity"]
    assert rows["BNP"]["win_count"] == totals["BNP"]["best_quote_count"] == 0
    assert "best" in rows["BNP"]["scoring_missing_pillars"]
    assert monthly["summary"]["market_delta_observation_count"] == (2 if bbg_price == "2.5" else 0)
    assert (session, approved) == original


@pytest.mark.parametrize("benchmark", [None, {"premium": "2.5"}, {"atm_strike": "80"}])
def test_no_bbg_uses_verified_compatible_explicit_peer_terms(benchmark):
    session = _session({KEY: benchmark} if benchmark is not None else {})
    approved = {
        "ANZ": _response("2.2", strike_source="quoted"),
        "BNP": _response("2.4", strike_source="quoted"),
        "CITI": _response("1.0", atm=None, lower=None),
    }
    daily, rows, _, totals = _both(session, approved)
    assert daily["best_quotes"][KEY]["best_cps"] == ["ANZ"]
    for collection in (rows, totals):
        assert collection["ANZ"]["raw_avg_delta_best"] == 0.0
        assert collection["BNP"]["raw_avg_delta_best"] == 0.2
        assert collection["CITI"]["raw_avg_delta_best"] is None
        assert collection["ANZ"]["raw_avg_delta_bbg"] is None
    assert rows["CITI"]["quote_count"] == 1


@pytest.mark.parametrize("reverse", [False, True])
def test_no_bbg_conflicting_strike_groups_abstain_independent_of_order(reverse):
    approved = {
        "ANZ": _response("2.2"), "BNP": _response("2.4"),
        "CITI": _response("1.1", "70", "65"),
    }
    if reverse:
        approved = dict(reversed(list(approved.items())))
    daily, rows, _, totals = _both(_session(), approved)
    assert daily["best_quotes"] == {}
    for cp in approved:
        assert rows[cp]["quote_count"] == totals[cp]["total_quotes"] == 1
        assert rows[cp]["raw_avg_delta_best"] is None
        assert totals[cp]["raw_avg_delta_best"] is None
        assert rows[cp]["win_count"] == totals[cp]["best_quote_count"] == 0


def test_no_bbg_checks_all_peers_not_only_one_tolerance_anchor():
    approved = {
        "ANZ": _response("2.2", "80.00009", "75.00009"),
        "BNP": _response("2.3", "80", "75"),
        "CITI": _response("2.4", "80.00018", "75.00018"),
    }
    daily, _, _, _ = _both(_session(), approved)
    assert daily["best_quotes"] == {}


@pytest.mark.parametrize("context", [False, True])
@pytest.mark.parametrize("fields", [
    {"atm_strike": None}, {"lower_strike": None},
    {"atm_strike": "0"}, {"lower_strike": "72"},
    {"strike_source": "assumed"}, {"strike_source": "inferred"},
    {"strike_source": "rfq_context"}, {"strike_source": "benchmark"},
])
def test_unverified_terms_preserve_availability_but_cannot_win(context, fields):
    benchmark = {KEY: {"premium": "2.5", "atm_strike": "80", "lower_strike": "75"}}
    approved = {"ANZ": _response("2.2")}
    approved["ANZ"]["quotes"][0].update(fields)
    daily, rows, _, totals = _both(_session(benchmark if context else {}), approved)
    assert daily["best_quotes"] == {}
    assert rows["ANZ"]["has_activity"]
    assert rows["ANZ"]["quote_count"] == totals["ANZ"]["total_quotes"] == 1
    assert rows["ANZ"]["raw_avg_delta_best"] is None
    assert totals["ANZ"]["raw_avg_delta_best"] is None


@pytest.mark.parametrize("context", [False, True])
@pytest.mark.parametrize("include", [False, True])
def test_synthetic_flag_still_controls_compatible_peer_offers(context, include):
    benchmark = {KEY: {"premium": "2.5", "atm_strike": "80", "lower_strike": "75"}}
    approved = {"ANZ": _response("2.2"), "BNP": _response("2.0", is_synthetic=True)}
    daily, rows, _, totals = _both(
        _session(benchmark if context else {}), approved, include_synthetic=include,
    )
    assert daily["best_quotes"][KEY]["best_cps"] == (["BNP"] if include else ["ANZ"])
    assert rows["BNP"]["quote_count"] == totals["BNP"]["total_quotes"] == int(include)
    assert rows["BNP"]["synthetic_excluded_count"] == int(not include)
    assert totals["BNP"]["synthetic_excluded_count"] == int(not include)
    assert rows["BNP"]["raw_avg_delta_bbg"] is None
    assert totals["BNP"]["raw_avg_delta_bbg"] is None


def test_default_includes_synthetic_but_never_mixes_its_incompatible_terms():
    session = _session({KEY: {"atm_strike": "80", "lower_strike": "75"}})
    daily, rows, _, totals = _both(session, {
        "ANZ": _response("2.2"),
        "BNP": _response("1.1", "70", "65", is_synthetic=True),
    })
    assert daily["include_synthetic"] is True
    assert rows["BNP"]["quote_count"] == 1
    assert daily["best_quotes"][KEY]["best_cps"] == ["ANZ"]
    assert totals["BNP"]["raw_avg_delta_best"] is None


def test_exact_best_premium_has_zero_self_delta_daily_and_monthly():
    daily, rows, monthly, totals = _both(_session(), {"ANZ": _response("2.0000000000000003")})
    assert daily["best_quotes"][KEY]["raw_best_premium"] == "2.0000000000000003"
    assert isinstance(daily["best_quotes"][KEY]["best_premium"], float)
    assert rows["ANZ"]["raw_avg_delta_best"] == 0.0
    assert monthly["sessions"][0]["cp_metrics"]["ANZ"]["raw_avg_delta_best"] == 0.0
    assert totals["ANZ"]["raw_avg_delta_best"] == 0.0
    json.dumps(daily)
    json.dumps(monthly)


def test_sub_float_price_difference_remains_in_raw_deltas_and_ranks():
    daily, rows, _, totals = _both(_session(), {
        "ANZ": _response("2.0000000000000003"),
        "BNP": _response("2.0000000000000004"),
    })
    assert daily["best_quotes"][KEY]["best_cps"] == ["ANZ", "BNP"]
    for collection in (rows, totals):
        assert collection["ANZ"]["raw_avg_delta_best"] == 0.0
        assert collection["BNP"]["raw_avg_delta_best"] == 1e-16
        assert collection["ANZ"]["rank_best"] == 1
        assert collection["BNP"]["rank_best"] == 2


@pytest.mark.parametrize("clock", [True, False])
def test_fractional_seconds_rank_daily_and_monthly_before_display_rounding(clock):
    session = _session()
    approved = {"ANZ": _response(), "BNP": _response()}
    approved["ANZ"]["rfq_a"] = "10:01:01.9" if clock else "2026-10-15T10:01:01.900000"
    approved["BNP"]["rfq_a"] = "10:01:01.1" if clock else "2026-10-15T10:01:01.100000"
    daily, rows, _, totals = _both(session, approved, insight_scores={"ANZ": 5, "BNP": 5})
    assert rows["ANZ"]["responsiveness_sec"] == 61.9
    assert rows["BNP"]["responsiveness_sec"] == 61.1
    assert isinstance(rows["ANZ"]["responsiveness_sec"], float)
    assert rows["ANZ"]["responsiveness_str"] == "00:01:02"
    assert rows["BNP"]["responsiveness_str"] == "00:01:01"
    for collection in (rows, totals):
        assert collection["ANZ"]["rank_resp"] == 2
        assert collection["BNP"]["rank_resp"] == 1
        assert collection["BNP"]["rank"] == 1
    assert daily["configured_weights"] == daily["effective_weights"] == {
        "bbg": 0.2, "best": 0.2, "best_quotes": 0.2, "responsiveness": 0.3, "insight": 0.1,
    }
    assert daily["missing_metric_policy"] == "worst_active_rank"
    assert response_seconds(session["rfq_t"], approved["ANZ"]["rfq_a"], session["date"]) == 61


def test_fractional_clock_parsing_and_rollover_retain_microseconds():
    assert exact_response_seconds("10:00:00.1", "10:01:02.0", "2026-10-15") == Decimal("61.9")
    assert exact_response_seconds("23:59:59", "00:00:00.9", "2026-10-15") == Decimal("1.9")


@pytest.mark.parametrize("include", [False, True])
def test_shared_candidate_helper_applies_premium_and_synthetic_eligibility(include):
    quotes = {
        "ANZ": _response("2.2")["quotes"][0],
        "BNP": _response("2.0", is_synthetic=True)["quotes"][0],
        "CITI": _response("0", "70", "65")["quotes"][0],
        "JPM": _response("NaN")["quotes"][0],
    }
    original = deepcopy(quotes)
    assert _peer_eligible_cps(quotes, {}, "-5", include_synthetic=include) == (
        {"ANZ", "BNP"} if include else {"ANZ"}
    )
    assert quotes == original


def test_cumulative_retains_quote_weighting_after_eligibility_exclusions():
    first = _session({KEY: {"premium": "2.5", "atm_strike": "80", "lower_strike": "75"}})
    first["tenor_band_pairs"].append({"tenor": "Feb27", "band": "-5"})
    first["bbg_benchmarks"]["Feb27|-5"] = {"premium": "2.5", "atm_strike": "80", "lower_strike": "75"}
    approved = {"ANZ": _response("2.2"), "BNP": _response("1.1", "70", "65")}
    for cp, premium in (("ANZ", "2.2"), ("BNP", "2.4")):
        approved[cp]["quotes"].append({**_response(premium)["quotes"][0], "tenor": "Feb27"})
    second = _session()
    second["session_id"] = "20261015-02"
    result = calculate_monthly_summary("2026-10", {
        first["session_id"]: {"session": first, "approved_cps": approved},
        second["session_id"]: {"session": second, "approved_cps": {
            "ANZ": _response("2.2"), "BNP": _response("2.8"),
        }},
    })
    rows = {row["cp_name"]: row for row in result["rankings"]}
    assert rows["BNP"]["raw_avg_delta_best"] == 0.4  # (0.2 + 0.6) / 2 eligible observations
    assert rows["BNP"]["total_quotes"] == 3
    assert result["summary"]["market_delta_observation_count"] == 3
