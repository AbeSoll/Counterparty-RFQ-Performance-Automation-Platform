"""Additive staging schema and immutable local file storage; no RFQ writes."""
from __future__ import annotations

import hashlib
import json
import os
import re
import sqlite3
import threading
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

from .extractor import validate_package
from .models import ImportFailure, Limits


def now():
    return datetime.now(timezone.utc).isoformat()


def encode(value):
    return json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(",", ":"))


class SourceStore:
    def __init__(self, db_path, root, limits=Limits()):
        self.db_path, self.root, self.limits = Path(db_path), Path(root), limits
        self.lock = threading.RLock()
        self.root.mkdir(parents=True, exist_ok=True)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        with self.connection() as db:
            # Refuse newer staging versions before issuing any DDL.
            if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='workbook_import_metadata'").fetchone():
                version = db.execute("SELECT value FROM workbook_import_metadata WHERE key='schema_version'").fetchone()
                if version and version[0] != '1':
                    raise ImportFailure("SCHEMA_VERSION", "This application cannot open the staging schema version.", 409)
            db.executescript("""
                CREATE TABLE IF NOT EXISTS workbook_import_metadata (
                    key TEXT PRIMARY KEY, value TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS workbook_sources (
                    source_id TEXT PRIMARY KEY,
                    sha256 TEXT,
                    size_bytes INTEGER NOT NULL DEFAULT 0 CHECK(size_bytes >= 0),
                    storage_key TEXT UNIQUE NOT NULL,
                    original_filename TEXT NOT NULL,
                    actor_kind TEXT NOT NULL CHECK(actor_kind IN ('local_operator','authenticated')),
                    actor_id TEXT,
                    created_at TEXT NOT NULL,
                    state TEXT NOT NULL CHECK(state IN ('receiving','ready','failed','archived')),
                    parent_source_id TEXT REFERENCES workbook_sources(source_id),
                    error_json TEXT,
                    UNIQUE(sha256,size_bytes),
                    CHECK(state != 'ready' OR sha256 IS NOT NULL)
                );
                CREATE TABLE IF NOT EXISTS import_previews (
                    preview_id TEXT PRIMARY KEY,
                    source_id TEXT NOT NULL REFERENCES workbook_sources(source_id),
                    version INTEGER NOT NULL CHECK(version > 0),
                    adapter_version TEXT NOT NULL,
                    contract_version TEXT NOT NULL,
                    state TEXT NOT NULL CHECK(state IN ('review','ready','committed','expired')),
                    payload_json TEXT NOT NULL,
                    decisions_json TEXT NOT NULL DEFAULT '[]',
                    dependency_versions_json TEXT NOT NULL DEFAULT '{}',
                    created_at TEXT NOT NULL,
                    expires_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS audit_events (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    event_type TEXT NOT NULL, entity_type TEXT NOT NULL,
                    entity_id TEXT NOT NULL, payload_json TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );
            """)
            existing = db.execute("SELECT value FROM workbook_import_metadata WHERE key='schema_version'").fetchone()
            if existing and existing[0] != '1':
                raise ImportFailure("SCHEMA_VERSION", "This application cannot open the staging schema version.", 409)
            db.execute("INSERT OR IGNORE INTO workbook_import_metadata VALUES('schema_version','1')")

    @contextmanager
    def connection(self):
        db = sqlite3.connect(self.db_path, timeout=10)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        try:
            with db:
                yield db
        finally:
            db.close()

    @staticmethod
    def audit(db, event, entity, payload, entity_type="workbook_source"):
        db.execute("INSERT INTO audit_events(event_type,entity_type,entity_id,payload_json,created_at) VALUES(?,?,?,?,?)",
                   (event, entity_type, entity, encode(payload), now()))

    def path(self, key):
        if not isinstance(key, str) or not re.fullmatch(r"[a-f0-9]{32}\.(xlsx|part)", key):
            raise ImportFailure("INVALID_STORAGE_KEY", "The source storage key is invalid.", 409)
        result = (self.root / key).resolve()
        if result.parent != self.root.resolve():
            raise ImportFailure("INVALID_STORAGE_KEY", "The source storage path is invalid.", 409)
        return result

    def source(self, source_id):
        with self.connection() as db:
            row = db.execute("SELECT * FROM workbook_sources WHERE source_id=?", (source_id,)).fetchone()
        if not row:
            raise ImportFailure("SOURCE_NOT_FOUND", "The workbook source was not found.", 404)
        result = dict(row)
        error_json = result.pop("error_json")
        result["error"] = json.loads(error_json) if error_json else None
        return result

    @staticmethod
    def public(source):
        return {k: v for k, v in source.items() if k != "storage_key"}

    def list_sources(self):
        with self.connection() as db:
            rows = db.execute("SELECT source_id FROM workbook_sources ORDER BY created_at DESC LIMIT 100").fetchall()
        return [self.public(self.source(row[0])) for row in rows]

    def fail(self, source_id, code, message):
        with self.connection() as db:
            db.execute("UPDATE workbook_sources SET state='failed',error_json=? WHERE source_id=?",
                       (encode({"code": code, "message": message}), source_id))
            self.audit(db, "workbook_validation_failed", source_id, {"code": code, "message": message})

    def _restore_duplicate(self, db, source, pending, checksum, size, attempt_id):
        """Restore identical re-uploaded bytes without changing source identity."""
        if source["state"] == "archived":
            raise ImportFailure("SOURCE_UNAVAILABLE", "This workbook was archived. Ask the RFQ administrator to restore it before uploading again.", 409)
        target = self.path(source["storage_key"])
        if (self.root / source["storage_key"]).is_symlink() or target.exists() and not target.is_file():
            raise ImportFailure("SOURCE_UNAVAILABLE", "The saved workbook location is unavailable. Contact support before retrying.", 409)
        intact = target.is_file() and target.stat().st_size == size and file_hash(target) == checksum
        quarantine_key = None
        if not intact:
            # Only the exact, newly validated original may restore old evidence.
            if pending.stat().st_size != size or file_hash(pending) != checksum:
                raise ImportFailure("SOURCE_INTEGRITY", "The upload changed while it was being checked. Select the original workbook and try again.", 409)
            if target.exists():
                quarantine = self.root / "quarantine"
                if quarantine.is_symlink() or quarantine.resolve().parent != self.root.resolve():
                    raise ImportFailure("SOURCE_UNAVAILABLE", "The local workbook recovery folder is unavailable. Contact support before retrying.", 409)
                quarantine.mkdir(exist_ok=True)
                quarantine_key = uuid.uuid4().hex + ".xlsx"
                target.rename(quarantine / quarantine_key)
            pending.rename(target)
        if not intact or source["state"] != "ready":
            db.execute("UPDATE workbook_sources SET state='ready',error_json=NULL WHERE source_id=?", (source["source_id"],))
            previous_error = json.loads(source["error_json"]) if source["error_json"] else {}
            self.audit(db, "workbook_source_restored", source["source_id"], {
                "attempt_id": attempt_id, "previous_state": source["state"],
                "previous_error_code": previous_error.get("code"),
                "file_restored": not intact, "quarantine_file": quarantine_key,
            })

    def ingest(self, stream, filename):
        # Filename is display metadata only; client paths are never used for storage.
        filename = str(filename or "").replace("\\", "/").rsplit("/", 1)[-1]
        if not filename.lower().endswith(".xlsx") or len(filename) > 255:
            raise ImportFailure("UNSUPPORTED_FILE", "Choose an .xlsx workbook with a filename under 256 characters.")
        with self.lock:
            source_id = uuid.uuid4().hex
            key = source_id + ".xlsx"
            pending = self.path(source_id + ".part")
            with self.connection() as db:
                db.execute("INSERT INTO workbook_sources(source_id,storage_key,original_filename,actor_kind,created_at,state) VALUES(?,?,?,'local_operator',?,'receiving')",
                           (source_id, key, filename, now()))
                self.audit(db, "workbook_upload_started", source_id, {"filename": filename, "actor_kind": "local_operator"})
            try:
                size, digest = 0, hashlib.sha256()
                with pending.open("xb") as output:
                    while chunk := stream.read(64 * 1024):
                        size += len(chunk)
                        if size > self.limits.upload_bytes:
                            raise ImportFailure("LIMIT_EXCEEDED", "The upload exceeds the configured file size limit.", 413)
                        output.write(chunk)
                        digest.update(chunk)
                    output.flush()
                    os.fsync(output.fileno())
                validate_package(pending, self.limits)
                checksum = digest.hexdigest()
                with self.connection() as db:
                    db.execute("BEGIN IMMEDIATE")
                    existing = db.execute("SELECT * FROM workbook_sources WHERE sha256=? AND size_bytes=?", (checksum, size)).fetchone()
                    if existing:
                        self._restore_duplicate(db, existing, pending, checksum, size, source_id)
                        self.audit(db, "workbook_upload_duplicate", existing["source_id"], {"filename": filename, "attempt_id": source_id})
                        db.execute("DELETE FROM workbook_sources WHERE source_id=? AND state='receiving'", (source_id,))
                        pending.unlink(missing_ok=True)
                        source_id = existing["source_id"]
                        duplicate = True
                    else:
                        # Persist expected checksum before rename for crash recovery.
                        db.execute("UPDATE workbook_sources SET sha256=?,size_bytes=? WHERE source_id=?", (checksum, size, source_id))
                        duplicate = False
                if not duplicate:
                    # Unique generated destination; never overwrite a ready source.
                    pending.rename(self.path(key))
                    with self.connection() as db:
                        db.execute("UPDATE workbook_sources SET state='ready' WHERE source_id=?", (source_id,))
                        self.audit(db, "workbook_validated", source_id, {"sha256": checksum, "size_bytes": size})
                result = self.public(self.source(source_id))
                result.update(duplicate=duplicate, duplicate_of=source_id if duplicate else None)
                return result
            except Exception as exc:
                code = exc.code if isinstance(exc, ImportFailure) else "STORAGE_FAILED"
                self.fail(source_id, code, str(exc) if isinstance(exc, ImportFailure) else "Upload storage failed; no RFQ data was changed.")
                if pending.exists(): pending.unlink()
                if isinstance(exc, ImportFailure): raise
                raise ImportFailure("STORAGE_FAILED", "The workbook could not be stored. Check disk availability.", 500) from exc

    def ready_path(self, source_id):
        source = self.source(source_id)
        if source["state"] != "ready":
            raise ImportFailure("SOURCE_UNAVAILABLE", "This workbook source is not ready for extraction.", 409)
        path = self.path(source["storage_key"])
        if not path.exists() or path.stat().st_size != source["size_bytes"] or file_hash(path) != source["sha256"]:
            self.fail(source_id, "SOURCE_INTEGRITY", "Stored source is missing or changed.")
            raise ImportFailure("SOURCE_INTEGRITY", "Stored source is missing or changed; extraction was stopped.", 409)
        return path

    def recover(self):
        """Explicit startup reconciliation; no automatic disposal of ready evidence."""
        with self.lock:
            with self.connection() as db:
                rows = [dict(r) for r in db.execute("SELECT * FROM workbook_sources WHERE state IN ('receiving','ready')")]
            for row in rows:
                if row["state"] == "ready":
                    try: self.ready_path(row["source_id"])
                    except ImportFailure: pass
                    continue
                final = self.path(row["storage_key"])
                pending = self.path(row["source_id"] + ".part")
                candidate = final if final.exists() else pending
                try:
                    if not row["sha256"] or not candidate.exists() or candidate.stat().st_size != row["size_bytes"] or file_hash(candidate) != row["sha256"]:
                        raise ImportFailure("INTERRUPTED_UPLOAD", "Incomplete upload cannot be promoted; upload the file again.")
                    validate_package(candidate, self.limits)
                    if candidate == pending: pending.rename(final)
                    with self.connection() as db:
                        db.execute("UPDATE workbook_sources SET state='ready' WHERE source_id=?", (row["source_id"],))
                        self.audit(db, "workbook_upload_recovered", row["source_id"], {})
                except (ImportFailure, OSError):
                    self.fail(row["source_id"], "INTERRUPTED_UPLOAD", "Incomplete upload retained for inspection; no RFQ records were created.")
            # Retain orphaned temporary evidence in quarantine; never delete or promote it.
            with self.connection() as db:
                known = {r[0] for r in db.execute("SELECT source_id FROM workbook_sources")}
            for candidate in self.root.glob("*.part"):
                if candidate.stem in known or not re.fullmatch(r"[a-f0-9]{32}", candidate.stem):
                    continue
                checked = self.path(candidate.name)
                quarantine = self.root / "quarantine"
                quarantine.mkdir(exist_ok=True)
                destination = quarantine / (uuid.uuid4().hex + ".part")
                checked.rename(destination)
                with self.connection() as db:
                    self.audit(db, "workbook_orphan_quarantined", candidate.stem, {"quarantine_file": destination.name})


def file_hash(path):
    digest = hashlib.sha256()
    with open(path, "rb") as stream:
        while chunk := stream.read(64 * 1024): digest.update(chunk)
    return digest.hexdigest()
