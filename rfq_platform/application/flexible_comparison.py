"""Live comparison and ranking for flexible (Schema 2) RFQ structures.

Financial Precision & Governance:
1. Exact per-structure ranking: Counterparties are ranked per distinct structure
   (delivery period + buy strike + sell strike). Different strike pairs or tenors
   are never pooled, averaged, or declared "cheaper" across different risks.
2. Lowest Net Premium is Best: For a bought APO put spread, lower net premium is
   the superior price for the hedger.
3. Delta vs Best: Exact difference (CP Net - Best Net), 0.00 for best.
4. Delta vs BBG: Exact difference (CP Net - BBG Net) only when a reviewed BBG
   benchmark exists for the exact structure. Never fabricated or substituted.
5. Single-CP Handling: If only 1 CP quotes a structure, Delta vs Best is 0.00 by definition,
   but flagged as a sole quote (no competitive delta).
6. Leg Breakdown: Quoted net, calculated net, buy leg, sell leg, and swap ref are
   preserved for granular review without cluttering the primary ranking view.
"""
from __future__ import annotations

from decimal import Decimal
from typing import Any, Dict, List, Optional

from analytics_engine import response_seconds
from rfq_platform.domain.counterparties import session_category
from rfq_platform.domain.rules import CANONICAL_CPS
from rfq_platform.domain.structures import (
    DeliveryPeriod,
    PutSpreadStructure,
    decimal_text,
    exact_difference,
    validate_request,
)


def format_delta(delta: Optional[Decimal]) -> Optional[str]:
    """Format delta with explicit plus sign for positive numbers and zero."""
    if delta is None:
        return None
    if delta == 0:
        return "+0.00"
    text = decimal_text(delta)
    return f"+{text}" if delta > 0 else text


def safe_decimal_text(val: Any) -> Optional[str]:
    if val is None:
        return None
    if isinstance(val, (Decimal, int, float)):
        return decimal_text(val)
    s = str(val).strip()
    return s if s else None


def compare_structure(
    structure: PutSpreadStructure,
    period: DeliveryPeriod,
    approved_quotes_by_cp: Dict[str, Dict[str, Any]],
    benchmark: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Calculate the live comparison leaderboard for a single exact structure."""
    sid = structure.structure_id

    # BBG Benchmark valuation for this exact structure
    bbg_net: Optional[Decimal] = None
    bbg_buy_leg: Optional[str] = None
    bbg_sell_leg: Optional[str] = None
    bbg_swap_ref: Optional[str] = None
    bbg_valuation_at: Optional[str] = None

    if benchmark and benchmark.get("net_premium") is not None:
        try:
            bbg_net = Decimal(str(benchmark["net_premium"]))
            bbg_buy_leg = safe_decimal_text(benchmark.get("buy_leg_premium"))
            bbg_sell_leg = safe_decimal_text(benchmark.get("sell_leg_premium"))
            bbg_swap_ref = safe_decimal_text(benchmark.get("swap_ref"))
            bbg_valuation_at = benchmark.get("valuation_at")
        except Exception:
            bbg_net = None

    # Collect valid approved quotes for this structure across all counterparties
    candidates = []
    for cp_name, cp_entry in approved_quotes_by_cp.items():
        quotes = cp_entry.get("quotes", [])
        q = next((item for item in quotes if item.get("structure_id") == sid), None)
        if not q:
            continue

        raw_net = q.get("net_premium")
        if raw_net is None:
            raw_net = q.get("calculated_net") or q.get("effective_net")
        if raw_net is None:
            continue

        try:
            net_dec = Decimal(str(raw_net))
        except Exception:
            continue

        candidates.append({
            "cp_name": cp_name,
            "effective_net": net_dec,
            "quoted_net": q.get("net_premium"),
            "calculated_net": q.get("calculated_net"),
            "net_basis": q.get("net_basis", "cp_supplied"),
            "buy_leg_premium": q.get("buy_leg_premium"),
            "sell_leg_premium": q.get("sell_leg_premium"),
            "swap_ref": q.get("swap_ref"),
            "quoted_at": q.get("quoted_at") or cp_entry.get("first_quoted_at"),
            "arithmetic_status": q.get("arithmetic_status", "consistent"),
            "response_coverage": cp_entry.get("response_coverage", "complete"),
            "source_lines": q.get("source_lines", []),
        })

    # Sort candidates: Lowest net premium is Rank 1 (Best execution)
    # Tie breaker: earlier timestamp, then CP name
    candidates.sort(key=lambda c: (c["effective_net"], c["quoted_at"] or "", c["cp_name"]))

    candidate_count = len(candidates)
    best_candidate = candidates[0] if candidate_count > 0 else None
    best_net = best_candidate["effective_net"] if best_candidate else None

    leaderboard = []
    for idx, c in enumerate(candidates):
        rank = idx + 1
        delta_best = exact_difference(c["effective_net"], best_net) if best_net is not None else None
        delta_bbg = exact_difference(c["effective_net"], bbg_net) if bbg_net is not None else None

        leaderboard.append({
            "rank": rank,
            "cp_name": c["cp_name"],
            "effective_net": decimal_text(c["effective_net"]),
            "quoted_net": safe_decimal_text(c["quoted_net"]),
            "calculated_net": safe_decimal_text(c["calculated_net"]),
            "net_basis": c["net_basis"],
            "buy_leg_premium": safe_decimal_text(c["buy_leg_premium"]),
            "sell_leg_premium": safe_decimal_text(c["sell_leg_premium"]),
            "swap_ref": safe_decimal_text(c["swap_ref"]),
            "delta_vs_best": format_delta(delta_best),
            "delta_vs_bbg": format_delta(delta_bbg),
            "delta_vs_best_num": float(delta_best) if delta_best is not None else None,
            "delta_vs_bbg_num": float(delta_bbg) if delta_bbg is not None else None,
            "quoted_at": c["quoted_at"],
            "is_best": (rank == 1 and candidate_count > 1),
            "is_sole_quote": (candidate_count == 1),
            "arithmetic_status": c["arithmetic_status"],
            "response_coverage": c["response_coverage"],
            "source_lines": c["source_lines"],
        })

    best_delta_vs_bbg = None
    if best_net is not None and bbg_net is not None:
        best_delta_vs_bbg = format_delta(exact_difference(best_net, bbg_net))

    return {
        "structure_id": sid,
        "period_id": period.period_id,
        "period_label": period.label,
        "delivery_months": period.delivery_months,
        "buy_put_strike": decimal_text(structure.buy_put_strike),
        "sell_put_strike": decimal_text(structure.sell_put_strike),
        "width": decimal_text(structure.width),
        "product": structure.product,
        "quote_unit": structure.quote_unit,
        "quoted_count": candidate_count,
        "bbg_benchmark": {
            "available": bbg_net is not None,
            "net_premium": decimal_text(bbg_net) if bbg_net is not None else None,
            "buy_leg_premium": bbg_buy_leg,
            "sell_leg_premium": bbg_sell_leg,
            "swap_ref": bbg_swap_ref,
            "valuation_at": bbg_valuation_at,
        },
        "best_cp": best_candidate["cp_name"] if best_candidate else None,
        "best_net": decimal_text(best_net) if best_net is not None else None,
        "best_delta_vs_bbg": best_delta_vs_bbg,
        "is_competitive": candidate_count > 1,
        "leaderboard": leaderboard,
    }


def calculate_flexible_summary(
    session: Dict[str, Any],
    approved_cps: Any,
) -> Dict[str, Any]:
    """Calculate the full cross-counterparty live comparison for a Schema 2 session."""
    raw_periods = session.get("delivery_periods", [])
    raw_structures = session.get("requested_structures", [])
    periods, structures = validate_request(raw_periods, raw_structures)

    if isinstance(approved_cps, list):
        approved_map = {item.get("cp_name"): item for item in approved_cps if isinstance(item, dict) and item.get("cp_name")}
    elif isinstance(approved_cps, dict):
        approved_map = approved_cps
    else:
        approved_map = {}

    period_map = {p.period_id: p for p in periods}
    benchmarks_list = session.get("benchmarks", [])
    benchmarks_by_sid = {b["structure_id"]: b for b in benchmarks_list if isinstance(b, dict) and "structure_id" in b}

    structure_results = []
    matrix_by_period: Dict[str, List[Dict[str, Any]]] = {p.period_id: [] for p in periods}
    cp_wins: Dict[str, int] = {}
    cp_quotes_count: Dict[str, int] = {}

    for s in structures:
        p = period_map[s.period_id]
        bm = benchmarks_by_sid.get(s.structure_id)
        comp = compare_structure(s, p, approved_map, bm)
        structure_results.append(comp)
        matrix_by_period[p.period_id].append({
            "structure_id": s.structure_id,
            "pair_label": f"{decimal_text(s.buy_put_strike)}/{decimal_text(s.sell_put_strike)}",
            "buy_put_strike": decimal_text(s.buy_put_strike),
            "sell_put_strike": decimal_text(s.sell_put_strike),
            "width": decimal_text(s.width),
            "quoted_count": comp["quoted_count"],
            "best_cp": comp["best_cp"],
            "best_net": comp["best_net"],
            "bbg_net": comp["bbg_benchmark"]["net_premium"],
            "best_delta_vs_bbg": comp["best_delta_vs_bbg"],
        })

        if comp["best_cp"] and comp["is_competitive"]:
            cp_wins[comp["best_cp"]] = cp_wins.get(comp["best_cp"], 0) + 1

    # Tally CP participation across panel
    for cp_name, cp_entry in approved_map.items():
        q_count = len([q for q in cp_entry.get("quotes", []) if q.get("net_premium") is not None or q.get("calculated_net") is not None or q.get("effective_net") is not None])
        cp_quotes_count[cp_name] = q_count

    active_cps_summary = []
    for cp_name, cp_entry in approved_map.items():
        active_cps_summary.append({
            "cp_name": cp_name,
            "first_quoted_at": cp_entry.get("first_quoted_at"),
            "coverage": cp_entry.get("response_coverage", "complete"),
            "quoted_structures_count": cp_quotes_count.get(cp_name, 0),
            "best_execution_count": cp_wins.get(cp_name, 0),
        })
    active_cps_summary.sort(key=lambda item: (-item["best_execution_count"], -item["quoted_structures_count"], item["cp_name"]))

    quoted_structures_count = sum(1 for r in structure_results if r["quoted_count"] > 0)
    benchmarked_structures_count = sum(1 for r in structure_results if r["bbg_benchmark"]["available"])
    total_quotes_count = sum(r["quoted_count"] for r in structure_results)

    return {
        "status": "ready",
        "structure_schema_version": 2,
        "session_id": session.get("session_id"),
        "rfq_date": session.get("date"),
        "structures_count": len(structures),
        "quoted_structures_count": quoted_structures_count,
        "benchmarked_structures_count": benchmarked_structures_count,
        "total_quotes_count": total_quotes_count,
        "panel_cp_count": len(approved_map),
        "periods": [p.to_dict() for p in periods],
        "structures": structure_results,
        "matrix": matrix_by_period,
        "active_cps": active_cps_summary,
    }


def flexible_dashboard_metrics(
    session: Dict[str, Any],
    approved_cps: Any,
    query: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Provide structure-aware executive metrics for /api/dashboard for Schema 2 sessions."""
    query = query or {}
    raw_scope = query.get("scope", "daily")
    scope = raw_scope[0] if isinstance(raw_scope, list) and raw_scope else str(raw_scope or "daily")

    # Normalize approved_cps
    approved_map: Dict[str, Dict[str, Any]] = {}
    if isinstance(approved_cps, dict):
        approved_map = approved_cps
    elif isinstance(approved_cps, list):
        for idx, item in enumerate(approved_cps):
            if isinstance(item, dict):
                name = item.get("cp_name") or item.get("name") or f"CP_{idx+1}"
                approved_map[name] = item

    # Parse structures and periods
    raw_periods = session.get("delivery_periods") or []
    raw_structures = session.get("requested_structures") or []
    try:
        periods, structures = validate_request(raw_periods, raw_structures)
    except Exception:
        periods, structures = [], []

    if not structures or not periods:
        return {
            "status": "empty",
            "structure_schema_version": 2,
            "session_id": session.get("session_id"),
            "date": session.get("date"),
            "rows": [],
            "benchmark": None,
            "best_premium": None,
            "best_cps": [],
            "requested": False,
            "structures": [],
            "quality": {"rows": 0, "matched_direct_quotes": 0, "direct_quotes": 0, "official_response_rate": 0.0},
        }

    period_map = {p.period_id: p for p in periods}
    benchmarks_list = session.get("benchmarks", [])
    benchmarks_by_sid = {b.get("structure_id"): b for b in benchmarks_list if isinstance(b, dict)}

    # Package scope (summary of all structures across panel)
    if scope == "package":
        summary = calculate_flexible_summary(session, approved_cps)
        # Compute package-level CP ranking and statistics
        rankings = []
        for cp_item in summary.get("active_cps", []):
            cp_name = cp_item["cp_name"]
            quoted_count = cp_item["quoted_structures_count"]
            wins_count = cp_item["best_execution_count"]

            deltas_best = []
            deltas_bbg = []
            for st in summary.get("structures", []):
                for row in st.get("leaderboard", []):
                    if row["cp_name"] == cp_name:
                        if row["delta_vs_best_num"] is not None:
                            deltas_best.append(row["delta_vs_best_num"])
                        if row["delta_vs_bbg_num"] is not None:
                            deltas_bbg.append(row["delta_vs_bbg_num"])

            avg_delta_best = round(sum(deltas_best) / len(deltas_best), 4) if deltas_best else None
            avg_delta_bbg = round(sum(deltas_bbg) / len(deltas_bbg), 4) if deltas_bbg else None
            coverage_pct = round((quoted_count / summary["structures_count"]) * 100, 1) if summary["structures_count"] > 0 else 0.0
            win_rate_pct = round((wins_count / quoted_count) * 100, 1) if quoted_count > 0 else 0.0

            rankings.append({
                "cp_name": cp_name,
                "isda_category": session_category(session, cp_name),
                "quote_count": quoted_count,
                "coverage_pct": coverage_pct,
                "win_count": wins_count,
                "win_rate_pct": win_rate_pct,
                "avg_delta_best": avg_delta_best,
                "avg_delta_bbg": avg_delta_bbg,
                "first_quoted_at": cp_item.get("first_quoted_at"),
            })

        # Sort: lower avg delta vs best, higher win count, higher quote count
        rankings.sort(key=lambda r: (
            r["avg_delta_best"] if r["avg_delta_best"] is not None else float("inf"),
            -r["win_count"],
            -r["quote_count"],
            r["cp_name"],
        ))
        for idx, r in enumerate(rankings):
            r["rank"] = idx + 1

        return {
            "status": session.get("workflow_status", "ready"),
            "structure_schema_version": 2,
            "session_id": session.get("session_id"),
            "date": session.get("date"),
            "rfq_t": session.get("rfq_t"),
            "scope": {
                "mode": "package",
                "tenor_scope": "all",
                "package_size": summary["structures_count"],
            },
            "package_stats": {
                "total_structures": summary["structures_count"],
                "quoted_structures": summary["quoted_structures_count"],
                "benchmarked_structures": summary["benchmarked_structures_count"],
                "total_quotes": summary["total_quotes_count"],
                "panel_cp_count": summary["panel_cp_count"],
            },
            "rankings": rankings,
            "overview_matrix": summary["matrix"],
            "periods": summary["periods"],
            "method": {
                "mode": "flexible_package_scoring",
                "weighting": "equal_per_structure",
                "scope": f"{summary['structures_count']} multi-strike structures",
                "calculation_version": "2026.09.24.flex2",
            },
            "quality": {
                "rows": summary["structures_count"],
                "official_response_rate": round(summary["quoted_structures_count"] / summary["structures_count"], 3) if summary["structures_count"] > 0 else 0.0,
                "panel_participating": summary["panel_cp_count"],
            },
        }

    # History scope
    if scope == "history":
        return {
            "status": session.get("workflow_status", "ready"),
            "structure_schema_version": 2,
            "rfqs": 1,
            "rows": [],
            "observations": [],
            "active_pairwise_cps": list(CANONICAL_CPS),
            "pairwise": {},
            "overlap_matrix": {},
            "method_note": "Multi-structure planning RFQs evaluate exact-strike options; select Single RFQ Comparison mode to analyze active structures.",
        }

    # Daily scope (single selected structure)
    target_structure = None
    target_period = None

    def _param(key: str) -> str:
        v = query.get(key, "")
        return (v[0] if isinstance(v, list) and v else str(v or "")).strip()

    sid = _param("structure_id")
    if sid:
        for s in structures:
            if s.structure_id == sid:
                target_structure = s
                target_period = period_map.get(s.period_id)
                break

    if not target_structure:
        tenor_q = _param("tenor").lower()
        band_q = _param("band").lower()
        if tenor_q or band_q:
            for s in structures:
                p = period_map.get(s.period_id)
                p_label = p.label.lower() if p else ""
                pair_str = f"{decimal_text(s.buy_put_strike)}/{decimal_text(s.sell_put_strike)}".lower()
                width_str = f"-{decimal_text(s.width)}".lower()
                width_pos = decimal_text(s.width).lower()

                tenor_match = not tenor_q or (tenor_q in (p_label, s.period_id.lower()))
                band_match = not band_q or (band_q in pair_str or band_q in (width_str, width_pos))
                if tenor_match and band_match:
                    target_structure = s
                    target_period = p
                    break

    if not target_structure and structures:
        target_structure = structures[0]
        target_period = period_map.get(target_structure.period_id)

    bm = benchmarks_by_sid.get(target_structure.structure_id) if target_structure else None
    comp = compare_structure(target_structure, target_period, approved_map, bm) if target_structure and target_period else {}

    # Build panel rows for daily view
    candidate_map = {c["cp_name"]: c for c in comp.get("leaderboard", [])}
    panel_cps = sorted(dict.fromkeys(list(approved_map.keys()) + list(CANONICAL_CPS)))

    rows = []
    for cp_name in panel_cps:
        cand = candidate_map.get(cp_name)
        if cand:
            is_best = bool(cand.get("is_best"))
            arrival = cand.get("quoted_at")
            secs = response_seconds(session.get("rfq_t"), arrival, session.get("date")) if arrival else None
            rows.append({
                "cp": cp_name,
                "comparable": True,
                "source": "Quoted",
                "premium": float(cand["effective_net"]),
                "raw_premium": cand["effective_net"],
                "upper": decimal_text(target_structure.buy_put_strike),
                "lower": decimal_text(target_structure.sell_put_strike),
                "swap": cand.get("swap_ref"),
                "delta": cand.get("delta_vs_bbg_num"),
                "raw_delta": cand.get("delta_vs_bbg"),
                "delta_bbg": cand.get("delta_vs_bbg_num"),
                "raw_delta_bbg": cand.get("delta_vs_bbg"),
                "delta_best": cand.get("delta_vs_best_num"),
                "raw_delta_best": cand.get("delta_vs_best"),
                "is_best": is_best,
                "isda_category": session_category(session, cp_name),
                "status": f"Rank #{cand['rank']}" + (" (Best)" if is_best else ""),
                "comparison_reason": "direct_exact_strike",
                "disposition": "quoted",
                "arrival": arrival,
                "seconds": secs,
            })
        else:
            rows.append({
                "cp": cp_name,
                "comparable": False,
                "source": "Unavailable",
                "premium": None,
                "raw_premium": None,
                "upper": None,
                "lower": None,
                "swap": None,
                "delta": None,
                "raw_delta": None,
                "delta_bbg": None,
                "raw_delta_bbg": None,
                "delta_best": None,
                "raw_delta_best": None,
                "is_best": False,
                "isda_category": session_category(session, cp_name),
                "status": "No approved response",
                "comparison_reason": "no_response",
                "disposition": "no_response",
                "arrival": None,
                "seconds": None,
            })

    # Sort rows: comparable first by premium ascending, then unavailable alphabetically
    rows.sort(key=lambda r: (
        not r["comparable"],
        float(r["premium"]) if r["premium"] is not None else float("inf"),
        r["cp"],
    ))

    bbg_info = comp.get("bbg_benchmark", {})
    best_premium = float(comp["best_net"]) if comp.get("best_net") is not None else None
    best_cps = [comp["best_cp"]] if comp.get("best_cp") else []

    pair_text = f"{decimal_text(target_structure.buy_put_strike)}/{decimal_text(target_structure.sell_put_strike)}"
    period_title = target_period.label if target_period else target_structure.period_id

    return {
        "status": session.get("workflow_status", "ready"),
        "structure_schema_version": 2,
        "rows": rows,
        "benchmark": {
            "premium": float(bbg_info["net_premium"]) if bbg_info.get("available") and bbg_info.get("net_premium") is not None else None,
            "raw_premium": bbg_info.get("net_premium"),
            "upper": decimal_text(target_structure.buy_put_strike),
            "lower": decimal_text(target_structure.sell_put_strike),
            "swap": bbg_info.get("swap_ref"),
            "timestamp": bbg_info.get("valuation_at"),
            "available": bbg_info.get("available", False),
        },
        "best_premium": best_premium,
        "best_cps": best_cps,
        "requested": True,
        "session_id": session.get("session_id"),
        "date": session.get("date"),
        "rfq_t": session.get("rfq_t"),
        "scope": {
            "mode": "current_rfq",
            "structure": target_structure.structure_id,
            "structure_id": target_structure.structure_id,
            "tenor": period_title,
            "band": pair_text,
            "period_label": period_title,
            "strike_pair": pair_text,
            "width": decimal_text(target_structure.width),
        },
        "method": {
            "mode": "exact_strike_rfq",
            "weighting": "direct_per_structure",
            "scope": f"{period_title} · {pair_text} (${decimal_text(target_structure.width)}/bbl wide)",
            "eligibility": "direct_exact_strike",
            "calculation_version": "2026.09.24.flex2",
        },
        "quality": {
            "rows": len(rows),
            "matched_direct_quotes": comp.get("quoted_count", 0),
            "direct_quotes": comp.get("quoted_count", 0),
            "priced_direct_quotes": comp.get("quoted_count", 0),
            "calculated_quotes": sum(1 for item in comp.get("leaderboard", []) if item.get("net_basis") == "derived_from_legs"),
            "unmatched_direct_quotes": 0,
            "explicit_declines": 0,
            "uninvited_counterparties": 0,
            "no_approved_response": len(rows) - comp.get("quoted_count", 0),
            "panel_invited": len(rows),
            "panel_participating": comp.get("quoted_count", 0),
            "official_response_rate": round(comp.get("quoted_count", 0) / len(rows), 3) if len(rows) > 0 else 0.0,
            "excluded_from_comparison": len(rows) - comp.get("quoted_count", 0),
        },
        "structures": [
            {
                "structure_id": s.structure_id,
                "period_id": s.period_id,
                "period_label": period_map[s.period_id].label if s.period_id in period_map else s.period_id,
                "buy_put_strike": decimal_text(s.buy_put_strike),
                "sell_put_strike": decimal_text(s.sell_put_strike),
                "pair_label": f"{decimal_text(s.buy_put_strike)}/{decimal_text(s.sell_put_strike)}",
                "width": decimal_text(s.width),
            }
            for s in structures
        ],
    }

