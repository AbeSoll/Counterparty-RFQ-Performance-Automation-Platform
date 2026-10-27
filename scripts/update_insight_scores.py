"""Portable, audited fill-only updater. Uses the pinned application's own rules."""
from contextlib import closing, contextmanager
from copy import deepcopy
from decimal import Decimal
import argparse
import errno
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import runpy
import socket
import sqlite3
import stat
import sys
from types import SimpleNamespace
import uuid

SCOPE_SHA256 = '__SCOPE_SHA256__'


class UpdateError(ValueError):
    pass


def read_scope(folder):
    content = (folder/'insight-update.json').read_bytes()
    if hashlib.sha256(content).hexdigest() != SCOPE_SHA256:
        raise UpdateError('The update files changed. Extract the complete update ZIP again.')
    scope = json.loads(content)
    if scope.get('schema_version') != 1 or not isinstance(scope.get('targets'), list):
        raise UpdateError('The update package is not supported.')
    ids = set()
    for target in scope['targets']:
        if target['session_id'] in ids or not target['cp_codes'] or len(target['cp_codes']) != len(set(target['cp_codes'])):
            raise UpdateError('The update scope is invalid.')
        ids.add(target['session_id'])
    return scope


@contextmanager
def application(folder):
    spec = importlib.util.spec_from_file_location('insight_shared_release', folder/'shared_release_launcher.py')
    shared = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(shared)
    local = os.environ.get('LOCALAPPDATA', '').strip()
    if not local:
        raise UpdateError('Windows local application storage is unavailable.')
    release = shared.prepare_local_release(folder/shared.ARCHIVE_NAME, local)
    loader = runpy.run_path(str(release/'runtime_launcher.py'), run_name='insight_verified_runtime')
    loader['verify_release'](release, allow_source_caches=True)
    original_path = sys.path[:]
    try:
        sys.path.insert(0, str(release))
        with loader['_source_imports']():
            import revision_store as revisions
            from rfq_platform.infrastructure.schema import SCHEMA_VERSION, read_schema_version
            yield SimpleNamespace(revisions=revisions, schema=SCHEMA_VERSION, read_schema=read_schema_version)
    finally:
        sys.path[:] = original_path


def database_path(explicit=None):
    if explicit is not None:
        path = Path(explicit).absolute()
    else:
        local = os.environ.get('LOCALAPPDATA', '').strip()
        root = os.environ.get('RFQ_LOCAL_DATA_DIR', '').strip()
        if not root and not local:
            raise UpdateError('The RFQ local data folder is unavailable.')
        path = (Path(root) if root else Path(local)/'PETRONAS/RFQPlatform')/'rfq_platform.db'
    if (not path.is_absolute() or str(path).startswith(('\\\\', '//'))
            or any(part.lower().startswith('onedrive') for part in path.parts)):
        raise UpdateError('Use the private local Operator database, outside OneDrive.')
    if path.name.lower() == 'rfq_viewer.db':
        raise UpdateError('Run this update on the Operator laptop.')
    for part in (path, *path.parents):
        details = part.lstat() if part.exists() else None
        if part.is_symlink() or (details is not None and getattr(details, 'st_file_attributes', 0) & getattr(stat, 'FILE_ATTRIBUTE_REPARSE_POINT', 0x400)):
            raise UpdateError('The local data path must not use linked folders.')
    if not path.is_file():
        raise UpdateError('The Operator database was not found. Start RFQ once on this laptop, then close it and retry.')
    return path.resolve(strict=True)


def server_running(port):
    try:
        with socket.socket() as probe:
            probe.settimeout(3)
            result = probe.connect_ex(('127.0.0.1', port))
    except OSError:
        raise UpdateError('Could not confirm RFQ is closed. Check local connection access, then retry.') from None
    if result == 0:
        return True
    if result in {errno.ECONNREFUSED, 10061}:
        return False
    raise UpdateError('Could not confirm RFQ is closed. Check local connection access, then retry.')


def heads(db):
    return [tuple(row) for row in db.execute('SELECT session_id,active_revision_id,row_version,deleted_at '
                                           'FROM rfq_sessions ORDER BY session_id')]


def plan(db, scope, app):
    if app.read_schema(db) != app.schema:
        raise UpdateError('Update the RFQ application first. The database version does not match this updater.')
    writer = app.revisions.RevisionRepositoryMixin()
    writer.enable_flexible_structures = True
    selection = {row['session_id']:row['active_revision_id'] for row in db.execute(
        'SELECT session_id,active_revision_id FROM rfq_sessions WHERE deleted_at IS NULL')}
    pending = []
    counts = dict(matched_rfqs=0, missing_rfqs=0, existing_scores=0, unavailable_scores=0, scores=0)
    for target in scope['targets']:
        row = db.execute('SELECT * FROM rfq_sessions WHERE session_id=? AND deleted_at IS NULL', (target['session_id'],)).fetchone()
        if not row:
            counts['missing_rfqs'] += 1
            continue
        if (row['exercise_date'], row['exercise_sequence']) != (target['date'], target['exercise_sequence']):
            raise UpdateError('An RFQ identity differs from the reviewed update. No changes were made.')
        counts['matched_rfqs'] += 1
        original = app.revisions.revision_payload(db, row, allow_flexible=True)
        if original['session'].get('structure_schema_version') != 2:
            raise UpdateError('A reviewed RFQ has a different structure type. No changes were made.')
        ratings = original['insight_ratings']
        panel = original['session']['counterparty_snapshot']
        missing = [cp for cp in target['cp_codes'] if cp not in ratings and cp in panel]
        counts['existing_scores'] += sum(cp in ratings for cp in target['cp_codes'])
        counts['unavailable_scores'] += sum(cp not in ratings and cp not in panel for cp in target['cp_codes'])
        inherited = writer._inherit_ratings(db, original['session'], missing, revision_selection=selection) if missing else {}
        fill = {}
        for cp in missing:
            value = inherited.get(cp)
            if value is None:
                counts['unavailable_scores'] += 1
                continue
            if not Decimal(str(value['score'])).is_finite():
                raise UpdateError('An earlier Insight score is invalid. No changes were made.')
            fill[cp] = value
        if fill:
            updated = deepcopy(original)
            updated['insight_ratings'].update(fill)
            updated['business'] = app.revisions.business_payload(updated['session'], updated['approved_cps'], updated['insight_ratings'])
            pending.append(dict(session_id=row['session_id'], original=original, updated=updated, fill=fill))
            counts['scores'] += len(fill)
    if not counts['matched_rfqs']:
        raise UpdateError('This database does not contain the reviewed RFQs. No changes were made.')
    counts['rfqs'] = len(pending)
    return pending, counts


def read_connection(path):
    db = sqlite3.connect(path.as_uri()+'?mode=ro', uri=True, timeout=10)
    db.row_factory = sqlite3.Row
    db.execute('PRAGMA query_only=ON')
    return db


def run_update(path, scope, app, *, apply=False, port=8080):
    if apply and server_running(port):
        raise UpdateError('Close the RFQ server with Ctrl+C, then run this update again.')
    with closing(read_connection(path)) as reader:
        reader.execute('BEGIN')
        before_heads = heads(reader)
        pending, counts = plan(reader, scope, app)
        if not apply or not pending:
            return dict(counts, applied=False, backup=None)
        backup_directory = path.parent/'migration-backups'
        backup_directory.mkdir(exist_ok=True)
        backup = backup_directory/('before-insight-update-'+uuid.uuid4().hex+'.sqlite')
        with closing(sqlite3.connect(backup)) as saved:
            reader.backup(saved)
            if saved.execute('PRAGMA quick_check').fetchone()[0] != 'ok' or saved.execute('PRAGMA foreign_key_check').fetchone():
                raise UpdateError('The backup did not pass validation. No scores were changed.')
            if heads(saved) != before_heads:
                raise UpdateError('The backup differs from the database. No scores were changed.')

    writer = app.revisions.RevisionRepositoryMixin()
    writer.enable_flexible_structures = True
    with closing(sqlite3.connect(path, timeout=10)) as db:
        db.row_factory = sqlite3.Row
        db.execute('PRAGMA foreign_keys=ON')
        try:
            db.execute('BEGIN IMMEDIATE')
            if heads(db) != before_heads:
                raise UpdateError('RFQ data changed while preparing the update. Close RFQ and retry.')
            pending, counts = plan(db, scope, app)
            changed = set()
            for target in pending:
                original, updated = target['original'], target['updated']
                if updated['session'] != original['session'] or updated['approved_cps'] != original['approved_cps']:
                    raise UpdateError('RFQ preservation check failed. No scores were changed.')
                revision = writer._append_revision(db, target['session_id'], updated, reason='Fill missing Market Insight scores')
                persisted = json.loads(db.execute('SELECT snapshot_json FROM rfq_revisions WHERE revision_id=?', (revision,)).fetchone()[0])
                if (persisted['session'] != original['session'] or persisted['approved_cps'] != original['approved_cps']
                        or any(persisted['insight_ratings'].get(cp) != rating for cp,rating in original['insight_ratings'].items())):
                    raise UpdateError('RFQ preservation check failed. No scores were changed.')
                changed.add(target['session_id'])
            after_heads = heads(db)
            if len(after_heads) != len(before_heads) or [row for row in after_heads if row[0] not in changed] != [row for row in before_heads if row[0] not in changed]:
                raise UpdateError('An unrelated RFQ changed. The update was cancelled.')
            result = dict(counts, applied=True, backup=str(backup))
            db.execute('INSERT INTO audit_events(event_type,entity_type,entity_id,payload_json,created_at) VALUES(?,?,?,?,?)',
                ('missing_insights_updated', 'insight_update', uuid.uuid4().hex,
                 app.revisions.encode(dict(result, scope_sha256=SCOPE_SHA256, session_ids=sorted(changed))), app.revisions.utcnow()))
            if db.execute('PRAGMA foreign_key_check').fetchone():
                raise UpdateError('Database validation failed. The score update was rolled back.')
            db.commit()
            return result
        except BaseException:
            db.rollback()
            raise


def main(argv=None):
    parser = argparse.ArgumentParser(description='Fill reviewed missing Market Insight scores; preserve all existing RFQs and scores.')
    action = parser.add_mutually_exclusive_group()
    action.add_argument('--apply', action='store_true')
    action.add_argument('--check', action='store_true')
    parser.add_argument('--database', type=Path)
    args = parser.parse_args(argv)
    result = None
    try:
        folder = Path(__file__).absolute().parent
        scope = read_scope(folder)
        path = database_path(args.database)
        print('Checking local Insight scores...', flush=True)
        with application(folder) as app:
            result = run_update(path, scope, app, apply=args.apply, port=int(os.environ.get('RFQ_PORT', '8080')))
        if result['applied']:
            print(f"Updated {result['scores']} missing scores across {result['rfqs']} RFQs. Existing RFQs and scores were preserved.")
            print('Backup: '+result['backup'])
        elif result['scores']:
            print(f"Ready: {result['scores']} missing scores across {result['rfqs']} RFQs. No data changed.")
        else:
            print('No update needed. Existing scores were preserved.')
        if result['missing_rfqs'] or result['unavailable_scores']:
            print(f"Unchanged: {result['missing_rfqs']} RFQs were not found; {result['unavailable_scores']} scores could not be matched locally.")
        return 0
    except UpdateError as error:
        print(str(error), file=sys.stderr)
    except KeyboardInterrupt:
        print('Update interrupted. Run it again; already-filled scores are preserved.', file=sys.stderr)
    except Exception:
        if result and result['applied']:
            print(f"Updated {result['scores']} missing scores. Backup: {result['backup']}")
            return 0
        print('The score update could not be completed. Keep the complete update files together and check local-folder access. No score update was committed.', file=sys.stderr)
    return 2


if __name__ == '__main__':
    raise SystemExit(main())
