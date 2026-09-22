"""QA boundary probes using a real HTTP server and disposable SQLite database.

These tests intentionally expose regressions rather than relaxing expectations.
No Bloomberg desktop, working workbook or operational database is used.
"""
import http.client
import gc
import json
import os
from unittest.mock import patch

import pytest
import test_bbg_screen_http as harness


@pytest.fixture
def api():
    fixture = harness.TestBloombergScreenAutomationHTTP()
    fixture.setUp()
    try:
        yield fixture
    finally:
        gc.collect()
        fixture.tearDown()


def request(api, method, path, payload=None, raw=None):
    connection = http.client.HTTPConnection('127.0.0.1', api.server.server_port, timeout=5)
    try:
        body = raw if raw is not None else json.dumps(payload).encode() if payload is not None else None
        connection.request(method, path, body, {'Content-Type': 'application/json'})
        response = connection.getresponse()
        return response.status, dict(response.getheaders()), json.loads(response.read())
    finally:
        connection.close()


@pytest.mark.parametrize('path,key,kind', [
    ('/api/version', 'backend_version', str),
    ('/api/sessions', 'sessions', list),
    ('/api/counterparties', 'counterparties', list),
])
def test_get_response_contract(api, path, key, kind):
    status, headers, body = request(api, 'GET', path)
    assert status == 200
    assert headers['Content-Type'].startswith('application/json')
    assert isinstance(body[key], kind)
    assert isinstance(body['revision_tokens'], dict)
    assert body['revision_tokens']['session_id'] == api.context()['session_id']


@pytest.mark.parametrize('path', [
    '/api/session', '/api/sessions/new', '/api/sessions/delete', '/api/parse',
    '/api/approve', '/api/counterparties', '/api/bbg-benchmark',
    '/api/bbg-capture/start', '/api/bbg-capture/stop',
])
def test_viewer_rejects_mutation_without_changing_revision(api, path):
    before = api.manager.load_session(api.context()['session_id'])
    with patch.dict(os.environ, {'RFQ_VIEWER_MODE': '1'}):
        status, _, body = request(api, 'POST', path, api.context())
    assert status == 403
    assert body['code'] == 'read_only_viewer'
    assert api.manager.load_session(api.context()['session_id']) == before


@pytest.mark.parametrize('path', ['/api/workbook-sources', '/api/import-previews', '/api/ingest-master-excel'])
def test_retired_import_disabled(api, path):
    with patch.dict(os.environ, {'RFQ_ENABLE_WORKBOOK_IMPORT': '0'}):
        status, _, body = request(api, 'POST', path, {})
    assert status == 403
    assert body['code'] == 'workbook_import_disabled'


@pytest.mark.parametrize('raw', [b'[]', b'null', b'"text"', b'42', b'{broken'])
def test_counterparty_invalid_json_shape_returns_client_error(api, raw):
    before = request(api, 'GET', '/api/counterparties')[2]['history']
    status, _, body = request(api, 'POST', '/api/counterparties', raw=raw)
    assert 400 <= status < 500
    assert isinstance(body.get('error'), str)
    assert request(api, 'GET', '/api/counterparties')[2]['history'] == before


def test_unknown_post_route_is_json_404(api):
    status, headers, body = request(api, 'POST', '/api/qa-nonexistent', {})
    assert status == 404
    assert headers['Content-Type'].startswith('application/json')
    assert isinstance(body.get('error'), str)


def test_unknown_get_route_is_json_404(api):
    status, headers, body = request(api, 'GET', '/api/qa-nonexistent')
    assert status == 404
    assert headers['Content-Type'].startswith('application/json')
    assert isinstance(body.get('error'), str)

