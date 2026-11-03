"""Synthetic host lifecycle checks; never use workstation RFQ records."""
import http.client
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from host_runtime import local_department_entry, primary_department_configured, primary_writer_lock


class HostRuntimeTests(unittest.TestCase):
    def test_writer_is_exclusive_across_processes_and_reentrant_for_startup(self):
        with tempfile.TemporaryDirectory() as directory:
            with primary_writer_lock(directory), primary_writer_lock(directory):
                code = "from host_runtime import primary_writer_lock; import sys\ntry:\n with primary_writer_lock(sys.argv[1]): pass\nexcept ValueError:\n sys.exit(3)"
                result = subprocess.run([sys.executable, '-B', '-c', code, directory], capture_output=True, timeout=15)
                self.assertEqual(result.returncode, 3, result.stderr.decode())
            with primary_writer_lock(directory):
                pass

    def test_writer_unlocks_after_failure_and_rejects_linked_lock(self):
        with tempfile.TemporaryDirectory() as directory:
            with self.assertRaisesRegex(RuntimeError, 'synthetic'):
                with primary_writer_lock(directory):
                    raise RuntimeError('synthetic')
            lock = Path(directory) / 'primary-host.lock'
            os.link(lock, Path(directory) / 'linked.lock')
            with self.assertRaisesRegex(ValueError, 'linked'):
                with primary_writer_lock(directory):
                    pass

    def test_direct_app_refuses_busy_storage_before_database_initialization(self):
        with tempfile.TemporaryDirectory() as directory:
            database = Path(directory) / 'rfq_platform.db'
            env = dict(os.environ, RFQ_DB_PATH=str(database), RFQ_SESSION_BACKUP_DIR=str(Path(directory) / 'sessions'))
            with primary_writer_lock(directory):
                result = subprocess.run([sys.executable, '-B', 'web_app.py'], env=env,
                                        capture_output=True, text=True, timeout=30)
            self.assertEqual(result.returncode, 2, result.stderr)
            self.assertIn('already running', result.stdout)
            self.assertFalse(database.exists())

    def test_desktop_entry_redirects_to_configured_site_and_never_accepts_writes(self):
        payload = {'backend_version': 'synthetic', 'api_contract_version': '5',
                   'runtime_role': 'operator', 'is_read_only': False}
        web = SimpleNamespace(deployment_version_payload=lambda: dict(payload))
        with local_department_entry(web, 'http://127.0.0.1:8081', port=0) as server:
            client = http.client.HTTPConnection('127.0.0.1', server.server_port, timeout=5)
            client.request('GET', '/', headers={'Host': 'untrusted.invalid'})
            response = client.getresponse()
            self.assertEqual(response.status, 303)
            self.assertEqual(response.getheader('Location'), 'http://127.0.0.1:8081/')
            response.read()
            client.request('GET', '/api/version')
            response = client.getresponse()
            self.assertEqual(json.loads(response.read())['department_origin'], 'http://127.0.0.1:8081')
            client.request('POST', '/api/sessions/new', body=b'{}')
            response = client.getresponse()
            self.assertEqual(response.status, 405)
            response.read()
            client.close()
            with self.assertRaisesRegex(ValueError, 'existing local RFQ'):
                with local_department_entry(web, 'http://127.0.0.1:8081', port=server.server_port):
                    pass

    def test_primary_profile_is_optional_and_corrupt_settings_fail_closed(self):
        with tempfile.TemporaryDirectory() as directory, patch.dict(os.environ, LOCALAPPDATA=directory):
            self.assertFalse(primary_department_configured())
            settings = Path(directory) / 'PETRONAS/RFQPlatform/department-preview/website.json'
            settings.parent.mkdir(parents=True)
            settings.write_text('{"data_mode":"primary"}')
            self.assertTrue(primary_department_configured())
            settings.write_text('invalid')
            with self.assertRaisesRegex(ValueError, 'settings'):
                primary_department_configured()


if __name__ == '__main__':
    unittest.main()
