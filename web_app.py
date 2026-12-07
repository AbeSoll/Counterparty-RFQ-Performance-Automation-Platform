"""
web_app.py — RFQ Review Dashboard Web Server
=============================================
Self-contained HTTP server (stdlib only — no pip installs).
Serves a premium dark-mode web UI and exposes a JSON API
for the CP Response Parser engine.

Usage:
    python web_app.py
    → Opens http://localhost:8080 in the browser
"""
from __future__ import annotations

import copy
import gzip
import hashlib
import io
import json
import logging
import math
import os
import re
import secrets
import socket
import sys
import time
import traceback
from operator_identity import account_name
from functools import wraps
from contextlib import contextmanager
from copy import deepcopy
from threading import BoundedSemaphore, RLock
from datetime import datetime
from decimal import Decimal
from http.server import ThreadingHTTPServer, SimpleHTTPRequestHandler
from pathlib import Path
from urllib.parse import urlparse, parse_qs


def _load_local_env() -> None:
    """Load ignored local settings without overriding managed environment values."""
    env_path = Path(__file__).resolve().parent / ".env"
    if not env_path.exists():
        return
    for raw_line in env_path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


_load_local_env()

# Ensure cp_parser is importable
sys.path.insert(0, str(Path(__file__).resolve().parent))

from cp_parser import CPParserFactory
from cp_parser.models import SessionConfig, ParseContext
from analytics_engine import calculate_session_summary
from rfq_platform.domain.rules import get_cp_classification, normalize_tenor_band_pairs, session_tenor_band_pairs
from excel_writer import RFQExcelWriter, export_session_to_excel, export_monthly_to_excel, find_ingest_workbook
from session_manager import SessionManager
from counterparty_store import directory, save_change, today as directory_today
from rfq_platform.domain.counterparties import session_directory, session_cps
from bbg_extractor import BloombergBOPExtractor
from bbg_bop_api import bop_api_resources
from rfq_platform.application.bop_benchmarks import prepare_bop_request, fetch_bop_benchmarks, bop_failure_message
from rfq_platform.domain.benchmark import reviewed_benchmarks
from rfq_platform.application import BenchmarkRequestError, BenchmarkWorkflow, ParseDraftStore
from rfq_platform.application.screen_automation import (
    create_screen_automation_job,
    screen_result_to_benchmark_result,
    validate_screen_automation_result,
)
from rfq_platform.infrastructure.local_capture import LocalCaptureRunner, CaptureBusy
from rfq_platform.infrastructure.department_context import current_department_session, department_benchmark_route
from workbook_import.models import ImportFailure
from workbook_import.http import upload_part, json_body
from revision_store import mutation_expected
from onedrive_state import OneDriveSnapshotPublisher, OneDriveStateError, default_shared_directory
from rfq_platform.application.structure_composer import (
    StructureWorkflowPending,
    require_legacy_scope,
    preview_configuration,
    apply_configuration,
)
from rfq_platform.application.flexible_quotes import extract_quotes, approve_quotes, revise_saved_quotes, manual_quote_draft, MYT
from rfq_platform.application.flexible_benchmarks import create_exact_job, reviewed_exact_benchmarks

# ---------------------------------------------------------------------------
# Config & In-Memory State
# ---------------------------------------------------------------------------
HOST = os.environ.get("RFQ_BIND_HOST", "127.0.0.1")
PORT = int(os.environ.get("RFQ_PORT", "8080"))
ALLOWED_ORIGIN = os.environ.get("RFQ_ALLOWED_ORIGIN", "").strip()
MAX_BODY_BYTES = int(os.environ.get("RFQ_MAX_BODY_BYTES", 10 * 1024 * 1024))
WEB_DIR = Path(__file__).resolve().parent / "web"
DEPLOYMENT_VERSION = "2026.11.09.2"
API_CONTRACT_VERSION = "5"
if __name__ == '__main__':
    # Direct support launches must claim storage before SessionManager can
    # initialize or migrate it. Managed launchers already hold this same lease.
    import atexit
    from host_runtime import primary_writer_lock
    from session_manager import DEFAULT_DB_PATH
    _direct_db = os.environ.get('RFQ_DB_PATH', '').strip()
    _direct_db = Path(os.path.expandvars(os.path.expanduser(_direct_db))) if _direct_db else DEFAULT_DB_PATH
    _direct_writer = primary_writer_lock(_direct_db.resolve().parent)
    try:
        _direct_writer.__enter__()
    except (ValueError, OSError) as error:
        print('Error: ' + str(error))
        raise SystemExit(2)
    atexit.register(_direct_writer.__exit__, None, None, None)
factory = CPParserFactory()
session_manager = SessionManager()
state_lock = RLock()
# Lazy construction: importing the HTTP module does not migrate the staging schema.
workbook_import_service = None
local_capture_runner = None


def get_local_capture_runner():
    global local_capture_runner
    with state_lock:
        if local_capture_runner is None:
            root = Path(os.environ.get('LOCALAPPDATA', str(session_manager.db_path.parent))) / 'PETRONAS' / 'RFQPlatform' / 'bbg-capture'
            local_capture_runner = LocalCaptureRunner(root)
        return local_capture_runner


def get_workbook_import_service():
    global workbook_import_service
    if workbook_import_service is None:
        from workbook_import.service import WorkbookImportService
        from workbook_import.models import Limits
        workbook_import_service = WorkbookImportService(
            session_manager.db_path, session_manager.db_path.parent / "workbook_sources", Limits.from_environment()
        )
    return workbook_import_service


def workbook_import_enabled() -> bool:
    """Keep historical workbook import out of the current Front Office workflow."""
    return os.environ.get("RFQ_ENABLE_WORKBOOK_IMPORT", "").strip().lower() in {
        "1", "true", "yes", "on",
    }


def is_workbook_import_api(path: str) -> bool:
    return (
        path == "/api/ingest-master-excel"
        or path in {
            "/api/workbook-sources",
            "/api/workbook-sources/register-current",
            "/api/import-previews",
            "/api/import-batches",
        }
        or path.startswith("/api/import-previews/")
        or path.startswith("/api/import-batches/")
    )


def is_viewer_mode() -> bool:
    """Check if server is running in read-only viewer mode."""
    department = current_department_session()
    return bool(department and department.role == 'viewer') or os.environ.get("RFQ_VIEWER_MODE", "").strip().lower() in {"1", "true", "yes", "on"}


def is_mutating_api(path: str) -> bool:
    """Identify modifying endpoints that are forbidden in viewer mode."""
    read_only_post_paths = {
        "/api/sessions/load",
        "/api/export",
        "/api/export-excel",
        "/api/export-monthly-excel",
        "/api/export-cumulative-excel",
        "/api/generate-commentary",
    }
    return path.startswith("/api/") and path not in read_only_post_paths


class ApprovalValidationError(ValueError):
    """Raised when an approval payload is not financially or structurally valid."""

    def __init__(self, errors: list[str]):
        self.errors = errors
        super().__init__("; ".join(errors))


class ApprovalContextError(ValueError):
    """Raised when an approval no longer belongs to the active RFQ parse draft."""


def _parse_draft_ttl() -> int:
    try:
        return max(60, int(os.environ.get("RFQ_PARSE_DRAFT_TTL_SECONDS", "900")))
    except ValueError:
        return 900


parse_drafts = ParseDraftStore(_parse_draft_ttl())
bbg_previews = ParseDraftStore(900, max_entries=64)
bbg_screen_jobs = ParseDraftStore(4 * 60 * 60, max_entries=64)
bbg_request_slot = BoundedSemaphore(1)
benchmark_workflow = None


def get_benchmark_workflow() -> BenchmarkWorkflow:
    """Build the Bloomberg use case from the current process adapters."""
    global benchmark_workflow
    if (
        benchmark_workflow is None
        or getattr(benchmark_workflow, "_preview_store", None) is not bbg_previews
    ):
        benchmark_workflow = BenchmarkWorkflow(
            provider_factory=lambda: BloombergBOPExtractor(),
            preview_store=bbg_previews,
            request_slot=bbg_request_slot,
        )
    return benchmark_workflow

# Historical Excel import is disabled by default and remains an explicit,
# review-first recovery capability. Importing this module must never mutate
# session data or the master workbook.

# Load Latest Session or Initialize Fresh
latest_sessions = session_manager.list_sessions()
if latest_sessions:
    initial_data = session_manager.load_session(latest_sessions[0]["session_id"])
    if initial_data:
        current_session = SessionConfig.from_dict(initial_data.get("session", {}))
        approved_cps = initial_data.get("approved_cps", {})
    else:
        current_session = SessionConfig(
            session_id=session_manager.next_session_id(datetime.now().strftime("%Y-%m-%d")),
            date=datetime.now().strftime("%Y-%m-%d"),
            exercise_sequence=session_manager.next_exercise_sequence(datetime.now().strftime("%Y-%m-%d")),
            commodity="Brent (CO1)",
            tenors=["Jan27", "Feb27", "Mar27", "Q127"],
            bands=["-5", "-10"],
            rfq_t="16:40:21",
            bbg_benchmarks={},
        )
        approved_cps = {}
else:
    current_session = SessionConfig(
        session_id=session_manager.next_session_id(datetime.now().strftime("%Y-%m-%d")),
        date=datetime.now().strftime("%Y-%m-%d"),
        exercise_sequence=session_manager.next_exercise_sequence(datetime.now().strftime("%Y-%m-%d")),
        commodity="Brent (CO1)",
        tenors=["Jan27", "Feb27", "Mar27", "Q127"],
        bands=["-5", "-10"],
        rfq_t="16:40:21",
        bbg_benchmarks={},
    )
    approved_cps = {}

def hydrate_unsaved_panel():
    if current_session.counterparty_snapshot is None:
        with session_manager.repository._connection() as db:
            current_session.counterparty_snapshot = directory(db, current_session.date, active_only=True)


hydrate_unsaved_panel()


@contextmanager
def department_workspace():
    """Bridge the local controller under its existing lock, one browser at a time.

    The persisted RFQs are shared; active selection and parse drafts are private.
    No state is swapped outside state_lock, and restoration also runs on failure.
    """
    global current_session, approved_cps, parse_drafts, bbg_previews
    department = current_department_session()
    if department is None:
        yield
        return
    previous = current_session, approved_cps, parse_drafts, bbg_previews
    selected = False
    try:
        stored = session_manager.load_session(department.selected_rfq) if department.selected_rfq else None
        if not stored or stored.get('deleted'):
            sessions = session_manager.list_sessions()
            stored = session_manager.load_session(sessions[0]['session_id']) if sessions else None
        if stored:
            current_session = SessionConfig.from_dict(deepcopy(stored['session']))
        elif (department.blank_session and not session_manager.repository.contains(
                department.blank_session['session_id'], include_deleted=True)):
            current_session = SessionConfig.from_dict(deepcopy(department.blank_session))
        else:
            now = datetime.now(MYT)
            day = now.date().isoformat()
            current_session = SessionConfig(
                session_id=session_manager.next_session_id(day), date=day,
                exercise_sequence=session_manager.next_exercise_sequence(day),
                commodity='Brent (CO1)', tenors=['Jan27', 'Feb27', 'Mar27', 'Q127'],
                bands=['-5', '-10'], rfq_t=now.isoformat(), bbg_benchmarks={})
            hydrate_unsaved_panel()
        approved_cps = deepcopy(stored.get('approved_cps', {}) if stored else {})
        if department.parse_store is None:
            department.parse_store = ParseDraftStore(_parse_draft_ttl())
        parse_drafts = department.parse_store
        if department.benchmark_store is None:
            department.benchmark_store = ParseDraftStore(900, max_entries=8)
        bbg_previews = department.benchmark_store
        selected = True
        yield
    finally:
        try:
            if selected:
                department.selected_rfq = current_session.session_id
                department.blank_session = (None if stored and current_session.session_id == stored['session']['session_id']
                                            else deepcopy(current_session.to_dict()))
        finally:
            current_session, approved_cps, parse_drafts, bbg_previews = previous


def get_isda_category(cp_name: str) -> str:
    """Backward-compatible public helper backed by canonical business rules."""
    return get_cp_classification(cp_name)


def deployment_version_payload() -> dict[str, object]:
    """Expose the server build and API contract for frontend deployment checks."""
    viewer = is_viewer_mode()
    writer = os.environ.get("RFQ_ONEDRIVE_WRITER_ID", "").strip() or socket.gethostname()
    return {
        "backend_version": DEPLOYMENT_VERSION,
        "api_contract_version": API_CONTRACT_VERSION,
        "runtime_role": "viewer" if viewer else "operator",
        "is_read_only": viewer,
        "writer_id": writer,
        "operator_name": account_name(),
        "features": {
            "workbook_import": workbook_import_enabled(),
            **({'department_preview': True, 'benchmark_fetch': not is_viewer_mode()} if current_department_session() else {}),
        },
    }


def insight_ratings_payload(manager: SessionManager, session_id: str) -> dict | None:
    """Build the provenance-aware Insight API representation for one RFQ."""
    stored = manager.load_session(str(session_id))
    if not stored:
        return None
    ratings = manager.load_insight_scores(str(session_id))
    if stored.get('session', {}).get('structure_schema_version') == 2:
        from rfq_platform.application.flexible_comparison import calculate_flexible_summary
        summary_calculator = calculate_flexible_summary
    else:
        summary_calculator = calculate_session_summary
    summary = summary_calculator(
        stored.get("session", {}),
        stored.get("approved_cps", {}),
        insight_scores=ratings,
    )
    active_cp_codes = [
        row["cp_name"]
        for row in summary.get("cp_summaries", [])
        if row.get("has_activity")
    ]
    rated_active_cp_codes = [
        cp_code for cp_code in active_cp_codes if cp_code in ratings
    ]
    return {
        "session_id": str(session_id),
        "ratings": ratings,
        "rating_count": len(ratings),
        "active_cp_codes": active_cp_codes,
        "rated_active_cp_codes": rated_active_cp_codes,
        "missing_active_cp_codes": [
            cp_code for cp_code in active_cp_codes if cp_code not in ratings
        ],
        "insight_completion": summary.get("insight_completion", {}),
        "ranking_status": summary.get("ranking_status", ""),
        "ranking_policy_version": summary.get("ranking_policy_version", ""),
    }


def request_boundary(method):
    """Keep transport failures out of business logic and user-facing responses."""
    @wraps(method)
    def wrapper(handler, *args, **kwargs):
        handler._response_started = False
        try:
            return method(handler, *args, **kwargs)
        except ConnectionError:
            return
        except Exception as exc:
            return handler._unexpected_error(exc)
    return wrapper


def synchronized(method):
    """Serialize access to the active in-process session state."""
    @wraps(method)
    def wrapper(*args, **kwargs):
        global current_session, approved_cps
        handler = args[0]
        path = urlparse(handler.path).path
        if (current_department_session() and path.startswith('/api/bbg')
                and not department_benchmark_route(method.__name__.removeprefix('do_'), path)):
            return handler._json_response({'error': 'Use Bloomberg API for department requests. Screen capture is local-only.',
                                           'code': 'department_benchmark_unavailable'}, 403)
        # Bloomberg retrieval never mutates the RFQ. Its handlers capture and
        # recheck revision context under the lock, then wait for the SDK outside it.
        if (method.__name__, path) in {
            ('do_GET', '/api/bbg-status'), ('do_POST', '/api/bbg-bop-extract'),
            ('do_POST', '/api/bbg-api-prices'),
        }:
            handler._cached_body = None
            try:
                return method(*args, **kwargs)
            except ImportFailure as exc:
                return handler._json_response({'success': False, 'error': exc.message,
                                               'code': exc.code}, exc.status)
        with state_lock, department_workspace():
            handler=args[0]
            binding=mutation_expected.set(None)
            try:
                handler._cached_body=None
                path=urlparse(handler.path).path
                if method.__name__=='do_POST' and path in REVISION_MUTATIONS:
                    body=handler._read_body(); handler._cached_body=body
                    if getattr(current_session, "_structure_contract", None) is not None and path == '/api/reset-session':
                        return handler._json_response({
                            "error": "This RFQ is in multi-structure planning mode. Downstream operations for exact-strike structures are pending later phases.",
                            "code": "structure_workflow_pending"
                        }, 409)
                    sid=body.get('session_id')
                    if not sid or (path not in ('/api/sessions/delete','/api/insight-ratings','/api/insight-ratings/reset') and sid!=current_session.session_id):
                        raise ImportFailure('RFQ_CONFLICT','The selected RFQ changed. Reload before saving.',409)
                    existing=session_manager.load_session(sid)
                    if body.get('expected_revision_id') != (existing or {}).get('active_revision_id') or type(body.get('expected_row_version')) is not int or body['expected_row_version'] != (existing or {}).get('row_version',0):
                        raise ImportFailure('RFQ_CONFLICT','The RFQ revision changed. Reload before saving.',409)
                    mutation_expected.set(body)
                stored=session_manager.load_session(current_session.session_id)
                if stored:
                    current_session=SessionConfig.from_dict(stored['session']); approved_cps=stored['approved_cps']
                return method(*args, **kwargs)
            except ImportFailure as exc:
                stored=session_manager.load_session(current_session.session_id)
                if stored:
                    current_session=SessionConfig.from_dict(stored['session']); approved_cps=stored['approved_cps']
                return handler._json_response({'error':exc.message,'code':exc.code,'message':exc.message},exc.status)
            finally:
                mutation_expected.reset(binding)
    return wrapper


REVISION_MUTATIONS = {'/api/session','/api/bbg-benchmark','/api/approve','/api/exact-quote-update','/api/reset-session','/api/remove-cp','/api/update-cp-time','/api/sessions/delete','/api/insight-ratings','/api/insight-ratings/reset'}


def format_seconds_to_hms(seconds: int) -> str:
    hrs = seconds // 3600
    mins = (seconds % 3600) // 60
    secs = seconds % 60
    return f"{hrs:02d}:{mins:02d}:{secs:02d}"


def parse_rfq_arrival_time(value: object, session_date: str, blast_time: object = None) -> datetime:
    """Date an explicit RFQ.A clock, including an evening-blast rollover."""
    try:
        exercise_date = datetime.strptime(str(session_date), "%Y-%m-%d").date()
    except (TypeError, ValueError) as exc:
        raise ValueError("Active RFQ date must use YYYY-MM-DD") from exc

    text = str(value or "").strip()
    if re.match(r'^\d{4}-\d{2}-\d{2}[T ]|^\d{2}/\d{2}/\d{4} ', text):
        from rfq_platform.domain.time import normalize_valuation_timestamp
        return datetime.fromisoformat(normalize_valuation_timestamp(text, 'MYT')).replace(tzinfo=None)
    if re.match(r"^\d{1,2}:\d{2}$", text):
        text = f"{text}:00"
    try:
        arrival_time = datetime.strptime(text, "%H:%M:%S").time()
    except ValueError as exc:
        raise ValueError("rfq_a is required: enter HH:MM:SS or a full date/time") from exc
    from rfq_platform.domain.time import infer_response_datetime
    return infer_response_datetime(exercise_date.isoformat(), blast_time, arrival_time.isoformat()).replace(tzinfo=None)


def get_rfq_revision(session: SessionConfig | dict) -> str:
    """Return an opaque revision for the parse-relevant RFQ configuration."""
    data = session.to_dict() if hasattr(session, "to_dict") else dict(session or {})
    if data.get('structure_schema_version') == 2:
        return hashlib.sha256(json.dumps(data, sort_keys=True, separators=(',', ':')).encode()).hexdigest()
    revision_data = {
        "session_id": str(data.get("session_id") or ""),
        "date": str(data.get("date") or ""),
        "commodity": str(data.get("commodity") or ""),
        "tenors": [str(value) for value in (data.get("tenors") or [])],
        "bands": [str(value) for value in (data.get("bands") or [])],
        "tenor_band_pairs": session_tenor_band_pairs(data),
        "rfq_t": str(data.get("rfq_t") or ""),
        "source_workbook": str(data.get("source_workbook") or ""),
        "source_sheet_name": str(data.get("source_sheet_name") or ""),
    }
    canonical = json.dumps(revision_data, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:20]


def validate_approval_binding(
    body: dict,
    draft: dict,
    *,
    current_rfq_id: str,
    current_rfq_revision: str,
) -> None:
    """Reject missing, mismatched, or stale parse/approve context."""
    parse_id = str(body.get("parse_id") or "").strip()
    requested_rfq_id = str(body.get("rfq_id") or body.get("session_id") or "").strip()
    requested_revision = str(body.get("rfq_revision") or "").strip()
    if not parse_id:
        raise ApprovalContextError("parse_id is required; parse the response again")
    if not requested_rfq_id:
        raise ApprovalContextError("rfq_id is required; parse the response again")
    if not requested_revision:
        raise ApprovalContextError("rfq_revision is required; parse the response again")

    expected_parse_id = str(draft.get("parse_id") or "")
    expected_rfq_id = str(draft.get("rfq_id") or "")
    expected_revision = str(draft.get("rfq_revision") or "")
    if parse_id != expected_parse_id:
        raise ApprovalContextError("Parse draft does not match this approval")
    if requested_rfq_id != expected_rfq_id:
        raise ApprovalContextError("Approval belongs to a different RFQ")
    if requested_revision != expected_revision:
        raise ApprovalContextError("Approval uses an outdated RFQ revision")
    if expected_rfq_id != str(current_rfq_id):
        raise ApprovalContextError("The active RFQ changed after parsing")
    if expected_revision != str(current_rfq_revision):
        raise ApprovalContextError("The active RFQ configuration changed after parsing")
    if body.get("session_id") and str(body["session_id"]) != expected_rfq_id:
        raise ApprovalContextError("session_id does not match the parsed RFQ")


def _active_band_widths(active_bands: list[str]) -> dict[str, float]:
    widths: dict[str, float] = {}
    for raw_band in active_bands:
        label = str(raw_band).strip()
        if not label:
            continue
        try:
            numeric = float(label)
        except ValueError as exc:
            raise ApprovalValidationError(
                [f"Active band {label!r} is not a supported numeric protection width"]
            ) from exc
        if not math.isfinite(numeric) or numeric == 0:
            raise ApprovalValidationError(
                [f"Active band {label!r} must be a non-zero numeric protection width"]
            )
        widths[label] = abs(numeric)
        canon_label = f"-{abs(numeric):g}"
        widths[canon_label] = abs(numeric)
    if not widths:
        raise ApprovalValidationError(["The active RFQ has no protection bands"])
    return widths


def validate_tenor_band_pairs(values: object) -> list[dict[str, str]]:
    if not isinstance(values, list):
        raise ApprovalValidationError(["tenor_band_pairs must be an array"])
    pairs = normalize_tenor_band_pairs(values)
    if not pairs:
        raise ApprovalValidationError(["At least one tenor-band pair is required"])
    if len(pairs) != len(values):
        raise ApprovalValidationError(["Tenor-band pairs must be complete and unique"])
    _active_band_widths(list(dict.fromkeys(pair["band"] for pair in pairs)))
    return pairs


def validate_approval_quotes(
    quotes: object,
    active_tenors: list[str],
    active_bands: list[str],
    expected_keys: list[str] | None = None,
) -> tuple[list[dict], list[str]]:
    """Validate and normalize quote rows; return clean rows and missing structure keys."""
    errors: list[str] = []
    if not isinstance(quotes, list) or not quotes:
        raise ApprovalValidationError(["At least one parsed quote is required"])

    tenor_lookup = {str(tenor).strip().lower(): str(tenor).strip() for tenor in active_tenors}
    if not tenor_lookup:
        raise ApprovalValidationError(["The active RFQ has no tenors"])
    band_widths = _active_band_widths(active_bands)
    band_lookup = {label.lower(): label for label in band_widths}
    expected_pair_list = [
        (str(key).partition("|")[0].strip().lower(), str(key).partition("|")[2].strip())
        for key in (expected_keys or [])
        if "|" in str(key)
    ]
    if not expected_pair_list:
        expected_pair_list = [
            (tenor.lower(), band)
            for tenor in tenor_lookup.values()
            for band in band_widths
        ]
    expected_pairs = set(expected_pair_list)

    seen: set[tuple[str, str]] = set()
    cleaned: list[dict] = []
    for index, quote in enumerate(quotes, start=1):
        prefix = f"Quote {index}"
        if not isinstance(quote, dict):
            errors.append(f"{prefix} must be an object")
            continue

        raw_tenor = str(quote.get("tenor") or "").strip()
        tenor = tenor_lookup.get(raw_tenor.lower())
        if tenor is None:
            errors.append(f"{prefix} tenor {raw_tenor!r} is not active for this RFQ")

        raw_band = str(quote.get("band") or "").strip()
        band = band_lookup.get(raw_band.lower())
        if band is None:
            errors.append(f"{prefix} band {raw_band!r} is not active for this RFQ")
        elif tenor is not None and (tenor.lower(), band) not in expected_pairs:
            errors.append(f"{prefix} structure {tenor}|{band} is not selected for this RFQ")

        if tenor is None or band is None:
            continue
        key = (tenor.lower(), band)
        if key in seen:
            errors.append(f"Duplicate quote for {tenor}|{band}")
            continue
        seen.add(key)

        numeric: dict[str, float] = {}
        for field in ("atm_strike", "lower_strike", "premium", "swap_ref"):
            value = quote.get(field)
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                errors.append(f"{prefix} {field} must be a JSON number")
                continue
            parsed = float(value)
            if not math.isfinite(parsed) or parsed <= 0:
                errors.append(f"{prefix} {field} must be finite and greater than zero")
                continue
            numeric[field] = parsed

        if len(numeric) != 4:
            continue
        if numeric["premium"] >= 25:
            errors.append(f"{prefix} premium must be below 25 USD/bbl")
            continue
        implausible_market_fields = [
            field
            for field in ("atm_strike", "lower_strike", "swap_ref")
            if numeric[field] >= 500
        ]
        if implausible_market_fields:
            errors.append(
                f"{prefix} exceeds the supported market-value range in: "
                + ", ".join(implausible_market_fields)
            )
            continue
        actual_width = numeric["atm_strike"] - numeric["lower_strike"]
        expected_width = band_widths[band]
        if abs(actual_width - expected_width) > 1.5:
            errors.append(
                f"{prefix} strike width {actual_width:.4f} does not match "
                f"active band {band} ({expected_width:g})"
            )
            continue

        is_synthetic = quote.get("is_synthetic", False)
        if not isinstance(is_synthetic, bool):
            errors.append(f"{prefix} is_synthetic must be true or false")
            continue
        cleaned.append(
            {
                "tenor": tenor,
                "band": band,
                **numeric,
                "quote_type": str(quote.get("quote_type") or "Indic").strip() or "Indic",
                "is_synthetic": is_synthetic,
                "classification": str(quote.get("classification") or "accepted_direct").strip() or "accepted_direct",
                "strike_source": str(quote.get("strike_source") or "explicit").strip() or "explicit",
                "structure_source": str(quote.get("structure_source") or "parsed").strip() or "parsed",
                "derived_from": [str(item) for item in (quote.get("derived_from") or []) if str(item).strip()],
            }
        )

    if errors:
        raise ApprovalValidationError(errors)

    missing = [
        f"{tenor_lookup.get(tenor, tenor)}|{band}"
        for tenor, band in expected_pair_list
        if (tenor, band) not in seen
    ]
    unexpected = seen - expected_pairs
    if unexpected:
        raise ApprovalValidationError(
            ["Unexpected structures: " + ", ".join(f"{tenor}|{band}" for tenor, band in unexpected)]
        )
    return cleaned, missing


def validate_review_gate(
    quotes: list[dict],
    missing_keys: list[str],
    body: dict,
    immutable_review_reasons: list[str] | None = None,
    *,
    has_edits: bool = False,
) -> dict:
    """Enforce Ready / Review Required / Blocked approval states."""
    if not quotes:
        raise ApprovalValidationError(["Zero-quote parses cannot be approved"])
    has_synthetic = any(bool(quote.get("is_synthetic")) for quote in quotes)
    immutable_reasons = [
        str(reason).strip()
        for reason in (immutable_review_reasons or [])
        if str(reason).strip()
    ]
    if has_edits and not any("edit" in reason.lower() for reason in immutable_reasons):
        immutable_reasons.append("One or more parsed quote values were edited")
    requires_review = bool(missing_keys or has_synthetic or immutable_reasons or has_edits)
    acknowledged = body.get("review_acknowledged") is True
    supplied_reasons = body.get("review_reasons")
    if not isinstance(supplied_reasons, list):
        supplied_reasons = []
    supplied_reasons = [str(reason).strip() for reason in supplied_reasons if str(reason).strip()]
    override_reason = str(body.get("override_reason") or "").strip()
    reasons = immutable_reasons or supplied_reasons
    if override_reason:
        reasons = [*reasons, override_reason]

    if requires_review and not acknowledged:
        if missing_keys:
            why = "incomplete quote coverage"
        elif has_synthetic:
            why = "synthetic/averaged quotes"
        else:
            why = "parser warnings, low confidence, or edited values"
        raise ApprovalValidationError(
            [f"Review acknowledgement is required for {why}"]
        )
    if requires_review and not reasons:
        raise ApprovalValidationError(
            ["A review reason or override reason is required before approval"]
        )
    return {
        "status": "review_required" if requires_review else "ready",
        "review_acknowledged": acknowledged if requires_review else False,
        "review_reasons": reasons,
        "missing_keys": list(missing_keys),
        "contains_synthetic": has_synthetic,
    }


def _audit_decimal(value: object) -> str:
    """Exact decimal text for audit fields. Avoid binary float."""
    return format(Decimal(str(value)), "f")


def merge_approved_quotes(original_quotes: list[dict], edited_quotes: list[dict]) -> tuple[list[dict], int]:
    """Keep parser provenance immutable while accepting validated numeric edits."""
    original_by_key = {
        (str(quote["tenor"]).lower(), str(quote["band"])): quote
        for quote in original_quotes
    }
    edited_by_key = {
        (str(quote["tenor"]).lower(), str(quote["band"])): quote
        for quote in edited_quotes
    }
    if set(original_by_key) != set(edited_by_key):
        raise ApprovalValidationError(
            ["Approved structure keys must exactly match the server-side parse draft"]
        )

    merged: list[dict] = []
    modifications = 0
    audited_fields = ("atm_strike", "lower_strike", "premium", "swap_ref")
    for quote in edited_quotes:
        key = (str(quote["tenor"]).lower(), str(quote["band"]))
        original = original_by_key[key]
        item = dict(quote)
        item["quote_type"] = str(original.get("quote_type") or "Indic")
        item["is_synthetic"] = bool(original.get("is_synthetic", False))
        item["classification"] = str(original.get("classification") or "accepted_direct")
        item["strike_source"] = str(original.get("strike_source") or "explicit")
        item["structure_source"] = str(original.get("structure_source") or "parsed")
        item["derived_from"] = copy.deepcopy(original.get("derived_from") or [])
        item["premium_initial"] = _audit_decimal(original["premium"])
        item["premium_final"] = _audit_decimal(quote["premium"])
        item["parser_source"] = copy.deepcopy(
            original.get("provenance") or original.get("source") or {}
        )
        for field in audited_fields:
            if Decimal(str(original[field])) != Decimal(str(quote[field])):
                modifications += 1
        merged.append(item)
    return merged, modifications


def build_approved_record(
    *,
    cp_name: str,
    arrival: datetime,
    quotes: list[dict],
    draft: dict,
    review: dict,
    modifications: int,
) -> dict:
    """Build the persisted response from authoritative draft metadata."""
    result = draft.get("result") or {}
    return {
        "cp_name": cp_name,
        "rfq_a": arrival.strftime("%H:%M:%S"),
        "received_at": arrival.replace(tzinfo=MYT).isoformat(),
        "quotes": quotes,
        "confidence": float(result.get("confidence") or 0.0),
        "expected_count": int(result.get("expected_count") or len(quotes)),
        "parse_id": str(draft.get("parse_id") or ""),
        "rfq_id": str(draft.get("rfq_id") or ""),
        "rfq_revision": str(draft.get("rfq_revision") or ""),
        "parser_version": str(result.get("parser_version") or "unknown"),
        "selected_strategy": str(result.get("selected_strategy") or ""),
        "provenance": copy.deepcopy(result.get("provenance") or {}),
        "diagnostics": copy.deepcopy(result.get("diagnostics") or {}),
        "raw_text": str(draft.get("raw_text") or ""),
        "original_parse": {
            "parsed_at": str(draft.get("parsed_at") or ""),
            "rfq_a": str(result.get("rfq_a") or ""),
            "quotes": copy.deepcopy(result.get("quotes") or []),
            "coverage": copy.deepcopy(result.get("coverage") or {}),
            "parse_errors": copy.deepcopy(result.get("parse_errors") or []),
        },
        "review_status": review["status"],
        "review_acknowledged": bool(review["review_acknowledged"]),
        "review_reasons": list(review["review_reasons"]),
        "missing_keys": list(review["missing_keys"]),
        "contains_synthetic": bool(review["contains_synthetic"]),
        "modifications": int(modifications),
        "approved_at": datetime.now().isoformat(),
    }


def generate_executive_narrative(session_dict: dict, approved_dict: dict, cp_summaries: list, best_quotes: dict) -> str:
    """Generates formal GCEM executive commentary matching the 6 & 11 Aug format."""
    cp_summaries = [row for row in cp_summaries if row.get("has_activity", True)]
    if not cp_summaries:
        return "No counterparties have been approved for this session yet."

    date_str = session_dict.get("date", "2026-08-18")
    try:
        dt = datetime.strptime(date_str, "%Y-%m-%d")
        date_formatted = dt.strftime("%d %B %Y")
        day_tag = dt.strftime("%dth %b")
    except Exception:
        date_formatted = date_str
        day_tag = date_str

    total_structures = len(session_tenor_band_pairs(session_dict))
    
    # Leaderboard calculations
    rank1 = cp_summaries[0]
    rank1_cp = rank1["cp_name"]
    rank1_wins = rank1["win_count"]
    rank1_d_best = rank1["avg_delta_best"] or 0.0
    rank1_d_bbg = rank1["avg_delta_bbg"]

    # Responsiveness stats
    latencies = [cp["responsiveness_sec"] for cp in cp_summaries if cp.get("responsiveness_sec") is not None]
    avg_resp_min = round((sum(latencies) / len(latencies)) / 60) if latencies else 20
    
    sorted_by_speed = [cp for cp in cp_summaries if cp.get("responsiveness_sec") is not None]
    sorted_by_speed.sort(key=lambda x: x["responsiveness_sec"])
    fastest = sorted_by_speed[0] if sorted_by_speed else None
    slowest = sorted_by_speed[-1] if sorted_by_speed else None

    # ISDA vs Non-ISDA breakouts
    isda_list = [cp for cp in cp_summaries if cp["isda_category"] == "ISDA"]
    non_isda_list = [cp for cp in cp_summaries if cp["isda_category"] == "Non-ISDA"]
    top_non_isda = non_isda_list[0] if non_isda_list else None

    lines = [
        "Good morning,\n",
        f"Sharing the updated counterparty performance review for the {date_formatted} FY2027 PCHP indicative RFQ.\n",
        "Key Highlights:\n",
        f"**{day_tag} Session**",
        f"• **{rank1_cp}** ranked first, capturing **{rank1_wins} best prices** out of {total_structures} structures requested.",
    ]

    if rank1_d_bbg is not None:
        direction = "below" if rank1_d_bbg <= 0 else "above"
        lines.append(f"• {rank1_cp}'s price averaged **USD{abs(rank1_d_bbg):.2f}/bbl {direction} BBG benchmark** and **USD{rank1_d_best:.2f}/bbl above the best quote** across requested tenors.")

    slow_cps = [cp["cp_name"] for cp in cp_summaries if cp.get("responsiveness_sec", 0) > 1200]
    lines.append(f"• **Responsiveness:** On average, counterparties took **~{avg_resp_min} minutes** to respond.")
    if fastest:
        lines.append(f"  - **Fastest:** {fastest['cp_name']} responded in ~{round(fastest['responsiveness_sec']/60)} minutes ({fastest['responsiveness_str']}).")
    if slow_cps:
        lines.append(f"  - **Over 20 min:** {', '.join(slow_cps)} with {slowest['cp_name'] if slowest else 'JPM'} taking ~{round(slowest['responsiveness_sec']/60) if slowest else 45} minutes.")

    if top_non_isda:
        lines.append("\n**Non-ISDA Counterparties:**")
        lines.append(f"• **{top_non_isda['cp_name']}** ranked first among Non-ISDA counterparties with {top_non_isda['win_count']} best quotes, averaging USD{top_non_isda['avg_delta_best'] or 0.0:.2f}/bbl above the best quote.")
        non_isda_names = [c['cp_name'] for c in non_isda_list]
        lines.append(f"• Non-ISDA coverage: {', '.join(non_isda_names)}.")

    lines.append("\nThank you.")
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Request Handler
# ---------------------------------------------------------------------------
class DashboardHandler(SimpleHTTPRequestHandler):
    """Serves static files from /web and handles API routes."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=str(WEB_DIR), **kwargs)

    def translate_path(self, path: str) -> str:
        """Secure path translation enforcing boundary strictly within WEB_DIR."""
        translated = super().translate_path(path)
        try:
            resolved = Path(translated).resolve()
            if not resolved.is_relative_to(WEB_DIR.resolve()):
                return str(WEB_DIR / "404_not_found")
            return str(resolved)
        except (ValueError, RuntimeError):
            return str(WEB_DIR / "404_not_found")

    def send_head(self):
        """Revalidate shared code by content, including edits within one second."""
        path = urlparse(self.path).path.lower()
        if path.endswith(('.js', '.css')):
            asset = Path(self.translate_path(self.path))
            if asset.is_file():
                try:
                    content = asset.read_bytes()
                except OSError:
                    return super().send_head()
                etag = '"' + hashlib.sha256(content).hexdigest() + '"'
                tags = self.headers.get('If-None-Match', '').split(',')
                unchanged = any(tag.strip().removeprefix('W/') == etag for tag in tags)
                self.send_response(304 if unchanged else 200)
                self.send_header('ETag', etag)
                if not unchanged:
                    self.send_header('Content-Type', self.guess_type(str(asset)))
                    self.send_header('Content-Length', str(len(content)))
                self.end_headers()
                return None if unchanged else io.BytesIO(content)
        return super().send_head()

    def end_headers(self):
        """Prevent mixed frontend releases after a local server restart."""
        path = urlparse(self.path).path.lower()
        if not path.startswith('/api/') and path.endswith(('.js', '.css')):
            self.send_header('Cache-Control', 'private, no-cache, must-revalidate')
        elif path == '/' or path.startswith('/api/') or path.endswith('.html'):
            self.send_header("Cache-Control", "no-store, no-cache, must-revalidate, max-age=0")
            self.send_header("Pragma", "no-cache")
            self.send_header("Expires", "0")
        # Baseline hardening; CSP is deliberately omitted until inline styles are removed.
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "no-referrer")
        self._response_started = True
        super().end_headers()

    def _unexpected_error(self, error):
        reference = secrets.token_hex(4)
        frames = ' -> '.join(f'{Path(frame.filename).name}:{frame.lineno}'
                             for frame in traceback.extract_tb(error.__traceback__))
        # Keep diagnostics local; do not log quote values or exception arguments.
        logging.getLogger('rfq.http').error('RFQ error %s: %s at %s', reference, type(error).__name__, frames)
        if getattr(self, '_response_started', False):
            self.close_connection = True
            return
        if not urlparse(self.path).path.startswith('/api/'):
            return self.send_error(500)
        return self._json_response({'request_id': reference}, 500)

    def send_error(self, code, message=None, explain=None):
        notices = {
            400: ('Check the request', 'The request could not be read. Return to RFQ and try again.'),
            403: ('Access unavailable', 'You do not have access to this page. Return to the dashboard.'),
            404: ('Page not found', 'This page is unavailable. Return to the dashboard.'),
            500: ('Request not completed', 'Check saved changes before retrying. Contact support if this continues.'),
        }
        title, notice = notices.get(code, ('Request not completed', 'Return to the dashboard and try again.'))
        if urlparse(self.path).path.startswith('/api/'):
            return self._json_response({'error': notice, 'code': 'not_found' if code == 404 else 'request_failed'}, code)
        try:
            template = (WEB_DIR / 'error.html').read_text(encoding='utf-8')
        except OSError:
            return super().send_error(code, title, notice)
        content = template.replace('{{status}}', str(int(code))).replace('{{title}}', title).replace('{{message}}', notice).encode('utf-8')
        self.send_response(code)
        self.send_header('Content-Type', 'text/html; charset=utf-8')
        self.send_header('Content-Length', str(len(content)))
        self.send_header('Cache-Control', 'no-store')
        self.end_headers()
        if self.command != 'HEAD':
            self.wfile.write(content)



    # Suppress noisy console logging
    def log_message(self, format, *args):
        try:
            if args and "/api/" in str(args[0]):
                sys.stderr.write(f"  API  {args[0]}\n")
                sys.stderr.flush()
        except Exception as exc:  # logging must never break a response
            logging.getLogger('rfq.http').debug('Access log write failed: %s', type(exc).__name__)

    # ------------------------------------------------------------------ #
    # Routing
    # ------------------------------------------------------------------ #

    @request_boundary
    @synchronized
    def do_GET(self):
        path = urlparse(self.path).path

        if path.startswith('/api/manual-import/'):
            return self._handle_manual_staging(path, 'GET')
        if path in ('/manual-import', '/manual-import/'):
            self.path = '/manual_import.html'
            return super().do_GET()

        if not workbook_import_enabled() and path in {"/import", "/import/", "/import.html"}:
            self.send_response(303)
            self.send_header("Location", "/?tab=parser")
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            return

        if not workbook_import_enabled() and is_workbook_import_api(path):
            return self._json_response({
                "error": "Historical workbook import is disabled for the current Front Office workflow.",
                "code": "workbook_import_disabled",
            }, status=403)

        if re.fullmatch(r'/api/reports/[a-f0-9]{32}',path):
            with session_manager.repository._connection() as db:
                row=db.execute('SELECT * FROM report_manifests WHERE report_id=?',(path.rsplit('/',1)[-1],)).fetchone()
                return self._json_response(dict(row) if row else {'error':'Report not found'},200 if row else 404)

        if path in ("/api/import-batches", "/api/workbook-sources") or path.startswith("/api/import-previews/") or path.startswith('/api/import-batches/'):
            return self._handle_workbook_staging(path, "GET")

        m_revs = re.fullmatch(r'/api/sessions/([^/]+)/revisions', path)
        if m_revs:
            sid = m_revs.group(1)
            rev_data = session_manager.repository.list_revisions(sid)
            return self._json_response(rev_data if rev_data else {"error": "Session not found"}, 200 if rev_data else 404)

        m_rev = re.fullmatch(r'/api/sessions/([^/]+)/revisions/([^/]+)', path)
        if m_rev:
            sid, rid = m_rev.group(1), m_rev.group(2)
            rev_item = session_manager.repository.get_revision(sid, rid)
            return self._json_response(rev_item if rev_item else {"error": "Revision not found"}, 200 if rev_item else 404)

        if path == "/":
            self.path = "/index.html"
            return super().do_GET()

        if path == "/api/supported-cps":
            return self._json_response({
                "cps": session_cps(current_session.to_dict(), approved_cps),
            })

        if path == '/api/counterparties':
            with session_manager.repository._connection() as db:
                changes = [dict(r) for r in db.execute('SELECT * FROM counterparty_changes ORDER BY id DESC')]
                latest = {}
                for change in changes:
                    latest.setdefault(change['code'], change)
                return self._json_response({'counterparties': list(directory(db).values()),
                    'latest': latest, 'history': changes, 'today': directory_today(), 'read_only': is_viewer_mode()})

        if path == "/api/version":
            return self._handle_version()

        if path == "/api/sessions":
            return self._handle_list_sessions()

        if path == "/api/session":
            return self._handle_get_session()

        if path == "/api/summary":
            return self._handle_get_summary()

        if path == "/api/dashboard":
            from rfq_platform.application.analysis_scope import excluded_from_query, project_payload, scope_metadata, historical_session_selection
            from rfq_platform.application.report_period import history_period
            query = parse_qs(urlparse(self.path).query, keep_blank_values=True)
            report_period = None
            if len(query.get('scope', ['daily'])) != 1:
                return self._json_response({'error': 'Supply one scope parameter'}, status=400)
            if query.get('scope', ['daily']) == ['history']:
                try:
                    report_period = history_period(query, (current_session.date or datetime.now(MYT).date().isoformat())[:7])
                    query['from'], query['to'] = [report_period['date_from']], [report_period['date_to']]
                except ValueError as exc:
                    return self._json_response({'error': str(exc)}, status=400)
            excluded = excluded_from_query(query)
            original = session_manager.load_session(current_session.session_id) or {
                'session': current_session.to_dict(), 'approved_cps': approved_cps}
            payload = project_payload(original, excluded)

            def respond_scoped(result, originals=None):
                result['analysis_scope'] = scope_metadata(originals if originals is not None else [original], excluded)
                if report_period is not None:
                    result['report_period'] = report_period
                return self._json_response(result)

            is_schema_v2 = (
                getattr(current_session, "_structure_contract", None) is not None
                or getattr(current_session, "structure_schema_version", None) == 2
                or (hasattr(current_session, "to_dict") and current_session.to_dict().get("structure_schema_version") == 2)
            )
            if not is_schema_v2:
                stored_probe = session_manager.load_session(current_session.session_id)
                if stored_probe and (stored_probe.get("session", {}).get("structure_schema_version") == 2):
                    is_schema_v2 = True

            if is_schema_v2:
                from rfq_platform.application.flexible_comparison import flexible_dashboard_metrics
                sess = payload['session']
                cps = payload['approved_cps']
                sessions_range = None
                raw_scope = query.get('scope', ['daily'])
                scope_val = raw_scope[0] if isinstance(raw_scope, list) and raw_scope else str(raw_scope or 'daily')
                if scope_val == 'history':
                    raw_from = query.get('from', [''])[0] if isinstance(query.get('from'), list) else str(query.get('from') or '')
                    raw_to = query.get('to', [''])[0] if isinstance(query.get('to'), list) else str(query.get('to') or '')
                    try:
                        start = datetime.strptime(raw_from, '%Y-%m-%d').date()
                        end = datetime.strptime(raw_to, '%Y-%m-%d').date()
                        if start > end:
                            raise ValueError('Start date must precede end date')
                        sessions_range = session_manager.repository.list_range(start.isoformat(), end.isoformat())
                        sessions_range, available, excluded_other = historical_session_selection(sessions_range, query, flexible=True)
                    except ValueError as exc:
                        return self._json_response({'error': str(exc)}, status=400)
                try:
                    result = flexible_dashboard_metrics(sess, cps, query, sessions_dict=sessions_range)
                    if scope_val == 'history':
                        result['report_period'] = report_period
                        result['available_sessions'] = available
                        result['selected_session_ids'] = list(sessions_range)
                        result.setdefault('history_scope', {})['excluded_other_type_sessions'] = excluded_other
                except ValueError as exc:
                    return self._json_response({'error': str(exc)}, status=400)
                return self._json_response(result) if scope_val == 'history' else respond_scoped(result)
            if query.get('reconcile_source', [''])[0]:
                return self._json_response({'error': 'Workbook reconciliation requires historical Flexible scope'}, status=400)
            from dashboard_metrics import comparison, history, history_combined, package_summary
            tenor = query.get('tenor', [''])[0]
            band = query.get('band', ['-5'])[0]
            if query.get('scope', ['daily'])[0] == 'package':
                tenor_scope = query.get('tenor_scope', ['monthly'])[0]
                bands = query.get('bands', [band])[0].split(',')
                if tenor_scope not in {'monthly', 'quarterly', 'all'}:
                    return self._json_response({'error': 'tenor_scope must be monthly, quarterly, or all'}, status=400)
                return respond_scoped(package_summary(payload, tenor_scope, bands))
            if query.get('scope', ['daily'])[0] == 'history':
                try:
                    start = datetime.strptime(query.get('from', [''])[0], '%Y-%m-%d').date()
                    end = datetime.strptime(query.get('to', [''])[0], '%Y-%m-%d').date()
                    if start > end:
                        raise ValueError('Start date must precede end date')
                    sessions = session_manager.repository.list_range(start.isoformat(), end.isoformat())
                    sessions, available, excluded_type_count = historical_session_selection(sessions, query, flexible=False)
                    originals = list(sessions.values())
                    sessions = {sid: project_payload(p, excluded) for sid, p in sessions.items()}
                    result = history_combined(sessions, tenor, band) if tenor in {'monthly', 'quarterly'} else history(sessions, tenor, band)
                    result['history_scope'] = dict(rfq_type='standard_atm', excluded_other_type_sessions=excluded_type_count)
                    result['available_sessions'] = available
                    result['selected_session_ids'] = list(sessions)
                    return respond_scoped(result, originals)
                except ValueError as exc:
                    return self._json_response({'error': str(exc)}, status=400)
            return respond_scoped(comparison(payload, tenor, band))

        if path == "/api/monthly-summary":
            return self._handle_get_monthly_summary()

        if path == "/api/insight-ratings":
            return self._handle_get_insight_ratings()

        if path == "/api/generate-commentary":
            return self._handle_generate_commentary()

        if path == "/api/export-excel":
            return self._handle_export_excel()

        if path == "/api/export-monthly-excel":
            return self._handle_export_monthly_excel()

        if path == "/api/export-cumulative-excel":
            return self._handle_export_cumulative_excel()

        if path == "/api/bbg-status":
            return self._json_response({"error": "Desktop API workflow has been retired. Use manual benchmark entry or screen automation.", "code": "desktop_api_retired"}, 410)

        if path == '/api/bbg-capture':
            self._check_capture_request()
            runner = get_local_capture_runner()
            return self._json_response({'capture': runner.snapshot(), 'readiness': runner.readiness()})

        if path.startswith("/api/"):
            return self._json_response({"error": f"Endpoint not found: {path}", "code": "not_found"}, status=404)

        return super().do_GET()

    @request_boundary
    @synchronized
    def do_POST(self):
        path = urlparse(self.path).path

        try:
            cl = int(self.headers.get("Content-Length", 0) or 0)
        except (ValueError, TypeError):
            cl = 0
        body_limit = MAX_BODY_BYTES
        if path == '/api/manual-import/sources':
            from workbook_import.models import Limits
            body_limit = Limits.from_environment().upload_bytes + 64 * 1024
        if cl > body_limit:
            return self._json_response({
                "error": f"Payload size exceeds limit ({body_limit} bytes)",
                "code": "payload_too_large",
            }, status=413)

        if not workbook_import_enabled() and is_workbook_import_api(path):
            return self._json_response({
                "error": "Historical workbook import is disabled for the current Front Office workflow.",
                "code": "workbook_import_disabled",
            }, status=403)

        if is_viewer_mode() and is_mutating_api(path):
            return self._json_response({
                "error": "This RFQ platform instance is running in Read-Only Viewer Mode.",
                "code": "read_only_viewer",
                "message": "To create sessions, parse quotes, or approve RFQs, launch as Operator.",
            }, status=403)

        if path.startswith('/api/manual-import/'):
            return self._handle_manual_staging(path, 'POST')

        if path in ("/api/workbook-sources", "/api/workbook-sources/register-current", "/api/import-previews", '/api/import-batches') or re.fullmatch(r"/api/import-previews/[a-f0-9\-]+/decisions", path) or re.fullmatch(r'/api/import-batches/[a-f0-9\-]+/export',path) or re.fullmatch(r'/api/import-batches/[a-f0-9\-]+/rollback-preview',path) or re.fullmatch(r'/api/import-batches/[a-f0-9\-]+/rollback',path):
            return self._handle_workbook_staging(path, "POST")

        if path == '/api/counterparties':
            try:
                code = save_change(session_manager.repository, self._read_body(), account_name())
                return self._json_response({'status': 'saved', 'code': code})
            except ImportFailure:
                raise
            except ValueError as exc:
                return self._json_response({'error': str(exc)}, 400)

        if path == "/api/sessions/load":
            return self._handle_load_session()

        if path == "/api/sessions/new":
            return self._handle_new_session()

        if path == "/api/sessions/delete":
            return self._handle_delete_session()

        if path == "/api/session":
            return self._handle_update_session()

        if path == "/api/rfq-structures/preview":
            return self._handle_structure_preview()

        if path == "/api/bbg-benchmark":
            return self._handle_save_bbg_benchmark()

        if path == '/api/bbg-api-prices':
            return self._handle_bbg_api_prices()

        if path == "/api/bbg-bop-extract":
            # Consume the POST body before closing the retired route. On Windows,
            # unread input can reset the socket before the client receives 410.
            self._read_body()
            return self._json_response({"error": "Desktop API and pasted BOP extraction have been retired. Use manual benchmark entry or screen automation.", "code": "desktop_api_retired"}, 410)

        if path in {'/api/bbg-capture/start', '/api/bbg-capture/stop', '/api/bbg-capture/preview'}:
            return self._handle_local_capture(path)

        if path == "/api/parse":
            return self._handle_parse()

        if path == "/api/approve":
            return self._handle_approve()

        if path == "/api/exact-quote-update":
            return self._handle_exact_quote_update()

        if path == "/api/reset-session":
            return self._handle_reset_session()

        if path == "/api/remove-cp":
            return self._handle_remove_cp()

        if path == "/api/update-cp-time":
            return self._handle_update_cp_time()

        if path == "/api/cp-disposition":
            return self._handle_cp_disposition()

        if path == "/api/export-excel":
            return self._handle_export_excel()

        if path == "/api/export-monthly-excel":
            return self._handle_export_monthly_excel()

        if path == "/api/export-cumulative-excel":
            return self._handle_export_cumulative_excel()

        if path == "/api/sync-master-excel":
            return self._handle_sync_master_excel()

        if path == "/api/ingest-master-excel":
            return self._handle_ingest_master_excel()

        if path == "/api/generate-commentary":
            return self._handle_generate_commentary()

        if path == "/api/insight-ratings":
            return self._handle_save_insight_ratings()

        if path == "/api/insight-ratings/reset":
            return self._handle_reset_insight_ratings()

        if path == "/api/export":
            return self._handle_export()

        if path.startswith("/api/"):
            return self._json_response({"error": f"Endpoint not found: {path}", "code": "not_found"}, status=404)

        self.send_error(404)

    # ------------------------------------------------------------------ #
    # API Handlers
    # ------------------------------------------------------------------ #

    def _handle_manual_staging(self, path, method):
        """Front Office manual logs do not enable legacy workbook recovery."""
        if is_viewer_mode():
            return self._json_response({'code': 'read_only_viewer', 'message': 'Open as Operator to import manual records.'}, 403)
        suffix = path.removeprefix('/api/manual-import/')
        if not re.fullmatch(r'(?:sources|previews(?:/[a-f0-9]{32}(?:/decisions)?)?|batches(?:/[a-f0-9]{32}(?:/rollback-preview|/rollback)?)?)', suffix):
            return self._json_response({'code': 'not_found', 'message': 'Manual import endpoint not found.'}, 404)
        owner, _, remainder = suffix.partition('/')
        mapped = '/api/' + {'sources': 'workbook-sources', 'previews': 'import-previews', 'batches': 'import-batches'}[owner]
        if remainder:
            mapped += '/' + remainder
        return self._handle_workbook_staging(mapped, method, manual_only=True)

    def _handle_workbook_staging(self, path, method, manual_only=False):
        from workbook_import.operator_excel import FRONT_OFFICE_MODES
        request_id = secrets.token_hex(8)
        try:
            origin = self.headers.get("Origin")
            if origin and origin not in (f"http://{self.headers.get('Host')}", f"https://{self.headers.get('Host')}", ALLOWED_ORIGIN):
                raise ImportFailure("ORIGIN_REJECTED", "Use the workbook upload page on this server.", 403)
            service = get_workbook_import_service()
            if manual_only:
                # A manual endpoint cannot inspect, commit or reverse a legacy
                # recovery preview/batch merely by guessing its identifier.
                preview_match = re.match(r'/api/import-previews/([a-f0-9]{32})', path)
                batch_match = re.match(r'/api/import-batches/([a-f0-9]{32})', path)
                with service.store.connection() as db:
                    row = (db.execute('SELECT payload_json FROM import_previews WHERE preview_id=?', (preview_match[1],)).fetchone()
                           if preview_match else db.execute('SELECT result_json FROM import_batches WHERE batch_id=?', (batch_match[1],)).fetchone()
                           if batch_match else None)
                if (preview_match or batch_match) and (not row or json.loads(row[0]).get('mode') not in FRONT_OFFICE_MODES):
                    raise ImportFailure('NOT_FOUND', 'Manual import review not found.', 404)
            if method == "GET":
                if path == "/api/import-batches":
                    from workbook_import.rollback import list_batches
                    if manual_only:
                        raise ImportFailure('NOT_FOUND', 'Choose a saved manual import preview.', 404)
                    return self._json_response(list_batches(service))
                if path.endswith('/rollback-preview') and path.startswith('/api/import-batches/'):
                    from workbook_import.rollback import preview_rollback
                    return self._json_response(preview_rollback(service, path.split('/')[3]))
                if path.startswith('/api/import-batches/'):
                    from workbook_import.rollback import get_batch_detail
                    return self._json_response(get_batch_detail(service,path.rsplit('/',1)[-1]))
                if path == "/api/workbook-sources":
                    if manual_only:
                        return self._json_response({'max_upload_bytes': service.store.limits.upload_bytes})
                    return self._json_response({"sources": service.store.list_sources(), "max_upload_bytes": service.store.limits.upload_bytes})
                preview_id = path.removeprefix("/api/import-previews/")
                if not re.fullmatch(r"[a-f0-9]{32}", preview_id):
                    raise ImportFailure("PREVIEW_NOT_FOUND", "The preview was not found.", 404)
                return self._json_response(service.get_preview(preview_id))
            if path == "/api/workbook-sources":
                stream, filename = upload_part(self, service.store.limits.upload_bytes)
                result = service.upload(stream, filename)
                if manual_only:
                    result['sheet_names'] = service.manual_worksheets(result['source_id'])
                return self._json_response(result, 200 if result["duplicate"] else 201)
            body = json_body(self, 4 * 1024 * 1024) if manual_only else json_body(self)
            if manual_only and path == '/api/import-batches':
                if not isinstance(body.get('preview_id'), str) or not re.fullmatch(r'[a-f0-9]{32}', body['preview_id']):
                    raise ImportFailure('INVALID_REQUEST', 'Choose a valid saved manual preview.', 400)
                with service.store.connection() as db:
                    row = db.execute('SELECT payload_json FROM import_previews WHERE preview_id=?', (body.get('preview_id'),)).fetchone()
                if not row or json.loads(row[0]).get('mode') not in FRONT_OFFICE_MODES:
                    raise ImportFailure('NOT_FOUND', 'Manual import review not found.', 404)
            if path.endswith('/rollback-preview') and path.startswith('/api/import-batches/'):
                from workbook_import.rollback import preview_rollback
                return self._json_response(preview_rollback(service, path.split('/')[3]))
            if path.endswith('/rollback') and path.startswith('/api/import-batches/'):
                from workbook_import.rollback import execute_rollback
                return self._json_response(execute_rollback(service, path.split('/')[3], body.get('rollback_token'), body.get('reason'), self.headers.get('Idempotency-Key')))
            if path.endswith('/export') and path.startswith('/api/import-batches/'):
                from workbook_import.commit import export_batch
                return self._json_response(export_batch(service,path.split('/')[3]))
            if path == '/api/import-batches':
                from workbook_import.commit import commit_preview
                result=commit_preview(service,body.get('preview_id'),body.get('expected_version'),self.headers.get('Idempotency-Key'))
                return self._json_response(result,200 if result['replayed'] else 201)
            if path.endswith("/decisions"):
                return self._json_response(service.save_decisions(path.split("/")[3], body))
            if path.endswith("/register-current"):
                if body:
                    raise ImportFailure("INVALID_REQUEST", "Current-workbook registration does not accept a client path.", 400)
                result = service.register_current(find_ingest_workbook())
                return self._json_response(result, 200 if result["duplicate"] else 201)
            source_id = body.get("source_id")
            if not isinstance(source_id, str) or not re.fullmatch(r"[a-f0-9]{32}", source_id):
                raise ImportFailure("INVALID_REQUEST", "A valid source_id is required.", 400)
            adapter = body.get("adapter_id")
            if adapter is not None and not isinstance(adapter, str):
                raise ImportFailure("INVALID_REQUEST", "adapter_id must be text.", 400)
            if manual_only:
                from workbook_import.operator_excel import ADAPTER_VERSION as OPERATOR_ADAPTER
                sheet_name = body.get('sheet_name')
                if sheet_name is not None and (not isinstance(sheet_name, str) or len(sheet_name) > 31):
                    raise ImportFailure('INVALID_SHEET_SELECTION', 'Enter an exact worksheet name of at most 31 characters.', 400)
                return self._json_response(service.create_preview(source_id, OPERATOR_ADAPTER, sheet_name=sheet_name or None), 201)
            return self._json_response(service.create_preview(source_id, adapter), 201)
        except ImportFailure as exc:
            self.close_connection = True
            return self._json_response({"error": exc.message, "code": exc.code, "message": exc.message,
                                        "findings": [], "request_id": request_id}, exc.status)
        except Exception:
            if not manual_only:
                import traceback
                traceback.print_exc()
            return self._json_response({"code": "STAGING_FAILED", "message": "Workbook staging failed. No RFQ data was imported.",
                                        "findings": [], "request_id": request_id}, 500)

    def _handle_version(self):
        """GET /api/version - report the loaded backend deployment version."""
        return self._json_response(deployment_version_payload())

    def _handle_list_sessions(self):
        """GET /api/sessions — return all saved sessions and the currently active session ID."""
        return self._json_response({
            "sessions": session_manager.list_sessions(),
            "active_session_id": current_session.session_id,
        })

    def _handle_load_session(self):
        """POST /api/sessions/load — switch active session to a saved session ID."""
        global current_session, approved_cps
        body = self._read_body()
        session_id = body.get("session_id", "")
        if not session_id:
            return self._json_response({"error": "session_id required"}, status=400)

        data = session_manager.load_session(session_id)
        if not data:
            return self._json_response({"error": f"Session {session_id} not found"}, status=404)

        current_session = SessionConfig.from_dict(data.get("session", {}))
        approved_cps = data.get("approved_cps", {})
        parse_drafts.clear()

        return self._json_response({
            "status": "loaded",
            "session": current_session.to_dict(),
            "approved_count": len(approved_cps),
            "approved_cps": list(approved_cps.values()),
        })

    def _handle_structure_preview(self):
        """POST /api/rfq-structures/preview — validate & preview multi-structure configuration."""
        body = self._read_body()
        date_str = str(body.get("date") or current_session.date)
        session_id = str(body.get("session_id") or current_session.session_id)
        is_creating = body.get("creating") is True or not session_manager.repository.contains(session_id)
        if is_creating:
            try:
                sequence = session_manager.next_exercise_sequence(date_str)
                session_id = session_manager.build_session_id(date_str, sequence)
            except Exception:
                sequence = 1
                session_id = session_manager.build_session_id(date_str, sequence)
            previous = None
        else:
            previous = session_manager.load_session(session_id)
            sequence = previous.get("session", {}).get("exercise_sequence", 1) if previous else 1

        try:
            preview = preview_configuration(body, session_id, sequence, previous=previous)
            return self._json_response(preview)
        except (ValueError, StructureWorkflowPending) as exc:
            return self._json_response({"error": str(exc), "code": "invalid_configuration"}, status=400)

    def _handle_new_structure_session(self, body):
        """Create a new multi-structure planning RFQ session."""
        global current_session, approved_cps
        date_str = body.get("date") or datetime.now().strftime("%Y-%m-%d")
        try:
            datetime.strptime(str(date_str), "%Y-%m-%d")
        except ValueError:
            return self._json_response({"error": "date must use YYYY-MM-DD"}, status=400)

        exercise_sequence = session_manager.next_exercise_sequence(date_str)
        sess_id = session_manager.build_session_id(date_str, exercise_sequence)
        try:
            preview = preview_configuration(body, sess_id, exercise_sequence, previous=None)
            if "preview_hash" not in body:
                body = dict(body)
                body["preview_hash"] = preview["preview_hash"]
            session_dict, approved_cps_init, reason = apply_configuration(preview, body, previous=None)
            session_manager.save_session(
                session_dict,
                approved_cps_init,
                inherit_insights=True,
                event_type=reason or "session_created",
            )
            loaded = session_manager.load_session(sess_id)
            current_session = SessionConfig.from_dict(loaded["session"])
            approved_cps = loaded.get("approved_cps", {})
            parse_drafts.clear()
            insight = insight_ratings_payload(session_manager, sess_id)
            return self._json_response({
                "status": "created",
                "session": current_session.to_dict(),
                "approved_count": 0,
                "approved_cps": [],
                "insight": insight,
                "workflow_status": "planning",
            })
        except (ValueError, StructureWorkflowPending) as exc:
            return self._json_response({"error": str(exc)}, status=400)

    def _handle_new_session(self):
        """POST /api/sessions/new — create the next RFQ sequence for a date."""
        global current_session, approved_cps
        body = self._read_body()
        if body.get("structure_schema_version") == 2:
            return self._handle_new_structure_session(body)

        date_str = body.get("date") or datetime.now().strftime("%Y-%m-%d")
        try:
            datetime.strptime(str(date_str), "%Y-%m-%d")
        except ValueError:
            return self._json_response({"error": "date must use YYYY-MM-DD"}, status=400)

        commodity = body.get("commodity") or "Brent (CO1)"
        try:
            pairs = validate_tenor_band_pairs(body.get("tenor_band_pairs"))
        except ApprovalValidationError as exc:
            return self._json_response({"error": str(exc)}, status=400)
        tenors = list(dict.fromkeys(pair["tenor"] for pair in pairs))
        bands = list(dict.fromkeys(pair["band"] for pair in pairs))
        rfq_t = body.get("rfq_t") or ""
        if not isinstance(tenors, list) or not tenors or not isinstance(bands, list) or not bands:
            return self._json_response(
                {"error": "tenors and bands must be non-empty arrays"}, status=400
            )
        from rfq_platform.domain.time import normalize_request_time
        try:
            rfq_t = normalize_request_time(rfq_t, date_str)
        except ValueError as exc:
            return self._json_response({"error": str(exc)}, status=400)

        exercise_sequence = session_manager.next_exercise_sequence(date_str)
        sess_id = session_manager.build_session_id(date_str, exercise_sequence)
        current_session = SessionConfig(
            session_id=sess_id,
            date=date_str,
            exercise_sequence=exercise_sequence,
            commodity=commodity,
            tenors=tenors,
            bands=bands,
            tenor_band_pairs=pairs,
            rfq_t=rfq_t,
            bbg_benchmarks={},
        )
        approved_cps = {}
        session_manager.save_session(
            current_session.to_dict(),
            approved_cps,
            inherit_insights=True,
        )
        current_session = SessionConfig.from_dict(session_manager.load_session(sess_id)['session'])
        parse_drafts.clear()

        insight = insight_ratings_payload(session_manager, sess_id)

        return self._json_response({
            "status": "created",
            "session": current_session.to_dict(),
            "approved_count": 0,
            "approved_cps": [],
            "insight": insight,
        })

    def _handle_delete_session(self):
        """POST /api/sessions/delete — delete a saved session."""
        global current_session, approved_cps
        body = self._read_body()
        session_id = body.get("session_id", "")
        if not session_id:
            return self._json_response({"error": "session_id required"}, status=400)

        session_manager.delete_session(session_id)
        parse_drafts.clear()

        # If deleted active session, switch to first available session or create fresh
        if current_session.session_id == session_id:
            available = session_manager.list_sessions()
            if available:
                new_active = session_manager.load_session(available[0]["session_id"])
                if new_active:
                    current_session = SessionConfig.from_dict(new_active.get("session", {}))
                    approved_cps = new_active.get("approved_cps", {})
            else:
                current_session = SessionConfig(
                    session_id=session_manager.next_session_id(datetime.now().strftime("%Y-%m-%d")),
                    date=datetime.now().strftime("%Y-%m-%d"),
                    exercise_sequence=session_manager.next_exercise_sequence(datetime.now().strftime("%Y-%m-%d")),
                    commodity="Brent (CO1)",
                    tenors=["Jan27", "Feb27", "Mar27", "Q127"],
                    bands=["-5", "-10"],
                    rfq_t="16:40:21",
                    bbg_benchmarks={},
                )
                approved_cps = {}

        hydrate_unsaved_panel()

        return self._json_response({
            "status": "deleted",
            "session_id": session_id,
            "active_session": current_session.to_dict(),
            "approved_cps": list(approved_cps.values()),
            "approved_count": len(approved_cps),
        })

    def _handle_get_session(self):
        """GET /api/session — return current session configuration & approved CPs."""
        return self._json_response({
            "session": current_session.to_dict(),
            "approved_cps": list(approved_cps.values()),
            "approved_count": len(approved_cps),
        })

    def _handle_update_structure_session(self, body):
        """Update an existing multi-structure planning RFQ session."""
        global current_session, approved_cps
        previous = session_manager.load_session(current_session.session_id)
        if not previous:
            return self._json_response({"error": "Session not found"}, status=404)
        try:
            preview = preview_configuration(body, current_session.session_id, current_session.exercise_sequence, previous=previous)
            session_dict, approved_cps_upd, reason = apply_configuration(preview, body, previous=previous)
            session_manager.save_session(
                session_dict,
                approved_cps_upd,
                event_type=reason or "session_updated",
            )
            loaded = session_manager.load_session(current_session.session_id)
            current_session = SessionConfig.from_dict(loaded["session"])
            approved_cps = loaded.get("approved_cps", {})
            parse_drafts.clear()
            sync_res = self._auto_sync_master()
            return self._json_response({
                "status": "updated",
                "session": current_session.to_dict(),
                "excel_sync": sync_res,
                "workflow_status": "planning",
            })
        except (ValueError, StructureWorkflowPending) as exc:
            return self._json_response({"error": str(exc)}, status=400)

    def _handle_update_session(self):
        """POST /api/session — update active tenors, bands, date, session type."""
        global current_session
        body = self._read_body()
        if body.get("structure_schema_version") == 2 or getattr(current_session, "_structure_contract", None) is not None:
            return self._handle_update_structure_session(body)

        requested_date = str(body.get("date", current_session.date))
        if requested_date != current_session.date:
            return self._json_response(
                {
                    "error": (
                        "RFQ date is immutable after creation. "
                        "Create a new RFQ for another date."
                    )
                },
                status=409,
            )
        if "commodity" in body:
            current_session.commodity = str(body["commodity"])
        if "rfq_t" in body:
            from rfq_platform.domain.time import normalize_request_time
            try:
                current_session.rfq_t = normalize_request_time(body["rfq_t"], current_session.date)
            except ValueError as exc:
                return self._json_response({"error": str(exc)}, status=400)
        if "tenors" in body and isinstance(body["tenors"], list):
            # Clean and normalize tenors
            clean_tenors = []
            for t in body["tenors"]:
                t_str = str(t).strip()
                if t_str and t_str not in clean_tenors:
                    clean_tenors.append(t_str)
            if clean_tenors:
                current_session.tenors = clean_tenors
        if "bands" in body and isinstance(body["bands"], list):
            current_session.bands = [str(b).strip() for b in body["bands"] if str(b).strip()]
        if "tenor_band_pairs" in body:
            try:
                pairs = validate_tenor_band_pairs(body["tenor_band_pairs"])
            except ApprovalValidationError as exc:
                return self._json_response({"error": str(exc)}, status=400)
            current_session.tenor_band_pairs = pairs
            current_session.tenors = list(dict.fromkeys(pair["tenor"] for pair in pairs))
            current_session.bands = list(dict.fromkeys(pair["band"] for pair in pairs))

        session_manager.save_session(current_session.to_dict(), approved_cps)
        parse_drafts.clear()
        sync_res = self._auto_sync_master()

        return self._json_response({
            "status": "updated",
            "session": current_session.to_dict(),
            "excel_sync": sync_res,
        })

    def _auto_sync_master(self) -> dict:
        """Synchronize the complete active month to preserve cumulative parity."""
        try:
            if getattr(current_session, "_structure_contract", None) is not None:
                return {
                    'success': True,
                    'status': 'not_enabled_for_exact_structures',
                    'locked': False,
                    'message': 'Multi-structure planning RFQs export on-demand via Export Master Excel.'
                }
            writer = RFQExcelWriter()
            month_str = current_session.date[:7]
            monthly_sessions = session_manager.get_monthly_sessions(month_str)
            if current_session.session_id not in monthly_sessions:
                return {'success': False, 'locked': False, 'message': 'Save or import the RFQ before syncing its workbook.'}
            insight_scores = session_manager.get_month_insight_scores(monthly_sessions)
            res = writer.sync_month_to_master(
                month_str,
                monthly_sessions,
                insight_scores=insight_scores,
            )
            return res
        except Exception as e:
            return {"success": False, "locked": False, "message": str(e)}

    def _handle_sync_master_excel(self):
        """POST /api/sync-master-excel — force immediate sync to master Excel workbook."""
        sync_res = self._auto_sync_master()
        return self._json_response(sync_res)

    def _handle_ingest_master_excel(self):
        """Stage the managed workbook for an explicitly enabled recovery review."""
        service=get_workbook_import_service()
        source=service.register_current(find_ingest_workbook())
        preview=service.create_preview(source['source_id'])
        return self._json_response({'status':'review_required','preview_id':preview['preview_id'],'review_url':'/import.html?preview='+preview['preview_id'],'processed_count':0})

    def _handle_save_bbg_benchmark(self):
        """POST /api/bbg-benchmark — save Bloomberg benchmark readings."""
        if getattr(current_session, "_structure_contract", None) is not None:
            return self._handle_save_exact_benchmarks()
        body = self._read_body()
        if body.get('action') == 'delete' or body.get('delete_structure_id') or body.get('delete_pair'):
            del_key = body.get('delete_pair') or body.get('delete_structure_id') or body.get('structure_id')
            if not del_key:
                raise ImportFailure('INVALID_REQUEST', 'delete_pair or delete_structure_id is required', 400)
            context, session = self._bbg_context(body)
            benchmarks = dict(current_session.bbg_benchmarks or {})
            benchmarks.pop(del_key, None)
            current_session.bbg_benchmarks = benchmarks
            session_manager.save_session(current_session.to_dict(), approved_cps, event_type='bbg_benchmark_deleted', expected=body)
            persisted = session_manager.load_session(current_session.session_id)
            current_session.bbg_benchmarks = persisted['session']['bbg_benchmarks']
            sync_res = self._auto_sync_master()
            return self._json_response({
                "status": "deleted",
                "deleted_structure_id": del_key,
                "benchmark_count": len(current_session.bbg_benchmarks),
                "benchmarks": current_session.bbg_benchmarks,
                "excel_sync": sync_res,
            })
        preview = None
        preview_id = body.get("preview_id")
        if preview_id:
            draft = bbg_previews.get(preview_id)
            if not draft:
                raise ImportFailure('BBG_PREVIEW_EXPIRED', 'The Bloomberg preview expired. Fetch and review again.', 409)
            context = self._bbg_context(body)[0]
            if draft['context'] != context:
                raise ImportFailure('RFQ_CONFLICT', 'The RFQ changed after the Bloomberg preview. Fetch and review again.', 409)
            if draft.get('source') == 'BOP_ID_LIST':
                raise ImportFailure('RETIRED_BBG_FLOW', 'BOP identifier previews are retired. Use screen automation or manual benchmark entry.', 410)
            preview_rows = draft.get('benchmarks') or {}
            if (
                draft.get('complete') is not True
                or not preview_rows
                or any(row.get('validation_status') != 'ready' for row in preview_rows.values())
            ):
                raise ImportFailure('BBG_PREVIEW_INCOMPLETE', 'The benchmark preview is incomplete or unverified. Resolve its diagnostics and capture again.', 422)
            preview = draft['benchmarks']
        try:
            benchmarks = reviewed_benchmarks(
                body.get("benchmarks", {}),
                [f"{pair['tenor']}|{pair['band']}" for pair in current_session.tenor_band_pairs],
                current_session.bbg_benchmarks, preview,
                rfq_date=current_session.date,
                blast_time=current_session.rfq_t,
            )
        except ValueError as exc:
            return self._json_response({'error': str(exc), 'code': 'INVALID_BENCHMARK'}, 422)
        current_session.bbg_benchmarks = benchmarks
        session_manager.save_session(current_session.to_dict(), approved_cps)
        # Return the same canonical values/timestamps that a subsequent reload
        # reads, so saving again cannot relabel an unchanged source clock as an edit.
        persisted = session_manager.load_session(current_session.session_id)
        benchmarks = persisted['session']['bbg_benchmarks']
        current_session.bbg_benchmarks = benchmarks
        if preview_id:
            bbg_previews.discard(preview_id)
        sync_res = self._auto_sync_master()

        return self._json_response({
            "status": "saved",
            "benchmark_count": len(benchmarks),
            "benchmarks": benchmarks,
            "excel_sync": sync_res,
        })

    def _handle_save_exact_benchmarks(self):
        global current_session, approved_cps
        body = self._read_body()
        context, session = self._bbg_context(body)
        stored = session_manager.load_session(context['session_id'])

        if body.get('action') == 'delete' or body.get('delete_structure_id'):
            del_id = body.get('delete_structure_id') or body.get('structure_id')
            if not del_id:
                raise ImportFailure('INVALID_REQUEST', 'delete_structure_id is required', 400)
            updated = copy.deepcopy(stored['session'])
            existing_benchmarks = updated.get('benchmarks', [])
            updated['benchmarks'] = [b for b in existing_benchmarks if b.get('structure_id') != del_id]
            session_manager.save_session(updated, stored['approved_cps'],
                event_type='exact_benchmark_deleted', expected=body)
            loaded = session_manager.load_session(context['session_id'])
            current_session = SessionConfig.from_dict(loaded['session'])
            approved_cps = loaded['approved_cps']
            return self._json_response(dict(
                status='deleted',
                structure_schema_version=2,
                deleted_structure_id=del_id,
                benchmarks=loaded['session']['benchmarks'],
                benchmark_count=len(loaded['session']['benchmarks']),
                excel_sync={'status': 'not_enabled_for_exact_structures'},
            ))

        preview = None
        if body.get('preview_id'):
            preview = bbg_previews.get(body['preview_id'])
            if not preview or preview.get('context') != context:
                raise ImportFailure('BBG_PREVIEW_EXPIRED', 'Preview expired or belongs to another revision. Capture again.', 409)
        try:
            updated = copy.deepcopy(stored['session'])
            updated['benchmarks'] = reviewed_exact_benchmarks(updated, body, preview,
                reviewer=account_name(), reviewed_at=datetime.now(MYT).isoformat())
        except (ValueError, TypeError, KeyError) as exc:
            raise ImportFailure('INVALID_BENCHMARK', str(exc), 422) from exc
        session_manager.save_session(updated, stored['approved_cps'],
            event_type='exact_benchmarks_reviewed', expected=body)
        loaded = session_manager.load_session(context['session_id'])
        current_session = SessionConfig.from_dict(loaded['session'])
        approved_cps = loaded['approved_cps']
        if body.get('preview_id'):
            bbg_previews.discard(body['preview_id'])
        return self._json_response(dict(status='saved', structure_schema_version=2,
            benchmarks=loaded['session']['benchmarks'], benchmark_count=len(loaded['session']['benchmarks']),
            excel_sync={'status': 'not_enabled_for_exact_structures'}))

    def _handle_bbg_status(self):
        """GET /api/bbg-status — check Bloomberg blpapi connection status."""
        result = get_benchmark_workflow().check_connection()
        return self._json_response(result, 503 if result.get("busy") else 200)

    def _handle_bbg_api_prices(self):
        """Plan or fetch an exact saved-leg batch without changing RFQ storage."""
        body = json_body(self)
        if not isinstance(body, dict):
            return self._json_response({'error': 'A JSON object is required.'}, 400)
        with state_lock, department_workspace():
            context, session = self._bbg_context(body)
            snapshot = session.to_dict()
        mapping, client, config_errors = bop_api_resources()
        if body.get('action') == 'plan':
            try:
                plan = prepare_bop_request(snapshot, mapping)
            except (ValueError, TypeError, KeyError) as exc:
                return self._json_response({'error': str(exc), 'code': 'BOP_MAPPING_NOT_READY'}, 422)
            plan['errors'].extend(config_errors)
            plan['available'] = client.available
            if not client.available:
                plan['errors'].append('Bloomberg API is unavailable on the host.' if current_department_session()
                                      else 'Bloomberg Python SDK is unavailable on this laptop.')
            plan['ready'] = bool(plan['ready'] and not plan['errors'])
            with state_lock, department_workspace():
                self._bbg_context(context)
            return self._json_response({**plan, 'context': context})
        if body.get('action') not in (None, 'fetch'):
            return self._json_response({'error': 'Select plan or fetch.', 'code': 'INVALID_REQUEST'}, 400)
        if config_errors or not client.available:
            message = ('Bloomberg is unavailable on the host. Check Terminal and API setup.' if current_department_session()
                       else '; '.join(config_errors) or 'Bloomberg Python SDK is unavailable on this laptop.')
            return self._json_response({'error': message, 'code': 'BOP_API_UNAVAILABLE'}, 503)
        if not bbg_request_slot.acquire(blocking=False):
            return self._json_response({'error': 'A Bloomberg request is already running. Retry shortly.', 'code': 'BBG_BUSY'}, 503)
        try:
            try:
                result = fetch_bop_benchmarks(snapshot, mapping, client, body.get('structure_ids'))
            except BenchmarkRequestError as exc:
                return self._json_response({'error': str(exc), 'code': exc.code}, exc.status)
            except Exception as exc:
                frames = ' -> '.join(f'{Path(frame.filename).name}:{frame.lineno}'
                                     for frame in traceback.extract_tb(exc.__traceback__))
                logging.getLogger('rfq.bloomberg').error('Bloomberg retrieval failed (%s) at %s', type(exc).__name__, frames)
                return self._json_response({'error': 'Bloomberg retrieval failed. Try again. No values were applied.', 'code': 'BOP_API_FAILED'}, 502)
        finally:
            bbg_request_slot.release()
        with state_lock, department_workspace():
            self._bbg_context(context)
            if not result['complete']:
                return self._json_response({**result, 'error': bop_failure_message(result['errors']), 'code': 'BOP_API_INCOMPLETE'}, 422)
            return self._json_response(get_benchmark_workflow().bind_preview({**result, 'context': context}, context))

    def _bbg_context(self, body):
        """Caller holds state_lock; never let late market data attach to a new RFQ."""
        sid = body.get('session_id')
        if not sid or sid != current_session.session_id:
            raise ImportFailure('RFQ_CONFLICT', 'The selected RFQ changed. Reload before fetching or saving.', 409)
        stored = session_manager.load_session(sid)
        if stored and stored.get('deleted'):
            raise ImportFailure('RFQ_CONFLICT', 'The selected RFQ is deleted. Reload before fetching.', 409)
        context = {'session_id': sid, 'expected_revision_id': (stored or {}).get('active_revision_id'),
                   'expected_row_version': (stored or {}).get('row_version', 0)}
        if type(body.get('expected_row_version')) is not int or any(body.get(k) != v for k, v in context.items()):
            raise ImportFailure('RFQ_CONFLICT', 'The RFQ revision changed. Reload and fetch again.', 409)
        session = SessionConfig.from_dict(stored['session']) if stored else current_session
        return context, session

    def _handle_bbg_bop_extract(self):
        """Fetch or parse into a bounded, revision-bound preview; never save here."""
        body = json_body(self)
        if not isinstance(body, dict):
            return self._json_response({'success': False, 'error': 'A JSON object is required.'}, 400)
        mode = body.get('mode')
        raw_input = str(body.get("raw_input") or body.get("bop_input") or "").strip()
        bop_map = body.get("bop_map") or {}
        with state_lock:
            context, session = self._bbg_context(body)
            tenors, bands = list(session.tenors), list(session.bands)
            expected_keys = [f"{p['tenor']}|{p['band']}" for p in session.tenor_band_pairs]
        try:
            res = get_benchmark_workflow().fetch(
                mode=mode,
                raw_input=raw_input,
                bop_map=bop_map,
                active_tenors=tenors,
                active_bands=bands,
                expected_keys=expected_keys,
                rfq_date=session.date,
            )
        except BenchmarkRequestError as exc:
            return self._json_response(
                {'success': False, 'error': str(exc), 'code': exc.code}, exc.status
            )
        with state_lock:
            self._bbg_context(context)
            res = get_benchmark_workflow().bind_preview(res, context)
        return self._json_response(res)

    def _create_bbg_job(self, session, context, body):
        try:
            if getattr(session, '_structure_contract', None) is not None:
                return create_exact_job(session.to_dict(), context, body.get('structure_ids'))
            return create_screen_automation_job(session_id=context['session_id'], rfq_date=session.date,
                expected_revision_id=context['expected_revision_id'], expected_row_version=context['expected_row_version'],
                tenor_band_pairs=session.tenor_band_pairs)
        except (ValueError, TypeError, KeyError) as exc:
            raise ImportFailure('INVALID_BBG_JOB', str(exc), 422) from exc

    def _check_capture_request(self):
        """Desktop control is loopback-only, same-origin and explicitly requested."""
        expected_host = f'{self.server.server_address[0]}:{self.server.server_port}'
        allowed_hosts = {expected_host, f'localhost:{self.server.server_port}', f'127.0.0.1:{self.server.server_port}'}
        host = self.headers.get('Host', '')
        origin = self.headers.get('Origin')
        if (self.client_address[0] not in {'127.0.0.1', '::1'} or host not in allowed_hosts
                or self.headers.get('X-RFQ-Capture') != '1'
                or self.headers.get('Sec-Fetch-Site') == 'cross-site'
                or (origin and origin not in {f'http://{host}', f'https://{host}'})):
            raise ImportFailure('CAPTURE_LOCAL_ONLY', 'Open the platform on this Bloomberg laptop to control capture.', 403)
        if is_viewer_mode():
            raise ImportFailure('read_only_viewer', 'Capture is available in Operator mode only.', 403)

    def _handle_local_capture(self, path):
        self._check_capture_request()
        body = json_body(self)
        runner = get_local_capture_runner()
        try:
            if path.endswith('/stop'):
                return self._json_response(runner.stop(body.get('run_id')))
            context, session = self._bbg_context(body)
            if path.endswith('/start'):
                if body.get('desktop_confirmed') is not True:
                    raise ValueError('Confirm Bloomberg is ready and the desktop will not be used during capture.')
                job = self._create_bbg_job(session, context, body)
                job = json.loads(json.dumps(job, default=str))
                token = bbg_screen_jobs.put({'job': copy.deepcopy(job)})
                job['job_token'] = token
                return self._json_response(runner.start(job), 202)
            result = runner.completed_result(body.get('run_id'))
            stored = bbg_screen_jobs.get(result.get('job_token'))
            if not stored:
                raise ValueError('Capture job expired. Run a fresh capture.')
            expected = copy.deepcopy(stored['job'])
            expected['job_token'] = result['job_token']
            self._bbg_context(result['revision_tokens'])
            validated = validate_screen_automation_result(expected, result)
            preview = screen_result_to_benchmark_result(validated)
            return self._json_response(get_benchmark_workflow().bind_preview(preview, context))
        except CaptureBusy as exc:
            raise ImportFailure('CAPTURE_BUSY', str(exc), 409) from exc
        except ImportFailure:
            raise
        except (ValueError, RuntimeError) as exc:
            raise ImportFailure('CAPTURE_NOT_READY', str(exc), 422) from exc

    def _handle_parse(self):
        """POST /api/parse — parse raw CP text with dynamic expected count."""
        if getattr(current_session, "_structure_contract", None) is not None:
            return self._handle_flexible_parse()
        body = self._read_body()
        raw_cp   = body.get("cp_name", "")
        cp_name  = factory.normalize_cp_name(raw_cp)
        if cp_name not in session_directory(current_session.to_dict()):
            return self._json_response({'error': 'Counterparty is not in this RFQ panel. Create a new RFQ after updating the directory.'}, 400)
        raw_text = str(body.get("raw_text") or "")
        rfq_a_str = body.get("rfq_a")

        if not cp_name or not raw_text.strip():
            return self._json_response(
                {"error": "cp_name and raw_text are required"}, status=400
            )

        try:
            rfq_a = parse_rfq_arrival_time(rfq_a_str, current_session.date, current_session.rfq_t)
        except ValueError as exc:
            return self._json_response({"error": str(exc)}, status=400)

        parse_context = ParseContext(
            active_tenors=list(current_session.tenors),
            active_bands=list(current_session.bands),
            band_widths={str(band): abs(float(band)) for band in current_session.bands},
            rfq_date=current_session.date,
            commodity=current_session.commodity,
            expected_keys=[
                f"{pair['tenor']}|{pair['band']}"
                for pair in current_session.tenor_band_pairs
            ],
        )
        expected = parse_context.expected_count
        result = factory.parse(
            cp_name,
            raw_text,
            rfq_a,
            expected=expected,
            context=parse_context,
        )
        result_payload = result.to_dict()
        rfq_id = str(current_session.session_id)
        rfq_revision = get_rfq_revision(current_session)
        parsed_at = datetime.now().isoformat()
        parse_id = parse_drafts.put(
            {
                "rfq_id": rfq_id,
                "rfq_revision": rfq_revision,
                "cp_name": cp_name,
                "rfq_a": rfq_a.isoformat(),
                "raw_text": raw_text,
                "parsed_at": parsed_at,
                "result": result_payload,
            }
        )
        result_payload.update(
            {
                "parse_id": parse_id,
                "rfq_id": rfq_id,
                "session_id": rfq_id,
                "rfq_revision": rfq_revision,
                "raw_text": raw_text,
                "parsed_at": parsed_at,
                "draft_expires_in_seconds": parse_drafts.ttl_seconds,
            }
        )
        return self._json_response(result_payload)

    def _handle_approve(self):
        """POST /api/approve — save approved quotes for the canonical CP and auto-sync master Excel."""
        if getattr(current_session, "_structure_contract", None) is not None:
            return self._handle_flexible_approve()
        body = self._read_body()
        raw_cp = body.get("cp_name", "")
        cp_name = factory.normalize_cp_name(raw_cp)
        if not cp_name:
            return self._json_response({"error": "Missing cp_name"}, status=400)
        if cp_name not in session_cps(current_session.to_dict(), approved_cps):
            return self._json_response({'error': 'Counterparty is not in this RFQ panel'}, 400)

        parse_id = str(body.get("parse_id") or "").strip()
        if not parse_id:
            return self._json_response(
                {"error": "parse_id is required; parse the response again"}, status=400
            )
        draft = parse_drafts.get(parse_id)
        if draft is None:
            return self._json_response(
                {
                    "error": "Parse draft expired or was not found",
                    "action": "Parse the counterparty response again before approval",
                },
                status=409,
            )
        try:
            validate_approval_binding(
                body,
                draft,
                current_rfq_id=current_session.session_id,
                current_rfq_revision=get_rfq_revision(current_session),
            )
        except ApprovalContextError as exc:
            return self._json_response(
                {"error": str(exc), "action": "Parse the response again in the active RFQ"},
                status=409,
            )
        if cp_name != str(draft.get("cp_name") or ""):
            return self._json_response(
                {"error": "Counterparty does not match the server-side parse draft"}, status=409
            )
        try:
            arrival = parse_rfq_arrival_time(body.get("rfq_a"), current_session.date, current_session.rfq_t)
        except ValueError as exc:
            return self._json_response({"error": str(exc)}, status=400)

        result = draft.get("result") or {}
        try:
            original_clean, original_missing = validate_approval_quotes(
                result.get("quotes"), current_session.tenors, current_session.bands,
                [f"{pair['tenor']}|{pair['band']}" for pair in current_session.tenor_band_pairs],
            )
            edited_clean, edited_missing = validate_approval_quotes(
                body.get("quotes"), current_session.tenors, current_session.bands,
                [f"{pair['tenor']}|{pair['band']}" for pair in current_session.tenor_band_pairs],
            )
            if set(original_missing) != set(edited_missing):
                raise ApprovalValidationError(
                    ["Approval cannot add or remove structures from the server-side parse draft"]
                )
            merged_quotes, modifications = merge_approved_quotes(
                result.get("quotes") or original_clean, edited_clean
            )

            immutable_review_reasons = [
                str(reason).strip()
                for reason in (result.get("review_reasons") or [])
                if str(reason).strip()
            ]
            for warning in result.get("parse_errors") or []:
                warning = str(warning).strip()
                if warning and warning not in immutable_review_reasons:
                    immutable_review_reasons.append(warning)
            diagnostics = result.get("diagnostics") or {}
            conflict_count = int(diagnostics.get("conflict_count") or 0)
            candidate_conflicts = diagnostics.get("candidate_conflicts") or []
            candidate_disagreements = diagnostics.get("candidate_disagreements") or []
            if conflict_count or candidate_conflicts or candidate_disagreements:
                conflict_total = max(
                    conflict_count,
                    len(candidate_conflicts),
                    len(candidate_disagreements),
                )
                immutable_review_reasons.append(
                    f"Parser produced {conflict_total} conflicting quote interpretation(s)"
                )
            confidence = float(result.get("confidence") or 0.0)
            if confidence < 0.85:
                immutable_review_reasons.append(
                    f"Parser confidence {confidence:.0%} is below the 85% approval threshold"
                )
            if original_missing:
                immutable_review_reasons.append(
                    "Missing active structures: " + ", ".join(original_missing)
                )
            if any(quote.get("is_synthetic") for quote in merged_quotes):
                immutable_review_reasons.append("Result contains synthetic/averaged quotes")
            if any(
                str(quote.get("strike_source") or "explicit") != "explicit"
                for quote in merged_quotes
            ):
                immutable_review_reasons.append(
                    "Result contains quote rows with derived strike values"
                )
            review = validate_review_gate(
                merged_quotes,
                original_missing,
                body,
                immutable_review_reasons,
                has_edits=modifications > 0,
            )
        except ApprovalValidationError as exc:
            return self._json_response(
                {"error": "Approval validation failed", "details": exc.errors}, status=422
            )

        approved_record = build_approved_record(
            cp_name=cp_name,
            arrival=arrival,
            quotes=merged_quotes,
            draft=draft,
            review=review,
            modifications=modifications,
        )

        # Remove any legacy aliases or case duplicates (e.g. "CIMB" when saving "CIMB/I")
        legacy_keys = [k for k in list(approved_cps.keys()) if factory.normalize_cp_name(k) == cp_name]
        for k in legacy_keys:
            del approved_cps[k]

        approved_cps[cp_name] = approved_record
        session_manager.save_session(
            current_session.to_dict(), approved_cps, event_type="cp_response_approved"
        )
        parse_drafts.discard(parse_id)
        sync_res = self._auto_sync_master()

        return self._json_response({
            "status": "approved",
            "cp_name": cp_name,
            "approved_count": len(approved_cps),
            "review_status": review["status"],
            "modifications": modifications,
            "excel_sync": sync_res,
        })

    def _handle_flexible_parse(self):
        body = self._read_body()
        session = current_session.to_dict()
        stored = session_manager.load_session(current_session.session_id)
        if (not stored or body.get('session_id') != current_session.session_id
                or body.get('expected_revision_id') != stored['active_revision_id']
                or type(body.get('expected_row_version')) is not int
                or body['expected_row_version'] != stored['row_version']):
            return self._json_response({'error': 'RFQ changed. Reload before parsing.', 'code': 'RFQ_CONFLICT'}, 409)
        cp = factory.normalize_cp_name(body.get('cp_name', ''))
        if cp not in session_directory(session):
            return self._json_response({'error': 'Counterparty is not in this RFQ panel'}, 400)
        try:
            arrival = parse_rfq_arrival_time(body.get('rfq_a'), current_session.date, current_session.rfq_t).replace(tzinfo=MYT)
            entry_mode = body.get('entry_mode', 'parsed')
            if entry_mode not in ('parsed', 'manual'):
                raise ValueError('Unsupported quote entry mode')
            raw_text = body.get('source_note', '') if entry_mode == 'manual' else body.get('raw_text')
            if entry_mode == 'manual':
                if not isinstance(raw_text, str) or len(raw_text) > 5000:
                    raise ValueError('Manual source note must be text of at most 5,000 characters')
                result = manual_quote_draft(session)
            else:
                result = extract_quotes(raw_text, session)
        except ValueError as exc:
            return self._json_response({'error': str(exc)}, 422)
        parsed_at = datetime.now(MYT).isoformat()
        revision = get_rfq_revision(current_session)
        draft = dict(rfq_id=current_session.session_id, rfq_revision=revision,
                     base_revision_id=stored['active_revision_id'], base_row_version=stored['row_version'],
                     cp_name=cp, raw_text=raw_text, entry_mode=entry_mode, parsed_at=parsed_at,
                     rfq_a=arrival.strftime('%H:%M:%S'), received_at=arrival.isoformat(), result=result)
        parse_id = parse_drafts.put(draft)
        return self._json_response(dict(result, structure_schema_version=2, cp_name=cp,
            parse_id=parse_id, rfq_id=current_session.session_id, rfq_revision=revision,
            raw_text=raw_text, entry_mode=entry_mode, rfq_a=draft['rfq_a'], received_at=draft['received_at'], parsed_at=parsed_at,
            draft_expires_in_seconds=parse_drafts.ttl_seconds))

    def _handle_flexible_approve(self):
        global approved_cps, current_session
        body = self._read_body()
        draft = parse_drafts.get(body.get('parse_id'))
        if not draft or 'base_revision_id' not in draft:
            return self._json_response({'error': 'Parse draft expired. Parse the response again.'}, 409)
        stored = session_manager.load_session(current_session.session_id)
        try:
            validate_approval_binding(body, draft, current_rfq_id=current_session.session_id,
                                      current_rfq_revision=get_rfq_revision(current_session))
            if (stored['active_revision_id'] != draft['base_revision_id']
                    or stored['row_version'] != draft['base_row_version']):
                raise ApprovalContextError('RFQ revision changed since parsing. Parse again.')
            if factory.normalize_cp_name(body.get('cp_name', '')) != draft['cp_name']:
                raise ApprovalContextError('Counterparty does not match the parse draft')
        except ApprovalContextError as exc:
            return self._json_response({'error': str(exc), 'code': 'RFQ_CONFLICT'}, 409)
        cp = draft['cp_name']
        if cp not in session_directory(stored['session']):
            return self._json_response({'error': 'Counterparty is not in this RFQ panel'}, 400)
        try:
            record = approve_quotes(draft, body, stored['session'], stored['approved_cps'].get(cp),
                                    reviewer=account_name(), reviewed_at=datetime.now(MYT).isoformat())
        except (ValueError, TypeError) as exc:
            return self._json_response({'error': str(exc), 'code': 'quote_review_invalid'}, 422)
        # Persist a new revision before changing process state; no Excel/BBG side effects.
        responses = copy.deepcopy(stored['approved_cps'])
        responses[cp] = record
        session_manager.save_session(stored['session'], responses,
                                     event_type='exact_cp_quotes_approved', expected=body)
        loaded = session_manager.load_session(current_session.session_id)
        current_session = SessionConfig.from_dict(loaded['session'])
        approved_cps = loaded['approved_cps']
        parse_drafts.discard(body['parse_id'])
        return self._json_response(dict(status='approved', cp_name=cp, response=approved_cps[cp],
            approved_count=len(approved_cps), excel_sync={'status': 'not_enabled_for_exact_structures'}))

    def _handle_exact_quote_update(self):
        """Re-approve edited saved prices; retain source evidence and revision history."""
        global approved_cps
        body = self._read_body()
        stored = session_manager.load_session(current_session.session_id)
        if not stored or stored['session'].get('structure_schema_version') != 2:
            return self._json_response({'error': 'Exact-structure RFQ required'}, 400)
        cp = factory.normalize_cp_name(body.get('cp_name', ''))
        if cp not in stored['approved_cps']:
            return self._json_response({'error': 'Counterparty has no saved quotes in this RFQ'}, 404)
        try:
            record = revise_saved_quotes(stored['approved_cps'][cp], stored['session'], body.get('edits'),
                reviewer=account_name(), reviewed_at=datetime.now(MYT).isoformat())
        except (ValueError, TypeError) as exc:
            return self._json_response({'error': str(exc)}, 422)
        responses = copy.deepcopy(stored['approved_cps'])
        responses[cp] = record
        session_manager.save_session(stored['session'], responses,
            event_type='exact_cp_quotes_corrected', expected=body)
        approved_cps = session_manager.load_session(current_session.session_id)['approved_cps']
        return self._json_response({'status': 'approved', 'cp_name': cp, 'response': approved_cps[cp],
            'approved_count': len(approved_cps), 'excel_sync': {'status': 'not_enabled_for_exact_structures'}})

    def _handle_reset_session(self):
        """POST /api/reset-session — clear approved CPs for a fresh session."""
        approved_cps.clear()
        current_session.bbg_benchmarks.clear()
        parse_drafts.clear()
        session_manager.save_session(current_session.to_dict(), approved_cps)

        return self._json_response({
            "status": "reset",
            "approved_count": 0,
        })

    def _handle_remove_cp(self):
        """POST /api/remove-cp — remove a specific approved counterparty from session and auto-sync."""
        global approved_cps
        body = self._read_body()
        raw_cp = body.get("cp_name", "")
        cp_name = factory.normalize_cp_name(raw_cp)

        if getattr(current_session, '_structure_contract', None) is not None:
            stored = session_manager.load_session(current_session.session_id)
            responses = copy.deepcopy(stored['approved_cps'])
            target = next((key for key in responses if key.upper() == str(raw_cp).upper()), None)
            if not target:
                return self._json_response({'error': 'Counterparty is not approved in this RFQ'}, 404)
            del responses[target]
            session_manager.save_session(stored['session'], responses,
                event_type='exact_cp_quotes_removed', expected=body)
            approved_cps = session_manager.load_session(current_session.session_id)['approved_cps']
            return self._json_response({'status': 'removed', 'cp_name': target,
                'approved_count': len(approved_cps), 'excel_sync': {'status': 'not_enabled_for_exact_structures'}})

        to_remove = [k for k in list(approved_cps.keys()) if factory.normalize_cp_name(k) == cp_name or k.upper().strip() == raw_cp.upper().strip()]
        if to_remove:
            remaining = {k: v for k, v in approved_cps.items() if k not in to_remove}
            session_manager.save_session(current_session.to_dict(), remaining)
            for k in to_remove:
                del approved_cps[k]
            sync_res = self._auto_sync_master()
        else:
            sync_res = {"success": True, "message": "No change"}

        return self._json_response({
            "status": "removed",
            "cp_name": cp_name,
            "approved_count": len(approved_cps),
            "excel_sync": sync_res,
        })

    def _handle_update_cp_time(self):
        """POST /api/update-cp-time — directly update arrival timestamp (rfq_a) for an approved CP."""
        global approved_cps
        body = self._read_body()
        raw_cp = str(body.get("cp_name", "")).strip()
        cp_name = factory.normalize_cp_name(raw_cp)
        raw_time = str(body.get("rfq_a", "")).strip()

        target_key = next((k for k in approved_cps if factory.normalize_cp_name(k) == cp_name or k.upper().strip() == raw_cp.upper().strip()), None)
        if not target_key:
            return self._json_response({"error": f"Counterparty '{raw_cp}' is not approved in this RFQ"}, status=404)

        try:
            arrival = parse_rfq_arrival_time(raw_time, current_session.date, current_session.rfq_t)
            formatted_time = arrival.strftime("%H:%M:%S")
        except ValueError as exc:
            return self._json_response({"error": str(exc)}, status=400)

        if getattr(current_session, '_structure_contract', None) is not None:
            stored = session_manager.load_session(current_session.session_id)
            responses = copy.deepcopy(stored['approved_cps'])
            responses[target_key]['rfq_a'] = formatted_time
            responses[target_key]['received_at'] = arrival.replace(tzinfo=MYT).isoformat()
            session_manager.save_session(stored['session'], responses,
                event_type='exact_cp_arrival_updated', expected=body)
            approved_cps = session_manager.load_session(current_session.session_id)['approved_cps']
            return self._json_response({'status': 'updated', 'cp_name': target_key,
                'rfq_a': formatted_time, 'excel_sync': {'status': 'not_enabled_for_exact_structures'}})

        approved_cps[target_key]["rfq_a"] = formatted_time
        approved_cps[target_key]["received_at"] = arrival.replace(tzinfo=MYT).isoformat()
        session_manager.save_session(current_session.to_dict(), approved_cps)
        sync_res = self._auto_sync_master()

        return self._json_response({
            "status": "updated",
            "cp_name": target_key,
            "rfq_a": formatted_time,
            "excel_sync": sync_res,
        })

    def _handle_cp_disposition(self):
        """POST /api/cp-disposition — update CP participation disposition (declined, uninvited, no_response, or empty to clear)."""
        body = self._read_body()
        raw_cp = str(body.get("cp_name", "") or body.get("cp", "")).strip()
        cp_name = factory.normalize_cp_name(raw_cp)
        status = str(body.get("status", "")).strip().lower()
        if cp_name not in session_cps(current_session.to_dict(), approved_cps):
            return self._json_response({"error": "Counterparty is not in this RFQ panel"}, status=400)
        if status not in {"declined", "uninvited", "no_response", ""}:
            return self._json_response({"error": "Invalid status. Must be 'declined', 'uninvited', 'no_response', or empty to clear."}, status=400)

        dispositions = dict(getattr(current_session, 'cp_dispositions', {}) or {})
        if status:
            dispositions[cp_name] = status
        else:
            dispositions.pop(cp_name, None)
        current_session.cp_dispositions = dispositions
        session_manager.save_session(current_session.to_dict(), approved_cps, event_type="cp_disposition_updated")

        return self._json_response({
            "status": "updated",
            "cp_name": cp_name,
            "disposition": status or None,
            "cp_dispositions": dispositions,
        })

    def _handle_get_summary(self):
        """GET /api/summary — calculate the active session using canonical rules."""
        from rfq_platform.application.analysis_scope import excluded_from_query, project_payload, scope_metadata
        query = parse_qs(urlparse(self.path).query)
        excluded = excluded_from_query(query)
        stored = session_manager.load_session(current_session.session_id)
        original = stored or {'session': current_session.to_dict(), 'approved_cps': approved_cps}
        scoped = project_payload(original, excluded)
        analysis_scope = scope_metadata([original], excluded)
        is_schema_v2 = (
            getattr(current_session, "_structure_contract", None) is not None
            or getattr(current_session, "structure_schema_version", None) == 2
            or (hasattr(current_session, "to_dict") and current_session.to_dict().get("structure_schema_version") == 2)
        )
        if not is_schema_v2:
            stored_probe = session_manager.load_session(current_session.session_id)
            if stored_probe and (stored_probe.get("session", {}).get("structure_schema_version") == 2):
                is_schema_v2 = True

        if is_schema_v2:
            from rfq_platform.application.flexible_comparison import calculate_flexible_summary
            sess = scoped['session']
            cps = scoped['approved_cps']
            insight_scores = session_manager.load_insight_scores(current_session.session_id) or (stored or {}).get('insight_ratings', {})
            result = calculate_flexible_summary(sess, cps, insight_scores=insight_scores)
            result['analysis_scope'] = analysis_scope
            return self._json_response(result)
        try:
            query = parse_qs(urlparse(self.path).query)
            include_synthetic = query.get("include_synthetic", ["true"])[0].lower() != "false"
            stored = session_manager.load_session(current_session.session_id)
            insight_scores = (stored or {}).get('insight_ratings',{})
            result = calculate_session_summary(
                scoped['session'],
                scoped['approved_cps'],
                include_synthetic=include_synthetic,
                insight_scores=insight_scores,
            )
            result['analysis_scope'] = analysis_scope
            if stored:
                result['revision_selection']={current_session.session_id:stored['active_revision_id']}
                result['report_id']=session_manager.repository.record_report(result['revision_selection'],{'scope':'daily','include_synthetic':include_synthetic,'excluded_cps':sorted(excluded)},result)
            return self._json_response(result)
        except Exception as exc:
            import traceback
            traceback.print_exc()
            return self._json_response(
                {
                    "error": "summary failed",
                    "detail": str(exc),
                    "approved_cps": list(approved_cps.values()),
                    "cp_summaries": [],
                    "structures": [],
                    "ranking_basis": [],
                },
                status=500,
            )

    def _handle_get_monthly_summary(self):
        """GET cumulative analytics for monthly, YTD, or custom date scopes."""
        try:
            query = parse_qs(urlparse(self.path).query, keep_blank_values=True)
            from rfq_platform.application.analysis_scope import excluded_from_query
            month_str = query.get("month", [""])[0]
            if not month_str:
                month_str = current_session.date[:7] if current_session.date else datetime.now().strftime("%Y-%m")
            scope = query.get("scope", ["monthly"])[0]
            date_from = query.get("date_from", [None])[0]
            date_to = query.get("date_to", [None])[0]

            raw_ids = query.get("session_id", []) + query.get("session_ids", [])
            selected_ids = []
            for raw_value in raw_ids:
                selected_ids.extend(part.strip() for part in raw_value.split(",") if part.strip())
            include_synthetic = query.get("include_synthetic", ["true"])[0].lower() != "false"

            structure_key = query.get("structure_key", [""])[0]
            raw_analysis_mode = query.get('analysis_mode', [None])[0]
            sources = query.get('reconcile_source', [''])
            if len(sources) != 1:
                raise ValueError('Select exactly one recorded workbook dataset')
            metrics = session_manager.get_cumulative_metrics(
                scope=scope,
                month_str=month_str,
                date_from=date_from,
                date_to=date_to,
                selected_session_ids=selected_ids if ('session_id' in query or 'session_ids' in query) else None,
                include_synthetic=include_synthetic,
                excluded_cps=excluded_from_query(query),
                structure_key=structure_key,
                analysis_mode=raw_analysis_mode,
                reconcile_source=sources[0],
            )
            return self._json_response(metrics)
        except ValueError as exc:
            return self._json_response({"error": str(exc)}, status=400)
        except Exception as exc:
            import traceback
            traceback.print_exc()
            return self._json_response({"error": str(exc)}, status=500)

    def _handle_get_insight_ratings(self):
        """GET /api/insight-ratings — return scores and inheritance provenance."""
        query = parse_qs(urlparse(self.path).query)
        session_id = str(
            query.get("session_id", [current_session.session_id])[0]
            or current_session.session_id
        )
        payload = insight_ratings_payload(session_manager, session_id)
        if payload is None:
            return self._json_response(
                {"error": f"Session {session_id} not found"}, status=404
            )
        return self._json_response(payload)

    def _handle_save_insight_ratings(self):
        """POST /api/insight-ratings — save auditable FO insight scores."""
        body = self._read_body()
        session_id = str(body.get("session_id") or current_session.session_id)
        ratings = body.get("ratings", {})
        if not isinstance(ratings, dict) or not ratings:
            return self._json_response({"error": "ratings object is required"}, status=400)
        if not session_manager.load_session(session_id):
            return self._json_response(
                {"error": f"Session {session_id} not found"}, status=404
            )
        try:
            session_manager.save_insight_scores(
                session_id,
                ratings,
                rated_by=account_name() if current_department_session() else str(body.get("rated_by") or ""),
            )
        except ValueError as exc:
            return self._json_response({"error": str(exc)}, status=400)
        payload = insight_ratings_payload(session_manager, session_id) or {}
        return self._json_response({
            "status": "saved",
            "updated_cp_codes": list(ratings),
            **payload,
        })

    def _handle_reset_insight_ratings(self):
        """POST /api/insight-ratings/reset — restore latest prior snapshots."""
        body = self._read_body()
        session_id = str(body.get("session_id") or current_session.session_id)
        cp_codes = body.get("cp_codes")
        if not isinstance(cp_codes, list) or not cp_codes:
            return self._json_response(
                {"error": "cp_codes must be a non-empty array"}, status=400
            )
        if not session_manager.load_session(session_id):
            return self._json_response(
                {"error": f"Session {session_id} not found"}, status=404
            )
        try:
            session_manager.reset_insight_scores_to_inherited(session_id, cp_codes)
        except ValueError as exc:
            return self._json_response({"error": str(exc)}, status=400)
        payload = insight_ratings_payload(session_manager, session_id) or {}
        return self._json_response({
            "status": "reset",
            "reset_cp_codes": cp_codes,
            **payload,
        })

    def _compute_summary_data(self) -> dict:
        stored = session_manager.load_session(current_session.session_id)
        insight_scores = (
            session_manager.load_insight_scores(current_session.session_id)
            if stored
            else {}
        )
        result = calculate_session_summary(
            current_session.to_dict(),
            approved_cps,
            insight_scores=insight_scores,
        )
        return {
            "structures": result["structures"],
            "best_quotes": result["best_quotes"],
            "cp_summaries": result["cp_summaries"],
        }

    def _handle_generate_commentary(self):
        """GET/POST /api/generate-commentary — generate executive management commentary."""
        try:
            summary_data = self._compute_summary_data()
            commentary = generate_executive_narrative(
                current_session.to_dict(),
                approved_cps,
                summary_data["cp_summaries"],
                summary_data["best_quotes"],
            )
            return self._json_response({
                "commentary": commentary,
                "session_id": current_session.session_id,
                "date": current_session.date,
            })
        except Exception as exc:
            import traceback
            traceback.print_exc()
            return self._json_response({
                "commentary": "Error generating commentary: " + str(exc),
                "error": str(exc),
            }, status=500)

    def _handle_export_excel(self):
        """GET/POST /api/export-excel — populate and stream the master Excel workbook."""
        try:
            parsed_url = urlparse(self.path)
            query = parse_qs(parsed_url.query)
            s_id = query.get('session_id', [None])[0]
            if not s_id and self.command == "POST":
                try:
                    body = self._read_body()
                    s_id = body.get('session_id')
                except Exception as exc:  # body is re-validated by the route handler
                    logging.getLogger('rfq.http').debug('Session id body probe failed: %s', type(exc).__name__)
            if not s_id:
                s_id = current_session.session_id
            loaded = session_manager.load_session(s_id)
            if not loaded:
                return self._json_response({'error': 'Requested RFQ does not exist or has not been saved.'}, status=404)
            target_sess = loaded['session']
            target_approved = loaded.get('approved_cps', {})
            export_insights = loaded.get('insight_ratings', {})
            if target_sess.get("structure_schema_version") == 2:
                from rfq_platform.application.flexible_excel import export_flexible_session_to_excel
                out_path = export_flexible_session_to_excel(target_sess, target_approved, insight_scores=export_insights)
            else:
                out_path = export_session_to_excel(target_sess, target_approved, insight_scores=export_insights)
            with open(out_path, "rb") as f:
                data = f.read()

            filename = out_path.name
            self.send_response(200)
            self.send_header("Content-Type", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
            self.send_header("Content-Disposition", f'attachment; filename="{filename}"')
            self.send_header("Content-Length", str(len(data)))
            if ALLOWED_ORIGIN:
                self.send_header("Access-Control-Allow-Origin", ALLOWED_ORIGIN)
            self.send_header("Access-Control-Expose-Headers", "Content-Disposition, Content-Type, Content-Length")
            self.end_headers()
            self.wfile.write(data)
        except Exception as exc:
            return self._json_response({"error": str(exc)}, status=500)

    def _handle_export_cumulative_excel(self):
        """Download precisely the saved report displayed by cumulative analytics."""
        try:
            from rfq_platform.infrastructure.cumulative_excel import export_cumulative_report
            query = parse_qs(urlparse(self.path).query, keep_blank_values=True)
            body = self._read_body() if self.command == 'POST' else {}
            values = query.get('report_id', [body.get('report_id', '')])
            if len(values) != 1 or set(query) - {'report_id', '_t'} or set(body) - {'report_id'}:
                raise ValueError('Export a displayed report ID without additional filters')
            out_path = export_cumulative_report(session_manager.repository, values[0])
            data = out_path.read_bytes()
            self.send_response(200)
            self.send_header('Content-Type', 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')
            self.send_header('Content-Disposition', f'attachment; filename="{out_path.name}"')
            self.send_header('Content-Length', str(len(data)))
            self.send_header('Cache-Control', 'no-store')
            if ALLOWED_ORIGIN:
                self.send_header('Access-Control-Allow-Origin', ALLOWED_ORIGIN)
            self.send_header('Access-Control-Expose-Headers', 'Content-Disposition, Content-Type, Content-Length')
            self.end_headers()
            self.wfile.write(data)
        except LookupError as exc:
            return self._json_response({'error': str(exc)}, status=404)
        except ValueError as exc:
            return self._json_response({'error': str(exc)}, status=400)
        except Exception:
            return self._json_response({'error': 'Cumulative export failed; refresh the summary and try again'}, status=500)

    def _handle_export_monthly_excel(self):
        """GET/POST /api/export-monthly-excel — bundle all sessions in month into master Excel."""
        try:
            parsed_url = urlparse(self.path)
            query = parse_qs(parsed_url.query)
            body = self._read_body() if self.command == "POST" else {}
            month_str = query.get("month", [None])[0]
            if not month_str:
                month_str = body.get("month")
            if not month_str:
                month_str = current_session.date[:7]

            raw_ids = query.get("session_id", []) + query.get("session_ids", [])
            for key in ("session_id", "session_ids"):
                body_ids = body.get(key, [])
                if isinstance(body_ids, str):
                    raw_ids.append(body_ids)
                elif isinstance(body_ids, list):
                    raw_ids.extend(str(value) for value in body_ids)
            selected_ids = {
                part.strip()
                for raw_value in raw_ids
                for part in str(raw_value).split(",")
                if part.strip()
            }
            monthly_sessions = session_manager.get_monthly_sessions(month_str, strict=False)
            if selected_ids:
                monthly_sessions = {
                    session_id: payload
                    for session_id, payload in monthly_sessions.items()
                    if session_id in selected_ids
                }

            # Include current unsaved edits only when the active session is in
            # the selected month and optional session combination.
            if (
                current_session.date.startswith(month_str)
                and (not selected_ids or current_session.session_id in selected_ids)
            ):
                monthly_sessions[current_session.session_id] = {
                    "session": current_session.to_dict(),
                    "approved_cps": approved_cps,
                    "insight_ratings": monthly_sessions.get(current_session.session_id, {}).get('insight_ratings', {}),
                }

            if not monthly_sessions:
                return self._json_response(
                    {"error": "No sessions found for the selected month/date combination"},
                    status=404,
                )

            flexible_ids = {
                session_id for session_id, payload in monthly_sessions.items()
                if payload["session"].get("structure_schema_version") == 2
            }
            excluded_flexible_count = 0
            if flexible_ids and len(monthly_sessions) == 1:
                from rfq_platform.application.flexible_excel import export_flexible_session_to_excel
                target = next(iter(monthly_sessions.values()))
                out_path = export_flexible_session_to_excel(
                    target["session"], target.get("approved_cps", {}),
                    insight_scores=target.get("insight_ratings", {}),
                )
            else:
                if flexible_ids:
                    if selected_ids:
                        return self._json_response(
                            {"error": "Flexible RFQs must be exported one session at a time. Select one flexible RFQ or legacy RFQs only."},
                            status=409,
                        )
                    excluded_flexible_count = len(flexible_ids)
                    monthly_sessions = {
                        session_id: payload for session_id, payload in monthly_sessions.items()
                        if session_id not in flexible_ids
                    }
                    if not monthly_sessions:
                        return self._json_response(
                            {"error": "This month contains only flexible RFQs. Export each RFQ individually."},
                            status=409,
                        )
                include_synthetic = (
                    query.get("include_synthetic", [str(body.get("include_synthetic", "true"))])[0]
                    .lower()
                    != "false"
                )
                require_legacy_scope(monthly_sessions)
                out_path = export_monthly_to_excel(
                    month_str,
                    monthly_sessions,
                    include_synthetic=include_synthetic,
                    insight_scores=session_manager.get_month_insight_scores(monthly_sessions),
                )
            with open(out_path, "rb") as f:
                data = f.read()

            filename = out_path.name
            self.send_response(200)
            self.send_header("Content-Type", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
            self.send_header("Content-Disposition", f'attachment; filename="{filename}"')
            self.send_header("Content-Length", str(len(data)))
            self.send_header("X-RFQ-Excluded-Flexible-Sessions", str(excluded_flexible_count))
            if ALLOWED_ORIGIN:
                self.send_header("Access-Control-Allow-Origin", ALLOWED_ORIGIN)
            self.send_header("Access-Control-Expose-Headers", "Content-Disposition, Content-Type, Content-Length, X-RFQ-Excluded-Flexible-Sessions")
            self.end_headers()
            self.wfile.write(data)
        except Exception as exc:
            import traceback
            traceback.print_exc()
            return self._json_response({"error": str(exc)}, status=500)

    def _handle_export(self):
        """POST /api/export — return all session data as downloadable JSON."""
        return self._json_response({
            "session": current_session.to_dict(),
            "approved_cps": approved_cps,
            "exported_at": datetime.now().isoformat(),
        })

    # ------------------------------------------------------------------ #
    # Helpers
    # ------------------------------------------------------------------ #

    def _read_body(self) -> dict:
        if getattr(self, '_cached_body', None) is not None:
            return self._cached_body
        try:
            length = int(self.headers.get("Content-Length", 0))
        except (ValueError, TypeError):
            length = 0
        if length <= 0:
            return {}
        if length > MAX_BODY_BYTES:
            length = MAX_BODY_BYTES
        raw = self.rfile.read(length)
        try:
            parsed = json.loads(raw)
        except json.JSONDecodeError:
            parsed = None
        if isinstance(parsed, dict):
            return parsed
        content_type = (self.headers.get("Content-Type") or "").split(";", 1)[0].strip().lower()
        if content_type == "application/json":
            raise ImportFailure("invalid_json", "Request body must be a JSON object.", 400)
        return {}

    def _json_response(self, data: dict, status: int = 200):
        if status == 500:
            reference = data.get('request_id') if isinstance(data, dict) else None
            if not isinstance(reference, str):
                reference = secrets.token_hex(4)
                logging.getLogger('rfq.http').error('RFQ internal error %s', reference)
            notice = 'The request could not be completed. Check saved changes before retrying. Contact support if this continues.'
            data = {'success': False, 'error': notice, 'message': notice,
                    'code': 'internal_error', 'request_id': reference}
        if isinstance(data, dict) and status < 400 and not urlparse(self.path).path.startswith(('/api/manual-import/', '/api/workbook-', '/api/import-', '/api/bbg-status', '/api/bbg-bop-extract', '/api/bbg-screen-')):
            stored = session_manager.load_session(current_session.session_id)
            data = {**data, 'revision_tokens': {'session_id': current_session.session_id, 'expected_revision_id': (stored or {}).get('active_revision_id'), 'expected_row_version': (stored or {}).get('row_version', 0)}}
        body = json.dumps(data, indent=2, default=str).encode("utf-8")

        is_gzipped = False
        accept_encoding = self.headers.get("Accept-Encoding", "") if hasattr(self, "headers") and self.headers else ""
        if "gzip" in accept_encoding and len(body) > 10240:
            compressed = gzip.compress(body)
            if len(compressed) < len(body):
                body = compressed
                is_gzipped = True

        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        if is_gzipped:
            self.send_header("Content-Encoding", "gzip")
        self.send_header("Content-Length", str(len(body)))
        if ALLOWED_ORIGIN:
            self.send_header("Access-Control-Allow-Origin", ALLOWED_ORIGIN)
        self.end_headers()
        if getattr(self, 'command', 'GET') != 'HEAD':
            self.wfile.write(body)


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------
def _serve_local():
    if not WEB_DIR.exists():
        print(f"ERROR: Web directory not found: {WEB_DIR}")
        print("Make sure the 'web/' folder exists alongside web_app.py")
        sys.exit(1)

    ThreadingHTTPServer.allow_reuse_address = True
    port = PORT
    if "--port" in sys.argv:
        try:
            port = int(sys.argv[sys.argv.index("--port") + 1])
        except (IndexError, ValueError):
            pass
    server = ThreadingHTTPServer((HOST, port), DashboardHandler)
    snapshot_publisher = None
    if is_viewer_mode():
        print("  Operating Mode: READ-ONLY VIEWER")
        print(f"  Local replica : {session_manager.db_path}")
        print("  Note          : Changes are disabled; safe read-only snapshot mode.")
    elif os.environ.get("RFQ_ONEDRIVE_PUBLISH", "").strip() == "1":
        try:
            interval = int(os.environ.get("RFQ_ONEDRIVE_SNAPSHOT_SECONDS", "30"))
            snapshot_publisher = OneDriveSnapshotPublisher(
                session_manager.db_path,
                default_shared_directory(),
                interval_seconds=interval,
            )
            first_snapshot = snapshot_publisher.publish_if_changed(force=True)
            snapshot_publisher.start()
            print("  Operating Mode: OPERATOR (Active Writer & Publishing)")
            print(f"  Local database: {session_manager.db_path}")
            print(f"  OneDrive backup: {snapshot_publisher.shared_dir}")
            print(f"  Snapshot status: {first_snapshot.get('status', 'unknown')}")
        except (OneDriveStateError, OSError, ValueError) as exc:
            print(f"ERROR: OneDrive snapshot mode could not start: {exc}")
            server.server_close()
            sys.exit(2)
    display_host = "localhost" if HOST in {"127.0.0.1", "::1"} else HOST
    url = f"http://{display_host}:{port}"
    if HOST not in {"127.0.0.1", "localhost", "::1"}:
        print(f"  [SECURITY WARNING] Server bound to external interface: {HOST}")
        print("  Ensure firewall rules restrict access to authorized operators only.")
    print(f"\n{'='*60}")
    print("  RFQ Review Dashboard")
    print(f"  {url}")
    print(f"{'='*60}")
    print("  Press Ctrl+C to stop\n")

    try:
        while True:
            try:
                server.serve_forever(poll_interval=0.5)
            except KeyboardInterrupt:
                print("\n  Server stopped.")
                break
            except BaseException as exc:
                import traceback
                traceback.print_exc()
                time.sleep(1)
                continue
    finally:
        try:
            server.server_close()
        finally:
            if snapshot_publisher is not None:
                try:
                    final_snapshot = snapshot_publisher.publish_if_changed(force=True)
                    print(f"  Final OneDrive snapshot: {final_snapshot.get('status', 'unknown')}")
                except Exception as exc:
                    print(f"  WARNING: Final OneDrive snapshot failed: {exc}")
                snapshot_publisher.stop(publish_final=False)


def main():
    from host_runtime import primary_writer_lock
    with primary_writer_lock(session_manager.db_path.parent):
        return _serve_local()


if __name__ == "__main__":
    main()
