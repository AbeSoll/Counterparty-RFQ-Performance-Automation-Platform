"""Phase 2 upload and extraction orchestration. Deliberately has no commit method."""
import json
import uuid
from datetime import datetime, timedelta, timezone

from .extractor import extract_workbook
from .models import ADAPTER_VERSION, ImportFailure, Limits
from .storage import SourceStore, encode, now
from .review import evaluate_review, load_catalogue, token, validate_corrections, validate_decisions


class WorkbookImportService:
    def __init__(self, db_path, source_root, limits=Limits()):
        self.store = SourceStore(db_path, source_root, limits)
        self.store.recover()

    def upload(self, stream, filename):
        return self.store.ingest(stream, filename)

    def manual_worksheets(self, source_id):
        from .extractor import Package
        return [sheet.get('name') for sheet in Package(self.store.ready_path(source_id), self.store.limits).sheets]

    def register_current(self, path):
        if not path.exists():
            raise ImportFailure("SOURCE_NOT_FOUND", "The configured master workbook does not exist.", 404)
        with path.open("rb") as stream:
            return self.upload(stream, path.name)

    def create_preview(self, source_id, adapter_id=None, *, sheet_name=None):
        from .manual_extract import ADAPTER_VERSION as MANUAL_ADAPTER, extract_manual_workbook
        from .operator_excel import ADAPTER_VERSION as OPERATOR_ADAPTER, extract_operator_workbook
        if adapter_id not in (None, ADAPTER_VERSION, MANUAL_ADAPTER, OPERATOR_ADAPTER):
            raise ImportFailure("UNKNOWN_ADAPTER", "Only the GCEM known-layout adapter is available.")
        path = self.store.ready_path(source_id)
        try:
            extraction = (extract_operator_workbook(path, self.store.limits, sheet_name)
                          if adapter_id == OPERATOR_ADAPTER else extract_manual_workbook(path, self.store.limits, sheet_name)
                          if adapter_id == MANUAL_ADAPTER else extract_workbook(path, self.store.limits))
        except ImportFailure as exc:
            with self.store.connection() as db:
                self.store.audit(db, "workbook_extraction_failed", source_id, {"code": exc.code})
            raise
        # Verify again after extraction so changed evidence cannot become a preview.
        self.store.ready_path(source_id)
        created = now()
        preview = {"preview_id": uuid.uuid4().hex, "source_id": source_id, "version": 1,
                   "state": "review", "created_at": created,
                   "expires_at": (datetime.fromisoformat(created) + timedelta(hours=24)).isoformat(),
                   "can_commit": False,
                   **extraction}
        preview["corrections"] = []
        if adapter_id in (MANUAL_ADAPTER, OPERATOR_ADAPTER):
            source = self.store.source(source_id)
            preview.update(source_sha256=source['sha256'], source_name=source['original_filename'], confirm_manual_terms=False)
        evaluate_review(preview, load_catalogue(self.store.db_path.resolve()))
        with self.store.connection() as db:
            db.execute("INSERT INTO import_previews(preview_id,source_id,version,adapter_version,contract_version,state,payload_json,created_at,expires_at,updated_at) VALUES(?,?,1,?,?,'review',?,?,?,?)",
                       (preview["preview_id"], source_id, preview["adapter_version"], preview["contract_version"], encode(preview), created, preview["expires_at"], created))
            self.store.audit(db, "workbook_preview_created", preview["preview_id"],
                             {"source_id": source_id, "candidate_count": len(preview["candidates"])}, "import_preview")
        return preview

    def get_preview(self, preview_id):
        with self.store.connection() as db:
            row = db.execute("SELECT * FROM import_previews WHERE preview_id=?", (preview_id,)).fetchone()
            if not row:
                raise ImportFailure("PREVIEW_NOT_FOUND", "The extraction preview was not found.", 404)
            expired = datetime.fromisoformat(row["expires_at"]) <= datetime.now(timezone.utc)
            if expired:
                if row["state"] != "expired":
                    db.execute("UPDATE import_previews SET state='expired' WHERE preview_id=?", (preview_id,))
                    self.store.audit(db, "workbook_preview_expired", preview_id, {}, "import_preview")
            else:
                preview = json.loads(row["payload_json"])
                if "catalogue_token" not in preview:
                    raise ImportFailure("REVIEW_VERSION_UNSUPPORTED", "This older preview needs re-extraction. Inspect its stored source again.", 409)
                return preview
        raise ImportFailure("PREVIEW_EXPIRED", "This preview expired. Extract the stored source again.", 410)

    def save_decisions(self, preview_id, body):
        preview = self.get_preview(preview_id)
        expected = body.get("expected_version")
        if type(expected) is not int or expected != preview["version"]:
            raise ImportFailure("PREVIEW_CONFLICT", "This preview changed. Reload it before saving.", 409)
        if preview["state"] == "committed":
            raise ImportFailure("PREVIEW_COMMITTED", "This preview has already been committed.", 409)
        refresh = body.get("refresh_matches", False)
        if not isinstance(refresh, bool):
            raise ImportFailure("INVALID_REQUEST", "refresh_matches must be a boolean.", 400)
        catalogue = load_catalogue(self.store.db_path.resolve())
        self.store.ready_path(preview["source_id"])
        if not refresh and preview["catalogue_token"] != token([(e["session_id"], e["target_token"]) for e in catalogue]):
            raise ImportFailure("TARGETS_CHANGED", "Existing RFQs changed. Refresh matches and review decisions again.", 409)
        manual = preview.get('mode') == 'manual_log'
        atm = preview.get('mode') == 'atm_sheet'
        if atm:
            if body.get('corrections') or body.get('decisions') or body.get('excluded_sheets'):
                raise ImportFailure('INVALID_REQUEST', 'Correct the ATM worksheet and upload it again. Saved prices cannot be replaced here.', 400)
            confirmation = body.get('confirm_formula_results', preview.get('confirm_formula_results', False))
            if type(confirmation) is not bool:
                raise ImportFailure('INVALID_REQUEST', 'Confirm that the Excel formula results were checked.', 400)
            preview['confirm_formula_results'] = False if refresh else confirmation
        if manual:
            if body.get('corrections'):
                raise ImportFailure('INVALID_REQUEST', 'Correct the source worksheet and upload it again.', 400)
            confirmation = body.get('confirm_manual_terms', preview.get('confirm_manual_terms', False))
            if type(confirmation) is not bool:
                raise ImportFailure('INVALID_REQUEST', 'Confirm the source prices and session-date policy explicitly.', 400)
            preview['confirm_manual_terms'] = False if refresh else confirmation
            preview['reviewed_at'] = now()
        corrections = [] if manual else validate_corrections(body.get("corrections", preview.get("corrections", [])), preview)
        changed = corrections != preview.get("corrections", [])
        if changed:
            path = self.store.ready_path(preview["source_id"])
            preview.update(extract_workbook(path, self.store.limits, corrections))
            self.store.ready_path(preview["source_id"])
        from .manual_review import automatic_manual_plan, validate_manual_decisions
        validator = validate_manual_decisions if manual else validate_decisions
        automatic = body.get('automatic', False)
        if type(automatic) is not bool or automatic and (not (manual or atm) or body.get('decisions') or refresh):
            raise ImportFailure('INVALID_REQUEST', 'Automatic import accepts only a current manual preview, without replacement decisions.', 400)
        if atm and not (automatic or refresh):
            raise ImportFailure('INVALID_REQUEST', 'Use Import new data to check and add ATM records.', 400)
        from .atm_review import automatic_atm_plan
        allow_updates = body.get('allow_updates', preview.get('allow_updates', False))
        if type(allow_updates) is not bool or allow_updates and not manual:
            raise ImportFailure('INVALID_REQUEST', 'Updating changed values is available for manual (Flexible) logs only.', 400)
        preview['allow_updates'] = allow_updates
        if automatic:
            proposed = (automatic_atm_plan(preview, catalogue) if atm
                        else automatic_manual_plan(preview, catalogue, allow_updates))['decisions']
        else:
            proposed = body.get('decisions', preview.get('decisions', []))
        decisions = [] if changed or refresh else validator(proposed, preview)
        preview['automatic'] = automatic if manual or atm else False
        excluded = body.get("excluded_sheets", preview.get("excluded_sheets", []))
        unknown = {s["sheet_name"] for s in preview["sheets"] if s["type"] == "unknown"}
        if not isinstance(excluded, list) or any(not isinstance(s, str) or s not in unknown for s in excluded):
            raise ImportFailure("INVALID_REQUEST", "Only unsupported worksheets can be explicitly excluded.", 400)
        evaluate_review(preview, catalogue, decisions, sorted(set(excluded)))
        preview['can_commit'] = preview['ready_for_import'] and all('active_revision_id' in e for e in catalogue)
        with self.store.connection() as schema_db:
            if not schema_db.execute("SELECT 1 FROM sqlite_master WHERE name='rfq_revisions'").fetchone(): preview['can_commit']=False
        updated = now()
        preview.update(corrections=corrections, version=expected + 1, updated_at=updated,
                       state="ready" if preview["ready_for_import"] else "review")
        with self.store.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            current_catalogue = load_catalogue(self.store.db_path.resolve())
            if token([(e["session_id"], e["target_token"]) for e in current_catalogue]) != preview["catalogue_token"]:
                raise ImportFailure("TARGETS_CHANGED", "Existing RFQs changed while saving. Refresh matches and review again.", 409)
            result = db.execute("UPDATE import_previews SET version=?,state=?,payload_json=?,decisions_json=?,dependency_versions_json=?,updated_at=? WHERE preview_id=? AND version=? AND state IN ('review','ready') AND expires_at>?",
                                (preview["version"], preview["state"], encode(preview), encode(decisions), encode(preview["dependency_versions"]), updated, preview_id, expected, updated))
            if result.rowcount != 1:
                raise ImportFailure("PREVIEW_CONFLICT", "This preview changed or expired. Reload it before saving.", 409)
            self.store.audit(db, "workbook_review_saved", preview_id,
                             {"version": preview["version"], "corrections": corrections, "decisions": decisions,
                              "excluded_sheets": excluded, "matches_refreshed": refresh}, "import_preview")
        return preview
