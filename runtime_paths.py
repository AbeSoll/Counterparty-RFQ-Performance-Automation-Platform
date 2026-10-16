"""Release-only writable defaults; development paths remain compatible."""
from pathlib import Path, PureWindowsPath
import os
import re
import stat


ROOT = Path(__file__).resolve().parent


def _network_root(path):
    text = str(path)
    return text.replace('\\', '/').startswith('//') or PureWindowsPath(text).drive.startswith('\\\\')


def _windows_drive_type(anchor):
    import ctypes
    function = ctypes.WinDLL('kernel32', use_last_error=True).GetDriveTypeW
    function.argtypes = [ctypes.c_wchar_p]
    function.restype = ctypes.c_uint
    return function(str(anchor))


def _reject_network_root(path):
    if _network_root(path):
        raise ValueError('RFQ local data must not use a UNC or network root.')
    if os.name == 'nt':
        try:
            drive_type = _windows_drive_type(path.anchor)
        except (OSError, AttributeError):
            raise ValueError('Cannot verify that the RFQ data drive is local.') from None
        if drive_type in (0, 1, 4):  # Unknown, unavailable, or DRIVE_REMOTE.
            raise ValueError('RFQ local data needs an available local drive, not a network drive.')


def _reject_linked_ancestors(path):
    # Walk from the anchor down: lstat(child) can itself traverse a parent link.
    # Reparse attributes cover junctions on Python 3.10, without is_junction().
    for candidate in reversed((path, *path.parents)):
        try:
            details = candidate.lstat()
        except FileNotFoundError:
            break
        except OSError:
            raise ValueError('Cannot verify an RFQ local path ancestor.') from None
        if stat.S_ISLNK(details.st_mode) or (
            getattr(details, 'st_file_attributes', 0)
            & getattr(stat, 'FILE_ATTRIBUTE_REPARSE_POINT', 0x400)
        ):
            raise ValueError('RFQ local paths cannot contain symbolic links, junctions or reparse points.')


def _reject_location(path, release, protected):
    if path.is_relative_to(release):
        raise ValueError('Writable RFQ data must stay outside the runtime release.')
    if any(re.fullmatch(r'OneDrive(?:[ _-].*)?', part, re.IGNORECASE) for part in path.parts):
        raise ValueError('Live RFQ data must stay outside OneDrive.')
    if any(path.is_relative_to(root) for root in protected):
        raise ValueError('Live RFQ data must stay outside configured OneDrive roots.')


def runtime_default(relative, legacy):
    """Resolve a writable release path without creating or migrating any data."""
    if not (ROOT / 'runtime-release.json').is_file():
        return Path(legacy)
    path = Path(relative)
    windows = PureWindowsPath(str(relative))
    if path.anchor or windows.anchor or '..' in path.parts or '..' in windows.parts:
        raise ValueError('Invalid local runtime path.')
    explicit = os.environ.get('RFQ_LOCAL_DATA_DIR', '').strip()
    if explicit:
        base = Path(os.path.expandvars(os.path.expanduser(explicit)))
    else:
        appdata = os.environ.get('LOCALAPPDATA', '').strip()
        if not appdata:
            raise ValueError('LOCALAPPDATA is unavailable; configure a private RFQ_LOCAL_DATA_DIR.')
        base = Path(appdata) / 'PETRONAS' / 'RFQPlatform'
    if not base.is_absolute():
        raise ValueError('RFQ local data directory must be an absolute private path.')
    _reject_network_root(base)
    protected = []
    for key in ('OneDrive', 'OneDriveCommercial', 'OneDriveConsumer'):
        value = os.environ.get(key, '').strip()
        if value:
            root = Path(os.path.expandvars(os.path.expanduser(value)))
            if not root.is_absolute():
                raise ValueError('Configured OneDrive roots must be absolute paths.')
            # A proven local drive cannot lie under a UNC root. Do not resolve
            # a remote protection root just to check an unrelated local path.
            if not _network_root(root):
                protected.append(Path(os.path.abspath(root)))
    destination = base / path
    for candidate in (base, destination):
        _reject_location(candidate, ROOT, protected)
        _reject_linked_ancestors(candidate)
    # No local destination or parent is followed until both paths pass lstat.
    resolved_base = base.resolve()
    resolved_destination = destination.resolve()
    resolved_protected = [root.resolve() for root in protected]
    for candidate in (base, destination):
        _reject_linked_ancestors(candidate)
    if not resolved_destination.is_relative_to(resolved_base):
        raise ValueError('RFQ runtime destination must remain inside its private data directory.')
    for candidate in (resolved_base, resolved_destination):
        _reject_location(candidate, ROOT.resolve(), resolved_protected)
    return resolved_destination
