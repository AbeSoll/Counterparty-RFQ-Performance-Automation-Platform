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
    assert body.get('code') == 'invalid_json'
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


def test_static_path_traversal_is_blocked(api):
    connection = http.client.HTTPConnection('127.0.0.1', api.server.server_port, timeout=5)
    try:
        connection.request('GET', '/../../../../../../Windows/win.ini')
        response = connection.getresponse()
        assert response.status == 404
    finally:
        connection.close()


def test_body_size_limit_enforced(api, monkeypatch):
    import web_app
    monkeypatch.setattr(web_app, 'MAX_BODY_BYTES', 100)
    oversized = b'{"data": "' + (b'x' * 200) + b'"}'
    status, _, body = request(api, 'POST', '/api/sessions/load', raw=oversized)
    assert status == 413
    assert body.get('code') == 'payload_too_large'


def test_json_response_gzip_compression():
    import gzip
    import io
    from unittest.mock import Mock
    from web_app import DashboardHandler

    handler = Mock(spec=DashboardHandler)
    handler.path = "/api/test"
    handler.headers = {"Accept-Encoding": "gzip, deflate"}
    handler.wfile = io.BytesIO()
    sent_headers = {}
    handler.send_header = lambda k, v: sent_headers.__setitem__(k, v)
    handler.send_response = lambda s: None
    handler.end_headers = lambda: None

    # Payload larger than 10KB
    large_payload = {"items": ["item_" + str(i) * 50 for i in range(500)]}
    DashboardHandler._json_response(handler, large_payload)

    assert sent_headers.get("Content-Encoding") == "gzip"
    compressed_bytes = handler.wfile.getvalue()
    decompressed = gzip.decompress(compressed_bytes)
    result = json.loads(decompressed)
    assert result["items"] == large_payload["items"]
    assert "revision_tokens" in result



def test_unexpected_api_errors_have_safe_messages(api, caplog):
    from web_app import DashboardHandler
    private = 'SYNTHETIC_PRIVATE_EXCEPTION_CONTENT'
    for method, path, target, payload in [
        ('GET', '/api/sessions', '_handle_list_sessions', None),
        ('POST', '/api/bbg-api-prices', '_handle_bbg_api_prices', {}),
    ]:
        with patch.object(DashboardHandler, target, side_effect=RuntimeError(private)):
            status, headers, body = request(api, method, path, payload)
        assert status == 500
        assert headers['Content-Type'].startswith('application/json')
        assert body['code'] == 'internal_error'
        assert body['request_id']
        assert 'Check saved changes' in body['error']
        assert private not in json.dumps(body)
    assert 'RuntimeError' in caplog.text
    assert private not in caplog.text


def test_caught_server_errors_are_safe_and_validation_remains_actionable(api):
    from web_app import DashboardHandler
    for status_code in (422, 500):
        with patch.object(DashboardHandler, '_handle_list_sessions',
                          lambda self: self._json_response({'error': 'Enter HH:MM:SS.', 'debug': 'SYNTHETIC_PRIVATE'}, status_code)):
            status, _, body = request(api, 'GET', '/api/sessions')
        assert status == status_code
        if status == 422:
            assert body['error'] == 'Enter HH:MM:SS.'
        else:
            assert body['code'] == 'internal_error'
            assert 'SYNTHETIC_PRIVATE' not in json.dumps(body)


def test_missing_web_page_has_app_recovery_and_head_is_bodyless(api):
    connection = http.client.HTTPConnection('127.0.0.1', api.server.server_port, timeout=5)
    try:
        for method in ('GET', 'HEAD'):
            connection.request(method, '/missing-qa-page')
            response = connection.getresponse()
            content = response.read().decode('utf-8')
            assert response.status == 404
            assert 'no-store' in response.getheader('Cache-Control')
            if method == 'GET':
                assert 'Page not found' in content
                assert 'Back to dashboard' in content
                assert 'Python' not in content
                assert '{{title}}' not in content
            else:
                assert content == ''
    finally:
        connection.close()
