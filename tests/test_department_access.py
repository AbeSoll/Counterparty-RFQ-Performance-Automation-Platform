"""Synthetic access and browser-isolation proofs; no Operator records are opened."""
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from urllib.parse import urlencode

from rfq_platform.infrastructure.department_access import (
    DepartmentAccess, DepartmentApplication, public_origin, save_user,
)


ROOT = Path(__file__).resolve().parents[1]


class DepartmentAccessTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.accounts = Path(self.temp.name) / 'accounts.json'
        self.password = 'synthetic-password-2030'
        save_user(self.accounts, 'alice', self.password, 'operator')
        self.now = 1000.0
        self.access = DepartmentAccess(self.accounts, clock=lambda: self.now)

    def test_credentials_are_hashed_and_reset_revokes_the_session(self):
        self.assertNotIn(self.password, self.accounts.read_text())
        token, code = self.access.login('alice', self.password)
        self.assertEqual(code, 200)
        self.assertEqual(self.access.session(token).role, 'operator')
        save_user(self.accounts, 'alice', 'replacement-password-2030', 'viewer')
        self.assertIsNone(self.access.session(token))

    def test_expiry_logout_and_failed_login_throttling(self):
        token, _ = self.access.login('alice', self.password)
        self.now += 1800
        self.assertIsNone(self.access.session(token))
        token, _ = self.access.login('alice', self.password)
        self.access.logout(token)
        self.assertIsNone(self.access.session(token))
        for _ in range(10):
            self.assertEqual(self.access.login('alice', 'incorrect')[1], 401)
        self.assertEqual(self.access.login('alice', self.password)[1], 429)
        self.now += 301
        self.assertEqual(self.access.login('alice', self.password)[1], 200)

    def test_http_access_is_loopback_only_and_origins_are_strict(self):
        self.assertEqual(public_origin('http://127.0.0.1:8081'), 'http://127.0.0.1:8081')
        self.assertEqual(public_origin('http://10.1.2.3:8081'), 'http://10.1.2.3:8081')
        self.assertEqual(public_origin('http://rfq-host.petronas.intra:8081'), 'http://rfq-host.petronas.intra:8081')
        for origin in ('http://8.8.8.8:8081', 'http://example.com:8081', 'https://user:pass@example.com',
                       'https://example.com/path', 'https://example.com/?a=1'):
            with self.assertRaises(ValueError):
                public_origin(origin)

    def test_storage_rejects_links_before_opening_any_database(self):
        from unittest.mock import patch
        from department_server import validate_storage
        root = Path(self.temp.name) / 'department-preview'
        root.mkdir()
        outside = Path(self.temp.name) / 'operator-sentinel.db'
        outside.write_bytes(b'SYNTHETIC OPERATOR SENTINEL')
        os.link(outside, root / 'rfq_department.db')
        with patch('runtime_paths.ROOT', Path(self.temp.name) / 'runtime'):
            with self.assertRaises(ValueError):
                validate_storage(root)
        self.assertEqual(outside.read_bytes(), b'SYNTHETIC OPERATOR SENTINEL')
        (root / 'rfq_department.db').unlink()
        (root / 'sessions').mkdir()
        os.link(outside, root / 'sessions' / 'synthetic.json')
        with patch('runtime_paths.ROOT', Path(self.temp.name) / 'runtime'):
            with self.assertRaises(ValueError):
                validate_storage(root)
        self.assertEqual(outside.read_bytes(), b'SYNTHETIC OPERATOR SENTINEL')

    def test_real_routes_keep_two_users_and_two_browsers_independent(self):
        # A subprocess is required: the ordinary web controller may already be
        # imported by other tests and must never be repointed to another database.
        script = r'''
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
import io, json, os
from pathlib import Path
from urllib.parse import urlencode
from unittest.mock import patch
from wsgiref.util import setup_testing_defaults
from department_server import create_application
from rfq_platform.infrastructure.department_access import save_user
from rfq_platform.infrastructure.department_context import current_department_session

root=Path(os.environ['DEPARTMENT_TEST_ROOT'])/'department-preview'
password='synthetic-password-2030'
for user,role in [('alice','operator'),('bob','operator'),('reader','viewer')]:
    save_user(root/'accounts.json',user,password,role)
with patch('runtime_paths.ROOT', Path(os.environ['DEPARTMENT_TEST_ROOT'])/'runtime'):
    app=create_application(root,'http://127.0.0.1:8081')
web=app.web
original_session=web.current_session
original_drafts=web.parse_drafts
assert web.session_manager.db_path == root/'rfq_department.db'
for day in ('2030-01-01','2030-01-02'):
    snapshot=deepcopy(web.current_session.to_dict())
    snapshot.update(session_id=day.replace('-','')+'-01', date=day, rfq_t=day+'T12:00:00+08:00')
    web.session_manager.save_session(snapshot,{})

def request(path, token='', method='GET', body=None, origin='http://127.0.0.1:8081', host='127.0.0.1:8081', scheme='http', extra=None):
    env={}; setup_testing_defaults(env)
    raw=(urlencode(body).encode() if path=='/department/login' else json.dumps(body or {}).encode()) if method=='POST' else b''
    env.update(REQUEST_METHOD=method,PATH_INFO=path,HTTP_HOST=host,HTTP_ORIGIN=origin,
       CONTENT_LENGTH=str(len(raw)),CONTENT_TYPE='application/x-www-form-urlencoded' if path=='/department/login' else 'application/json',
       HTTP_COOKIE='rfq_department='+token if token else '',QUERY_STRING='',REMOTE_ADDR='127.0.0.1',SERVER_PORT='8081',**{'wsgi.input':io.BytesIO(raw),'wsgi.url_scheme':scheme})
    env.update(extra or {})
    captured={}
    def start(status,headers): captured.update(status=int(status.split()[0]),headers=dict(headers))
    chunks=app(env,start)
    try: content=b''.join(chunks)
    finally:
        if hasattr(chunks,'close'): chunks.close()
    captured['body']=json.loads(content) if captured['headers'].get('Content-Type','').startswith('application/json') else content
    assert current_department_session() is None
    return captured

def login(user):
    response=request('/department/login',method='POST',body={'username':user,'password':password})
    assert response['status']==200,response
    cookie=response['headers']['Set-Cookie']
    assert 'HttpOnly' in cookie and 'SameSite=Strict' in cookie
    return cookie.split(';')[0].split('=',1)[1]

assert request('/api/session')['status']==401
assert request('/')['status']==303
assert request('/department/login')['status']==200
assert request('/theme.js')['status']==200
assert request('/department/login',method='POST',body={'username':'alice','password':password},origin='https://evil.invalid')['status']==403
assert request('/api/session',host='evil.invalid')['status']==400
alice,bob,reader=login('alice'),login('bob'),login('reader')
alice_other_browser=login('alice')
assert request('/api/version',alice)['body']['operator_name']=='alice'
assert request('/api/version',reader)['body']['is_read_only'] is True
for token,sid in [(alice,'20300101-01'),(bob,'20300102-01'),(alice_other_browser,'20300102-01')]:
    assert request('/api/sessions/load',token,'POST',{'session_id':sid})['status']==200
def selected(token): return request('/api/session',token)['body']['session']['session_id']
assert selected(alice)=='20300101-01'
assert selected(bob)=='20300102-01'
assert selected(alice_other_browser)=='20300102-01'
with ThreadPoolExecutor(max_workers=4) as workers:
    results=list(workers.map(lambda item: selected(item[0])==item[1], [(alice,'20300101-01'),(bob,'20300102-01')]*10))
assert all(results)
assert request('/api/sessions/load',reader,'POST',{'session_id':'20300101-01'})['status']==200
assert request('/api/sessions/new',reader,'POST',{'date':'2030-01-03'})['status']==403
assert request('/api/sessions/new',alice,'POST',{'date':'2030-01-03'},origin='https://evil.invalid')['status']==403
for path in ('/api/bbg-status','/api/bbg-capture/start'):
    response=request(path,alice,'POST' if path!='/api/bbg-status' else 'GET',{'action':'fetch'},extra={'HTTP_X_RFQ_CAPTURE':'1'})
    assert response['status']==403,response
    assert response['body']['code']=='department_benchmark_unavailable'
for path in ('/api/bbg-api-prices','/api/bbg-benchmark'):
    response=request(path,alice,'POST',{'action':'plan'})
    assert response['body'].get('code')!='department_benchmark_unavailable',response
assert request('/api/bbg-api-prices',reader,'POST',{'action':'plan'})['body'].get('code')!='department_benchmark_unavailable'
assert request('/api/sessions/load',bob,'POST',{'session_id':'missing'})['status']==404
assert selected(alice)=='20300101-01' and selected(bob)=='20300102-01'
alice_state=app.access.session(alice); bob_state=app.access.session(bob)
draft=alice_state.parse_store.put({'cp_name':'SYNTHETIC'})
assert bob_state.parse_store.get(draft) is None
request('/api/sessions/load',bob,'POST',{'session_id':'20300102-01'})
assert alice_state.parse_store.get(draft) is not None
# Exercise the actual authenticated API -> mapping -> preview -> save path using
# synthetic Bloomberg transport, for both standard ATM and exact Flexible RFQs.
import sys, threading
sys.path.insert(0,str(Path.cwd()/'tests'))
from test_bop_benchmarks import fixture, NET
from rfq_platform.application.flexible_benchmarks import PRICE_FIELDS
for legacy in (True,False):
    rfq,mapping,provider=fixture(legacy=legacy)
    if not legacy:
        rfq.update(session_id='20261004-02',exercise_sequence=2)
    web.session_manager.save_session(rfq,{})
    for token in (alice,bob):
        assert request('/api/sessions/load',token,'POST',{'session_id':rfq['session_id']})['status']==200
    binding=request('/api/version',alice)['body']['revision_tokens']
    with patch.object(web,'bop_api_resources',return_value=(mapping,provider,[])):
        planned=request('/api/bbg-api-prices',alice,'POST',{**binding,'action':'plan'})
        assert planned['status']==200 and planned['body']['ready'],planned
        assert request('/api/bbg-api-prices',reader,'POST',{**binding,'action':'fetch'})['status']==403
        fetched=request('/api/bbg-api-prices',alice,'POST',{**binding,'action':'fetch'})
    assert fetched['status']==200 and fetched['body']['complete'],fetched
    data=fetched['body']
    assert not web.session_manager.load_session(rfq['session_id'])['session'].get('benchmarks' if not legacy else 'bbg_benchmarks')
    values=data['benchmarks'] if legacy else [dict(structure_id=k,valuation_at=q['valuation_at'],
        **{field:q[field] for field in PRICE_FIELDS}) for k,q in data['benchmarks'].items()]
    save={**binding,'preview_id':data['preview_id'],'benchmarks':values}
    # Same RFQ/revision in another browser still cannot use Alice's preview.
    assert request('/api/bbg-benchmark',bob,'POST',save)['status']==409
    saved=request('/api/bbg-benchmark',alice,'POST',save)
    assert saved['status']==200,saved
    stored=web.session_manager.load_session(rfq['session_id'])['session']
    assert (stored['bbg_benchmarks']['Jan27|-7']['premium'] if legacy else stored['benchmarks'][0]['net_premium'])==NET

# SDK waits must release the workspace lock. A late result must be discarded if
# the browser changed RFQ, and another fetch must receive a bounded busy response.
rfq,mapping,provider=fixture()
rfq.update(session_id='20261004-02',exercise_sequence=2)
request('/api/sessions/load',alice,'POST',{'session_id':rfq['session_id']})
binding=request('/api/version',alice)['body']['revision_tokens']
started,finish=threading.Event(),threading.Event()
original_reference=provider.reference_data
def slow_reference(*args,**kwargs):
    started.set()
    assert finish.wait(10)
    return original_reference(*args,**kwargs)
provider.reference_data=slow_reference
with patch.object(web,'bop_api_resources',return_value=(mapping,provider,[])), ThreadPoolExecutor(max_workers=2) as workers:
    future=workers.submit(request,'/api/bbg-api-prices',alice,'POST',{**binding,'action':'fetch'})
    try:
        assert started.wait(5)
        assert request('/api/session',bob)['status']==200
        busy=request('/api/bbg-api-prices',bob,'POST',{**binding,'action':'fetch'})
        assert busy['status']==503 and busy['body']['code']=='BBG_BUSY',busy
        request('/api/sessions/load',alice,'POST',{'session_id':'20300101-01'})
    finally:
        finish.set()
    late=future.result(10)
    assert late['status']==409 and 'preview_id' not in late['body'],late
# Restore selections for the remaining failure/logout tests.
request('/api/sessions/load',alice,'POST',{'session_id':'20300101-01'})
request('/api/sessions/load',bob,'POST',{'session_id':'20300102-01'})
with patch.object(web.DashboardHandler,'_handle_get_session',side_effect=RuntimeError('SYNTHETIC failure')):
    assert request('/api/session',alice)['status']==500
assert selected(bob)=='20300102-01'
assert web.current_session is original_session and web.parse_drafts is original_drafts
secure_app=type(app)(web,app.access,'https://rfq.example.internal')
assert '; Secure' in secure_app.cookie(alice)
assert request('/department/logout',alice,'POST')['status']==200
assert request('/api/session',alice)['status']==401
assert selected(bob)=='20300102-01'
# Removing all saved RFQs must leave a new, stable blank configuration, never a
# deleted ID or the startup RFQ's data. Use the live deletion route and its tokens.
for sid in ('20300101-01','20300102-01','20261004-01','20261004-02'):
    request('/api/sessions/load',bob,'POST',{'session_id':sid})
    binding=request('/api/version',bob)['body']['revision_tokens']
    assert request('/api/sessions/delete',bob,'POST',binding)['status']==200
blank=request('/api/session',bob)['body']['session']
assert blank['session_id'] not in {'20300101-01','20300102-01'}
assert blank['bbg_benchmarks']=={}
assert selected(bob)==blank['session_id']
print('Department integration passed: sign-in, roles, CSRF, concurrent browser selection, draft isolation, failure restoration, Bloomberg denial, logout.')
'''
        env = {**os.environ, 'DEPARTMENT_TEST_ROOT': self.temp.name, 'PYTHONDONTWRITEBYTECODE': '1'}
        result = subprocess.run([sys.executable, '-B', '-c', script], cwd=ROOT,
                                env=env, capture_output=True, text=True, timeout=90)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)


if __name__ == '__main__':
    unittest.main()
