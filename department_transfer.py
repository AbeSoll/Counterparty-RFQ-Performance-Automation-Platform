"""Prepare verified copies and conservatively activate an empty department."""
from contextlib import closing
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import re
import shutil
import sqlite3
import uuid

from onedrive_state import OneDriveStateError, _sqlite_backup, validate_database
from runtime_paths import _reject_linked_ancestors, _reject_network_root


def digest(path):
    with Path(path).open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def local_file(path):
    path = Path(path).absolute()
    _reject_network_root(path)
    _reject_linked_ancestors(path)
    if not path.is_file() or path.stat().st_nlink != 1:
        raise ValueError('A required local source file is missing or linked. No active records were changed.')
    return path


def prepare(primary, department):
    """Take a consistent SQLite backup and verify every registered source byte."""
    from department_server import validate_storage
    department = validate_storage(department)
    primary = Path(primary).absolute()
    if primary.resolve() != department.parent.resolve():
        raise ValueError('Use the primary RFQ directory beside department-preview.')
    source = local_file(primary / 'rfq_platform.db')
    # An unpublished directory is harmless after interruption. Only a complete
    # manifest makes a candidate reviewable; no active-path pointer is changed.
    candidate = department / 'migration-candidates' / uuid.uuid4().hex
    candidate.mkdir(parents=True, exist_ok=False)
    backup = candidate / 'rfq_department.db'
    _sqlite_backup(source, backup)
    metadata = validate_database(backup)
    with closing(sqlite3.connect(backup.as_uri() + '?mode=ro', uri=True)) as db:
        if db.execute('PRAGMA foreign_key_check').fetchone():
            raise ValueError('RFQ data has unresolved references. Migration was not activated.')
        count = db.execute('SELECT COUNT(*) FROM rfq_sessions').fetchone()[0]
        exists = db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='workbook_sources'").fetchone()
        sources = db.execute('SELECT storage_key,sha256,size_bytes,state FROM workbook_sources').fetchall() if exists else []
    evidence = candidate / 'workbook_sources'
    evidence.mkdir()
    files = {'rfq_department.db': digest(backup)}
    for key, checksum, size, state in sources:
        if state not in ('ready', 'archived') or not re.fullmatch(r'[a-f0-9]{32}\.xlsx', key or ''):
            raise ValueError('An uploaded workbook needs attention. Migration was not activated.')
        original = local_file(primary / 'workbook_sources' / key)
        target = evidence / key
        shutil.copyfile(original, target)
        if target.stat().st_size != size or digest(target) != checksum:
            raise ValueError('An uploaded workbook failed verification. Migration was not activated.')
        files['workbook_sources/' + key] = checksum
    manifest = {
        'format_version': 1, 'status': 'prepared_not_activated',
        'created_at': datetime.now(timezone.utc).isoformat(),
        'schema_version': metadata['schema_version'],
        'rfq_count': count, 'source_count': len(sources), 'files': files,
    }
    # Write completion last. Credentials, Bloomberg settings and active databases
    # are deliberately outside this transfer candidate.
    pending = candidate / 'manifest.pending'
    pending.write_text(json.dumps(manifest, indent=2) + '\n', encoding='utf-8')
    pending.replace(candidate / 'manifest.json')
    return candidate, manifest


DATABASE_FILES = ('rfq_department.db', 'rfq_department.db-wal',
                  'rfq_department.db-shm', 'rfq_department.db-journal')
ACTIVATION_FILES = (*DATABASE_FILES, 'workbook_sources', 'activation.json')


def _copy_entry(source, destination):
    if source.is_dir():
        shutil.copytree(source, destination)
    else:
        shutil.copy2(source, destination)


def _remove_entry(path):
    path = Path(path).absolute()
    if path.name not in ACTIVATION_FILES or path.parent.name != 'department-preview':
        raise ValueError('Unexpected department rollback location.')
    _reject_linked_ancestors(path)
    if path.resolve().parent != path.parent.resolve():
        raise ValueError('Department rollback must stay in its local directory.')
    if path.is_dir():
        shutil.rmtree(path)
    else:
        path.unlink(missing_ok=True)


def _require_empty_department(department, stage):
    """Inspect a disposable copy, including WAL, without touching live sidecars."""
    if not (department / DATABASE_FILES[0]).exists():
        if any((department / name).exists() for name in DATABASE_FILES[1:]):
            raise ValueError('Department database files need review. No active records were changed.')
        return
    inspection = stage / 'inspection'
    inspection.mkdir()
    for name in DATABASE_FILES:
        if (department / name).exists():
            shutil.copy2(local_file(department / name), inspection / name)
    database = inspection / DATABASE_FILES[0]
    validate_database(database)
    with closing(sqlite3.connect(database.as_uri() + '?mode=ro', uri=True)) as db:
        # Deleted RFQs are still department history and must never be replaced.
        if db.execute('SELECT 1 FROM rfq_sessions LIMIT 1').fetchone():
            raise ValueError('Department already contains RFQs. Initial activation was refused; no active records were changed.')


def _verify_transfer(root, manifest):
    for relative, checksum in manifest['files'].items():
        if digest(local_file(root / relative)) != checksum:
            raise ValueError('The activation copy failed verification.')


def activate(primary, department):
    """Activate a verified Operator backup only into an unused department.

    The shared server lock covers inspection, staging, cutover and restoration.
    Previous empty storage is retained, including every SQLite sidecar, source
    workbook and activation record. The prepared candidate remains reviewable.
    """
    from department_server import department_runtime_lock, validate_storage
    department = validate_storage(department)
    with department_runtime_lock(department):
        # Older department releases did not acquire runtime.lock. Keep their
        # fixed listener from overlapping the initial migration too.
        import socket
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
            if hasattr(socket, 'SO_EXCLUSIVEADDRUSE'):
                probe.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
            try:
                probe.bind(('0.0.0.0', 8081))
            except OSError:
                raise ValueError('Stop the department server on port 8081 before activating data.') from None
        stage = department / ('.activation-' + uuid.uuid4().hex)
        try:
            stage.mkdir()
            _require_empty_department(department, stage)
            candidate, manifest = prepare(primary, department)
            incoming = stage / 'incoming'
            incoming.mkdir()
            for name in ('rfq_department.db', 'workbook_sources'):
                _copy_entry(candidate / name, incoming / name)
            _verify_transfer(incoming, manifest)
            stamp = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')
            backup = department / 'backups' / (stamp + '-' + uuid.uuid4().hex)
            backup.mkdir(parents=True, exist_ok=False)
            record = {**manifest, 'status': 'activated',
                      'activated_at': datetime.now(timezone.utc).isoformat(), 'backup': str(backup)}
            (incoming / 'activation.json').write_text(json.dumps(record, indent=2) + '\n', encoding='utf-8')
            installed = []
            try:
                for name in ACTIVATION_FILES:
                    if (department / name).exists():
                        (department / name).replace(backup / name)
                for name in ('workbook_sources', 'rfq_department.db'):
                    installed.append(name)
                    (incoming / name).replace(department / name)
                _verify_transfer(department, manifest)
                installed.append('activation.json')
                (incoming / 'activation.json').replace(department / 'activation.json')
            except BaseException as error:
                try:
                    for name in reversed(installed):
                        _remove_entry(department / name)
                    restore = stage / 'restore'
                    restore.mkdir()
                    for name in ACTIVATION_FILES:
                        if (backup / name).exists():
                            # Copy back so a failed recovery never consumes its backup.
                            _copy_entry(backup / name, restore / name)
                            (restore / name).replace(department / name)
                except BaseException:
                    raise ValueError('Activation failed and automatic restoration could not finish. '
                                     'Keep the department server stopped. Recover previous files from ' + str(backup)) from None
                if not isinstance(error, Exception):
                    raise
                raise ValueError('Activation failed. Previous department files were restored; '
                                 'the primary database was not changed.') from None
            return record
        except (sqlite3.Error, OneDriveStateError, OSError):
            raise ValueError('Department data could not be verified or staged. '
                             'No active records were changed. Contact support.') from None
        finally:
            _reject_linked_ancestors(stage)
            if stage.resolve().parent == department.resolve() and stage.name.startswith('.activation-'):
                shutil.rmtree(stage, ignore_errors=True)
