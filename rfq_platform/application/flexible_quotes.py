"""Exact-structure extraction and human review. No pricing, learning or execution.

Recognised layouts require explicit headers; uncertain text remains source evidence
for manual mapping. The request resolves aliases, never the machine/RFQ year.
"""
from __future__ import annotations

from copy import deepcopy
from datetime import datetime, timedelta, timezone
from decimal import Decimal
import re

from rfq_platform.domain.structures import (
    QuoteValues, decimal_text, fingerprint, preset_months, validate_request,
)

VERSION = "exact-quotes-v1"
MYT = timezone(timedelta(hours=8))
FIELDS = tuple(QuoteValues.__dataclass_fields__)
NUMBER = r"[+-]?(?:\d+(?:\.\d*)?|\.\d+)"
PAIR = re.compile(rf"({NUMBER})p?\s*/\s*({NUMBER})p?", re.I)
CLOCK = re.compile(r"\b([0-2]\d:[0-5]\d:[0-5]\d)\b")


def _label(text):
    text = re.sub(r"[\s'’\-]", "", text).upper()
    text = re.sub(r"^H([12])", r"\1H", text)
    return re.sub(r"^C(?=\d{2}(?:\d{2})?$)", "CAL", text)


def resolve_periods(label, periods):
    """Resolve full aliases by months, yearless aliases only when unique in scope."""
    token = _label(label)
    try:
        months = preset_months(token)
    except ValueError:
        months = None
    matches = []
    for period in periods:
        if (_label(period.label) == token or (months and period.delivery_months == months)):
            matches.append(period.period_id)
        elif re.fullmatch(r"Q[1-4]|[12]H|CAL|JAN|FEB|MAR|APR|MAY|JUN|JUL|AUG|SEP|OCT|NOV|DEC", token):
            years = {month[:4] for month in period.delivery_months}
            if len(years) == 1 and preset_months(token + next(iter(years))) == period.delivery_months:
                matches.append(period.period_id)
    return list(dict.fromkeys(matches))


def _numbers(text, count):
    # Do not turn an unknown/missing token into zero or discard extra columns.
    tokens = text.strip().rstrip("]").split()
    if len(tokens) != count:
        return None
    values = []
    for token in tokens:
        if token in ("-", "—", "N/A", "NA"):
            values.append(None)
        elif re.fullmatch(r"\$?" + NUMBER, token):
            values.append(token.lstrip("$"))
        else:
            return None
    return values


def extract_quotes(raw_text, session):
    if not isinstance(raw_text, str) or not raw_text.strip() or len(raw_text) > 200_000:
        raise ValueError("Paste a non-empty response of at most 200,000 characters")
    periods, structures = validate_request(session["delivery_periods"], session["requested_structures"])
    lines = raw_text.splitlines()
    candidates, issues, consumed = [], [], set()
    header_pairs, column_periods = None, None
    column_swaps = None
    block_period, block_swap, leg_header, source_clock = None, None, False, None

    def add(line_no, label, buy, sell, values, layout):
        candidate = dict(candidate_id=f"q{len(candidates) + 1}", period_label=label,
                         buy_put_strike=buy, sell_put_strike=sell, values=values,
                         source_lines=[line_no], layout=layout, quoted_at=None,
                         timestamp_basis=None, structure_id=None, warnings=[])
        if source_clock:
            try:
                candidate["quoted_at"] = datetime.fromisoformat(session["date"] + "T" + source_clock).replace(tzinfo=MYT).isoformat()
                candidate["timestamp_basis"] = "message_clock_on_rfq_date_MYT_review_required"
            except ValueError:
                candidate["warnings"].append("Invalid message time; not inferred")
        period_ids = resolve_periods(label, periods)
        matched = [s.structure_id for s in structures if s.period_id in period_ids
                   and s.buy_put_strike == Decimal(buy) and s.sell_put_strike == Decimal(sell)]
        candidate["mapping_status"] = "ambiguous" if len(period_ids) > 1 or len(matched) > 1 else "out_of_scope"
        if len(period_ids) == 1 and len(matched) == 1:
            candidate.update(structure_id=matched[0], mapping_status="matched")
        try:
            prices = QuoteValues.from_dict(values)
            candidate.update(values=prices.to_dict(), calculated_net=decimal_text(prices.calculated_net),
                             arithmetic_status=prices.arithmetic_status)
            if prices.net_premium is None:
                candidate["warnings"].append("Net premium missing; review required")
            if prices.arithmetic_status in ("mismatch", "invalid_leg_order_or_values"):
                candidate["warnings"].append("Net and leg prices disagree; resolve before approval")
        except ValueError as exc:
            candidate.update(arithmetic_status="invalid", calculated_net=None)
            candidate["warnings"].append(str(exc))
        candidates.append(candidate)
        consumed.add(line_no)

    for line_no, raw_line in enumerate(lines, 1):
        text = raw_line.strip()
        if not text:
            continue
        clock = CLOCK.search(text)
        if clock:
            source_clock = clock.group(1)
            text = text[:clock.start()] + text[clock.end():]
            text = text.strip(" :[]")
            if not text:
                consumed.add(line_no)
                continue
        text = text.strip("[] ")
        # Explicit column roles are mandatory; arithmetic alone never decides roles.
        if re.fullmatch(r"Net\s+Prem(?:ium)?\s+Lower\s+Put\s+Higher\s+Put", text, re.I):
            leg_header, block_period, block_swap = True, None, None
            header_pairs = column_periods = None
            consumed.add(line_no)
            continue
        block = re.fullmatch(r"(.+?)\s*\(swap\s+ref\s+\$?(" + NUMBER + r")\)\s*(.*)", text, re.I)
        if block:
            block_period, block_swap, remainder = block.groups()
            if not remainder:
                consumed.add(line_no)
                continue
            text = remainder
        if re.match(r"^Tenor\s", text, re.I):
            body = re.sub(r"^Tenor\s+", "", text, flags=re.I)
            pair_matches = list(PAIR.finditer(body))
            remainder = PAIR.sub("", body).strip()
            if pair_matches and re.fullmatch(r"Swap\s+Ref", remainder, re.I):
                header_pairs = [(m[1], m[2]) for m in pair_matches]
                column_periods, leg_header, block_period = None, False, None
                consumed.add(line_no)
                continue
        if not PAIR.search(text):
            labels = re.sub(r"^(Structure|Tenor)\s+", "", text, flags=re.I).split()
            if labels and all(resolve_periods(label, periods) for label in labels):
                column_periods, column_swaps = labels, None
                header_pairs, leg_header, block_period = None, False, None
                consumed.add(line_no)
                continue
        if column_periods:
            if re.match(r"^swap\s+ref\s", text, re.I):
                column_swaps = _numbers(re.sub(r"^swap\s+ref\s+", "", text, flags=re.I), len(column_periods))
                if column_swaps is not None:
                    consumed.add(line_no)
                    continue
            pair = PAIR.match(text)
            if pair:
                nums = _numbers(text[pair.end():], len(column_periods))
                if nums is not None:
                    for index, label in enumerate(column_periods):
                        if nums[index] is not None:
                            add(line_no, label, pair[1], pair[2],
                                dict(net_premium=nums[index], swap_ref=(column_swaps or [None] * len(nums))[index]), "strike_rows")
                    consumed.add(line_no)
                    continue
        if header_pairs:
            # Split at first numeric price: period names may contain spaces/apostrophes.
            row = re.match(r"^(.+?)\s+(\$?" + NUMBER + r"(?:\s|$).*)$", text)
            if row:
                nums = _numbers(row[2], len(header_pairs) + 1)
                if nums is not None:
                    for index, (buy, sell) in enumerate(header_pairs):
                        if nums[index] is not None:
                            add(line_no, row[1], buy, sell, dict(net_premium=nums[index], swap_ref=nums[-1]), "tenor_rows")
                    consumed.add(line_no)
                    continue
        if leg_header and block_period:
            nums = _numbers(text, 5)
            if nums is not None and nums[0] is not None and nums[1] is not None:
                add(line_no, block_period, nums[1], nums[0], dict(net_premium=nums[2],
                    sell_leg_premium=nums[3], buy_leg_premium=nums[4], swap_ref=block_swap), "tenor_blocks_with_legs")
                continue
        # Do not carry an old layout through a new, unrecognised header/tenor.
        if re.search(r"\b(?:prem|premium|put|tenor|swap|structure)\b", text, re.I):
            header_pairs = column_periods = block_period = None
            leg_header = False

    # Exact duplicate observations collapse but preserve every source occurrence.
    unique = {}
    for candidate in candidates:
        key = fingerprint({k: candidate[k] for k in ("period_label", "buy_put_strike", "sell_put_strike", "values", "quoted_at")}, VERSION)
        if key in unique:
            unique[key]["source_lines"].extend(candidate["source_lines"])
        else:
            unique[key] = candidate
    candidates = list(unique.values())
    for candidate in candidates:
        peers = [q for q in candidates if candidate["structure_id"] and q["structure_id"] == candidate["structure_id"]]
        candidate["conflict"] = len(peers) > 1
    for number, line in enumerate(lines, 1):
        if number not in consumed and line.strip():
            issues.append(dict(source_line=number, text=line, reason="Not mapped; inspect source before approval"))
    mapped = {q["structure_id"] for q in candidates if q["structure_id"]}
    return dict(parser_version=VERSION, candidates=candidates, unmapped_lines=issues,
                missing_structure_ids=[s.structure_id for s in structures if s.structure_id not in mapped],
                expected_count=len(structures), source_lines=[dict(line=i, text=text) for i, text in enumerate(lines, 1)])


def approve_quotes(draft, body, session, previous, *, reviewer, reviewed_at):
    """Explicit row choices, immutable source and server-owned audit metadata."""
    if body.get("terms_confirmed") is not True:
        raise ValueError("Confirm the selected structures, USD/bbl units and quote terms before approval")
    selections = body.get("selections")
    if not isinstance(selections, list) or not selections or len(selections) > len(session["requested_structures"]):
        raise ValueError("Select at least one quote, at most one per requested structure")
    requested = {s["structure_id"] for s in session["requested_structures"]}
    candidates = {c["candidate_id"]: c for c in draft["result"]["candidates"]}
    source_lines = draft["raw_text"].splitlines()
    quote_rows, seen = [], set()
    note = body.get("review_note", "")
    if not isinstance(note, str) or len(note) > 2000:
        raise ValueError("Review note must be text of at most 2,000 characters")
    message_id = fingerprint({"text": draft["raw_text"], "parsed_at": draft["parsed_at"]}, VERSION)
    for selection in selections:
        if not isinstance(selection, dict) or set(selection) - {"candidate_id", "source_line", "structure_id", "values", "reason"}:
            raise ValueError("Unsupported quote review fields")
        structure_id = selection.get("structure_id")
        if structure_id not in requested or structure_id in seen:
            raise ValueError("Choose exactly one quote for each selected requested structure")
        seen.add(structure_id)
        candidate = candidates.get(selection.get("candidate_id"))
        if selection.get("candidate_id") is not None and candidate is None:
            raise ValueError("Unknown source candidate; parse again")
        manual = candidate is None
        if manual:
            line = selection.get("source_line")
            if type(line) is not int or not 1 <= line <= len(source_lines) or not source_lines[line - 1].strip():
                raise ValueError("Manual mapping requires a non-empty original source line")
            original_values, lines = {}, [line]
        else:
            original_values, lines = candidate["values"], candidate["source_lines"]
        supplied = selection.get("values", original_values)
        if not isinstance(supplied, dict) or set(supplied) - set(FIELDS):
            raise ValueError("Only net, optional leg premiums and swap reference can be edited")
        values = QuoteValues.from_dict(supplied)
        if values.net_premium is None or values.arithmetic_status in ("mismatch", "invalid_leg_order_or_values"):
            raise ValueError("Resolve missing net or conflicting leg prices before approval; no tolerance is assumed")
        reason = selection.get("reason", "")
        if not isinstance(reason, str) or len(reason) > 1000:
            raise ValueError("Quote change reason must be text of at most 1,000 characters")
        needs_reason = manual or (candidate and (candidate["structure_id"] != structure_id or
            candidate["conflict"] or values.to_dict() != {k: original_values.get(k) for k in FIELDS}))
        replacing = any(q["structure_id"] == structure_id for q in (previous or {}).get("quotes", []))
        if (needs_reason or replacing) and not reason.strip():
            raise ValueError("Explain each manual mapping, correction, conflict choice or replacement")
        quote_rows.append(dict(structure_id=structure_id, **values.to_dict(), review_status="approved",
            terms_confirmed=True, reviewed_by=reviewer, reviewed_at=reviewed_at,
            received_at=draft["received_at"], quoted_at=candidate.get("quoted_at") if candidate else None,
            quote_type="unspecified", source_message_id=message_id,
            source_evidence=dict(source_lines=lines, candidate=deepcopy(candidate), original_values=original_values),
            review_method="manual_mapping" if manual else "reviewed_extraction", review_reason=reason.strip()))
    # Missing/excluded rows are never silently accepted, declined or zero-filled.
    excluded = len(seen) < len(requested) or len(selections) < len(candidates) or draft["result"]["unmapped_lines"]
    if excluded and not note.strip():
        raise ValueError("Add a review note for partial responses, excluded candidates or unmapped text")
    result = deepcopy(previous or {})
    result.setdefault("source_messages", [])
    if previous and not result["source_messages"]:
        result["source_messages"].append(dict(raw_text=previous.get("raw_text"), provenance="previous_saved_response"))
    result["source_messages"].append(dict(source_message_id=message_id, raw_text=draft["raw_text"],
        parsed_at=draft["parsed_at"], parser_version=VERSION, extraction=deepcopy(draft["result"]),
        review_note=note.strip(), reviewed_by=reviewer, reviewed_at=reviewed_at,
        selected_structure_ids=sorted(seen), base_revision_id=draft["base_revision_id"]))
    merged = {q["structure_id"]: q for q in result.get("quotes", [])}
    merged.update({q["structure_id"]: q for q in quote_rows})
    result.update(cp_name=draft["cp_name"], raw_text=draft["raw_text"], rfq_a=draft["rfq_a"],
        received_at=draft["received_at"], quotes=list(merged.values()), review_status="approved",
        response_coverage="complete" if set(merged) == requested else "partial",
        missing_structure_ids=sorted(requested - set(merged)))
    return result
