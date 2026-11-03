"""Execute real Windows batch dispatch using harmless Python stand-ins."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]


@unittest.skipUnless(os.name == 'nt', 'Windows batch entrypoints')
class BatchEntrypointTests(unittest.TestCase):
    def run_batch(self, source, argument, *, fail=False, dependency_failure=False, primary=False):
        with tempfile.TemporaryDirectory(prefix='RFQ launcher with spaces ') as directory:
            folder = Path(directory)
            shutil.copy2(ROOT / source, folder / 'start.bat')
            (folder / 'runtime_launcher.py').write_text(
                "import json,sys,runpy\ndef check_dependencies(): return %s, []\n"
                "def source_main():\n"
                " args=sys.argv[1:]\n"
                " if '--setup-avg-vol' in args: runpy.run_path('bbg_avg_vol_setup.py',run_name='__main__')\n"
                " if '--check' in args:\n"
                "  print('Required dependencies verified.'); return %d\n"
                " if '--department-share-data' in args:\n"
                "  print(json.dumps({'entry':'department','args':['--share-data']+args[1:]})); return 0\n"
                " if not args and %s:\n"
                "  print(json.dumps({'entry':'department','args':[]})); return 0\n"
                " print(json.dumps({'entry':'runtime','args':args})); return 0\n"
                "if __name__ == '__main__':\n"
                " if '--setup-avg-vol' in sys.argv: runpy.run_path('bbg_avg_vol_setup.py',run_name='__main__')\n"
                " print(json.dumps({'entry':'runtime','args':sys.argv[1:]}))\n raise SystemExit(%d)\n"
                % ("['Synthetic missing dependency']" if dependency_failure else '[]',
                   2 if dependency_failure else 0, repr(primary), 2 if dependency_failure else 0),
                encoding='utf-8')
            (folder / 'bbg_avg_vol_setup.py').write_text(
                "print('AVG_VOL_DISPATCH')\nraise SystemExit(%d)\n" % (3 if fail else 0), encoding='utf-8')
            (folder / 'department_server.py').write_text(
                "import json,sys\nprint(json.dumps({'entry':'department','args':sys.argv[1:]}))\n", encoding='utf-8')
            (folder / 'host_runtime.py').write_text('raise SystemExit(%d)\n' % (0 if primary else 1), encoding='utf-8')
            env = dict(os.environ, PATH=str(Path(sys.executable).parent) + os.pathsep + os.environ['PATH'])
            # Pass cmd its native quoting; list2cmdline backslash-escapes the
            # embedded quotes, which cmd treats as literal path characters.
            command = f'"{env.get("ComSpec", "cmd.exe")}" /d /s /c ""{folder / "start.bat"}" {argument}"'
            return subprocess.run(command,
                                  cwd=folder.parent, env=env, input='', text=True,
                                  capture_output=True, timeout=20)

    def test_project_and_release_check_from_unrelated_directory_with_spaces(self):
        for source in ('start.bat', 'scripts/start-runtime.bat'):
            with self.subTest(source=source):
                result = self.run_batch(source, '--check')
                self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
                self.assertIn('verified' if source == 'start.bat' else 'runtime', result.stdout)

    def test_failed_dependency_check_returns_failure(self):
        for source in ('start.bat', 'scripts/start-runtime.bat'):
            result = self.run_batch(source, '--check', dependency_failure=True)
            self.assertNotEqual(result.returncode, 0, result.stdout)

    def test_project_and_release_avg_vol_dispatch_and_failure(self):
        for source in ('start.bat', 'scripts/start-runtime.bat'):
            for fail in (False, True):
                with self.subTest(source=source, fail=fail):
                    result = self.run_batch(source, '--setup-avg-vol', fail=fail)
                    self.assertIn('AVG_VOL_DISPATCH', result.stdout)
                    self.assertEqual(result.returncode == 0, not fail)

    def test_release_arguments_and_internal_dispatch(self):
        for argument, expected in (('--mode offline --no-browser', ['--mode','offline','--no-browser']),
                                   ('--launcher-internal', [])):
            result = self.run_batch('scripts/start-runtime.bat', argument)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(json.loads(result.stdout.strip())['args'], expected)

    def test_neither_launcher_installs_packages_or_bypasses_runtime_integrity(self):
        for source in ('start.bat', 'scripts/start-runtime.bat'):
            self.assertNotIn('pip install', (ROOT / source).read_text(encoding='utf-8').lower())
        self.assertIn('runtime_launcher.py', (ROOT / 'scripts/start-runtime.bat').read_text(encoding='utf-8'))

    def test_source_share_command_preserves_spaces_in_snapshot_path(self):
        result = self.run_batch('start.bat', '--department-share-data --shared-dir "C:\\Synthetic Shared State"')
        self.assertEqual(result.returncode, 0, result.stderr)
        body = json.loads(result.stdout.strip())
        self.assertEqual(body, {'entry': 'department', 'args': ['--share-data', '--shared-dir', 'C:\\Synthetic Shared State']})

    def test_source_primary_profile_starts_department_without_operator_bootstrap(self):
        result = self.run_batch('start.bat', '--launcher-internal', primary=True)
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        self.assertIn('"entry": "department"', result.stdout)
        self.assertNotIn('onedrive_state.py', result.stderr)


if __name__ == '__main__':
    unittest.main()
