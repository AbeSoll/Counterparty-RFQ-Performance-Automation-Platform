"""Transactional counterparty directory; changes only affect newly created RFQs."""
from datetime import datetime
from contextlib import closing
from zoneinfo import ZoneInfo
import json
import re
import sqlite3
import uuid

from rfq_platform.domain.rules import canonical_cp_name
from rfq_platform.domain.counterparties import session_directory
from workbook_import.models import ImportFailure
from rfq_platform.infrastructure.schema import read_schema_version, require_supported_schema


def today():
    return datetime.now(ZoneInfo('Asia/Kuala_Lumpur')).date().isoformat()


def migrate(repository):
    with repository._connection() as db:
        version = read_schema_version(db)
        require_supported_schema(version)
        if version >= 8:
            return
        if version != 7:
            raise ValueError('Counterparty migration requires schema 7')
        backup_dir = repository.db_path.parent / 'migration-backups'
        backup_dir.mkdir(exist_ok=True)
        with closing(sqlite3.connect(backup_dir / ('schema-7-directory-' + uuid.uuid4().hex + '.db'))) as backup:
            db.backup(backup)
        db.execute('BEGIN IMMEDIATE')
        version = read_schema_version(db)
        require_supported_schema(version)
        if version >= 8:
            return
        db.execute('''CREATE TABLE counterparty_changes (
            id INTEGER PRIMARY KEY, code TEXT NOT NULL REFERENCES counterparties(code),
            name TEXT NOT NULL, classification TEXT NOT NULL CHECK(classification IN ('ISDA','Non-ISDA','Unclassified')),
            active INTEGER NOT NULL CHECK(active IN (0,1)), effective_from TEXT NOT NULL,
            actor TEXT NOT NULL, reason TEXT NOT NULL, recorded_at TEXT NOT NULL)''')
        db.execute('CREATE INDEX counterparty_effective ON counterparty_changes(code,effective_from,id)')
        db.execute('''CREATE TABLE rfq_counterparty_baselines (
            session_id TEXT PRIMARY KEY REFERENCES rfq_sessions(session_id), snapshot_json TEXT NOT NULL)''')
        baseline = {}
        for row in db.execute('SELECT * FROM counterparties ORDER BY code').fetchall():
            profile = dict(code=row['code'], name=row['code'], classification=row['classification'],
                           active=bool(row['active']), provenance='legacy_baseline')
            baseline[row['code']] = profile
            db.execute('INSERT INTO counterparty_changes(code,name,classification,active,effective_from,actor,reason,recorded_at) VALUES(?,?,?,?,?,?,?,?)',
                       (row['code'], row['code'], row['classification'], row['active'], '0001-01-01',
                        'migration', 'Existing directory baseline; earlier category changes are unknown', today()))
        for row in db.execute('SELECT session_id FROM rfq_sessions').fetchall():
            db.execute('INSERT INTO rfq_counterparty_baselines VALUES(?,?)', (row['session_id'], json.dumps(baseline)))
        # Confirmed panel removal; historic session baselines still include MERC.
        if 'MERC' in baseline:
            db.execute('INSERT INTO counterparty_changes(code,name,classification,active,effective_from,actor,reason,recorded_at) VALUES(?,?,?,?,?,?,?,?)',
                       ('MERC', 'MERC', baseline['MERC']['classification'], 0, today(), 'migration',
                        'Confirmed Front Office panel removal', today()))
        for table in ('counterparty_changes', 'rfq_counterparty_baselines'):
            for action in ('UPDATE', 'DELETE'):
                db.execute(f"CREATE TRIGGER retain_{table}_{action} BEFORE {action} ON {table} BEGIN SELECT RAISE(ABORT,'Counterparty history is immutable'); END")
        db.execute("UPDATE schema_metadata SET value='8' WHERE key='schema_version'")


def directory(db, as_of=None, active_only=False):
    rows = db.execute('''SELECT c.* FROM counterparty_changes c WHERE c.effective_from<=?
        AND NOT EXISTS (SELECT 1 FROM counterparty_changes n WHERE n.code=c.code AND n.effective_from<=?
        AND (n.effective_from>c.effective_from OR (n.effective_from=c.effective_from AND n.id>c.id)))
        ORDER BY c.code''', (as_of or today(), as_of or today())).fetchall()
    return {r['code']: dict(r) for r in rows if not active_only or r['active']}


def frozen_directory(db, session):
    if session.get('counterparty_snapshot') is not None:
        return session['counterparty_snapshot']
    if db.execute("SELECT 1 FROM sqlite_master WHERE name='rfq_counterparty_baselines'").fetchone():
        row = db.execute('SELECT snapshot_json FROM rfq_counterparty_baselines WHERE session_id=?',
                         (session.get('session_id'),)).fetchone()
        if row:
            return json.loads(row[0])
    return session_directory(session)


def save_change(repository, data, actor):
    if not isinstance(data, dict):
        raise ValueError('A counterparty object is required')
    code = canonical_cp_name(data.get('code'))
    if not re.fullmatch(r'[A-Z0-9][A-Z0-9/_-]{0,23}', code):
        raise ValueError('Code must contain 1–24 letters, numbers, /, _ or -')
    name = str(data.get('name') or '').strip()
    category = data.get('classification')
    reason = str(data.get('reason') or '').strip()
    effective = str(data.get('effective_from') or today())
    if not name or len(name) > 100 or len(reason) > 500 or not reason:
        raise ValueError('Name (up to 100 characters) and reason (up to 500) are required')
    if category not in ('ISDA', 'Non-ISDA') or type(data.get('active')) is not bool:
        raise ValueError('Select ISDA or Non-ISDA and an active status')
    if datetime.strptime(effective, '%Y-%m-%d').date().isoformat() != effective or effective < today():
        raise ValueError('Effective date must be today or later; historical RFQs cannot be reclassified')
    with repository._connection() as db:
        db.execute('BEGIN IMMEDIATE')
        latest = db.execute('SELECT id,effective_from FROM counterparty_changes WHERE code=? ORDER BY id DESC LIMIT 1', (code,)).fetchone()
        if (latest['id'] if latest else None) != data.get('expected_version'):
            raise ImportFailure('CP_CONFLICT', 'Counterparty changed. Reload the directory before saving.', 409)
        if latest and effective < latest['effective_from']:
            raise ValueError('Effective date cannot precede the latest scheduled change')
        db.execute('INSERT OR IGNORE INTO counterparties(code,classification,active) VALUES(?,?,?)', (code, category, int(data['active'])))
        stamp = datetime.now(ZoneInfo('Asia/Kuala_Lumpur')).isoformat()
        db.execute('INSERT INTO counterparty_changes(code,name,classification,active,effective_from,actor,reason,recorded_at) VALUES(?,?,?,?,?,?,?,?)',
                   (code, name, category, int(data['active']), effective, actor, reason, stamp))
        db.execute('INSERT INTO audit_events(event_type,entity_type,entity_id,payload_json,created_at) VALUES(?,?,?,?,?)',
                   ('counterparty_changed', 'counterparty', code, json.dumps(data), stamp))
    return code
