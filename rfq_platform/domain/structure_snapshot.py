"""Versioned structure snapshots and non-mutating legacy read projection."""
from __future__ import annotations

from copy import deepcopy
from datetime import date, datetime
from decimal import Decimal, InvalidOperation

from .rules import session_tenor_band_pairs
from .benchmark import OPTIONAL_VALUE_FIELDS, benchmark_volatilities
from .structures import (
    QuoteValues, canonical_json, decimal_text, fingerprint, identifier,
    preset_months, validate_request, structure_quote_values, OUTRIGHT_PUT,
)


CONTENT_VERSION = "rfq-structure-content-v2"


def snapshot_version(payload):
    version = payload.get("snapshot_version", 1)
    if type(version) is not int or version not in (1, 2):
        raise ValueError("Unsupported RFQ snapshot version; update the application before opening it")
    return version


def _timestamp(value, field):
    if value is None:
        return
    if not isinstance(value, str):
        raise ValueError(f"{field} must be an ISO timestamp with timezone, or null")
    try:
        stamp = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        raise ValueError(f"{field} must be an ISO timestamp with timezone, or null") from None
    if stamp.tzinfo is None:
        raise ValueError(f"{field} must retain an explicit timezone")


def _normalise_quote(row, structure_ids, *, benchmark=False):
    if not isinstance(row, dict) or row.get("structure_id") not in structure_ids:
        raise ValueError("Quote/benchmark refers to an unrequested structure_id")
    result = deepcopy(row)
    if 'benchmark_excluded' in row and type(row['benchmark_excluded']) is not bool:
        raise ValueError('benchmark_excluded must be a boolean')
    values = structure_quote_values(row, structure_ids[row['structure_id']])
    result.setdefault('submitted_values', {
        field: str(row[field]) if isinstance(row.get(field), Decimal) else row.get(field)
        for field in QuoteValues.__dataclass_fields__
    })
    result.update(values.to_dict())
    result.update(values.price_summary())
    if benchmark and any(f in row for f in OPTIONAL_VALUE_FIELDS):
        result.update(benchmark_volatilities(row))
        if structure_ids[row['structure_id']].product == OUTRIGHT_PUT and result['lower_avg_vol'] is not None:
            raise ValueError('An outright put cannot have sell-leg volatility')
    if (values.net_premium is not None and row.get('source_evidence')
            and row.get('net_basis') in (None, 'legacy_recorded')):
        # Older parser revisions did not distinguish supplied/derived values.
        # Do not retroactively assert that a recorded net was quoted by the CP.
        result['net_basis'] = 'legacy_recorded'
    status = row.get("review_status", "unreviewed")
    if status not in ("unreviewed", "needs_review", "approved", "rejected"):
        raise ValueError("Invalid quote review status")
    result["review_status"] = status
    if type(row.get("terms_confirmed", False)) is not bool:
        raise ValueError("terms_confirmed must be a boolean, not an inferred parser score")
    result["terms_confirmed"] = row.get("terms_confirmed", False)
    for field in ("requested_at", "quoted_at", "received_at", "valuation_at", "reviewed_at"):
        _timestamp(row.get(field), field)
    if status == "approved":
        if not result["terms_confirmed"] or not isinstance(row.get("reviewed_by"), str) or not row['reviewed_by'].strip() or not row.get("reviewed_at"):
            raise ValueError("Approved values require confirmed terms and reviewer/time evidence")
        if values.effective_net is None or values.arithmetic_status == "invalid_leg_order_or_values":
            raise ValueError("Resolve missing net or invalid leg prices before approval")
        if benchmark and values.net_premium is None:
            raise ValueError("Approved benchmarks require a supplied net valuation")
        if benchmark and (not row.get("valuation_at") or not row.get("source")):
            raise ValueError("Approved benchmarks require source and valuation timestamp")
    return result


def flexible_payload(session, responses, ratings):
    """Validate/normalise the v2 contract; preserve evidence and optional values.

    This is an internal, gated storage contract. HTTP/composer/parser support is
    intentionally not provided in Phase 1. Unapproved rows can be retained for
    review, but this function never upgrades their status.
    """
    session = deepcopy(session)
    if type(session.get("structure_schema_version")) is not int or session["structure_schema_version"] != 2:
        raise ValueError("Flexible sessions require structure_schema_version=2")
    identifier(session.get("session_id"), "session_id")
    if not isinstance(session.get("date"), str) or date.fromisoformat(session["date"]).isoformat() != session["date"]:
        raise ValueError("RFQ date must use YYYY-MM-DD")
    sequence = session.get("exercise_sequence")
    if type(sequence) is not int or sequence < 1:
        raise ValueError("RFQ sequence must be a positive integer")
    if any(session.get(field) for field in ("tenors", "bands", "tenor_band_pairs", "bbg_benchmarks")):
        raise ValueError("Do not mix legacy tenor/band fields with an explicit-structure session")
    periods, structures = validate_request(session.get("delivery_periods"), session.get("requested_structures"))
    session["delivery_periods"] = [p.to_dict() for p in periods]
    session["requested_structures"] = [s.to_dict() for s in structures]
    structure_ids = {s.structure_id: s for s in structures}
    responses = deepcopy(responses)
    if not isinstance(responses, dict):
        raise ValueError("CP responses must be keyed by counterparty code")
    for cp, response in responses.items():
        identifier(cp, "counterparty code")
        if not isinstance(response, dict) or not isinstance(response.get("quotes"), list):
            raise ValueError("Each CP response requires an explicit quotes list")
        _timestamp(response.get('received_at'), 'response received_at')
        response["quotes"] = [_normalise_quote(q, structure_ids) for q in response["quotes"]]
        ids = [q["structure_id"] for q in response["quotes"]]
        if len(ids) != len(set(ids)):
            raise ValueError("Conflicting/duplicate CP quotes must be resolved before saving a revision")
    benchmarks = session.get("benchmarks", [])
    if not isinstance(benchmarks, list):
        raise ValueError("Benchmarks must be a list keyed by structure_id")
    session["benchmarks"] = [_normalise_quote(b, structure_ids, benchmark=True) for b in benchmarks]
    ids = [b["structure_id"] for b in session["benchmarks"]]
    if len(ids) != len(set(ids)):
        raise ValueError("Duplicate structure benchmark")
    # Preserve source/display order in the snapshot; canonical business hashing
    # treats collections as sets of identities, not order-dependent economics.
    business = dict(session=deepcopy(session), responses=deepcopy(responses), insights=deepcopy(ratings))
    business["session"]["delivery_periods"].sort(key=lambda p: p["period_id"])
    business["session"]["requested_structures"].sort(key=lambda s: s["structure_id"])
    business["session"]["benchmarks"].sort(key=lambda b: b["structure_id"])
    for response in business["responses"].values():
        response["quotes"].sort(key=lambda q: q["structure_id"])
    result = dict(snapshot_version=2, session=session, approved_cps=responses,
                  insight_ratings=deepcopy(ratings), business=business)
    canonical_json(result)  # Reject non-JSON evidence and NaN, never stringify it away.
    return result


def flexible_content_hash(payload):
    return fingerprint(payload["business"], CONTENT_VERSION)


def _legacy_number(value):
    if value is None or isinstance(value, bool):
        return None
    try:
        number = Decimal(str(value))
        return decimal_text(number) if number.is_finite() else None
    except InvalidOperation:
        return None


def structure_read_model(payload):
    """Project saved v1 or v2 evidence without writing or fabricating terms.

    Legacy strikes remain on each quote/benchmark, NOT on the ATM request.
    Legacy year-bearing labels can describe months, but that reconstruction is
    explicitly marked, with quote/size conventions still unknown.
    """
    version = snapshot_version(payload)
    session = payload["session"]
    if version == 2:
        return dict(read_model_version=2, source_snapshot_version=2,
                    session=deepcopy(session), responses=deepcopy(payload["approved_cps"]),
                    benchmarks=deepcopy(session.get("benchmarks", [])), warnings=[])
    pairs = {}
    for row in payload.get("business", {}).get("structures", []) or session_tenor_band_pairs(session):
        pairs[(row["tenor"], str(row["band"]))] = row
    for response in payload.get("approved_cps", {}).values():
        for row in response.get("quotes", []):
            pairs.setdefault((row["tenor"], str(row["band"])), row)
    benchmarks = []
    for key, row in session.get("bbg_benchmarks", {}).items():
        tenor, _, band = key.partition("|")
        tenor, band = row.get("tenor") or tenor, str(row.get("band") or band)
        pairs.setdefault((tenor, band), row)
        benchmarks.append((tenor, band, row))
    periods, period_ids, structures, ids, warnings = [], {}, [], {}, []
    for tenor, band in pairs:
        if tenor not in period_ids:
            period_id = "legacy-period-" + fingerprint(tenor, "legacy-period-v1")[:24]
            period_ids[tenor] = period_id
            try:
                months = list(preset_months(tenor))
            except ValueError:
                months = None
                warnings.append(f"Unverified delivery schedule: {tenor}")
            periods.append(dict(period_id=period_id, label=tenor, delivery_months=months,
                                monthly_quantities_bbl=None,
                                schedule_source="legacy_label" if months else "unknown"))
        structure_id = "legacy-" + fingerprint([tenor, band], "legacy-structure-v1")[:24]
        ids[(tenor, band)] = structure_id
        structures.append(dict(structure_id=structure_id, period_id=period_ids[tenor],
                               strike_mode="ATM_MINUS_BAND", legacy_key=f"{tenor}|{band}",
                               buy_put_strike=None, sell_put_strike=None, legacy_band=band,
                               quote_basis=None, settlement_convention=None,
                               terms_status="legacy_unverified"))

    def quote_projection(row, tenor, band):
        return dict(structure_id=ids[(tenor, band)], net_premium=_legacy_number(row.get("premium")),
                    buy_leg_premium=None, sell_leg_premium=None,
                    recorded_buy_put_strike=_legacy_number(row.get("atm_strike")),
                    recorded_sell_put_strike=_legacy_number(row.get("lower_strike")),
                    swap_ref=_legacy_number(row.get("swap_ref")), terms_status="legacy_unverified",
                    source_evidence=deepcopy(row))

    responses = {}
    for cp, response in payload.get("approved_cps", {}).items():
        responses[cp] = {**deepcopy(response), "quotes": [
            quote_projection(q, q["tenor"], str(q["band"])) for q in response.get("quotes", [])]}
    adapted_session = deepcopy(session)
    adapted_session.update(delivery_periods=periods, requested_structures=structures)
    return dict(read_model_version=2, source_snapshot_version=1, session=adapted_session,
                responses=responses, benchmarks=[quote_projection(row, tenor, band) for tenor, band, row in benchmarks],
                warnings=warnings + ["Legacy request terms are unverified; no strict comparison eligibility is inferred."])
