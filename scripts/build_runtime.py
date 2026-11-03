"""Build an allowlisted, data-free runtime directory. No Git or network required."""
from __future__ import annotations

import argparse
import ast
import hashlib
import json
import os
from pathlib import Path, PurePosixPath, PureWindowsPath
import re
import shutil
import stat
import sys
import tempfile


if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


ROOT_MODULES = (
    'analytics_engine', 'bbg_avg_vol_setup', 'bbg_bop_api', 'bbg_client', 'bbg_diagnostics',
    'bbg_excel_check', 'bbg_extractor', 'bbg_ovml_bot', 'bbg_review', 'bbg_time',
    'business_rules', 'counterparty_store', 'dashboard_metrics', 'database', 'department_server', 'department_transfer', 'host_runtime',
    'excel_reader', 'excel_writer', 'onedrive_state', 'operator_identity',
    'parse_cp_cli', 'recover_rfq_snapshot', 'revision_store', 'session_manager',
    'web_app', 'workbook_counterparties', 'workbook_monthly', 'workbook_values',
    'runtime_launcher', 'runtime_paths', 'release_workbook', 'export_templates',
)
PACKAGES = {
    'cp_parser': (
        '__init__', 'base_parser', 'contextual_blocks', 'factory', 'models',
        'normalizers', 'universal_parser', 'parsers/__init__',
        'parsers/table_parsers', 'parsers/text_parsers',
    ),
    'rfq_platform': (
        '__init__', 'application/__init__', 'application/analysis_scope',
        'application/benchmark_discovery', 'application/benchmark_workflow',
        'application/bop_benchmarks', 'application/drafts',
        'application/flexible_benchmarks', 'application/flexible_comparison',
        'application/flexible_excel', 'application/flexible_history',
        'application/flexible_quotes', 'application/manual_import_separation',
        'application/manual_price_import', 'application/manual_reconciliation',
        'application/manual_workbook_sync', 'application/response_corpus',
        'application/screen_automation', 'application/structure_composer', 'application/report_period',
        'domain/__init__', 'domain/benchmark', 'domain/counterparties',
        'domain/monthly_strip', 'domain/ports', 'domain/quote_review', 'domain/rules',
        'domain/structure_snapshot', 'domain/structures', 'domain/time',
        'infrastructure/cumulative_excel', 'infrastructure/combined_excel',
        'infrastructure/local_capture', 'infrastructure/department_access', 'infrastructure/department_context', 'infrastructure/manual_import_separation',
        'infrastructure/manual_price_import', 'infrastructure/manual_workbook_sync',
        'infrastructure/schema', 'infrastructure/structure_storage',
    ),
    'workbook_import': (
        '__init__', 'classification', 'commit', 'extractor', 'fingerprint',
        'http', 'models', 'review', 'rollback', 'service', 'storage', 'manual_extract', 'manual_review',
        'operator_excel', 'atm_review',
    ),
}
WEB_FILES = (
    'analysis_scope.js', 'analytics.js', 'app.js', 'assets/favicon.ico',
    'assets/petronas-logo-dark.svg', 'assets/petronas-logo-white.svg',
    'assets/petronas-mark.png', 'atm_table_filters.js', 'band_colors.js',
    'bbg_capture_panel.js', 'bbg_fields.js', 'bloomberg.js', 'bop_benchmarks.js',
    'counterparties.js', 'date_format.js', 'department_login.html', 'department_login.js', 'error.html', 'flexible_benchmarks.js',
    'flexible_comparison.js', 'flexible_quotes.js', 'import.css', 'import.html',
    'import.js', 'manual_import.html', 'manual_import.js', 'index.html', 'manifest.webmanifest', 'ranking.js',
    'theme.js', 'ui.js', 'workspace.css', 'counterparties.css',
    'session_dropdown.js', 'structure_sorting.js', 'styles.css',
    'tenor_presets.js', 'treasury_dashboard.js', 'vendor/chart.umd.min.js',
)
SUPPORT_FILES = (
    'scripts/desktop-launcher.ps1', 'scripts/database_maintenance.py',
    'scripts/import_manual_prices.py', 'scripts/separate_manual_basket.py',
    'scripts/sync_manual_workbook.py', 'requirements.txt', 'requirements-bloomberg.txt',
    'requirements-department.txt', 'start-department.bat',
)
TEMPLATES = ('templates/export_template_v1.xlsx',
             'templates/FY2027 PCHP CP P&R Analysis.xlsx')
GENERATED = ('config/bloomberg.example.json', 'config/bloomberg-bop.example.json',
             'QUICK_START.txt', 'start.bat')


class ReleaseError(ValueError):
    pass


def _reject_links(path):
    # Path.is_junction is unavailable on Python 3.10/3.11. Windows reparse
    # attributes also catch directory junctions and linked source ancestors.
    for candidate in (path, *path.parents):
        try:
            details = candidate.lstat()
        except FileNotFoundError:
            continue
        if stat.S_ISLNK(details.st_mode) or (
                getattr(details, 'st_file_attributes', 0)
                & getattr(stat, 'FILE_ATTRIBUTE_REPARSE_POINT', 0x400)):
            raise ReleaseError('Release paths cannot contain links or reparse points.')


def runtime_sources():
    return tuple([module + '.py' for module in ROOT_MODULES]
        + [package + '/' + module + '.py' for package, modules in PACKAGES.items() for module in modules]
        + ['web/' + path for path in WEB_FILES] + list(SUPPORT_FILES))


def _safe_relative(relative):
    path = PurePosixPath(relative)
    if (not relative or '\\' in relative or ':' in relative or path.is_absolute()
            or any(part in ('', '.', '..') for part in relative.split('/'))):
        raise ReleaseError('Invalid release path.')
    return path


def _source_file(root, relative):
    path = _safe_relative(relative)
    target = root.joinpath(*path.parts)
    _reject_links(target)
    if not target.resolve().is_relative_to(root) or not target.is_file():
        raise ReleaseError('A required release input is missing or outside its source root.')
    return target


def sha256(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest() if hasattr(hashlib, 'file_digest') else _stream_digest(stream)


def _stream_digest(stream):
    digest = hashlib.sha256()
    for block in iter(lambda: stream.read(1024 * 1024), b''):
        digest.update(block)
    return digest.hexdigest()


def build_version(root):
    tree = ast.parse(_source_file(root, 'web_app.py').read_text(encoding='utf-8-sig'))
    for node in tree.body:
        if isinstance(node, ast.Assign) and any(isinstance(target, ast.Name) and target.id == 'DEPLOYMENT_VERSION' for target in node.targets):
            value = ast.literal_eval(node.value)
            if isinstance(value, str) and value:
                return value
    raise ReleaseError('Deployment version is missing.')


def _classify_source(root):
    """Unknown source/assets require a deliberate manifest review, not auto-copy."""
    expected = set(runtime_sources()) - {'runtime_launcher.py'}
    allowed_python = {path for path in expected if path.endswith('.py')} | {'runtime_launcher.py'}
    for package in PACKAGES:
        for path in (root / package).rglob('*.py'):
            if '__pycache__' not in path.parts and path.relative_to(root).as_posix() not in allowed_python:
                raise ReleaseError('Unclassified Python input; update the runtime manifest after review.')
    web = root / 'web'
    for path in web.rglob('*'):
        if path.is_file() and path.relative_to(web).as_posix() not in WEB_FILES:
            raise ReleaseError('Unclassified web asset; update the runtime manifest after review.')


def _validate_python_dependencies(root, sources):
    """Trace even lazy local imports without importing code or opening datasets."""
    modules = {path[:-3].replace('/', '.').removesuffix('.__init__') for path in sources if path.endswith('.py')}
    for relative in sources:
        if not relative.endswith('.py'):
            continue
        parts = relative[:-3].split('/')
        package = parts[:-1]
        tree = ast.parse(sources[relative].read_text(encoding='utf-8-sig'))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                dependencies = [name.name for name in node.names]
            elif isinstance(node, ast.ImportFrom):
                prefix = package[:len(package) - node.level + 1] if node.level else []
                base = '.'.join(prefix + ([node.module] if node.module else []))
                dependencies = [base] + [base + '.' + name.name for name in node.names]
            else:
                continue
            for dependency in dependencies:
                if not dependency:
                    continue
                candidate = root.joinpath(*dependency.split('.'))
                if ((candidate.with_suffix('.py').is_file() or (candidate / '__init__.py').is_file())
                        and dependency not in modules):
                    raise ReleaseError('A local Python dependency is absent from the runtime manifest.')


def _review_templates(root):
    receipt = json.loads(_source_file(root, 'template-clearance.json').read_text(encoding='utf-8'))
    if (receipt.get('schema_version') != 1 or not isinstance(receipt.get('files'), dict)
            or set(receipt['files']) != set(TEMPLATES)):
        raise ReleaseError('Both sanitized templates require a clearance receipt.')
    for relative in TEMPLATES:
        if sha256(_source_file(root, relative)) != receipt['files'][relative]:
            raise ReleaseError('A sanitized template differs from its clearance receipt.')
    _validate_template_content(root)
    return receipt


def _validate_template_content(root):
    # A matching hash is integrity, not proof that business content was cleared.
    if __package__:
        from .sanitize_release_templates import validate_release_templates
    else:
        from sanitize_release_templates import validate_release_templates
    from export_templates import validate_clean_export_template

    try:
        validate_release_templates(root)
        template_dir = Path(root) / 'templates'
        if not template_dir.is_dir():
            template_dir = Path(root)
        validate_clean_export_template(template_dir / 'export_template_v1.xlsx')
        validate_clean_export_template(template_dir / 'FY2027 PCHP CP P&R Analysis.xlsx', flexible=True)
    except (ValueError, OSError):
        raise ReleaseError('Release templates failed canonical or approved-baseline validation.') from None


def _configuration_examples():
    return {
        'config/bloomberg.example.json': {
            'host': '127.0.0.1', 'port': 8194, 'verified': False,
            'premium_unit': '', 'valuation_timezone': '',
        },
        'config/bloomberg-bop.example.json': {
            'schema_version': 1, 'verified': False,
            'premium_unit': '', 'valuation_timezone': '',
            'volatility_unit': 'percent',
            'fields': {'premium': 'FXOPT_PREMIUM', 'strike': 'FXOPT_STRIKE',
                       'swap_ref': 'FXOPT_FORWARD', 'valuation_at': 'OPT_TRADE_TIME',
                       'valuation_date': 'FXOPT_TRADE_DATE', 'volatility': 'FXOPT_VOLATILITY'},
            'mappings': [],
        },
    }


QUICK_START = """RFQ SYSTEM

Use only an organization-approved Windows workstation and Python 3.10+.
Keep the shared release as a distribution copy. Copy the complete folder to
a local, non-synced application directory before launching or updating it.
IT must install the packages listed in requirements.txt before first use.
Optional Bloomberg Desktop API setup uses requirements-bloomberg.txt.
The launcher never downloads or installs packages automatically.

Open start.bat. To create a Desktop shortcut: start.bat --create-shortcut
To check setup without opening RFQ data: python -B runtime_launcher.py --check
Choose Offline, Operator or Viewer as appropriate. Operator/Viewer snapshot
sharing requires an approved Shared State directory and permissions.

Databases, exports and local settings stay under
%LOCALAPPDATA%\\PETRONAS\\RFQPlatform, outside this application folder.
Existing databases are not replaced. Configure Bloomberg locally; the example
configuration contains no real instrument mappings.
Bloomberg workstation setup:
  start.bat --calibrate-ovml   Capture this workstation's OVML screen positions.
  start.bat --check-ovml       Show the local calibration status; no cursor movement.
  start.bat --setup-avg-vol    Verify the API field against OVML Buy/Sell Avg Vol.
With the three-file shared distribution, use Open-RFQ.bat with the same option.
These commands use the same local settings as the dashboard. They do not start
the server, import RFQs or publish snapshots. Keep calibration local to each PC.
Department workspace (shared RFQs; Bloomberg API runs on the host):
  Install requirements-department.txt using the approved local Python.
  Open-RFQ.bat --department-setup   Create an account and set the website address.
  Open-RFQ.bat --department-check   Check prerequisites without opening RFQ records.
  Open-RFQ.bat --department-prepare-data   Verify a copy of Operator records; no activation.
  Open-RFQ.bat --department-activate-data   Initial Operator copy with backup; refuses existing department RFQs.
  Open-RFQ.bat --department-share-data   Use primary RFQs and automatically publish beside this launcher.
  Open-RFQ.bat --department-lan     Set the corporate LAN address on this host.
  Open-RFQ.bat --department         Start the shared workspace at its configured address.
Use start.bat with the same options in a complete local release. Department
accounts stay in the department-preview subfolder of local RFQ data.
The default website is http://127.0.0.1:8081 for local testing. For direct corporate
LAN access, run --department-lan then --department; share the printed address.
Network/firewall access is configured separately. Direct LAN HTTP is unencrypted;
for HTTPS, use a local reverse proxy to 127.0.0.1:8081, preserving Host and setting
X-Forwarded-Proto to https. Keep Bloomberg signed in on this host. API configuration
is read from its existing local config folder. Screen capture remains host-only.
With --department-share-data, the host uses the primary rfq_platform.db and
publishes snapshots to Shared State beside Open-RFQ.bat. Keep that distribution
folder in OneDrive for sync. Enter each RFQ only once through the department site.
The desktop shortcut opens the same host; stop the local app before first setup.
The original isolated department mode remains separate until this opt-in.
Live Summary shows a backend-calculated export snapshot. Update RFQs in the
application and export again; editing Excel quotes does not rerun system ranks.
Use python -B for any support command so no bytecode is written into this
application folder. Never use another workstation's calibration without review.
The launcher ignores recognized Python caches and loads verified source files.
Missing or changed program files and other unexpected files still block startup.

Keep config/bloomberg.example.json and config/bloomberg-bop.example.json unchanged.
Actual settings belong in the local RFQ data config folder as bloomberg.json and
bloomberg-bop.json. Use RFQ_LOCAL_DATA_DIR if your approved local data location
differs from the default above. Never rename release examples into actual settings.
If integrity checks report missing, extra or changed files, extract a fresh complete
release into a new local folder and run python -B runtime_launcher.py --check there.
Retain existing local data/settings. Do not bypass runtime_launcher.py in start.bat.
Unit-price BOP catalogues use monthly USD/bbl prices independently of optional
RFQ volume. Flexible quarter/half/calendar comparisons average all matching months
equally, preserving exact values. They are not directly valued period options.
Trade-quantity mappings retain their quantity and settlement checks. Standard ATM
averaging also needs verified common strikes and equal monthly weights. Verify
repeated BOP IDs on the Terminal; never substitute a neighbouring month's ID.
For blank Buy/Sell Avg Vol columns, run start.bat --setup-avg-vol once on the
logged-in Bloomberg workstation. Use full-precision OVML Avg Vol values for one
configured Buy/Sell BOP pair. The setup searches field definitions, compares both
legs, and saves the mapping only after confirmation, with a local config backup.
Then click Check setup and Fetch Bloomberg. Setup never changes RFQ records.

Do not copy a development checkout, .git, datasets, old reports, private notes
or machine settings into this folder. Update by using a new complete release,
not by mixing individual old and new program files. Stop RFQ before updating.
Sharing this folder does not grant or limit access to operational snapshots;
those need separate organization-approved permissions.
"""


def build_release(source_root, template_root, destination):
    for path in (source_root, template_root, destination):
        _reject_links(Path(path).absolute())
    root = Path(source_root).resolve(strict=True)
    cleared = Path(template_root).resolve(strict=True)
    destination = Path(destination).absolute()
    if PureWindowsPath(str(destination)).drive.startswith('\\\\'):
        raise ReleaseError('Stage on a local disk, not a network share.')
    if destination.exists() or destination.is_symlink():
        raise ReleaseError('Release destination must not already exist.')
    if not destination.parent.is_dir() or destination.parent.is_symlink():
        raise ReleaseError('Use an existing local staging parent directory.')
    if (any(re.fullmatch(r'(?i)OneDrive(?:[ -].*)?', part) for part in destination.parts)
        or any(destination.resolve().is_relative_to(Path(os.environ[key]).resolve())
           for key in ('OneDrive', 'OneDriveCommercial', 'OneDriveConsumer') if os.environ.get(key))):
        raise ReleaseError('Stage locally; publication into OneDrive requires a separate approved action.')
    _classify_source(root)
    sources = {relative: _source_file(root, relative) for relative in runtime_sources()}
    sources['start.bat'] = _source_file(root, 'scripts/start-runtime.bat')
    _validate_python_dependencies(root, sources)
    clearance = _review_templates(cleared)
    sources.update({relative: _source_file(cleared, relative) for relative in TEMPLATES})
    version = build_version(root)
    # Validate every input before creating an output; partial failures remain
    # in an obvious, local staging directory, never as an accepted release.
    staging = Path(tempfile.mkdtemp(prefix='.rfq-staging-', dir=destination.parent))
    try:
        for relative, source in sources.items():
            target = staging / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source, target)
        for relative, cleared_hash in clearance['files'].items():
            if sha256(_source_file(staging, relative)) != cleared_hash:
                raise ReleaseError('A template changed after clearance; no release is approved.')
        _validate_template_content(staging)
        for relative, value in _configuration_examples().items():
            target = staging / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(json.dumps(value, indent=2) + '\n', encoding='utf-8')
        (staging / 'QUICK_START.txt').write_text(QUICK_START, encoding='utf-8')
        files = {path.relative_to(staging).as_posix(): sha256(path)
                 for path in sorted(staging.rglob('*')) if path.is_file()}
        manifest = {'schema_version': 1, 'build_version': version, 'files': files}
        (staging / 'runtime-release.json').write_text(json.dumps(manifest, indent=2) + '\n', encoding='utf-8')
        verify_release(staging)
        staging.rename(destination)
        return {'schema_version': 1, 'build_version': version, 'file_count': len(files) + 1,
                'bytes': sum(path.stat().st_size for path in destination.rglob('*') if path.is_file())}
    except Exception:
        # Do not remove arbitrary paths on failure. Staging contains only
        # allowlisted newly-created files and is never presented as a release.
        raise


def verify_release(root):
    _reject_links(Path(root).absolute())
    root = Path(root).resolve(strict=True)
    manifest = json.loads(_source_file(root, 'runtime-release.json').read_text(encoding='utf-8'))
    expected = set(runtime_sources()) | set(TEMPLATES) | set(GENERATED)
    if (manifest.get('schema_version') != 1 or not isinstance(manifest.get('files'), dict)
            or set(manifest['files']) != expected):
        raise ReleaseError('Runtime file list differs from the reviewed allowlist.')
    expected_dirs = {parent.as_posix() for relative in expected for parent in PurePosixPath(relative).parents if str(parent) != '.'}
    actual = set()
    for path in root.rglob('*'):
        _reject_links(path)
        relative = path.relative_to(root).as_posix()
        if path.is_dir() and relative not in expected_dirs:
            raise ReleaseError('Unexpected runtime directory.')
        if path.is_file():
            actual.add(relative)
    if actual != expected | {'runtime-release.json'}:
        raise ReleaseError('Unexpected or missing runtime files.')
    for relative, expected_hash in manifest['files'].items():
        if sha256(_source_file(root, relative)) != expected_hash:
            raise ReleaseError('Runtime file integrity check failed.')
    return manifest


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source-root', type=Path, default=Path(__file__).resolve().parents[1])
    parser.add_argument('--templates', type=Path, required=True, help='Locally sanitized template directory with clearance receipt')
    parser.add_argument('--output', type=Path, required=True, help='New local runtime folder, not a corporate sync target')
    args = parser.parse_args(argv)
    try:
        result = build_release(args.source_root, args.templates, args.output)
    except (ReleaseError, OSError, ValueError) as exc:
        # Never echo input file values or configuration contents in diagnostics.
        print('Release was not created: ' + str(exc))
        return 1
    print(json.dumps(result))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
