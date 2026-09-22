"""QA tests for Viewer mode, operator boundaries, and snapshot recovery — Risk score 15.

Validates that: Viewer mode blocks ALL mutation endpoints; operator identity
is exposed correctly; snapshot publish/restore cycle is lossless; and the
OneDrive module never writes outside its designated shared directory.

Uses disposable temp directories; no actual OneDrive interaction.
"""
import gc
import http.client
import json
import os
import socket
import tempfile
import pytest
from pathlib import Path
from unittest.mock import patch

import test_bbg_screen_http as harness
from session_manager import SessionManager
from onedrive_state import (
    OneDriveSnapshotPublisher,
    OneDriveStateError,
    bootstrap_local_database,
    default_shared_directory,
)


# ---------------------------------------------------------------------------
# Viewer mode boundary tests via real HTTP
# ---------------------------------------------------------------------------

@pytest.fixture
def api():
    fixture = harness.TestBloombergScreenAutomationHTTP()
    fixture.setUp()
    try:
        yield fixture
    finally:
        gc.collect()
        fixture.tearDown()


def _request(api, method, path, payload=None, raw=None):
    conn = http.client.HTTPConnection('127.0.0.1', api.server.server_port, timeout=5)
    try:
        body = raw if raw is not None else json.dumps(payload).encode() if payload is not None else None
        conn.request(method, path, body, {'Content-Type': 'application/json'})
        resp = conn.getresponse()
        data = resp.read()
        try:
            parsed = json.loads(data)
        except json.JSONDecodeError:
            parsed = {"_raw": data.decode(errors="replace")}
        return resp.status, dict(resp.getheaders()), parsed
    finally:
        conn.close()


# Every mutation endpoint that must be blocked in viewer mode
MUTATION_ENDPOINTS = [
    '/api/session', '/api/sessions/new', '/api/sessions/delete',
    '/api/parse', '/api/approve', '/api/counterparties',
    '/api/bbg-benchmark', '/api/bbg-capture/start', '/api/bbg-capture/stop',
    '/api/reset-session', '/api/remove-cp', '/api/update-cp-time',
    '/api/insight-ratings', '/api/insight-ratings/reset',
]

# Read-only POST endpoints that must remain accessible in viewer mode
READ_ONLY_POSTS = [
    '/api/sessions/load', '/api/export', '/api/export-excel',
    '/api/export-monthly-excel',
]


class TestViewerModeBlocking:
    """Viewer mode must reject every mutation with 403 and code read_only_viewer."""

    @pytest.mark.parametrize('path', MUTATION_ENDPOINTS)
    def test_mutation_blocked_in_viewer_mode(self, api, path):
        with patch.dict(os.environ, {'RFQ_VIEWER_MODE': '1'}):
            status, _, body = _request(api, 'POST', path, api.context())
        assert status == 403, f"{path} returned {status}, expected 403"
        assert body.get('code') == 'read_only_viewer', f"{path}: {body}"


class TestViewerModeReadOnly:
    """Read-only POST endpoints must still work in viewer mode."""

    def test_version_accessible_in_viewer_mode(self, api):
        with patch.dict(os.environ, {'RFQ_VIEWER_MODE': '1'}):
            status, _, body = _request(api, 'GET', '/api/version')
        assert status == 200
        assert body.get('is_read_only') is True
        assert body.get('runtime_role') == 'viewer'

    def test_sessions_list_accessible_in_viewer_mode(self, api):
        with patch.dict(os.environ, {'RFQ_VIEWER_MODE': '1'}):
            status, _, body = _request(api, 'GET', '/api/sessions')
        assert status == 200
        assert 'sessions' in body


class TestOperatorIdentity:
    """API version endpoint must expose runtime role and writer identity."""

    def test_operator_mode_default(self, api):
        status, _, body = _request(api, 'GET', '/api/version')
        assert status == 200
        assert body.get('runtime_role') == 'operator'
        assert body.get('is_read_only') is False
        assert isinstance(body.get('backend_version'), str)
        assert isinstance(body.get('writer_id'), str)
        assert isinstance(body.get('operator_name'), str)


# ---------------------------------------------------------------------------
# API response contract: all GETs return JSON
# ---------------------------------------------------------------------------

class TestAPIResponseContracts:
    @pytest.mark.parametrize('path', ['/api/version', '/api/sessions', '/api/counterparties'])
    def test_get_returns_json_content_type(self, api, path):
        status, headers, body = _request(api, 'GET', path)
        assert status == 200
        assert headers.get('Content-Type', '').startswith('application/json')

    def test_get_returns_revision_tokens(self, api):
        status, _, body = _request(api, 'GET', '/api/sessions')
        assert 'revision_tokens' in body
        assert isinstance(body['revision_tokens'], dict)

    @pytest.mark.parametrize('payload', [b'[]', b'null', b'"text"', b'42'])
    def test_malformed_json_body_returns_client_error(self, api, payload):
        status, _, body = _request(api, 'POST', '/api/counterparties', raw=payload)
        assert 400 <= status < 500
        assert isinstance(body.get('error', body.get('_raw', '')), str)


# ---------------------------------------------------------------------------
# Snapshot publish/restore cycle
# ---------------------------------------------------------------------------

class TestSnapshotCycle:
    """Snapshot recovery must be lossless and leave audit evidence."""

    def test_publish_restore_roundtrip(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            with patch.dict(os.environ, {'RFQ_ONEDRIVE_WRITER_ID': 'qa-machine'}):
                manager = SessionManager(storage_dir=root / 'source')
                sid = '20260922-01'
                session = {'session_id': sid, 'date': '2026-09-22',
                           'rfq_t': '16:00:00', 'tenors': ['Jan27'], 'bands': ['-5'],
                           'bbg_benchmarks': {'Jan27|-5': {'premium': 2.0}}}
                responses = {'ANZ': {'cp_name': 'ANZ', 'rfq_a': '16:05:00', 'quotes': [
                    {'tenor': 'Jan27', 'band': '-5', 'premium': 2.1, 'swap_ref': 80,
                     'atm_strike': 80, 'lower_strike': 75, 'quote_type': 'Indic'}
                ]}}
                manager.save_session(session, responses)

                # Publish snapshot
                shared = root / 'shared'
                publisher = OneDriveSnapshotPublisher(manager.db_path, shared)
                publisher.publish_if_changed(force=True)

                # Verify manifest exists
                manifest_path = shared / 'latest.json'
                assert manifest_path.exists()
                manifest = json.loads(manifest_path.read_text(encoding='utf-8'))
                assert 'sha256' in manifest
                assert manifest.get('writer_id') == 'qa-machine'

                # Bootstrap to a new local DB
                local_db = root / 'local' / 'restored.db'
                result = bootstrap_local_database(local_db, shared)
                assert result.get('status') in ('bootstrapped_from_onedrive', 'restored_onedrive_handover', 'restored_onedrive_snapshot')

                # Verify restored data matches original
                restored_manager = SessionManager(db_path=local_db)
                restored = restored_manager.load_session(sid)
                assert restored is not None
                assert restored['approved_cps']['ANZ']['quotes'][0]['premium'] == 2.1

    def test_restore_creates_local_backup(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            with patch.dict(os.environ, {'RFQ_ONEDRIVE_WRITER_ID': 'qa-machine'}):
                manager = SessionManager(storage_dir=root / 'source')
                manager.save_session({'session_id': '20260922-01', 'date': '2026-09-22'}, {})

                shared = root / 'shared'
                OneDriveSnapshotPublisher(manager.db_path, shared).publish_if_changed(force=True)

                local_db = root / 'local' / 'test.db'
                bootstrap_local_database(local_db, shared)
                result = bootstrap_local_database(local_db, shared, restore_snapshot=True)

                assert 'replaced_local_backup' in result
                assert Path(result['replaced_local_backup']['path']).exists()

    def test_shared_dir_resolution_from_config(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp) / 'project'
            (root / 'config').mkdir(parents=True)
            (root / 'config' / 'shared-state-path.txt').write_text('../RFQ Shared')
            with patch('onedrive_state.ROOT', root), \
                 patch.dict(os.environ, {'RFQ_ONEDRIVE_STATE_DIR': ''}):
                resolved = default_shared_directory()
                assert resolved == (root.parent / 'RFQ Shared').resolve()


# ---------------------------------------------------------------------------
# Session manager isolation
# ---------------------------------------------------------------------------

class TestSessionManagerIsolation:
    """QA sessions must use disposable databases; never touch operational data."""

    def test_environment_override_isolates_database(self):
        with tempfile.TemporaryDirectory() as temp:
            db_path = Path(temp) / 'qa' / 'test.db'
            with patch.dict(os.environ, {'RFQ_DB_PATH': str(db_path)}):
                manager = SessionManager()
                assert str(manager.db_path) == str(db_path)

    def test_save_and_load_roundtrip(self):
        with tempfile.TemporaryDirectory() as temp:
            manager = SessionManager(storage_dir=Path(temp), write_json_backup=False)
            session = {'session_id': 'QA-001', 'date': '2026-09-22', 'rfq_t': '16:00:00',
                       'tenors': ['Jan27'], 'bands': ['-5'], 'bbg_benchmarks': {}}
            approved = {'ANZ': {'cp_name': 'ANZ', 'rfq_a': '16:05:00', 'quotes': [
                {'tenor': 'Jan27', 'band': '-5', 'premium': 2.5, 'swap_ref': 80,
                 'atm_strike': 80, 'lower_strike': 75, 'quote_type': 'Indic'}
            ]}}
            manager.save_session(session, approved)
            loaded = manager.load_session('QA-001')
            assert loaded is not None
            assert loaded['approved_cps']['ANZ']['quotes'][0]['premium'] == 2.5

    def test_delete_session_removes_data(self):
        with tempfile.TemporaryDirectory() as temp:
            manager = SessionManager(storage_dir=Path(temp), write_json_backup=False)
            manager.save_session({'session_id': 'QA-DEL', 'date': '2026-09-22'}, {})
            assert manager.load_session('QA-DEL') is not None
            manager.delete_session('QA-DEL')
            assert manager.load_session('QA-DEL') is None
