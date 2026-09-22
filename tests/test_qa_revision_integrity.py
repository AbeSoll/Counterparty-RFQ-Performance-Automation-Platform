"""QA tests for counterparty directory, revision history, and immutability — Risk score 15.

Validates that: category changes never rewrite frozen session evidence; deactivation
does not erase an RFQ's financial record; save_change enforces validation rules;
immutability triggers block UPDATE/DELETE; and effective-date ordering is respected.

Uses disposable temp databases; no operational data.
"""
import json
import os
import sqlite3
import tempfile
import pytest
from datetime import date, timedelta
from pathlib import Path
from unittest.mock import patch

from counterparty_store import directory, save_change, today, frozen_directory
from session_manager import SessionManager
from workbook_import.models import ImportFailure


@pytest.fixture
def qa_env():
    """Fresh disposable environment for every test."""
    temp = tempfile.TemporaryDirectory()
    manager = SessionManager(storage_dir=Path(temp.name), write_json_backup=False)
    repo = manager.repository
    yield manager, repo
    temp.cleanup()


def _change(repo, code, category='ISDA', active=True, effective=None, **extra):
    with repo._connection() as db:
        row = db.execute('SELECT MAX(id) FROM counterparty_changes WHERE code=?', (code,)).fetchone()
    payload = dict(code=code, name=f'{code} test', classification=category, active=active,
                   effective_from=effective or today(), reason='QA test decision', expected_version=row[0])
    payload.update(extra)
    save_change(repo, payload, 'CORP\\qa-user')
    return payload


def _save_rfq(manager, sequence, cp='SUMI', day=None):
    day = day or today()
    sid = day.replace('-', '') + '-' + str(sequence).zfill(2)
    session = dict(session_id=sid, date=day, exercise_sequence=sequence, rfq_t='16:00:00',
                   tenors=['Jan27'], bands=['-5'], bbg_benchmarks={
                       'Jan27|-5': dict(premium=2.6, atm_strike=80, lower_strike=75)})
    responses = {cp: dict(cp_name=cp, rfq_a='16:05:00', quotes=[dict(
        tenor='Jan27', band='-5', premium=2.5, swap_ref=80, atm_strike=80,
        lower_strike=75, quote_type='Indic')])} if cp else {}
    manager.save_session(session, responses)
    return manager.load_session(sid)


# ---------------------------------------------------------------------------
# Frozen evidence integrity
# ---------------------------------------------------------------------------

class TestFrozenEvidence:
    """Changing a CP category today must not alter what was recorded in past RFQs."""

    def test_category_change_does_not_rewrite_older_rfq(self, qa_env):
        manager, repo = qa_env
        first = _save_rfq(manager, 1)
        original_classification = first['session']['counterparty_snapshot']['SUMI']['classification']

        # Change SUMI from Non-ISDA to ISDA
        _change(repo, 'SUMI', 'ISDA')
        second = _save_rfq(manager, 2)

        # First RFQ must retain original category
        reloaded_first = manager.load_session(first['session']['session_id'])
        assert reloaded_first['session']['counterparty_snapshot']['SUMI']['classification'] == original_classification
        # Second RFQ must use new category
        assert second['session']['counterparty_snapshot']['SUMI']['classification'] == 'ISDA'

    def test_deactivation_does_not_erase_historical_rfq(self, qa_env):
        manager, repo = qa_env
        first = _save_rfq(manager, 1)
        _change(repo, 'SUMI', active=False, category='Non-ISDA')

        reloaded = manager.load_session(first['session']['session_id'])
        assert 'SUMI' in reloaded['session']['counterparty_snapshot']
        assert reloaded['approved_cps']['SUMI']['quotes'][0]['premium'] == 2.5


# ---------------------------------------------------------------------------
# save_change validation
# ---------------------------------------------------------------------------

class TestSaveChangeValidation:
    def test_code_must_be_uppercase_alphanumeric(self, qa_env):
        _, repo = qa_env
        with pytest.raises(ValueError, match="letters"):
            _change(repo, '')

    def test_name_required_max_100_chars(self, qa_env):
        _, repo = qa_env
        with pytest.raises(ValueError, match="Name"):
            _change(repo, 'ANZ', name='')

    def test_reason_required(self, qa_env):
        _, repo = qa_env
        with pytest.raises(ValueError, match="reason"):
            _change(repo, 'ANZ', reason='')

    def test_invalid_category_rejected(self, qa_env):
        _, repo = qa_env
        with pytest.raises(ValueError, match="ISDA"):
            _change(repo, 'ANZ', category='Invalid')

    def test_future_effective_date_allowed(self, qa_env):
        _, repo = qa_env
        future = (date.today() + timedelta(days=30)).isoformat()
        _change(repo, 'ANZ', effective=future)
        with repo._connection() as db:
            changes = db.execute(
                'SELECT effective_from FROM counterparty_changes WHERE code=? ORDER BY id DESC LIMIT 1',
                ('ANZ',)
            ).fetchone()
        assert changes['effective_from'] == future

    def test_past_effective_date_rejected(self, qa_env):
        _, repo = qa_env
        past = (date.today() - timedelta(days=1)).isoformat()
        with pytest.raises(ValueError, match="today or later"):
            _change(repo, 'ANZ', effective=past)

    def test_optimistic_concurrency_rejects_stale_version(self, qa_env):
        _, repo = qa_env
        _change(repo, 'ANZ')
        with pytest.raises(ImportFailure):
            # expected_version=None (stale) should conflict
            with repo._connection() as db:
                row = db.execute('SELECT MAX(id) FROM counterparty_changes WHERE code=?', ('ANZ',)).fetchone()
            stale_version = row[0] - 1 if row[0] else None
            save_change(repo, dict(
                code='ANZ', name='ANZ test', classification='ISDA', active=True,
                effective_from=today(), reason='Stale write', expected_version=stale_version
            ), 'CORP\\qa-user')


# ---------------------------------------------------------------------------
# Immutability triggers
# ---------------------------------------------------------------------------

class TestImmutabilityTriggers:
    def test_cannot_update_counterparty_changes(self, qa_env):
        _, repo = qa_env
        with pytest.raises((sqlite3.IntegrityError, sqlite3.OperationalError), match="immutable"):
            with repo._connection() as db:
                db.execute('UPDATE counterparty_changes SET reason=? WHERE code=?', ('hacked', 'ANZ'))

    def test_cannot_delete_counterparty_changes(self, qa_env):
        _, repo = qa_env
        with pytest.raises((sqlite3.IntegrityError, sqlite3.OperationalError), match="immutable"):
            with repo._connection() as db:
                db.execute('DELETE FROM counterparty_changes WHERE code=?', ('ANZ',))

    def test_rfq_baselines_triggers_exist(self, qa_env):
        """Verify the triggers are defined even if baselines table is empty on fresh DBs."""
        _, repo = qa_env
        with repo._connection() as db:
            triggers = {
                row[0] for row in
                db.execute("SELECT name FROM sqlite_master WHERE type='trigger'").fetchall()
            }
        for action in ('UPDATE', 'DELETE'):
            trigger_name = f'retain_rfq_counterparty_baselines_{action}'
            assert trigger_name in triggers, f"Missing trigger: {trigger_name}"

    def test_baselines_trigger_fires_when_data_exists(self, qa_env):
        """Insert a baseline manually, then verify the trigger blocks modification."""
        manager, repo = qa_env
        saved = _save_rfq(manager, 1)
        sid = saved['session']['session_id']
        # Manually insert a baseline row to simulate migration data
        with repo._connection() as db:
            existing = db.execute('SELECT 1 FROM rfq_counterparty_baselines WHERE session_id=?', (sid,)).fetchone()
            if not existing:
                db.execute('INSERT INTO rfq_counterparty_baselines VALUES(?,?)', (sid, '{}'))
        # Now the trigger should fire
        with pytest.raises((sqlite3.IntegrityError, sqlite3.OperationalError), match="immutable"):
            with repo._connection() as db:
                db.execute('UPDATE rfq_counterparty_baselines SET snapshot_json=? WHERE session_id=?', ('{"hacked":true}', sid))



# ---------------------------------------------------------------------------
# Directory view queries
# ---------------------------------------------------------------------------

class TestDirectoryQueries:
    def test_directory_reflects_latest_change(self, qa_env):
        _, repo = qa_env
        _change(repo, 'ANZ', category='ISDA')
        with repo._connection() as db:
            d = directory(db, today())
        assert d['ANZ']['classification'] == 'ISDA'

    def test_merc_is_deactivated_by_migration(self, qa_env):
        _, repo = qa_env
        with repo._connection() as db:
            d = directory(db, today(), active_only=True)
        assert 'MERC' not in d

    def test_merc_still_in_full_directory(self, qa_env):
        _, repo = qa_env
        with repo._connection() as db:
            d = directory(db, today(), active_only=False)
        assert 'MERC' in d
        assert d['MERC']['active'] == 0
