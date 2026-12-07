"""Release path defaults never move existing development or production data."""
from pathlib import Path, PureWindowsPath
from tempfile import TemporaryDirectory
import os
import stat
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import runtime_paths


class RuntimePathTests(unittest.TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory(dir=os.environ.get('RFQ_TEST_TEMP_ROOT') or None)
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name) / 'Corporate Runtime'
        self.root.mkdir()
        self.patch = patch.object(runtime_paths, 'ROOT', self.root)
        self.patch.start()
        self.addCleanup(self.patch.stop)
        drive = patch.object(runtime_paths, '_windows_drive_type', return_value=3)
        drive.start()
        self.addCleanup(drive.stop)

    def test_development_defaults_are_unchanged_without_release_marker(self):
        legacy = self.root / 'data/keep.db'
        with patch.dict(os.environ, {}, clear=True):
            self.assertEqual(runtime_paths.runtime_default('rfq_platform.db', legacy), legacy)
        self.assertFalse(legacy.exists())

    def test_release_uses_local_appdata_without_creating_or_moving_files(self):
        (self.root / 'runtime-release.json').write_text('{}')
        appdata = Path(self.temp.name) / 'Local AppData'
        with patch.dict(os.environ, {'LOCALAPPDATA': str(appdata)}, clear=True):
            result = runtime_paths.runtime_default('exports', self.root / 'exports')
        self.assertEqual(result, appdata / 'PETRONAS/RFQPlatform/exports')
        self.assertFalse(appdata.exists())

    def test_private_override_and_unsafe_or_missing_defaults(self):
        (self.root / 'runtime-release.json').write_text('{}')
        private = Path(self.temp.name) / 'Private State'
        with patch.dict(os.environ, {'RFQ_LOCAL_DATA_DIR': str(private)}, clear=True):
            self.assertEqual(runtime_paths.runtime_default('config', self.root / 'config'), private / 'config')
        for env in ({}, {'RFQ_LOCAL_DATA_DIR': 'relative'}, {'RFQ_LOCAL_DATA_DIR': str(self.root / 'data')},
                    {'RFQ_LOCAL_DATA_DIR': str(private), 'OneDriveCommercial': str(private.parent)}):
            with self.subTest(env_keys=tuple(env)), patch.dict(os.environ, env, clear=True):
                with self.assertRaises(ValueError):
                    runtime_paths.runtime_default('rfq_platform.db', self.root / 'data/old.db')
        self.assertFalse(private.exists())

    def test_relative_runtime_path_cannot_escape_private_state(self):
        (self.root / 'runtime-release.json').write_text('{}')
        with patch.dict(os.environ, {'RFQ_LOCAL_DATA_DIR': str(Path(self.temp.name) / 'Private')}, clear=True):
            for relative in ('../escape', self.root.resolve()):
                with self.subTest(relative=str(relative)), self.assertRaises(ValueError):
                    runtime_paths.runtime_default(relative, self.root / 'legacy')

    def test_child_junction_is_rejected_before_resolve_on_python_310(self):
        (self.root / 'runtime-release.json').write_text('{}')
        private = Path(self.temp.name) / 'Private State'
        child = private / 'config'
        child.mkdir(parents=True)
        original = Path.lstat

        def attributes(path):
            details = original(path)
            if path == child:
                return SimpleNamespace(st_mode=details.st_mode, st_file_attributes=0x400)
            return details

        with patch.dict(os.environ, {'RFQ_LOCAL_DATA_DIR': str(private)}, clear=True), \
             patch.object(Path, 'lstat', attributes), \
             patch.object(Path, 'resolve', side_effect=AssertionError('Resolve ran before rejecting the junction')):
            with self.assertRaises(ValueError):
                runtime_paths.runtime_default('config/bloomberg.json', self.root / 'legacy')

    def test_unc_root_is_rejected_before_resolve(self):
        (self.root / 'runtime-release.json').write_text('{}')
        with patch.dict(os.environ, {'RFQ_LOCAL_DATA_DIR': r'\\server\share\private'}, clear=True), \
             patch.object(Path, 'resolve', side_effect=AssertionError('A network root must not be resolved')):
            with self.assertRaises(ValueError):
                runtime_paths.runtime_default('rfq_platform.db', self.root / 'legacy')

    def test_no_marker_retains_exact_legacy_behavior_without_any_release_checks(self):
        legacy = Path('relative/../legacy.db')
        with patch.dict(os.environ, {'RFQ_LOCAL_DATA_DIR': r'\\server\private', 'OneDrive': 'invalid'}, clear=True), \
             patch.object(Path, 'resolve', side_effect=AssertionError('Legacy path was resolved')), \
             patch.object(Path, 'lstat', side_effect=AssertionError('Legacy ancestors were inspected')), \
             patch.object(runtime_paths, '_reject_network_root', side_effect=AssertionError('Legacy network check')):
            self.assertEqual(runtime_paths.runtime_default('/ignored/../relative', legacy), legacy)

    def test_reparse_and_symlink_flags_cover_base_parents_children_and_files(self):
        (self.root / 'runtime-release.json').write_text('{}')
        private = Path(self.temp.name) / 'State Parent/Private State'
        config = private / 'config'
        config.mkdir(parents=True)
        leaf = config / 'bloomberg.json'
        leaf.write_bytes(b'synthetic existing config')
        original = Path.lstat
        for target in (private.parent, private, config, leaf):
            for symlink in (False, True):
                def attributes(path):
                    if path != target and path.is_relative_to(target):
                        raise AssertionError('Inspected a descendant before rejecting the parent link')
                    details = original(path)
                    if path == target:
                        return SimpleNamespace(
                            st_mode=stat.S_IFLNK if symlink else details.st_mode,
                            st_file_attributes=0 if symlink else 0x400,
                        )
                    return details

                with self.subTest(target=target.name, symlink=symlink), \
                     patch.dict(os.environ, {'RFQ_LOCAL_DATA_DIR': str(private)}, clear=True), \
                     patch.object(Path, 'lstat', attributes), \
                     patch.object(Path, 'resolve', side_effect=AssertionError('Resolved an unchecked link')):
                    with self.assertRaises(ValueError):
                        runtime_paths.runtime_default('config/bloomberg.json', self.root / 'legacy')
        self.assertEqual(leaf.read_bytes(), b'synthetic existing config')

    def test_unreadable_ancestor_fails_closed_before_resolve(self):
        (self.root / 'runtime-release.json').write_text('{}')
        private = Path(self.temp.name) / 'Private State'
        private.mkdir()
        original = Path.lstat

        def unreadable(path):
            if path == private:
                raise PermissionError('synthetic unreadable ancestor')
            return original(path)

        with patch.dict(os.environ, {'RFQ_LOCAL_DATA_DIR': str(private)}, clear=True), \
             patch.object(Path, 'lstat', unreadable), \
             patch.object(Path, 'resolve', side_effect=AssertionError('Resolved an unreadable path')):
            with self.assertRaises(ValueError):
                runtime_paths.runtime_default('exports', self.root / 'legacy')

    def test_unc_and_device_network_roots_from_either_environment_hook(self):
        (self.root / 'runtime-release.json').write_text('{}')
        for key in ('RFQ_LOCAL_DATA_DIR', 'LOCALAPPDATA'):
            for root in (r'\\server\share\state', '//server/share/state', r'\\?\UNC\server\share\state'):
                with self.subTest(key=key, root=root), \
                     patch.dict(os.environ, {key: root}, clear=True), \
                     patch.object(Path, 'lstat', side_effect=AssertionError('Inspected a network root')), \
                     patch.object(Path, 'resolve', side_effect=AssertionError('Resolved a network root')):
                    with self.assertRaises(ValueError):
                        runtime_paths.runtime_default('rfq_platform.db', self.root / 'legacy')

    def test_expansion_cannot_hide_a_network_root(self):
        (self.root / 'runtime-release.json').write_text('{}')
        source = {'RFQ_LOCAL_DATA_DIR': '$RFQ_SYNTHETIC_ROOT/state', 'RFQ_SYNTHETIC_ROOT': '//server/share'}
        with patch.dict(os.environ, source, clear=True), \
             patch.object(Path, 'resolve', side_effect=AssertionError('Resolved an expanded network root')):
            with self.assertRaises(ValueError):
                runtime_paths.runtime_default('config', self.root / 'legacy')

    def test_windows_mapped_network_and_unknown_drives_are_rejected(self):
        for drive_type in (0, 1, 4):
            with self.subTest(drive_type=drive_type), \
                 patch.object(runtime_paths, 'os', SimpleNamespace(name='nt')), \
                 patch.object(runtime_paths, '_windows_drive_type', return_value=drive_type) as detect:
                with self.assertRaises(ValueError):
                    runtime_paths._reject_network_root(PureWindowsPath('R:/private/state'))
                detect.assert_called_once_with('R:\\')

    def test_windows_drive_detection_failure_is_closed(self):
        with patch.object(runtime_paths, 'os', SimpleNamespace(name='nt')), \
             patch.object(runtime_paths, '_windows_drive_type', side_effect=OSError('synthetic failure')):
            with self.assertRaises(ValueError):
                runtime_paths._reject_network_root(PureWindowsPath('R:/private/state'))

    def test_inferred_onedrive_locations_are_rejected_without_environment_roots(self):
        (self.root / 'runtime-release.json').write_text('{}')
        for name in ('OneDrive', 'onedrive - Example', 'OneDrive_Work', 'ONEDRIVE-Company'):
            for local, relative in ((Path(self.temp.name) / name / 'Private', 'config'),
                                    (Path(self.temp.name) / 'Private', name + '/config')):
                with self.subTest(name=name, relative=relative), \
                     patch.dict(os.environ, {'RFQ_LOCAL_DATA_DIR': str(local)}, clear=True), \
                     patch.object(Path, 'resolve', side_effect=AssertionError('Resolved an inferred OneDrive location')):
                    with self.assertRaises(ValueError):
                        runtime_paths.runtime_default(relative, self.root / 'legacy')

    def test_configured_onedrive_roots_cover_all_hooks_and_normalized_paths(self):
        (self.root / 'runtime-release.json').write_text('{}')
        synced = Path(self.temp.name) / 'Company Sync'
        for key in ('OneDrive', 'OneDriveCommercial', 'OneDriveConsumer'):
            for configured in (synced, synced / 'another/..'):
                source = {'RFQ_LOCAL_DATA_DIR': str(synced / 'Private'), key: str(configured)}
                with self.subTest(key=key, configured=str(configured)), \
                     patch.dict(os.environ, source, clear=True), \
                     patch.object(Path, 'resolve', side_effect=AssertionError('Resolved a configured OneDrive location')):
                    with self.assertRaises(ValueError):
                        runtime_paths.runtime_default('exports', self.root / 'legacy')

    def test_relative_path_windows_roots_and_drives_cannot_reset_the_base(self):
        (self.root / 'runtime-release.json').write_text('{}')
        source = {'RFQ_LOCAL_DATA_DIR': str(Path(self.temp.name) / 'Private')}
        for relative in ('../outside', r'config\..\outside', 'R:outside', r'\outside', r'\\server\share\outside'):
            with self.subTest(relative=relative), patch.dict(os.environ, source, clear=True), \
                 patch.object(Path, 'resolve', side_effect=AssertionError('Resolved an escaping relative path')):
                with self.assertRaises(ValueError):
                    runtime_paths.runtime_default(relative, self.root / 'legacy')

    def test_safe_nested_destination_preserves_existing_files_and_creates_nothing(self):
        (self.root / 'runtime-release.json').write_text('{}')
        private = Path(self.temp.name) / 'Private State'
        private.mkdir()
        existing = private / 'rfq_platform.db'
        existing.write_bytes(b'synthetic existing database')
        with patch.dict(os.environ, {'RFQ_LOCAL_DATA_DIR': str(private)}, clear=True), \
             patch.object(Path, 'mkdir', side_effect=AssertionError('Runtime defaults created a directory')):
            result = runtime_paths.runtime_default('config/nested/new.json', self.root / 'legacy')
        self.assertEqual(result, private / 'config/nested/new.json')
        self.assertFalse((private / 'config').exists())
        self.assertEqual(existing.read_bytes(), b'synthetic existing database')

    @unittest.skipUnless(os.name == 'nt', 'UNC OneDrive roots are only absolute on Windows')
    def test_safe_private_path_does_not_resolve_a_remote_onedrive_protection_root(self):
        (self.root / 'runtime-release.json').write_text('{}')
        private = Path(self.temp.name) / 'Private State'
        original = Path.resolve

        def local_only(path, *args, **kwargs):
            if str(path).replace('\\', '/').startswith('//'):
                raise AssertionError('Resolved an unrelated network protection root')
            return original(path, *args, **kwargs)

        with patch.dict(os.environ, {'RFQ_LOCAL_DATA_DIR': str(private), 'OneDrive': r'\\server\share\state'}, clear=True), \
             patch.object(Path, 'resolve', local_only):
            self.assertEqual(runtime_paths.runtime_default('exports', self.root / 'legacy'), private / 'exports')

    def test_real_child_link_to_release_or_onedrive_is_rejected(self):
        (self.root / 'runtime-release.json').write_text('{}')
        private = Path(self.temp.name) / 'Private State'
        private.mkdir()
        synced = Path(self.temp.name) / 'Company Sync'
        synced.mkdir()
        link = private / 'config'
        for target in (self.root, synced):
            try:
                link.symlink_to(target, target_is_directory=True)
            except (OSError, NotImplementedError):
                self.skipTest('Link creation unavailable; synthetic reparse attributes cover this behavior')
            try:
                with patch.dict(os.environ, {'RFQ_LOCAL_DATA_DIR': str(private), 'OneDriveCommercial': str(synced)}, clear=True):
                    with self.assertRaises(ValueError):
                        runtime_paths.runtime_default('config/new.json', self.root / 'legacy')
                self.assertFalse((target / 'new.json').exists())
            finally:
                link.unlink()

    def test_real_link_in_a_base_parent_is_rejected(self):
        (self.root / 'runtime-release.json').write_text('{}')
        actual = Path(self.temp.name) / 'Actual State Parent'
        actual.mkdir()
        alias = Path(self.temp.name) / 'State Alias'
        try:
            alias.symlink_to(actual, target_is_directory=True)
        except (OSError, NotImplementedError):
            self.skipTest('Link creation unavailable; synthetic reparse attributes cover this behavior')
        try:
            with patch.dict(os.environ, {'RFQ_LOCAL_DATA_DIR': str(alias / 'Private')}, clear=True):
                with self.assertRaises(ValueError):
                    runtime_paths.runtime_default('rfq_platform.db', self.root / 'legacy')
            self.assertFalse((actual / 'Private').exists())
        finally:
            alias.unlink()
