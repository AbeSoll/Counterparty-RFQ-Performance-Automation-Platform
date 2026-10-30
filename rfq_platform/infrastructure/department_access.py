"""Authenticated WSGI boundary for the shared department workspace."""
from collections import OrderedDict
from email.message import Message
import hashlib
import hmac
from http.cookies import SimpleCookie, CookieError
from http import HTTPStatus
import io
import json
import logging
import os
from pathlib import Path
import re
import secrets
import tempfile
from threading import RLock
import time
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit

from .department_context import DepartmentSession, department_request, department_benchmark_route


COOKIE = 'rfq_department'
NOTICE = 'Use Bloomberg API for department requests. Screen capture is available on the host only.'
USERNAME = re.compile(r'[a-z0-9][a-z0-9._@-]{0,63}\Z')


def password_record(password):
    if not isinstance(password, str) or not 12 <= len(password) <= 1024:
        raise ValueError('Use a password containing 12 to 1024 characters.')
    salt = secrets.token_bytes(16)
    digest = hashlib.scrypt(password.encode('utf-8'), salt=salt, n=16384, r=8, p=1, dklen=32)
    return {'salt': salt.hex(), 'hash': digest.hex()}


def verify_password(password, record):
    if not isinstance(password, str) or len(password) > 1024:
        return False
    digest = hashlib.scrypt(password.encode('utf-8'), salt=bytes.fromhex(record['salt']),
                            n=16384, r=8, p=1, dklen=32)
    return hmac.compare_digest(digest.hex(), record['hash'])


def load_users(path):
    try:
        raw = json.loads(Path(path).read_text(encoding='utf-8'))
        users = raw['users']
        if raw.get('schema_version') != 1 or not isinstance(users, dict) or len(users) > 200:
            raise ValueError
        for name, record in users.items():
            if (not USERNAME.fullmatch(name) or record.get('role') not in {'viewer', 'operator'}
                    or not re.fullmatch('[a-f0-9]{32}', record.get('salt', ''))
                    or not re.fullmatch('[a-f0-9]{64}', record.get('hash', ''))):
                raise ValueError
        return users
    except (OSError, ValueError, TypeError, KeyError, AttributeError):
        raise ValueError('Department accounts are unavailable. Check the local account setup.') from None


def save_user(path, username, password, role):
    username = username.strip().lower()
    if not USERNAME.fullmatch(username) or role not in {'viewer', 'operator'}:
        raise ValueError('Use a valid username and select viewer or operator.')
    path = Path(path)
    users = load_users(path) if path.exists() else {}
    if username not in users and len(users) >= 200:
        raise ValueError('The department account limit has been reached.')
    users[username] = {**password_record(password), 'role': role}
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    handle, temporary = tempfile.mkstemp(prefix='accounts-', suffix='.tmp', dir=path.parent)
    try:
        with os.fdopen(handle, 'w', encoding='utf-8', newline='\n') as stream:
            json.dump({'schema_version': 1, 'users': users}, stream, indent=2)
            stream.flush()
            os.fsync(stream.fileno())
        os.chmod(temporary, 0o600)
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


INTRANET_SUFFIXES = ('.petronet.dir', '.petronas.intra', '.local', '.internal', '.lan')


def is_loopback_host(host):
    return host in {'127.0.0.1', 'localhost', '::1'}


def is_intranet_host(host):
    """Private IPv4 or corporate DNS names only; never a public internet host."""
    import ipaddress
    try:
        address = ipaddress.ip_address(host)
        return address.is_private and not address.is_link_local
    except ValueError:
        return '.' not in host or host.endswith(INTRANET_SUFFIXES)


def public_origin(value):
    parsed = urlsplit(value)
    if (parsed.scheme not in {'http', 'https'} or not parsed.hostname or parsed.username
            or parsed.password or parsed.path not in {'', '/'} or parsed.query or parsed.fragment):
        raise ValueError('Supply the website origin only, such as https://rfq.example.internal.')
    if parsed.scheme == 'http' and not (is_loopback_host(parsed.hostname) or is_intranet_host(parsed.hostname)):
        raise ValueError('Department access requires HTTPS outside the corporate network.')
    try:
        parsed.port
    except ValueError:
        raise ValueError('The website port is invalid.') from None
    return parsed.scheme + '://' + parsed.netloc.lower()


class DepartmentAccess:
    def __init__(self, accounts, clock=time.monotonic):
        self.accounts = Path(accounts)
        load_users(self.accounts)
        self.clock = clock
        self.lock = RLock()
        self.sessions = OrderedDict()
        self.attempts = OrderedDict()
        self.dummy = password_record(secrets.token_urlsafe(24))

    @staticmethod
    def fingerprint(record):
        return hashlib.sha256(json.dumps(record, sort_keys=True).encode()).hexdigest()

    def _prune(self, now):
        for token, session in list(self.sessions.items()):
            if now - session.seen >= 1800 or now - session.created >= 28800:
                del self.sessions[token]
        for key, attempts in list(self.attempts.items()):
            remaining = [stamp for stamp in attempts if now - stamp < 300]
            if remaining:
                self.attempts[key] = remaining
            else:
                del self.attempts[key]

    def login(self, username, password, previous=None):
        username = username.strip().lower()
        with self.lock:
            now = self.clock()
            self._prune(now)
            if (len(self.attempts.get(username, [])) >= 10
                    or len(self.attempts.get('*', [])) >= 120):
                return None, 429
            users = load_users(self.accounts)
            record = users.get(username)
            valid = verify_password(password, record or self.dummy)
            if not record or not valid:
                self.attempts.setdefault(username, []).append(now)
                self.attempts.setdefault('*', []).append(now)
                return None, 401
            self.attempts.pop(username, None)
            if previous:
                self.sessions.pop(previous, None)
            if len(self.sessions) >= 256:
                self.sessions.popitem(last=False)
            token = secrets.token_urlsafe(32)
            self.sessions[token] = DepartmentSession(username, record['role'], self.fingerprint(record), now, now)
            return token, 200

    def session(self, token):
        with self.lock:
            now = self.clock()
            self._prune(now)
            session = self.sessions.get(token)
            if session:
                record = load_users(self.accounts).get(session.username)
                if not record or not hmac.compare_digest(session.credential, self.fingerprint(record)):
                    del self.sessions[token]
                    return None
                session.seen = now
            return session

    def logout(self, token):
        with self.lock:
            self.sessions.pop(token, None)


class DepartmentApplication:
    """Keep authentication outside existing routes; preserve the domain implementation."""
    PUBLIC_ASSETS = {'/theme.js', '/styles.css', '/workspace.css', '/import.css',
                     '/department_login.js', '/assets/favicon.ico',
                     '/assets/petronas-logo-dark.svg', '/assets/petronas-logo-white.svg'}

    def __init__(self, web, access, origin):
        self.web = web
        self.access = access
        self.origin = public_origin(origin)
        self.secure = self.origin.startswith('https:')

    def cookie(self, token='', clear=False):
        value = f'{COOKIE}={token}; Path=/; HttpOnly; SameSite=Strict'
        value += '; Max-Age=0' if clear else '; Max-Age=28800'
        return value + ('; Secure' if self.secure else '')

    @staticmethod
    def token(environ):
        try:
            cookies = SimpleCookie(environ.get('HTTP_COOKIE', ''))
            return cookies[COOKIE].value if COOKIE in cookies else ''
        except CookieError:
            return ''

    def reply(self, start_response, status, payload=None, headers=()):
        content = json.dumps(payload or {}).encode('utf-8')
        start_response(f'{status} {HTTPStatus(status).phrase}', self.headers([
            ('Content-Type', 'application/json; charset=utf-8'),
            ('Content-Length', str(len(content))), *headers]))
        return [content]

    def headers(self, headers):
        # Authenticated financial responses must not enter a shared browser/proxy cache.
        headers = [(key, val) for key, val in headers if key.lower() not in {
            'cache-control', 'server', 'x-frame-options', 'x-content-type-options', 'referrer-policy'}]
        return [*headers, ('Cache-Control', 'no-store'), ('X-Frame-Options', 'DENY'),
                ('X-Content-Type-Options', 'nosniff'), ('Referrer-Policy', 'same-origin')]

    def __call__(self, environ, start_response):
        try:
            return self.dispatch(environ, start_response)
        except Exception as error:
            reference = secrets.token_hex(4)
            logging.getLogger('rfq.department').error('Department request %s: %s', reference, type(error).__name__)
            return self.reply(start_response, 500, {'error': 'The request could not be completed. Check saved changes before retrying.', 'request_id': reference})

    def dispatch(self, environ, start_response):
        method = environ.get('REQUEST_METHOD', 'GET')
        path = environ.get('PATH_INFO', '/')
        if environ.get('HTTP_HOST', '').lower() != urlsplit(self.origin).netloc:
            return self.reply(start_response, 400, {'error': 'Open the configured RFQ website address.'})
        if self.secure and environ.get('wsgi.url_scheme') != 'https':
            return self.reply(start_response, 403, {'error': 'Use the secure RFQ website address.'})
        if method not in {'GET', 'HEAD', 'POST'}:
            return self.reply(start_response, 405, {'error': 'This request method is unavailable.'})
        if method == 'POST':
            if (environ.get('HTTP_ORIGIN') != self.origin
                    or environ.get('HTTP_SEC_FETCH_SITE') == 'cross-site'):
                return self.reply(start_response, 403, {'error': 'Submit this request from the RFQ website.'})
            try:
                length = int(environ.get('CONTENT_LENGTH') or '0')
            except ValueError:
                length = -1
            limit = 25 * 1024 * 1024 + 65536 if path == '/api/manual-import/sources' else self.web.MAX_BODY_BYTES
            if length < 0 or length > limit:
                return self.reply(start_response, 413, {'error': 'The uploaded request is too large.'})
        token = self.token(environ)
        session = self.access.session(token) if token else None
        if path == '/department/login':
            if method == 'POST':
                if length > 4096 or environ.get('CONTENT_TYPE', '').split(';')[0] != 'application/x-www-form-urlencoded':
                    return self.reply(start_response, 400, {'error': 'Enter your username and password.'})
                raw = environ['wsgi.input'].read(length)
                try:
                    fields = parse_qs(raw.decode('utf-8'), max_num_fields=4)
                except (UnicodeError, ValueError):
                    return self.reply(start_response, 400, {'error': 'Enter your username and password.'})
                if len(fields.get('username', [])) != 1 or len(fields.get('password', [])) != 1:
                    return self.reply(start_response, 400, {'error': 'Enter your username and password.'})
                new_token, status = self.access.login(fields['username'][0], fields['password'][0], token)
                if not new_token:
                    message = 'Too many sign-in attempts. Try again in five minutes.' if status == 429 else 'The username or password is incorrect.'
                    return self.reply(start_response, status, {'error': message})
                return self.reply(start_response, 200, {'ok': True, 'redirect': '/'}, [('Set-Cookie', self.cookie(new_token))])
            if session:
                return self.reply(start_response, 303, headers=[('Location', '/')])
            environ = {**environ, 'PATH_INFO': '/department_login.html'}
            return self.route(environ, start_response, None)
        if path in self.PUBLIC_ASSETS and method in {'GET', 'HEAD'}:
            return self.route(environ, start_response, None)
        if not session:
            if path.startswith('/api/') or path.startswith('/department/'):
                return self.reply(start_response, 401, {'error': 'Sign in to continue.', 'code': 'sign_in_required'})
            return self.reply(start_response, 303, headers=[('Location', '/department/login')])
        if path == '/department/logout':
            if method != 'POST':
                return self.reply(start_response, 405, {'error': 'Use the Sign out button.'})
            self.access.logout(token)
            return self.reply(start_response, 200, {'ok': True}, [('Set-Cookie', self.cookie(clear=True))])
        if path == '/department/status':
            return self.reply(start_response, 200, {'username': session.username, 'role': session.role, 'preview': True})
        if path.startswith('/api/bbg') and not department_benchmark_route(method, path):
            return self.reply(start_response, 403, {'error': NOTICE, 'code': 'department_benchmark_unavailable'})
        if method == 'POST' and session.role == 'viewer' and self.web.is_mutating_api(path):
            return self.reply(start_response, 403, {'error': 'Your account has view-only access.', 'code': 'read_only_viewer'})
        return self.route(environ, start_response, session)

    def route(self, environ, start_response, session):
        """Adapt the established routes to WSGI without a second domain/controller stack."""
        base = self.web.DashboardHandler

        class Handler(base):
            def send_response(self, code, message=None):
                self.response_status = f'{int(code)} {message or HTTPStatus(code).phrase}'
                self.response_headers = []

            def send_header(self, key, value):
                self.response_headers.append((str(key), str(value)))

            def flush_headers(self):
                self._headers_buffer = []

            def log_message(self, *_args):
                pass

        handler = Handler.__new__(Handler)
        handler.command = environ.get('REQUEST_METHOD', 'GET')
        handler.path = environ.get('PATH_INFO', '/') + ('?' + environ['QUERY_STRING'] if environ.get('QUERY_STRING') else '')
        handler.request_version = 'HTTP/1.1'
        handler.requestline = handler.command + ' ' + environ.get('PATH_INFO', '/') + ' HTTP/1.1'
        handler.headers = Message()
        for key, value in environ.items():
            if key.startswith('HTTP_'):
                handler.headers[key[5:].replace('_', '-')] = value
        handler.headers['Content-Length'] = environ.get('CONTENT_LENGTH') or '0'
        handler.headers['Content-Type'] = environ.get('CONTENT_TYPE') or ''
        handler.rfile = environ.get('wsgi.input', io.BytesIO())
        handler.wfile = tempfile.SpooledTemporaryFile(max_size=2 * 1024 * 1024)
        handler.client_address = (environ.get('REMOTE_ADDR', '127.0.0.1'), 0)
        handler.server = SimpleNamespace(server_address=('127.0.0.1', int(environ.get('SERVER_PORT', '8081'))))
        handler.directory = str(self.web.WEB_DIR)
        handler.close_connection = True
        handler.response_status = '500 Internal Server Error'
        handler.response_headers = []
        handler._headers_buffer = []
        try:
            with department_request(session):
                if handler.command == 'POST':
                    handler.do_POST()
                elif (environ.get('PATH_INFO') == '/' or Path(environ.get('PATH_INFO', '')).suffix.lower()
                      in {'.html', '.js', '.css', '.svg', '.png', '.ico', '.webmanifest'}):
                    # Static code/assets do not read workspace state or need the
                    # domain lock. Keep parallel page loads out of SQLite.
                    super(base, handler).do_GET()
                else:
                    handler.do_GET()
            headers = self.headers(handler.response_headers)
            start_response(handler.response_status, headers)
            handler.wfile.seek(0)
        except BaseException:
            handler.wfile.close()
            raise

        def content():
            try:
                if handler.command != 'HEAD':
                    for chunk in iter(lambda: handler.wfile.read(65536), b''):
                        yield chunk
            finally:
                handler.wfile.close()
        return content()
