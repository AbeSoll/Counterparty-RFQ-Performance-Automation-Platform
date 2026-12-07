"""Authenticated department workspace with host-side Bloomberg API retrieval."""
import argparse
import errno
import getpass
import importlib.util
import json
import os
import shutil
import socket
import sqlite3
from contextlib import closing, contextmanager, ExitStack
from datetime import datetime, timezone
from pathlib import Path
import sys
import tempfile
from urllib.parse import urlsplit
import uuid

from rfq_platform.infrastructure.department_access import (
    DepartmentAccess, DepartmentApplication, load_users, public_origin, save_user,
)
from runtime_launcher import LauncherError


def department_directory():
    base = os.environ.get('LOCALAPPDATA', '').strip()
    if not base:
        raise ValueError('LOCALAPPDATA is unavailable. Use a local Windows account for the department preview.')
    return Path(base) / 'PETRONAS' / 'RFQPlatform' / 'department-preview'


@contextmanager
def department_runtime_lock(root):
    """Exclude another server or data activation even before the port is bound."""
    root = validate_storage(root)
    root.mkdir(parents=True, exist_ok=True)
    stream = (root / 'runtime.lock').open('a+b')
    acquired = False
    try:
        if not stream.seek(0, 2):
            stream.write(b'0')
            stream.flush()
        stream.seek(0)
        try:
            if os.name == 'nt':
                import msvcrt
                msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
            acquired = True
        except OSError:
            raise ValueError('Department data is in use. Stop the department server before activating data or starting another copy.') from None
        yield
    finally:
        if acquired:
            stream.seek(0)
            if os.name == 'nt':
                msvcrt.locking(stream.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                fcntl.flock(stream, fcntl.LOCK_UN)
        stream.close()


def validate_storage(root):
    """Inspect original path components before resolving any writable destination."""
    root = Path(root).absolute()
    from runtime_paths import _reject_network_root, _reject_linked_ancestors, _reject_location, ROOT
    _reject_network_root(root)
    _reject_linked_ancestors(root)
    root = root.resolve()
    protected = [Path(value).resolve() for key, value in os.environ.items() if key.startswith('OneDrive') and value]
    _reject_location(root, ROOT.resolve(), protected)
    # This directory is intentionally different from the primary Operator root.
    primary = Path(os.environ.get('LOCALAPPDATA', str(root.parent))) / 'PETRONAS' / 'RFQPlatform'
    if root == primary.resolve() or not root.name == 'department-preview':
        raise ValueError('Use the separate department-preview data directory.')
    for relative in ('accounts.json', 'website.json', 'rfq_department.db',
                     'rfq_department.db-wal', 'rfq_department.db-shm', 'rfq_department.db-journal',
                     'sessions', 'exports', 'workbooks', 'workbooks/department.xlsx', 'config'):
        destination = root / relative
        _reject_linked_ancestors(destination)
        if not destination.resolve().is_relative_to(root):
            raise ValueError('Department storage must stay in its separate local directory.')
        if destination.is_file() and destination.stat().st_nlink > 1:
            raise ValueError('Department storage cannot use files linked to another location.')
    # Backups and export leaves must be checked too, without traversing a linked
    # directory first. No file content is read by this inventory.
    pending = [root] if root.exists() else []
    while pending:
        directory = pending.pop()
        with os.scandir(directory) as entries:
            for entry in entries:
                path = Path(entry.path)
                _reject_linked_ancestors(path)
                if entry.is_dir(follow_symlinks=False):
                    pending.append(path)
                elif path.stat().st_nlink > 1:
                    raise ValueError('Department storage cannot use files linked to another location.')
    return root


def configure_storage(root):
    """Override every writable/integration path before importing the local controller."""
    root = validate_storage(root)
    from runtime_paths import _reject_linked_ancestors
    host_config = root.parent / 'config'
    for name in ('bloomberg.json', 'bloomberg-bop.json'):
        _reject_linked_ancestors(host_config / name)
    values = {
        'RFQ_LOCAL_DATA_DIR': str(root),
        'RFQ_DB_PATH': str(root / 'rfq_department.db'),
        'RFQ_SESSION_BACKUP_DIR': str(root / 'sessions'),
        'RFQ_EXPORT_DIR': str(root / 'exports'),
        'RFQ_MASTER_WORKBOOK_PATH': str(root / 'workbooks' / 'department.xlsx'),
        'RFQ_BLOOMBERG_CONFIG': str(host_config / 'bloomberg.json'),
        'RFQ_BOP_API_CONFIG': str(host_config / 'bloomberg-bop.json'),
        'RFQ_OVML_CONFIG_DIR': str(root / 'config'),
        'RFQ_ONEDRIVE_PUBLISH': '0', 'RFQ_ONEDRIVE_STATE_DIR': '',
        'RFQ_VIEWER_MODE': '0', 'RFQ_ENABLE_WORKBOOK_IMPORT': '0',
        'RFQ_DEPARTMENT_PREVIEW': '1', 'RFQ_BIND_HOST': '127.0.0.1',
        'RFQ_PORT': '8081', 'RFQ_ALLOWED_ORIGIN': '',
        'PYTHONDONTWRITEBYTECODE': '1',
    }
    os.environ.update(values)
    root.mkdir(parents=True, exist_ok=True, mode=0o700)
    return root


def website_settings(root):
    settings = Path(root) / 'website.json'
    try:
        configured = json.loads(settings.read_text(encoding='utf-8')) if settings.is_file() else {}
        if not isinstance(configured, dict) or configured.get('data_mode', 'isolated') not in ('isolated', 'primary'):
            raise ValueError
        shared = configured.get('shared_state_dir')
        if shared is not None and (not isinstance(shared, str) or not shared.strip()):
            raise ValueError
        return configured
    except (ValueError, UnicodeError):
        raise ValueError('The department website settings could not be read. Review the local setup.') from None


def validate_primary_storage(root):
    """Validate the adjacent live root and every existing writable leaf before use."""
    from runtime_launcher import WORKBOOK_NAME
    from runtime_paths import _reject_network_root, _reject_linked_ancestors, _reject_location, ROOT
    primary = validate_storage(root).parent
    _reject_network_root(primary)
    _reject_linked_ancestors(primary)
    protected = [Path(value).resolve() for key, value in os.environ.items()
                 if key.casefold().startswith('onedrive') and value]
    _reject_location(primary, ROOT.resolve(), protected)
    destinations = [primary / ('rfq_platform.db' + suffix) for suffix in ('', '-wal', '-shm', '-journal')]
    destinations += [primary / name for name in (
        'sessions', 'exports', 'workbooks', 'workbooks/' + WORKBOOK_NAME,
        'workbook_sources', 'config', 'snapshot-tmp', 'migration-backups', 'bbg-capture',
    )]
    pending = list(destinations)
    while pending:
        path = pending.pop()
        _reject_linked_ancestors(path)
        if not path.resolve().is_relative_to(primary):
            raise ValueError('Primary storage must stay inside its local data directory.')
        if path.is_dir():
            with os.scandir(path) as entries:
                pending.extend(Path(entry.path) for entry in entries)
        elif path.exists() and path.stat().st_nlink > 1:
            raise ValueError('Primary storage cannot use files linked to another location.')
    database = primary / 'rfq_platform.db'
    if not database.is_file() or not database.stat().st_size:
        raise ValueError('The primary RFQ database is missing or empty. Review the local primary setup before sharing data.')
    return primary


def validate_shared_directory(value, primary):
    """An explicit snapshot destination is separate from live data; never auto-detect it."""
    from runtime_paths import _reject_network_root, _reject_linked_ancestors, ROOT
    shared = Path(value).expanduser()
    if not shared.is_absolute():
        raise ValueError('The shared snapshot directory must be an absolute path.')
    _reject_network_root(shared)
    _reject_linked_ancestors(shared)
    shared = shared.resolve()
    release = ROOT.resolve()
    # A source checkout may publish explicit test/distribution snapshots in dist.
    # Marked releases, including packaged releases nested in source dist, stay protected.
    source_dist = shared.is_relative_to(release / 'dist') and not any(
        (ancestor / 'runtime-release.json').exists()
        for ancestor in (shared, *shared.parents) if ancestor.is_relative_to(release)
    )
    if (shared.is_relative_to(primary) or primary.is_relative_to(shared)
            or (shared.is_relative_to(release) and not source_dist) or release.is_relative_to(shared)):
        raise ValueError('Keep the shared snapshot directory separate from live data and the runtime release.')
    for path in (shared, shared / 'latest.json', shared / 'snapshots'):
        _reject_linked_ancestors(path)
        if path.is_file() and path.stat().st_nlink > 1:
            raise ValueError('Shared snapshot storage cannot use linked files.')
    if shared.exists() and not shared.is_dir():
        raise ValueError('The shared snapshot destination must be a directory.')
    return shared


def configure_primary_storage(root, configured):
    from runtime_launcher import WORKBOOK_NAME
    primary = validate_primary_storage(root)
    shared = configured.get('shared_state_dir')
    shared = validate_shared_directory(shared, primary) if shared else None
    values = {
        'RFQ_LOCAL_DATA_DIR': str(primary),
        'RFQ_DB_PATH': str(primary / 'rfq_platform.db'),
        'RFQ_SESSION_BACKUP_DIR': str(primary / 'sessions'),
        'RFQ_EXPORT_DIR': str(primary / 'exports'),
        'RFQ_MASTER_WORKBOOK_PATH': str(primary / 'workbooks' / WORKBOOK_NAME),
        'RFQ_BLOOMBERG_CONFIG': str(primary / 'config' / 'bloomberg.json'),
        'RFQ_BOP_API_CONFIG': str(primary / 'config' / 'bloomberg-bop.json'),
        'RFQ_OVML_CONFIG_DIR': str(primary / 'config'),
        'RFQ_DEPARTMENT_PRIMARY': '1', 'RFQ_DEPARTMENT_PREVIEW': '1',
        'RFQ_ONEDRIVE_PUBLISH': '1' if shared else '0',
        'RFQ_ONEDRIVE_STATE_DIR': str(shared) if shared else '',
        'RFQ_ONEDRIVE_ALLOW_TAKEOVER': '0', 'RFQ_ONEDRIVE_WRITER_ID': '',
        'RFQ_ONEDRIVE_SNAPSHOT_SECONDS': '30',
        'RFQ_VIEWER_MODE': '0', 'RFQ_ENABLE_WORKBOOK_IMPORT': '0',
        'RFQ_EXPORT_TEMPLATE': '', 'RFQ_FLEXIBLE_EXPORT_TEMPLATE': '',
        'RFQ_BIND_HOST': '127.0.0.1', 'RFQ_PORT': '8081', 'RFQ_ALLOWED_ORIGIN': '',
        'PYTHONDONTWRITEBYTECODE': '1',
    }
    os.environ.update(values)
    return primary


def save_website_settings(root, configured):
    """Caller holds the department lock; retain the previous bytes before atomic replacement."""
    root = validate_storage(root)
    root.mkdir(parents=True, exist_ok=True)
    settings = root / 'website.json'
    previous = settings.read_bytes() if settings.exists() else None
    if previous is not None and json.loads(previous) == configured:
        return
    if previous is not None:
        stamp = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')
        backup = root / ('website.json.' + stamp + '-' + uuid.uuid4().hex + '.bak')
        with backup.open('xb') as stream:
            stream.write(previous)
            stream.flush()
            os.fsync(stream.fileno())
    descriptor, filename = tempfile.mkstemp(prefix='.website-', suffix='.tmp', dir=root)
    pending = Path(filename)
    try:
        with os.fdopen(descriptor, 'w', encoding='utf-8') as stream:
            json.dump(configured, stream, indent=2)
            stream.write('\n')
            stream.flush()
            os.fsync(stream.fileno())
        pending.replace(settings)
    finally:
        pending.unlink(missing_ok=True)


def current_session_contents(database):
    """Compare disposable SQLite copies, including WAL, without opening live DBs in SQLite."""
    from workbook_import.review import load_catalogue
    from workbook_import.fingerprint import content_hash
    from workbook_import.models import ImportFailure
    from rfq_platform.domain.structure_snapshot import flexible_content_hash
    from rfq_platform.infrastructure.schema import read_schema_version, require_supported_schema
    family = [Path(str(database) + suffix) for suffix in ('', '-wal', '-journal')]

    def signature():
        result = []
        for path in family:
            details = path.stat() if path.exists() else None
            result.append((path.name, (details.st_dev, details.st_ino, details.st_size,
                                      details.st_mtime_ns, details.st_ctime_ns) if details else None))
        return result

    if not database.exists():
        if any(path.exists() for path in family[1:]) or Path(str(database) + '-shm').exists():
            raise ValueError('Department database files need review before sharing data.')
        return {}
    try:
        with tempfile.TemporaryDirectory(prefix='rfq-department-compare-') as folder:
            before = signature()
            copied = Path(folder) / database.name
            for path in family:
                if path.exists():
                    shutil.copyfile(path, Path(folder) / path.name)
            if before != signature():
                raise ValueError('RFQ data changed during verification. Stop the writer and retry sharing data.')
            with closing(sqlite3.connect(copied.as_uri() + '?mode=ro', uri=True)) as db:
                if db.execute('PRAGMA quick_check').fetchall() != [('ok',)] or db.execute('PRAGMA foreign_key_check').fetchone():
                    raise ValueError('RFQ data integrity needs review before sharing data.')
                require_supported_schema(read_schema_version(db))
                columns = {row[1] for row in db.execute('PRAGMA table_info(rfq_sessions)')}
                if not {'session_id', 'session_json', 'deleted_at', 'exercise_sequence', 'saved_at'}.issubset(columns):
                    raise ValueError('RFQ data could not be compared safely. Review the database schema.')
                if 'active_revision_id' in columns and db.execute('''SELECT 1 FROM rfq_sessions s
                        LEFT JOIN rfq_revisions r ON r.revision_id=s.active_revision_id AND r.session_id=s.session_id
                        WHERE s.deleted_at IS NULL AND r.revision_id IS NULL LIMIT 1''').fetchone():
                    raise ValueError('An active RFQ revision is missing. Review the database before sharing data.')
            contents = {}
            for entry in load_catalogue(copied):
                if not entry['deleted']:
                    business = entry['snapshot']
                    digest = flexible_content_hash({'business': business}) if 'session' in business else content_hash(business)
                    contents[(entry['session_id'], entry['date'], entry['exercise_sequence'])] = digest
            return contents
    except (sqlite3.Error, ImportFailure, KeyError, TypeError):
        raise ValueError('RFQ data could not be compared safely. No database or website settings were changed.') from None


def share_primary_data(root, configured, shared_dir=None):
    with department_runtime_lock(root):
        primary = validate_primary_storage(root)
        try:
            from host_runtime import primary_writer_lock
        except ImportError:
            raise ValueError('Primary data sharing requires the updated host runtime. Restore the complete application before opting in.') from None
        with primary_writer_lock(primary):
            updated = {**configured, **website_settings(root),
                       'origin': configured['origin'], 'data_mode': 'primary'}
            shared = shared_dir if shared_dir is not None else updated.get('shared_state_dir')
            if shared is not None:
                updated['shared_state_dir'] = str(validate_shared_directory(shared, primary))
            department_contents = current_session_contents(root / 'rfq_department.db')
            primary_contents = current_session_contents(primary / 'rfq_platform.db')
            if any(primary_contents.get(key) != digest for key, digest in department_contents.items()):
                raise ValueError('Department contains active RFQs or edits absent from the current primary data. '
                                 'Sharing was refused. Reconcile those records separately; no database or website settings were changed.')
            save_website_settings(root, updated)
    return updated


def create_application(root, origin, configured=None):
    origin = public_origin(origin)
    # Importing a controller already attached to Operator storage is forbidden.
    if 'web_app' in sys.modules:
        raise ValueError('Start department access in its own process.')
    configured = website_settings(validate_storage(root)) if configured is None else configured
    if configured.get('data_mode') == 'primary':
        configure_primary_storage(root, configured)
    else:
        configure_storage(root)
    access = DepartmentAccess(Path(root) / 'accounts.json')
    import web_app
    web_app.ALLOWED_ORIGIN = origin
    return DepartmentApplication(web_app, access, origin)


@contextmanager
def primary_snapshot_publisher(primary, configured):
    shared = configured.get('shared_state_dir')
    if not shared:
        yield
        return
    from onedrive_state import OneDriveSnapshotPublisher
    publisher = None
    started = False

    def publish():
        result = publisher.publish_if_changed(force=True)
        if result.get('status') not in ('published', 'content_unchanged', 'unchanged', 'writer_handover_completed'):
            raise ValueError('The snapshot publisher did not confirm a completed snapshot.')

    try:
        try:
            publisher = OneDriveSnapshotPublisher(primary / 'rfq_platform.db', Path(shared))
            publish()
            publisher.start()
            started = True
        except Exception:
            raise ValueError('OneDrive snapshot publishing could not start. Review the configured destination and writer ownership before retrying.') from None
        yield
    finally:
        if publisher is not None:
            try:
                publisher.stop(publish_final=False)
                if started:
                    publish()
            except Exception:
                raise ValueError('The final OneDrive snapshot could not be confirmed. Local RFQ data is retained; review publishing before relying on the shared copy.') from None


def _listen_address_available(host, port):
    """True when this machine can bind host:port (False for a stale LAN IP)."""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
            probe.bind((host, port))
        return True
    except OSError as exc:
        # WSAEADDRNOTAVAIL (10049) / EADDRNOTAVAIL: the IP is not on any adapter now.
        # A port that is merely busy is left for the server to report.
        return not (exc.errno in (errno.EADDRNOTAVAIL, 10049, 99, 49) or getattr(exc, 'winerror', None) == 10049)


def resolve_serving_origin(origin):
    """Fall back to localhost for this run when the saved LAN IP is no longer local."""
    address = urlsplit(origin)
    if address.scheme != 'http' or address.hostname in (None, 'localhost', '127.0.0.1'):
        return origin
    port = address.port or 8081
    if _listen_address_available(address.hostname, port):
        return origin
    fallback = f'http://127.0.0.1:{port}'
    print(f'Warning: saved address {origin} is not on this computer right now (IP changed or different network).')
    print(f'Starting on {fallback} for this run only. Saved settings were not changed.')
    print('To share on the LAN again, run: python -B department_server.py --lan')
    return fallback


def serve_department(root, origin):
    from waitress import serve
    origin = resolve_serving_origin(origin)
    with department_runtime_lock(root), ExitStack() as runtime:
        configured = website_settings(root)
        if configured.get('data_mode') == 'primary':
            primary = validate_primary_storage(root)
            try:
                from host_runtime import primary_writer_lock, local_department_entry
            except ImportError:
                raise ValueError('Primary department hosting requires the updated host runtime. Restore the complete application before starting.') from None
            runtime.enter_context(primary_writer_lock(primary))
            application = create_application(root, origin, configured)
            runtime.enter_context(local_department_entry(application.web, origin))
            runtime.enter_context(primary_snapshot_publisher(primary, configured))
        else:
            application = create_application(root, origin)
        address = urlsplit(origin)
        # HTTPS deployments terminate TLS at the existing local reverse proxy.
        # Direct LAN mode binds the explicitly configured private host only.
        host = address.hostname if address.scheme == 'http' else '127.0.0.1'
        port = (address.port or 8081) if address.scheme == 'http' else 8081
        if host == 'localhost':
            host = '127.0.0.1'
        print('RFQ department workspace')
        print('Website: ' + origin)
        print('Bloomberg API requests run on this host. Keep Bloomberg signed in.')
        print('Keep this window open. Stop with Ctrl+C.')
        serve(application, listen=f'{host}:{port}', threads=8,
              trusted_proxy='127.0.0.1', trusted_proxy_headers={'x-forwarded-proto'},
              clear_untrusted_proxy_headers=True,
              max_request_body_size=26 * 1024 * 1024, max_request_header_size=32768,
              channel_timeout=180, ident='RFQ')
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(description='Department workspace; API prices are fetched on this host.')
    action = parser.add_mutually_exclusive_group()
    action.add_argument('--add-user', metavar='USERNAME', help='Create or reset a local department account.')
    action.add_argument('--setup', action='store_true', help='Set up a preview account and the department website address.')
    parser.add_argument('--role', choices=('operator', 'viewer'), default='viewer')
    parser.add_argument('--origin', help='Website origin. Shared access requires an HTTPS reverse proxy.')
    action.add_argument('--check', action='store_true', help='Check prerequisites without opening RFQ records or starting a service.')
    action.add_argument('--prepare-data', action='store_true', help='Prepare a verified local copy of Operator records; do not activate it.')
    action.add_argument('--activate-data', action='store_true', help='Activate a verified copy of Operator records into the department workspace.')
    action.add_argument('--lan', action='store_true', help='Configure and show the LAN website origin using this machine hostname or IP.')
    action.add_argument('--share-data', action='store_true', help='Opt in to the adjacent live primary RFQ database without copying or merging records.')
    parser.add_argument('--shared-dir', metavar='PATH', help='Explicit snapshot publishing destination; requires --share-data.')
    args = parser.parse_args(argv)
    if args.shared_dir is not None and not args.share_data:
        parser.error('--shared-dir is only valid with --share-data')
    try:
        release = Path(__file__).resolve().parent
        if (release / 'runtime-release.json').is_file():
            from runtime_launcher import verify_release
            verify_release(release, allow_source_caches=True)
        root = validate_storage(department_directory())
        if args.prepare_data:
            # Never silently copy a default database when Operator was configured
            # to use a different one. Custom-path cutovers require explicit review.
            for setting, expected in (
                ('RFQ_DB_PATH', root.parent / 'rfq_platform.db'),
                ('RFQ_LOCAL_DATA_DIR', root.parent),
            ):
                configured_path = os.environ.get(setting, '').strip()
                if configured_path and Path(configured_path).absolute() != expected.absolute():
                    raise ValueError('Operator uses a custom data location. Review that location before preparing department data.')
            from department_transfer import prepare
            from onedrive_state import OneDriveStateError
            try:
                candidate, report = prepare(root.parent, root)
            except (sqlite3.Error, OneDriveStateError):
                raise ValueError('RFQ data could not be verified. No active records were changed. Contact support.') from None
            print(f"Prepared {report['rfq_count']} RFQs and {report['source_count']} source workbooks.")
            print('Verified copy: ' + str(candidate))
            print('Not activated. Continue using Operator for live work. This copy will need a freshness check before cutover.')
            return 0
        if args.activate_data:
            for setting, expected in (
                ('RFQ_DB_PATH', root.parent / 'rfq_platform.db'),
                ('RFQ_LOCAL_DATA_DIR', root.parent),
            ):
                configured_path = os.environ.get(setting, '').strip()
                if configured_path and Path(configured_path).absolute() != expected.absolute():
                    raise ValueError('Operator uses a custom data location. Review that location before activating department data.')
            from department_transfer import activate
            from onedrive_state import OneDriveStateError
            try:
                record = activate(root.parent, root)
            except (sqlite3.Error, OneDriveStateError):
                raise ValueError('Department activation did not complete. Review the local backup before retrying.') from None
            print(f"Successfully activated {record['rfq_count']} RFQs and {record['source_count']} source workbooks into department workspace.")
            print('Previous department data backed up to: ' + record['backup'])
            return 0
        accounts = root / 'accounts.json'
        configured = website_settings(root)
        origin = public_origin(args.origin or configured.get('origin', 'http://127.0.0.1:8081'))
        if args.share_data:
            updated = share_primary_data(root, {**configured, 'origin': origin}, args.shared_dir)
            print('Department primary data mode saved. The department website will use the live primary RFQ database.')
            print('Snapshot publishing destination: ' + updated['shared_state_dir'] if updated.get('shared_state_dir')
                  else 'Snapshot publishing is disabled until an explicit shared directory is configured.')
            print('No active database was changed, replaced or merged. Restart department access to use this configuration.')
            return 0
        if args.setup:
            username = input('Department username: ').strip()
            role = input('Access [viewer/operator]: ').strip().lower()
            origin = public_origin(input('Website address [' + origin + ']: ').strip() or origin)
            password = getpass.getpass('New password (at least 12 characters): ')
            if password != getpass.getpass('Repeat password: '):
                raise ValueError('The passwords do not match. No account was changed.')
            save_user(accounts, username, password, role)
            root.mkdir(parents=True, exist_ok=True)
            origin = public_origin(origin)
            with department_runtime_lock(root):
                save_website_settings(root, {**website_settings(root), 'origin': origin})
            print('Department preview setup saved. Primary RFQ data and Bloomberg setup were not changed.')
            return 0
        if args.lan:
            import socket
            hostname = socket.gethostname()
            lan_ip = socket.gethostbyname(hostname)
            origin = public_origin(f'http://{lan_ip}:8081')
            root.mkdir(parents=True, exist_ok=True)
            with department_runtime_lock(root):
                save_website_settings(root, {**website_settings(root), 'origin': origin})
            print(f'Configured department origin for corporate LAN: {origin} (Hostname: {hostname})')
            print('Start the department server, then open this link from another corporate laptop.')
            return 0
        if args.add_user:
            password = getpass.getpass('New password (at least 12 characters): ')
            if password != getpass.getpass('Repeat password: '):
                raise ValueError('The passwords do not match. No account was changed.')
            save_user(accounts, args.add_user, password, args.role)
            print('Department account saved. The primary RFQ database was not changed.')
            return 0
        if importlib.util.find_spec('waitress') is None:
            raise ValueError('Department server is not installed. Run python -B -m pip install waitress==3.0.2.')
        users = load_users(accounts)
        if not users:
            raise ValueError('Create a department account first using --add-user USERNAME --role operator.')
        if args.check:
            print('Department accounts and server dependency verified. No server started or RFQ records opened.')
            return 0
        return serve_department(root, origin)
    except (ValueError, OSError, LauncherError) as error:
        print('Error: ' + str(error))
        return 2
    except KeyboardInterrupt:
        print('\nDepartment preview stopped.')
        return 0


if __name__ == '__main__':
    sys.dont_write_bytecode = True
    raise SystemExit(main())
