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
from department_transfer import digest, prepare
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
        from department_transfer import digest
        self.add_source()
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
        self.assertEqual((backups[0] / 'rfq_department.db').read_bytes(), b'unchanged preview sentinel')
