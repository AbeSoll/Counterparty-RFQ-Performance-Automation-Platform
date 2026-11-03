"""Shared ZIP to private application copy; synthetic files, no RFQ databases."""
from contextlib import redirect_stderr, redirect_stdout
import hashlib
import io
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
import zipfile

from scripts import shared_release_launcher as shared


class SharedReleaseLauncherTests(unittest.TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.distribution = self.root/'OneDrive - Example'/'RFQ Shared'
        self.distribution.mkdir(parents=True)
        self.archive = self.distribution/shared.ARCHIVE_NAME
        self.local = self.root/'Local AppData'
        self.payloads = {'start.bat':b'@echo off\nexit /b 0\n',
                         'runtime_launcher.py':b'# SYNTHETIC launcher\n',
                         'web_app.py':b'# SYNTHETIC application\n',
                         'templates/export_template_v1.xlsx':b'SYNTHETIC template',
                         'web/index.html':b'<html>SYNTHETIC</html>'}
        self.write_zip()

    def write_zip(self, *, payloads=None, marker_files=None, extra=None):
        payloads = self.payloads if payloads is None else payloads
        marker = {'schema_version':1, 'build_version':shared.VERSION,
                  'files':marker_files if marker_files is not None else
                  {n:hashlib.sha256(data).hexdigest() for n,data in payloads.items()}}
        with zipfile.ZipFile(self.archive, 'w', zipfile.ZIP_DEFLATED) as package:
            for name, data in {**payloads, 'runtime-release.json':json.dumps(marker).encode(), **(extra or {})}.items():
                package.writestr(f'RFQ-System-{shared.VERSION}/'+name, data)
        digest = hashlib.sha256(self.archive.read_bytes()).hexdigest()
        change = patch.object(shared, 'ARCHIVE_SHA256', digest)
        change.start()
        self.addCleanup(change.stop)

    def test_fresh_install_reuses_verified_copy_and_preserves_data_and_shared_files(self):
        canary = self.local/'PETRONAS/RFQPlatform/rfq_platform.db'
        canary.parent.mkdir(parents=True)
        canary.write_bytes(b'SYNTHETIC existing database - never open')
        archive_before = self.archive.read_bytes()
        first = shared.prepare_local_release(self.archive, self.local)
        self.assertTrue(first.is_relative_to(self.local/'Programs/RFQPlatform'))
        for name, value in self.payloads.items():
            self.assertEqual((first/name).read_bytes(), value)
        self.assertEqual(shared.prepare_local_release(self.archive, self.local), first)
        self.assertEqual(canary.read_bytes(), b'SYNTHETIC existing database - never open')
        self.assertEqual(self.archive.read_bytes(), archive_before)
        self.assertEqual(list(self.distribution.rglob('*.xlsx')), [])

    def test_changed_local_template_gets_fresh_copy_without_overwriting_previous_files(self):
        first = shared.prepare_local_release(self.archive, self.local)
        changed = first/'templates/export_template_v1.xlsx'
        changed.write_bytes(b'SYNTHETIC modified template')
        second = shared.prepare_local_release(self.archive, self.local)
        self.assertNotEqual(first, second)
        self.assertEqual(changed.read_bytes(), b'SYNTHETIC modified template')
        self.assertEqual((second/'templates/export_template_v1.xlsx').read_bytes(), self.payloads['templates/export_template_v1.xlsx'])
        self.assertEqual(shared.prepare_local_release(self.archive, self.local), second)

    def test_leftover_or_nested_files_are_not_merged_into_the_next_copy(self):
        first = shared.prepare_local_release(self.archive, self.local)
        nested = first/'RFQ-System-2026.10.26.2'
        nested.mkdir()
        (nested/'start.bat').write_bytes(b'SYNTHETIC old copy')
        second = shared.prepare_local_release(self.archive, self.local)
        self.assertNotEqual(first, second)
        self.assertFalse((second/nested.name).exists())
        self.assertTrue(nested.exists())

    def test_wrong_archive_hash_is_rejected_before_local_files_are_created(self):
        with self.archive.open('ab') as handle:
            handle.write(b'SYNTHETIC changed archive')
        with self.assertRaisesRegex(shared.SharedLaunchError, 'differs from the approved release'):
            shared.prepare_local_release(self.archive, self.local)
        self.assertFalse(self.local.exists())

    def test_inner_checksums_are_validated_even_when_outer_archive_is_approved(self):
        hashes = {n:hashlib.sha256(data).hexdigest() for n,data in self.payloads.items()}
        hashes['web_app.py'] = '0'*64
        self.write_zip(marker_files=hashes)
        with self.assertRaisesRegex(shared.SharedLaunchError, 'inside the release ZIP failed'):
            shared.prepare_local_release(self.archive, self.local)
        self.assertFalse(self.local.exists())

    def test_unsafe_and_unlisted_archive_entries_are_rejected_before_extraction(self):
        for extra in ({'../escape.py':b'SYNTHETIC'}, {'unexpected.json':b'SYNTHETIC'}):
            with self.subTest(entry=next(iter(extra))):
                self.write_zip(extra=extra)
                with self.assertRaises(shared.SharedLaunchError):
                    shared.prepare_local_release(self.archive, self.local)
                self.assertFalse(self.local.exists())
                self.assertFalse((self.root/'escape.py').exists())

    def test_reparse_destination_and_onedrive_local_data_are_rejected(self):
        with patch.object(shared, '_guard_destination', side_effect=shared.SharedLaunchError('SYNTHETIC unsafe path')):
            with self.assertRaises(shared.SharedLaunchError):
                shared.prepare_local_release(self.archive, self.local)
        with self.assertRaisesRegex(shared.SharedLaunchError, 'outside OneDrive'):
            shared.prepare_local_release(self.archive, self.distribution/'Local AppData')
        self.assertFalse(self.local.exists())

    def test_main_forwards_check_to_local_start_and_preserves_runtime_settings(self):
        out = io.StringIO()
        with patch.object(shared, '__file__', str(self.distribution/'shared_release_launcher.py')), \
             patch.dict(os.environ, {'LOCALAPPDATA':str(self.local), 'RFQ_LOCAL_DATA_DIR':'SYNTHETIC_CUSTOM_DATA'}), \
             patch.object(shared.subprocess, 'call', return_value=0) as execute, redirect_stdout(out):
            self.assertEqual(shared.main(['--check']), 0)
            before = execute.call_args.kwargs['env']
            self.assertEqual(before['RFQ_LOCAL_DATA_DIR'], 'SYNTHETIC_CUSTOM_DATA')
            self.assertEqual(before['PYTHONDONTWRITEBYTECODE'], '1')
            local = execute.call_args.kwargs['cwd']
            self.assertTrue(local.is_relative_to(self.local))
            self.assertIn('start.bat" --check', execute.call_args.args[0])

    def test_failure_does_not_launch_any_application_or_print_a_traceback(self):
        error = io.StringIO()
        with patch.dict(os.environ, {'LOCALAPPDATA':''}), patch.object(shared.subprocess, 'call') as execute, \
             redirect_stderr(error):
            self.assertEqual(shared.main([]), 2)
        execute.assert_not_called()
        self.assertNotIn('Traceback', error.getvalue())
        self.assertIn('LOCALAPPDATA is unavailable', error.getvalue())

    def test_ctrl_c_stops_without_a_traceback(self):
        out = io.StringIO()
        with patch.dict(os.environ, {'LOCALAPPDATA':str(self.local)}), \
             patch.object(shared, 'prepare_local_release', side_effect=KeyboardInterrupt), redirect_stdout(out):
            self.assertEqual(shared.main([]), 130)
        self.assertIn('RFQ launcher stopped.', out.getvalue())
        self.assertNotIn('Traceback', out.getvalue())

    def test_avg_vol_setup_is_forwarded_to_the_verified_local_application(self):
        out = io.StringIO()
        with patch.object(shared, '__file__', str(self.distribution/'shared_release_launcher.py')), \
             patch.dict(os.environ, {'LOCALAPPDATA':str(self.local)}), \
             patch.object(shared.subprocess, 'call', return_value=0) as execute, redirect_stdout(out):
            self.assertEqual(shared.main(['--setup-avg-vol']), 0)
        self.assertIn('start.bat" --setup-avg-vol', execute.call_args.args[0])
        self.assertTrue(execute.call_args.kwargs['cwd'].is_relative_to(self.local))

    def test_setup_and_check_cannot_be_combined(self):
        error = io.StringIO()
        with redirect_stderr(error), self.assertRaises(SystemExit) as exc:
            shared.main(['--check', '--setup-avg-vol'])
        self.assertEqual(exc.exception.code, 2)
        self.assertFalse(self.local.exists())

    def test_department_actions_reach_the_verified_local_launcher(self):
        for option in ('--department', '--department-setup', '--department-check', '--department-prepare-data', '--department-share-data'):
            with self.subTest(option=option), \
                 patch.object(shared, '__file__', str(self.distribution/'shared_release_launcher.py')), \
                 patch.dict(os.environ, {'LOCALAPPDATA':str(self.local)}), \
                 patch.object(shared.subprocess, 'call', return_value=0) as execute, redirect_stdout(io.StringIO()):
                self.assertEqual(shared.main([option]), 0)
                self.assertIn('start.bat" '+option, execute.call_args.args[0])
                if option == '--department-share-data':
                    self.assertEqual(execute.call_args.kwargs['env']['RFQ_DEPARTMENT_SHARED_DIR'],
                                     str(self.distribution / 'Shared State'))
