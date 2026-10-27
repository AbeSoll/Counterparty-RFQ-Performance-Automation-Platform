"""Start the approved RFQ ZIP from a verified local application copy.

The shared folder holds distribution files only. This helper never opens RFQ
databases or changes configuration, and never installs Python dependencies.
"""
from __future__ import annotations

import argparse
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
VERSION = '2026.10.27.2'
ARCHIVE_NAME = f'RFQ-System-{VERSION}.zip'
ARCHIVE_SHA256 = '6402055d8c7bce837033864b283424be0fa54fd79b83bf4d2b5d8c7849eda841'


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


def main(argv=None):
    parser = argparse.ArgumentParser(description='Open the approved shared RFQ release locally.')
    action = parser.add_mutually_exclusive_group()
    action.add_argument('--check', action='store_true', help='Verify setup without starting the server.')
    action.add_argument('--setup-avg-vol', action='store_true', help='Run the existing Bloomberg Avg Vol setup on this workstation.')
    action.add_argument('--calibrate-ovml', action='store_true', help='Calibrate Bloomberg OVML screen positions on this workstation.')
    action.add_argument('--check-ovml', action='store_true', help='Show this workstation\'s OVML calibration status without moving the cursor.')
    args = parser.parse_args(argv)
    try:
        local = os.environ.get('LOCALAPPDATA', '').strip()
        if not local:
            raise SharedLaunchError('Windows LOCALAPPDATA is unavailable.')
        archive = Path(__file__).absolute().parent/ARCHIVE_NAME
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
        environment = dict(os.environ, PYTHONDONTWRITEBYTECODE='1')
        environment.pop('PYTHONPATH', None)
        environment.pop('PYTHONPYCACHEPREFIX', None)
        # Arguments are fixed; the only quoted path is the validated local copy.
        return subprocess.call(f'call "{release / "start.bat"}"'+suffix,
            shell=True, executable=os.environ.get('ComSpec', 'cmd.exe'), cwd=release, env=environment)
    except KeyboardInterrupt:
        print('RFQ launcher stopped.')
        return 130
    except SharedLaunchError as exc:
        print('RFQ could not start: '+str(exc), file=sys.stderr)
    except (OSError, ValueError, KeyError, zipfile.BadZipFile):
        print('RFQ could not prepare the local application. Check access to the release ZIP and your local Programs folder.', file=sys.stderr)
    return 2


if __name__ == '__main__':
    raise SystemExit(main())
