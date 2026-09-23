"""Phase 1 integration tests: disposable SQLite files and synthetic snapshots only."""
from contextlib import closing
import os
from pathlib import Path
import shutil
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from database import SQLiteSessionRepository, LegacySQLiteSessionRepository
from flexible_rfq_helpers import flexible_example, legacy_example
from onedrive_state import OneDriveSnapshotPublisher, OneDriveStateError, bootstrap_local_database, bootstrap_viewer_database
from rfq_platform.infrastructure import structure_storage
from rfq_platform.infrastructure.schema import SCHEMA_VERSION, read_schema_version


def table_state(db):
    tables = [r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")]
    return {table: [tuple(row) for row in db.execute(f'SELECT * FROM "{table}" ORDER BY rowid')]
            for table in tables if table != 'schema_metadata' and table not in structure_storage.TABLES}


class TestFlexibleStorage(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='rfq-phase1-')
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.path = self.root / 'rfq.db'

    def repository(self, *, enabled=True):
        return SQLiteSessionRepository(self.path, enable_flexible_structures=enabled)

    def schema8(self):
        # Real migration chain stopped before the new migration; not a fake
        # version downgrade on tables already created by schema 9.
        with patch('revision_store.migrate_structures'):
            repo = self.repository()
        session, responses = legacy_example()
        repo.save(session, responses)
        repo.save_insight_scores(session['session_id'], {'ANZ': {'score': '4', 'rationale': 'Synthetic rating'}}, rated_by='fixture')
        with repo._connection() as db:
            self.assertEqual(read_schema_version(db), 8)
        return repo, session, responses

    def test_fresh_database_and_real_schema8_upgrade_have_same_schema(self):
        old, _, _ = self.schema8()
        with old._connection() as db:
            old_data = table_state(db)
            old_schema = {r['name']: tuple(r) for r in db.execute("SELECT type,name,sql FROM sqlite_master WHERE name NOT LIKE 'sqlite_%'")}
        upgraded = self.repository()
        with upgraded._connection() as db:
            self.assertEqual(read_schema_version(db), SCHEMA_VERSION)
            self.assertEqual(table_state(db), old_data)
            new_schema = {r['name']: tuple(r) for r in db.execute("SELECT type,name,sql FROM sqlite_master WHERE name NOT LIKE 'sqlite_%'")}
            for name, definition in old_schema.items():
                self.assertEqual(new_schema[name], definition)
            self.assertEqual(db.execute('PRAGMA foreign_key_check').fetchall(), [])
            self.assertEqual(db.execute('PRAGMA integrity_check').fetchone()[0], 'ok')
        fresh = SQLiteSessionRepository(self.root / 'fresh.db')
        with fresh._connection() as db:
            self.assertEqual(new_schema, {r['name']: tuple(r) for r in db.execute("SELECT type,name,sql FROM sqlite_master WHERE name NOT LIKE 'sqlite_%'")})

    def test_upgrade_preserves_revisions_hashes_categories_and_legacy_load(self):
        old, session, _ = self.schema8()
        before = old.load(session['session_id'])
        with old._connection() as db:
            revisions = [tuple(r) for r in db.execute('SELECT * FROM rfq_revisions ORDER BY revision_number')]
        repo = self.repository()
        self.assertEqual(repo.load(session['session_id']), before)
        projection = repo.load_structure_snapshot(session['session_id'])
        self.assertEqual(len(projection['session']['requested_structures']), 8)
        self.assertEqual(len(projection['responses']['ANZ']['quotes']), 8)
        self.assertEqual(projection['session']['counterparty_snapshot'], before['session']['counterparty_snapshot'])
        with repo._connection() as db:
            self.assertEqual([tuple(r) for r in db.execute('SELECT * FROM rfq_revisions ORDER BY revision_number')], revisions)
            self.assertEqual(db.execute('SELECT COUNT(*) FROM revision_contracts').fetchone()[0], 0)

    def test_reopening_is_idempotent_without_new_backup_or_revision(self):
        repo, _, _ = self.schema8()
        repo = self.repository()
        before = sorted(p.name for p in (self.root / 'migration-backups').iterdir())
        with repo._connection() as db:
            rows = table_state(db)
        reopened = self.repository()
        from counterparty_store import migrate as migrate_directory
        migrate_directory(reopened)  # Prior migration entrypoint is also idempotent on v9.
        self.assertEqual(before, sorted(p.name for p in (self.root / 'migration-backups').iterdir()))
        with reopened._connection() as db:
            self.assertEqual(table_state(db), rows)

    def test_failed_migration_rolls_back_schema_and_retains_valid_backup(self):
        self.schema8()
        create = structure_storage._create_schema

        def fail_after_ddl(db):
            create(db)
            raise RuntimeError('injected migration failure')

        with patch.object(structure_storage, '_create_schema', side_effect=fail_after_ddl):
            with self.assertRaisesRegex(RuntimeError, 'injected'):
                self.repository()
        with closing(sqlite3.connect(self.path)) as db:
            self.assertEqual(read_schema_version(db), 8)
            self.assertIsNone(db.execute("SELECT 1 FROM sqlite_master WHERE name='revision_contracts'").fetchone())
        backups = list((self.root / 'migration-backups').glob('schema-8-flexible-*.db'))
        self.assertEqual(len(backups), 1)
        with closing(sqlite3.connect(backups[0])) as db:
            self.assertEqual(read_schema_version(db), 8)
            self.assertEqual(db.execute('PRAGMA integrity_check').fetchone()[0], 'ok')
        self.repository()  # A clean retry uses the same production migration path.

    def test_backup_failure_prevents_migration(self):
        self.schema8()
        # Fail precisely at backup connection creation, before any DDL.
        real_connect = sqlite3.connect
        def fail_backup(path, *args, **kwargs):
            if 'schema-8-flexible-' in str(path):
                raise sqlite3.OperationalError('injected backup failure')
            return real_connect(path, *args, **kwargs)
        with patch.object(structure_storage.sqlite3, 'connect', side_effect=fail_backup):
            with self.assertRaisesRegex(sqlite3.OperationalError, 'backup failure'):
                self.repository()
        with closing(sqlite3.connect(self.path)) as db:
            self.assertEqual(read_schema_version(db), 8)

    def test_pre_migration_backup_includes_wal_and_can_restore_then_reapply(self):
        old, session, responses = self.schema8()
        with closing(sqlite3.connect(self.path)) as keeper:
            keeper.execute('PRAGMA journal_mode=WAL')
            responses['ANZ']['quotes'][0]['premium'] = '2.54321'
            old.save(session, responses)
            before = old.load(session['session_id'])
            self.assertTrue(Path(str(self.path) + '-wal').exists())
            self.repository()
        backup = next((self.root / 'migration-backups').glob('schema-8-flexible-*.db'))
        restored = self.root / 'restored.db'
        shutil.copy2(backup, restored)  # A separate disposable destination, no live replacement.
        with closing(sqlite3.connect(restored)) as db:
            self.assertEqual(read_schema_version(db), 8)
        with patch('revision_store.migrate_structures'):
            restored_repo = SQLiteSessionRepository(restored)
            self.assertEqual(restored_repo.load(session['session_id']), before)
        reapplied = SQLiteSessionRepository(restored)
        self.assertEqual(reapplied.load(session['session_id']), before)

    def test_sixteen_structures_same_width_quotes_and_optional_legs_roundtrip(self):
        repo = self.repository()
        session, responses = flexible_example(net_only=True)
        repo.save(session, responses)
        loaded = repo.load(session['session_id'])
        self.assertEqual(loaded['snapshot_version'], 2)
        self.assertEqual(len(loaded['approved_cps']['ANZ']['quotes']), 16)
        self.assertIsNone(loaded['approved_cps']['ANZ']['quotes'][0]['buy_leg_premium'])
        with repo._connection() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM revision_exact_structures').fetchone()[0], 16)
            self.assertEqual(db.execute('SELECT COUNT(*) FROM revision_exact_quotes').fetchone()[0], 16)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM revision_exact_structures WHERE period_id='P_Q1' AND width='10'").fetchone()[0], 3)
            self.assertEqual(db.execute('SELECT COUNT(*) FROM revision_quotes').fetchone()[0], 0)
            self.assertEqual(db.execute('PRAGMA foreign_key_check').fetchall(), [])
        self.assertEqual(repo.load_structure_snapshot(session['session_id'])['source_snapshot_version'], 2)
        repo.save(loaded['session'], loaded['approved_cps'])
        self.assertEqual(len(repo.list_revisions(session['session_id'])['revisions']), 1)

    def test_partial_response_does_not_fill_missing_structures(self):
        repo = self.repository()
        session, responses = flexible_example()
        responses['ANZ']['quotes'] = responses['ANZ']['quotes'][:12]
        repo.save(session, responses)
        result = repo.load_structure_snapshot(session['session_id'])
        self.assertEqual(len(result['session']['requested_structures']), 16)
        self.assertEqual(len(result['responses']['ANZ']['quotes']), 12)
        self.assertEqual(len(result['benchmarks']), 1)

    def test_revision_edits_retain_original_evidence_and_category(self):
        repo = self.repository()
        session, responses = flexible_example(net_only=True)
        repo.save(session, responses)
        first = repo.load(session['session_id'])
        responses['ANZ']['quotes'][0]['net_premium'] = '2.11'
        repo.save(session, responses, expected=dict(expected_revision_id=first['active_revision_id'], expected_row_version=first['row_version']))
        old = repo.get_revision(session['session_id'], first['active_revision_id'])
        self.assertEqual(old['approved_cps']['ANZ']['quotes'][0]['net_premium'], '2.1')
        self.assertEqual(repo.load(session['session_id'])['approved_cps']['ANZ']['quotes'][0]['net_premium'], '2.11')
        self.assertEqual(old['session']['counterparty_snapshot'], first['session']['counterparty_snapshot'])
        with self.assertRaisesRegex(Exception, 'changed'):
            repo.save(session, responses, expected=dict(expected_revision_id=first['active_revision_id'], expected_row_version=first['row_version']))

    def test_flexible_path_disabled_by_default_and_legacy_cannot_overwrite_it(self):
        repo = self.repository(enabled=False)
        session, responses = flexible_example()
        with self.assertRaisesRegex(ValueError, 'not enabled'):
            repo.save(session, responses)
        self.assertFalse(repo.contains(session['session_id']))
        self.repository().save(session, responses)
        with self.assertRaisesRegex(ValueError, 'not enabled'):
            repo.load(session['session_id'])
        with self.assertRaisesRegex(ValueError, 'not enabled'):
            repo.delete(session['session_id'])
        self.assertTrue(repo.contains(session['session_id'], include_deleted=False))
        old_session, old_response = legacy_example()
        old_session.update(session_id=session['session_id'], date=session['date'])
        with self.assertRaisesRegex(ValueError, 'contract version'):
            self.repository().save(old_session, old_response)

    def test_insight_edit_keeps_versioned_quotes_and_frozen_first_revision(self):
        repo = self.repository()
        session, responses = flexible_example()
        repo.save(session, responses)
        first = repo.load(session['session_id'])
        repo.save_insight_scores(session['session_id'], {'ANZ': {'score': '4.5', 'rationale': 'Synthetic review'}}, rated_by='tester')
        current = repo.load(session['session_id'])
        self.assertEqual(current['approved_cps'], first['approved_cps'])
        self.assertEqual(current['snapshot_version'], 2)
        self.assertEqual(repo.load_insight_scores(session['session_id'])['ANZ']['score'], 4.5)
        self.assertEqual(repo.get_revision(session['session_id'], first['active_revision_id'])['insight_ratings'], {})

    def test_exact_decimal_text_roundtrips_without_sqlite_real_conversion(self):
        repo = self.repository()
        session, responses = flexible_example(net_only=True)
        token = '2.123456789123456789123456789'
        responses['ANZ']['quotes'][0]['net_premium'] = token
        repo.save(session, responses)
        with repo._connection() as db:
            row = db.execute("SELECT net_premium,typeof(net_premium) FROM revision_exact_quotes WHERE structure_id='R01'").fetchone()
        self.assertEqual(tuple(row), (token, 'text'))
        self.assertEqual(repo.load(session['session_id'])['approved_cps']['ANZ']['quotes'][0]['net_premium'], token)

    def test_invalid_quote_rolls_back_entire_save(self):
        repo = self.repository()
        session, responses = flexible_example()
        responses['ANZ']['quotes'][0]['structure_id'] = 'not_requested'
        with self.assertRaises(ValueError):
            repo.save(session, responses)
        with repo._connection() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM rfq_sessions').fetchone()[0], 0)
            self.assertEqual(db.execute('SELECT COUNT(*) FROM rfq_revisions').fetchone()[0], 0)

    def test_new_evidence_is_frozen_after_revision_seal(self):
        repo = self.repository()
        session, responses = flexible_example()
        repo.save(session, responses)
        for table in structure_storage.TABLES:
            for sql in (f'DELETE FROM {table}', f'UPDATE {table} SET revision_id=revision_id',
                        f'INSERT INTO {table} SELECT * FROM {table}'):
                with self.subTest(sql=sql), self.assertRaisesRegex(sqlite3.IntegrityError, 'Frozen'):
                    with repo._connection() as db:
                        db.execute(sql)

    def test_database_constraints_reject_invalid_unsealed_evidence(self):
        repo = self.repository()
        session, responses = flexible_example()
        repo.save(session, responses)
        with repo._connection() as db:
            # Clone into an unsealed transaction to test actual constraints,
            # rather than letting the seal trigger mask all constraint failures.
            db.execute('BEGIN IMMEDIATE')
            db.execute("INSERT INTO rfq_revisions(revision_id,session_id,revision_number,content_hash,fingerprint_version,snapshot_json,origin,created_at,reason) SELECT 'unsealed',session_id,2,content_hash,fingerprint_version,snapshot_json,origin,created_at,reason FROM rfq_revisions LIMIT 1")
            payload = repo.load(session['session_id'])
            structure_storage.insert_evidence(db, 'unsealed', payload)
            cases = [
                ("INSERT INTO revision_exact_structures SELECT revision_id,structure_id,period_id,economic_key,buy_put_strike,sell_put_strike,width,payload_json FROM revision_exact_structures WHERE revision_id='unsealed'", 'UNIQUE'),
                ("INSERT INTO revision_exact_structures SELECT revision_id,'other',period_id,economic_key,buy_put_strike,sell_put_strike,width,payload_json FROM revision_exact_structures WHERE revision_id='unsealed' LIMIT 1", 'UNIQUE'),
                ("INSERT INTO revision_exact_quotes(revision_id,cp_code,structure_id,review_status,payload_json) VALUES('unsealed','ANZ','missing','unreviewed','{}')", 'FOREIGN KEY'),
                ("INSERT INTO revision_exact_quotes(revision_id,cp_code,structure_id,review_status,payload_json) VALUES('unsealed','CITI','R01','unreviewed','{}')", 'FOREIGN KEY'),
                ("INSERT INTO revision_delivery_periods VALUES('unsealed','p',NULL,'[\"2031-01\"]',NULL,'{}')", 'NOT NULL'),
                ("INSERT INTO revision_delivery_periods VALUES('unsealed','p','label','[]',NULL,'{}')", 'CHECK'),
                ("INSERT INTO revision_exact_benchmarks(revision_id,structure_id,net_premium,review_status,payload_json) VALUES('unsealed','R02','NaN','unreviewed','{}')", 'CHECK'),
                ("INSERT INTO revision_exact_benchmarks(revision_id,structure_id,net_premium,review_status,payload_json) VALUES('unsealed','R02','-1','unreviewed','{}')", 'CHECK'),
                ("INSERT INTO revision_exact_benchmarks(revision_id,structure_id,review_status,payload_json) VALUES('unsealed','R02','executed','{}')", 'CHECK'),
            ]
            for sql, error in cases:
                with self.subTest(sql=sql), self.assertRaisesRegex(sqlite3.IntegrityError, error):
                    db.execute(sql)
            db.rollback()

    def test_future_schema_and_older_maximum_reject_without_downgrade(self):
        repo = self.repository()
        session, responses = legacy_example()
        repo.save(session, responses)
        with patch('rfq_platform.infrastructure.schema.SCHEMA_VERSION', 8):
            with self.assertRaisesRegex(ValueError, 'newer'):
                self.repository()
        with self.assertRaisesRegex(ValueError, 'newer'):
            LegacySQLiteSessionRepository(self.path)
        with repo._connection() as db:
            self.assertEqual(read_schema_version(db), SCHEMA_VERSION)
            db.execute("UPDATE schema_metadata SET value='999' WHERE key='schema_version'")
        with self.assertRaisesRegex(ValueError, 'newer'):
            self.repository()
        with closing(sqlite3.connect(self.path)) as db:
            self.assertEqual(read_schema_version(db), 999)

    def test_snapshot_transfer_roundtrip_and_future_schema_blocked(self):
        repo = self.repository()
        session, responses = flexible_example(net_only=True)
        repo.save(session, responses)
        shared = self.root / 'shared'
        with patch.dict(os.environ, {'RFQ_ONEDRIVE_WRITER_ID': 'phase1-writer', 'RFQ_ONEDRIVE_ALLOW_TAKEOVER': '0'}):
            published = OneDriveSnapshotPublisher(self.path, shared).publish_if_changed(force=True)
        manifest = (shared / 'latest.json').read_bytes()
        self.assertEqual(published['manifest']['database_schema_version'], str(SCHEMA_VERSION))
        for role, bootstrap in (('operator', bootstrap_local_database), ('viewer', bootstrap_viewer_database)):
            path = self.root / role / 'replica.db'
            bootstrap(path, shared)
            replica = SQLiteSessionRepository(path, enable_flexible_structures=True)
            self.assertEqual(replica.load_structure_snapshot(session['session_id']), repo.load_structure_snapshot(session['session_id']))
        with patch('rfq_platform.infrastructure.schema.SCHEMA_VERSION', 8):
            for bootstrap in (bootstrap_local_database, bootstrap_viewer_database):
                with self.assertRaisesRegex(OneDriveStateError, 'newer'):
                    bootstrap(self.root / 'old-client' / 'db', shared)
            with self.assertRaisesRegex(OneDriveStateError, 'newer'):
                OneDriveSnapshotPublisher(self.path, shared).publish_if_changed(force=True)
        self.assertEqual((shared / 'latest.json').read_bytes(), manifest)
        self.assertFalse((self.root / 'old-client' / 'db').exists())

    def test_one_drive_handover_preserves_previous_operator_backup(self):
        repo = self.repository()
        session, responses = legacy_example()
        repo.save(session, responses)
        shared = self.root / 'shared'
        with patch.dict(os.environ, {'RFQ_ONEDRIVE_WRITER_ID': 'writer-a'}):
            OneDriveSnapshotPublisher(self.path, shared).publish_if_changed(force=True)
        target = self.root / 'operator-b' / 'rfq.db'
        SQLiteSessionRepository(target)
        with patch.dict(os.environ, {'RFQ_ONEDRIVE_WRITER_ID': 'writer-b', 'RFQ_ONEDRIVE_ALLOW_TAKEOVER': '1'}):
            result = bootstrap_local_database(target, shared)
        self.assertEqual(result['status'], 'restored_onedrive_handover')
        self.assertTrue(Path(result['replaced_local_backup']['path']).is_file())
        self.assertEqual(SQLiteSessionRepository(target).load(session['session_id']), repo.load(session['session_id']))


if __name__ == '__main__':
    unittest.main()
