"""Authenticated department workspace with host-side Bloomberg API retrieval."""
import argparse
import getpass
import importlib.util
import json
import os
import sqlite3
from contextlib import contextmanager
from pathlib import Path
import sys
from urllib.parse import urlsplit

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


def create_application(root, origin):
    origin = public_origin(origin)
    # Importing a controller already attached to Operator storage is forbidden.
    if 'web_app' in sys.modules:
        raise ValueError('Start department access in its own process.')
    configure_storage(root)
    access = DepartmentAccess(Path(root) / 'accounts.json')
    import web_app
    web_app.ALLOWED_ORIGIN = origin
    return DepartmentApplication(web_app, access, origin)


def serve_department(root, origin):
    from waitress import serve
    with department_runtime_lock(root):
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
    args = parser.parse_args(argv)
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
        settings = root / 'website.json'
        try:
            configured = json.loads(settings.read_text(encoding='utf-8')) if settings.is_file() else {}
            if not isinstance(configured, dict):
                raise ValueError
        except (ValueError, UnicodeError):
            raise ValueError('The department website settings could not be read. Review the local setup.') from None
        origin = public_origin(args.origin or configured.get('origin', 'http://127.0.0.1:8081'))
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
            settings.write_text(json.dumps({'origin': origin}), encoding='utf-8')
            print('Department preview setup saved. Primary RFQ data and Bloomberg setup were not changed.')
            return 0
        if args.lan:
            import socket
            hostname = socket.gethostname()
            lan_ip = socket.gethostbyname(hostname)
            origin = public_origin(f'http://{lan_ip}:8081')
            root.mkdir(parents=True, exist_ok=True)
            settings.write_text(json.dumps({'origin': origin}), encoding='utf-8')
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
