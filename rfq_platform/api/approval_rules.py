"""Approval, review-gate and narrative rules (stateless; extracted from web_app.py)."""
from __future__ import annotations

import copy
import hashlib
import json
import math
import re
from datetime import datetime
from decimal import Decimal
from cp_parser.models import SessionConfig
from rfq_platform.domain.rules import normalize_tenor_band_pairs, session_tenor_band_pairs
from rfq_platform.application.flexible_quotes import MYT


class ApprovalValidationError(ValueError):
    """Raised when an approval payload is not financially or structurally valid."""

    def __init__(self, errors: list[str]):
        self.errors = errors
        super().__init__("; ".join(errors))


class ApprovalContextError(ValueError):
    """Raised when an approval no longer belongs to the active RFQ parse draft."""


def format_seconds_to_hms(seconds: int) -> str:
    hrs = seconds // 3600
    mins = (seconds % 3600) // 60
    secs = seconds % 60
    return f"{hrs:02d}:{mins:02d}:{secs:02d}"


def parse_rfq_arrival_time(value: object, session_date: str, blast_time: object = None) -> datetime:
    """Date an explicit RFQ.A clock, including an evening-blast rollover."""
    try:
        exercise_date = datetime.strptime(str(session_date), "%Y-%m-%d").date()
    except (TypeError, ValueError) as exc:
        raise ValueError("Active RFQ date must use YYYY-MM-DD") from exc

    text = str(value or "").strip()
    if re.match(r'^\d{4}-\d{2}-\d{2}[T ]|^\d{2}/\d{2}/\d{4} ', text):
        from rfq_platform.domain.time import normalize_valuation_timestamp
        return datetime.fromisoformat(normalize_valuation_timestamp(text, 'MYT')).replace(tzinfo=None)
    if re.match(r"^\d{1,2}:\d{2}$", text):
        text = f"{text}:00"
    try:
        arrival_time = datetime.strptime(text, "%H:%M:%S").time()
    except ValueError as exc:
        raise ValueError("rfq_a is required: enter HH:MM:SS or a full date/time") from exc
    from rfq_platform.domain.time import infer_response_datetime
    return infer_response_datetime(exercise_date.isoformat(), blast_time, arrival_time.isoformat()).replace(tzinfo=None)


def get_rfq_revision(session: SessionConfig | dict) -> str:
    """Return an opaque revision for the parse-relevant RFQ configuration."""
    data = session.to_dict() if hasattr(session, "to_dict") else dict(session or {})
    if data.get('structure_schema_version') == 2:
        return hashlib.sha256(json.dumps(data, sort_keys=True, separators=(',', ':')).encode()).hexdigest()
    revision_data = {
        "session_id": str(data.get("session_id") or ""),
        "date": str(data.get("date") or ""),
        "commodity": str(data.get("commodity") or ""),
        "tenors": [str(value) for value in (data.get("tenors") or [])],
        "bands": [str(value) for value in (data.get("bands") or [])],
        "tenor_band_pairs": session_tenor_band_pairs(data),
        "rfq_t": str(data.get("rfq_t") or ""),
        "source_workbook": str(data.get("source_workbook") or ""),
        "source_sheet_name": str(data.get("source_sheet_name") or ""),
    }
    canonical = json.dumps(revision_data, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:20]


def validate_approval_binding(
    body: dict,
    draft: dict,
    *,
    current_rfq_id: str,
    current_rfq_revision: str,
) -> None:
    """Reject missing, mismatched, or stale parse/approve context."""
    parse_id = str(body.get("parse_id") or "").strip()
    requested_rfq_id = str(body.get("rfq_id") or body.get("session_id") or "").strip()
    requested_revision = str(body.get("rfq_revision") or "").strip()
    if not parse_id:
        raise ApprovalContextError("parse_id is required; parse the response again")
    if not requested_rfq_id:
        raise ApprovalContextError("rfq_id is required; parse the response again")
    if not requested_revision:
        raise ApprovalContextError("rfq_revision is required; parse the response again")

    expected_parse_id = str(draft.get("parse_id") or "")
    expected_rfq_id = str(draft.get("rfq_id") or "")
    expected_revision = str(draft.get("rfq_revision") or "")
    if parse_id != expected_parse_id:
        raise ApprovalContextError("Parse draft does not match this approval")
    if requested_rfq_id != expected_rfq_id:
        raise ApprovalContextError("Approval belongs to a different RFQ")
    if requested_revision != expected_revision:
        raise ApprovalContextError("Approval uses an outdated RFQ revision")
    if expected_rfq_id != str(current_rfq_id):
        raise ApprovalContextError("The active RFQ changed after parsing")
    if expected_revision != str(current_rfq_revision):
        raise ApprovalContextError("The active RFQ configuration changed after parsing")
    if body.get("session_id") and str(body["session_id"]) != expected_rfq_id:
        raise ApprovalContextError("session_id does not match the parsed RFQ")


def _active_band_widths(active_bands: list[str]) -> dict[str, float]:
    widths: dict[str, float] = {}
    for raw_band in active_bands:
        label = str(raw_band).strip()
        if not label:
            continue
        try:
            numeric = float(label)
        except ValueError as exc:
            raise ApprovalValidationError(
                [f"Active band {label!r} is not a supported numeric protection width"]
            ) from exc
        if not math.isfinite(numeric) or numeric == 0:
            raise ApprovalValidationError(
                [f"Active band {label!r} must be a non-zero numeric protection width"]
            )
        widths[label] = abs(numeric)
        canon_label = f"-{abs(numeric):g}"
        widths[canon_label] = abs(numeric)
    if not widths:
        raise ApprovalValidationError(["The active RFQ has no protection bands"])
    return widths


def validate_tenor_band_pairs(values: object) -> list[dict[str, str]]:
    if not isinstance(values, list):
        raise ApprovalValidationError(["tenor_band_pairs must be an array"])
    pairs = normalize_tenor_band_pairs(values)
    if not pairs:
        raise ApprovalValidationError(["At least one tenor-band pair is required"])
    if len(pairs) != len(values):
        raise ApprovalValidationError(["Tenor-band pairs must be complete and unique"])
    _active_band_widths(list(dict.fromkeys(pair["band"] for pair in pairs)))
    return pairs


def validate_approval_quotes(
    quotes: object,
    active_tenors: list[str],
    active_bands: list[str],
    expected_keys: list[str] | None = None,
) -> tuple[list[dict], list[str]]:
    """Validate and normalize quote rows; return clean rows and missing structure keys."""
    errors: list[str] = []
    if not isinstance(quotes, list) or not quotes:
        raise ApprovalValidationError(["At least one parsed quote is required"])

    tenor_lookup = {str(tenor).strip().lower(): str(tenor).strip() for tenor in active_tenors}
    if not tenor_lookup:
        raise ApprovalValidationError(["The active RFQ has no tenors"])
    band_widths = _active_band_widths(active_bands)
    band_lookup = {label.lower(): label for label in band_widths}
    expected_pair_list = [
        (str(key).partition("|")[0].strip().lower(), str(key).partition("|")[2].strip())
        for key in (expected_keys or [])
        if "|" in str(key)
    ]
    if not expected_pair_list:
        expected_pair_list = [
            (tenor.lower(), band)
            for tenor in tenor_lookup.values()
            for band in band_widths
        ]
    expected_pairs = set(expected_pair_list)

    seen: set[tuple[str, str]] = set()
    cleaned: list[dict] = []
    for index, quote in enumerate(quotes, start=1):
        prefix = f"Quote {index}"
        if not isinstance(quote, dict):
            errors.append(f"{prefix} must be an object")
            continue

        raw_tenor = str(quote.get("tenor") or "").strip()
        tenor = tenor_lookup.get(raw_tenor.lower())
        if tenor is None:
            errors.append(f"{prefix} tenor {raw_tenor!r} is not active for this RFQ")

        raw_band = str(quote.get("band") or "").strip()
        band = band_lookup.get(raw_band.lower())
        if band is None:
            errors.append(f"{prefix} band {raw_band!r} is not active for this RFQ")
        elif tenor is not None and (tenor.lower(), band) not in expected_pairs:
            errors.append(f"{prefix} structure {tenor}|{band} is not selected for this RFQ")

        if tenor is None or band is None:
            continue
        key = (tenor.lower(), band)
        if key in seen:
            errors.append(f"Duplicate quote for {tenor}|{band}")
            continue
        seen.add(key)

        numeric: dict[str, float] = {}
        for field in ("atm_strike", "lower_strike", "premium", "swap_ref"):
            value = quote.get(field)
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                errors.append(f"{prefix} {field} must be a JSON number")
                continue
            parsed = float(value)
            if not math.isfinite(parsed) or parsed <= 0:
                errors.append(f"{prefix} {field} must be finite and greater than zero")
                continue
            numeric[field] = parsed

        if len(numeric) != 4:
            continue
        if numeric["premium"] >= 25:
            errors.append(f"{prefix} premium must be below 25 USD/bbl")
            continue
        implausible_market_fields = [
            field
            for field in ("atm_strike", "lower_strike", "swap_ref")
            if numeric[field] >= 500
        ]
        if implausible_market_fields:
            errors.append(
                f"{prefix} exceeds the supported market-value range in: "
                + ", ".join(implausible_market_fields)
            )
            continue
        actual_width = numeric["atm_strike"] - numeric["lower_strike"]
        expected_width = band_widths[band]
        if abs(actual_width - expected_width) > 1.5:
            errors.append(
                f"{prefix} strike width {actual_width:.4f} does not match "
                f"active band {band} ({expected_width:g})"
            )
            continue

        is_synthetic = quote.get("is_synthetic", False)
        if not isinstance(is_synthetic, bool):
            errors.append(f"{prefix} is_synthetic must be true or false")
            continue
        cleaned.append(
            {
                "tenor": tenor,
                "band": band,
                **numeric,
                "quote_type": str(quote.get("quote_type") or "Indic").strip() or "Indic",
                "is_synthetic": is_synthetic,
                "classification": str(quote.get("classification") or "accepted_direct").strip() or "accepted_direct",
                "strike_source": str(quote.get("strike_source") or "explicit").strip() or "explicit",
                "structure_source": str(quote.get("structure_source") or "parsed").strip() or "parsed",
                "derived_from": [str(item) for item in (quote.get("derived_from") or []) if str(item).strip()],
            }
        )

    if errors:
        raise ApprovalValidationError(errors)

    missing = [
        f"{tenor_lookup.get(tenor, tenor)}|{band}"
        for tenor, band in expected_pair_list
        if (tenor, band) not in seen
    ]
    unexpected = seen - expected_pairs
    if unexpected:
        raise ApprovalValidationError(
            ["Unexpected structures: " + ", ".join(f"{tenor}|{band}" for tenor, band in unexpected)]
        )
    return cleaned, missing


def validate_review_gate(
    quotes: list[dict],
    missing_keys: list[str],
    body: dict,
    immutable_review_reasons: list[str] | None = None,
    *,
    has_edits: bool = False,
) -> dict:
    """Enforce Ready / Review Required / Blocked approval states."""
    if not quotes:
        raise ApprovalValidationError(["Zero-quote parses cannot be approved"])
    has_synthetic = any(bool(quote.get("is_synthetic")) for quote in quotes)
    immutable_reasons = [
        str(reason).strip()
        for reason in (immutable_review_reasons or [])
        if str(reason).strip()
    ]
    if has_edits and not any("edit" in reason.lower() for reason in immutable_reasons):
        immutable_reasons.append("One or more parsed quote values were edited")
    requires_review = bool(missing_keys or has_synthetic or immutable_reasons or has_edits)
    acknowledged = body.get("review_acknowledged") is True
    supplied_reasons = body.get("review_reasons")
    if not isinstance(supplied_reasons, list):
        supplied_reasons = []
    supplied_reasons = [str(reason).strip() for reason in supplied_reasons if str(reason).strip()]
    override_reason = str(body.get("override_reason") or "").strip()
    reasons = immutable_reasons or supplied_reasons
    if override_reason:
        reasons = [*reasons, override_reason]

    if requires_review and not acknowledged:
        if missing_keys:
            why = "incomplete quote coverage"
        elif has_synthetic:
            why = "synthetic/averaged quotes"
        else:
            why = "parser warnings, low confidence, or edited values"
        raise ApprovalValidationError(
            [f"Review acknowledgement is required for {why}"]
        )
    if requires_review and not reasons:
        raise ApprovalValidationError(
            ["A review reason or override reason is required before approval"]
        )
    return {
        "status": "review_required" if requires_review else "ready",
        "review_acknowledged": acknowledged if requires_review else False,
        "review_reasons": reasons,
        "missing_keys": list(missing_keys),
        "contains_synthetic": has_synthetic,
    }


def _audit_decimal(value: object) -> str:
    """Exact decimal text for audit fields. Avoid binary float."""
    return format(Decimal(str(value)), "f")


def merge_approved_quotes(original_quotes: list[dict], edited_quotes: list[dict]) -> tuple[list[dict], int]:
    """Keep parser provenance immutable while accepting validated numeric edits."""
    original_by_key = {
        (str(quote["tenor"]).lower(), str(quote["band"])): quote
        for quote in original_quotes
    }
    edited_by_key = {
        (str(quote["tenor"]).lower(), str(quote["band"])): quote
        for quote in edited_quotes
    }
    if set(original_by_key) != set(edited_by_key):
        raise ApprovalValidationError(
            ["Approved structure keys must exactly match the server-side parse draft"]
        )

    merged: list[dict] = []
    modifications = 0
    audited_fields = ("atm_strike", "lower_strike", "premium", "swap_ref")
    for quote in edited_quotes:
        key = (str(quote["tenor"]).lower(), str(quote["band"]))
        original = original_by_key[key]
        item = dict(quote)
        item["quote_type"] = str(original.get("quote_type") or "Indic")
        item["is_synthetic"] = bool(original.get("is_synthetic", False))
        item["classification"] = str(original.get("classification") or "accepted_direct")
        item["strike_source"] = str(original.get("strike_source") or "explicit")
        item["structure_source"] = str(original.get("structure_source") or "parsed")
        item["derived_from"] = copy.deepcopy(original.get("derived_from") or [])
        item["premium_initial"] = _audit_decimal(original["premium"])
        item["premium_final"] = _audit_decimal(quote["premium"])
        item["parser_source"] = copy.deepcopy(
            original.get("provenance") or original.get("source") or {}
        )
        for field in audited_fields:
            if Decimal(str(original[field])) != Decimal(str(quote[field])):
                modifications += 1
        merged.append(item)
    return merged, modifications


def build_approved_record(
    *,
    cp_name: str,
    arrival: datetime,
    quotes: list[dict],
    draft: dict,
    review: dict,
    modifications: int,
) -> dict:
    """Build the persisted response from authoritative draft metadata."""
    result = draft.get("result") or {}
    return {
        "cp_name": cp_name,
        "rfq_a": arrival.strftime("%H:%M:%S"),
        "received_at": arrival.replace(tzinfo=MYT).isoformat(),
        "quotes": quotes,
        "confidence": float(result.get("confidence") or 0.0),
        "expected_count": int(result.get("expected_count") or len(quotes)),
        "parse_id": str(draft.get("parse_id") or ""),
        "rfq_id": str(draft.get("rfq_id") or ""),
        "rfq_revision": str(draft.get("rfq_revision") or ""),
        "parser_version": str(result.get("parser_version") or "unknown"),
        "selected_strategy": str(result.get("selected_strategy") or ""),
        "provenance": copy.deepcopy(result.get("provenance") or {}),
        "diagnostics": copy.deepcopy(result.get("diagnostics") or {}),
        "raw_text": str(draft.get("raw_text") or ""),
        "original_parse": {
            "parsed_at": str(draft.get("parsed_at") or ""),
            "rfq_a": str(result.get("rfq_a") or ""),
            "quotes": copy.deepcopy(result.get("quotes") or []),
            "coverage": copy.deepcopy(result.get("coverage") or {}),
            "parse_errors": copy.deepcopy(result.get("parse_errors") or []),
        },
        "review_status": review["status"],
        "review_acknowledged": bool(review["review_acknowledged"]),
        "review_reasons": list(review["review_reasons"]),
        "missing_keys": list(review["missing_keys"]),
        "contains_synthetic": bool(review["contains_synthetic"]),
        "modifications": int(modifications),
        "approved_at": datetime.now().isoformat(),
    }


def generate_executive_narrative(session_dict: dict, approved_dict: dict, cp_summaries: list, best_quotes: dict) -> str:
    """Generates formal GCEM executive commentary matching the 6 & 11 Aug format."""
    cp_summaries = [row for row in cp_summaries if row.get("has_activity", True)]
    if not cp_summaries:
        return "No counterparties have been approved for this session yet."

    date_str = session_dict.get("date", "2026-08-18")
    try:
        dt = datetime.strptime(date_str, "%Y-%m-%d")
        date_formatted = dt.strftime("%d %B %Y")
        day_tag = dt.strftime("%dth %b")
    except Exception:
        date_formatted = date_str
        day_tag = date_str

    total_structures = len(session_tenor_band_pairs(session_dict))
    
    # Leaderboard calculations
    rank1 = cp_summaries[0]
    rank1_cp = rank1["cp_name"]
    rank1_wins = rank1["win_count"]
    rank1_d_best = rank1["avg_delta_best"] or 0.0
    rank1_d_bbg = rank1["avg_delta_bbg"]

    # Responsiveness stats
    latencies = [cp["responsiveness_sec"] for cp in cp_summaries if cp.get("responsiveness_sec") is not None]
    avg_resp_min = round((sum(latencies) / len(latencies)) / 60) if latencies else 20
    
    sorted_by_speed = [cp for cp in cp_summaries if cp.get("responsiveness_sec") is not None]
    sorted_by_speed.sort(key=lambda x: x["responsiveness_sec"])
    fastest = sorted_by_speed[0] if sorted_by_speed else None
    slowest = sorted_by_speed[-1] if sorted_by_speed else None

    # ISDA vs Non-ISDA breakouts
    isda_list = [cp for cp in cp_summaries if cp["isda_category"] == "ISDA"]
    non_isda_list = [cp for cp in cp_summaries if cp["isda_category"] == "Non-ISDA"]
    top_non_isda = non_isda_list[0] if non_isda_list else None

    lines = [
        "Good morning,\n",
        f"Sharing the updated counterparty performance review for the {date_formatted} FY2027 PCHP indicative RFQ.\n",
        "Key Highlights:\n",
        f"**{day_tag} Session**",
        f"• **{rank1_cp}** ranked first, capturing **{rank1_wins} best prices** out of {total_structures} structures requested.",
    ]

    if rank1_d_bbg is not None:
        direction = "below" if rank1_d_bbg <= 0 else "above"
        lines.append(f"• {rank1_cp}'s price averaged **USD{abs(rank1_d_bbg):.2f}/bbl {direction} BBG benchmark** and **USD{rank1_d_best:.2f}/bbl above the best quote** across requested tenors.")

    slow_cps = [cp["cp_name"] for cp in cp_summaries if cp.get("responsiveness_sec", 0) > 1200]
    lines.append(f"• **Responsiveness:** On average, counterparties took **~{avg_resp_min} minutes** to respond.")
    if fastest:
        lines.append(f"  - **Fastest:** {fastest['cp_name']} responded in ~{round(fastest['responsiveness_sec']/60)} minutes ({fastest['responsiveness_str']}).")
    if slow_cps:
        lines.append(f"  - **Over 20 min:** {', '.join(slow_cps)} with {slowest['cp_name'] if slowest else 'JPM'} taking ~{round(slowest['responsiveness_sec']/60) if slowest else 45} minutes.")

    if top_non_isda:
        lines.append("\n**Non-ISDA Counterparties:**")
        lines.append(f"• **{top_non_isda['cp_name']}** ranked first among Non-ISDA counterparties with {top_non_isda['win_count']} best quotes, averaging USD{top_non_isda['avg_delta_best'] or 0.0:.2f}/bbl above the best quote.")
        non_isda_names = [c['cp_name'] for c in non_isda_list]
        lines.append(f"• Non-ISDA coverage: {', '.join(non_isda_names)}.")

    lines.append("\nThank you.")
    return "\n".join(lines)
