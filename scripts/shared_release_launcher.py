"""Start the approved RFQ ZIP from a verified local application copy.

The shared folder holds distribution files only. This helper never opens RFQ
databases or changes configuration, and never installs Python dependencies.
"""
from __future__ import annotations

import argparse
import base64
import hashlib
import io
import json
import os
from pathlib import Path, PurePosixPath, PureWindowsPath
import re
import stat
import subprocess
import sys
import uuid
import zipfile

sys.dont_write_bytecode = True
VERSION = '2026.11.02.1'
ARCHIVE_NAME = f'RFQ-System-{VERSION}.zip'
ARCHIVE_SHA256 = 'f0491e18383e4b9f8ec6f0a8fb20fcf9239152e166884aba2762a9d8224f76b3'


class SharedLaunchError(RuntimeError):
    pass


def _guard_destination(path):
    for part in (path, *path.parents):
        try:
            details = part.lstat()
        except FileNotFoundError:
            continue
        if stat.S_ISLNK(details.st_mode) or (getattr(details, 'st_file_attributes', 0)
                & getattr(stat, 'FILE_ATTRIBUTE_REPARSE_POINT', 0x400)):
            raise SharedLaunchError('The local application path contains a link or redirected folder.')


def _package(archive):
    # Read a bounded immutable copy: cloud sync cannot change bytes between
    # archive verification and extraction. Nothing is executed from this ZIP.
    with Path(archive).open('rb') as handle:
        content = handle.read(32 * 1024 * 1024 + 1)
    if hashlib.sha256(content).hexdigest() != ARCHIVE_SHA256:
        raise SharedLaunchError(f'{ARCHIVE_NAME} differs from the approved release. Replace the ZIP with the verified download.')
    prefix = f'RFQ-System-{VERSION}/'
    payloads = {}
    with zipfile.ZipFile(io.BytesIO(content)) as package:
        for item in package.infolist():
            if not item.filename.startswith(prefix) or item.is_dir():
                raise SharedLaunchError('The release ZIP has an unexpected folder structure.')
            name = item.filename[len(prefix):]
            path = PurePosixPath(name)
            if (not name or path.is_absolute() or '\\' in name or ':' in name
                    or any(p in ('', '.', '..') for p in name.split('/'))
                    or name.casefold() in {n.casefold() for n in payloads}):
                raise SharedLaunchError('The release ZIP contains an unsafe or duplicate path.')
            payloads[name] = package.read(item)
    marker = json.loads(payloads['runtime-release.json'])
    expected = marker['files']
    if (marker.get('build_version') != VERSION or marker.get('schema_version') != 1
            or set(payloads) != set(expected) | {'runtime-release.json'}
            or not {'start.bat', 'runtime_launcher.py', 'web_app.py'}.issubset(expected)):
        raise SharedLaunchError('The release ZIP does not match its inventory.')
    if any(hashlib.sha256(payloads[n]).hexdigest() != digest for n, digest in expected.items()):
        raise SharedLaunchError('A file inside the release ZIP failed verification.')
    return payloads


def _matches(root, payloads):
    try:
        _guard_destination(root)
        if not root.is_dir():
            return False
        expected_dirs = {p.as_posix() for n in payloads for p in PurePosixPath(n).parents if str(p) != '.'}
        files, folders = set(), set()
        for path in root.rglob('*'):
            _guard_destination(path)
            name = path.relative_to(root).as_posix()
            if path.is_dir():
                folders.add(name)
            elif path.is_file():
                files.add(name)
                if name not in payloads or hashlib.sha256(path.read_bytes()).digest() != hashlib.sha256(payloads[name]).digest():
                    return False
            else:
                return False
        return files == set(payloads) and folders == expected_dirs
    except (OSError, SharedLaunchError):
        return False


def prepare_local_release(archive, local_appdata):
    """Reuse a verified local copy or create a fresh one; never merge folders."""
    payloads = _package(archive)
    appdata = Path(local_appdata).absolute()
    if (not Path(local_appdata).is_absolute() or PureWindowsPath(str(appdata)).drive.startswith('\\\\')
            or any(re.fullmatch(r'(?i)OneDrive(?:[ -].*)?', p) for p in appdata.parts)):
        raise SharedLaunchError('LOCALAPPDATA must be a local folder outside OneDrive.')
    base = appdata/'Programs'/'RFQPlatform'
    _guard_destination(base)
    base.mkdir(parents=True, exist_ok=True)
    prefix = f'{VERSION}-{ARCHIVE_SHA256[:12]}-'
    for candidate in sorted(base.glob(prefix+'*')):
        if _matches(candidate, payloads):
            return candidate
    destination = base/(prefix+uuid.uuid4().hex[:8])
    if not destination.resolve().is_relative_to(base.resolve()):
        raise SharedLaunchError('The local application path is invalid.')
    destination.mkdir()
    for name, content in payloads.items():
        target = destination/name
        _guard_destination(target)
        target.parent.mkdir(parents=True, exist_ok=True)
        with target.open('xb') as handle:
            handle.write(content)
    if not _matches(destination, payloads):
        raise SharedLaunchError('The local copy could not be verified. No RFQ data was changed.')
    return destination


def _create_shared_shortcut(launcher, desktop=None):
    """Point the shortcut at the shared entry point, never a versioned cache."""
    if os.name != 'nt':
        raise SharedLaunchError('Desktop shortcuts require Windows.')
    launcher = Path(launcher).absolute()
    if not launcher.is_file():
        raise SharedLaunchError('Open-RFQ.bat is missing. Keep all three distribution files together.')
    environment = dict(os.environ, RFQ_SHORTCUT_LAUNCHER=str(launcher),
                       RFQ_SHORTCUT_DESKTOP=str(Path(desktop).absolute()) if desktop is not None else '')
    script = r'''
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = New-Object System.Text.UTF8Encoding($false)
$desktop = $env:RFQ_SHORTCUT_DESKTOP
if (-not $desktop) { $desktop = [Environment]::GetFolderPath('DesktopDirectory') }
if (-not $desktop -or -not (Test-Path -LiteralPath $desktop -PathType Container)) { throw 'Desktop unavailable' }
$shortcutPath = Join-Path $desktop 'RFQ Performance System.lnk'
$shell = New-Object -ComObject WScript.Shell
$shortcut = $shell.CreateShortcut($shortcutPath)
$shortcut.TargetPath = $env:RFQ_SHORTCUT_LAUNCHER
$shortcut.Arguments = ''
$shortcut.WorkingDirectory = Split-Path -Parent $env:RFQ_SHORTCUT_LAUNCHER
$shortcut.Description = 'Open the shared RFQ launcher'
$shortcut.IconLocation = "$env:SystemRoot\System32\shell32.dll,13"
$shortcut.WindowStyle = 1
$shortcut.Save()
Write-Output $shortcutPath
'''
    powershell = Path(os.environ.get('SystemRoot', r'C:\Windows')) / 'System32/WindowsPowerShell/v1.0/powershell.exe'
    try:
        result = subprocess.run([str(powershell), '-NoProfile', '-NonInteractive', '-EncodedCommand',
            base64.b64encode(script.encode('utf-16-le')).decode('ascii')], env=environment,
            capture_output=True, encoding='utf-8', timeout=30)
    except (OSError, subprocess.TimeoutExpired):
        raise SharedLaunchError('Windows could not create the shortcut. Try again or check Desktop permissions.') from None
    if result.returncode:
        raise SharedLaunchError('Windows could not create the shortcut. Check Desktop permissions.')
    return result.stdout.strip()


def main(argv=None):
    parser = argparse.ArgumentParser(description='Open the approved shared RFQ release locally.')
    action = parser.add_mutually_exclusive_group()
    action.add_argument('--check', action='store_true', help='Verify setup without starting the server.')
    action.add_argument('--setup-avg-vol', action='store_true', help='Run the existing Bloomberg Avg Vol setup on this workstation.')
    action.add_argument('--calibrate-ovml', action='store_true', help='Calibrate Bloomberg OVML screen positions on this workstation.')
    action.add_argument('--check-ovml', action='store_true', help='Show this workstation\'s OVML calibration status without moving the cursor.')
    action.add_argument('--create-shortcut', action='store_true', help='Create or update the Desktop shortcut to this shared launcher.')
    action.add_argument('--department', action='store_true', help='Start the department workspace; Bloomberg API requests run on this host.')
    action.add_argument('--department-setup', action='store_true', help='Set up a department preview account and website address.')
    action.add_argument('--department-check', action='store_true', help='Check department preview prerequisites.')
    action.add_argument('--department-prepare-data', action='store_true', help='Prepare a verified copy of Operator data without activating it.')
    action.add_argument('--department-lan', action='store_true', help='Share the department website on the corporate network.')
    action.add_argument('--department-activate-data', action='store_true', help='Copy Operator RFQs into the department workspace once, with a backup.')
    action.add_argument('--department-share-data', action='store_true', help='Use one primary database and publish snapshots beside this launcher.')
    args = parser.parse_args(argv)
    try:
        archive = Path(__file__).absolute().parent/ARCHIVE_NAME
        if args.create_shortcut:
            _package(archive)
            print('Desktop shortcut ready: '+_create_shared_shortcut(archive.parent/'Open-RFQ.bat'))
            return 0
        local = os.environ.get('LOCALAPPDATA', '').strip()
        if not local:
            raise SharedLaunchError('Windows LOCALAPPDATA is unavailable.')
        print('Checking the shared release and local application copy...', flush=True)
        release = prepare_local_release(archive, local)
        print('Verified local application: '+str(release), flush=True)
        suffix = ''
        if args.check:
            suffix = ' --check'
        elif args.setup_avg_vol:
            suffix = ' --setup-avg-vol'
        elif args.calibrate_ovml:
            suffix = ' --calibrate-ovml'
        elif args.check_ovml:
            suffix = ' --check-ovml'
        elif args.department:
            suffix = ' --department'
        elif args.department_setup:
            suffix = ' --department-setup'
        elif args.department_check:
            suffix = ' --department-check'
        elif args.department_prepare_data:
            suffix = ' --department-prepare-data'
        elif args.department_lan:
            suffix = ' --department-lan'
        elif args.department_activate_data:
            suffix = ' --department-activate-data'
        elif args.department_share_data:
            suffix = ' --department-share-data'
        environment = dict(os.environ, PYTHONDONTWRITEBYTECODE='1')
        shared = archive.parent / 'Shared State'
        if args.department_share_data:
            environment['RFQ_DEPARTMENT_SHARED_DIR'] = str(shared)
        elif (shared / 'latest.json').is_file():
            environment.setdefault('RFQ_ONEDRIVE_STATE_DIR', str(shared))
        environment.pop('PYTHONPATH', None)
        environment.pop('PYTHONPYCACHEPREFIX', None)
        # Arguments are fixed; the only quoted path is the validated local copy.
        return subprocess.call(f'call "{release / "start.bat"}"'+suffix,
            shell=True, executable=os.environ.get('ComSpec', 'cmd.exe'), cwd=release, env=environment)
    except KeyboardInterrupt:
        print('RFQ launcher stopped.')
        return 130
    except SharedLaunchError as exc:
        print(('Shortcut could not be created: ' if args.create_shortcut else 'RFQ could not start: ')+str(exc), file=sys.stderr)
    except (OSError, ValueError, KeyError, zipfile.BadZipFile):
        print('RFQ could not prepare the local application. Check access to the release ZIP and your local Programs folder.', file=sys.stderr)
    return 2


if __name__ == '__main__':
    raise SystemExit(main())
