"""Disposable data-transfer checks; never open the workstation Operator data."""
from contextlib import closing, redirect_stdout
import io
import json
import os
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from database import SQLiteSessionRepository
from department_transfer import ACTIVATION_FILES, DATABASE_FILES, activate, digest, prepare
from workbook_import.storage import SourceStore


class DepartmentTransferTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.primary = Path(self.temp.name)
        self.department = self.primary / 'department-preview'
        self.department.mkdir()
        self.db = self.primary / 'rfq_platform.db'
        SQLiteSessionRepository(self.db)
        SourceStore(self.db, self.primary / 'workbook_sources')
        self.active = self.department / 'rfq_department.db'
        self.active.write_bytes(b'unchanged preview sentinel')
        self.guard = patch('runtime_paths.ROOT', self.primary / 'runtime')
        self.guard.start()
        self.addCleanup(self.guard.stop)

    def add_source(self):
        key = 'a' * 32 + '.xlsx'
        source = self.primary / 'workbook_sources' / key
        source.write_bytes(b'synthetic immutable source bytes')
        with closing(sqlite3.connect(self.db)) as db:
            db.execute("INSERT INTO workbook_sources(source_id,sha256,size_bytes,storage_key,original_filename,actor_kind,created_at,state) VALUES(?,?,?,?,?,'local_operator','2026-10-30','ready')",
                       ('a' * 32, digest(source), source.stat().st_size, key, 'synthetic.xlsx'))
            db.commit()
        return source

    def empty_department(self):
        self.active.unlink()
        SQLiteSessionRepository(self.active)
        evidence = self.department / 'workbook_sources'
        evidence.mkdir(exist_ok=True)
        (evidence / 'previous.xlsx').write_bytes(b'previous synthetic evidence')
        (self.department / 'activation.json').write_bytes(b'{"status":"previous empty department"}\n')

    def snapshot(self, root, names):
        result = {}
        for name in names:
            path = root / name
            if path.is_dir():
                result[name + '/'] = None
                for item in sorted(path.rglob('*')):
                    result[item.relative_to(root).as_posix() + ('/' if item.is_dir() else '')] = (
                        None if item.is_dir() else digest(item))
            elif path.exists():
                result[name] = digest(path)
        return result

    def primary_snapshot(self):
        # SQLite's online reader may create transient WAL/SHM coordination files.
        # The primary database and immutable evidence must stay byte-for-byte intact.
        return self.snapshot(self.primary, ('rfq_platform.db', 'rfq_platform.db-journal', 'workbook_sources'))

    def test_prepare_preserves_databases_and_evidence_on_repeated_runs(self):
        source = self.add_source()
        before = digest(self.db)
        first, report = prepare(self.primary, self.department)
        second, _ = prepare(self.primary, self.department)
        self.assertNotEqual(first, second)
        self.assertEqual(digest(self.db), before)
        self.assertEqual(self.active.read_bytes(), b'unchanged preview sentinel')
        self.assertEqual(report['source_count'], 1)
        self.assertEqual(report['status'], 'prepared_not_activated')
        self.assertEqual((first / 'workbook_sources' / source.name).read_bytes(), source.read_bytes())
        self.assertEqual(json.loads((first / 'manifest.json').read_text()), report)
        for relative, expected in report['files'].items():
            self.assertEqual(digest(first / relative), expected)

    def test_missing_or_changed_source_never_completes_candidate(self):
        source = self.add_source()
        source.write_bytes(b'changed')
        with self.assertRaises(ValueError):
            prepare(self.primary, self.department)
        source.unlink()
        with self.assertRaises(ValueError):
            prepare(self.primary, self.department)
        self.assertEqual(list(self.department.glob('migration-candidates/*/manifest.json')), [])
        self.assertEqual(self.active.read_bytes(), b'unchanged preview sentinel')

    def test_committed_wal_data_is_included(self):
        with closing(sqlite3.connect(self.db)) as db:
            db.execute('PRAGMA journal_mode=WAL')
            db.execute('CREATE TABLE transfer_sentinel(value TEXT)')
            db.execute("INSERT INTO transfer_sentinel VALUES('committed')")
            db.commit()
            candidate, _ = prepare(self.primary, self.department)
            with closing(sqlite3.connect(candidate / 'rfq_department.db')) as copied:
                self.assertEqual(copied.execute('SELECT value FROM transfer_sentinel').fetchone()[0], 'committed')

    def test_command_prepares_without_server_and_refuses_custom_operator_path(self):
        from department_server import main
        with patch('department_server.department_directory', return_value=self.department), \
             patch.dict(os.environ, {'RFQ_DB_PATH': str(self.db), 'RFQ_LOCAL_DATA_DIR': str(self.primary)}), \
             redirect_stdout(io.StringIO()) as output:
            self.assertEqual(main(['--prepare-data']), 0)
            self.assertIn('Not activated', output.getvalue())
            with patch.dict(os.environ, {'RFQ_DB_PATH': str(self.primary / 'different.db')}):
                self.assertEqual(main(['--prepare-data']), 2)
        self.assertEqual(len(list(self.department.glob('migration-candidates/*/manifest.json'))), 1)

    def test_activate_data_creates_backup_and_activates(self):
        from department_server import main
        self.add_source()
        self.empty_department()
        # Stale sidecars belong to the old database, never to the incoming copy.
        for name in DATABASE_FILES[1:]:
            (self.department / name).write_bytes(b'')
        previous = self.snapshot(self.department, ACTIVATION_FILES)
        primary = self.primary_snapshot()
        with patch('department_server.department_directory', return_value=self.department), \
             patch.dict(os.environ, {'RFQ_DB_PATH': str(self.db), 'RFQ_LOCAL_DATA_DIR': str(self.primary)}), \
             redirect_stdout(io.StringIO()) as output:
            self.assertEqual(main(['--activate-data']), 0)
            self.assertIn('Successfully activated', output.getvalue())
        with closing(sqlite3.connect(self.department / 'rfq_department.db')) as db:
            count = db.execute("SELECT count(*) FROM workbook_sources").fetchone()[0]
            self.assertEqual(count, 1)
        backups = list(self.department.glob('backups/*'))
        self.assertEqual(len(backups), 1)
        self.assertEqual(self.snapshot(backups[0], ACTIVATION_FILES), previous)
        self.assertEqual(self.primary_snapshot(), primary)
        self.assertFalse((self.department / 'workbook_sources' / 'previous.xlsx').exists())
        self.assertFalse((self.department / 'rfq_department.db-journal').exists())
        record = json.loads((self.department / 'activation.json').read_text())
        self.assertEqual(record['status'], 'activated')
        candidate, = self.department.glob('migration-candidates/*')
        report = json.loads((candidate / 'manifest.json').read_text())
        for relative, checksum in report['files'].items():
            self.assertEqual(digest(candidate / relative), checksum)

    def test_activation_refuses_populated_department_including_deleted_rfqs(self):
        self.empty_department()
        with closing(sqlite3.connect(self.active)) as db:
            db.execute("INSERT INTO rfq_sessions(session_id,exercise_date,commodity,session_json,saved_at) "
                       "VALUES('synthetic-department','2026-10-30','Brent','{}','2026-10-30')")
            db.commit()
        for deleted_at in (None, '2026-10-30'):
            with self.subTest(deleted_at=deleted_at):
                with closing(sqlite3.connect(self.active)) as db:
                    db.execute("UPDATE rfq_sessions SET deleted_at=? WHERE session_id='synthetic-department'", (deleted_at,))
                    db.commit()
                previous = self.snapshot(self.department, ACTIVATION_FILES)
                primary = self.primary_snapshot()
                with patch('department_transfer.prepare') as preparer:
                    with self.assertRaisesRegex(ValueError, 'already contains RFQs'):
                        activate(self.primary, self.department)
                    preparer.assert_not_called()
                self.assertEqual(self.snapshot(self.department, ACTIVATION_FILES), previous)
                self.assertEqual(self.primary_snapshot(), primary)
        self.assertFalse((self.department / 'backups').exists())

    def test_activation_refuses_rfqs_present_only_in_wal_without_touching_live_files(self):
        self.empty_department()
        with closing(sqlite3.connect(self.active)) as db:
            db.execute('PRAGMA journal_mode=WAL')
            db.execute('PRAGMA wal_autocheckpoint=0')
            db.execute("INSERT INTO rfq_sessions(session_id,exercise_date,commodity,session_json,saved_at) "
                       "VALUES('synthetic-wal','2026-10-30','Brent','{}','2026-10-30')")
            db.commit()
            self.assertGreater((self.department / 'rfq_department.db-wal').stat().st_size, 0)
            previous = self.snapshot(self.department, ACTIVATION_FILES)
            with patch('department_transfer.prepare') as preparer:
                with self.assertRaisesRegex(ValueError, 'already contains RFQs'):
                    activate(self.primary, self.department)
                preparer.assert_not_called()
            self.assertEqual(self.snapshot(self.department, ACTIVATION_FILES), previous)

    def test_activation_refuses_real_server_lock_before_opening_records(self):
        from department_server import department_runtime_lock
        previous = self.snapshot(self.department, ACTIVATION_FILES)
        with department_runtime_lock(self.department), patch('department_transfer.prepare') as preparer:
            with self.assertRaisesRegex(ValueError, 'in use'):
                activate(self.primary, self.department)
            preparer.assert_not_called()
        self.assertEqual(self.snapshot(self.department, ACTIVATION_FILES), previous)
        self.assertFalse((self.department / 'migration-candidates').exists())

    def test_activation_refuses_unreadable_existing_database_without_raw_sqlite_error(self):
        previous = self.snapshot(self.department, ACTIVATION_FILES)
        with patch('department_transfer.prepare') as preparer:
            with self.assertRaisesRegex(ValueError, 'could not be verified') as caught:
                activate(self.primary, self.department)
            preparer.assert_not_called()
        self.assertNotIn('not a database', str(caught.exception))
        self.assertEqual(self.snapshot(self.department, ACTIVATION_FILES), previous)

    def test_cutover_failures_restore_database_sidecars_evidence_and_activation_record(self):
        self.add_source()
        self.empty_department()
        for name in DATABASE_FILES[1:]:
            (self.department / name).write_bytes(b'')
        previous = self.snapshot(self.department, ACTIVATION_FILES)
        primary = self.primary_snapshot()
        replace = Path.replace
        failures = [('backup', name) for name in ACTIVATION_FILES]
        failures += [('incoming', name) for name in ('workbook_sources', 'rfq_department.db', 'activation.json')]
        failures += [('published', 'activation.json')]
        for phase, failing_name in failures:
            with self.subTest(phase=phase, name=failing_name):
                def fail_move(source, destination):
                    destination = Path(destination)
                    matches = source.name == failing_name and (
                        (phase == 'backup' and source.parent == self.department) or
                        (phase in ('incoming', 'published') and source.parent.name == 'incoming'))
                    if matches:
                        if phase == 'published':
                            replace(source, destination)
                        raise OSError('synthetic cutover failure')
                    return replace(source, destination)

                with patch.object(Path, 'replace', new=fail_move):
                    with self.assertRaisesRegex(ValueError, 'Previous department files were restored'):
                        activate(self.primary, self.department)
                self.assertEqual(self.snapshot(self.department, ACTIVATION_FILES), previous)
                self.assertEqual(self.primary_snapshot(), primary)
                self.assertEqual(list(self.department.glob('.activation-*')), [])

    def test_failed_live_verification_restores_storage_and_holds_lock_through_rollback(self):
        from department_server import department_runtime_lock
        from department_transfer import _copy_entry, _verify_transfer
        self.add_source()
        self.empty_department()
        previous = self.snapshot(self.department, ACTIVATION_FILES)
        primary = self.primary_snapshot()
        checked = []

        def assert_locked():
            with self.assertRaisesRegex(ValueError, 'in use'):
                with department_runtime_lock(self.department):
                    self.fail('Activation released its lock before finishing')

        def check_transfer(root, manifest):
            assert_locked()
            checked.append(root)
            if root == self.department:
                raise sqlite3.DatabaseError('synthetic private SQL details')
            return _verify_transfer(root, manifest)

        def copy_entry(source, destination):
            if destination.parent.name == 'restore':
                assert_locked()
            return _copy_entry(source, destination)

        with patch('department_transfer._verify_transfer', side_effect=check_transfer), \
             patch('department_transfer._copy_entry', side_effect=copy_entry):
            with self.assertRaisesRegex(ValueError, 'restored') as caught:
                activate(self.primary, self.department)
        self.assertEqual(len(checked), 2)
        self.assertNotIn('SQL', str(caught.exception))
        self.assertEqual(self.snapshot(self.department, ACTIVATION_FILES), previous)
        self.assertEqual(self.primary_snapshot(), primary)
        backup, = self.department.glob('backups/*')
        self.assertEqual(self.snapshot(backup, ACTIVATION_FILES), previous)
        with department_runtime_lock(self.department):
            pass

    def test_prepare_sqlite_failure_does_not_change_active_storage_or_expose_details(self):
        self.empty_department()
        previous = self.snapshot(self.department, ACTIVATION_FILES)
        primary = self.primary_snapshot()
        with patch('department_transfer.prepare', side_effect=sqlite3.DatabaseError('private SQL details')):
            with self.assertRaisesRegex(ValueError, 'could not be verified') as caught:
                activate(self.primary, self.department)
        self.assertNotIn('SQL', str(caught.exception))
        self.assertEqual(self.snapshot(self.department, ACTIVATION_FILES), previous)
        self.assertEqual(self.primary_snapshot(), primary)

    def test_activation_into_missing_database_succeeds_and_second_populated_activation_is_refused(self):
        self.active.unlink()
        with closing(sqlite3.connect(self.db)) as db:
            db.execute("INSERT INTO rfq_sessions(session_id,exercise_date,commodity,session_json,saved_at) "
                       "VALUES('synthetic-primary','2026-10-30','Brent','{}','2026-10-30')")
            db.commit()
        primary = self.primary_snapshot()
        report = activate(self.primary, self.department)
        self.assertEqual(report['rfq_count'], 1)
        previous = self.snapshot(self.department, ACTIVATION_FILES)
        with self.assertRaisesRegex(ValueError, 'already contains RFQs'):
            activate(self.primary, self.department)
        self.assertEqual(self.snapshot(self.department, ACTIVATION_FILES), previous)
        self.assertEqual(self.primary_snapshot(), primary)
