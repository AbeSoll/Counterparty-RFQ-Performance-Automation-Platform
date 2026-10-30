"""Prepare a verified migration candidate; never activate or replace live data."""
from contextlib import closing
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import re
import shutil
import sqlite3
import uuid

from onedrive_state import _sqlite_backup, validate_database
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


def server_running(port=8081):
    import socket
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.settimeout(0.5)
        return probe.connect_ex(('127.0.0.1', port)) == 0


def activate(primary, department):
    """Make a fresh verified Operator copy the department's live dataset.

    Requires the department server to be stopped. Existing department files are
    moved into backups/<UTC timestamp>/ so the cutover can be reversed by hand.
    The Operator database is only read (SQLite online backup), never modified.
    """
    from department_server import validate_storage
    department = validate_storage(department)
    if server_running():
        raise ValueError('Stop the department website (Ctrl+C) before activating data.')
    candidate, manifest = prepare(primary, department)
    stamp = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')
    backup = department / 'backups' / stamp
    backup.mkdir(parents=True, exist_ok=False)
    for name in ('rfq_department.db', 'rfq_department.db-wal', 'rfq_department.db-shm', 'workbook_sources'):
        if (department / name).exists():
            shutil.move(str(department / name), str(backup / name))
    shutil.move(str(candidate / 'workbook_sources'), str(department / 'workbook_sources'))
    shutil.move(str(candidate / 'rfq_department.db'), str(department / 'rfq_department.db'))
    if digest(department / 'rfq_department.db') != manifest['files']['rfq_department.db']:
        raise ValueError('Activated database failed verification. Restore from ' + str(backup))
    record = {**manifest, 'status': 'activated', 'activated_at': datetime.now(timezone.utc).isoformat(),
              'backup': str(backup)}
    (department / 'activation.json').write_text(json.dumps(record, indent=2) + '\n', encoding='utf-8')
    shutil.rmtree(candidate, ignore_errors=True)
    return record
