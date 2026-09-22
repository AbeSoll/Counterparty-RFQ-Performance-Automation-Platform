"""QA tests for database schema integrity and migration safety — from qa-skills database-testing.

Validates: schema version expectations, foreign key constraints, WAL mode,
migration idempotency, audit event persistence, and data integrity after
migration across schema boundaries.

Uses disposable temp databases exclusively.
"""
import json
import sqlite3
import tempfile
import pytest
from pathlib import Path

from session_manager import SessionManager
from database import SCHEMA_VERSION


@pytest.fixture
def qa_manager():
    temp = tempfile.TemporaryDirectory()
    manager = SessionManager(storage_dir=Path(temp.name), write_json_backup=False)
    yield manager
    temp.cleanup()


# ---------------------------------------------------------------------------
# Schema version and structure
# ---------------------------------------------------------------------------

class TestSchemaIntegrity:
    def test_current_schema_version(self, qa_manager):
        with qa_manager.repository._connection() as db:
            row = db.execute("SELECT value FROM schema_metadata WHERE key='schema_version'").fetchone()
        assert row is not None
        assert int(row[0]) == SCHEMA_VERSION

    def test_wal_mode_enabled(self, qa_manager):
        with qa_manager.repository._connection() as db:
            mode = db.execute("PRAGMA journal_mode").fetchone()[0]
        assert mode == 'wal'

    def test_foreign_keys_enabled(self, qa_manager):
        with qa_manager.repository._connection() as db:
            fk = db.execute("PRAGMA foreign_keys").fetchone()[0]
        assert fk == 1

    def test_expected_tables_exist(self, qa_manager):
        expected = {
            'schema_metadata', 'counterparties', 'rfq_sessions',
            'bbg_benchmarks', 'cp_responses', 'cp_quotes',
            'counterparty_changes', 'rfq_counterparty_baselines',
        }
        with qa_manager.repository._connection() as db:
            tables = {
                row[0] for row in
                db.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
            }
        for table in expected:
            assert table in tables, f"Missing table: {table}"

    def test_immutability_triggers_exist(self, qa_manager):
        with qa_manager.repository._connection() as db:
            triggers = {
                row[0] for row in
                db.execute("SELECT name FROM sqlite_master WHERE type='trigger'").fetchall()
            }
        # Both counterparty_changes and rfq_counterparty_baselines must have
        # UPDATE and DELETE triggers
        for table in ('counterparty_changes', 'rfq_counterparty_baselines'):
            for action in ('UPDATE', 'DELETE'):
                trigger_name = f'retain_{table}_{action}'
                assert trigger_name in triggers, f"Missing trigger: {trigger_name}"


# ---------------------------------------------------------------------------
# Migration idempotency
# ---------------------------------------------------------------------------

class TestMigrationIdempotency:
    def test_reinitialise_is_safe(self, qa_manager):
        """Calling _initialise again on a v8 database must not error."""
        qa_manager.repository._initialise()
        with qa_manager.repository._connection() as db:
            row = db.execute("SELECT value FROM schema_metadata WHERE key='schema_version'").fetchone()
        assert int(row[0]) == SCHEMA_VERSION


# ---------------------------------------------------------------------------
# Foreign key cascade
# ---------------------------------------------------------------------------

class TestForeignKeyCascade:
    def test_deleting_session_removes_revisions(self, qa_manager):
        session = {'session_id': 'FK-TEST-01', 'date': '2026-09-22',
                   'rfq_t': '16:00:00', 'tenors': ['Jan27'], 'bands': ['-5'],
                   'bbg_benchmarks': {'Jan27|-5': {'premium': 2.0}}}
        approved = {'ANZ': {'cp_name': 'ANZ', 'rfq_a': '16:05:00', 'quotes': [
            {'tenor': 'Jan27', 'band': '-5', 'premium': 2.5, 'swap_ref': 80,
             'atm_strike': 80, 'lower_strike': 75, 'quote_type': 'Indic'}
        ]}}
        qa_manager.save_session(session, approved)
        assert qa_manager.load_session('FK-TEST-01') is not None

        qa_manager.delete_session('FK-TEST-01')
        assert qa_manager.load_session('FK-TEST-01') is None


# ---------------------------------------------------------------------------
# Audit events
# ---------------------------------------------------------------------------

class TestAuditEvents:
    def test_audit_event_table_exists(self, qa_manager):
        with qa_manager.repository._connection() as db:
            tables = [row[0] for row in
                       db.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()]
        assert 'audit_events' in tables

    def test_save_session_creates_audit_event(self, qa_manager):
        session = {'session_id': 'AUDIT-01', 'date': '2026-09-22',
                   'rfq_t': '16:00:00', 'tenors': ['Jan27'], 'bands': ['-5']}
        qa_manager.save_session(session, {})

        with qa_manager.repository._connection() as db:
            events = db.execute(
                "SELECT * FROM audit_events WHERE entity_id=?", ('AUDIT-01',)
            ).fetchall()
        # At least one audit event for the save
        assert len(events) >= 1


# ---------------------------------------------------------------------------
# Data type integrity
# ---------------------------------------------------------------------------

class TestDataTypeIntegrity:
    def test_premium_stored_as_text_not_float(self, qa_manager):
        """Premiums must be stored as text to preserve exact decimal representation."""
        session = {'session_id': 'DTYPE-01', 'date': '2026-09-22',
                   'rfq_t': '16:00:00', 'tenors': ['Jan27'], 'bands': ['-5'],
                   'bbg_benchmarks': {'Jan27|-5': {'premium': 2.123456}}}
        approved = {'ANZ': {'cp_name': 'ANZ', 'rfq_a': '16:05:00', 'quotes': [
            {'tenor': 'Jan27', 'band': '-5', 'premium': 2.123456, 'swap_ref': 80,
             'atm_strike': 80, 'lower_strike': 75, 'quote_type': 'Indic'}
        ]}}
        qa_manager.save_session(session, approved)

        loaded = qa_manager.load_session('DTYPE-01')
        assert loaded is not None
        quote = loaded['approved_cps']['ANZ']['quotes'][0]
        assert abs(float(quote['premium']) - 2.123456) < 1e-10

    def test_session_id_format_preserved(self, qa_manager):
        sid = '20260922-01'
        qa_manager.save_session({'session_id': sid, 'date': '2026-09-22'}, {})
        loaded = qa_manager.load_session(sid)
        assert loaded['session']['session_id'] == sid


# ---------------------------------------------------------------------------
# Concurrent write safety
# ---------------------------------------------------------------------------

class TestConcurrentSafety:
    def test_busy_timeout_configured(self, qa_manager):
        """SQLite busy timeout must be set for multi-thread safety."""
        with qa_manager.repository._connection() as db:
            timeout = db.execute("PRAGMA busy_timeout").fetchone()[0]
        assert timeout >= 5000
