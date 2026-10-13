"""Reviewed pre-import snapshot recovery with atomic backed-up revision writes."""
from contextlib import closing
import json
from pathlib import Path
import sqlite3

from rfq_platform.application.manual_import_separation import plan_separation
from rfq_platform.infrastructure.manual_price_import import apply_manual_plans


def _read(db):
    return {sid: dict(json.loads(raw), active_revision_id=rid, row_version=version)
            for sid, rid, version, raw in db.execute('''SELECT s.session_id,s.active_revision_id,s.row_version,r.snapshot_json
                FROM rfq_sessions s JOIN rfq_revisions r ON r.revision_id=s.active_revision_id WHERE s.deleted_at IS NULL''')}


def separate_manual_basket(database, baseline_backup, backup_dir, *, source_session_id, dataset_id, apply=False):
    database = Path(database).resolve(strict=True)
    baseline_backup = Path(baseline_backup).resolve(strict=True)
    with closing(sqlite3.connect(database.as_uri()+'?mode=ro', uri=True)) as db:
        if db.execute("SELECT value FROM schema_metadata WHERE key='schema_version'").fetchone() != ('10',):
            raise ValueError('Selected database must already use the supported schema')
        existing = _read(db)
        day = existing[source_session_id]['session']['date']
        sequence = db.execute('SELECT max(exercise_sequence)+1 FROM rfq_sessions WHERE exercise_date=?', (day,)).fetchone()[0]
    with closing(sqlite3.connect(baseline_backup.as_uri()+'?mode=ro', uri=True)) as db:
        if db.execute('PRAGMA integrity_check').fetchall() != [('ok',)]:
            raise ValueError('Pre-import backup integrity check failed')
        baseline = _read(db).get(source_session_id)
    if not baseline:
        raise ValueError('Reviewed pre-import backup has no source RFQ')
    plans = plan_separation(existing, baseline, source_session_id=source_session_id,
                            dataset_id=dataset_id, next_sequence=sequence)
    report = dict(source_session_id=source_session_id, destination_session_id=plans[-1]['session_id'],
                  actions=[p['action'] for p in plans], records=plans[-1].get('records', 0), applied=False)
    if apply and any(p['action'] != 'no_change' for p in plans):
        backup = apply_manual_plans(plans, database, backup_dir,
            reason='User-authorized manual basket separation '+dataset_id[:16], backup_label='manual-import-separation')
        report.update(applied=True, backup=str(backup))
    return report
