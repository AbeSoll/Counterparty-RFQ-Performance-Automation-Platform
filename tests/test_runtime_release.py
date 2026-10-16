"""Synthetic fail-closed packaging proofs; no operational files are read."""
from pathlib import Path
from tempfile import TemporaryDirectory
import json
import os
import stat
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from scripts import build_runtime as builder


class RuntimeReleaseTests(unittest.TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name) / 'Private Development'
        self.cleared = Path(self.temp.name) / 'Cleared Templates'
        self.output = Path(self.temp.name) / 'Corporate Runtime'
        self.root.mkdir()
        self.cleared.mkdir()
        for relative in builder.runtime_sources():
            path = self.root / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text('# SYNTHETIC runtime fixture\n' if path.suffix == '.py' else 'SYNTHETIC', encoding='utf-8')
        (self.root / 'web_app.py').write_text('DEPLOYMENT_VERSION = "synthetic-1"\n', encoding='utf-8')
        (self.root / 'scripts/start-runtime.bat').write_text('@echo off\npython runtime_launcher.py %*\n', encoding='utf-8')
        hashes = {}
        for relative in builder.TEMPLATES:
            path = self.cleared / relative
            path.parent.mkdir(exist_ok=True)
            path.write_bytes(b'SYNTHETIC TEMPLATE - content validator is separately tested')
            hashes[relative] = builder.sha256(path)
        (self.cleared / 'template-clearance.json').write_text(json.dumps(dict(schema_version=1, files=hashes)), encoding='utf-8')
        # Content sanitization has its own OOXML proof. Isolate the packaging
        # contract here; no sample workbook is represented as approved for use.
        self.content_patch = patch.object(builder, '_validate_template_content')
        self.validator = self.content_patch.start()
        self.addCleanup(self.content_patch.stop)

    def build(self):
        return builder.build_release(self.root, self.cleared, self.output)

    def test_clean_allowlist_no_git_or_external_tools_needed(self):
        for relative in ('.git/private', '.agents/notes.md', 'docs/internal.md', 'data/private.db',
                         'outputs/report.xlsx', 'config/bloomberg-bop.json', 'tests/internal.txt',
                         'README.md', '.env', 'bbg-screen-job.json'):
            path = self.root / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text('PRIVATE_CANARY', encoding='utf-8')
        with patch.dict(os.environ, {'PATH': ''}):
            result = self.build()
        self.assertEqual(result['build_version'], 'synthetic-1')
        manifest = builder.verify_release(self.output)
        self.assertEqual(result['file_count'], len(manifest['files']) + 1)
        self.assertEqual({path.suffix for path in self.output.rglob('*.md')}, set())
        self.assertFalse((self.output / '.git').exists())
        self.assertFalse((self.output / 'tests').exists())
        for path in self.output.rglob('*'):
            if path.is_file():
                self.assertNotIn(b'PRIVATE_CANARY', path.read_bytes())
        self.assertEqual(json.loads((self.output / 'config/bloomberg-bop.example.json').read_text())['mappings'], [])
        self.assertEqual(self.validator.call_count, 2)
        self.assertEqual(self.validator.call_args_list[0].args, (self.cleared.resolve(),))

    def test_existing_destination_is_never_overwritten(self):
        self.output.mkdir()
        sentinel = self.output / 'keep.txt'
        sentinel.write_text('preserve', encoding='utf-8')
        with self.assertRaises(builder.ReleaseError):
            self.build()
        self.assertEqual(sentinel.read_text(), 'preserve')

    def test_missing_required_code_is_fail_closed_before_output(self):
        (self.root / 'dashboard_metrics.py').unlink()
        with self.assertRaises(builder.ReleaseError):
            self.build()
        self.assertFalse(self.output.exists())

    def test_unknown_web_or_package_python_is_never_copied(self):
        for relative in ('web/notes.md', 'rfq_platform/application/new_unreviewed.py'):
            with self.subTest(relative=relative):
                target = self.root / relative
                target.write_text('# PRIVATE', encoding='utf-8')
                with self.assertRaises(builder.ReleaseError):
                    self.build()
                self.assertFalse(self.output.exists())
                target.unlink()

    def test_new_lazy_local_dependency_requires_manifest_review(self):
        (self.root / 'new_backend.py').write_text('# source', encoding='utf-8')
        with (self.root / 'web_app.py').open('a', encoding='utf-8') as stream:
            stream.write('def deferred():\n    import new_backend\n')
        with self.assertRaisesRegex(builder.ReleaseError, 'dependency'):
            self.build()

    def test_uncleared_and_tampered_templates_are_rejected(self):
        receipt = self.cleared / 'template-clearance.json'
        original = receipt.read_bytes()
        receipt.unlink()
        with self.assertRaises(builder.ReleaseError):
            self.build()
        receipt.write_bytes(original)
        (self.cleared / builder.TEMPLATES[0]).write_bytes(b'changed')
        with self.assertRaisesRegex(builder.ReleaseError, 'clearance'):
            self.build()
        self.assertFalse(self.output.exists())

    def test_template_content_failure_is_not_satisfied_by_hash_alone(self):
        self.validator.side_effect = builder.ReleaseError('Template content was not cleared.')
        with self.assertRaisesRegex(builder.ReleaseError, 'content'):
            self.build()
        self.assertFalse(self.output.exists())

    def test_template_mutated_during_copy_cannot_receive_fresh_clearance(self):
        original_copy = builder.shutil.copyfile
        def changed_after_review(source, target):
            if Path(source) == self.cleared / builder.TEMPLATES[0]:
                Path(target).write_bytes(b'SYNTHETIC uncleared content')
                return target
            return original_copy(source, target)
        with patch.object(builder.shutil, 'copyfile', side_effect=changed_after_review):
            with self.assertRaisesRegex(builder.ReleaseError, 'changed after clearance'):
                self.build()
        self.assertFalse(self.output.exists())

    def test_reparse_ancestors_rejected_without_python_312_junction_api(self):
        original_stat = Path.lstat
        junction = self.root / 'web'
        def synthetic_reparse(path, *args, **kwargs):
            if path == junction:
                return SimpleNamespace(st_mode=stat.S_IFDIR, st_file_attributes=0x400)
            return original_stat(path, *args, **kwargs)
        with patch.object(Path, 'lstat', synthetic_reparse):
            with self.assertRaisesRegex(builder.ReleaseError, 'reparse'):
                self.build()
        self.assertFalse(self.output.exists())

    def test_forbidden_paths_and_links_are_rejected(self):
        for relative in ('../escape.py', '/absolute', 'web/../data.txt', 'C:/data.txt', 'web\\private.txt', 'web//private.txt'):
            with self.subTest(relative=relative), self.assertRaises(builder.ReleaseError):
                builder._source_file(self.root, relative)
        link = self.root / 'web/private-link'
        try:
            link.symlink_to(self.cleared, target_is_directory=True)
        except OSError:
            return  # Windows accounts without link privilege still cover paths.
        with self.assertRaises(builder.ReleaseError):
            builder._source_file(self.root, 'web/private-link/template-clearance.json')

    def test_post_build_extra_file_directory_or_tampering_fails(self):
        self.build()
        extra = self.output / 'notes.md'
        extra.write_text('PRIVATE', encoding='utf-8')
        with self.assertRaises(builder.ReleaseError):
            builder.verify_release(self.output)
        extra.unlink()
        empty_git = self.output / '.git'
        empty_git.mkdir()
        with self.assertRaises(builder.ReleaseError):
            builder.verify_release(self.output)
        empty_git.rmdir()
        with (self.output / 'web/app.js').open('a') as stream:
            stream.write('changed')
        with self.assertRaises(builder.ReleaseError):
            builder.verify_release(self.output)

    def test_destination_is_staged_locally_not_in_onedrive(self):
        with patch.dict(os.environ, {'OneDriveCommercial': str(self.output.parent)}):
            with self.assertRaisesRegex(builder.ReleaseError, 'Stage locally'):
                self.build()

    def test_launcher_has_no_automatic_dependency_installation(self):
        root = Path(__file__).resolve().parents[1]
        script = (root / 'scripts/start-runtime.bat').read_text(encoding='utf-8')
        self.assertNotIn('pip install', script.lower())
        self.assertIn('--create-shortcut', script)
        self.assertIn('PYTHONDONTWRITEBYTECODE', script)
        runtime_deps = (root / 'requirements.txt').read_text(encoding='utf-8')
        self.assertNotIn('pytest', runtime_deps.lower())
        self.assertIn('pytest', (root / 'requirements-dev.txt').read_text(encoding='utf-8'))


if __name__ == '__main__':
    unittest.main()
