"""Audit operational architecture; remove only unused workbook staging after backup.

Default is read-only. Never deletes RFQs, revisions, quotes, benchmark provenance,
legacy migration evidence, reports, audit events or workbook files.
"""
import argparse
from contextlib import closing
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import sqlite3


PROTECTED = ('rfq_sessions', 'rfq_revisions', 'revision_seals', 'revision_structures',
             'revision_responses', 'revision_quotes', 'revision_benchmarks', 'revision_insights',
             'counterparties', 'bbg_benchmarks', 'cp_responses', 'cp_quotes',
             'fo_insight_ratings', 'audit_events', 'report_manifests', 'import_batches', 'import_batch_items')


def connect(path):
    db = sqlite3.connect(Path(path).resolve().as_uri() + '?mode=ro', uri=True)
    db.row_factory = sqlite3.Row
    return db


def tables(db):
    return {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")}


def protected_fingerprints(db):
    present = tables(db)
    result = {}
    for table in PROTECTED:
        if table not in present:
            continue
        digest = hashlib.sha256()
        for row in db.execute(f'SELECT * FROM "{table}" ORDER BY rowid'):
            digest.update(json.dumps(tuple(row), default=str, ensure_ascii=False).encode())
        result[table] = digest.hexdigest()
    return result


def candidates(db):
    present = tables(db)
    previews, sources = [], []
    if not {'import_previews', 'workbook_sources', 'rfq_revisions', 'import_batches'} <= present:
        return previews, sources
    # A source with any committed import or revision provenance is not staging.
    referenced = {r[0] for r in db.execute('SELECT source_id FROM import_batches UNION SELECT source_id FROM rfq_revisions') if r[0]}
    referenced_previews = {r[0] for r in db.execute('SELECT preview_id FROM import_batches')}
    # Candidate IDs may reference reviewed data even if the batch was not kept.
    if db.execute('SELECT 1 FROM rfq_revisions WHERE candidate_id IS NOT NULL LIMIT 1').fetchone():
        return previews, sources
    for row in db.execute('SELECT preview_id,source_id,state FROM import_previews'):
        if row['state'] != 'committed' and row['source_id'] not in referenced and row['preview_id'] not in referenced_previews:
            previews.append(row['preview_id'])
    keep_source_ids = {r['source_id'] for r in db.execute('SELECT preview_id,source_id FROM import_previews') if r['preview_id'] not in previews}
    # Protect legacy source links recorded in immutable snapshots, not just SQL FKs.
    provenance = '\n'.join(r[0] for r in db.execute('SELECT snapshot_json FROM rfq_revisions'))
    source_rows = list(db.execute('SELECT * FROM workbook_sources'))
    for row in source_rows:
        if row['source_id'] in referenced | keep_source_ids:
            continue
        if any(str(row[field]) in provenance for field in ('source_id', 'sha256', 'storage_key', 'original_filename') if row[field]):
            continue
        sources.append(row['source_id'])
    # Keep ancestors of retained sources. Parent references cannot become orphaned.
    parent_map = {r['source_id']: r['parent_source_id'] for r in source_rows}
    pending = [sid for sid in parent_map if sid not in sources]
    seen = set()
    while pending:
        sid = pending.pop()
        if sid in seen: continue
        seen.add(sid)
        parent = parent_map.get(sid)
        if parent:
            if parent in sources: sources.remove(parent)
            pending.append(parent)
    return previews, sources


def audit_connection(db):
    present = tables(db)
    counts = {t: db.execute(f'SELECT count(*) FROM "{t}"').fetchone()[0] for t in sorted(present)}
    previews, sources = candidates(db)
    invalid_heads = []
    if {'rfq_sessions', 'rfq_revisions'} <= present:
        invalid_heads = [r[0] for r in db.execute('''SELECT s.session_id FROM rfq_sessions s
            LEFT JOIN rfq_revisions r ON r.session_id=s.session_id AND r.revision_id=s.active_revision_id
            WHERE s.deleted_at IS NULL AND r.revision_id IS NULL''')]
    return {'integrity': [r[0] for r in db.execute('PRAGMA integrity_check')],
            'foreign_key_errors': [tuple(r) for r in db.execute('PRAGMA foreign_key_check')],
            'invalid_active_revisions': invalid_heads, 'table_counts': counts,
            'cleanup_candidates': {'uncommitted_previews': previews, 'unreferenced_sources': sources}}


def audit(path):
    with closing(connect(path)) as db:
        result = audit_connection(db)
    return {'database': str(Path(path).resolve()), **result}


def cleanup(path, backup_dir):
    path = Path(path).resolve(strict=True)
    backup_dir = Path(backup_dir).resolve()
    backup_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')
    backup = backup_dir / f'{path.stem}-before-staging-cleanup-{stamp}.db'
    db = sqlite3.connect(path, timeout=10)
    db.row_factory = sqlite3.Row
    db.execute('PRAGMA foreign_keys=ON')
    try:
        # Reserve the write lock; backup from a second read connection while no
        # other writer can change candidates or protected evidence.
        db.execute('BEGIN IMMEDIATE')
        before = audit_connection(db)
        if before['integrity'] != ['ok'] or before['foreign_key_errors'] or before['invalid_active_revisions']:
            raise ValueError('Database integrity must be repaired before cleanup.')
        with closing(connect(path)) as source, closing(sqlite3.connect(backup)) as destination:
            source.backup(destination)
            if destination.execute('PRAGMA integrity_check').fetchall() != [('ok',)]:
                raise ValueError('Backup validation failed; nothing removed.')
        fingerprints = protected_fingerprints(db)
        with closing(connect(backup)) as verified:
            if protected_fingerprints(verified) != fingerprints:
                raise ValueError('Backup evidence differs; nothing removed.')
        selected = before['cleanup_candidates']
        if selected['uncommitted_previews']:
            db.executemany('DELETE FROM import_previews WHERE preview_id=?', [(x,) for x in selected['uncommitted_previews']])
        # Parent/child source references are deferred until all selected rows leave.
        db.execute('PRAGMA defer_foreign_keys=ON')
        if selected['unreferenced_sources']:
            db.executemany('DELETE FROM workbook_sources WHERE source_id=?', [(x,) for x in selected['unreferenced_sources']])
        if protected_fingerprints(db) != fingerprints or db.execute('PRAGMA foreign_key_check').fetchone():
            raise ValueError('Protected evidence changed; cleanup rolled back.')
        db.commit()
        db.execute('PRAGMA wal_checkpoint(TRUNCATE)')
        return {'database': str(path), 'backup': str(backup), 'removed': selected,
                'protected_data_unchanged': True, 'after': audit_connection(db)}
    except BaseException:
        db.rollback()
        raise
    finally:
        db.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--database', type=Path, required=True)
    parser.add_argument('--cleanup-staging', action='store_true')
    parser.add_argument('--backup-dir', type=Path)
    parser.add_argument('--report', type=Path, help='Write a new JSON audit report (never overwrite).')
    args = parser.parse_args()
    if args.cleanup_staging and not args.backup_dir:
        parser.error('--backup-dir is required for cleanup')
    if args.report and args.report.exists():
        parser.error('Report already exists; choose a new filename.')
    result = cleanup(args.database, args.backup_dir) if args.cleanup_staging else audit(args.database)
    if args.report:
        with args.report.open('x', encoding='utf-8') as report:
            json.dump(result, report, indent=2)
    print(json.dumps(result, indent=2))


if __name__ == '__main__':
    main()
