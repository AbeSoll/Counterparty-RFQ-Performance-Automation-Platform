"""Versioned semantic fingerprints and stable field differences for review."""
import hashlib
import json
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation

from rfq_platform.domain.rules import canonical_cp_name
from cp_parser.normalizers import normalize_tenor
from .models import ImportFailure

FINGERPRINT_VERSION = "rfq-content-v1"
NUMBERS = {"premium", "premium_initial", "premium_final", "atm_strike", "lower_strike", "swap_ref", "score", "band"}


def canonicalize(snapshot):
    def normalize(value, key=None):
        # Evidence is already JSON-compatible source data. Keys inside it can
        # describe a field mapping (premium="FIELD_ID"), not a pricing value.
        # Preserve raw precision, source timezone and validation messages exactly.
        if key in ("provenance", "validation_errors"):
            return deepcopy(value)
        if key in NUMBERS:
            if value in (None, ""): return None
            try:
                if isinstance(value, bool): raise InvalidOperation()
                number = Decimal(str(value))
                if not number.is_finite(): raise InvalidOperation()
                text = format(number.copy_abs().copy_negate() if key == "band" else number, "f")
                return (text.rstrip("0").rstrip(".") if "." in text else text) if number else "0"
            except (InvalidOperation, ValueError) as exc:
                raise ImportFailure("INVALID_CONTENT", "A semantic comparison contains an invalid decimal.") from exc
        if isinstance(value, dict):
            return {k: normalize(v, k) for k, v in sorted(value.items())}
        if isinstance(value, list): return [normalize(v) for v in value]
        if key == "cp": return canonical_cp_name(value)
        if key == "tenor": return normalize_tenor(str(value)) or str(value)
        if key == "quote_type" and str(value).lower() in ("indic", "indicative"): return "Indicative"
        if key in ("value", "valuation_at") and isinstance(value, str) and "T" in value:
            try:
                stamp = datetime.fromisoformat(value.replace("Z", "+00:00"))
                if stamp.tzinfo is not None:
                    return stamp.astimezone(timezone(timedelta(hours=8))).isoformat()
            except ValueError:
                pass
        return value
    result = normalize(deepcopy(snapshot))
    for response in result.get("responses", []):
        for quote in response.get("quotes", []):
            for field in NUMBERS - {"score", "band"}: quote.setdefault(field, None)
            quote.setdefault("is_synthetic", False)
            quote.setdefault("quote_type", "Indicative")
    # Validate and sort set-like arrays; input/display order is not semantic identity.
    def sorted_unique(items, key):
        keys = [key(item) for item in items]
        if len(keys) != len(set(keys)):
            raise ImportFailure("DUPLICATE_STRUCTURE", "Duplicate CP/structure keys must be resolved before comparing.")
        return sorted(items, key=key)
    structure_key = lambda item: (item["tenor"], item["band"])
    for field in ("structures", "benchmarks"):
        result[field] = sorted_unique(result.get(field, []), structure_key)
    result["responses"] = sorted_unique(result.get("responses", []), lambda item: item["cp"])
    for response in result["responses"]:
        response["quotes"] = sorted_unique(response["quotes"], structure_key)
    result["insights"] = sorted_unique(result.get("insights", []), lambda item: item["cp"])
    return result


def content_hash(snapshot):
    raw = json.dumps(canonicalize(snapshot), sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False)
    return hashlib.sha256((FINGERPRINT_VERSION + "\n" + raw).encode("utf-8")).hexdigest()


def field_diff(existing, incoming):
    def fields(value, path=""):
        if isinstance(value, dict):
            result = {}
            for key, child in value.items(): result.update(fields(child, path + "/" + key))
            return result
        if isinstance(value, list):
            result = {}
            for index, child in enumerate(value):
                key = str(index)
                if isinstance(child, dict):
                    key = child.get("cp") or (f"{child['tenor']}|{child['band']}" if "tenor" in child and "band" in child else key)
                result.update(fields(child, path + "/" + key))
            return result
        return {path: value}
    left, right = fields(canonicalize(existing)), fields(canonicalize(incoming))
    return [{"path": key, "existing": left.get(key), "incoming": right.get(key),
             "existing_present": key in left, "incoming_present": key in right,
             "change": "added" if key not in left else "removed" if key not in right else "changed"}
            for key in sorted(left.keys() | right.keys()) if key not in left or key not in right or left[key] != right[key]]
