"""Phase-2 configuration contract; no parsing, pricing or execution implied."""
from __future__ import annotations

from copy import deepcopy
from datetime import date, time
from decimal import Decimal
import re

from rfq_platform.domain.structures import (
    DeliveryPeriod,
    PutSpreadStructure,
    decimal_text,
    decimal_value,
    fingerprint,
    preset_months,
    validate_request,
    requested_structure, OUTRIGHT_PUT, PRODUCT,
)


class StructureWorkflowPending(ValueError):
    """Raised when an operation belongs to a later phase for a multi-structure RFQ."""
    pass


def require_legacy_scope(sessions: dict) -> dict:
    """Ensure downstream calculations (analytics, Excel) operate only on legacy RFQs for now."""
    if any(p.get("session", {}).get("structure_schema_version") == 2 for p in sessions.values()):
        raise StructureWorkflowPending(
            "This scope includes a multi-structure planning RFQ. "
            "Pricing analytics and Excel for these RFQs are not enabled yet. "
            "Select legacy RFQs only."
        )
    return sessions


def build_structure_matrix(
    periods: list[DeliveryPeriod | dict],
    strike_pairs: list[dict | tuple[str | Decimal, str | Decimal]],
    selected_keys: set[str] | None = None,
) -> list[dict]:
    """Generate a requested_structures list from periods and strike pairs.

    Optionally filter by selected_keys of form '{period_id}|{buy_strike}|{sell_strike}'.
    """
    structures: list[dict] = []
    for period in periods:
        p_id = period.period_id if isinstance(period, DeliveryPeriod) else period["period_id"]
        for pair in strike_pairs:
            if isinstance(pair, dict):
                buy = decimal_value(pair["buy_put_strike"], "buy_put_strike", positive=True)
                product = pair.get('product', PRODUCT)
                sell = decimal_value(pair.get("sell_put_strike"), "sell_put_strike", optional=product == OUTRIGHT_PUT, positive=True)
            else:
                product = PRODUCT
                buy = decimal_value(pair[0], "buy_put_strike", positive=True)
                sell = decimal_value(pair[1], "sell_put_strike", positive=True)

            key = f"{p_id}|{decimal_text(buy)}|{decimal_text(sell)}"
            if selected_keys is not None and key not in selected_keys:
                continue

            struct_id = "s_" + fingerprint(key, "rfq-request-id-v1")[:24]
            structures.append({
                "structure_id": struct_id,
                "period_id": p_id,
                "buy_put_strike": decimal_text(buy),
                "sell_put_strike": decimal_text(sell),
                "product": product,
                "quote_unit": "USD/bbl",
                "strike_mode": "EXPLICIT_STRIKES",
            })
    return structures


def expand_preset_period(
    label: str,
    rfq_date: str | None = None,
    period_id: str | None = None,
    monthly_quantities_bbl: list[str | Decimal] | None = None,
    *, delivery_year: int | None = None,
) -> dict:
    """Expand a preset label (e.g. Q1'27, 1H'27, Cal'27) into a DeliveryPeriod dict."""
    clean_label = str(label or "").strip()
    # An RFQ date is not evidence of its requested delivery year.
    if not re.search(r"\d{2}", clean_label) and delivery_year is not None:
        if type(delivery_year) is not int or not 2000 <= delivery_year <= 2099:
            raise ValueError("Select an explicit delivery year between 2000 and 2099")
        clean_label = f"{clean_label}'{delivery_year % 100:02d}"

    months = preset_months(clean_label)
    safe_id = period_id or re.sub(r"[^A-Za-z0-9_]", "_", clean_label).lower()
    return {
        "period_id": safe_id,
        "label": clean_label,
        "delivery_months": list(months),
        "monthly_quantities_bbl": (
            [decimal_text(decimal_value(q, "monthly_quantity_bbl", positive=True)) for q in monthly_quantities_bbl]
            if monthly_quantities_bbl is not None else None
        ),
    }


def normalize_configuration(body: dict, session_id: str, sequence: int) -> dict:
    allowed = {
        "structure_schema_version",
        "date",
        "rfq_t",
        "commodity",
        "delivery_periods",
        "requested_structures",
        "session_id",
        "expected_revision_id",
        "expected_row_version",
        "preview_hash",
        "impact_confirmed",
        "change_reason",
        "creating",
        "workflow_status",
    }
    if not isinstance(body, dict) or set(body) - allowed:
        raise ValueError("Unsupported configuration fields; quotes, benchmarks and panel evidence cannot be supplied here")
    if type(body.get("structure_schema_version")) is not int or body["structure_schema_version"] != 2:
        raise ValueError("structure_schema_version must be 2")
    day = body.get("date")
    if not isinstance(day, str) or date.fromisoformat(day).isoformat() != day:
        raise ValueError("RFQ date must use YYYY-MM-DD")
    clock = body.get("rfq_t", "")
    if not isinstance(clock, str) or (clock and (len(clock) != 8 or time.fromisoformat(clock).isoformat() != clock)):
        raise ValueError("RFQ blast time must use HH:MM:SS or remain blank")
    if body.get("commodity", "Brent (CO1)") != "Brent (CO1)":
        raise ValueError("This composer supports Brent APO put spreads only")

    periods, structures = validate_request(body.get("delivery_periods"), body.get("requested_structures"))
    periods.sort(key=lambda p: (p.delivery_months, p.label, p.period_id))
    order = {p.period_id: i for i, p in enumerate(periods)}
    structures.sort(key=lambda s: (order[s.period_id], s.buy_put_strike, s.product, s.sell_put_strike or Decimal(0), s.structure_id))

    result = {
        "session_id": session_id,
        "date": day,
        "exercise_sequence": sequence,
        "commodity": "Brent (CO1)",
        "rfq_t": clock,
        "structure_schema_version": 2,
        "workflow_status": "planning",
        "delivery_periods": [p.to_dict() for p in periods],
        "requested_structures": [s.to_dict() for s in structures],
    }
    return result


def preview_configuration(body: dict, session_id: str, sequence: int, previous: dict | None = None) -> dict:
    config = normalize_configuration(body, session_id, sequence)
    old = previous.get("session", {}) if previous else {}
    if previous and old.get("structure_schema_version") != 2:
        raise ValueError("Do not convert a legacy RFQ in place. Create a separate multi-structure RFQ.")
    if previous and old.get("date") != config["date"]:
        raise ValueError("RFQ date is immutable; create a new RFQ for another date")

    def identities(session: dict) -> dict[str, str]:
        periods = {p["period_id"]: DeliveryPeriod.from_dict(p) for p in session.get("delivery_periods", [])}
        return {
            s.structure_id: s.economic_key(periods[s.period_id])
            for s in (requested_structure(row) for row in session.get("requested_structures", []))
        }

    before = identities(old) if old else {}
    after = identities(config)
    added = sorted(after.keys() - before.keys())
    removed = sorted(before.keys() - after.keys())
    changed = sorted(k for k in before.keys() & after.keys() if before[k] != after[k])
    affected = set(removed + changed)

    evidence = set()
    for response in (previous or {}).get("approved_cps", {}).values():
        evidence.update(q["structure_id"] for q in response.get("quotes", []))
    evidence.update(q["structure_id"] for q in old.get("benchmarks", []))
    blocked = sorted(affected & evidence)

    edited = bool(previous and any(old.get(k) != v for k, v in config.items() if k != "workflow_status"))
    impact = {
        "added": added,
        "removed": removed,
        "changed": changed,
        "blocked_structure_ids": blocked,
        "requires_confirmation": edited,
        "can_save": not blocked,
    }
    signature = fingerprint(
        {
            "configuration": config,
            "impact": impact,
            "base_revision": (previous or {}).get("active_revision_id"),
        },
        "rfq-configuration-preview-v1",
    )
    return {
        "status": "previewed",
        "configuration": config,
        "impact": impact,
        "preview_hash": signature,
        "structure_count": len(after),
        "period_count": len(config["delivery_periods"]),
    }


def apply_configuration(preview: dict, body: dict, previous: dict | None = None) -> tuple[dict, dict, str]:
    if body.get("preview_hash") != preview["preview_hash"]:
        raise StructureWorkflowPending("Configuration or revision changed. Preview again before saving.")
    impact = preview["impact"]
    if not impact["can_save"]:
        raise StructureWorkflowPending(
            "These changes affect saved quote/benchmark evidence: "
            + ", ".join(impact["blocked_structure_ids"])
            + ". Keep the existing terms or create a new RFQ; no prices have been removed."
        )
    reason = body.get("change_reason", "")
    if impact["requires_confirmation"] and (
        body.get("impact_confirmed") is not True or not isinstance(reason, str) or not reason.strip()
    ):
        raise ValueError("Review the impact and supply a change reason before saving this revision")
    if not isinstance(reason, str) or len(reason) > 1000:
        raise ValueError("Change reason must be text of at most 1000 characters")

    session = deepcopy((previous or {}).get("session", {}))
    session.update(preview["configuration"])
    approved_cps = deepcopy((previous or {}).get("approved_cps", {}))
    return session, approved_cps, reason.strip()
