"""Read-only business matching and staged decision evaluation, before revisions exist."""
from __future__ import annotations

import hashlib
import json
import re
import sqlite3
from copy import deepcopy
from datetime import date, datetime, timedelta, timezone

from rfq_platform.domain.rules import canonical_cp_name, session_tenor_band_pairs
from .fingerprint import content_hash, field_diff
from .models import ImportFailure


def token(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, default=str, separators=(",", ":")).encode()).hexdigest()


def legacy_timestamp(value, day, sent=None):
    if value in (None, "", "NA"): return {"value": None, "status": "missing"}
    try:
        text = str(value)
        if "T" in text or re.match(r"\d{4}-\d{2}-\d{2} ", text):
            stamp = datetime.fromisoformat(text.replace("Z", "+00:00"))
        else:
            stamp = datetime.fromisoformat(day + "T" + text)
        tz = timezone(timedelta(hours=8))
        stamp = stamp.replace(tzinfo=tz) if stamp.tzinfo is None else stamp.astimezone(tz)
        if sent and sent["value"] and stamp < datetime.fromisoformat(sent["value"]): stamp += timedelta(days=1)
        return {"value": stamp.isoformat(), "status": "supplied"}
    except ValueError:
        return {"value": None, "status": "legacy_unverified"}


def legacy_snapshot(session, responses, insights):
    day = session["date"]
    sent = legacy_timestamp(session.get("rfq_t"), day)
    structures = [{**pair, "delivery_start": None, "delivery_end": None} for pair in session_tenor_band_pairs(session)]
    numbers = ("premium", "premium_initial", "premium_final", "atm_strike", "lower_strike", "swap_ref")
    cps = []
    for cp, response in responses.items():
        quotes = [{"tenor": q.get("tenor"), "band": q.get("band"),
                   **{key: q.get(key) for key in numbers}, "quote_type": q.get("quote_type") or "Indicative",
                   "is_synthetic": bool(q.get("is_synthetic"))} for q in response.get("quotes", [])]
        cps.append({"cp": canonical_cp_name(cp), "arrival_at": legacy_timestamp(response.get("rfq_a"), day, sent), "quotes": quotes})
    benchmarks = []
    for key, b in (session.get("bbg_benchmarks") or {}).items():
        tenor, _, band = key.partition("|")
        benchmarks.append({"tenor": b.get("tenor") or tenor, "band": b.get("band") or band,
                           **{field: b.get(field) for field in ("premium", "atm_strike", "lower_strike", "swap_ref")},
                           **{field: b[field] for field in ("upper_avg_vol", "lower_avg_vol") if field in b and b[field] is not None},
                           # An API valuation date must not be replaced by the RFQ date
                           # when its compatibility timestamp contains only a clock time.
                           "valuation_at": legacy_timestamp(b.get("valuation_at") or b.get("timestamp"), day)["value"],
                           "bop_id": b.get("bop_id") or None,
                           **{field: deepcopy(b[field]) for field in
                              ("source", "provenance", "validation_status", "validation_errors", "retrieved_at")
                              if field in b}})
    return {"date": day, "context": {"commodity": session.get("commodity") or "Brent (CO1)", "instrument": "APO_PUT_SPREAD", "currency": "USD", "premium_unit": "USD/bbl", "timezone": "Asia/Kuala_Lumpur"},
            "sent_at": sent, "structures": structures, "responses": cps, "benchmarks": benchmarks, "insights": insights}


def load_catalogue(db_path):
    """Read one coherent SQLite snapshot without initializing or migrating business tables."""
    db = sqlite3.connect(db_path.as_uri() + "?mode=ro", uri=True, timeout=10)
    db.row_factory = sqlite3.Row
    try:
        db.execute("BEGIN")
        tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        columns = {r[1] for r in db.execute("PRAGMA table_info(rfq_sessions)")}
        if not {"session_id", "session_json", "deleted_at", "exercise_sequence", "saved_at"}.issubset(columns):
            return []
        result = []
        if 'active_revision_id' in columns:
            for row in db.execute('SELECT * FROM rfq_sessions ORDER BY exercise_date,exercise_sequence,session_id'):
                revision = db.execute('SELECT snapshot_json FROM rfq_revisions WHERE revision_id=?', (row['active_revision_id'],)).fetchone()
                # Deleted candidates remain visible as identity collisions without an active snapshot.
                snapshot = json.loads(revision[0])['business'] if revision else {'date':row['exercise_date'],'insights':[]}
                result.append({'session_id':row['session_id'],'date':row['exercise_date'],'exercise_sequence':row['exercise_sequence'],
                               'deleted':row['deleted_at'] is not None,'snapshot':snapshot,
                               'active_revision_id':row['active_revision_id'],'row_version':row['row_version'],
                               'target_token':token([row['active_revision_id'],row['row_version'],row['deleted_at']])})
            return result
        for row in db.execute("SELECT * FROM rfq_sessions ORDER BY exercise_date,exercise_sequence,session_id"):
            responses = {r["cp_code"]: json.loads(r["response_json"]) for r in db.execute("SELECT cp_code,response_json FROM cp_responses WHERE session_id=?", (row["session_id"],))} if "cp_responses" in tables else {}
            raw_ratings = [dict(r) for r in db.execute("SELECT * FROM fo_insight_ratings WHERE session_id=? ORDER BY cp_code", (row["session_id"],))] if "fo_insight_ratings" in tables else []
            insights = [{"cp": r["cp_code"], "score": r["score"], "rationale": r.get("rationale") or "",
                         "source_kind": r.get("source_type") or "manual", "source_session_id": r.get("source_session_id"), "source_revision_id": None} for r in raw_ratings]
            session = json.loads(row["session_json"])
            session["exercise_sequence"] = row["exercise_sequence"]
            snapshot = legacy_snapshot(session, responses, insights)
            entry = {"session_id": row["session_id"], "date": session["date"], "exercise_sequence": row["exercise_sequence"],
                     "deleted": row["deleted_at"] is not None, "snapshot": snapshot,
                     "target_token": token({"session": dict(row), "responses": responses, "insights": raw_ratings})}
            result.append(entry)
        return result
    except (ValueError, TypeError, KeyError, sqlite3.DatabaseError) as exc:
        raise ImportFailure("CATALOGUE_INVALID", "Existing RFQ data could not be compared safely. No business data was changed.", 409) from exc
    finally:
        db.close()


def inherited_insights(catalogue, day):
    scores, dependencies = {}, {}
    for entry in reversed(catalogue):
        if entry["deleted"] or entry["date"] > day: continue
        if not isinstance(entry['snapshot'].get('insights'), list): continue
        for rating in entry["snapshot"]["insights"]:
            cp = rating["cp"]
            if cp in scores: continue
            scores[cp] = {**rating, "source_kind": "inherited", "source_session_id": entry["session_id"], "source_revision_id": entry.get('active_revision_id')}
            dependencies[entry["session_id"]] = entry["target_token"]
    return list(scores.values()), dependencies


def evaluate_review(preview, catalogue, decisions=None, excluded_sheets=None):
    if preview.get('mode') == 'manual_log':
        from .manual_review import evaluate_manual_review
        return evaluate_manual_review(preview, catalogue, decisions, excluded_sheets)
    decision_map = {d["candidate_id"]: d for d in decisions or []}
    by_id = {entry["session_id"]: entry for entry in catalogue}
    targets_used = {}
    problems = []
    dependencies = {}
    counts = {"create": 0, "revision": 0, "no_change": 0, "skip": 0, "undecided": 0}
    for candidate in preview["candidates"]:
        cid = candidate["candidate_id"]
        day = candidate["snapshot"]["date"]
        options = [entry for entry in catalogue if entry["date"] == day and 'session' not in entry['snapshot']]
        candidate["target_options"] = [{k: entry[k] for k in ("session_id", "date", "exercise_sequence", "deleted", "target_token")} for entry in options]
        for option, entry in zip(candidate['target_options'],options):
            option.update(active_revision_id=entry.get('active_revision_id'),row_version=entry.get('row_version'))
        decision = decision_map.get(cid)
        candidate["decision"] = decision
        candidate["effective_action"] = decision["action"] if decision else "undecided"
        candidate["diff"] = []
        candidate["review_errors"] = []
        candidate["acknowledgements_required"] = [f["id"] for f in candidate["findings"] if f["requires_acknowledgement"]]
        candidate["insight_dependencies"] = {}
        snapshot = deepcopy(candidate["snapshot"])
        if not decision:
            counts["undecided"] += 1
            candidate["review_errors"].append("Choose an action for this RFQ candidate.")
        elif decision["action"] == "skip":
            counts["skip"] += 1
        else:
            if candidate["status"] == "blocked":
                candidate["review_errors"].append("Correct blocking findings or skip this candidate.")
            ack = set(decision.get("acknowledged_findings", []))
            if not set(candidate["acknowledgements_required"]).issubset(ack):
                candidate["review_errors"].append("Acknowledge each review finding before confirmation.")
            target = by_id.get(decision.get("target_session_id"))
            if decision["action"] == "create":
                counts["create"] += 1
                if options and not decision.get("distinct_exercise"):
                    candidate["review_errors"].append("RFQs already exist on this date. Explicitly declare this a distinct exercise or link an existing RFQ.")
                if options and not decision.get("reason", "").strip():
                    candidate["review_errors"].append("Explain why this is a distinct exercise.")
                scores, deps = inherited_insights(catalogue, day or "")
                snapshot["insights"] = scores
                candidate["insight_policy"] = "latest_prior_snapshot" if scores else "no_prior_scores"
                candidate["insight_dependencies"] = deps
                dependencies.update(deps)
            elif not target or target["deleted"] or 'session' in target['snapshot']:
                counts[decision["action"]] += 1
                candidate["review_errors"].append("Select an existing active RFQ; deleted RFQs are not automatically restored.")
            else:
                targets_used.setdefault(target["session_id"], []).append(candidate)
                dependencies[target["session_id"]] = target["target_token"]
                if target["target_token"] != decision.get("expected_target_token"):
                    candidate["review_errors"].append("The target RFQ changed. Refresh matches and review again.")
                if 'active_revision_id' in target and (target['active_revision_id'] != decision.get('expected_revision_id') or target['row_version'] != decision.get('expected_row_version')):
                    candidate['review_errors'].append('The target revision or row version changed. Refresh matches and review again.')
                if target["date"] != day:
                    candidate["review_errors"].append("An existing RFQ cannot be moved to another date.")
                if target["snapshot"]["context"] != snapshot["context"]:
                    candidate["review_errors"].append("The instrument context differs; select a compatible target or declare a distinct RFQ.")
                snapshot["insights"] = deepcopy(target["snapshot"]["insights"])
                candidate["insight_policy"] = "carry_forward_target_snapshot"
                try:
                    if preview.get('mode') == 'atm_sheet':
                        from .atm_review import merge_missing
                        snapshot, _ = merge_missing(target['snapshot'], snapshot)
                    differences = field_diff(target["snapshot"], snapshot)
                    candidate["diff"] = differences
                    action = "no_change" if not differences else decision["action"]
                    if differences and action == "no_change":
                        candidate["review_errors"].append("Incoming data differs from the active RFQ; choose Create revision or Skip.")
                    if differences and not decision.get("reason", "").strip():
                        candidate["review_errors"].append("A reason is required for a proposed revision.")
                    if any(d["change"] == "removed" or (d["existing"] is not None and d["incoming"] is None) for d in differences) and not decision.get("acknowledge_removals"):
                        candidate["review_errors"].append("Acknowledge the removed values shown in the comparison.")
                    candidate["effective_action"] = action
                    counts[action] += 1
                except ImportFailure:
                    counts[decision["action"]] += 1
                    candidate["review_errors"].append("Invalid values or duplicate keys prevent a safe comparison.")
        candidate["proposed_snapshot"] = snapshot
        try: candidate["content_hash"] = content_hash(snapshot)
        except ImportFailure:
            candidate["content_hash"] = None
            if not decision or decision["action"] != "skip":
                candidate["review_errors"].append("Invalid values or duplicate keys prevent a safe content fingerprint.")
        candidate.setdefault("effective_action", decision["action"] if decision else "undecided")
    for session_id, candidates in targets_used.items():
        if len(candidates) > 1:
            for candidate in candidates:
                candidate["review_errors"].append(f"Multiple incoming candidates target {session_id}. Select one and skip the others.")
    excluded = set(excluded_sheets or [])
    for sheet in preview["sheets"]:
        if sheet["type"] == "unknown" and sheet["sheet_name"] not in excluded:
            problems.append(f"Explicitly exclude unsupported worksheet: {sheet['sheet_name']}.")
    # Identical incoming creates also require a distinct-exercise declaration.
    created = {}
    for candidate in preview["candidates"]:
        if candidate.get("decision") and candidate["decision"]["action"] == "create":
            if candidate["content_hash"]: created.setdefault(candidate["content_hash"], []).append(candidate)
    for candidates in created.values():
        if len(candidates) > 1:
            for candidate in candidates:
                decision = candidate["decision"]
                if not decision.get("distinct_exercise") or not decision.get("reason", "").strip():
                    candidate["review_errors"].append("Identical candidates need explicit distinct-exercise reasons or must be skipped.")
    preview.update(decisions=decisions or [], excluded_sheets=list(excluded_sheets or []),
                   review_errors=problems, decision_counts=counts, dependency_versions=dependencies,
                   catalogue_token=token([(e["session_id"], e["target_token"]) for e in catalogue]),
                   ready_for_import=bool(preview["candidates"] or excluded) and not problems and all(not c["review_errors"] for c in preview["candidates"]),
                   can_commit=False)
    if preview.get('mode') == 'atm_sheet':
        from .atm_review import automatic_atm_plan
        preview['automatic_summary'] = automatic_atm_plan(preview, catalogue)['summary']
    return preview


def validate_corrections(corrections, preview):
    if not isinstance(corrections, list) or len(corrections) > 2000:
        raise ImportFailure("INVALID_CORRECTION", "Corrections must be a list of at most 2000 cell changes.", 400)
    allowed = {c["sheet_name"] for c in preview["candidates"]}
    exposed_cells = {}
    for candidate in preview["candidates"]:
        exposed_cells.setdefault(candidate["sheet_name"], set()).update(candidate["provenance"])
    clean, seen = [], set()
    for item in corrections:
        if not isinstance(item, dict): raise ImportFailure("INVALID_CORRECTION", "Each correction must be an object.", 400)
        sheet, cell, value, reason = item.get("sheet_name"), item.get("cell"), item.get("value"), item.get("reason")
        if not isinstance(sheet, str) or sheet not in allowed or not isinstance(cell, str):
            raise ImportFailure("INVALID_CORRECTION", "Choose a cell in a supported RFQ worksheet.", 400)
        if cell != "@rfq_date" and (not re.fullmatch(r"(?:C|E|H|I|J|K|L|M|N|O|P|Q|R)[1-9]\d{0,6}", cell)
                                    or int(re.search(r"\d+$", cell).group()) > 1048576):
            raise ImportFailure("INVALID_CORRECTION", "Only supported business input cells can be corrected.", 400)
        if cell != "@rfq_date" and cell not in exposed_cells[sheet]:
            raise ImportFailure("INVALID_CORRECTION", "Choose a source cell exposed in the extraction evidence.", 400)
        if value is not None and not isinstance(value, str):
            raise ImportFailure("INVALID_CORRECTION", "Enter a literal text value or null; decimals must be text to preserve precision.", 400)
        if value is not None and len(value) > 2000 or not isinstance(reason, str) or not reason.strip() or len(reason) > 2000:
            raise ImportFailure("INVALID_CORRECTION", "Each correction needs a short reason and bounded literal value.", 400)
        if cell == "@rfq_date":
            try:
                if re.fullmatch(r"\d{2}/\d{2}/\d{4}", value or ""):
                    day, month, year = map(int, value.split("/"))
                    value = date(year, month, day).isoformat()
                if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", value or ""): raise ValueError()
                date.fromisoformat(value)
            except ValueError as exc:
                raise ImportFailure("INVALID_CORRECTION", "Enter a valid RFQ date as DD/MM/YYYY (for example 06/09/2026 for 6 September 2026). ISO YYYY-MM-DD is also accepted.", 400) from exc
        key = (sheet, cell)
        if key in seen: raise ImportFailure("INVALID_CORRECTION", "A cell may have only one saved correction.", 400)
        seen.add(key)
        clean.append({"sheet_name": sheet, "cell": cell, "value": value, "reason": reason.strip()})
    return clean


def validate_decisions(decisions, preview):
    if not isinstance(decisions, list): raise ImportFailure("INVALID_DECISION", "Decisions must be a list.", 400)
    allowed = {c["candidate_id"] for c in preview["candidates"]}
    seen, result = set(), []
    for item in decisions:
        if not isinstance(item, dict) or not isinstance(item.get("candidate_id"), str) or item.get("candidate_id") not in allowed or item.get("action") not in ("create", "revision", "no_change", "skip"):
            raise ImportFailure("INVALID_DECISION", "Choose a supported action for a known candidate.", 400)
        if item["candidate_id"] in seen: raise ImportFailure("INVALID_DECISION", "Each candidate may have only one decision.", 400)
        seen.add(item["candidate_id"])
        for name in ("target_session_id", "expected_target_token", "reason"):
            if item.get(name) is not None and (not isinstance(item[name], str) or len(item[name]) > 2000):
                raise ImportFailure("INVALID_DECISION", f"{name} must be bounded text.", 400)
        if "reason" in item and item["reason"] is None:
            raise ImportFailure("INVALID_DECISION", "reason must be text.", 400)
        acks = item.get("acknowledged_findings", [])
        if not isinstance(acks, list) or any(not isinstance(v, str) for v in acks):
            raise ImportFailure("INVALID_DECISION", "Acknowledgements must be finding IDs.", 400)
        for name in ("distinct_exercise", "acknowledge_removals"):
            if name in item and not isinstance(item[name], bool):
                raise ImportFailure("INVALID_DECISION", f"{name} must be a boolean.", 400)
        if 'expected_row_version' in item and item['expected_row_version'] is not None and type(item['expected_row_version']) is not int:
            raise ImportFailure('INVALID_DECISION','expected_row_version must be an integer.',400)
        if 'expected_revision_id' in item and item['expected_revision_id'] is not None and not isinstance(item['expected_revision_id'],str):
            raise ImportFailure('INVALID_DECISION','expected_revision_id must be text.',400)
        result.append({k: item[k] for k in ("candidate_id", "action", "target_session_id", "expected_target_token", "expected_revision_id", "expected_row_version", "reason", "acknowledged_findings", "distinct_exercise", "acknowledge_removals") if k in item})
    return result
