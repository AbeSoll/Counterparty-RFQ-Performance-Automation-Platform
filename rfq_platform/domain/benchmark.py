"""Pure validation and provenance policy for benchmark readings."""
from __future__ import annotations

import copy
import math
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation

from .time import infer_response_datetime, normalize_valuation_timestamp
from .structures import decimal_value, decimal_text

VALUE_FIELDS = ("premium", "atm_strike", "lower_strike", "swap_ref")
OPTIONAL_VALUE_FIELDS = ("upper_avg_vol", "lower_avg_vol")
TEXT_FIELDS = ("timestamp", "bop_id")
EVIDENCE_FIELDS = ("source", "provenance", "validation_status", "validation_errors", "retrieved_at", "valuation_at")


def benchmark_volatilities(row):
    """Displayed volatility percentage points, never leg volume allocations.

    Missing is not zero; values above 100% are valid. Keep exact decimals.
    """
    result = {}
    for field in OPTIONAL_VALUE_FIELDS:
        raw = row.get(field)
        if isinstance(raw, str):
            raw = raw.strip().removesuffix('%').strip()
            raw = raw or None
        result[field] = decimal_text(decimal_value(raw, field, optional=True, positive=True))
    return result


def _number(value, label, *, exact=False):
    if value is None or value == "":
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float, str)):
        raise ValueError(f"{label} must be a finite number or blank.")
    if exact:
        return format(decimal_value(str(value), label), 'f')
    try:
        result = float(value)
    except (ValueError, OverflowError):
        raise ValueError(f"{label} must be a finite number or blank.") from None
    if not math.isfinite(result):
        raise ValueError(f"{label} must be a finite number or blank.")
    return result


def same_value(field, left, right):
    """Compare numeric spellings without turning a missing quote into zero."""
    if left in (None, "") or right in (None, ""):
        return left in (None, "") and right in (None, "")
    if field in (*VALUE_FIELDS, *OPTIONAL_VALUE_FIELDS):
        try:
            return Decimal(str(left)) == Decimal(str(right))
        except InvalidOperation:
            return False
    return str(left).strip() == str(right).strip()


def reviewed_benchmarks(submitted, expected_keys, saved, preview=None, *, rfq_date=None, blast_time=None):
    """Validate review input while retaining server-owned source evidence."""
    if not isinstance(submitted, dict):
        raise ValueError("benchmarks must be an object keyed by tenor|band.")
    expected = set(expected_keys)
    if set(submitted) - expected:
        raise ValueError("Benchmarks contain structures outside the selected RFQ.")
    result = {}
    for key, incoming in submitted.items():
        if not isinstance(incoming, dict):
            raise ValueError(f"{key}: benchmark must be an object.")
        tenor, band = key.split("|", 1)
        if incoming.get("tenor", tenor) != tenor or incoming.get("band", band) != band:
            raise ValueError(f"{key}: benchmark identity does not match its structure.")
        baseline = (preview or {}).get(key, saved.get(key, {}))
        exact = baseline.get('source') == 'BOP_API' or baseline.get('provenance', {}).get('original_source') == 'BOP_API'
        row = {"tenor": tenor, "band": band}
        for field in VALUE_FIELDS:
            row[field] = _number(incoming.get(field), f"{key}: {field}", exact=exact)
        for field in OPTIONAL_VALUE_FIELDS:
            row[field] = _number(incoming.get(field), f"{key}: {field}", exact=exact)
        for field in TEXT_FIELDS:
            value = incoming.get(field)
            if value is not None and not isinstance(value, str):
                raise ValueError(f"{key}: {field} must be text.")
            row[field] = (value or "").strip()
            if len(row[field]) > 256:
                raise ValueError(f"{key}: {field} is too long.")
        from_preview = key in (preview or {})
        if from_preview and baseline.get("source") in ("BLPAPI", "BOP_API") and baseline.get("validation_status") != "ready":
            raise ValueError(f"{key}: Bloomberg fields or values are unverified/incomplete. Validate the Terminal mapping before saving.")
        if not baseline and (incoming.get("source") in ("BLPAPI", "BOP_API", "MANUAL_EDIT") or incoming.get("provenance")):
            raise ValueError(f"{key}: Bloomberg preview is missing. Fetch and review again.")
        changes = {
            field: {"before": baseline.get(field), "after": row[field]}
            for field in (*VALUE_FIELDS, *OPTIONAL_VALUE_FIELDS, *TEXT_FIELDS)
            if not same_value(field, baseline.get(field), row[field])
        }
        validate = bool(changes) or from_preview or not baseline
        if validate:
            missing = [field for field in VALUE_FIELDS if row[field] is None]
            if missing:
                raise ValueError(f"{key}: required benchmark fields are missing: {', '.join(missing)}.")
            width = Decimal(str(row["atm_strike"])) - Decimal(str(row["lower_strike"]))
            try:
                band_width = abs(Decimal(band))
            except InvalidOperation:
                raise ValueError(f"{key}: invalid spread band.") from None
            if abs(width - band_width) > Decimal("0.001"):
                raise ValueError(f"{key}: upper and lower strikes must match the spread width.")
            try:
                if "timestamp" not in changes and baseline.get("valuation_at"):
                    valuation_at = normalize_valuation_timestamp(baseline["valuation_at"], "Asia/Kuala_Lumpur")
                elif exact and rfq_date and ':' in row['timestamp'] and 'T' not in row['timestamp'] and ' ' not in row['timestamp']:
                    valuation_at = infer_response_datetime(rfq_date, blast_time, row['timestamp']).isoformat()
                else:
                    valuation_at = normalize_valuation_timestamp(
                        row["timestamp"], "Asia/Kuala_Lumpur",
                        rfq_date if ":" in row["timestamp"] and "T" not in row["timestamp"] and " " not in row["timestamp"] else None,
                    )
            except ValueError as exc:
                raise ValueError(f"{key}: {exc}") from exc
            allowed_date = infer_response_datetime(rfq_date, blast_time, valuation_at[11:19]).date().isoformat() if exact and rfq_date else rfq_date
            if rfq_date and valuation_at[:10] not in (rfq_date, allowed_date):
                raise ValueError(f"{key}: valuation date in MYT does not match the selected RFQ date ({rfq_date}).")
        for field in EVIDENCE_FIELDS:
            if field in baseline:
                row[field] = copy.deepcopy(baseline[field])
        if changes:
            if baseline.get("source") or baseline.get("provenance"):
                provenance = row.setdefault("provenance", {})
                provenance.setdefault("original_source", baseline.get("source", "MANUAL"))
                provenance.setdefault("manual_edits", []).append({
                    "edited_at": datetime.now(timezone.utc).isoformat(), "changes": changes,
                })
                row["source"] = "MANUAL_EDIT"
            else:
                row["source"] = "MANUAL"
            row["validation_status"] = "manual_reviewed"
            row["validation_errors"] = []
        elif not baseline:
            row["source"] = "MANUAL"
        if validate:
            row["valuation_at"] = valuation_at
        result[key] = row
    return result

