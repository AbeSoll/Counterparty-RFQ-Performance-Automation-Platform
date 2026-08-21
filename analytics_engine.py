"""Pure, auditable calculation engine for daily and cumulative RFQ analytics."""

from __future__ import annotations

from datetime import date, datetime, time, timedelta
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from typing import Any, Dict, Iterable, Mapping, Optional

from business_rules import (
    CALCULATION_VERSION,
    CANONICAL_CPS,
    EXCLUDE_SYNTHETIC_FROM_OFFICIAL_RANKING,
    OFFICIAL_RANKING_WEIGHTS,
    PRICE_TIE_TOLERANCE,
    SLOW_RESPONSE_SECONDS,
    canonical_cp_name,
    get_cp_classification,
)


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
    return sum(items, Decimal("0")) / Decimal(len(items)) if items else None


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


def response_seconds(rfq_t: Any, rfq_a: Any, session_date: Any = None) -> Optional[int]:
    sent = _parse_datetime(rfq_t, session_date)
    arrived = _parse_datetime(rfq_a, session_date)
    if not sent or not arrived:
        return None
    if sent.tzinfo is not None and arrived.tzinfo is None:
        arrived = arrived.replace(tzinfo=sent.tzinfo)
    elif arrived.tzinfo is not None and sent.tzinfo is None:
        sent = sent.replace(tzinfo=arrived.tzinfo)
    delta = arrived - sent
    if delta.total_seconds() < 0:
        delta += timedelta(days=1)
    return int(delta.total_seconds())


def format_seconds(seconds: Optional[int]) -> str:
    if seconds is None:
        return "—"
    hours, remainder = divmod(max(0, int(seconds)), 3600)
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
) -> dict:
    """Calculate one RFQ session using shared-win and Decimal rules."""
    approved = _canonical_approved(approved_cps)
    tenors = [str(t).strip() for t in session.get("tenors", []) if str(t).strip()]
    bands = [str(b).strip() for b in session.get("bands", []) if str(b).strip()]
    bbg = session.get("bbg_benchmarks", {}) or {}
    structures = [
        {"tenor": tenor, "band": band, "key": f"{tenor}|{band}"}
        for tenor in tenors
        for band in bands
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

    summaries = []
    total_structures = len(structures)
    for cp_name, cp_data in approved.items():
        deltas_bbg: list[Decimal] = []
        deltas_best: list[Decimal] = []
        win_count = 0
        eligible_count = 0
        synthetic_excluded = 0

        for quote in cp_data.get("quotes", []) or []:
            if isinstance(quote, Mapping) and quote.get("is_synthetic") and not include_synthetic:
                synthetic_excluded += 1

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
            if bbg_premium is not None and bbg_premium > 0:
                deltas_bbg.append(premium - bbg_premium)
            best = best_quotes.get(structure["key"])
            if best:
                best_premium = _decimal(best["best_premium"])
                if best_premium is not None:
                    deltas_best.append(premium - best_premium)
                if cp_name in best["best_cps"]:
                    win_count += 1

        latency = response_seconds(session.get("rfq_t"), cp_data.get("rfq_a"), session.get("date"))
        summaries.append(
            {
                "cp_name": cp_name,
                "isda_category": get_cp_classification(cp_name),
                "quote_count": eligible_count,
                "requested_quote_count": total_structures,
                "coverage_pct": round((eligible_count / total_structures) * 100, 1) if total_structures else 0.0,
                "synthetic_excluded_count": synthetic_excluded,
                "confidence": float(cp_data.get("confidence", 0) or 0),
                "avg_delta_bbg": _float(_average(deltas_bbg)),
                "avg_delta_best": _float(_average(deltas_best)),
                "win_count": win_count,
                "win_rate_pct": round((win_count / eligible_count) * 100, 1) if eligible_count else 0.0,
                "rfq_a": cp_data.get("rfq_a"),
                "responsiveness_sec": latency,
                "responsiveness_str": format_seconds(latency),
                "is_slow": latency is not None and latency > SLOW_RESPONSE_SECONDS,
            }
        )

    def daily_key(item: Mapping[str, Any]) -> tuple:
        return (
            -int(item.get("win_count", 0)),
            item.get("avg_delta_best") if item.get("avg_delta_best") is not None else float("inf"),
            item.get("responsiveness_sec") if item.get("responsiveness_sec") is not None else 10**12,
            -float(item.get("coverage_pct", 0)),
            str(item.get("cp_name", "")),
        )

    summaries.sort(key=daily_key)
    for position, item in enumerate(summaries, start=1):
        item["rank"] = position

    return {
        "session": dict(session),
        "structures": structures,
        "best_quotes": best_quotes,
        "cp_summaries": summaries,
        "approved_cps": approved,
        "include_synthetic": include_synthetic,
        "calculation_version": CALCULATION_VERSION,
        "ranking_basis": [
            "Best quotes won (descending; shared wins allowed)",
            "Average delta vs best (ascending)",
            "Responsiveness RFQ.A - RFQ.T (ascending)",
            "Quote coverage (descending)",
        ],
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


def calculate_monthly_summary(
    month: str,
    sessions: Mapping[str, Mapping[str, Any]],
    *,
    selected_session_ids: Optional[Iterable[str]] = None,
    include_synthetic: bool = not EXCLUDE_SYNTHETIC_FROM_OFFICIAL_RANKING,
    insight_scores: Optional[Mapping[str, Any]] = None,
) -> dict:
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
        }
        for cp in CANONICAL_CPS
    }
    session_rows = []
    requested_per_cp = 0

    for session_id, payload in chosen:
        session = payload.get("session", {}) or {}
        approved = _canonical_approved(payload.get("approved_cps", {}) or {})
        result = calculate_session_summary(session, approved, include_synthetic=include_synthetic)
        requested = len(result["structures"])
        requested_per_cp += requested
        session_rows.append(
            {
                "session_id": session_id,
                "date": session.get("date", ""),
                "exercise_sequence": session.get("exercise_sequence") or 1,
                "approved_count": len(approved),
                "requested_structures": requested,
            }
        )
        for cp_summary in result["cp_summaries"]:
            cp = cp_summary["cp_name"]
            if cp not in accum:
                continue
            bucket = accum[cp]
            if cp_summary["quote_count"]:
                bucket["sessions"] += 1
            bucket["quotes"] += cp_summary["quote_count"]
            bucket["wins"] += cp_summary["win_count"]
            bucket["synthetic_excluded"] += cp_summary["synthetic_excluded_count"]
            if cp_summary["responsiveness_sec"] is not None and cp_summary["quote_count"]:
                bucket["response_minutes"].append(
                    Decimal(cp_summary["responsiveness_sec"]) / Decimal(60)
                )

        # Retain quote-level rather than average-of-average price observations.
        bbg = session.get("bbg_benchmarks", {}) or {}
        for structure in result["structures"]:
            key = structure["key"]
            best = result["best_quotes"].get(key)
            best_premium = _decimal(best.get("best_premium")) if best else None
            bbg_premium = _decimal((bbg.get(key, {}) or {}).get("premium"))
            for cp, cp_data in approved.items():
                quote = _find_quote(cp_data, structure["tenor"], structure["band"], include_synthetic)
                if quote is None or cp not in accum:
                    continue
                premium = _decimal(quote.get("premium"))
                if premium is None:
                    continue
                if bbg_premium is not None and bbg_premium > 0:
                    accum[cp]["delta_bbg"].append(premium - bbg_premium)
                if best_premium is not None:
                    accum[cp]["delta_best"].append(premium - best_premium)

    insight_scores = insight_scores or {}
    rows = []
    for cp in CANONICAL_CPS:
        bucket = accum[cp]
        avg_bbg = _average(bucket["delta_bbg"])
        avg_best = _average(bucket["delta_best"])
        avg_speed = _average(bucket["response_minutes"])
        insight = _decimal(insight_scores.get(cp))
        quotes = int(bucket["quotes"])
        wins = int(bucket["wins"])
        rows.append(
            {
                "cp_name": cp,
                "isda_category": get_cp_classification(cp),
                "has_activity": quotes > 0,
                "sessions_participated": int(bucket["sessions"]),
                "total_quotes": quotes,
                "requested_quotes": requested_per_cp,
                "coverage_pct": round((quotes / requested_per_cp) * 100, 1) if requested_per_cp else 0.0,
                "avg_delta_bbg": _float(avg_bbg),
                "avg_delta_best": _float(avg_best),
                "avg_speed_minutes": _float(avg_speed, 2),
                "best_quote_count": wins,
                "win_rate_pct": round((wins / quotes) * 100, 1) if quotes else 0.0,
                "synthetic_excluded_count": int(bucket["synthetic_excluded"]),
                "insight_score": _float(insight, 2),
                "_metric_bbg": avg_bbg,
                "_metric_best": avg_best,
                "_metric_speed": avg_speed,
                "_metric_insight": insight,
            }
        )

    active = [row for row in rows if row["has_activity"]]
    inactive = [row for row in rows if not row["has_activity"]]
    metric_ranks = {
        "bbg": _rank_eq({r["cp_name"]: r["_metric_bbg"] for r in active}),
        "best": _rank_eq({r["cp_name"]: r["_metric_best"] for r in active}),
        "responsiveness": _rank_eq({r["cp_name"]: r["_metric_speed"] for r in active}),
        "insight": _rank_eq(
            {r["cp_name"]: r["_metric_insight"] for r in active}, ascending=False
        ),
    }
    insight_rated_count = sum(r["_metric_insight"] is not None for r in active)
    insight_complete = bool(active) and insight_rated_count == len(active)
    # Never give an artificial ranking advantage to an unrated CP. The FO
    # pillar becomes official only when every active CP has a rating.
    available_pillars = ["bbg", "best", "responsiveness"] + (["insight"] if insight_complete else [])
    weight_total = sum((OFFICIAL_RANKING_WEIGHTS[p] for p in available_pillars), Decimal("0"))
    effective_weights = {
        pillar: OFFICIAL_RANKING_WEIGHTS[pillar] / weight_total for pillar in available_pillars
    }

    for row in active:
        cp = row["cp_name"]
        row["rank_bbg"] = metric_ranks["bbg"].get(cp, "-")
        row["rank_best"] = metric_ranks["best"].get(cp, "-")
        row["rank_resp"] = metric_ranks["responsiveness"].get(cp, "-")
        row["rank_insight"] = metric_ranks["insight"].get(cp, "-") if insight_complete else "-"
        score = Decimal("0")
        for pillar in available_pillars:
            rank = metric_ranks[pillar].get(cp, "-")
            if isinstance(rank, int):
                score += Decimal(rank) * effective_weights[pillar]
        row["weighted_score"] = float(score.quantize(Decimal("0.01")))

    final_ranks = _rank_eq(
        {r["cp_name"]: _decimal(r["weighted_score"]) for r in active}, ascending=True
    )
    for row in active:
        row["rank"] = final_ranks[row["cp_name"]]
        score = row["weighted_score"]
        if score <= 3:
            row["performance_tier"] = "Tier 1 (Leader)"
        elif score <= 7:
            row["performance_tier"] = "Tier 2 (Competitive)"
        else:
            row["performance_tier"] = "Tier 3 (Follower)"
    active.sort(key=lambda row: (row["rank"], row["weighted_score"], row["cp_name"]))

    for row in inactive:
        row.update(
            {
                "rank": "-",
                "rank_bbg": "-",
                "rank_best": "-",
                "rank_resp": "-",
                "rank_insight": "-",
                "weighted_score": "-",
                "performance_tier": "Inactive",
            }
        )

    for row in rows:
        for key in list(row):
            if key.startswith("_metric_"):
                del row[key]

    all_price_observations = [value for cp in CANONICAL_CPS for value in accum[cp]["delta_bbg"]]
    all_response_observations = [
        value for cp in CANONICAL_CPS for value in accum[cp]["response_minutes"]
    ]
    return {
        "month": month,
        "session_count": len(chosen),
        "selected_session_ids": [session_id for session_id, _ in chosen],
        "sessions": session_rows,
        "rankings": active + inactive,
        "calculation_version": CALCULATION_VERSION,
        "ranking_status": (
            "official"
            if insight_complete
            else "provisional_incomplete_fo_insight"
            if insight_rated_count
            else "provisional_no_fo_insight"
        ),
        "insight_completion": {
            "rated_active_cps": insight_rated_count,
            "active_cps": len(active),
            "complete": insight_complete,
        },
        "include_synthetic": include_synthetic,
        "effective_weights": {key: float(value) for key, value in effective_weights.items()},
        "summary": {
            "total_sessions": len(chosen),
            "total_structures": requested_per_cp,
            "active_cps_count": len(active),
            "avg_market_delta_bbg": _float(_average(all_price_observations)),
            "avg_market_speed_mins": _float(_average(all_response_observations), 2),
        },
    }
