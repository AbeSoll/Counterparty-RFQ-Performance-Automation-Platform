"""Pure contracts for Bloomberg screen-automation job and result files.

The desktop bot is an adapter.  This module only creates a revision-bound work
order and validates the evidence returned by that adapter.  It deliberately
does not read files, move the cursor, inspect screenshots, or persist a
benchmark.
"""
from __future__ import annotations

import copy
import math
import re
from datetime import date, datetime, time, timezone
from decimal import Decimal, InvalidOperation
from typing import Mapping
from uuid import uuid4

from rfq_platform.domain.rules import structure_sort_key
from rfq_platform.domain.time import normalize_valuation_timestamp


SCHEMA_VERSION = 1
SOURCE = "SCREEN_AUTOMATION"
WIDTH_TOLERANCE = Decimal("0.001")
ATM_TOLERANCE = Decimal("0.001")
_JOB_ID = re.compile(r"bbg-screen-[0-9a-f]{32}")
_JOB_TOKEN = re.compile(r"[A-Za-z0-9_-]{20,128}")
_BOP_ID = re.compile(r"BOP[A-Za-z0-9_]+", re.IGNORECASE)
_CLOCK = re.compile(r"\d{2}:\d{2}(?::\d{2}(?:\.\d+)?)?(?:Z|[+-]\d{2}:\d{2})?")
_NUMBER_FIELDS = ("upper_strike", "lower_strike", "premium", "swap_ref")
_OPTIONAL_NUMBER_FIELDS = ("upper_avg_vol", "lower_avg_vol")


class ScreenAutomationValidationError(ValueError):
    """The job/result contract is incomplete, stale, or financially invalid."""


class _FrozenDict(dict):
    """A JSON-serializable dict whose values cannot be changed after creation."""

    @staticmethod
    def _blocked(*_args, **_kwargs):
        raise TypeError("Screen-automation jobs are immutable.")

    __setitem__ = _blocked
    __delitem__ = _blocked
    clear = _blocked
    pop = _blocked
    popitem = _blocked
    setdefault = _blocked
    update = _blocked
    __ior__ = _blocked

    def __deepcopy__(self, _memo):
        return self


def _freeze(value):
    if isinstance(value, Mapping):
        return _FrozenDict((key, _freeze(item)) for key, item in value.items())
    if isinstance(value, (list, tuple)):
        return tuple(_freeze(item) for item in value)
    return value


def _text(value, label, *, maximum=256, table_safe=False):
    if not isinstance(value, str) or not value.strip():
        raise ScreenAutomationValidationError(f"{label} must be non-empty text.")
    value = value.strip()
    if len(value) > maximum or any(ord(char) < 32 for char in value):
        raise ScreenAutomationValidationError(f"{label} is invalid or too long.")
    if table_safe and any(char in value for char in "\t\r\n|"):
        raise ScreenAutomationValidationError(f"{label} contains a reserved delimiter.")
    return value


def _rfq_date(value):
    value = _text(value, "rfq_date", maximum=10)
    try:
        parsed = date.fromisoformat(value)
    except ValueError:
        raise ScreenAutomationValidationError("rfq_date must use YYYY-MM-DD.") from None
    if parsed.isoformat() != value:
        raise ScreenAutomationValidationError("rfq_date must use YYYY-MM-DD.")
    return value


def _aware_timestamp(value, label):
    value = _text(value, label, maximum=64)
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        offset = parsed.utcoffset()
    except (TypeError, ValueError, OverflowError):
        parsed, offset = None, None
    if parsed is None or parsed.tzinfo is None or offset is None:
        raise ScreenAutomationValidationError(f"{label} must be an ISO timestamp with a UTC offset.")
    return value


def _valuation_time(value):
    value = _text(value, "valuation_time", maximum=64, table_safe=True)
    if re.fullmatch(r"\d{2}:\d{2}", value):
        value = f"{value}:00"
    try:
        if _CLOCK.fullmatch(value):
            time.fromisoformat(value.replace("Z", "+00:00"))
        elif re.fullmatch(r"\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}(?::\d{2})?(?:\.\d+)?(?:Z|[+-]\d{2}:\d{2})?", value):
            datetime.fromisoformat(value.replace("Z", "+00:00"))
        else:
            raise ValueError
    except ValueError:
        raise ScreenAutomationValidationError(
            "valuation_time must be HH:MM, HH:MM:SS or an ISO date and time."
        ) from None
    return value


def _optional_bop_id(value, key):
    """Validate a BOP identifier when the operator explicitly saved a deal.

    The normal screen-automation job is capture-only, so an empty BOP ID is a
    valid and auditable outcome.  A non-empty value still has to match the
    Bloomberg identifier shape before it can enter a review preview.
    """
    if value is None:
        return ""
    if not isinstance(value, str):
        raise ScreenAutomationValidationError(f"{key}.bop_id must be text.")
    if not value.strip():
        return ""
    bop_id = _text(value, f"{key}.bop_id", table_safe=True)
    if not _BOP_ID.fullmatch(bop_id):
        raise ScreenAutomationValidationError(f"{key}.bop_id is invalid.")
    return bop_id


def _decimal(value, label, *, positive=False):
    if value is None or value == "" or isinstance(value, bool) or not isinstance(value, (int, float, str)):
        raise ScreenAutomationValidationError(f"{label} must be a finite number; missing values are not zero.")
    try:
        result = Decimal(str(value).strip())
    except (InvalidOperation, ValueError):
        raise ScreenAutomationValidationError(f"{label} must be a finite number; missing values are not zero.") from None
    if not result.is_finite():
        raise ScreenAutomationValidationError(f"{label} must be finite.")
    if positive and result <= 0:
        raise ScreenAutomationValidationError(f"{label} must be greater than zero.")
    if positive:
        try:
            numeric = float(result)
        except (OverflowError, ValueError):
            numeric = math.inf
        if not math.isfinite(numeric) or numeric <= 0:
            raise ScreenAutomationValidationError(f"{label} is outside the supported positive numeric range.")
    return result


def _decimal_text(value):
    return format(value, "f")


def _pair_values(pair, index):
    if not isinstance(pair, Mapping):
        raise ScreenAutomationValidationError(f"tenor_band_pairs[{index}] must be an object.")
    tenor = _text(pair.get("tenor"), f"tenor_band_pairs[{index}].tenor", table_safe=True)
    band = _text(pair.get("band"), f"tenor_band_pairs[{index}].band", table_safe=True)
    band_number = _decimal(band, f"tenor_band_pairs[{index}].band")
    if band_number == 0:
        raise ScreenAutomationValidationError(f"tenor_band_pairs[{index}].band cannot be zero.")
    width = abs(band_number)
    width_number = float(width)
    if not math.isfinite(width_number) or width_number <= 0:
        raise ScreenAutomationValidationError(f"tenor_band_pairs[{index}].band has an unsupported width.")
    return tenor, band, width_number


def _normalise_pairs(tenor_band_pairs):
    if not isinstance(tenor_band_pairs, (list, tuple)) or not tenor_band_pairs:
        raise ScreenAutomationValidationError("tenor_band_pairs must be a non-empty ordered array.")
    if len(tenor_band_pairs) > 100:
        raise ScreenAutomationValidationError("At most 100 structures can be automated in one job.")
    pairs = []
    identities = set()
    for index, pair in enumerate(tenor_band_pairs):
        tenor, band, width = _pair_values(pair, index)
        identity = (tenor.casefold(), band.casefold())
        if identity in identities:
            raise ScreenAutomationValidationError(f"Duplicate requested structure: {tenor}|{band}.")
        identities.add(identity)
        pairs.append({"tenor": tenor, "band": band, "width": width})
    return sorted(pairs, key=structure_sort_key)


def _revision_context(session_id, rfq_date, expected_revision_id, expected_row_version):
    session_id = _text(session_id, "session_id")
    rfq_date = _rfq_date(rfq_date)
    if expected_revision_id is not None:
        expected_revision_id = _text(expected_revision_id, "expected_revision_id")
    if type(expected_row_version) is not int or expected_row_version < 0:
        raise ScreenAutomationValidationError("expected_row_version must be a non-negative integer.")
    tokens = {
        "session_id": session_id,
        "expected_revision_id": expected_revision_id,
        "expected_row_version": expected_row_version,
    }
    return {**tokens, "rfq_date": rfq_date}, tokens


def create_screen_automation_job(
    *, session_id, rfq_date, expected_revision_id, expected_row_version,
    tenor_band_pairs, job_token=None, generated_at=None,
):
    """Create a serializable, immutable snapshot of the exact requested structures."""
    context, revision_tokens = _revision_context(
        session_id, rfq_date, expected_revision_id, expected_row_version
    )
    if job_token is not None and (not isinstance(job_token, str) or not _JOB_TOKEN.fullmatch(job_token)):
        raise ScreenAutomationValidationError("job_token must be 20-128 URL-safe characters.")
    pairs = _normalise_pairs(tenor_band_pairs)
    generated_at = generated_at or datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
    generated_at = _aware_timestamp(generated_at, "generated_at")
    structures = [
        {
            "key": f"{pair['tenor']}|{pair['band']}",
            "tenor": pair["tenor"],
            "band": pair["band"],
            "width": pair["width"],
        }
        for pair in pairs
    ]
    job = {
        "schema_version": SCHEMA_VERSION,
        "job_id": f"bbg-screen-{uuid4().hex}",
        "job_token": job_token,
        "source": SOURCE,
        "generated_at": generated_at,
        # A system-issued job only reads Bloomberg screen values. Saving a
        # deal is an external write and remains an explicit operator action.
        "save_deal": False,
        "context": context,
        "revision_tokens": revision_tokens,
        "tenor_band_pairs": [
            {"tenor": pair["tenor"], "band": pair["band"]} for pair in pairs
        ],
        "tenors": list(dict.fromkeys(pair["tenor"] for pair in pairs)),
        "bands": list(dict.fromkeys(pair["band"] for pair in pairs)),
        "structures": structures,
    }
    return _freeze(job)


def _validate_job(job):
    if not isinstance(job, Mapping):
        raise ScreenAutomationValidationError("job must be an object.")
    if type(job.get("schema_version")) is not int or job["schema_version"] != SCHEMA_VERSION:
        raise ScreenAutomationValidationError("Unsupported screen-automation job schema_version.")
    if job.get("source") != SOURCE:
        raise ScreenAutomationValidationError(f"Job source must be {SOURCE}.")
    job_id = job.get("job_id")
    if not isinstance(job_id, str) or not _JOB_ID.fullmatch(job_id):
        raise ScreenAutomationValidationError("job_id is invalid.")
    token = job.get("job_token")
    if token is not None and (not isinstance(token, str) or not _JOB_TOKEN.fullmatch(token)):
        raise ScreenAutomationValidationError("job_token is invalid.")
    _aware_timestamp(job.get("generated_at"), "generated_at")
    context = job.get("context")
    if not isinstance(context, Mapping):
        raise ScreenAutomationValidationError("job.context must be an object.")
    expected_context, expected_tokens = _revision_context(
        context.get("session_id"), context.get("rfq_date"),
        context.get("expected_revision_id"), context.get("expected_row_version"),
    )
    revision_tokens = job.get("revision_tokens")
    if not isinstance(revision_tokens, Mapping):
        raise ScreenAutomationValidationError("job.revision_tokens must be an object.")
    _, normalised_tokens = _revision_context(
        revision_tokens.get("session_id"), expected_context["rfq_date"],
        revision_tokens.get("expected_revision_id"), revision_tokens.get("expected_row_version"),
    )
    if (
        dict(context) != expected_context
        or dict(revision_tokens) != normalised_tokens
        or normalised_tokens != expected_tokens
    ):
        raise ScreenAutomationValidationError("Job revision context is inconsistent.")
    pairs = _normalise_pairs(job.get("tenor_band_pairs"))
    expected_tenors = list(dict.fromkeys(pair["tenor"] for pair in pairs))
    expected_bands = list(dict.fromkeys(pair["band"] for pair in pairs))
    if list(job.get("tenors") or []) != expected_tenors or list(job.get("bands") or []) != expected_bands:
        raise ScreenAutomationValidationError("Job tenor/band metadata is inconsistent.")
    structures = job.get("structures")
    if not isinstance(structures, (list, tuple)) or len(structures) != len(pairs):
        raise ScreenAutomationValidationError("Job structures do not match tenor_band_pairs.")
    normalised_structures = []
    for index, (structure, pair) in enumerate(zip(structures, pairs)):
        if not isinstance(structure, Mapping):
            raise ScreenAutomationValidationError(f"structures[{index}] must be an object.")
        expected_key = f"{pair['tenor']}|{pair['band']}"
        if structure.get("key") != expected_key or structure.get("tenor") != pair["tenor"] or structure.get("band") != pair["band"]:
            raise ScreenAutomationValidationError(f"Job structure identity is inconsistent for {expected_key}.")
        width = _decimal(structure.get("width"), f"{expected_key}.width", positive=True)
        if width != Decimal(str(pair["width"])):
            raise ScreenAutomationValidationError(f"Job structure width is inconsistent for {expected_key}.")
        normalised_structures.append({**dict(structure), "width_decimal": width})
    return {
        "job_id": job_id,
        "job_token": token,
        "context": expected_context,
        "revision_tokens": expected_tokens,
        "structures": normalised_structures,
    }


def _screenshot_reference(value, key):
    value = _text(value, f"{key}.screenshot", maximum=512)
    if (
        value.startswith(("/", "\\"))
        or re.match(r"^[A-Za-z]:", value)
        or "://" in value
        or ":" in value
        or any(part == ".." for part in re.split(r"[\\/]", value))
    ):
        raise ScreenAutomationValidationError(
            f"{key}.screenshot must be a relative path without traversal."
        )
    return value


def validate_screen_automation_result(job, payload):
    """Validate one complete result against its immutable job and retain evidence."""
    if isinstance(job, Mapping) and job.get('schema_version') == 2:
        from rfq_platform.application.flexible_benchmarks import validate_exact_result
        return validate_exact_result(job, payload)
    expected = _validate_job(job)
    if not isinstance(payload, Mapping):
        raise ScreenAutomationValidationError("Screen-automation result must be an object.")
    if type(payload.get("schema_version")) is not int or payload["schema_version"] != SCHEMA_VERSION:
        raise ScreenAutomationValidationError("Unsupported screen-automation result schema_version.")
    if payload.get("source") != SOURCE:
        raise ScreenAutomationValidationError(f"Result source must be {SOURCE}.")
    if payload.get("job_id") != expected["job_id"]:
        raise ScreenAutomationValidationError("Result job_id does not match the issued job.")
    if payload.get("job_token") != expected["job_token"]:
        raise ScreenAutomationValidationError("Result job_token does not match the issued job.")
    result_context = payload.get("context")
    if not isinstance(result_context, Mapping):
        raise ScreenAutomationValidationError("Result context is stale or belongs to another RFQ.")
    normalised_context, context_tokens = _revision_context(
        result_context.get("session_id"), result_context.get("rfq_date"),
        result_context.get("expected_revision_id"), result_context.get("expected_row_version"),
    )
    if dict(result_context) != normalised_context or normalised_context != expected["context"]:
        raise ScreenAutomationValidationError("Result context is stale or belongs to another RFQ.")
    result_tokens = payload.get("revision_tokens")
    if not isinstance(result_tokens, Mapping):
        raise ScreenAutomationValidationError("Result revision_tokens are stale or inconsistent.")
    _, normalised_tokens = _revision_context(
        result_tokens.get("session_id"), normalised_context["rfq_date"],
        result_tokens.get("expected_revision_id"), result_tokens.get("expected_row_version"),
    )
    if (
        dict(result_tokens) != normalised_tokens
        or normalised_tokens != context_tokens
        or normalised_tokens != expected["revision_tokens"]
    ):
        raise ScreenAutomationValidationError("Result revision_tokens are stale or inconsistent.")
    completed_at = _aware_timestamp(payload.get("completed_at"), "completed_at")
    rows = payload.get("rows")
    if not isinstance(rows, (list, tuple)):
        raise ScreenAutomationValidationError("Result rows must be an array.")

    expected_by_key = {structure["key"].casefold(): structure for structure in expected["structures"]}
    supplied = {}
    for index, row in enumerate(rows):
        if not isinstance(row, Mapping):
            raise ScreenAutomationValidationError(f"rows[{index}] must be an object.")
        tenor = _text(row.get("tenor"), f"rows[{index}].tenor", table_safe=True)
        band = _text(row.get("band"), f"rows[{index}].band", table_safe=True)
        key = f"{tenor}|{band}"
        identity = key.casefold()
        if identity in supplied:
            raise ScreenAutomationValidationError(f"Duplicate result structure: {key}.")
        if identity not in expected_by_key:
            raise ScreenAutomationValidationError(f"Unexpected result structure: {key}.")
        expected_structure = expected_by_key[identity]
        if tenor != expected_structure["tenor"] or band != expected_structure["band"]:
            raise ScreenAutomationValidationError(f"Result structure spelling does not match the job: {key}.")
        if row.get("status") != "ok":
            raise ScreenAutomationValidationError(f"{key}: status must be ok before import.")
        if row.get("source", SOURCE) != SOURCE:
            raise ScreenAutomationValidationError(f"{key}: source must be {SOURCE}.")
        numbers = {
            field: _decimal(row.get(field), f"{key}.{field}", positive=True)
            for field in _NUMBER_FIELDS
        }
        for field in _OPTIONAL_NUMBER_FIELDS:
            val = row.get(field)
            if val is not None and val != "":
                numbers[field] = _decimal(val, f"{key}.{field}", positive=True)
            else:
                numbers[field] = None
        observed_width = numbers["upper_strike"] - numbers["lower_strike"]
        if observed_width <= 0 or abs(observed_width - expected_structure["width_decimal"]) > WIDTH_TOLERANCE:
            raise ScreenAutomationValidationError(
                f"{key}: upper and lower strikes must match the requested spread width within 0.001."
            )
        if abs(numbers["upper_strike"] - numbers["swap_ref"]) > ATM_TOLERANCE:
            raise ScreenAutomationValidationError(
                f"{key}: upper strike must match Wtd Swap Price within 0.001 for an ATM put spread."
            )
        valuation = _valuation_time(row.get("valuation_time"))
        captured_at = _aware_timestamp(row.get("captured_at"), f"{key}.captured_at")
        bop_id = _optional_bop_id(row.get("bop_id"), key)
        screenshot = _screenshot_reference(row["screenshot"], key) if row.get("screenshot") else ""
        raw_values = row.get("raw_values")
        if not isinstance(raw_values, Mapping):
            raise ScreenAutomationValidationError(f"{key}.raw_values must be an object.")
        if "width" in row:
            returned_width = _decimal(row["width"], f"{key}.width", positive=True)
            if abs(returned_width - expected_structure["width_decimal"]) > WIDTH_TOLERANCE:
                raise ScreenAutomationValidationError(f"{key}: returned width does not match the job.")
        vol_data = {
            field: copy.deepcopy(row[field])
            for field in _OPTIONAL_NUMBER_FIELDS
            if field in row and row[field] is not None
        }
        supplied[identity] = {
            "tenor": tenor,
            "band": band,
            "status": "ok",
            "source": SOURCE,
            **{field: copy.deepcopy(row[field]) for field in _NUMBER_FIELDS},
            **vol_data,
            "valuation_time": valuation,
            "captured_at": captured_at,
            "bop_id": bop_id,
            "screenshot": screenshot,
            "raw_values": copy.deepcopy(dict(raw_values)),
        }

    missing = [structure["key"] for structure in expected["structures"] if structure["key"].casefold() not in supplied]
    if missing:
        raise ScreenAutomationValidationError(
            f"Result is missing requested structures: {', '.join(missing)}."
        )
    ordered_rows = [supplied[structure["key"].casefold()] for structure in expected["structures"]]
    return {
        "schema_version": SCHEMA_VERSION,
        "job_id": expected["job_id"],
        "job_token": expected["job_token"],
        "source": SOURCE,
        "completed_at": completed_at,
        "context": copy.deepcopy(expected["context"]),
        "revision_tokens": copy.deepcopy(expected["revision_tokens"]),
        "rows": ordered_rows,
        "validation_status": "validated_for_preview",
    }


def table_paste_text(validated):
    """Render the parser's eight tab-separated columns, without a header row."""
    if not isinstance(validated, Mapping) or validated.get("source") != SOURCE or validated.get("validation_status") != "validated_for_preview":
        raise ScreenAutomationValidationError("Validate the screen-automation result before rendering TABLE_PASTE text.")
    lines = []
    for row in validated.get("rows", []):
        values = [
            row["tenor"], row["band"],
            _decimal_text(_decimal(row["upper_strike"], "upper_strike", positive=True)),
            _decimal_text(_decimal(row["lower_strike"], "lower_strike", positive=True)),
            _decimal_text(_decimal(row["premium"], "premium", positive=True)),
            _decimal_text(_decimal(row["swap_ref"], "swap_ref", positive=True)),
            row["valuation_time"], row["bop_id"],
        ]
        lines.append("\t".join(values))
    return "\n".join(lines)


def screen_result_to_benchmark_result(validated):
    """Convert validated evidence into a preview result without discarding provenance."""
    if (isinstance(validated, Mapping) and validated.get('structure_schema_version') == 2
            and validated.get('validation_status') == 'validated_for_preview'):
        return copy.deepcopy(validated)
    if not isinstance(validated, Mapping) or validated.get("source") != SOURCE or validated.get("validation_status") != "validated_for_preview":
        raise ScreenAutomationValidationError("Validate the screen-automation result before creating a benchmark preview.")
    benchmarks = {}
    for row in validated.get("rows", []):
        key = f"{row['tenor']}|{row['band']}"
        valuation = row["valuation_time"]
        try:
            valuation_at = normalize_valuation_timestamp(
                valuation,
                "Asia/Kuala_Lumpur",
                validated["context"]["rfq_date"] if _CLOCK.fullmatch(valuation) else None,
            )
        except ValueError as exc:
            raise ScreenAutomationValidationError(f"{key}: {exc}") from exc
        if valuation_at[:10] != validated["context"]["rfq_date"]:
            raise ScreenAutomationValidationError(
                f"{key}: valuation date in MYT does not match the job RFQ date."
            )
        benchmarks[key] = {
            "tenor": row["tenor"],
            "band": row["band"],
            "atm_strike": float(_decimal(row["upper_strike"], f"{key}.upper_strike", positive=True)),
            "upper_avg_vol": float(_decimal(row["upper_avg_vol"], f"{key}.upper_avg_vol", positive=True)) if row.get("upper_avg_vol") is not None else None,
            "lower_strike": float(_decimal(row["lower_strike"], f"{key}.lower_strike", positive=True)),
            "lower_avg_vol": float(_decimal(row["lower_avg_vol"], f"{key}.lower_avg_vol", positive=True)) if row.get("lower_avg_vol") is not None else None,
            "premium": float(_decimal(row["premium"], f"{key}.premium", positive=True)),
            "swap_ref": float(_decimal(row["swap_ref"], f"{key}.swap_ref", positive=True)),
            "timestamp": row["valuation_time"],
            "valuation_at": valuation_at,
            "bop_id": row["bop_id"],
            "source": SOURCE,
            "validation_status": "ready",
            "validation_errors": [],
            "provenance": {
                "source": SOURCE,
                "job_id": validated["job_id"],
                "captured_at": row["captured_at"],
                "screenshot": row["screenshot"],
                "raw_values": copy.deepcopy(row["raw_values"]),
                "mapping_verified": False,
                "capture_method": "clipboard_and_screen",
                "valuation_at": row["valuation_time"],
                "normalized_valuation_at": valuation_at,
                "valuation_timezone": "Asia/Kuala_Lumpur",
            },
        }
    return {
        "success": True,
        "complete": True,
        "source": SOURCE,
        "count": len(benchmarks),
        "benchmarks": benchmarks,
        "errors": [],
        "warnings": [
            "Screen-automation values require operator review before save.",
        ],
        "job_id": validated["job_id"],
        "job_token": validated["job_token"],
        "context": copy.deepcopy(validated["context"]),
        "revision_tokens": copy.deepcopy(validated["revision_tokens"]),
    }


__all__ = [
    "SCHEMA_VERSION", "SOURCE", "ScreenAutomationValidationError",
    "create_screen_automation_job", "validate_screen_automation_result",
    "table_paste_text", "screen_result_to_benchmark_result",
]
