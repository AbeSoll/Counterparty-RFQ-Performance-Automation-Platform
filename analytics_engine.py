"""Pure, auditable calculation engine for daily and cumulative RFQ analytics."""

from __future__ import annotations
from rfq_platform.domain.counterparties import session_cps, session_category, combined_category
from rfq_platform.domain.time import infer_response_datetime

from datetime import date, datetime, time, timedelta
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP, localcontext
from typing import Any, Dict, Iterable, Mapping, Optional

from rfq_platform.domain.rules import (
    BEST_QUOTE_PILLAR_BASIS,
    CALCULATION_VERSION,
    CANONICAL_CPS,
    EXCLUDE_SYNTHETIC_FROM_OFFICIAL_RANKING,
    FO_INSIGHT_ENABLED,
    OFFICIAL_RANKING_WEIGHTS,
    PRICE_TIE_TOLERANCE,
    RANKING_POLICY_VERSION,
    SLOW_RESPONSE_SECONDS,
    TIER_1_MAX_SCORE,
    TIER_2_MAX_SCORE,
    canonical_cp_name,
    get_cp_classification,
)
from rfq_platform.domain.rules import session_tenor_band_pairs


def _decimal(value: Any) -> Optional[Decimal]:
    if value is None or isinstance(value, bool):
        return None
    text = str(value).strip()
    if not text:
        return None
    try:
        result = Decimal(text)
    except (InvalidOperation, ValueError):
        return None
    return result if result.is_finite() else None


def _float(value: Optional[Decimal], digits: int = 4) -> Optional[float]:
    if value is None:
        return None
    quantum = Decimal(1).scaleb(-digits)
    return float(value.quantize(quantum, rounding=ROUND_HALF_UP))


def _average(values: Iterable[Decimal]) -> Optional[Decimal]:
    items = list(values)
    with localcontext() as context:
        context.prec = 100
        return sum(items, Decimal("0")) / Decimal(len(items)) if items else None


# PB-01: Numeric representation tolerance for strike matching against Bloomberg benchmarks
STRIKE_MATCH_TOLERANCE = Decimal("0.0001")


def _is_benchmark_comparable(quote: Any, benchmark: Any, band: Optional[Any] = None) -> bool:
    """Use the same direct, verified-strike eligibility as the dashboard."""
    return _benchmark_mismatch_reason(quote, benchmark, band) is None


def _benchmark_mismatch_reason(quote, benchmark, band):
    """Shared Standard BBG eligibility; missing evidence is not a strike match."""
    if not isinstance(quote, Mapping) or not isinstance(benchmark, Mapping):
        return 'missing_strikes'
    if quote.get('is_synthetic'):
        return 'calculated'
    strikes = [_decimal(obj.get(key)) for obj in (quote, benchmark)
               for key in ('atm_strike', 'lower_strike')]
    if any(value is None or value <= 0 for value in strikes):
        return 'missing_strikes'
    q_atm, q_lower, b_atm, b_lower = strikes
    width = _decimal(band)
    if width is None or width == 0:
        return 'structure_mismatch'
    width = abs(width)
    if (abs((q_atm - q_lower) - width) > STRIKE_MATCH_TOLERANCE
            or abs((b_atm - b_lower) - width) > STRIKE_MATCH_TOLERANCE):
        return 'structure_mismatch'
    if (abs(q_atm - b_atm) > STRIKE_MATCH_TOLERANCE
            or abs(q_lower - b_lower) > STRIKE_MATCH_TOLERANCE):
        return 'strike_mismatch'
    if quote.get('strike_source') in {'inferred', 'assumed', 'rfq_context', 'benchmark'}:
        return 'assumed_terms'
    return None


def performance_tier(weighted_score: Any) -> str:
    """Classify a lower-is-better weighted rank score using approved thresholds."""
    score = _decimal(weighted_score)
    if score is None:
        return "Inactive"
    if score <= TIER_1_MAX_SCORE:
        return "Tier 1 (Leader)"
    if score <= TIER_2_MAX_SCORE:
        return "Tier 2 (Competitive)"
    return "Tier 3 (Follower)"


def _normalise_tenor(value: Any) -> str:
    text = str(value or "").strip()
    if text.lower().endswith(" avg"):
        text = text[:-4].strip()
    return text.lower()


def _parse_datetime(value: Any, session_date: Any = None) -> Optional[datetime]:
    if value in (None, ""):
        return None
    if isinstance(value, datetime):
        return value
    if isinstance(value, time):
        base = _parse_date(session_date) or date.today()
        return datetime.combine(base, value)

    text = str(value).strip()
    if not text:
        return None
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
        if "T" in text or " " in text:
            return parsed
    except ValueError:
        pass

    base = _parse_date(session_date) or date.today()
    for fmt in ("%H:%M:%S", "%H:%M", "%I:%M:%S %p", "%I:%M %p"):
        try:
            parsed_time = datetime.strptime(text, fmt).time()
            return datetime.combine(base, parsed_time)
        except ValueError:
            continue
    return None


def _parse_date(value: Any) -> Optional[date]:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    try:
        return date.fromisoformat(str(value or "")[:10])
    except ValueError:
        return None


def exact_response_seconds(rfq_t: Any, rfq_a: Any, session_date: Any = None) -> Optional[Decimal]:
    sent = _parse_datetime(rfq_t, session_date)
    arrived = _parse_datetime(rfq_a, session_date)
    if arrived and isinstance(rfq_a, str) and 'T' not in rfq_a and ' ' not in rfq_a and session_date:
        try:
            arrived = infer_response_datetime(session_date, rfq_t, rfq_a)
        except ValueError:
            pass
    if not sent or not arrived:
        return None
    if sent.tzinfo is not None and arrived.tzinfo is None:
        arrived = arrived.replace(tzinfo=sent.tzinfo)
    elif arrived.tzinfo is not None and sent.tzinfo is None:
        sent = sent.replace(tzinfo=arrived.tzinfo)
    delta = arrived - sent
    if delta < timedelta(0):
        return None
    return Decimal(delta.days * 86400 + delta.seconds) + Decimal(delta.microseconds) / Decimal(1000000)


def response_seconds(rfq_t: Any, rfq_a: Any, session_date: Any = None) -> Optional[int]:
    """Legacy whole-second field; cumulative calculations use the exact duration."""
    seconds = exact_response_seconds(rfq_t, rfq_a, session_date)
    return int(seconds) if seconds is not None else None


def format_seconds(seconds: Optional[Decimal | float | int]) -> str:
    if seconds is None:
        return "—"
    # Round the completed mean only for the whole-second display, never ranking.
    displayed = int(Decimal(str(seconds)).quantize(Decimal("1"), rounding=ROUND_HALF_UP))
    hours, remainder = divmod(max(0, displayed), 3600)
    minutes, secs = divmod(remainder, 60)
    return f"{hours:02d}:{minutes:02d}:{secs:02d}"


def _is_eligible_quote(quote: Mapping[str, Any], include_synthetic: bool) -> bool:
    premium = _decimal(quote.get("premium"))
    if premium is None or premium <= 0:
        return False
    if not include_synthetic and bool(quote.get("is_synthetic")):
        return False
    return True


def _find_quote(
    cp_data: Mapping[str, Any], tenor: str, band: str, include_synthetic: bool
) -> Optional[Mapping[str, Any]]:
    target_tenor = _normalise_tenor(tenor)
    for quote in cp_data.get("quotes", []) or []:
        if (
            isinstance(quote, Mapping)
            and _normalise_tenor(quote.get("tenor")) == target_tenor
            and str(quote.get("band", "")).strip() == band
            and _is_eligible_quote(quote, include_synthetic)
        ):
            return quote
    return None


def _canonical_approved(approved_cps: Mapping[str, Any]) -> Dict[str, dict]:
    result: Dict[str, dict] = {}
    for raw_name, value in (approved_cps or {}).items():
        if not isinstance(value, Mapping):
            continue
        cp_name = canonical_cp_name(raw_name or value.get("cp_name"))
        item = dict(value)
        item["cp_name"] = cp_name
        result[cp_name] = item
    return result


def calculate_session_summary(
    session: Mapping[str, Any],
    approved_cps: Mapping[str, Any],
    *,
    include_synthetic: bool = not EXCLUDE_SYNTHETIC_FROM_OFFICIAL_RANKING,
    insight_scores: Optional[Mapping[str, Any]] = None,
) -> dict:
    """Calculate one RFQ session using shared-win and Decimal rules."""
    approved = _canonical_approved(approved_cps)
    bbg = session.get("bbg_benchmarks", {}) or {}
    structures = [
        {**pair, "key": f"{pair['tenor']}|{pair['band']}"}
        for pair in session_tenor_band_pairs(session)
    ]

    best_quotes: Dict[str, dict] = {}
    quote_index: Dict[tuple[str, str], Mapping[str, Any]] = {}
    for structure in structures:
        offers: list[tuple[Decimal, str]] = []
        for cp_name, cp_data in approved.items():
            quote = _find_quote(cp_data, structure["tenor"], structure["band"], include_synthetic)
            if quote is None:
                continue
            premium = _decimal(quote.get("premium"))
            if premium is None:
                continue
            quote_index[(cp_name, structure["key"])] = quote
            offers.append((premium, cp_name))
        if offers:
            best_premium = min(premium for premium, _ in offers)
            winners = sorted(
                cp_name
                for premium, cp_name in offers
                if abs(premium - best_premium) <= PRICE_TIE_TOLERANCE
            )
            best_quotes[structure["key"]] = {
                "best_premium": float(best_premium),
                "best_cp": winners[0],
                "best_cps": winners,
                "is_shared_win": len(winners) > 1,
            }

    insight_scores = insight_scores or {}
    summaries = []
    total_structures = len(structures)
    # Retain the RFQ's frozen panel, including inactive historical counterparties.
    # Counterparties without an eligible response remain visible as inactive
    # rows/columns with placeholder metrics and do not enter the ranking pool.
    for cp_name in session_cps(session, approved):
        cp_data = approved.get(cp_name, {})
        deltas_bbg: list[Decimal] = []
        deltas_best: list[Decimal] = []
        win_count = 0
        eligible_count = 0
        synthetic_available = 0

        for quote in cp_data.get("quotes", []) or []:
            if not isinstance(quote, Mapping) or not quote.get("is_synthetic"):
                continue
            quote_key = (
                _normalise_tenor(quote.get("tenor")),
                str(quote.get("band", "")).strip(),
            )
            is_requested = any(
                quote_key
                == (_normalise_tenor(structure["tenor"]), structure["band"])
                for structure in structures
            )
            if is_requested and (_decimal(quote.get("premium")) or Decimal("0")) > 0:
                synthetic_available += 1

        for structure in structures:
            quote = quote_index.get((cp_name, structure["key"]))
            if quote is None:
                continue
            premium = _decimal(quote.get("premium"))
            if premium is None:
                continue
            eligible_count += 1
            benchmark = bbg.get(structure["key"], {}) or {}
            bbg_premium = _decimal(benchmark.get("premium"))
            if (
                bbg_premium is not None
                and bbg_premium > 0
                and _is_benchmark_comparable(quote, benchmark, structure.get("band"))
            ):
                deltas_bbg.append(premium - bbg_premium)
            best = best_quotes.get(structure["key"])
            if best:
                best_premium = _decimal(best["best_premium"])
                if best_premium is not None:
                    deltas_best.append(premium - best_premium)
                if cp_name in best["best_cps"]:
                    win_count += 1

        latency = response_seconds(session.get("rfq_t"), cp_data.get("rfq_a"), session.get("date"))
        avg_delta_bbg = _average(deltas_bbg)
        avg_delta_best = _average(deltas_best)
        insight = _insight_score(insight_scores.get(cp_name))
        summaries.append(
            {
                "cp_name": cp_name,
                "isda_category": session_category(session, cp_name),
                "has_activity": eligible_count > 0,
                "quote_count": eligible_count,
                "requested_quote_count": total_structures,
                "coverage_pct": round((eligible_count / total_structures) * 100, 1) if total_structures else 0.0,
                "synthetic_quote_count": synthetic_available,
                "synthetic_excluded_count": synthetic_available if not include_synthetic else 0,
                "confidence": float(cp_data.get("confidence", 0) or 0),
                "avg_delta_bbg": _float(avg_delta_bbg),
                "avg_delta_best": _float(avg_delta_best),
                "raw_avg_delta_bbg": float(avg_delta_bbg) if avg_delta_bbg is not None else None,
                "raw_avg_delta_best": float(avg_delta_best) if avg_delta_best is not None else None,
                "win_count": win_count,
                "best_quote_count": win_count,
                "win_rate_pct": round((win_count / eligible_count) * 100, 1) if eligible_count else 0.0,
                "rfq_a": cp_data.get("rfq_a"),
                "responsiveness_sec": latency,
                "responsiveness_str": format_seconds(latency),
                "is_slow": latency is not None and latency > SLOW_RESPONSE_SECONDS,
                "insight_score": float(insight) if insight is not None else None,
                "_metric_bbg": avg_delta_bbg,
                "_metric_best": avg_delta_best,
                "_metric_best_quotes": Decimal(win_count),
                "_metric_speed": Decimal(latency) if latency is not None else None,
                "_metric_insight": insight,
            }
        )

    summaries, scoring = _apply_weighted_ranking(summaries)

    return {
        "session": dict(session),
        "structures": structures,
        "best_quotes": best_quotes,
        "cp_summaries": summaries,
        "approved_cps": approved,
        "synthetic_quote_count": sum(row["synthetic_quote_count"] for row in summaries),
        "include_synthetic": include_synthetic,
        "calculation_version": CALCULATION_VERSION,
        **scoring,
    }


def _rank_eq(values: Mapping[str, Optional[Decimal]], ascending: bool = True) -> Dict[str, int | str]:
    valid = [(name, value) for name, value in values.items() if value is not None]
    valid.sort(key=lambda item: (item[1], item[0]) if ascending else (-item[1], item[0]))
    ranks: Dict[str, int | str] = {}
    previous: Optional[Decimal] = None
    previous_rank = 0
    for index, (name, value) in enumerate(valid, start=1):
        if previous is not None and value == previous:
            ranks[name] = previous_rank
        else:
            ranks[name] = index
            previous_rank = index
        previous = value
    for name in values:
        ranks.setdefault(name, "-")
    return ranks


def _insight_score(value: Any) -> Optional[Decimal]:
    if isinstance(value, Mapping):
        value = value.get("score")
    return _decimal(value)


_PILLAR_CONFIG = (
    ("bbg", "_metric_bbg", "rank_bbg", True),
    ("best", "_metric_best", "rank_best", True),
    ("best_quotes", "_metric_best_quotes", "rank_best_quotes", False),
    ("responsiveness", "_metric_speed", "rank_resp", True),
    ("insight", "_metric_insight", "rank_insight", False),
)


def _apply_weighted_ranking(rows: list[dict]) -> tuple[list[dict], dict]:
    """Apply the approved R4 weighted-rank policy to active counterparties."""
    active = [row for row in rows if row.get("has_activity")]
    inactive = [row for row in rows if not row.get("has_activity")]
    metric_ranks = {
        pillar: _rank_eq(
            {row["cp_name"]: row.get(metric_key) for row in active},
            ascending=ascending,
        )
        for pillar, metric_key, _, ascending in _PILLAR_CONFIG
    }

    insight_rated_count = sum(
        row.get("_metric_insight") is not None for row in active
    )
    insight_complete = bool(active) and insight_rated_count == len(active)
    core_pillars = ["bbg", "best", "best_quotes", "responsiveness"]
    available_pillars = core_pillars + (
        ["insight"] if FO_INSIGHT_ENABLED and insight_complete else []
    )
    weight_total = sum(
        (OFFICIAL_RANKING_WEIGHTS[pillar] for pillar in available_pillars),
        Decimal("0"),
    )
    effective_weights = {
        pillar: OFFICIAL_RANKING_WEIGHTS[pillar] / weight_total
        for pillar in available_pillars
    }
    worst_active_rank = max(1, len(active))

    for row in active:
        cp = row["cp_name"]
        for pillar, _, rank_key, _ in _PILLAR_CONFIG:
            rank = metric_ranks[pillar].get(cp, "-")
            row[rank_key] = (
                rank
                if pillar != "insight"
                or (FO_INSIGHT_ENABLED and insight_complete)
                else "-"
            )
        # Compatibility alias for the existing wins terminology.
        row["rank_wins"] = row["rank_best_quotes"]

        score = Decimal("0")
        contributions: Dict[str, float] = {}
        missing_pillars: list[str] = []
        for pillar in available_pillars:
            rank = metric_ranks[pillar].get(cp, "-")
            if not isinstance(rank, int):
                rank = worst_active_rank
                missing_pillars.append(pillar)
            contribution = Decimal(rank) * effective_weights[pillar]
            score += contribution
            contributions[pillar] = float(contribution)
        row["_weighted_score"] = score
        row["raw_weighted_score"] = float(score)
        row["weighted_score"] = float(
            score.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        )
        row["weighted_contributions"] = contributions
        row["scoring_missing_pillars"] = missing_pillars

    final_ranks = _rank_eq(
        {
            row["cp_name"]: row["_weighted_score"]
            for row in active
        },
        ascending=True,
    )
    for row in active:
        row["rank"] = final_ranks[row["cp_name"]]
        row["performance_tier"] = performance_tier(row["_weighted_score"])
    active.sort(
        key=lambda row: (
            row["rank"],
            row["_weighted_score"],
            row["cp_name"],
        )
    )

    for row in inactive:
        row.update(
            {
                "rank": "-",
                "rank_bbg": "-",
                "rank_best": "-",
                "rank_best_quotes": "-",
                "rank_wins": "-",
                "rank_resp": "-",
                "rank_insight": "-",
                "raw_weighted_score": "-",
                "weighted_score": "-",
                "weighted_contributions": {},
                "scoring_missing_pillars": [],
                "performance_tier": "Inactive",
            }
        )

    for row in rows:
        for key in list(row):
            if key.startswith("_metric_") or key == "_weighted_score":
                del row[key]

    if not active:
        ranking_status = "not_applicable_no_activity"
    elif not FO_INSIGHT_ENABLED:
        ranking_status = "official"
    elif insight_complete:
        ranking_status = "official"
    elif insight_rated_count:
        ranking_status = "provisional_incomplete_fo_insight"
    else:
        ranking_status = "provisional_no_fo_insight"

    return active + inactive, {
        "ranking_status": ranking_status,
        "ranking_policy_version": RANKING_POLICY_VERSION,
        "ranking_method": "weighted_ordinal_pillar_ranks",
        "best_quote_pillar_basis": BEST_QUOTE_PILLAR_BASIS,
        "ranking_basis": [
            "Competitiveness vs Bloomberg rank × 20%",
            "Competitiveness vs Best rank × 20%",
            "Best #Quote total-wins rank × 20% (shared wins allowed)",
            "Responsiveness rank × 30%",
            "FO Insight rank × 10%",
        ],
        "configured_weights": {
            key: float(value) for key, value in OFFICIAL_RANKING_WEIGHTS.items()
        },
        "effective_weights": {
            key: float(value) for key, value in effective_weights.items()
        },
        "missing_metric_policy": "worst_active_rank",
        "insight_completion": {
            "enabled": FO_INSIGHT_ENABLED,
            "rated_active_cps": insight_rated_count,
            "active_cps": len(active),
            "complete": insight_complete,
        },
    }


def calculate_monthly_summary(
    month: str,
    sessions: Mapping[str, Mapping[str, Any]],
    *,
    selected_session_ids: Optional[Iterable[str]] = None,
    include_synthetic: bool = not EXCLUDE_SYNTHETIC_FROM_OFFICIAL_RANKING,
    insight_scores: Optional[Mapping[str, Any]] = None,
    scope: str = "monthly",
    period_label: Optional[str] = None,
    date_from: Optional[str] = None,
    date_to: Optional[str] = None,
    excluded_cps: Iterable[str] = (),
) -> dict:
    from rfq_platform.application.analysis_scope import project_payload, scope_metadata
    selected_session_ids = tuple(selected_session_ids or ())
    excluded_cps = tuple(excluded_cps)
    selected_payloads = [p for sid, p in sessions.items()
                         if not selected_session_ids or sid in selected_session_ids]
    analysis_scope = scope_metadata(selected_payloads, excluded_cps)
    sessions = {sid: project_payload(p, excluded_cps) for sid, p in sessions.items()}
    selected = set(selected_session_ids or [])
    chosen = [
        (session_id, payload)
        for session_id, payload in sessions.items()
        if not selected or session_id in selected
    ]
    chosen.sort(key=lambda item: (str(item[1].get("session", {}).get("date", "")), item[0]))

    accum: Dict[str, dict] = {
        cp: {
            "delta_bbg": [],
            "delta_best": [],
            "response_minutes": [],
            "wins": 0,
            "quotes": 0,
            "sessions": 0,
            "synthetic_excluded": 0,
            "synthetic_available": 0,
            "requested": 0,
        }
        for cp in sorted({cp for _, p in chosen for cp in session_cps(p.get('session', {}), p.get('approved_cps', {}))})
    }
    session_rows = []
    requested_per_cp = 0

    for session_id, payload in chosen:
        session = payload.get("session", {}) or {}
        approved = _canonical_approved(payload.get("approved_cps", {}) or {})
        result = calculate_session_summary(session, approved, include_synthetic=include_synthetic)
        requested = len(result["structures"])
        requested_per_cp += requested
        cp_metrics_map = {}
        for cp_summary in result["cp_summaries"]:
            cp = cp_summary["cp_name"]
            resp_sec = exact_response_seconds(session.get('rfq_t'), approved.get(cp, {}).get('rfq_a'), session.get('date'))
            cp_metrics_map[cp] = {
                "isda_category": cp_summary["isda_category"],
                "avg_delta_bbg": cp_summary.get("avg_delta_bbg"),
                "avg_delta_best": cp_summary.get("avg_delta_best"),
                "raw_avg_delta_bbg": cp_summary.get("raw_avg_delta_bbg"),
                "raw_avg_delta_best": cp_summary.get("raw_avg_delta_best"),
                "win_count": cp_summary.get("win_count", 0),
                "quote_count": cp_summary.get("quote_count", 0),
                "speed_minutes": float(resp_sec / Decimal(60)) if resp_sec is not None else None,
            }

        session_rows.append(
            {
                "session_id": session_id,
                "date": session.get("date", ""),
                "exercise_sequence": session.get("exercise_sequence") or 1,
                "approved_count": len(approved),
                "requested_structures": requested,
                "cp_metrics": cp_metrics_map,
            }
        )
        for cp_summary in result["cp_summaries"]:
            cp = cp_summary["cp_name"]
            if cp not in accum:
                continue
            bucket = accum[cp]
            bucket["requested"] += requested
            if cp_summary["quote_count"]:
                bucket["sessions"] += 1
            bucket["quotes"] += cp_summary["quote_count"]
            bucket["wins"] += cp_summary["win_count"]
            bucket["synthetic_excluded"] += cp_summary["synthetic_excluded_count"]
            bucket["synthetic_available"] += cp_summary["synthetic_quote_count"]
            response_exact = exact_response_seconds(session.get('rfq_t'), approved.get(cp, {}).get('rfq_a'), session.get('date'))
            if response_exact is not None and cp_summary["quote_count"]:
                bucket["response_minutes"].append(
                    response_exact / Decimal(60)
                )

        # Retain quote-level rather than average-of-average price observations.
        bbg = session.get("bbg_benchmarks", {}) or {}
        for structure in result["structures"]:
            key = structure["key"]
            best = result["best_quotes"].get(key)
            best_premium = _decimal(best.get("best_premium")) if best else None
            bbg_benchmark = bbg.get(key, {}) or {}
            bbg_premium = _decimal(bbg_benchmark.get("premium"))
            for cp, cp_data in approved.items():
                quote = _find_quote(cp_data, structure["tenor"], structure["band"], include_synthetic)
                if quote is None or cp not in accum:
                    continue
                premium = _decimal(quote.get("premium"))
                if premium is None:
                    continue
                if (
                    bbg_premium is not None
                    and bbg_premium > 0
                    and _is_benchmark_comparable(quote, bbg_benchmark, structure.get("band"))
                ):
                    accum[cp]["delta_bbg"].append(premium - bbg_premium)
                if best_premium is not None:
                    accum[cp]["delta_best"].append(premium - best_premium)

    insight_scores = insight_scores or {}
    rows = []
    for cp in accum:
        bucket = accum[cp]
        avg_bbg = _average(bucket["delta_bbg"])
        avg_best = _average(bucket["delta_best"])
        avg_speed = _average(bucket["response_minutes"])
        insight = _insight_score(insight_scores.get(cp))
        quotes = int(bucket["quotes"])
        wins = int(bucket["wins"])
        rows.append(
            {
                "cp_name": cp,
                "isda_category": combined_category(session_category(p.get('session', {}), cp) for _, p in chosen
                    if cp in session_cps(p.get('session', {}), p.get('approved_cps', {}))),
                "has_activity": quotes > 0,
                "sessions_participated": int(bucket["sessions"]),
                "total_quotes": quotes,
                "requested_quotes": bucket["requested"],
                "coverage_pct": round((quotes / bucket["requested"]) * 100, 1) if bucket["requested"] else 0.0,
                "avg_delta_bbg": float(avg_bbg) if avg_bbg is not None else None,
                "avg_delta_best": float(avg_best) if avg_best is not None else None,
                "raw_avg_delta_bbg": float(avg_bbg) if avg_bbg is not None else None,
                "raw_avg_delta_best": float(avg_best) if avg_best is not None else None,
                "avg_speed_minutes": float(avg_speed) if avg_speed is not None else None,
                "raw_avg_speed_minutes": float(avg_speed) if avg_speed is not None else None,
                "best_quote_count": wins,
                "win_rate_pct": round((wins / quotes) * 100, 1) if quotes else 0.0,
                "synthetic_excluded_count": int(bucket["synthetic_excluded"]),
                "synthetic_quote_count": int(bucket["synthetic_available"]),
                "insight_score": float(insight) if insight is not None else None,
                "_metric_bbg": avg_bbg,
                "_metric_best": avg_best,
                "_metric_best_quotes": Decimal(wins),
                "_metric_speed": avg_speed,
                "_metric_insight": insight,
            }
        )

    ranked_rows, scoring = _apply_weighted_ranking(rows)

    all_price_observations = [value for cp in accum for value in accum[cp]["delta_bbg"]]
    all_response_observations = [
        value for cp in accum for value in accum[cp]["response_minutes"]
    ]
    return {
        "month": month,
        "analysis_scope": analysis_scope,
        "scope": scope,
        "period_label": period_label or month,
        "date_from": date_from,
        "date_to": date_to,
        "session_count": len(chosen),
        "selected_session_ids": [session_id for session_id, _ in chosen],
        "sessions": session_rows,
        "rankings": ranked_rows,
        "calculation_version": CALCULATION_VERSION,
        **scoring,
        "include_synthetic": include_synthetic,
        "performance_tier_policy": {
            "tier_1_max": float(TIER_1_MAX_SCORE),
            "tier_2_max": float(TIER_2_MAX_SCORE),
            "lower_is_better": True,
        },
        "summary": {
            "total_sessions": len(chosen),
            "total_structures": requested_per_cp,
            "active_cps_count": sum(row["has_activity"] for row in rows),
            "avg_market_delta_bbg": float(_average(all_price_observations)) if all_price_observations else None,
            "avg_market_speed_mins": float(_average(all_response_observations)) if all_response_observations else None,
            "market_delta_sum": _float(
                sum(all_price_observations, Decimal("0")), 6
            ),
            "market_speed_total_mins": _float(
                sum(all_response_observations, Decimal("0")), 4
            ),
            "market_delta_observation_count": len(all_price_observations),
            "market_speed_observation_count": len(all_response_observations),
            "synthetic_quote_count": sum(
                int(accum[cp]["synthetic_available"]) for cp in accum
            ),
        },
    }
