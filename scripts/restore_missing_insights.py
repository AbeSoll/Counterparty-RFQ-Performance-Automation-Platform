"""Apply an explicitly approved, revision-bound fill-only Insight proposal.

Administrative repair only; excluded from the runtime release. Existing sealed
revisions remain available and a complete SQLite backup precedes every write.
"""
from copy import deepcopy
from contextlib import closing
from decimal import Decimal
import hashlib
import json
from pathlib import Path
import sqlite3
import sys
import uuid

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from revision_store import RevisionRepositoryMixin, encode, revision_payload, utcnow
from rfq_platform.domain.structure_snapshot import flexible_payload
from rfq_platform.infrastructure.schema import SCHEMA_VERSION


def apply_proposal(plan, backup_directory):
    path = Path(plan['database']).resolve(strict=True)
    repair_id = hashlib.sha256(encode(plan).encode()).hexdigest()
    reader = sqlite3.connect(path.as_uri() + '?mode=ro', uri=True)
    try:
        prior = reader.execute("SELECT payload_json FROM audit_events WHERE event_type='missing_insights_restored' "
                               "AND json_extract(payload_json,'$.repair_id')=?", (repair_id,)).fetchone()
        if prior:
            return dict(json.loads(prior[0]), replayed=True)
        destination = Path(backup_directory).resolve()
        destination.mkdir(parents=True, exist_ok=True)
        backup = destination / ('before-insight-repair-' + uuid.uuid4().hex + '.sqlite')
        if backup.exists():
            raise ValueError('Backup already exists')
        with closing(sqlite3.connect(backup)) as saved:
            reader.backup(saved)
            if saved.execute('PRAGMA quick_check').fetchone()[0] != 'ok':
                raise ValueError('Backup validation failed')
    finally:
        reader.close()
    writer = RevisionRepositoryMixin()
    writer.enable_flexible_structures = True
    db = sqlite3.connect(path, timeout=10)
    db.row_factory = sqlite3.Row
    db.execute('PRAGMA foreign_keys=ON')
    try:
        db.execute('BEGIN IMMEDIATE')
        if int(db.execute("SELECT value FROM schema_metadata WHERE key='schema_version'").fetchone()[0]) != SCHEMA_VERSION:
            raise ValueError('Use the matching application/schema version')
        pending, seen, source_cache = [], set(), {}
        for target in plan['targets']:
            sid = target['session_id']
            if sid in seen:
                raise ValueError('Duplicate target')
            seen.add(sid)
            row = db.execute('SELECT * FROM rfq_sessions WHERE session_id=?', (sid,)).fetchone()
            writer._check_expected(row, target)
            original = revision_payload(db, row, allow_flexible=True)
            if original['session'].get('structure_schema_version') != 2:
                raise ValueError('Only reviewed Flexible targets may be repaired')
            ratings = deepcopy(original['insight_ratings'])
            for cp, proposed in target['fill_only'].items():
                if cp in ratings or cp not in original['session']['counterparty_snapshot']:
                    raise ValueError('The target score is no longer missing or is outside its frozen panel')
                source_id = proposed['source_session_id']
                if source_id not in source_cache:
                    source = db.execute('SELECT * FROM rfq_sessions WHERE session_id=?', (source_id,)).fetchone()
                    if not source or source['deleted_at'] or source['active_revision_id'] != proposed['source_revision_id']:
                        raise ValueError('The reviewed source changed')
                    scores = json.loads(db.execute("SELECT json_extract(snapshot_json,'$.insight_ratings') "
                                                   'FROM rfq_revisions WHERE revision_id=?',
                                                   (source['active_revision_id'],)).fetchone()[0])
                    source_cache[source_id] = (source, scores)
                source, scores = source_cache[source_id]
                if source['active_revision_id'] != proposed['source_revision_id']:
                    raise ValueError('Conflicting source revisions')
                if (source['exercise_date'], source['exercise_sequence']) >= (row['exercise_date'], row['exercise_sequence']):
                    raise ValueError('Source must precede the target RFQ')
                rating = scores.get(cp)
                if not rating or Decimal(str(rating['score'])) != Decimal(str(proposed['score'])):
                    raise ValueError('The reviewed source score changed')
                ratings[cp] = dict(rating, session_id=sid, source_type='inherited',
                    source_session_id=source_id, source_revision_id=proposed['source_revision_id'], inherited_at=utcnow())
            updated = flexible_payload(original['session'], original['approved_cps'], ratings)
            if updated['session'] != original['session'] or updated['approved_cps'] != original['approved_cps']:
                raise ValueError('Repair would change RFQ or quotation data')
            pending.append((sid, original, updated))
        heads = []
        for sid, original, updated in pending:
            revision = writer._append_revision(db, sid, updated, reason='Restore missing Market Insight inheritance')
            persisted = json.loads(db.execute('SELECT snapshot_json FROM rfq_revisions WHERE revision_id=?', (revision,)).fetchone()[0])
            if persisted['session'] != original['session'] or persisted['approved_cps'] != original['approved_cps']:
                raise ValueError('RFQ preservation check failed')
            heads.append(dict(session_id=sid, prior_revision_id=original['active_revision_id'], new_revision_id=revision))
        result = dict(repair_id=repair_id, rfqs=len(heads), scores=sum(len(t['fill_only']) for t in plan['targets']),
                      backup=str(backup), revisions=heads, replayed=False)
        db.execute('INSERT INTO audit_events(event_type,entity_type,entity_id,payload_json,created_at) VALUES(?,?,?,?,?)',
                   ('missing_insights_restored','insight_repair',repair_id,encode(result),utcnow()))
        if db.execute('PRAGMA foreign_key_check').fetchone():
            raise ValueError('Database integrity check failed')
        db.commit()
        return result
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


if __name__ == '__main__':
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('proposal', type=Path)
    parser.add_argument('--apply', action='store_true')
    args = parser.parse_args()
    proposal = json.loads(args.proposal.read_text(encoding='utf-8'))
    if args.apply:
        result = apply_proposal(proposal, Path(proposal['database']).parent / 'migration-backups')
        print(json.dumps({k:v for k,v in result.items() if k != 'revisions'}))
    else:
        print(json.dumps(dict(mode='proposal_only',rfqs=len(proposal['targets']),
                              scores=sum(len(t['fill_only']) for t in proposal['targets']), database_changed=False)))
