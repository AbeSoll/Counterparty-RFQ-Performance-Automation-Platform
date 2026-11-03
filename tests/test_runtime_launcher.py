"""Runtime launcher proof using synthetic releases, local temp paths and mocks only."""
import builtins
from contextlib import contextmanager, nullcontext, redirect_stderr, redirect_stdout
import errno
import hashlib
import importlib.util
import io
import json
import os
import py_compile
from pathlib import Path
import socket
import sqlite3
import stat
import subprocess
import sys
import tempfile
import types
import unittest
from unittest.mock import MagicMock, Mock, patch

import runtime_launcher as launcher


class SnapshotFailure(RuntimeError):
    pass


IDENTITY = {
    "backend_version": "2026.10.16.1", "api_contract_version": "5",
    "runtime_role": "viewer", "is_read_only": True,
    "features": {"workbook_import": False},
}


class TestRuntimeLauncher(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(
            prefix="rfq launcher tests ", dir=os.environ.get("RFQ_TEST_TEMP_ROOT") or None
        )
        self.addCleanup(self.temporary.cleanup)
        self.base = Path(self.temporary.name)
        self.release = self.base / "runtime release"
        self.release.mkdir()
        self.local = self.base / "local data"
        self.shared = self.base / "approved snapshots"
        self.files = {
            "runtime_launcher.py": b"# synthetic launcher\n",
            "web_app.py": b"# synthetic server\n",
            "onedrive_state.py": b"# synthetic snapshot service\n",
            "web/index.html": b"<html>synthetic</html>\n",
            "templates/export_template_v1.xlsx": b"synthetic template, not a workbook",
        }
        for name, content in self.files.items():
            target = self.release / name
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(content)
        self.marker = {
            "schema_version": 1, "build_version": "2026.10.16.1",
            "files": {name: hashlib.sha256(content).hexdigest() for name, content in self.files.items()},
        }
        self.write_marker()
        self.addCleanup(patch.stopall)
        patch.dict(os.environ, {"RFQ_LOCAL_DATA_DIR": str(self.local)}, clear=True).start()
        patch.object(launcher, "RELEASE_ROOT", self.release).start()
        self.output, self.errors = io.StringIO(), io.StringIO()

    def write_marker(self):
        (self.release / launcher.MARKER_NAME).write_text(json.dumps(self.marker), encoding="utf-8")

    def invoke(self, args, *, dependencies=((), ()), occupied=None, service=None, app=None):
        # Every launch path uses mocked services/loopback checks; no app or GUI import.
        service = service if service is not None else self.service()
        app = app if app is not None else types.SimpleNamespace(main=Mock())

        def module(name):
            if name == "onedrive_state":
                return service
            if name == "web_app":
                return app
            raise AssertionError(f"Unexpected module import: {name}")

        with patch.object(launcher, "check_dependencies", return_value=dependencies), \
             patch.object(launcher, "existing_server", return_value=occupied), \
             patch.object(launcher.importlib, "import_module", side_effect=module), \
             patch.object(launcher, "_open_browser") as browser, \
             patch.object(sqlite3, "connect", side_effect=AssertionError("No database connections in launcher tests")), \
             redirect_stdout(self.output), redirect_stderr(self.errors):
            result = launcher.main(args)
        return result, service, app, browser

    def service(self):
        return types.SimpleNamespace(
            OneDriveStateError=SnapshotFailure,
            default_shared_directory=Mock(return_value=self.shared),
            validate_database=Mock(return_value={}),
            preflight_check=Mock(return_value={"status": "no_snapshot"}),
            bootstrap_local_database=Mock(return_value={"status": "new_local_database"}),
            bootstrap_viewer_database=Mock(return_value={"status": "restored_viewer_snapshot"}),
            OneDriveSnapshotPublisher=Mock(),
        )

    def test_valid_exact_inventory_and_hashes(self):
        self.assertEqual(launcher.verify_release(self.release), self.marker)

    def test_source_entry_keeps_marked_release_checksums_mandatory(self):
        (self.release / 'web_app.py').write_text('DEPLOYMENT_VERSION="changed"\n')
        with patch.object(launcher, 'check_dependencies', side_effect=AssertionError('Verify first')), \
                redirect_stderr(self.errors):
            self.assertEqual(launcher.source_main(['--check']), 2)
        self.assertIn('checksum', self.errors.getvalue())
        self.assertFalse(self.local.exists())

    def test_source_pipeline_leases_storage_before_preparation_or_app_import(self):
        (self.release / launcher.MARKER_NAME).unlink()
        (self.release / 'web_app.py').write_text('DEPLOYMENT_VERSION="synthetic-source"\n')
        events = []

        @contextmanager
        def lease(root):
            self.assertEqual(root, self.local)
            events.append('locked')
            yield
            events.append('unlocked')

        def stage(name):
            def run(*_args):
                self.assertEqual(events[0], 'locked')
                self.assertNotIn('unlocked', events)
                events.append(name)
                return 0
            return run

        env = {'RFQ_DB_PATH': str(self.local / 'rfq_platform.db')}
        with patch.object(launcher, 'check_dependencies', return_value=([], [])), \
                patch.object(launcher, 'existing_server', return_value=None), \
                patch.object(launcher, 'plan_environment', return_value=env), \
                patch('host_runtime.primary_department_configured', return_value=False), \
                patch('host_runtime.primary_writer_lock', side_effect=lease), \
                patch.object(launcher, '_runtime_environment', return_value=nullcontext()), \
                patch.object(launcher, '_create_directories', side_effect=stage('directories')), \
                patch.object(launcher, '_setup_messages', side_effect=stage('messages')), \
                patch.object(launcher, 'prepare_state', side_effect=stage('prepare')), \
                patch.object(launcher, 'run_application', side_effect=stage('application')), \
                patch.object(sqlite3, 'connect', side_effect=AssertionError('No production data')):
            self.assertEqual(launcher.source_main(['--mode', 'offline', '--no-browser']), 0)
        self.assertEqual(events, ['locked', 'directories', 'messages', 'prepare', 'application', 'unlocked'])

    def test_check_accepts_known_python_cache_without_reading_or_changing_it(self):
        cache = self.release / '__pycache__/web_app.cpython-314.pyc'
        cache.parent.mkdir()
        cache.write_bytes(b'SYNTHETIC cache must never be executed')
        original = Path.open

        def guarded(path, *args, **kwargs):
            if path == cache:
                raise AssertionError('Generated cache contents were read')
            return original(path, *args, **kwargs)

        before = {p.relative_to(self.release).as_posix(): p.stat().st_size
                  for p in self.release.rglob('*') if p.is_file()}
        with patch.object(Path, 'open', guarded), patch.object(Path, 'mkdir', side_effect=AssertionError('No check-mode writes')):
            result, _, app, _ = self.invoke(['--check'])
        self.assertEqual(result, 0)
        self.assertFalse(self.local.exists())
        self.assertTrue(cache.exists())
        self.assertEqual(before, {p.relative_to(self.release).as_posix(): p.stat().st_size
                                for p in self.release.rglob('*') if p.is_file()})
        app.main.assert_not_called()

    def test_source_cache_tolerance_keeps_other_files_and_checksums_strict(self):
        cache = self.release / '__pycache__/web_app.cpython-314.opt-2.pyc'
        cache.parent.mkdir()
        cache.write_bytes(b'SYNTHETIC ignored cache')
        with self.assertRaises(launcher.LauncherError):
            launcher.verify_release(self.release)  # Package verification remains exact.
        self.assertEqual(launcher.verify_release(self.release, allow_source_caches=True), self.marker)
        for name in ('__pycache__/unknown.cpython-314.pyc', '__pycache__/web_app.pyc',
                     '__pycache__/web_app.cpython-314.py', 'unexpected.json', 'web/__pycache__/unknown.cpython-314.pyc'):
            with self.subTest(name=name):
                extra = self.release / name
                extra.parent.mkdir(exist_ok=True)
                extra.write_bytes(b'SYNTHETIC unexpected file')
                with self.assertRaises(launcher.LauncherError):
                    launcher.verify_release(self.release, allow_source_caches=True)
                extra.unlink()
                if extra.parent != cache.parent and extra.parent.name == '__pycache__':
                    extra.parent.rmdir()
        (self.release/'web_app.py').write_bytes(b'SYNTHETIC changed source')
        with self.assertRaisesRegex(launcher.LauncherError, 'checksum verification failed for web_app.py'):
            launcher.verify_release(self.release, allow_source_caches=True)

    def test_empty_cache_directory_is_allowed_only_beside_manifest_python_sources(self):
        (self.release/'__pycache__').mkdir()
        self.assertEqual(launcher.verify_release(self.release, allow_source_caches=True), self.marker)
        (self.release/'web/__pycache__').mkdir()
        with self.assertRaises(launcher.LauncherError):
            launcher.verify_release(self.release, allow_source_caches=True)

    def test_diagnostic_names_only_actual_blockers_and_counts_accepted_caches_separately(self):
        caches = self.release/'__pycache__'
        caches.mkdir()
        for name in ('web_app', 'onedrive_state'):
            (caches/f'{name}.cpython-314.pyc').write_bytes(b'SYNTHETIC accepted cache')
        (self.release/'unexpected-settings.json').write_bytes(b'SYNTHETIC contents must not appear')
        result, _, app, _ = self.invoke(['--check'])
        self.assertEqual(result, 2)
        message = self.errors.getvalue()
        self.assertIn('0 missing file(s), 1 extra file(s)', message)
        self.assertIn('unexpected-settings.json', message)
        self.assertIn('2 recognized Python cache file(s) ignored', message)
        self.assertNotIn('folder layout differs', message)
        self.assertNotIn('SYNTHETIC contents', message)
        app.main.assert_not_called()

    def test_nested_duplicate_release_is_identified_as_unexpected_files_and_folder(self):
        nested = self.release/'RFQ-System-2026.10.26.2'
        for name, content in self.files.items():
            target = nested/name
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(content)
        (nested/launcher.MARKER_NAME).write_text(json.dumps(self.marker), encoding='utf-8')
        with self.assertRaises(launcher.LauncherError) as error:
            launcher.verify_release(self.release, allow_source_caches=True)
        message = str(error.exception)
        self.assertIn('unexpected files: "RFQ-System-2026.10.26.2/', message)
        self.assertIn('unexpected folders: "RFQ-System-2026.10.26.2"', message)
        self.assertEqual(launcher.verify_release(nested), self.marker)

    def test_runtime_reads_source_instead_of_valid_poisoned_bytecode_and_restores_state(self):
        source = self.release/'synthetic_cache_probe.py'
        source.write_bytes(b"VALUE = 'cached'\n")
        stamp = source.stat()
        cache = self.release/'__pycache__'/f'synthetic_cache_probe.{sys.implementation.cache_tag}.pyc'
        py_compile.compile(str(source), cfile=str(cache), doraise=True)
        source.write_bytes(b"VALUE = 'source'\n")  # Same size and timestamp: stale cache would otherwise look valid.
        os.utime(source, ns=(stamp.st_atime_ns, stamp.st_mtime_ns))
        self.marker['files'][source.name] = hashlib.sha256(source.read_bytes()).hexdigest()
        self.write_marker()
        original = cache.read_bytes()
        self.assertEqual(launcher.verify_release(self.release, allow_source_caches=True), self.marker)
        before = sys.pycache_prefix, sys.dont_write_bytecode, dict(os.environ), list(sys.path)
        try:
            with launcher._runtime_environment({}, self.release):
                prefix = Path(sys.pycache_prefix)
                self.assertFalse(prefix.is_relative_to(self.release))
                self.assertEqual(os.environ['PYTHONPYCACHEPREFIX'], str(prefix))
                self.assertTrue(sys.dont_write_bytecode)
                module = launcher.importlib.import_module('synthetic_cache_probe')
                self.assertEqual(module.VALUE, 'source')
                self.assertEqual(list(prefix.iterdir()), [])
                raise SnapshotFailure('Synthetic cleanup check')
        except SnapshotFailure:
            pass
        finally:
            sys.modules.pop('synthetic_cache_probe', None)
        self.assertEqual((sys.pycache_prefix, sys.dont_write_bytecode, dict(os.environ), sys.path), before)
        self.assertFalse(prefix.exists())
        self.assertEqual(cache.read_bytes(), original)
        self.assertFalse(self.local.exists())

    def test_unlisted_file_is_rejected_before_reading_its_contents(self):
        private = self.release / "unexpected-private-config.json"
        private.write_bytes(b"synthetic contents must not be read")
        original = Path.open

        def guarded(path, *args, **kwargs):
            if path == private:
                raise AssertionError("Unlisted file contents were read")
            return original(path, *args, **kwargs)

        with patch.object(Path, "open", guarded), self.assertRaises(launcher.LauncherError):
            launcher.verify_release(self.release)

    def test_unexpected_empty_directories_and_git_entries_fail(self):
        for name in ("unlisted-empty", ".git", "web/empty", "web/.GIT"):
            with self.subTest(name=name):
                directory = self.release / name
                directory.mkdir()
                try:
                    with self.assertRaises(launcher.LauncherError):
                        launcher.verify_release(self.release)
                finally:
                    directory.rmdir()
        (self.release / ".git").write_text("synthetic gitdir", encoding="utf-8")
        with self.assertRaises(launcher.LauncherError):
            launcher.verify_release(self.release)

    def test_missing_file_and_changed_content_fail(self):
        target = self.release / "web/index.html"
        target.unlink()
        with self.assertRaises(launcher.LauncherError):
            launcher.verify_release(self.release)
        target.write_bytes(b"changed")
        with self.assertRaisesRegex(launcher.LauncherError, "checksum"):
            launcher.verify_release(self.release)

    def test_recovery_explains_missing_examples_extra_caches_and_misplaced_config(self):
        example = 'config/bloomberg-bop.example.json'
        self.marker['files'][example] = hashlib.sha256(b'synthetic example').hexdigest()
        self.write_marker()
        (self.release / 'config').mkdir()
        (self.release / 'config/bloomberg-bop.json').write_bytes(b'synthetic private settings')
        (self.release / '__pycache__').mkdir()
        (self.release / '__pycache__/web_app.cpython-314.pyc').write_bytes(b'synthetic cache')
        result, service, app, browser = self.invoke(['--check'])
        self.assertEqual(result, 2)
        message = self.errors.getvalue()
        for text in ('1 missing file(s), 1 extra file(s)', '.example.json', '1 recognized Python cache file(s) ignored',
                     'outside this release', 'fresh complete release', 'python -B runtime_launcher.py --check'):
            self.assertIn(text, message)
        self.assertNotIn('synthetic private settings', message)
        self.assertFalse(self.local.exists())
        app.main.assert_not_called()
        browser.assert_not_called()

    def test_checksum_recovery_names_the_changed_release_file(self):
        (self.release / 'web/index.html').write_bytes(b'changed synthetic source')
        with self.assertRaisesRegex(launcher.LauncherError, 'checksum verification failed for web/index.html'):
            launcher.verify_release(self.release)

    def test_schema_checks_and_required_entry_points(self):
        original = json.loads(json.dumps(self.marker))
        for key, value in (("schema_version", True), ("schema_version", 2),
                           ("build_version", " "), ("files", []), ("files", {})):
            with self.subTest(key=key, value=value):
                self.marker = {**original, key: value}
                self.write_marker()
                with self.assertRaises(launcher.LauncherError):
                    launcher.verify_release(self.release)
        self.marker = original
        del self.marker["files"]["web_app.py"]
        self.write_marker()
        with self.assertRaisesRegex(launcher.LauncherError, "entry point"):
            launcher.verify_release(self.release)

    def test_missing_malformed_or_duplicate_marker_fails(self):
        target = self.release / launcher.MARKER_NAME
        for content in ("{", "[]", '{"schema_version":1,"schema_version":1}'):
            with self.subTest(content=content):
                target.write_text(content, encoding="utf-8")
                with self.assertRaises(launcher.LauncherError):
                    launcher.verify_release(self.release)
        target.unlink()
        with self.assertRaises(launcher.LauncherError):
            launcher.verify_release(self.release)

    def test_inventory_paths_are_portable_and_cannot_escape(self):
        for name in ("../private", "/absolute", "a/../b", "a/./b", "a//b", "a\\b",
                     "C:/private", "file:stream", "AUX.txt", "trailing.", "space ",
                     ".git/config", "a\x00b", "a\nb"):
            with self.subTest(name=name):
                with self.assertRaises(launcher.LauncherError):
                    launcher._release_name(name)

    def test_inventory_rejects_collisions_self_hash_and_invalid_hash(self):
        original = dict(self.marker["files"])
        for name, digest in (("WEB_APP.py", "a" * 64),
                             (launcher.MARKER_NAME, "a" * 64), ("bad.py", "z" * 64)):
            with self.subTest(name=name):
                self.marker["files"] = {**original, name: digest}
                self.write_marker()
                with self.assertRaises(launcher.LauncherError):
                    launcher.verify_release(self.release)

    def test_new_files_or_directories_appearing_during_hashing_fail(self):
        original = Path.open
        for directory in (False, True):
            with self.subTest(directory=directory):
                late = self.release / "late-entry"
                created = False

                def inject(path, mode="r", *args, **kwargs):
                    nonlocal created
                    if mode == "rb" and not created:
                        created = True
                        if directory:
                            late.mkdir()
                        else:
                            with original(late, "w", encoding="utf-8") as stream:
                                stream.write("synthetic late entry")
                    return original(path, mode, *args, **kwargs)

                try:
                    with patch.object(Path, "open", inject), self.assertRaisesRegex(launcher.LauncherError, "changed"):
                        launcher.verify_release(self.release)
                finally:
                    late.rmdir() if directory else late.unlink()

    def test_mutating_an_already_hashed_file_fails_final_inventory_check(self):
        original = Path.open

        def mutate(path, mode="r", *args, **kwargs):
            if path == self.release / "web_app.py" and mode == "rb":
                with original(self.release / "runtime_launcher.py", "wb") as stream:
                    stream.write(b"changed after hashing")
            return original(path, mode, *args, **kwargs)

        with patch.object(Path, "open", mutate), self.assertRaisesRegex(launcher.LauncherError, "changed"):
            launcher.verify_release(self.release)

    def test_reparse_attribute_rejected_without_is_junction_api(self):
        details = types.SimpleNamespace(st_mode=stat.S_IFDIR, st_file_attributes=0x400)
        with patch.object(Path, "lstat", return_value=details), self.assertRaises(launcher.LauncherError):
            launcher._reject_links(self.release)

    def make_link(self, link, destination, directory=False):
        try:
            link.symlink_to(destination, target_is_directory=directory)
        except (OSError, NotImplementedError):
            self.skipTest("Symbolic links require privileges on this host; reparse handling is tested separately")

    def test_symlink_file_is_rejected(self):
        target = self.release / "web/index.html"
        target.unlink()
        outside = self.base / "outside.txt"
        outside.write_text("synthetic outside file", encoding="utf-8")
        self.make_link(target, outside)
        with self.assertRaises(launcher.LauncherError):
            launcher.verify_release(self.release)

    def test_symlink_parent_of_release_is_rejected(self):
        alias = self.base / "parent alias"
        self.make_link(alias, self.base, directory=True)
        with self.assertRaises(launcher.LauncherError):
            launcher.verify_release(alias / self.release.name)

    def test_local_destinations_with_spaces_and_legacy_viewer_filename(self):
        env = launcher.plan_environment(self.release, "viewer", os.environ)
        self.assertEqual(Path(env["RFQ_DB_PATH"]), self.local / "rfq_viewer.db")
        expected = {
            "RFQ_SESSION_BACKUP_DIR": self.local / "sessions",
            "RFQ_EXPORT_DIR": self.local / "exports",
            "RFQ_MASTER_WORKBOOK_PATH": self.local / "workbooks" / launcher.WORKBOOK_NAME,
            "RFQ_BLOOMBERG_CONFIG": self.local / "config/bloomberg.json",
            "RFQ_BOP_API_CONFIG": self.local / "config/bloomberg-bop.json",
            "RFQ_OVML_CONFIG_DIR": self.local / "config",
        }
        for key, target in expected.items():
            self.assertEqual(Path(env[key]), target)
        self.assertFalse(self.local.exists())

    def test_localappdata_default_and_inherited_redirects_are_overridden(self):
        source = {"LOCALAPPDATA": str(self.base / "Local AppData"),
                  "RFQ_DB_PATH": str(self.base / "project/data/private.db"),
                  "RFQ_OVML_CONFIG_DIR": str(self.release / "config"),
                  "RFQ_ONEDRIVE_ALLOW_TAKEOVER": "1", "RFQ_ONEDRIVE_PUBLISH": "1"}
        env = launcher.plan_environment(self.release, "offline", source)
        local = self.base / "Local AppData/PETRONAS/RFQPlatform"
        self.assertEqual(Path(env["RFQ_DB_PATH"]), local / "rfq_platform.db")
        self.assertEqual(env["RFQ_ONEDRIVE_ALLOW_TAKEOVER"], "0")
        self.assertEqual(env["RFQ_ONEDRIVE_PUBLISH"], "0")
        self.assertEqual(env["RFQ_ONEDRIVE_STATE_DIR"], "")
        self.assertEqual(env["RFQ_BIND_HOST"], "127.0.0.1")
        self.assertEqual(env["RFQ_PORT"], "8080")
        self.assertFalse(local.exists())

    def test_local_paths_in_release_or_onedrive_are_rejected(self):
        synced = self.base / "corporate sync"
        for path, extra in ((self.release, {}), (self.release / "data", {}),
                            (self.base / "OneDrive - Example/data", {}),
                            (synced / "data", {"OneDriveCommercial": str(synced)}),
                            (synced / "data", {"OneDrive": str(synced / "other/..")})):
            with self.subTest(path=path, extra=extra):
                with self.assertRaises(launcher.LauncherError):
                    launcher.plan_environment(self.release, "offline", {"RFQ_LOCAL_DATA_DIR": str(path), **extra})

    def test_relative_unc_and_missing_local_roots_fail(self):
        for source in ({}, {"RFQ_LOCAL_DATA_DIR": "relative"},
                       {"RFQ_LOCAL_DATA_DIR": r"\\server\share\data"}, {"LOCALAPPDATA": "relative"}):
            with self.subTest(source=source), self.assertRaises(launcher.LauncherError):
                launcher.plan_environment(self.release, "offline", source)

    def test_managed_config_symlink_is_rejected(self):
        self.local.mkdir()
        outside = self.base / "outside config"
        outside.mkdir()
        self.make_link(self.local / "config", outside, directory=True)
        with self.assertRaises(launcher.LauncherError):
            launcher.plan_environment(self.release, "offline", os.environ)

    def test_offline_preserves_existing_database_and_config_without_shared_services(self):
        self.local.mkdir()
        database = self.local / "rfq_platform.db"
        database.write_bytes(b"synthetic existing local DB")
        (self.local / "config").mkdir()
        config = self.local / "config/bloomberg.json"
        config.write_bytes(b"synthetic existing config")
        before = database.read_bytes(), config.read_bytes()
        os.environ.update(RFQ_ONEDRIVE_PUBLISH="1", RFQ_ONEDRIVE_ALLOW_TAKEOVER="1")
        app = types.SimpleNamespace(main=Mock(side_effect=lambda: self.assertEqual(os.environ["RFQ_ONEDRIVE_PUBLISH"], "0")))
        result, state, app, browser = self.invoke(["--mode", "offline", "--no-browser"], app=app)
        self.assertEqual(result, 0)
        self.assertEqual((database.read_bytes(), config.read_bytes()), before)
        state.validate_database.assert_called_once_with(database)
        state.default_shared_directory.assert_not_called()
        state.bootstrap_local_database.assert_not_called()
        state.bootstrap_viewer_database.assert_not_called()
        state.OneDriveSnapshotPublisher.assert_not_called()
        browser.assert_not_called()
        self.assertEqual(os.environ["RFQ_ONEDRIVE_ALLOW_TAKEOVER"], "1")

    def test_new_offline_does_not_copy_or_import_a_project_database(self):
        source = self.base / "project/data/rfq_platform.db"
        source.parent.mkdir(parents=True)
        source.write_bytes(b"synthetic project database must stay untouched")
        os.environ["RFQ_DB_PATH"] = str(source)
        result, state, app, _ = self.invoke(["--mode", "offline", "--no-browser"])
        self.assertEqual(result, 0)
        self.assertFalse((self.local / "rfq_platform.db").exists())
        self.assertEqual(source.read_bytes(), b"synthetic project database must stay untouched")
        state.validate_database.assert_not_called()
        state.bootstrap_local_database.assert_not_called()
        app.main.assert_called_once_with()

    def test_operator_delegates_bootstrap_and_publishing_to_existing_core(self):
        def server():
            self.assertEqual(os.environ["RFQ_ONEDRIVE_PUBLISH"], "1")
            self.assertEqual(os.environ["RFQ_ONEDRIVE_ALLOW_TAKEOVER"], "0")
            self.assertEqual(os.environ["RFQ_VIEWER_MODE"], "0")
        result, state, app, _ = self.invoke(["--mode", "operator", "--no-browser"], app=types.SimpleNamespace(main=Mock(side_effect=server)))
        self.assertEqual(result, 0)
        state.preflight_check.assert_called_once_with(self.local / "rfq_platform.db", self.shared)
        state.bootstrap_local_database.assert_called_once_with(self.local / "rfq_platform.db", self.shared, fallback_db=None, restore_snapshot=False)
        state.OneDriveSnapshotPublisher.assert_not_called()
        app.main.assert_called_once_with()

    def test_remote_writer_requires_explicit_takeover_not_inherited_authorization(self):
        state = self.service()
        state.preflight_check.return_value = {"status": "remote_writer"}
        os.environ["RFQ_ONEDRIVE_ALLOW_TAKEOVER"] = "1"
        result, state, app, _ = self.invoke(["--mode", "operator", "--no-browser"], service=state)
        self.assertEqual(result, 2)
        state.bootstrap_local_database.assert_not_called()
        app.main.assert_not_called()
        self.assertIn("--takeover", self.errors.getvalue())

    def test_explicit_takeover_passes_existing_bootstrap_contract_authorization(self):
        state = self.service()
        state.preflight_check.return_value = {"status": "remote_writer"}
        observed = []
        state.bootstrap_local_database.side_effect = lambda *a, **k: observed.append(os.environ["RFQ_ONEDRIVE_ALLOW_TAKEOVER"])
        app = types.SimpleNamespace(main=Mock(side_effect=lambda: observed.append(os.environ["RFQ_ONEDRIVE_ALLOW_TAKEOVER"])))
        result, state, app, _ = self.invoke(["--mode", "operator", "--takeover", "--no-browser"], service=state, app=app)
        self.assertEqual(result, 0)
        self.assertEqual(observed, ["1", "1"])
        state.bootstrap_local_database.assert_called_once_with(self.local / "rfq_platform.db", self.shared, fallback_db=None, restore_snapshot=False)
        self.assertNotIn("RFQ_ONEDRIVE_ALLOW_TAKEOVER", os.environ)

    def test_takeover_is_restricted_to_an_explicit_operator_mode(self):
        for args in (["--takeover"], ["--mode", "offline", "--takeover"], ["--mode", "viewer", "--takeover"]):
            with self.subTest(args=args), redirect_stderr(self.errors), self.assertRaises(SystemExit) as caught:
                launcher.main(args)
            self.assertEqual(caught.exception.code, 2)
        with self.assertRaises(launcher.LauncherError):
            launcher.plan_environment(self.release, "viewer", os.environ, takeover=True)
        self.assertFalse(self.local.exists())

    def test_viewer_refreshes_only_the_legacy_viewer_replica(self):
        self.local.mkdir()
        primary, replica = self.local / "rfq_platform.db", self.local / "rfq_viewer.db"
        primary.write_bytes(b"synthetic primary")
        replica.write_bytes(b"synthetic previous viewer cache")
        state = self.service()

        def refresh(path, shared, *, fallback_db):
            self.assertEqual(path, replica)
            self.assertIsNone(fallback_db)
            self.assertEqual(os.environ["RFQ_VIEWER_MODE"], "1")
            self.assertEqual(os.environ["RFQ_ONEDRIVE_PUBLISH"], "0")
            path.write_bytes(b"synthetic approved viewer snapshot")
            return {"status": "restored_viewer_snapshot"}

        state.bootstrap_viewer_database.side_effect = refresh
        result, state, app, _ = self.invoke(["--mode", "viewer", "--no-browser"], service=state)
        self.assertEqual(result, 0)
        self.assertEqual(primary.read_bytes(), b"synthetic primary")
        self.assertEqual(replica.read_bytes(), b"synthetic approved viewer snapshot")
        state.bootstrap_local_database.assert_not_called()
        state.OneDriveSnapshotPublisher.assert_not_called()

    def test_empty_viewer_and_invalid_snapshots_fail_before_app_import(self):
        for failure in (False, True):
            with self.subTest(failure=failure):
                state = self.service()
                if failure:
                    state.bootstrap_viewer_database.side_effect = SnapshotFailure("synthetic private error not to print")
                else:
                    state.bootstrap_viewer_database.return_value = {"status": "empty_viewer_database"}
                result, _, app, _ = self.invoke(["--mode", "viewer", "--no-browser"], service=state)
                self.assertEqual(result, 2)
                app.main.assert_not_called()
        self.assertNotIn("synthetic private error", self.errors.getvalue())

    def test_existing_invalid_offline_database_is_not_overwritten(self):
        self.local.mkdir()
        path = self.local / "rfq_platform.db"
        path.write_bytes(b"synthetic invalid database")
        state = self.service()
        state.validate_database.side_effect = SnapshotFailure("invalid")
        result, _, app, _ = self.invoke(["--mode", "offline", "--no-browser"], service=state)
        self.assertEqual(result, 2)
        self.assertEqual(path.read_bytes(), b"synthetic invalid database")
        app.main.assert_not_called()

    def test_check_has_no_prompt_network_service_import_install_or_writes(self):
        with patch.object(launcher, "existing_server", side_effect=AssertionError("No port probes")), \
             patch.object(launcher, "prepare_state", side_effect=AssertionError("No state setup")), \
             patch.object(launcher.importlib, "import_module", side_effect=AssertionError("No application imports")), \
             patch.object(Path, "mkdir", side_effect=AssertionError("No directory creation")), \
             patch.object(socket, "socket", side_effect=AssertionError("No network")), \
             patch.object(subprocess, "Popen", side_effect=AssertionError("No installers/processes")), \
             patch.object(builtins, "input", side_effect=AssertionError("No interactive prompt")), \
             patch.object(launcher, "check_dependencies", return_value=([], ["blpapi is optional"])), \
             redirect_stdout(self.output):
            self.assertEqual(launcher.main(["--check"]), 0)
        self.assertFalse(self.local.exists())
        self.assertFalse(any(self.release.rglob("__pycache__")))

    def test_missing_dependencies_never_install_or_start(self):
        result, state, app, _ = self.invoke(["--mode", "offline"], dependencies=(["Missing dependency: Pillow."], []))
        self.assertEqual(result, 2)
        self.assertFalse(self.local.exists())
        app.main.assert_not_called()
        state.default_shared_directory.assert_not_called()
        self.assertIn("installs nothing", self.errors.getvalue())

    def test_dependency_detection_does_not_import_gui_packages(self):
        original = builtins.__import__
        blocked = {name for name, _ in launcher.REQUIRED_DEPENDENCIES} | {"blpapi"}

        def no_gui(name, *args, **kwargs):
            if name.split(".")[0] in blocked:
                raise AssertionError("Dependency probes must not import packages")
            return original(name, *args, **kwargs)

        with patch.object(builtins, "__import__", side_effect=no_gui), \
             patch.object(launcher.importlib.util, "find_spec", side_effect=lambda name: None if name == "blpapi" else object()) as find, \
             patch.object(launcher.importlib.metadata, "version", return_value="test-version") as version:
            failures, warnings = launcher.check_dependencies()
        self.assertEqual(failures, [])
        self.assertIn("blpapi", " ".join(warnings))
        self.assertEqual(find.call_count, 7)
        self.assertEqual(version.call_count, 6)

    def test_python_minimum_missing_modules_and_missing_metadata(self):
        with patch.object(launcher.sys, "version_info", (3, 9, 0)), \
             patch.object(launcher.importlib.util, "find_spec", return_value=None):
            failures, warnings = launcher.check_dependencies()
        self.assertEqual(len(failures), 7)
        self.assertEqual(len(warnings), 1)
        with patch.object(launcher.importlib.util, "find_spec", return_value=object()), \
             patch.object(launcher.importlib.metadata, "version", side_effect=launcher.importlib.metadata.PackageNotFoundError):
            failures, warnings = launcher.check_dependencies()
        self.assertEqual(failures, [])
        self.assertEqual(len(warnings), 7)

    def test_import_is_safe_without_application_gui_services_or_filesystem_writes(self):
        spec = importlib.util.spec_from_file_location("runtime_launcher_import_safety", Path(launcher.__file__))
        isolated = importlib.util.module_from_spec(spec)
        original = builtins.__import__

        def guard(name, *args, **kwargs):
            if name.split(".")[0] in {"web_app", "onedrive_state", "pyautogui", "pyperclip", "keyboard", "PIL"}:
                raise AssertionError("Import-time application or GUI import")
            return original(name, *args, **kwargs)

        with patch.object(builtins, "__import__", side_effect=guard), \
             patch.object(Path, "mkdir", side_effect=AssertionError("Import-time write")), \
             patch.object(socket, "socket", side_effect=AssertionError("Import-time network")), \
             patch.object(subprocess, "Popen", side_effect=AssertionError("Import-time process")):
            spec.loader.exec_module(isolated)
        self.assertTrue(sys.dont_write_bytecode)
        self.assertFalse(self.local.exists())

    def test_occupied_known_server_is_reused_without_mode_or_environment_changes(self):
        before = dict(os.environ)
        result, state, app, browser = self.invoke(["--mode", "operator"], occupied=IDENTITY)
        self.assertEqual(result, 0)
        self.assertEqual(dict(os.environ), before)
        self.assertFalse(self.local.exists())
        state.default_shared_directory.assert_not_called()
        app.main.assert_not_called()
        browser.assert_called_once_with()
        self.assertIn("mode is unchanged", self.output.getvalue())

    def test_takeover_refuses_to_reuse_a_running_server(self):
        result, state, app, browser = self.invoke(["--mode", "operator", "--takeover"], occupied=IDENTITY)
        self.assertEqual(result, 2)
        self.assertFalse(self.local.exists())
        state.bootstrap_local_database.assert_not_called()
        app.main.assert_not_called()
        browser.assert_not_called()

    def test_port_probe_is_fixed_loopback_and_unknown_occupants_fail_closed(self):
        probe = MagicMock()
        probe.__enter__.return_value = probe
        with patch.object(launcher.socket, "socket", return_value=probe), \
             patch.object(launcher, "_server_identity") as identity:
            self.assertIsNone(launcher.existing_server())
            probe.bind.assert_called_once_with(("127.0.0.1", 8080))
            identity.assert_not_called()
        for data in (None, IDENTITY):
            probe.bind.side_effect = OSError(errno.EADDRINUSE, "synthetic occupied port")
            with self.subTest(data=data), patch.object(launcher.socket, "socket", return_value=probe), \
                 patch.object(launcher, "_server_identity", return_value=data):
                if data is None:
                    with self.assertRaisesRegex(launcher.LauncherError, "unknown server"):
                        launcher.existing_server()
                else:
                    self.assertEqual(launcher.existing_server(), IDENTITY)

    def test_port_permission_failure_does_not_contact_server_or_create_data(self):
        probe = MagicMock()
        probe.__enter__.return_value = probe
        probe.bind.side_effect = PermissionError(errno.EACCES, "synthetic denied bind")
        with patch.object(launcher.socket, "socket", return_value=probe), \
             patch.object(launcher, "_server_identity") as identity, \
             self.assertRaises(launcher.LauncherError):
            launcher.existing_server()
        identity.assert_not_called()
        self.assertFalse(self.local.exists())

    def test_identity_validation_uses_bounded_local_http_and_never_follows_redirects(self):
        for payload, status, accepted in ((IDENTITY, 200, True), ({}, 200, False),
                                          ({**IDENTITY, "is_read_only": False}, 200, False),
                                          ({**IDENTITY, "features": []}, 200, False),
                                          (IDENTITY, 302, False), ("not json", 200, False)):
            connection = MagicMock()
            response = connection.getresponse.return_value
            response.status = status
            response.read.return_value = json.dumps(payload).encode()
            with self.subTest(payload=payload, status=status), patch.object(launcher.http.client, "HTTPConnection", return_value=connection) as factory:
                data = launcher._server_identity()
            self.assertEqual(data is not None, accepted)
            factory.assert_called_once_with("127.0.0.1", 8080, timeout=1)
            connection.request.assert_called_once_with("GET", "/api/version", headers={"Connection": "close"})
            connection.close.assert_called_once_with()
            if status == 200:
                response.read.assert_called_once_with(65537)

    def test_interactive_mode_and_input_failure(self):
        with patch.object(builtins, "input", side_effect=["invalid", "offline"]) as prompt:
            result, _, app, _ = self.invoke(["--no-browser"])
        self.assertEqual(result, 0)
        self.assertEqual(prompt.call_count, 2)
        app.main.assert_called_once_with()
        with patch.object(builtins, "input", side_effect=EOFError):
            result, _, app, _ = self.invoke(["--no-browser"])
        self.assertEqual(result, 2)
        app.main.assert_not_called()

    def test_local_directory_permission_failure_is_graceful(self):
        self.local.write_bytes(b"synthetic file blocks a directory")
        result, _, app, _ = self.invoke(["--mode", "offline", "--no-browser"])
        self.assertEqual(result, 2)
        self.assertEqual(self.local.read_bytes(), b"synthetic file blocks a directory")
        app.main.assert_not_called()

    def test_missing_template_reports_setup_without_copying_or_printing_config_values(self):
        (self.release / "templates/export_template_v1.xlsx").unlink()
        (self.release / "templates").rmdir()
        del self.marker["files"]["templates/export_template_v1.xlsx"]
        self.write_marker()
        os.environ["RFQ_BLOOMBERG_CONFIG"] = "synthetic-private-config-path"
        result, _, _, _ = self.invoke(["--mode", "offline", "--no-browser"])
        self.assertEqual(result, 0)
        self.assertIn("approved template", self.output.getvalue())
        self.assertNotIn("synthetic-private-config-path", self.output.getvalue())
        self.assertFalse((self.local / "config/bloomberg.json").exists())

    def test_no_browser_means_no_watcher_and_start_failure_restores_environment(self):
        before = dict(os.environ)
        app = types.SimpleNamespace(main=Mock(side_effect=OSError("synthetic startup failure")))
        with patch.object(launcher.threading, "Thread", side_effect=AssertionError("No browser watcher")):
            result, _, app, _ = self.invoke(["--mode", "offline", "--no-browser"], app=app)
        self.assertEqual(result, 2)
        self.assertEqual(dict(os.environ), before)

    def test_browser_opens_only_after_recognized_local_server(self):
        stop = Mock()
        stop.is_set.return_value = False
        stop.wait.return_value = False
        with patch.object(launcher, "_server_identity", side_effect=[None, IDENTITY]), \
             patch.object(launcher, "_open_browser") as browser:
            launcher._browser_when_ready(stop)
        browser.assert_called_once_with()
        stop.wait.assert_called_once_with(0.25)

    def test_department_actions_do_not_open_operator_storage(self):
        for option, command in (('--department', []), ('--department-setup', ['--setup']),
                                ('--department-check', ['--check']),
                                ('--department-prepare-data', ['--prepare-data'])):
            entry = Mock(return_value=0)
            with self.subTest(option=option), \
                 patch.object(launcher.importlib, 'import_module', return_value=types.SimpleNamespace(main=entry)) as imported, \
                 patch.object(launcher, 'check_dependencies', side_effect=AssertionError('Local-only dependencies should not load')), \
                 patch.object(sqlite3, 'connect', side_effect=AssertionError('Operator data must not open')):
                self.assertEqual(launcher.main([option]), 0)
                imported.assert_called_once_with('department_server')
                entry.assert_called_once_with(command)


if __name__ == "__main__":
    unittest.main()
