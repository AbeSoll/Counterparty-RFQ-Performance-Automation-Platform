"""Phase 5 dependency-aware rollback and batch history."""
import json
import re
from datetime import datetime, timezone

from revision_store import encode, utcnow
from .models import ImportFailure
from .review import token
from .storage import now


def list_batches(service, limit=50):
    """List past import batches ordered by committed_at descending."""
    with service.store.connection() as db:
        rows = db.execute(
            """
            SELECT b.batch_id, b.preview_id, b.source_id, b.idempotency_key, b.request_hash,
                   b.state, b.result_json, b.committed_at,
                   s.original_filename, s.sha256 AS source_sha256
            FROM import_batches b
            LEFT JOIN workbook_sources s ON b.source_id = s.source_id
            ORDER BY b.committed_at DESC
            LIMIT ?
            """,
            (limit,),
        ).fetchall()

        batches = []
        for r in rows:
            result = json.loads(r["result_json"])
            batches.append({
                "batch_id": r["batch_id"],
                "preview_id": r["preview_id"],
                "source_id": r["source_id"],
                "original_filename": r["original_filename"] or "Unknown",
                "source_sha256": r["source_sha256"] or "",
                "state": r["state"],
                "committed_at": r["committed_at"],
                "counts": result.get("counts", {}),
                "database_status": result.get("database_status", "committed"),
                "output_status": result.get("output_status", "not_requested"),
                "outputs": result.get("outputs", []),
                "rollback_info": result.get("rollback"),
            })
        return {"batches": batches}


def get_batch_detail(service, batch_id):
    """Detailed view of an import batch including items and current live session state."""
    with service.store.connection() as db:
        b_row = db.execute(
            """
            SELECT b.*, s.original_filename, s.sha256 AS source_sha256
            FROM import_batches b
            LEFT JOIN workbook_sources s ON b.source_id = s.source_id
            WHERE b.batch_id=?
            """,
            (batch_id,),
        ).fetchone()
        if not b_row:
            raise ImportFailure("BATCH_NOT_FOUND", "Import batch not found.", 404)

        result = json.loads(b_row["result_json"])
        item_rows = db.execute(
            "SELECT * FROM import_batch_items WHERE batch_id=?",
            (batch_id,),
        ).fetchall()

        items = []
        for item in item_rows:
            sid = item["session_id"]
            live = db.execute("SELECT * FROM rfq_sessions WHERE session_id=?", (sid,)).fetchone() if sid else None
            items.append({
                "candidate_id": item["candidate_id"],
                "action": item["action"],
                "session_id": sid,
                "prior_revision_id": item["prior_revision_id"],
                "new_revision_id": item["new_revision_id"],
                "before_row_version": item["before_row_version"],
                "after_row_version": item["after_row_version"],
                "reason": item["reason"],
                "live_active_revision_id": live["active_revision_id"] if live else None,
                "live_row_version": live["row_version"] if live else None,
                "is_active_match": bool(live and live["active_revision_id"] == item["new_revision_id"]),
                "is_deleted": bool(live and live["deleted_at"] is not None),
            })

        # Manifests generated from this batch
        manifest_rows = db.execute(
            "SELECT * FROM report_manifests WHERE scope_json LIKE ? ORDER BY created_at DESC",
            (f'%"{batch_id}"%',),
        ).fetchall()
        reports = [
            {
                "report_id": m["report_id"],
                "output_status": m["output_status"],
                "output_path": m["output_path"],
                "output_hash": m["output_hash"],
                "created_at": m["created_at"],
            }
            for m in manifest_rows
        ]

        return {
            "batch_id": b_row["batch_id"],
            "preview_id": b_row["preview_id"],
            "source_id": b_row["source_id"],
            "original_filename": b_row["original_filename"] or "Unknown",
            "source_sha256": b_row["source_sha256"] or "",
            "state": b_row["state"],
            "committed_at": b_row["committed_at"],
            "counts": result.get("counts", {}),
            "database_status": result.get("database_status", "committed"),
            "output_status": result.get("output_status", "not_requested"),
            "outputs": result.get("outputs", []),
            "output_error": result.get("output_error"),
            "items": items,
            "reports": reports,
            "rollback_info": result.get("rollback"),
        }


def preview_rollback(service, batch_id):
    """Examines whether an import batch can be safely rolled back or is blocked by later work."""
    with service.store.connection() as db:
        b_row = db.execute("SELECT * FROM import_batches WHERE batch_id=?", (batch_id,)).fetchone()
        if not b_row:
            raise ImportFailure("BATCH_NOT_FOUND", "Import batch not found.", 404)

        if b_row["state"] == "rolled_back":
            return {
                "batch_id": batch_id,
                "state": "rolled_back",
                "can_rollback": False,
                "already_rolled_back": True,
                "rollback_info": json.loads(b_row["result_json"]).get("rollback"),
                "blocking_reasons": ["This import batch has already been rolled back."],
                "effects": [],
                "affected_reports": [],
                "rollback_token": token([batch_id, "already_rolled_back"]),
            }

        item_rows = db.execute("SELECT * FROM import_batch_items WHERE batch_id=?", (batch_id,)).fetchall()
        blocking_reasons = []
        effects = []
        new_rev_ids = set()

        for item in item_rows:
            action = item["action"]
            sid = item["session_id"]
            new_rev = item["new_revision_id"]
            prior_rev = item["prior_revision_id"]
            if new_rev:
                new_rev_ids.add(new_rev)

            if action in ("no_change", "skip"):
                effects.append({
                    "session_id": sid,
                    "action": "none",
                    "status": "safe",
                    "details": f"{action.replace('_', ' ').title()} candidate; no database change to revert.",
                })
                continue

            # For create and revision:
            live = db.execute("SELECT * FROM rfq_sessions WHERE session_id=?", (sid,)).fetchone()
            if not live:
                blocking_reasons.append(f"RFQ session {sid} does not exist.")
                effects.append({
                    "session_id": sid,
                    "action": "missing",
                    "status": "blocked",
                    "reason": "Session record missing in database.",
                })
                continue

            live_active = live["active_revision_id"]
            live_row_ver = live["row_version"]

            # Require the original post-import state, even if a later rollback
            # returned the active pointer to the same revision (the ABA case).
            expected_row_ver = item["after_row_version"]
            if live["deleted_at"] is not None or live_active is None:
                reason = "Session was deleted or deactivated after this import."
            elif live_active != new_rev:
                reason = "Active revision changed due to subsequent edits."
            elif live_row_ver != expected_row_ver:
                reason = "Session row version changed after this import, even though the imported revision is active again."
            else:
                reason = None
            if reason:
                blocking_reasons.append(f"RFQ session {sid} was modified after this import. {reason} (current row version {live_row_ver}; expected {expected_row_ver}).")
                effects.append({
                    "session_id": sid,
                    "action": "diverged",
                    "status": "blocked",
                    "current_revision_id": live_active,
                    "expected_revision_id": new_rev,
                    "current_row_version": live_row_ver,
                    "expected_row_version": expected_row_ver,
                    "reason": reason,
                })
                continue

            # 2. Check if another active RFQ inherited Market Insight from this imported revision
            dep_rows = db.execute(
                """
                SELECT DISTINCT s.session_id
                FROM revision_insights ri
                JOIN rfq_sessions s ON s.active_revision_id = ri.revision_id
                WHERE (ri.source_session_id=? OR ri.source_revision_id=?)
                  AND s.session_id != ?
                  AND s.deleted_at IS NULL
                """,
                (sid, new_rev, sid),
            ).fetchall()

            if dep_rows:
                dep_sids = ", ".join(r[0] for r in dep_rows)
                blocking_reasons.append(
                    f"Active RFQ session(s) [{dep_sids}] depend on Market Insight scores inherited from this imported revision."
                )
                effects.append({
                    "session_id": sid,
                    "action": "has_dependents",
                    "status": "blocked",
                    "current_revision_id": live_active,
                    "current_row_version": live_row_ver,
                    "dependent_sessions": [r[0] for r in dep_rows],
                    "reason": f"Dependent active sessions: {dep_sids}",
                })
                continue

            # Safe to rollback
            if action == "create":
                effects.append({
                    "session_id": sid,
                    "action": "deactivate",
                    "status": "safe",
                    "current_revision_id": live_active,
                    "target_revision_id": None,
                    "current_row_version": live_row_ver,
                    "next_row_version": live_row_ver + 1,
                    "details": "Session will be deactivated (tombstoned).",
                })
            elif action == "revision":
                effects.append({
                    "session_id": sid,
                    "action": "restore_prior",
                    "status": "safe",
                    "current_revision_id": live_active,
                    "target_revision_id": prior_rev,
                    "current_row_version": live_row_ver,
                    "next_row_version": live_row_ver + 1,
                    "details": f"Active revision will be restored to prior revision {prior_rev[:8]}….",
                })

        # Check affected report manifests
        manifests = db.execute("SELECT * FROM report_manifests ORDER BY created_at DESC").fetchall()
        affected_reports = []
        for m in manifests:
            selection = json.loads(m["revision_selection_json"])
            if any(rev in selection.values() for rev in new_rev_ids):
                affected_reports.append({
                    "report_id": m["report_id"],
                    "output_path": m["output_path"],
                    "output_status": m["output_status"],
                    "created_at": m["created_at"],
                })

        can_rollback = len(blocking_reasons) == 0
        rollback_token = token([
            batch_id,
            b_row["state"],
            [(e.get("session_id"), e.get("current_row_version"), e.get("current_revision_id")) for e in effects],
            can_rollback,
        ])

        return {
            "batch_id": batch_id,
            "state": b_row["state"],
            "can_rollback": can_rollback,
            "already_rolled_back": False,
            "blocking_reasons": blocking_reasons,
            "effects": effects,
            "affected_reports": affected_reports,
            "rollback_token": rollback_token,
        }


def execute_rollback(service, batch_id, rollback_token, reason, idempotency_key):
    """Executes atomic, all-or-nothing compensating rollback of an import batch."""
    if not isinstance(idempotency_key, str) or not re.fullmatch(r"[A-Za-z0-9_-]{8,128}", idempotency_key):
        raise ImportFailure("INVALID_REQUEST", "Send an Idempotency-Key of 8–128 letters, digits, underscores or hyphens.", 400)
    if not isinstance(reason, str) or not reason.strip() or len(reason.strip()) < 3:
        raise ImportFailure("INVALID_REQUEST", "A rollback reason of at least 3 characters is required.", 400)
    if not isinstance(rollback_token, str) or not rollback_token.strip():
        raise ImportFailure("INVALID_REQUEST", "A valid rollback_token is required.", 400)

    request_hash = token([batch_id, rollback_token, reason.strip()])

    with service.store.connection() as db:
        # Check idempotency first
        prev_audit = db.execute(
            "SELECT payload_json FROM audit_events WHERE event_type='workbook_batch_rolled_back' AND entity_id=?",
            (batch_id,),
        ).fetchone()
        if prev_audit:
            audit_data = json.loads(prev_audit[0])
            if audit_data.get("idempotency_key") == idempotency_key:
                if audit_data.get("request_hash") != request_hash:
                    raise ImportFailure("IDEMPOTENCY_CONFLICT", "The idempotency key identifies a different rollback request.", 409)
                return {**audit_data["result"], "replayed": True}
            raise ImportFailure("BATCH_ALREADY_ROLLED_BACK", "This batch has already been rolled back.", 409)

    try:
        with service.store.connection() as db:
            db.execute("BEGIN IMMEDIATE")

            # Re-check idempotency under lock
            prev_audit = db.execute(
                "SELECT payload_json FROM audit_events WHERE event_type='workbook_batch_rolled_back' AND entity_id=?",
                (batch_id,),
            ).fetchone()
            if prev_audit:
                audit_data = json.loads(prev_audit[0])
                if audit_data.get("idempotency_key") == idempotency_key:
                    if audit_data.get("request_hash") != request_hash:
                        raise ImportFailure("IDEMPOTENCY_CONFLICT", "The idempotency key identifies a different rollback request.", 409)
                    return {**audit_data["result"], "replayed": True}
                raise ImportFailure("BATCH_ALREADY_ROLLED_BACK", "This batch has already been rolled back.", 409)

            preview = preview_rollback(service, batch_id)
            if preview.get("already_rolled_back"):
                raise ImportFailure("BATCH_ALREADY_ROLLED_BACK", "This batch has already been rolled back.", 409)
            if preview["rollback_token"] != rollback_token:
                raise ImportFailure("ROLLBACK_TOKEN_STALE", "Database state changed since the rollback preview was generated. Refresh preview.", 409)
            if not preview["can_rollback"]:
                raise ImportFailure("ROLLBACK_BLOCKED", f"Rollback blocked: {'; '.join(preview['blocking_reasons'])}", 409)

            now_iso = utcnow()
            rollback_items = []

            for effect in preview["effects"]:
                sid = effect.get("session_id")
                action = effect["action"]
                if action == "deactivate":
                    db.execute(
                        "UPDATE rfq_sessions SET active_revision_id=NULL, deleted_at=?, row_version=row_version+1 WHERE session_id=?",
                        (now_iso, sid),
                    )
                    after_ver = db.execute("SELECT row_version FROM rfq_sessions WHERE session_id=?", (sid,)).fetchone()[0]
                    rollback_items.append({
                        "session_id": sid,
                        "action": "deactivated",
                        "prior_active_revision_id": effect["current_revision_id"],
                        "new_active_revision_id": None,
                        "before_row_version": effect["current_row_version"],
                        "after_row_version": after_ver,
                    })
                    db.execute(
                        "INSERT INTO audit_events(event_type,entity_type,entity_id,payload_json,created_at) VALUES(?,?,?,?,?)",
                        ("session_deactivated_by_rollback", "rfq_session", sid, encode({"batch_id": batch_id, "reason": reason.strip()}), now_iso),
                    )
                elif action == "restore_prior":
                    target_rev = effect["target_revision_id"]
                    db.execute(
                        "UPDATE rfq_sessions SET active_revision_id=?, row_version=row_version+1 WHERE session_id=?",
                        (target_rev, sid),
                    )
                    after_ver = db.execute("SELECT row_version FROM rfq_sessions WHERE session_id=?", (sid,)).fetchone()[0]
                    rollback_items.append({
                        "session_id": sid,
                        "action": "restored_prior",
                        "prior_active_revision_id": effect["current_revision_id"],
                        "new_active_revision_id": target_rev,
                        "before_row_version": effect["current_row_version"],
                        "after_row_version": after_ver,
                    })
                    db.execute(
                        "INSERT INTO audit_events(event_type,entity_type,entity_id,payload_json,created_at) VALUES(?,?,?,?,?)",
                        ("session_revision_rolled_back", "rfq_session", sid, encode({
                            "batch_id": batch_id,
                            "restored_revision_id": target_rev,
                            "reversed_revision_id": effect["current_revision_id"],
                            "reason": reason.strip(),
                        }), now_iso),
                    )

            # Mark affected reports
            for rep in preview["affected_reports"]:
                db.execute(
                    "UPDATE report_manifests SET output_status='stale_due_to_rollback' WHERE report_id=?",
                    (rep["report_id"],),
                )

            # Update import_batches record
            b_row = db.execute("SELECT result_json FROM import_batches WHERE batch_id=?", (batch_id,)).fetchone()
            batch_result = json.loads(b_row[0])
            rollback_meta = {
                "rolled_back_at": now_iso,
                "reason": reason.strip(),
                "idempotency_key": idempotency_key,
                "items": rollback_items,
                "affected_reports": [r["report_id"] for r in preview["affected_reports"]],
            }
            batch_result["state"] = "rolled_back"
            batch_result["rollback"] = rollback_meta
            db.execute(
                "UPDATE import_batches SET state='rolled_back', result_json=? WHERE batch_id=?",
                (encode(batch_result), batch_id),
            )

            result = {
                "batch_id": batch_id,
                "state": "rolled_back",
                "rolled_back_at": now_iso,
                "reason": reason.strip(),
                "items": rollback_items,
                "affected_reports": preview["affected_reports"],
                "replayed": False,
            }

            db.execute(
                "INSERT INTO audit_events(event_type,entity_type,entity_id,payload_json,created_at) VALUES(?,?,?,?,?)",
                ("workbook_batch_rolled_back", "import_batch", batch_id, encode({
                    "idempotency_key": idempotency_key,
                    "request_hash": request_hash,
                    "result": result,
                }), now_iso),
            )

            return result

    except Exception as exc:
        with service.store.connection() as db:
            service.store.audit(db, "workbook_batch_rollback_failed", batch_id, {"code": getattr(exc, "code", "ROLLBACK_FAILED")}, "import_batch")
        raise
