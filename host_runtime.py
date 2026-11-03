"""One local writer process and a desktop entry to the department website."""
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import socket
import threading
from urllib.parse import urlsplit


_guard = threading.RLock()
_held = {}


@contextmanager
def primary_writer_lock(root):
    from runtime_paths import _reject_linked_ancestors, _reject_network_root
    root = Path(root).absolute()
    _reject_network_root(root)
    _reject_linked_ancestors(root)
    root.mkdir(parents=True, exist_ok=True)
    path = root / 'primary-host.lock'
    _reject_linked_ancestors(path)
    if path.exists() and path.stat().st_nlink != 1:
        raise ValueError('RFQ storage cannot use a linked host lock.')
    key = os.path.normcase(str(path.resolve()))
    owner = threading.get_ident()
    with _guard:
        existing = _held.get(key)
        if existing:
            if existing['owner'] != owner:
                raise ValueError('RFQ is already running. Open the existing website.')
            existing['depth'] += 1
        else:
            stream = path.open('a+b')
            if stream.seek(0, 2) == 0:
                stream.write(b'0')
                stream.flush()
            stream.seek(0)
            try:
                if os.name == 'nt':
                    import msvcrt
                    msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl
                    fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError:
                stream.close()
                raise ValueError('RFQ is already running. Open the existing website.') from None
            _held[key] = {'stream': stream, 'owner': owner, 'depth': 1}
    try:
        yield
    finally:
        with _guard:
            held = _held[key]
            held['depth'] -= 1
            if not held['depth']:
                stream = held['stream']
                try:
                    stream.seek(0)
                    if os.name == 'nt':
                        import msvcrt
                        msvcrt.locking(stream.fileno(), msvcrt.LK_UNLCK, 1)
                    else:
                        import fcntl
                        fcntl.flock(stream, fcntl.LOCK_UN)
                finally:
                    stream.close()
                    del _held[key]


@contextmanager
def local_department_entry(web, origin, *, port=8080):
    """Keep the familiar localhost URL; only the authenticated site handles data."""
    from rfq_platform.infrastructure.department_access import public_origin
    origin = public_origin(origin)
    parsed = urlsplit(origin)
    if parsed.port == port and parsed.hostname in {'localhost', '127.0.0.1'}:
        raise ValueError('Use a different port for the department website.')

    class Entry(BaseHTTPRequestHandler):
        def do_GET(self):
            if self.path == '/api/version':
                payload = web.deployment_version_payload()
                payload['department_origin'] = origin
                content = json.dumps(payload).encode('utf-8')
                self.send_response(200)
                self.send_header('Content-Type', 'application/json; charset=utf-8')
                self.send_header('Content-Length', str(len(content)))
                self.send_header('Cache-Control', 'no-store')
                self.end_headers()
                self.wfile.write(content)
                return
            # Always use the configured origin, never a request-supplied host.
            self.send_response(303)
            self.send_header('Location', origin + '/')
            self.send_header('Cache-Control', 'no-store')
            self.send_header('Content-Length', '0')
            self.end_headers()

        def do_POST(self):
            self.send_error(405, 'Open the RFQ department website to save changes.')

        def log_message(self, *_args):
            pass

    class EntryServer(ThreadingHTTPServer):
        allow_reuse_address = False

        def server_bind(self):
            if os.name == 'nt':
                self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
            super().server_bind()

    try:
        server = EntryServer(('127.0.0.1', port), Entry)
    except OSError:
        raise ValueError('Stop the existing local RFQ app before starting department access.') from None
    thread = threading.Thread(target=server.serve_forever, name='rfq-desktop-entry', daemon=True)
    thread.start()
    try:
        yield server
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def primary_department_configured():
    """Read deployment routing only; never open RFQ data or account secrets."""
    base = os.environ.get('LOCALAPPDATA', '').strip()
    if not base:
        return False
    settings = Path(base) / 'PETRONAS/RFQPlatform/department-preview/website.json'
    from runtime_paths import _reject_linked_ancestors
    _reject_linked_ancestors(settings)
    if not settings.is_file():
        return False
    try:
        value = json.loads(settings.read_text(encoding='utf-8'))
    except (ValueError, UnicodeError):
        raise ValueError('The department website settings could not be read. Review the local setup.') from None
    if not isinstance(value, dict) or value.get('data_mode', 'isolated') not in {'isolated', 'primary'}:
        raise ValueError('The department website settings could not be read. Review the local setup.')
    return value.get('data_mode') == 'primary'


if __name__ == '__main__':
    # A status-only seam for the source batch entrypoint.
    try:
        configured = primary_department_configured()
    except (ValueError, OSError) as error:
        print('Error: ' + str(error))
        raise SystemExit(2)
    raise SystemExit(0 if configured else 1)
