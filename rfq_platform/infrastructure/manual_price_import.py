"""Transactional local persistence adapter for reviewed manual price records."""
from contextlib import closing
from datetime import datetime
import hashlib
import json
from pathlib import Path
import sqlite3

from database import SQLiteSessionRepository
from counterparty_store import directory, frozen_directory
from rfq_platform.application.manual_price_import import parse_manual_records, plan_import, group_records, record_identity
from rfq_platform.domain.structure_snapshot import flexible_payload
from rfq_platform.domain.time import MYT


def import_manual_file(source, database, backup_dir, *, year, apply=False, allow_price_revisions=False):
    """Dry-run by default; one locked, backed-up transaction for the entire file."""
    source, database = Path(source).resolve(strict=True), Path(database).resolve(strict=True)
    raw = source.read_bytes()
    sha = hashlib.sha256(raw).hexdigest()
    records = parse_manual_records(raw.decode('utf-8-sig'), year=year)
    stamp = datetime.now(MYT).isoformat()
    with closing(sqlite3.connect(database.as_uri() + '?mode=ro', uri=True)) as db:
        version = db.execute("SELECT value FROM schema_metadata WHERE key='schema_version'").fetchone()
        if not version or version[0] != '10':
            raise ValueError('Open/migrate the selected database in the current app before this import')
        existing = {sid: json.loads(snapshot) for sid, snapshot in db.execute('''SELECT s.session_id,r.snapshot_json
            FROM rfq_sessions s JOIN rfq_revisions r ON r.revision_id=s.active_revision_id WHERE s.deleted_at IS NULL''')}
        for sid, payload in existing.items():
            head = db.execute('SELECT active_revision_id,row_version FROM rfq_sessions WHERE session_id=?', (sid,)).fetchone()
            payload.update(active_revision_id=head[0], row_version=head[1])
        floors = {day: seq for day, seq in db.execute('SELECT exercise_date,max(exercise_sequence)+1 FROM rfq_sessions GROUP BY exercise_date')}
    plans = plan_import(records, existing, source_sha256=sha, source_name=source.name, reviewed_at=stamp, sequence_floor=floors)
    report = dict(source_sha256=sha, input_records=len(records), session_groups=len(plans),
        actions={action: sum(p['action'] == action for p in plans) for action in ('create', 'revision', 'no_change')},
        price_conflicts=sum(p.get('price_conflicts', 0) for p in plans),
        order_records=sum(r['quote_type'] == 'Order' for r in records),
        quote_records=sum(r['quote_type'] != 'Order' for r in records),
        benchmark_records=sum(r['bbg_premium'] is not None for r in records),
        distinct_benchmarks=sum(len({record_identity(r) for r in group if r['bbg_premium'] is not None}) for group in group_records(records)),
        early_morning_records=sum(bool(r['requested_at']) and r['requested_at'][:10] != r['business_date'] for r in records),
        next_calendar_day_responses=sum(bool(r['quoted_at']) and r['quoted_at'][:10] != r['business_date'] for r in records),
        sessions=[dict(session_id=p['session_id'], action=p['action'], source_records=p['records']) for p in plans], applied=False)
    changed = [p for p in plans if p['action'] != 'no_change']
    if not apply or not changed:
        return report
    if report['price_conflicts'] and not allow_price_revisions:
        raise ValueError('Saved prices conflict with the input; review dry-run and explicitly allow revisions')
    backup = apply_manual_plans(changed, database, backup_dir,
        reason='User-authorized manual price import ' + sha[:16])
    report.update(applied=True, backup=str(backup))
    return report


def apply_manual_plans(plans, database, backup_dir, *, reason, backup_label='manual-price-import'):
    """Shared locked, backed-up revision writer; source readers stay separate."""
    database = Path(database).resolve(strict=True)
    changed = [p for p in plans if p['action'] != 'no_change']
    if not changed:
        return None
    repository = SQLiteSessionRepository(database, enable_flexible_structures=True)
    backup_dir = Path(backup_dir).resolve()
    backup_dir.mkdir(parents=True, exist_ok=True)
    if backup_label not in ('manual-price-import', 'manual-workbook-reconciliation', 'manual-import-separation'):
        raise ValueError('Unsupported local backup label')
    backup = backup_dir / ('before-' + backup_label + '-' + datetime.now(MYT).strftime('%Y%m%dT%H%M%S%f') + '.db')
    with repository._connection() as db:
        db.execute('BEGIN IMMEDIATE')
        for p in changed:
            row = db.execute('SELECT * FROM rfq_sessions WHERE session_id=?', (p['session_id'],)).fetchone()
            previous = p['previous']
            if previous:
                repository._check_expected(row, dict(expected_revision_id=previous['active_revision_id'], expected_row_version=previous['row_version']))
            elif row:
                raise ValueError('An RFQ identity changed since dry-run; rerun the import')
        with closing(sqlite3.connect(database.as_uri() + '?mode=ro', uri=True)) as original, closing(sqlite3.connect(backup)) as copy:
            original.backup(copy)
            if copy.execute('PRAGMA integrity_check').fetchall() != [('ok',)]:
                raise ValueError('Backup verification failed; import cancelled')
        for p in changed:
            payload = p['payload']
            s = payload['session']
            if p['previous']:
                s['counterparty_snapshot'] = frozen_directory(db, p['previous']['session'])
            else:
                panel = (frozen_directory(db, s) if p.get('preserve_frozen_panel')
                         else directory(db, s['date'], active_only=True))
                cps = set(payload['approved_cps'])
                if cps - set(panel):
                    raise ValueError('A source counterparty is absent from the approved directory')
                s['counterparty_snapshot'] = {cp: panel[cp] for cp in sorted(cps)}
                repository._new_identity(db, s)
            payload = flexible_payload(s, payload['approved_cps'], payload['insight_ratings'])
            repository._append_revision(db, p['session_id'], payload, reason=reason)
        if db.execute('PRAGMA foreign_key_check').fetchone():
            raise ValueError('Foreign-key validation failed; import rolled back')
    return backup
