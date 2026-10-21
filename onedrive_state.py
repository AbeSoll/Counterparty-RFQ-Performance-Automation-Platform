"""Safe local SQLite snapshots for the temporary OneDrive operating mode.

The live SQLite database always remains on the operator's local disk. OneDrive
receives immutable, integrity-checked snapshots plus a small latest manifest.
This module deliberately does not implement multi-writer merge or live database
access from a synchronized folder.
"""
from __future__ import annotations

import argparse
import getpass
import hashlib
import json
import os
import shutil
import socket
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
from contextlib import closing
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from uuid import uuid4

from rfq_platform.infrastructure.schema import read_schema_version, require_supported_schema


ROOT = Path(__file__).resolve().parent
MANIFEST_SCHEMA = "rfq-onedrive-snapshot-v1"
DEFAULT_SHARED_FOLDER = Path("Counterparty RFQ Platform") / "Shared State"
ONEDRIVE_READ_ATTEMPTS = 30
ONEDRIVE_READ_DELAY_SECONDS = 1.0


class OneDriveStateError(RuntimeError):
    """Raised when a snapshot cannot be safely published or restored."""


def _configured_path(name: str) -> Path | None:
    value = os.environ.get(name, "").strip()
    if not value:
        return None
    return Path(os.path.expandvars(os.path.expanduser(value))).resolve()


def default_local_database() -> Path:
    configured = _configured_path("RFQ_DB_PATH")
    if configured is not None:
        return configured
    base = os.environ.get("LOCALAPPDATA", "").strip()
    if not base:
        raise OneDriveStateError("LOCALAPPDATA is unavailable; set RFQ_DB_PATH explicitly.")
    from runtime_paths import runtime_default
    return runtime_default('rfq_platform.db', Path(base) / "PETRONAS" / "RFQPlatform" / "rfq_platform.db").resolve()


def default_shared_directory() -> Path:
    configured = _configured_path("RFQ_ONEDRIVE_STATE_DIR")
    if configured is not None:
        return configured
    from runtime_paths import runtime_default
    config = runtime_default('config/shared-state-path.txt', ROOT / "config" / "shared-state-path.txt")
    if config.is_file():
        value = config.read_text(encoding="utf-8-sig").strip()
        if value:
            path = Path(os.path.expandvars(value))
            return (path if path.is_absolute() else ROOT / path).resolve()
    for variable in ("OneDriveCommercial", "OneDrive"):
        root = os.environ.get(variable, "").strip()
        if root:
            return (Path(root) / DEFAULT_SHARED_FOLDER).resolve()
    raise OneDriveStateError(
        "OneDrive was not detected. Set RFQ_ONEDRIVE_STATE_DIR to the approved shared folder."
    )


def writer_id() -> str:
    return os.environ.get("RFQ_ONEDRIVE_WRITER_ID", "").strip() or socket.gethostname()


def operator_name() -> str:
    """Display account name separately from the machine's writer ownership key."""
    return getpass.getuser()


def writer_handover_requested() -> bool:
    return os.environ.get("RFQ_ONEDRIVE_ALLOW_TAKEOVER", "").strip() == "1"


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _request_onedrive_hydration(path: Path) -> None:
    """Ask Windows/OneDrive to keep an online-only file available locally."""
    if os.name != "nt":
        return
    try:
        subprocess.run(
            ["attrib.exe", "+P", "-U", str(Path(path).resolve())],
            check=False,
            capture_output=True,
            text=True,
            timeout=10,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except (OSError, subprocess.SubprocessError):
        # The subsequent read retries remain authoritative. Some managed
        # Windows builds restrict attrib even though OneDrive can hydrate on
        # demand when the file is opened.
        return


def _sha256(path: Path, *, hydrate_on_failure: bool = False) -> str:
    """Hash a file, optionally hydrating OneDrive placeholders on read failure."""
    path = Path(path).resolve()
    attempts = ONEDRIVE_READ_ATTEMPTS if hydrate_on_failure else 1
    last_error: OSError | None = None
    for attempt in range(attempts):
        try:
            digest = hashlib.sha256()
            with path.open("rb") as handle:
                for chunk in iter(lambda: handle.read(1024 * 1024), b""):
                    digest.update(chunk)
            return digest.hexdigest()
        except OSError as exc:
            last_error = exc
            if hydrate_on_failure and attempt == 0:
                _request_onedrive_hydration(path)
            if attempt + 1 < attempts:
                time.sleep(ONEDRIVE_READ_DELAY_SECONDS)

    if not hydrate_on_failure:
        assert last_error is not None
        raise last_error
    raise OneDriveStateError(
        "The OneDrive snapshot is online-only or has not finished syncing, so it "
        f"cannot be read: {path.name}. In File Explorer, right-click the Shared "
        "State\\snapshots folder, select 'Always keep on this device', wait for "
        "the solid green check mark, then retry."
    ) from last_error


def _read_only_connection(path: Path, *, immutable: bool = False) -> sqlite3.Connection:
    uri_path = path.resolve().as_posix()
    immutable_option = "&immutable=1" if immutable else ""
    return sqlite3.connect(
        f"file:{uri_path}?mode=ro{immutable_option}",
        uri=True,
        timeout=30,
    )


def validate_database(path: Path, *, immutable: bool = False) -> dict[str, Any]:
    path = Path(path).resolve()
    if not path.is_file() or path.stat().st_size <= 0:
        raise OneDriveStateError(f"SQLite database is missing or empty: {path}")
    try:
        with closing(_read_only_connection(path, immutable=immutable)) as connection:
            result = connection.execute("PRAGMA quick_check").fetchone()
            if not result or result[0] != "ok":
                raise OneDriveStateError(f"SQLite integrity check failed: {result!r}")
            has_metadata = connection.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='schema_metadata'"
            ).fetchone()
            if not has_metadata:
                raise OneDriveStateError("The database is not an RFQ platform database.")
            row = connection.execute(
                "SELECT value FROM schema_metadata WHERE key='schema_version'"
            ).fetchone()
            schema_version = str(row[0]) if row else "unknown"
            try:
                if row is None:
                    raise ValueError("The RFQ database schema version is missing")
                require_supported_schema(read_schema_version(connection))
            except ValueError as exc:
                raise OneDriveStateError(str(exc)) from exc
    except sqlite3.Error as exc:
        raise OneDriveStateError(f"Cannot validate SQLite database: {exc}") from exc
    return {
        "path": str(path),
        "size_bytes": path.stat().st_size,
        "schema_version": schema_version,
        "sha256": _sha256(path),
    }


def _sqlite_backup(source: Path, destination: Path, *, max_retries: int = 5) -> None:
    source = Path(source).resolve()
    destination = Path(destination).resolve()
    if not source.is_file():
        raise OneDriveStateError(f"Source database does not exist: {source}")
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.unlink(missing_ok=True)

    last_exc = None
    for attempt in range(max_retries):
        try:
            with closing(_read_only_connection(source)) as source_db:
                with closing(sqlite3.connect(destination, timeout=30)) as destination_db:
                    # Stepwise backup copies in bounded pages and sleeps briefly between
                    # page blocks, relinquishing locks so concurrent writers can commit.
                    source_db.backup(destination_db, pages=100, sleep=0.01)
                    destination_db.commit()
            return
        except sqlite3.OperationalError as exc:
            last_exc = exc
            err_msg = str(exc).lower()
            if "locked" in err_msg or "busy" in err_msg:
                time.sleep(0.05 * (2 ** attempt))
                continue
            destination.unlink(missing_ok=True)
            raise OneDriveStateError(f"SQLite backup failed: {exc}") from exc
        except sqlite3.Error as exc:
            destination.unlink(missing_ok=True)
            raise OneDriveStateError(f"SQLite backup failed: {exc}") from exc

    destination.unlink(missing_ok=True)
    raise OneDriveStateError(f"SQLite backup failed after {max_retries} attempts: {last_exc}") from last_exc


def _unlink_sqlite_family(path: Path) -> None:
    """Remove a disposable SQLite file and any sidecars it may have created."""
    for candidate in (
        Path(path),
        Path(f"{path}-wal"),
        Path(f"{path}-shm"),
        Path(f"{path}-journal"),
    ):
        candidate.unlink(missing_ok=True)


def _checkpoint_before_replace(path: Path) -> None:
    """Fold a stopped local database's WAL into its main file before replacement."""
    try:
        with closing(sqlite3.connect(Path(path).resolve(), timeout=2)) as connection:
            result = connection.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()
            if result and int(result[0]) != 0:
                raise OneDriveStateError(
                    "The local database is busy. Stop the RFQ server before writer handover."
                )
    except sqlite3.Error as exc:
        raise OneDriveStateError(
            f"Cannot prepare the local database for writer handover: {exc}"
        ) from exc


def _atomic_copy(source: Path, destination: Path) -> None:
    destination.parent.mkdir(parents=True, exist_ok=True)
    partial = destination.with_name(f".{destination.name}.{uuid4().hex}.partial")
    try:
        with source.open("rb") as input_handle, partial.open("xb") as output_handle:
            shutil.copyfileobj(input_handle, output_handle, length=1024 * 1024)
            output_handle.flush()
            os.fsync(output_handle.fileno())
        os.replace(partial, destination)
    finally:
        partial.unlink(missing_ok=True)


def _atomic_json(payload: dict[str, Any], destination: Path) -> None:
    destination.parent.mkdir(parents=True, exist_ok=True)
    partial = destination.with_name(f".{destination.name}.{uuid4().hex}.partial")
    try:
        with partial.open("x", encoding="utf-8", newline="\n") as handle:
            json.dump(payload, handle, indent=2, ensure_ascii=False, sort_keys=True)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(partial, destination)
    finally:
        partial.unlink(missing_ok=True)


def _load_manifest(shared_dir: Path) -> dict[str, Any] | None:
    manifest_path = Path(shared_dir).resolve() / "latest.json"
    if not manifest_path.is_file():
        return None
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise OneDriveStateError(f"OneDrive latest manifest is invalid: {exc}") from exc
    if manifest.get("manifest_schema") != MANIFEST_SCHEMA:
        raise OneDriveStateError("OneDrive latest manifest has an unsupported schema.")
    snapshot_name = manifest.get("snapshot")
    checksum = manifest.get("sha256")
    if not isinstance(snapshot_name, str) or not snapshot_name:
        raise OneDriveStateError("OneDrive latest manifest has no snapshot name.")
    if not isinstance(checksum, str) or len(checksum) != 64:
        raise OneDriveStateError("OneDrive latest manifest has no valid SHA-256 checksum.")
    try:
        schema_version = int(manifest.get("database_schema_version", ""))
        if schema_version < 1:
            raise ValueError("OneDrive snapshot has an invalid database schema version")
        require_supported_schema(schema_version)
    except (ValueError, TypeError) as exc:
        raise OneDriveStateError(f"Cannot use the OneDrive snapshot: {exc}") from exc
    return manifest


def _manifest_snapshot(shared_dir: Path, manifest: dict[str, Any]) -> Path:
    shared_dir = Path(shared_dir).resolve()
    snapshots_dir = (shared_dir / "snapshots").resolve()
    candidate = (shared_dir / str(manifest["snapshot"])).resolve()
    try:
        candidate.relative_to(snapshots_dir)
    except ValueError as exc:
        raise OneDriveStateError("OneDrive manifest points outside the snapshots folder.") from exc
    if not candidate.is_file():
        raise OneDriveStateError(f"OneDrive snapshot is unavailable: {candidate.name}")
    if _sha256(candidate, hydrate_on_failure=True) != manifest["sha256"]:
        raise OneDriveStateError("OneDrive snapshot checksum does not match its manifest.")
    # Published snapshots are closed, standalone database images. Immutable
    # mode prevents SQLite from creating WAL/SHM files inside OneDrive.
    details = validate_database(candidate, immutable=True)
    if str(manifest.get("database_schema_version")) != details["schema_version"]:
        raise OneDriveStateError("OneDrive snapshot schema does not match its manifest.")
    return candidate


def bootstrap_local_database(
    local_db: Path,
    shared_dir: Path,
    *,
    fallback_db: Path | None = None,
    restore_snapshot: bool = False,
) -> dict[str, Any]:
    """Prepare local state without silently replacing an existing database."""
    local_db = Path(local_db).resolve()
    shared_dir = Path(shared_dir).resolve()
    local_db.parent.mkdir(parents=True, exist_ok=True)
    if local_db.exists():
        details = validate_database(local_db)
        manifest = _load_manifest(shared_dir)
        if (
            (writer_handover_requested() or restore_snapshot)
            and manifest is not None
            and manifest.get("writer_id")
            and (manifest["writer_id"] != writer_id() or restore_snapshot)
        ):
            source = _manifest_snapshot(shared_dir, manifest)
            partial = local_db.with_name(f".{local_db.name}.{uuid4().hex}.handover")
            backup_dir = local_db.parent / "handover-backups"
            backup_dir.mkdir(parents=True, exist_ok=True)
            timestamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
            backup = backup_dir / f"rfq-platform-before-handover-{timestamp}-{uuid4().hex[:8]}.db"
            try:
                # Preserve the complete local state, including committed WAL
                # records, before the remote writer's snapshot becomes active.
                _sqlite_backup(local_db, backup)
                backup_details = validate_database(backup, immutable=True)
                _atomic_copy(source, partial)
                validate_database(partial, immutable=True)
                _checkpoint_before_replace(local_db)
                try:
                    for suffix in ("-wal", "-shm", "-journal"):
                        Path(f"{local_db}{suffix}").unlink(missing_ok=True)
                    os.replace(partial, local_db)
                except OSError as exc:
                    raise OneDriveStateError(
                        "Cannot replace the local database during handover. "
                        "Stop every RFQ server using this local state and retry. "
                        f"The pre-handover backup was retained at {backup}."
                    ) from exc
            finally:
                _unlink_sqlite_family(partial)
            return {
                "status": "restored_onedrive_handover",
                "database": validate_database(local_db),
                "manifest": manifest,
                "replaced_local_backup": {
                    **backup_details,
                    "path": str(backup),
                },
            }
        return {"status": "existing_local", "database": details}

    manifest = _load_manifest(shared_dir)
    if manifest is not None:
        source = _manifest_snapshot(shared_dir, manifest)
        partial = local_db.with_name(f".{local_db.name}.{uuid4().hex}.restore")
        try:
            _atomic_copy(source, partial)
            validate_database(partial, immutable=True)
            os.replace(partial, local_db)
        finally:
            _unlink_sqlite_family(partial)
        return {
            "status": "restored_onedrive_snapshot",
            "database": validate_database(local_db),
            "manifest": manifest,
        }

    fallback = Path(fallback_db).resolve() if fallback_db is not None else None
    if fallback is not None and fallback.is_file():
        partial = local_db.with_name(f".{local_db.name}.{uuid4().hex}.migration")
        try:
            _sqlite_backup(fallback, partial)
            validate_database(partial, immutable=True)
            os.replace(partial, local_db)
        finally:
            _unlink_sqlite_family(partial)
        return {
            "status": "migrated_project_database",
            "database": validate_database(local_db),
            "source": str(fallback),
        }

    return {
        "status": "new_local_database",
        "database_path": str(local_db),
        "message": "No prior snapshot was found; the application will initialize a new local database.",
    }


def preflight_check(
    local_db: Path | None = None,
    shared_dir: Path | None = None,
) -> dict[str, Any]:
    """Inspect OneDrive state and identify whether this machine is writer or remote."""
    current_writer = writer_id()
    try:
        shared = (shared_dir or default_shared_directory()).resolve()
    except OneDriveStateError:
        return {
            "status": "no_onedrive",
            "writer_id": current_writer,
            "message": "OneDrive environment or shared state directory was not detected.",
        }

    manifest = _load_manifest(shared)
    if manifest is None:
        return {
            "status": "no_snapshot",
            "writer_id": current_writer,
            "shared_directory": str(shared),
            "message": "OneDrive is available, but no previous snapshot exists.",
        }

    registered_writer = manifest.get("writer_id", "")
    if registered_writer == current_writer:
        return {
            "status": "same_writer",
            "writer_id": current_writer,
            "shared_directory": str(shared),
            "manifest": manifest,
        }

    return {
        "status": "remote_writer",
        "writer_id": current_writer,
        "remote_writer_id": registered_writer,
        "created_at_utc": manifest.get("created_at_utc", ""),
        "shared_directory": str(shared),
        "manifest": manifest,
    }


def launcher_env(shared_dir: Path | None = None) -> None:
    """Output key=value pairs for Windows batch script environment consumption."""
    current_writer = writer_id()
    try:
        shared = (shared_dir or default_shared_directory()).resolve()
        print(f'SET "RFQ_ONEDRIVE_STATE_DIR={shared}"')
    except OneDriveStateError:
        print('SET "RFQ_LAUNCH_STATUS=no_onedrive"')
        print(f'SET "RFQ_CURRENT_WRITER={current_writer}"')
        return

    manifest = _load_manifest(shared)
    if manifest is None:
        print('SET "RFQ_LAUNCH_STATUS=no_snapshot"')
        print(f'SET "RFQ_CURRENT_WRITER={current_writer}"')
        return

    registered_writer = manifest.get("writer_id", "")
    created_at = manifest.get("created_at_utc", "")
    if registered_writer == current_writer:
        print('SET "RFQ_LAUNCH_STATUS=same_writer"')
        print(f'SET "RFQ_CURRENT_WRITER={current_writer}"')
        print(f'SET "RFQ_SNAPSHOT_TIME={created_at}"')
    else:
        print('SET "RFQ_LAUNCH_STATUS=remote_writer"')
        print(f'SET "RFQ_CURRENT_WRITER={current_writer}"')
        print(f'SET "RFQ_REMOTE_WRITER={registered_writer}"')
        print(f'SET "RFQ_SNAPSHOT_TIME={created_at}"')


def bootstrap_viewer_database(
    local_db: Path,
    shared_dir: Path,
    *,
    fallback_db: Path | None = None,
) -> dict[str, Any]:
    """Prepare local state as an unentangled replica of the latest OneDrive snapshot."""
    local_db = Path(local_db).resolve()
    shared_dir = Path(shared_dir).resolve()
    local_db.parent.mkdir(parents=True, exist_ok=True)

    manifest = _load_manifest(shared_dir)
    if manifest is not None:
        source = _manifest_snapshot(shared_dir, manifest)
        # If local DB already matches the snapshot checksum, keep it as is
        if local_db.is_file() and local_db.stat().st_size > 0:
            try:
                if _sha256(local_db) == manifest.get("sha256"):
                    return {
                        "status": "viewer_up_to_date",
                        "database": validate_database(local_db),
                        "manifest": manifest,
                    }
            except Exception:
                pass
        partial = local_db.with_name(f".{local_db.name}.{uuid4().hex}.viewer")
        try:
            _atomic_copy(source, partial)
            validate_database(partial, immutable=True)
            _checkpoint_before_replace(local_db)
            for suffix in ("-wal", "-shm", "-journal"):
                Path(f"{local_db}{suffix}").unlink(missing_ok=True)
            os.replace(partial, local_db)
        finally:
            _unlink_sqlite_family(partial)
        return {
            "status": "restored_viewer_snapshot",
            "database": validate_database(local_db),
            "manifest": manifest,
        }

    if local_db.exists():
        return {
            "status": "existing_local_viewer",
            "database": validate_database(local_db),
        }

    fallback = Path(fallback_db).resolve() if fallback_db is not None else None
    if fallback is not None and fallback.is_file():
        partial = local_db.with_name(f".{local_db.name}.{uuid4().hex}.viewer-migration")
        try:
            _sqlite_backup(fallback, partial)
            validate_database(partial, immutable=True)
            os.replace(partial, local_db)
        finally:
            _unlink_sqlite_family(partial)
        return {
            "status": "migrated_fallback_viewer",
            "database": validate_database(local_db),
            "source": str(fallback),
        }

    return {
        "status": "empty_viewer_database",
        "database_path": str(local_db),
        "message": "No snapshot or fallback was found; local viewer database is empty.",
    }


@dataclass

class OneDriveSnapshotPublisher:
    db_path: Path
    shared_dir: Path
    interval_seconds: int = 30

    def __post_init__(self) -> None:
        self.db_path = Path(self.db_path).resolve()
        self.shared_dir = Path(self.shared_dir).resolve()
        self.interval_seconds = max(10, int(self.interval_seconds))
        self._last_signature: tuple[Any, ...] | None = None
        self._stop_event = threading.Event()
        self._publish_lock = threading.Lock()
        self._thread: threading.Thread | None = None
        # Consume the environment authorization into this publisher instance.
        # It is cleared after one successful publish, so a long-running process
        # cannot silently take the writer role back later.
        self._allow_writer_takeover = writer_handover_requested()

    def _source_signature(self) -> tuple[Any, ...] | None:
        if not self.db_path.is_file():
            return None
        values: list[Any] = []
        for path in (
            self.db_path,
            Path(f"{self.db_path}-wal"),
            Path(f"{self.db_path}-shm"),
        ):
            if path.exists():
                stat = path.stat()
                values.extend((path.name, stat.st_size, stat.st_mtime_ns))
            else:
                values.extend((path.name, None, None))
        return tuple(values)

    def publish_if_changed(self, *, force: bool = False) -> dict[str, Any]:
        signature = self._source_signature()
        if signature is None:
            return {"status": "database_not_ready", "database_path": str(self.db_path)}
        if not force and signature == self._last_signature:
            return {"status": "unchanged"}
        with self._publish_lock:
            signature = self._source_signature()
            if signature is None:
                return {"status": "database_not_ready", "database_path": str(self.db_path)}
            if not force and signature == self._last_signature:
                return {"status": "unchanged"}
            result = self._publish_snapshot()
            self._allow_writer_takeover = False
            # Retain the pre-backup signature. A write racing with backup changes
            # the signature and therefore triggers another consistent snapshot.
            self._last_signature = signature
            return result

    def _publish_snapshot(self) -> dict[str, Any]:
        self.shared_dir.mkdir(parents=True, exist_ok=True)
        latest = _load_manifest(self.shared_dir)
        current_writer = writer_id()
        writer_changed = bool(
            latest and latest.get("writer_id") and latest["writer_id"] != current_writer
        )
        takeover_allowed = self._allow_writer_takeover
        if (
            writer_changed
            and not takeover_allowed
        ):
            raise OneDriveStateError(
                "Another designated writer published the latest snapshot "
                f"({latest['writer_id']}). Confirm handover before setting "
                "RFQ_ONEDRIVE_ALLOW_TAKEOVER=1 for one launch."
            )

        temp_dir = self.db_path.parent / "snapshot-tmp"
        temp_dir.mkdir(parents=True, exist_ok=True)
        descriptor, raw_temp = tempfile.mkstemp(prefix="rfq-snapshot-", suffix=".db", dir=temp_dir)
        os.close(descriptor)
        local_snapshot = Path(raw_temp)
        try:
            _sqlite_backup(self.db_path, local_snapshot)
            details = validate_database(local_snapshot, immutable=True)
            if latest and latest.get("sha256") == details["sha256"]:
                if writer_changed and takeover_allowed:
                    transferred = dict(latest)
                    transferred["writer_id"] = current_writer
                    transferred["writer_handover_at_utc"] = _utc_now()
                    _atomic_json(transferred, self.shared_dir / "latest.json")
                    return {
                        "status": "writer_handover_completed",
                        "sha256": details["sha256"],
                        "snapshot": latest.get("snapshot"),
                    }
                return {
                    "status": "content_unchanged",
                    "sha256": details["sha256"],
                    "snapshot": latest.get("snapshot"),
                }

            timestamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
            filename = f"rfq-platform-{timestamp}-{details['sha256'][:12]}.db"
            relative_snapshot = Path("snapshots") / filename
            destination = self.shared_dir / relative_snapshot
            _atomic_copy(local_snapshot, destination)
            if _sha256(destination) != details["sha256"]:
                raise OneDriveStateError("Published OneDrive snapshot failed checksum verification.")

            manifest = {
                "manifest_schema": MANIFEST_SCHEMA,
                "created_at_utc": _utc_now(),
                "writer_id": current_writer,
                "snapshot": relative_snapshot.as_posix(),
                "sha256": details["sha256"],
                "size_bytes": destination.stat().st_size,
                "database_schema_version": details["schema_version"],
                "policy": "single-writer-local-db",
            }
            _atomic_json(manifest, self.shared_dir / "latest.json")
            _prune_old_snapshots(self.shared_dir)
            return {"status": "published", "manifest": manifest, "path": str(destination)}
        finally:
            _unlink_sqlite_family(local_snapshot)

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop_event.clear()
        self._thread = threading.Thread(
            target=self._run,
            name="rfq-onedrive-snapshot-publisher",
            daemon=True,
        )
        self._thread.start()

    def _run(self) -> None:
        while not self._stop_event.wait(self.interval_seconds):
            try:
                self.publish_if_changed()
            except Exception as exc:  # keep the RFQ application available
                print(f"[OneDrive snapshot warning] {exc}", file=sys.stderr)

    def stop(self, *, publish_final: bool = True) -> None:
        self._stop_event.set()
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=5)
        if publish_final:
            self.publish_if_changed(force=True)


def _prune_old_snapshots(shared_dir: Path, keep_count: int = 3) -> None:
    manifest = _load_manifest(shared_dir)
    active = manifest.get("snapshot", "").replace("snapshots/", "") if manifest else ""
    snapshots_dir = shared_dir / "snapshots"
    if not snapshots_dir.is_dir():
        return
    files = sorted(snapshots_dir.glob("*.db"), key=lambda p: p.stat().st_mtime, reverse=True)
    kept = set()
    if active:
        kept.add(active)
    for f in files:
        if len(kept) >= keep_count:
            break
        kept.add(f.name)
    for f in files:
        if f.name not in kept:
            try:
                f.unlink(missing_ok=True)
            except OSError:
                pass


def _status(local_db: Path, shared_dir: Path) -> dict[str, Any]:
    result: dict[str, Any] = {
        "mode": "single-writer-local-db",
        "writer_id": writer_id(),
        "local_database": str(local_db),
        "shared_directory": str(shared_dir),
        "local": validate_database(local_db) if local_db.is_file() else None,
        "latest_manifest": None,
    }
    manifest = _load_manifest(shared_dir)
    if manifest:
        _manifest_snapshot(shared_dir, manifest)
        result["latest_manifest"] = manifest
    return result


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Safe local RFQ database snapshots for OneDrive.")
    parser.add_argument("command", choices=("bootstrap", "publish", "status", "preflight", "viewer-bootstrap", "launcher-env"))
    parser.add_argument("--db", type=Path, default=None)
    parser.add_argument("--shared-dir", type=Path, default=None)
    parser.add_argument("--fallback-db", type=Path, default=ROOT / "data" / "rfq_platform.db")
    args = parser.parse_args(argv)

    try:
        if args.command == "launcher-env":
            launcher_env(args.shared_dir)
            return 0

        local_db = (args.db or default_local_database()).resolve()
        if args.command == "preflight":
            result = preflight_check(local_db, args.shared_dir)
            print(json.dumps(result, indent=2, ensure_ascii=False, sort_keys=True))
            return 0

        shared_dir = (args.shared_dir or default_shared_directory()).resolve()
        if args.command == "bootstrap":
            result = bootstrap_local_database(local_db, shared_dir, fallback_db=args.fallback_db)
        elif args.command == "viewer-bootstrap":
            result = bootstrap_viewer_database(local_db, shared_dir, fallback_db=args.fallback_db)
        elif args.command == "publish":
            result = OneDriveSnapshotPublisher(local_db, shared_dir).publish_if_changed(force=True)
        else:
            result = _status(local_db, shared_dir)
        print(json.dumps(result, indent=2, ensure_ascii=False, sort_keys=True))
        return 0

    except OneDriveStateError as exc:
        print(f"[ERROR] {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
