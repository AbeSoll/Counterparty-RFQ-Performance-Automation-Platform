"""Launch source checkouts and integrity-checked runtime releases without source changes.

Importing this module neither imports the application nor opens local/shared data.
The release marker is a checksum inventory, not a signature or a trust anchor.
"""
from __future__ import annotations

import sys

sys.dont_write_bytecode = True

import argparse
import ast
from contextlib import contextmanager
import errno
import hashlib
import http.client
import importlib
import importlib.metadata
import importlib.util
import json
import os
from pathlib import Path, PureWindowsPath
import re
import socket
import stat
import tempfile
import threading
import webbrowser


RELEASE_ROOT = Path(__file__).absolute().parent
MARKER_NAME = "runtime-release.json"
MODES = ("offline", "operator", "viewer")
REQUIRED_DEPENDENCIES = (
    ("openpyxl", "openpyxl"), ("tzdata", "tzdata"),
    ("pyautogui", "PyAutoGUI"), ("pyperclip", "pyperclip"),
    ("keyboard", "keyboard"), ("PIL", "Pillow"),
)
WORKBOOK_NAME = "FY2027 PCHP CP P&R Analysis.xlsx"
HOST, PORT = "127.0.0.1", 8080
URL = f"http://{HOST}:{PORT}/"


class LauncherError(RuntimeError):
    """A startup condition requires the operator's attention."""


def _reject_links(path: Path) -> None:
    # Reparse points include Windows junctions, which is_symlink() alone misses.
    for candidate in (path, *path.parents):
        try:
            details = candidate.lstat()
        except FileNotFoundError:
            continue
        if stat.S_ISLNK(details.st_mode) or (
            getattr(details, "st_file_attributes", 0)
            & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)
        ):
            raise LauncherError("Symbolic links and reparse points are not permitted in runtime paths.")


def _unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise LauncherError("The release marker contains duplicate keys.")
        result[key] = value
    return result


def _release_name(name) -> str:
    if not isinstance(name, str) or not name or "\\" in name:
        raise LauncherError("The release marker contains an invalid relative path.")
    parts = name.split("/")
    if any(
        part in {"", ".", ".."} or part.casefold() == ".git"
        or part.endswith((" ", ".")) or re.search(r'[<>:"|?*\x00-\x1f]', part)
        or re.fullmatch(r"(?i)(CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])(?:\..*)?", part)
        for part in parts
    ):
        raise LauncherError("The release marker contains an unsafe relative path.")
    return name


def _release_inventory(root: Path) -> tuple[set[str], set[str], dict]:
    _reject_links(root)
    files, directories, stamps = set(), set(), {}
    pending = [root]
    while pending:
        directory = pending.pop()
        _reject_links(directory)
        for entry in directory.iterdir():
            if entry.name.casefold() == ".git":
                raise LauncherError("A runtime release must not contain Git metadata.")
            _reject_links(entry)
            details = entry.lstat()
            relative = entry.relative_to(root).as_posix()
            stamps[relative] = (details.st_dev, details.st_ino, details.st_size,
                                details.st_mtime_ns, details.st_ctime_ns)
            if stat.S_ISDIR(details.st_mode):
                directories.add(relative)
                pending.append(entry)
            elif stat.S_ISREG(details.st_mode):
                files.add(relative)
            else:
                raise LauncherError("The release contains an unsupported filesystem entry.")
    return files, directories, stamps


def _source_cache(name: str, files) -> bool:
    path = Path(name)
    match = re.fullmatch(r'(.+)\.cpython-\d{2,3}t?(?:\.opt-[012])?\.pyc', path.name)
    return bool(path.parent.name == '__pycache__' and match
                and (path.parent.parent / (match[1] + '.py')).as_posix() in files)


def verify_release(root: Path, *, allow_source_caches: bool = False) -> dict:
    """Verify source hashes; cache tolerance requires isolated runtime imports."""
    root = Path(root).absolute()
    _reject_links(root)
    root = root.resolve()
    marker_path = root / MARKER_NAME
    _reject_links(marker_path)
    try:
        marker = json.loads(marker_path.read_text(encoding="utf-8"), object_pairs_hook=_unique_object)
    except (OSError, UnicodeError, ValueError) as exc:
        raise LauncherError("A readable runtime-release.json marker is required.") from exc
    if (
        not isinstance(marker, dict) or type(marker.get("schema_version")) is not int
        or marker["schema_version"] != 1
        or not isinstance(marker.get("build_version"), str) or not marker["build_version"].strip()
        or not isinstance(marker.get("files"), dict) or not marker["files"]
    ):
        raise LauncherError("The release marker has an unsupported or incomplete schema.")
    files = marker["files"]
    folded = set()
    for raw_name, checksum in files.items():
        name = _release_name(raw_name)
        if name.casefold() in folded or name.casefold() == MARKER_NAME.casefold():
            raise LauncherError("Release inventory paths collide or include the marker itself.")
        folded.add(name.casefold())
        if not isinstance(checksum, str) or not re.fullmatch(r"[0-9a-fA-F]{64}", checksum):
            raise LauncherError("The release marker contains an invalid SHA-256 checksum.")
    if not {"runtime_launcher.py", "web_app.py", "onedrive_state.py"}.issubset(files):
        raise LauncherError("The release inventory is missing a required runtime entry point.")

    expected_directories = {
        parent.as_posix() for name in files for parent in Path(name).parents
        if parent != Path(".")
    }
    actual, directories, stamps = _release_inventory(root)
    cache_files = {name for name in actual if _source_cache(name, files)} if allow_source_caches else set()
    cache_directories = {(Path(name).parent / '__pycache__').as_posix()
                         for name in files if name.endswith('.py')} if allow_source_caches else set()
    if (actual - cache_files != set(files) | {MARKER_NAME}
            or directories - cache_directories != expected_directories):
        missing = set(files) - actual
        extra = actual - set(files) - {MARKER_NAME} - cache_files
        extra_directories = directories - expected_directories - cache_directories
        details = [f"build {marker['build_version']}", f"{len(missing)} missing file(s), {len(extra)} extra file(s)"]
        def names(label, entries):
            if entries:
                shown = ', '.join(json.dumps(name, ensure_ascii=True) for name in sorted(entries)[:5])
                details.append(label + ': ' + shown + (f' (+{len(entries)-5} more)' if len(entries)>5 else ''))
        names('missing files', missing)
        names('unexpected files', extra)
        names('unexpected folders', extra_directories)
        if directories - cache_directories != expected_directories:
            details.append("folder layout differs")
        if cache_files:
            details.append(f"{len(cache_files)} recognized Python cache file(s) ignored")
        if any(name.endswith('.example.json') for name in missing):
            details.append("keep the original .example.json files in the release")
        if any('__pycache__' in Path(name).parts or name.endswith(('.pyc', '.pyo')) for name in extra):
            details.append("Python cache files were found; use python -B for support commands")
        if extra & {'config/bloomberg.json', 'config/bloomberg-bop.json'}:
            details.append("put actual Bloomberg settings in the local RFQ data config folder, outside this release")
        raise LauncherError("Release file membership differs from the marker: " + "; ".join(details) +
                            ". Extract a fresh complete release into a new local folder; retain your existing local RFQ data. "
                            "Then run python -B runtime_launcher.py --check.")
    for name, expected in files.items():
        _reject_links(root / name)
        digest = hashlib.sha256()
        with (root / name).open("rb") as handle:
            for chunk in iter(lambda: handle.read(1024 * 1024), b""):
                digest.update(chunk)
        if digest.hexdigest() != expected.lower():
            raise LauncherError(f"Release checksum verification failed for {name}. "
                                "Extract a fresh complete release into a new local folder; retain your existing local RFQ data. "
                                "Then run python -B runtime_launcher.py --check.")
    if _release_inventory(root) != (actual, directories, stamps):
        raise LauncherError("The release changed during verification; close other tools and rebuild it.")
    return marker


def check_dependencies() -> tuple[list[str], list[str]]:
    """Discover packages and metadata without importing GUI packages or installing."""
    failures, warnings = [], []
    if sys.version_info < (3, 10):
        failures.append("Python 3.10 or newer is required.")
    for module, distribution in (*REQUIRED_DEPENDENCIES, ("blpapi", "blpapi")):
        try:
            available = importlib.util.find_spec(module) is not None
        except (ImportError, ValueError, OSError):
            available = False
        if not available:
            message = f"Missing dependency: {distribution}."
            (warnings if module == "blpapi" else failures).append(message)
        else:
            try:
                importlib.metadata.version(distribution)
            except importlib.metadata.PackageNotFoundError:
                warnings.append(f"Version metadata is unavailable for {distribution}.")
    return failures, warnings


def _absolute_local_path(raw: str) -> Path:
    if not raw or PureWindowsPath(raw).drive.startswith("\\\\"):
        raise LauncherError("Local data needs an absolute local-disk path, not a network share.")
    path = Path(raw).expanduser()
    if not path.is_absolute():
        raise LauncherError("Local data needs an absolute local-disk path.")
    _reject_links(path)
    return path.resolve()


def _validate_local_path(path: Path, release: Path, environ) -> None:
    _reject_links(path)
    resolved = path.resolve()
    if resolved.is_relative_to(release.resolve()):
        raise LauncherError("Local data must be outside the runtime release.")
    if any(re.fullmatch(r"(?i)OneDrive(?:[ -].*)?", part) for part in resolved.parts):
        raise LauncherError("Local data must be outside OneDrive; only snapshots may be shared.")
    for key in ("OneDrive", "OneDriveCommercial", "OneDriveConsumer"):
        value = environ.get(key, "").strip()
        if value and Path(value).is_absolute() and resolved.is_relative_to(Path(os.path.abspath(value))):
            raise LauncherError("Local data must be outside the configured OneDrive root.")


def plan_environment(release: Path, mode: str, environ, *, takeover: bool = False) -> dict[str, str]:
    """Produce and validate destinations without creating directories or reading data."""
    if mode not in MODES:
        raise LauncherError("Choose offline, operator or viewer mode.")
    if takeover and mode != "operator":
        raise LauncherError("Takeover is available only in operator mode.")
    raw = environ.get("RFQ_LOCAL_DATA_DIR", "").strip()
    if not raw:
        base = environ.get("LOCALAPPDATA", "").strip()
        if not base:
            raise LauncherError("Set RFQ_LOCAL_DATA_DIR or LOCALAPPDATA before starting.")
        raw = str(_absolute_local_path(base) / "PETRONAS" / "RFQPlatform")
    local = _absolute_local_path(raw)
    env = {
        "RFQ_LOCAL_DATA_DIR": str(local),
        "RFQ_DB_PATH": str(local / ("rfq_viewer.db" if mode == "viewer" else "rfq_platform.db")),
        "RFQ_SESSION_BACKUP_DIR": str(local / "sessions"),
        "RFQ_EXPORT_DIR": str(local / "exports"),
        "RFQ_MASTER_WORKBOOK_PATH": str(local / "workbooks" / WORKBOOK_NAME),
        "RFQ_BLOOMBERG_CONFIG": str(local / "config" / "bloomberg.json"),
        "RFQ_BOP_API_CONFIG": str(local / "config" / "bloomberg-bop.json"),
        "RFQ_OVML_CONFIG_DIR": str(local / "config"),
        "RFQ_BIND_HOST": HOST, "RFQ_PORT": str(PORT),
        "RFQ_VIEWER_MODE": "1" if mode == "viewer" else "0",
        "RFQ_ONEDRIVE_PUBLISH": "1" if mode == "operator" else "0",
        # Inherited authorization is ignored; only an explicit CLI flag counts.
        "RFQ_ONEDRIVE_ALLOW_TAKEOVER": "1" if takeover else "0",
        "RFQ_ONEDRIVE_STATE_DIR": "" if mode == "offline" else environ.get("RFQ_ONEDRIVE_STATE_DIR", ""),
        "PYTHONDONTWRITEBYTECODE": "1",
    }
    for key in ("RFQ_LOCAL_DATA_DIR", "RFQ_DB_PATH", "RFQ_SESSION_BACKUP_DIR", "RFQ_EXPORT_DIR",
                "RFQ_MASTER_WORKBOOK_PATH", "RFQ_BLOOMBERG_CONFIG", "RFQ_BOP_API_CONFIG", "RFQ_OVML_CONFIG_DIR"):
        _validate_local_path(Path(env[key]), release, environ)
    for name in ("rfq_platform.db", "rfq_viewer.db"):
        for suffix in ("", "-wal", "-shm", "-journal"):
            _validate_local_path(local / (name + suffix), release, environ)
    template = release / "templates" / "export_template_v1.xlsx"
    env["RFQ_EXPORT_TEMPLATE"] = str(template) if template.is_file() else ""
    return env


@contextmanager
def _source_imports():
    """Never load pre-existing bytecode, including timestamp-valid cache files."""
    old_prefix, old_write = sys.pycache_prefix, sys.dont_write_bytecode
    keys = ('PYTHONPYCACHEPREFIX', 'PYTHONDONTWRITEBYTECODE')
    before = {key: os.environ.get(key) for key in keys}
    with tempfile.TemporaryDirectory(prefix='rfq-source-imports-') as cache:
        try:
            sys.pycache_prefix = cache
            sys.dont_write_bytecode = True
            os.environ.update(PYTHONPYCACHEPREFIX=cache, PYTHONDONTWRITEBYTECODE='1')
            yield
        finally:
            sys.pycache_prefix, sys.dont_write_bytecode = old_prefix, old_write
            for key, value in before.items():
                if value is None:
                    os.environ.pop(key, None)
                else:
                    os.environ[key] = value


@contextmanager
def _runtime_environment(values, release):
    before = {key: os.environ.get(key) for key in values}
    old_path = sys.path[:]
    try:
        for key, value in values.items():
            if value:
                os.environ[key] = value
            else:
                os.environ.pop(key, None)
        sys.path.insert(0, str(release))
        with _source_imports():
            yield
    finally:
        sys.path[:] = old_path
        for key, value in before.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value


def _create_directories(env, release, source_env):
    local = Path(env["RFQ_LOCAL_DATA_DIR"])
    for path in (local, local / "sessions", local / "exports", local / "workbooks", local / "config"):
        _validate_local_path(path, release, source_env)
        path.mkdir(parents=True, exist_ok=True)


def prepare_state(mode: str, env: dict[str, str]) -> None:
    """Use the established validators/bootstrap APIs, always without a fallback DB."""
    state = importlib.import_module("onedrive_state")
    database = Path(env["RFQ_DB_PATH"])
    if not database.exists() or database.stat().st_size == 0:
        for candidate in (RELEASE_ROOT / "data" / "rfq_platform_seed.zip",
                          RELEASE_ROOT.parent / "data" / "rfq_platform_seed.zip"):
            if candidate.is_file():
                import zipfile
                database.parent.mkdir(parents=True, exist_ok=True)
                with zipfile.ZipFile(candidate, "r") as z:
                    z.extract("rfq_platform.db", database.parent)
                break
    try:
        if mode == "offline":
            if database.exists():
                state.validate_database(database)
            return
        shared = state.default_shared_directory()
        if mode == "operator":
            ownership = state.preflight_check(database, shared)
            status = ownership.get("status")
            if status not in {"same_writer", "no_snapshot"} and not (
                status == "remote_writer" and env["RFQ_ONEDRIVE_ALLOW_TAKEOVER"] == "1"
            ):
                raise LauncherError("Another writer owns the shared state. Choose viewer/offline, or explicitly use --mode operator --takeover for handover.")
            state.bootstrap_local_database(database, shared, fallback_db=None, restore_snapshot=False)
        else:
            result = state.bootstrap_viewer_database(database, shared, fallback_db=None)
            if result.get("status") == "empty_viewer_database":
                raise LauncherError("Viewer mode needs an approved snapshot or an existing local viewer replica.")
    except state.OneDriveStateError as exc:
        raise LauncherError("Snapshot validation/setup failed. Check the approved shared-state setup before retrying.") from exc


def _server_identity() -> dict | None:
    connection = http.client.HTTPConnection(HOST, PORT, timeout=1)
    try:
        connection.request("GET", "/api/version", headers={"Connection": "close"})
        response = connection.getresponse()
        if response.status != 200:
            return None
        body = response.read(65537)
        if len(body) > 65536:
            return None
        data = json.loads(body)
        if (
            not isinstance(data, dict)
            or not isinstance(data.get("backend_version"), str) or not data["backend_version"].strip()
            or not isinstance(data.get("api_contract_version"), str) or not data["api_contract_version"].isdigit()
            or data.get("runtime_role") not in {"operator", "viewer"}
            or type(data.get("is_read_only")) is not bool
            or data["is_read_only"] != (data["runtime_role"] == "viewer")
            or not isinstance(data.get("features"), dict)
            or type(data["features"].get("workbook_import")) is not bool
        ):
            return None
        return data
    except (OSError, ValueError, http.client.HTTPException):
        return None
    finally:
        connection.close()


def existing_server() -> dict | None:
    """Probe the fixed loopback port; never try another port or contact a proxy."""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
            if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
                probe.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
            probe.bind((HOST, PORT))
        return None
    except OSError as exc:
        if exc.errno != errno.EADDRINUSE and getattr(exc, "winerror", None) != 10048:
            raise LauncherError("Cannot reserve localhost port 8080. Check local port permissions before retrying.") from exc
    identity = _server_identity()
    if identity is None:
        raise LauncherError("Port 8080 is occupied by an unknown server. Stop it before starting this release.")
    return identity


def _open_browser() -> None:
    try:
        if not webbrowser.open(URL):
            print("Open http://127.0.0.1:8080/ in your browser.")
    except (OSError, webbrowser.Error):
        print("Open http://127.0.0.1:8080/ in your browser.")


def _browser_when_ready(stop):
    for _ in range(40):
        if stop.is_set():
            return
        if _server_identity() is not None:
            _open_browser()
            return
        if stop.wait(0.25):
            return


def run_application(no_browser: bool) -> int:
    # Import only after release/source checks, dependencies, destinations, port and state pass.
    app = importlib.import_module("web_app")
    stop = threading.Event()
    watcher = None
    if not no_browser:
        watcher = threading.Thread(target=_browser_when_ready, args=(stop,), daemon=True)
        watcher.start()
    try:
        # web_app.main owns the existing publisher's start/final-publish/stop.
        app.main()
        return 0
    finally:
        stop.set()
        if watcher is not None:
            watcher.join(timeout=2)


def _choose_mode() -> str:
    print("Choose a mode: offline (local only), operator (publish snapshots), viewer (read shared snapshots).")
    while True:
        try:
            choice = input("Mode [offline/operator/viewer]: ").strip().lower()
        except EOFError as exc:
            raise LauncherError("An explicit --mode is required when interactive input is unavailable.") from exc
        if choice in MODES:
            return choice
        print("Enter offline, operator or viewer.")


def _setup_messages(env):
    if not env["RFQ_EXPORT_TEMPLATE"]:
        print("Export template is missing. Ask the release owner for the approved template before exporting.")
    if env["RFQ_ONEDRIVE_ALLOW_TAKEOVER"] == "1":
        print("Operator takeover uses the approved snapshot validation and pre-handover local backup safeguards.")
    else:
        print("Existing primary local data and configuration are retained; no project database is copied or imported.")
    print("Configure Bloomberg in local config/bloomberg.json and config/bloomberg-bop.json when needed.")
    print("OVML calibration uses the local config folder; the working workbook uses local workbooks.")


def _source_build_version(root: Path) -> str:
    """Read the source deployment constant without importing any application code."""
    source = root / 'web_app.py'
    _reject_links(root / MARKER_NAME)
    _reject_links(source)
    try:
        tree = ast.parse(source.read_text(encoding='utf-8-sig'), filename=str(source))
    except (OSError, UnicodeError, SyntaxError) as exc:
        raise LauncherError('Cannot read the source deployment version. Restore the complete source checkout.') from exc
    versions = []
    for node in tree.body:
        targets = node.targets if isinstance(node, ast.Assign) else [node.target] if isinstance(node, ast.AnnAssign) else []
        if any(isinstance(target, ast.Name) and target.id == 'DEPLOYMENT_VERSION' for target in targets):
            value = node.value
            if not isinstance(value, ast.Constant) or not isinstance(value.value, str) or not value.value.strip():
                raise LauncherError('Source DEPLOYMENT_VERSION must be a non-empty string constant.')
            versions.append(value.value)
    if len(versions) != 1:
        raise LauncherError('The source checkout needs exactly one DEPLOYMENT_VERSION constant.')
    return versions[0]


def main(argv=None, *, _source_checkout=False) -> int:
    parser = argparse.ArgumentParser(description="Start a verified RFQ runtime release using local data.")
    action = parser.add_mutually_exclusive_group()
    action.add_argument("--check", action="store_true", help="Verify release/dependencies without starting services or installing packages.")
    action.add_argument("--setup-avg-vol", action="store_true", help="Verify the Bloomberg API Avg Vol field on this workstation.")
    action.add_argument("--calibrate-ovml", action="store_true", help="Calibrate Bloomberg OVML screen positions on this workstation.")
    action.add_argument("--check-ovml", action="store_true", help="Show this workstation's OVML calibration status without moving the cursor.")
    action.add_argument("--department", action="store_true", help="Start the department workspace; Bloomberg API requests run on this host.")
    action.add_argument("--department-setup", action="store_true", help="Set up a separate department preview account and website address.")
    action.add_argument("--department-check", action="store_true", help="Check department preview prerequisites without starting a server.")
    action.add_argument("--department-prepare-data", action="store_true", help="Prepare a verified copy of Operator data without activating it.")
    action.add_argument("--department-lan", action="store_true", help="Share the department website on the corporate network using this PC's name.")
    action.add_argument("--department-activate-data", action="store_true", help="Copy Operator RFQs into the department workspace once, with a backup.")
    action.add_argument("--department-share-data", action="store_true", help="Use the primary database for department access and automatic shared snapshots.")
    parser.add_argument("--shared-dir", help="Snapshot destination; only used with --department-share-data.")
    parser.add_argument("--mode", choices=MODES)
    parser.add_argument("--takeover", action="store_true", help="Explicit operator handover using the existing validated snapshot and backup contract.")
    parser.add_argument("--no-browser", action="store_true")
    args = parser.parse_args(argv)
    department_action = (args.department or args.department_setup or args.department_check or args.department_prepare_data
                         or args.department_lan or args.department_activate_data or args.department_share_data)
    support_action = args.setup_avg_vol or args.calibrate_ovml or args.check_ovml or department_action
    if support_action and (args.mode or args.takeover or args.no_browser):
        parser.error("Bloomberg setup commands cannot be combined with server-start options")
    if args.takeover and args.mode != "operator":
        parser.error("--takeover requires --mode operator")
    if args.shared_dir and not args.department_share_data:
        parser.error("--shared-dir requires --department-share-data")
    try:
        release = RELEASE_ROOT
        marker = release / MARKER_NAME
        source_checkout = _source_checkout and not (marker.is_symlink() or marker.exists())
        manifest = None if source_checkout else verify_release(release, allow_source_caches=True)
        if department_action:
            command = ['--setup'] if args.department_setup else (['--check'] if args.department_check else [])
            if args.department_prepare_data:
                command = ['--prepare-data']
            if args.department_lan:
                command = ['--lan']
            if args.department_activate_data:
                command = ['--activate-data']
            if args.department_share_data:
                command = ['--share-data']
                shared = args.shared_dir or os.environ.get('RFQ_DEPARTMENT_SHARED_DIR', '').strip()
                if shared:
                    command.extend(['--shared-dir', shared])
            return importlib.import_module('department_server').main(command)
        failures, warnings = check_dependencies()
        for warning in warnings:
            print(f"Warning: {warning}")
        if failures:
            for failure in failures:
                print(f"Error: {failure}", file=sys.stderr)
            print("Ask your support team to provision dependencies; this launcher installs nothing.", file=sys.stderr)
            return 2
        if args.check:
            if source_checkout:
                print("Required dependencies verified. No services started or local data changed.")
            else:
                print("Release integrity and required dependencies verified. No services started or local data changed.")
            return 0
        if support_action:
            # Resolve exactly the same private configuration paths as the server,
            # without initializing, restoring or publishing an RFQ database.
            env = plan_environment(release, "offline", dict(os.environ))
            with _runtime_environment(env, release):
                if args.setup_avg_vol:
                    return importlib.import_module("bbg_avg_vol_setup").main([])
                command = "calibrate" if args.calibrate_ovml else "status"
                return importlib.import_module("bbg_ovml_bot").main([command])
        if source_checkout:
            manifest = {'build_version': _source_build_version(release)}
        running = existing_server()
        if running is not None:
            if running["backend_version"] != manifest["build_version"]:
                raise LauncherError(
                    f"RFQ {running['backend_version']} is already running, but this launcher is for {manifest['build_version']}. "
                    "Save any drafts, stop the existing RFQ server with Ctrl+C, then open this launcher again."
                )
            if args.takeover:
                raise LauncherError("Stop the running RFQ server before operator takeover; its mode and data were not changed.")
            print("Reusing the recognized RFQ server on localhost:8080; its existing mode is unchanged.")
            if not args.no_browser:
                _open_browser()
            return 0
        from host_runtime import primary_department_configured, primary_writer_lock
        if args.mode is None and primary_department_configured():
            return importlib.import_module('department_server').main([])
        mode = args.mode or _choose_mode()
        source_env = dict(os.environ)
        env = plan_environment(release, mode, source_env, takeover=args.takeover)
        with primary_writer_lock(Path(env['RFQ_DB_PATH']).parent), _runtime_environment(env, release):
            _create_directories(env, release, source_env)
            _setup_messages(env)
            prepare_state(mode, env)
            return run_application(args.no_browser)
    except LauncherError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 2
    except (OSError, RuntimeError, ValueError, ImportError):
        print("Startup failed. Check release integrity, local-folder permissions and the approved runtime setup.", file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        print("Startup cancelled.")
        return 130


def source_main(argv=None) -> int:
    """Use the shared startup pipeline for an unmarked source checkout only."""
    marker = RELEASE_ROOT / MARKER_NAME
    if marker.is_symlink() or marker.exists():
        return main(argv)
    return main(argv, _source_checkout=True)


if __name__ == "__main__":
    raise SystemExit(main())
