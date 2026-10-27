"""Create a consistent portable RFQ data backup without changing the source.

No application settings, calibration, draft files or unrelated files are bundled.
Run locally; this tool neither publishes the archive nor restores another PC.
"""
from contextlib import closing
from decimal import Decimal
import argparse
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import shutil
import sqlite3
import tempfile
import zipfile


def active_digest(db):
    digest = hashlib.sha256()
    rows = db.execute('SELECT s.session_id,s.active_revision_id,r.snapshot_json FROM rfq_sessions s '
                      'JOIN rfq_revisions r ON r.revision_id=s.active_revision_id '
                      'WHERE s.deleted_at IS NULL ORDER BY s.session_id')
    count = 0
    for row in rows:
        count += 1
        digest.update(json.dumps(tuple(row), ensure_ascii=False, separators=(',', ':')).encode('utf-8'))
        digest.update(b'\n')
    return count, digest.hexdigest()


def build_snapshot(database, output, insight_proposal=None):
    source = Path(database).resolve(strict=True)
    output = Path(output).absolute()
    if output.exists():
        raise ValueError('Choose a new archive filename; an existing backup is never replaced.')
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='rfq-data-', dir=output.parent) as temporary:
        folder = Path(temporary)
        saved_path = folder/'rfq_platform.db'
        with closing(sqlite3.connect(source.as_uri()+'?mode=ro', uri=True, timeout=10)) as reader:
            reader.execute('BEGIN')
            before = active_digest(reader)
            with closing(sqlite3.connect(saved_path)) as saved:
                reader.backup(saved)
                if saved.execute('PRAGMA quick_check').fetchone()[0] != 'ok':
                    raise ValueError('The database backup did not pass validation.')
                if saved.execute('PRAGMA foreign_key_check').fetchone():
                    raise ValueError('The database backup has a broken reference.')
                if active_digest(saved) != before:
                    raise ValueError('The database backup does not match its source snapshot.')
                tables = {row[0] for row in saved.execute("SELECT name FROM sqlite_master WHERE type='table'")}
                source_rows = list(saved.execute('SELECT storage_key,sha256,size_bytes,state FROM workbook_sources')) if 'workbook_sources' in tables else []
                repaired_scores = repaired_rfqs = 0
                if insight_proposal is not None:
                    proposal = json.loads(Path(insight_proposal).read_text(encoding='utf-8'))
                    for target in proposal['targets']:
                        row = saved.execute("SELECT json_extract(r.snapshot_json,'$.insight_ratings') FROM rfq_sessions s "
                            'JOIN rfq_revisions r ON r.revision_id=s.active_revision_id WHERE s.session_id=? AND s.deleted_at IS NULL',
                            (target['session_id'],)).fetchone()
                        ratings = json.loads(row[0] or '{}') if row else {}
                        for cp, expected in target['fill_only'].items():
                            actual = ratings.get(cp)
                            if (not actual or Decimal(str(actual['score'])) != Decimal(str(expected['score']))
                                    or actual.get('source_revision_id') != expected['source_revision_id']):
                                raise ValueError('The backup is missing a reviewed Market Insight repair.')
                            repaired_scores += 1
                        repaired_rfqs += 1
                revision_count = saved.execute('SELECT count(*) FROM rfq_revisions').fetchone()[0]
            reader.rollback()
            if active_digest(reader) != before:
                raise ValueError('RFQ data changed during export. Try again when no edits are being saved.')

        source_root = source.parent/'workbook_sources'
        copied = missing = 0
        for key, checksum, size, state in source_rows:
            if not isinstance(key, str) or Path(key).name != key or key in {'.', '..'} or '/' in key or '\\' in key:
                raise ValueError('A workbook storage path is invalid.')
            original = source_root/key
            if not original.is_file():
                if state == 'ready':
                    raise ValueError('A saved workbook source is missing. Restore it before exporting data.')
                missing += 1
                continue
            if original.is_symlink() or not original.resolve().is_relative_to(source_root.resolve()):
                raise ValueError('A workbook source must be a local stored file.')
            content_hash = hashlib.sha256(original.read_bytes()).hexdigest()
            if checksum and (content_hash != checksum or original.stat().st_size != size):
                raise ValueError('A saved workbook source did not pass its checksum check.')
            destination = folder/'workbook_sources'/key
            destination.parent.mkdir(exist_ok=True)
            shutil.copyfile(original, destination)
            if hashlib.sha256(destination.read_bytes()).hexdigest() != content_hash:
                raise ValueError('A workbook source changed during export. Try again.')
            copied += 1

        files = {path.relative_to(folder).as_posix():hashlib.sha256(path.read_bytes()).hexdigest()
                 for path in sorted(folder.rglob('*')) if path.is_file()}
        manifest = dict(schema_version=1, created_at=datetime.now(timezone.utc).isoformat(),
            active_rfqs=before[0], active_snapshot_sha256=before[1], revision_count=revision_count,
            workbook_source_files=copied, unavailable_historical_sources=missing,
            reviewed_insight_rfqs=repaired_rfqs, reviewed_insight_scores=repaired_scores, files=files)
        (folder/'data-manifest.json').write_text(json.dumps(manifest, indent=2)+'\n', encoding='utf-8')
        staged = folder/'data.zip'
        with zipfile.ZipFile(staged, 'x', zipfile.ZIP_DEFLATED) as archive:
            for name in [*files, 'data-manifest.json']:
                archive.write(folder/name, name)
        with zipfile.ZipFile(staged) as archive:
            if archive.testzip() or set(archive.namelist()) != {*files, 'data-manifest.json'}:
                raise ValueError('The data archive did not pass validation.')
            for name, checksum in files.items():
                if hashlib.sha256(archive.read(name)).hexdigest() != checksum:
                    raise ValueError('The data archive checksum does not match its backup.')
        staged.rename(output)
    return dict(archive=str(output), active_rfqs=before[0], reviewed_insight_rfqs=repaired_rfqs,
        reviewed_insight_scores=repaired_scores, workbook_source_files=copied,
        active_snapshot_sha256=before[1], sha256=hashlib.sha256(output.read_bytes()).hexdigest())


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--database', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--insight-proposal', type=Path)
    args = parser.parse_args(argv)
    try:
        print(json.dumps(build_snapshot(args.database, args.output, args.insight_proposal)))
        return 0
    except (ValueError, OSError, sqlite3.Error, zipfile.BadZipFile):
        print('Data backup could not be completed. Check database access, saved workbook sources and output permissions. No source data was changed.')
        return 2


if __name__ == '__main__':
    raise SystemExit(main())
