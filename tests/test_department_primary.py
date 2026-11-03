"""Primary department opt-in proofs using disposable data and no live listeners/cloud."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, contextmanager, redirect_stdout
from copy import deepcopy
from decimal import Decimal
import io
import json
import os
from pathlib import Path
import shutil
import sqlite3
import sys
import tempfile
from types import ModuleType, SimpleNamespace
import unittest
from unittest.mock import patch

from database import SQLiteSessionRepository
import department_server as department
from runtime_launcher import WORKBOOK_NAME


class DepartmentPrimaryTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='rfq-primary-test-')
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name)
        self.primary = self.base / 'AppData' / 'PETRONAS' / 'RFQPlatform'
        self.root = self.primary / 'department-preview'
        self.root.mkdir(parents=True)
        self.shared = self.base / 'synthetic-shared-state'
        self.database = self.primary / 'rfq_platform.db'
        self.isolated = self.root / 'rfq_department.db'
        self.settings = self.root / 'website.json'
        self.accounts = self.root / 'accounts.json'
        self.accounts.write_bytes(b'SYNTHETIC ACCOUNT SENTINEL')
        self.origin = 'http://127.0.0.1:8081'
        self.enterContext(patch.dict(os.environ, {
            'LOCALAPPDATA': str(self.base / 'AppData'),
        }, clear=True))
        self.enterContext(patch('runtime_paths.ROOT', self.base / 'runtime'))
        self.enterContext(patch.object(department, 'department_directory', return_value=self.root))
        self.repo = SQLiteSessionRepository(self.database)
        self.session = {
            'session_id': '20300101-01', 'date': '2030-01-01', 'exercise_sequence': 1,
            'commodity': 'Brent (CO1)', 'rfq_t': '2030-01-01T12:00:00+08:00',
            'tenors': ['Jan31'], 'bands': ['-7'], 'bbg_benchmarks': {},
        }
        self.repo.save(self.session, {})

    def write_settings(self, **values):
        configured = {'origin': self.origin, **values}
        self.settings.write_text(json.dumps(configured), encoding='utf-8')
        return configured

    def command(self, *args):
        output = io.StringIO()
        with redirect_stdout(output):
            result = department.main(list(args))
        return result, output.getvalue()

    def data_bytes(self):
        return {str(path.relative_to(self.primary)): path.read_bytes()
                for path in self.primary.rglob('*') if path.is_file()
                and ('.db' in path.name or path.suffix == '.xlsx' or path == self.accounts)}

    def test_existing_default_remains_isolated(self):
        self.assertEqual(department.website_settings(self.root), {})
        self.assertEqual(department.configure_storage(self.root), self.root)
        self.assertEqual(os.environ['RFQ_DB_PATH'], str(self.isolated))
        self.assertEqual(os.environ['RFQ_MASTER_WORKBOOK_PATH'], str(self.root / 'workbooks' / 'department.xlsx'))
        self.assertEqual(os.environ['RFQ_OVML_CONFIG_DIR'], str(self.root / 'config'))
        self.assertEqual(os.environ['RFQ_ONEDRIVE_PUBLISH'], '0')
        self.assertNotIn('RFQ_DEPARTMENT_PRIMARY', os.environ)
        self.assertFalse(self.isolated.exists())

    def test_primary_paths_override_all_competing_inherited_settings(self):
        names = ('RFQ_LOCAL_DATA_DIR', 'RFQ_DB_PATH', 'RFQ_SESSION_BACKUP_DIR', 'RFQ_EXPORT_DIR',
                 'RFQ_MASTER_WORKBOOK_PATH', 'RFQ_BLOOMBERG_CONFIG', 'RFQ_BOP_API_CONFIG',
                 'RFQ_OVML_CONFIG_DIR', 'RFQ_ONEDRIVE_STATE_DIR', 'RFQ_ONEDRIVE_WRITER_ID',
                 'RFQ_ONEDRIVE_SNAPSHOT_SECONDS', 'RFQ_EXPORT_TEMPLATE', 'RFQ_FLEXIBLE_EXPORT_TEMPLATE')
        os.environ.update({key: str(self.base / 'inherited-elsewhere') for key in names})
        os.environ.update(RFQ_ONEDRIVE_ALLOW_TAKEOVER='1', RFQ_VIEWER_MODE='1',
                          RFQ_ENABLE_WORKBOOK_IMPORT='1', RFQ_BIND_HOST='0.0.0.0', RFQ_PORT='9999')
        before = self.data_bytes()
        department.configure_primary_storage(self.root, {'data_mode': 'primary'})
        for name, relative in {
            'RFQ_LOCAL_DATA_DIR': '', 'RFQ_DB_PATH': 'rfq_platform.db',
            'RFQ_SESSION_BACKUP_DIR': 'sessions', 'RFQ_EXPORT_DIR': 'exports',
            'RFQ_MASTER_WORKBOOK_PATH': 'workbooks/' + WORKBOOK_NAME,
            'RFQ_BLOOMBERG_CONFIG': 'config/bloomberg.json',
            'RFQ_BOP_API_CONFIG': 'config/bloomberg-bop.json', 'RFQ_OVML_CONFIG_DIR': 'config',
        }.items():
            self.assertEqual(Path(os.environ[name]), self.primary / relative)
        for name in ('RFQ_ONEDRIVE_PUBLISH', 'RFQ_ONEDRIVE_ALLOW_TAKEOVER', 'RFQ_VIEWER_MODE', 'RFQ_ENABLE_WORKBOOK_IMPORT'):
            self.assertEqual(os.environ[name], '0')
        for name in ('RFQ_ONEDRIVE_STATE_DIR', 'RFQ_ONEDRIVE_WRITER_ID', 'RFQ_EXPORT_TEMPLATE', 'RFQ_FLEXIBLE_EXPORT_TEMPLATE'):
            self.assertEqual(os.environ[name], '')
        self.assertEqual(os.environ['RFQ_DEPARTMENT_PRIMARY'], '1')
        self.assertEqual(os.environ['RFQ_BIND_HOST'], '127.0.0.1')
        self.assertEqual(os.environ['RFQ_PORT'], '8081')
        self.assertEqual(self.data_bytes(), before)

    def test_publish_requires_persisted_explicit_destination(self):
        os.environ['RFQ_ONEDRIVE_STATE_DIR'] = str(self.base / 'inherited-cloud')
        department.configure_primary_storage(self.root, {'data_mode': 'primary'})
        self.assertEqual(os.environ['RFQ_ONEDRIVE_PUBLISH'], '0')
        department.configure_primary_storage(self.root, {'data_mode': 'primary', 'shared_state_dir': str(self.shared)})
        self.assertEqual(os.environ['RFQ_ONEDRIVE_PUBLISH'], '1')
        self.assertEqual(os.environ['RFQ_ONEDRIVE_STATE_DIR'], str(self.shared))
        self.assertFalse(self.shared.exists())

    def test_invalid_settings_fail_closed(self):
        for value in ([], {'data_mode': 'unknown'}, {'shared_state_dir': 7}, {'shared_state_dir': ''}):
            with self.subTest(value=value):
                self.settings.write_text(json.dumps(value), encoding='utf-8')
                with self.assertRaises(ValueError):
                    department.website_settings(self.root)

    def test_share_command_preserves_databases_sources_accounts_and_backs_up_settings(self):
        shutil.copyfile(self.database, self.isolated)
        for root in (self.primary, self.root):
            (root / 'workbook_sources').mkdir()
            (root / 'workbook_sources' / 'synthetic.xlsx').write_bytes(b'SYNTHETIC SOURCE')
        self.write_settings(retained_option='keep')
        previous = self.settings.read_bytes()
        before = self.data_bytes()
        result, output = self.command('--share-data', '--shared-dir', str(self.shared))
        self.assertEqual(result, 0, output)
        self.assertEqual(department.website_settings(self.root), {
            'origin': self.origin, 'retained_option': 'keep', 'data_mode': 'primary',
            'shared_state_dir': str(self.shared),
        })
        self.assertEqual(self.data_bytes(), before)
        backups = list(self.root.glob('website.json.*.bak'))
        self.assertEqual(len(backups), 1)
        self.assertEqual(backups[0].read_bytes(), previous)
        self.assertFalse(self.shared.exists())
        self.assertFalse(list(self.root.glob('.website-*.tmp')))
        self.assertEqual(self.command('--share-data')[0], 0)
        self.assertEqual(len(list(self.root.glob('website.json.*.bak'))), 1)

    def test_share_without_cloud_destination_does_not_detect_or_publish(self):
        result, output = self.command('--share-data')
        self.assertEqual(result, 0, output)
        self.assertEqual(department.website_settings(self.root), {'origin': self.origin, 'data_mode': 'primary'})
        self.assertIn('disabled', output)
        self.assertFalse(self.isolated.exists())

    def test_share_action_refuses_another_thread_primary_writer_with_or_without_shared_dir(self):
        from host_runtime import primary_writer_lock
        self.write_settings()
        previous, before = self.settings.read_bytes(), self.data_bytes()
        for arguments in (('--share-data',), ('--share-data', '--shared-dir', str(self.shared))):
            with self.subTest(arguments=arguments), primary_writer_lock(self.primary), \
                    patch.object(department, 'current_session_contents') as inspect, \
                    ThreadPoolExecutor(max_workers=1) as worker:
                result, output = worker.submit(self.command, *arguments).result(timeout=5)
                self.assertEqual(result, 2, output)
                self.assertIn('already running', output)
                inspect.assert_not_called()
            self.assertEqual(self.settings.read_bytes(), previous)
            self.assertEqual(self.data_bytes(), before)
            self.assertFalse(list(self.root.glob('website.json.*.bak')))

    def test_share_action_holds_primary_lock_through_both_inspections_and_settings_save(self):
        from host_runtime import primary_writer_lock
        inspect, save = department.current_session_contents, department.save_website_settings
        checked = []

        def competing_writer():
            with primary_writer_lock(self.primary):
                return 'unexpectedly acquired'

        with ThreadPoolExecutor(max_workers=1) as worker:
            def check_held(label):
                with self.assertRaisesRegex(ValueError, 'already running'):
                    worker.submit(competing_writer).result(timeout=5)
                checked.append(label)

            def inspect_locked(database):
                check_held(database.name)
                return inspect(database)

            def save_locked(root, configured):
                check_held('settings')
                return save(root, configured)

            with patch.object(department, 'current_session_contents', side_effect=inspect_locked), \
                    patch.object(department, 'save_website_settings', side_effect=save_locked):
                result, output = self.command('--share-data')
        self.assertEqual(result, 0, output)
        self.assertEqual(checked, ['rfq_department.db', 'rfq_platform.db', 'settings'])

    def test_unique_active_department_record_refuses_opt_in(self):
        repo = SQLiteSessionRepository(self.isolated)
        unique = {**self.session, 'session_id': '20300102-01', 'date': '2030-01-02'}
        repo.save(unique, {})
        self.write_settings()
        before, previous = self.data_bytes(), self.settings.read_bytes()
        result, output = self.command('--share-data')
        self.assertEqual(result, 2, output)
        self.assertIn('Reconcile', output)
        self.assertEqual(self.settings.read_bytes(), previous)
        self.assertEqual(self.data_bytes(), before)
        self.assertFalse(list(self.root.glob('website.json.*.bak')))

    def test_same_identity_with_a_new_department_revision_is_not_contained(self):
        shutil.copyfile(self.database, self.isolated)
        repo = SQLiteSessionRepository(self.isolated)
        changed = {**self.session, 'rfq_t': '2030-01-01T12:01:00+08:00'}
        repo.save(changed, {})
        before = self.data_bytes()
        result, output = self.command('--share-data')
        self.assertEqual(result, 2, output)
        self.assertFalse(self.settings.exists())
        self.assertEqual(self.data_bytes(), before)

    def test_old_primary_revision_is_not_current_containment(self):
        shutil.copyfile(self.database, self.isolated)
        self.repo.save({**self.session, 'rfq_t': '2030-01-01T12:02:00+08:00'}, {})
        self.assertEqual(self.command('--share-data')[0], 2)

    def test_deleted_primary_record_is_not_current_containment(self):
        shutil.copyfile(self.database, self.isolated)
        self.repo.delete(self.session['session_id'])
        self.assertEqual(self.command('--share-data')[0], 2)

    def test_semantic_comparison_ignores_revision_ids_save_times_and_json_formatting(self):
        repo = SQLiteSessionRepository(self.isolated)
        # A fresh revision has different IDs/timestamps; the RFQ content is identical.
        repo.save(deepcopy(self.session), {})
        self.assertEqual(department.current_session_contents(self.database), department.current_session_contents(self.isolated))
        self.assertEqual(self.command('--share-data')[0], 0)

    def test_exact_flexible_quotes_are_compared_without_rounding(self):
        from flexible_rfq_helpers import flexible_example
        session, responses = flexible_example()
        primary = SQLiteSessionRepository(self.database, enable_flexible_structures=True)
        isolated = SQLiteSessionRepository(self.isolated, enable_flexible_structures=True)
        primary.save(session, responses)
        isolated.save(session, responses)
        self.assertEqual(self.command('--share-data')[0], 0)
        previous = self.settings.read_bytes()
        changed = deepcopy(responses)
        quote = changed['ANZ']['quotes'][0]
        quote['net_premium'] = str(Decimal(quote['net_premium']) + Decimal('0.000000000001'))
        isolated.save(session, changed)
        before = self.data_bytes()
        self.assertEqual(self.command('--share-data')[0], 2)
        self.assertEqual(self.settings.read_bytes(), previous)
        self.assertEqual(self.data_bytes(), before)

    def test_unique_active_record_present_only_in_wal_refuses_sharing(self):
        isolated = SQLiteSessionRepository(self.isolated)
        with closing(sqlite3.connect(self.isolated)) as db:
            db.execute('PRAGMA journal_mode=WAL')
            db.execute('PRAGMA wal_autocheckpoint=0')
            isolated.save({**self.session, 'session_id': '20300102-01', 'date': '2030-01-02'}, {})
            self.assertGreater(Path(str(self.isolated) + '-wal').stat().st_size, 0)
            before = self.data_bytes()
            self.assertEqual(self.command('--share-data')[0], 2)
            self.assertEqual(self.data_bytes(), before)
            self.assertFalse(self.settings.exists())

    def test_committed_wal_records_are_compared_without_live_sidecar_changes(self):
        shutil.copyfile(self.database, self.isolated)
        with closing(sqlite3.connect(self.isolated)) as db:
            db.execute('PRAGMA journal_mode=WAL')
            db.execute('PRAGMA wal_autocheckpoint=0')
            db.execute("UPDATE rfq_sessions SET deleted_at='2030-01-03',active_revision_id=NULL")
            db.commit()
            before = self.data_bytes()
            self.assertEqual(department.current_session_contents(self.isolated), {})
            self.assertEqual(self.data_bytes(), before)

    def test_unreadable_or_unrecognized_department_database_is_not_treated_as_empty(self):
        for content in (b'not a database', b''):
            with self.subTest(content=content):
                self.isolated.write_bytes(content)
                result, output = self.command('--share-data')
                self.assertEqual(result, 2, output)
                self.assertFalse(self.settings.exists())
                self.assertEqual(self.isolated.read_bytes(), content)

    def test_linked_primary_database_sidecars_and_workbook_leaves_are_rejected(self):
        original_stat = Path.stat
        for relative in ('rfq_platform.db', 'rfq_platform.db-wal', 'rfq_platform.db-shm',
                         'rfq_platform.db-journal', 'sessions/a.json', 'exports/a.xlsx',
                         'workbook_sources/a.xlsx', 'workbooks/' + WORKBOOK_NAME, 'config/bloomberg.json'):
            with self.subTest(relative=relative):
                path = self.primary / relative
                path.parent.mkdir(parents=True, exist_ok=True)
                saved = path.read_bytes() if path.exists() else None
                if saved is None:
                    path.write_bytes(b'SYNTHETIC LINKED FILE')

                def linked_stat(candidate, *args, **kwargs):
                    details = original_stat(candidate, *args, **kwargs)
                    if candidate == path:
                        return SimpleNamespace(st_mode=details.st_mode, st_nlink=2,
                                               st_file_attributes=getattr(details, 'st_file_attributes', 0))
                    return details

                try:
                    with patch.object(Path, 'stat', linked_stat), self.assertRaises(ValueError):
                        department.configure_primary_storage(self.root, {'data_mode': 'primary'})
                finally:
                    if saved is None:
                        path.unlink()
                if saved is not None:
                    self.assertEqual(path.read_bytes(), saved)

    def test_linked_source_directory_is_rejected_before_traversal(self):
        sources = self.primary / 'workbook_sources'
        from runtime_paths import _reject_linked_ancestors

        def reject(path):
            if Path(path) == sources:
                raise ValueError('Synthetic reparse point')
            _reject_linked_ancestors(path)

        with patch('runtime_paths._reject_linked_ancestors', side_effect=reject):
            with self.assertRaisesRegex(ValueError, 'reparse'):
                department.validate_primary_storage(self.root)

    def test_primary_and_shared_path_guards_reject_unsafe_destinations(self):
        with patch('runtime_paths._reject_network_root', side_effect=ValueError('network refused')):
            with self.assertRaises(ValueError):
                department.validate_primary_storage(self.root)
        with patch.dict(os.environ, {'OneDrive': str(self.base / 'AppData')}):
            with self.assertRaises(ValueError):
                department.validate_primary_storage(self.root)
        for shared in ('relative', str(self.primary), str(self.root / 'snapshots'), str(self.base)):
            with self.subTest(shared=shared):
                self.assertEqual(self.command('--share-data', '--shared-dir', shared)[0], 2)
        self.assertFalse(self.settings.exists())

    def test_explicit_source_dist_destination_is_allowed_only_outside_marked_releases(self):
        source = self.base / 'runtime'
        source.mkdir()
        destination = source / 'dist' / 'OpenRFQ' / 'shared-state'
        self.assertEqual(department.validate_shared_directory(destination, self.primary), destination)
        result, output = self.command('--share-data', '--shared-dir', str(destination))
        self.assertEqual(result, 0, output)
        configured = department.website_settings(self.root)
        department.configure_primary_storage(self.root, configured)
        self.assertEqual(os.environ['RFQ_ONEDRIVE_STATE_DIR'], str(destination))
        self.assertEqual(os.environ['RFQ_ONEDRIVE_PUBLISH'], '1')
        self.assertFalse(destination.exists())
        for forbidden in (source, source / 'config', source / 'dist-other', source.parent):
            with self.subTest(forbidden=forbidden), self.assertRaises(ValueError):
                department.validate_shared_directory(forbidden, self.primary)
        marker = source / 'runtime-release.json'
        marker.write_text('{}', encoding='utf-8')
        with self.assertRaises(ValueError):
            department.validate_shared_directory(destination, self.primary)
        marker.unlink()
        built = source / 'dist' / 'OpenRFQ' / 'runtime'
        built.mkdir(parents=True)
        (built / 'runtime-release.json').write_text('{}', encoding='utf-8')
        for forbidden in (built, built / 'dist' / 'shared-state'):
            with self.subTest(forbidden=forbidden), self.assertRaises(ValueError):
                department.validate_shared_directory(forbidden, self.primary)

    def test_shared_directory_flag_requires_share_action(self):
        with redirect_stdout(io.StringIO()), patch('sys.stderr', io.StringIO()):
            with self.assertRaises(SystemExit) as error:
                department.main(['--shared-dir', str(self.shared), '--check'])
        self.assertEqual(error.exception.code, 2)
        self.assertFalse(self.settings.exists())

    def test_failed_atomic_replace_keeps_original_settings_and_backup(self):
        self.write_settings()
        previous = self.settings.read_bytes()
        with patch.object(Path, 'replace', side_effect=OSError('Synthetic replace failure')):
            result, output = self.command('--share-data')
        self.assertEqual(result, 2, output)
        self.assertEqual(self.settings.read_bytes(), previous)
        self.assertEqual(next(self.root.glob('website.json.*.bak')).read_bytes(), previous)
        self.assertFalse(list(self.root.glob('.website-*.tmp')))
        self.assertNotIn('primary data mode saved', output)

    def test_setup_and_lan_preserve_primary_profile_and_destination(self):
        configured = self.write_settings(data_mode='primary', shared_state_dir=str(self.shared))
        with patch('builtins.input', side_effect=['synthetic', 'operator', '']), \
                patch.object(department.getpass, 'getpass', return_value='synthetic-test-password'), \
                patch.object(department, 'save_user') as save:
            result, output = self.command('--setup')
        self.assertEqual(result, 0, output)
        save.assert_called_once()
        self.assertEqual(department.website_settings(self.root), configured)
        with patch('socket.gethostname', return_value='synthetic-host'), \
                patch('socket.gethostbyname', return_value='10.2.3.4'):
            result, output = self.command('--lan')
        self.assertEqual(result, 0, output)
        self.assertEqual(department.website_settings(self.root), {**configured, 'origin': 'http://10.2.3.4:8081'})
        self.assertEqual(self.accounts.read_bytes(), b'SYNTHETIC ACCOUNT SENTINEL')

    def test_setup_preserves_opt_in_saved_while_waiting_for_account_input(self):
        self.write_settings()

        def answer(_prompt):
            self.write_settings(data_mode='primary', shared_state_dir=str(self.shared))
            return next(answers)

        answers = iter(['synthetic', 'operator', ''])
        with patch('builtins.input', side_effect=answer), \
                patch.object(department.getpass, 'getpass', return_value='synthetic-test-password'), \
                patch.object(department, 'save_user'):
            result, output = self.command('--setup')
        self.assertEqual(result, 0, output)
        self.assertEqual(department.website_settings(self.root), {
            'origin': self.origin, 'data_mode': 'primary', 'shared_state_dir': str(self.shared),
        })

    @contextmanager
    def runtime_stubs(self, *, publishing=True, fail=None):
        events = []
        configured = self.write_settings(data_mode='primary', **({'shared_state_dir': str(self.shared)} if publishing else {}))
        host = ModuleType('host_runtime')
        web = SimpleNamespace()
        application = SimpleNamespace(web=web)

        @contextmanager
        def writer(root):
            self.assertEqual(root, self.primary)
            events.append('writer acquired')
            try:
                if fail == 'lock':
                    raise ValueError('Synthetic writer already active')
                yield
            finally:
                events.append('writer released')

        @contextmanager
        def entry(controller, origin):
            self.assertIs(controller, web)
            self.assertEqual(origin, self.origin)
            events.append('entry started')
            try:
                if fail == 'entry':
                    raise OSError('Synthetic occupied loopback')
                yield
            finally:
                events.append('entry stopped')

        class Publisher:
            def __init__(this, database, shared):
                self.assertEqual(database, self.database)
                self.assertEqual(shared, self.shared)
                this.calls = 0
                events.append('publisher created')

            def publish_if_changed(this, *, force):
                self.assertTrue(force)
                this.calls += 1
                events.append('startup snapshot' if this.calls == 1 else 'final snapshot')
                if fail == 'publish' or (fail == 'final' and this.calls > 1):
                    raise RuntimeError('Synthetic snapshot failure')
                return {'status': 'database_not_ready' if fail == 'not-ready' else 'published'}

            def start(this):
                events.append('publisher started')
                if fail == 'start':
                    raise RuntimeError('Synthetic thread start failure')

            def stop(this, *, publish_final):
                self.assertFalse(publish_final)
                events.append('publisher stopped')

        def create(*args):
            self.assertEqual(events, ['writer acquired'])
            events.append('application created')
            return application

        def serve(app, **kwargs):
            self.assertIs(app, application)
            self.assertEqual(kwargs['listen'], '127.0.0.1:8081')
            events.append('department served')
            if fail == 'serve':
                raise OSError('Synthetic server failure')
            if fail == 'interrupt':
                raise KeyboardInterrupt

        host.primary_writer_lock, host.local_department_entry = writer, entry
        waitress = ModuleType('waitress')
        waitress.serve = serve
        with patch.dict(sys.modules, {'host_runtime': host, 'waitress': waitress}), \
                patch.object(department, 'create_application', side_effect=create), \
                patch('onedrive_state.OneDriveSnapshotPublisher', Publisher), redirect_stdout(io.StringIO()):
            yield events, configured

    def test_primary_lifecycle_owns_writer_entry_and_publisher_until_final_snapshot(self):
        with self.runtime_stubs() as (events, _):
            self.assertEqual(department.serve_department(self.root, self.origin), 0)
        self.assertEqual(events, ['writer acquired', 'application created', 'entry started',
                                 'publisher created', 'startup snapshot', 'publisher started',
                                 'department served', 'publisher stopped', 'final snapshot',
                                 'entry stopped', 'writer released'])
        # Both locks were released; another synthetic server can start.
        with department.department_runtime_lock(self.root):
            pass

    def test_primary_without_destination_owns_entry_but_never_creates_publisher(self):
        with self.runtime_stubs(publishing=False) as (events, _):
            self.assertEqual(department.serve_department(self.root, self.origin), 0)
        self.assertEqual(events, ['writer acquired', 'application created', 'entry started',
                                 'department served', 'entry stopped', 'writer released'])

    def test_occupied_desktop_port_prevents_publisher_construction_or_publication(self):
        from host_runtime import primary_writer_lock
        self.write_settings(data_mode='primary', shared_state_dir=str(self.shared))
        application = SimpleNamespace(web=SimpleNamespace())
        waitress = ModuleType('waitress')
        from unittest.mock import Mock
        waitress.serve = Mock()
        with patch.dict(sys.modules, {'waitress': waitress}), \
                patch.object(department, 'create_application', return_value=application), \
                patch('host_runtime.ThreadingHTTPServer.__init__', side_effect=OSError('Synthetic occupied 8080')) as listener, \
                patch('onedrive_state.OneDriveSnapshotPublisher') as publisher, redirect_stdout(io.StringIO()):
            with self.assertRaisesRegex(ValueError, 'existing local RFQ app'):
                department.serve_department(self.root, self.origin)
        self.assertEqual(listener.call_args.args[0], ('127.0.0.1', 8080))
        publisher.assert_not_called()
        waitress.serve.assert_not_called()
        with primary_writer_lock(self.primary), department.department_runtime_lock(self.root):
            pass

    def test_lifecycle_failures_release_locks_and_do_not_report_success(self):
        for failure in ('lock', 'publish', 'not-ready', 'start', 'entry', 'serve', 'final', 'interrupt'):
            with self.subTest(failure=failure), self.runtime_stubs(fail=failure) as (events, _):
                error = KeyboardInterrupt if failure == 'interrupt' else OSError if failure in ('entry', 'serve') else ValueError
                with self.assertRaises(error):
                    department.serve_department(self.root, self.origin)
                self.assertEqual(events[-1], 'writer released')
                if failure in ('publish', 'not-ready', 'start', 'lock', 'entry'):
                    self.assertNotIn('department served', events)
                if 'publisher created' in events:
                    self.assertIn('publisher stopped', events)
                if failure == 'entry':
                    self.assertNotIn('publisher created', events)

    def test_isolated_lifecycle_never_imports_host_runtime_or_starts_publisher(self):
        application = object()
        waitress = ModuleType('waitress')
        from unittest.mock import Mock
        waitress.serve = Mock()
        with patch.dict(sys.modules, {'waitress': waitress, 'host_runtime': None}), \
                patch.object(department, 'create_application', return_value=application) as create, \
                patch('onedrive_state.OneDriveSnapshotPublisher') as publisher, redirect_stdout(io.StringIO()):
            self.assertEqual(department.serve_department(self.root, self.origin), 0)
        create.assert_called_once_with(self.root, self.origin)
        publisher.assert_not_called()
        self.assertIs(waitress.serve.call_args.args[0], application)


if __name__ == '__main__':
    unittest.main()
