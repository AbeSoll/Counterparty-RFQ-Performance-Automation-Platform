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

import io
import json
import os
import sys
import time
import webbrowser
from functools import wraps
from threading import RLock
from datetime import datetime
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

from cp_parser.models import SessionConfig
from analytics_engine import calculate_session_summary
from business_rules import get_cp_classification
from excel_writer import RFQExcelWriter, export_session_to_excel, export_monthly_to_excel
from excel_reader import RFQExcelReader
from session_manager import SessionManager

# ---------------------------------------------------------------------------
# Config & In-Memory State
# ---------------------------------------------------------------------------
HOST = os.environ.get("RFQ_BIND_HOST", "127.0.0.1")
PORT = int(os.environ.get("RFQ_PORT", "8080"))
ALLOWED_ORIGIN = os.environ.get("RFQ_ALLOWED_ORIGIN", "").strip()
WEB_DIR = Path(__file__).resolve().parent / "web"
factory = CPParserFactory()
session_manager = SessionManager()
state_lock = RLock()

# Excel ingestion is deliberately explicit via /api/ingest-master-excel.
# Importing this module must never mutate session data or the master workbook.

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

def get_isda_category(cp_name: str) -> str:
    """Backward-compatible public helper backed by canonical business rules."""
    return get_cp_classification(cp_name)


def synchronized(method):
    """Serialize access to the active in-process session state."""
    @wraps(method)
    def wrapper(*args, **kwargs):
        with state_lock:
            return method(*args, **kwargs)
    return wrapper


def format_seconds_to_hms(seconds: int) -> str:
    hrs = seconds // 3600
    mins = (seconds % 3600) // 60
    secs = seconds % 60
    return f"{hrs:02d}:{mins:02d}:{secs:02d}"


def generate_executive_narrative(session_dict: dict, approved_dict: dict, cp_summaries: list, best_quotes: dict) -> str:
    """Generates formal GCEM executive commentary matching the 6 & 11 Aug format."""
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

    total_structures = len(session_dict.get("tenors", [])) * len(session_dict.get("bands", []))
    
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
        lines.append(f"\n**Non-ISDA Counterparties:**")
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

    # Suppress noisy console logging
    def log_message(self, format, *args):
        if "/api/" in str(args[0]) if args else False:
            sys.stderr.write(f"  API  {args[0]}\n")

    # ------------------------------------------------------------------ #
    # Routing
    # ------------------------------------------------------------------ #

    @synchronized
    def do_GET(self):
        path = urlparse(self.path).path

        if path == "/":
            self.path = "/index.html"
            return super().do_GET()

        if path == "/api/supported-cps":
            return self._json_response({
                "cps": factory.supported_cps(),
            })

        if path == "/api/sessions":
            return self._handle_list_sessions()

        if path == "/api/session":
            return self._handle_get_session()

        if path == "/api/summary":
            return self._handle_get_summary()

        if path == "/api/monthly-summary":
            return self._handle_get_monthly_summary()

        if path == "/api/generate-commentary":
            return self._handle_generate_commentary()

        if path == "/api/export-excel":
            return self._handle_export_excel()

        if path == "/api/export-monthly-excel":
            return self._handle_export_monthly_excel()

        return super().do_GET()

    @synchronized
    def do_POST(self):
        path = urlparse(self.path).path

        if path == "/api/sessions/load":
            return self._handle_load_session()

        if path == "/api/sessions/new":
            return self._handle_new_session()

        if path == "/api/sessions/delete":
            return self._handle_delete_session()

        if path == "/api/session":
            return self._handle_update_session()

        if path == "/api/bbg-benchmark":
            return self._handle_save_bbg_benchmark()

        if path == "/api/parse":
            return self._handle_parse()

        if path == "/api/approve":
            return self._handle_approve()

        if path == "/api/reset-session":
            return self._handle_reset_session()

        if path == "/api/remove-cp":
            return self._handle_remove_cp()

        if path == "/api/export-excel":
            return self._handle_export_excel()

        if path == "/api/export-monthly-excel":
            return self._handle_export_monthly_excel()

        if path == "/api/sync-master-excel":
            return self._handle_sync_master_excel()

        if path == "/api/ingest-master-excel":
            return self._handle_ingest_master_excel()

        if path == "/api/generate-commentary":
            return self._handle_generate_commentary()

        if path == "/api/insight-ratings":
            return self._handle_save_insight_ratings()

        if path == "/api/export":
            return self._handle_export()

        self.send_error(404)

    # ------------------------------------------------------------------ #
    # API Handlers
    # ------------------------------------------------------------------ #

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

        return self._json_response({
            "status": "loaded",
            "session": current_session.to_dict(),
            "approved_count": len(approved_cps),
            "approved_cps": list(approved_cps.values()),
        })

    def _handle_new_session(self):
        """POST /api/sessions/new — create or open the one RFQ for a date."""
        global current_session, approved_cps
        body = self._read_body()
        date_str = body.get("date") or datetime.now().strftime("%Y-%m-%d")
        try:
            datetime.strptime(str(date_str), "%Y-%m-%d")
        except ValueError:
            return self._json_response({"error": "date must use YYYY-MM-DD"}, status=400)

        existing = session_manager.get_session_by_date(date_str)
        if existing:
            current_session = SessionConfig.from_dict(existing.get("session", {}))
            approved_cps = existing.get("approved_cps", {})
            return self._json_response({
                "status": "existing",
                "message": f"RFQ date {date_str} already exists and was opened",
                "session": current_session.to_dict(),
                "approved_count": len(approved_cps),
                "approved_cps": list(approved_cps.values()),
            })
        commodity = body.get("commodity") or "Brent (CO1)"
        tenors = body.get("tenors") or ["Jan27", "Feb27", "Mar27", "Q127"]
        bands = body.get("bands") or ["-5", "-10"]
        rfq_t = body.get("rfq_t") or ""
        if not isinstance(tenors, list) or not tenors or not isinstance(bands, list) or not bands:
            return self._json_response(
                {"error": "tenors and bands must be non-empty arrays"}, status=400
            )
        if rfq_t:
            try:
                datetime.strptime(str(rfq_t), "%H:%M:%S")
            except ValueError:
                return self._json_response({"error": "rfq_t must use HH:MM:SS"}, status=400)

        exercise_sequence = 1
        sess_id = session_manager.build_session_id(date_str, 1)
        current_session = SessionConfig(
            session_id=sess_id,
            date=date_str,
            exercise_sequence=exercise_sequence,
            commodity=commodity,
            tenors=tenors,
            bands=bands,
            rfq_t=rfq_t,
            bbg_benchmarks={},
        )
        approved_cps = {}
        session_manager.save_session(current_session.to_dict(), approved_cps)

        return self._json_response({
            "status": "created",
            "session": current_session.to_dict(),
            "approved_count": 0,
            "approved_cps": [],
        })

    def _handle_delete_session(self):
        """POST /api/sessions/delete — delete a saved session."""
        global current_session, approved_cps
        body = self._read_body()
        session_id = body.get("session_id", "")
        if not session_id:
            return self._json_response({"error": "session_id required"}, status=400)

        session_manager.delete_session(session_id)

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

    def _handle_update_session(self):
        """POST /api/session — update active tenors, bands, date, session type."""
        global current_session
        body = self._read_body()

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
            current_session.rfq_t = str(body["rfq_t"])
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

        session_manager.save_session(current_session.to_dict(), approved_cps)
        sync_res = self._auto_sync_master()

        return self._json_response({
            "status": "updated",
            "session": current_session.to_dict(),
            "excel_sync": sync_res,
        })

    def _auto_sync_master(self) -> dict:
        """Synchronize the complete active month to preserve cumulative parity."""
        try:
            writer = RFQExcelWriter()
            month_str = current_session.date[:7]
            monthly_sessions = session_manager.get_monthly_sessions(month_str)
            monthly_sessions[current_session.session_id] = {
                "session": current_session.to_dict(),
                "approved_cps": approved_cps,
            }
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
        """POST /api/ingest-master-excel — scan master Excel and ingest all dated sheets into session storage."""
        global current_session, approved_cps
        try:
            reader = RFQExcelReader()
            results = reader.ingest_all_dated_sheets()
            if results:
                latest = max(
                    results,
                    key=lambda row: (
                        str(row.get("date") or ""),
                        int(row.get("exercise_sequence") or 1),
                    ),
                )
                active = session_manager.load_session(latest["session_id"])
                if active:
                    current_session = SessionConfig.from_dict(active.get("session", {}))
                    approved_cps = active.get("approved_cps", {})
            action_counts = {
                action: sum(1 for row in results if row.get("action") == action)
                for action in ("created", "updated", "restored")
            }
            return self._json_response({
                "status": "ingested",
                "processed_count": len(results),
                "created_count": action_counts["created"],
                "updated_count": action_counts["updated"],
                "restored_count": action_counts["restored"],
                "active_session_id": current_session.session_id,
                "sheets": results,
            })
        except Exception as e:
            return self._json_response({"error": str(e)}, status=500)

    def _handle_save_bbg_benchmark(self):
        """POST /api/bbg-benchmark — save Bloomberg benchmark readings."""
        body = self._read_body()
        benchmarks = body.get("benchmarks", {})
        current_session.bbg_benchmarks = benchmarks
        session_manager.save_session(current_session.to_dict(), approved_cps)
        sync_res = self._auto_sync_master()

        return self._json_response({
            "status": "saved",
            "benchmark_count": len(benchmarks),
            "benchmarks": benchmarks,
            "excel_sync": sync_res,
        })

    def _handle_parse(self):
        """POST /api/parse — parse raw CP text with dynamic expected count."""
        body = self._read_body()
        raw_cp   = body.get("cp_name", "")
        cp_name  = factory.normalize_cp_name(raw_cp)
        raw_text = body.get("raw_text", "")
        rfq_a_str = body.get("rfq_a")

        if not cp_name or not raw_text.strip():
            return self._json_response(
                {"error": "cp_name and raw_text are required"}, status=400
            )

        rfq_a = None
        if rfq_a_str:
            try:
                rfq_a = datetime.fromisoformat(rfq_a_str)
            except ValueError:
                rfq_a = datetime.now()
        else:
            rfq_a = datetime.now()

        expected = current_session.expected_quote_count
        result = factory.parse(
            cp_name,
            raw_text.strip(),
            rfq_a,
            expected=expected,
            active_tenors=current_session.tenors,
        )
        return self._json_response(result.to_dict())

    def _handle_approve(self):
        """POST /api/approve — save approved quotes for the canonical CP and auto-sync master Excel."""
        body = self._read_body()
        raw_cp = body.get("cp_name", "")
        cp_name = factory.normalize_cp_name(raw_cp)
        if not cp_name:
            return self._json_response({"error": "Missing cp_name"}, status=400)

        body["cp_name"] = cp_name
        body["approved_at"] = datetime.now().isoformat()

        # Remove any legacy aliases or case duplicates (e.g. "CIMB" when saving "CIMB/I")
        legacy_keys = [k for k in list(approved_cps.keys()) if factory.normalize_cp_name(k) == cp_name]
        for k in legacy_keys:
            del approved_cps[k]

        approved_cps[cp_name] = body
        session_manager.save_session(current_session.to_dict(), approved_cps)
        sync_res = self._auto_sync_master()

        return self._json_response({
            "status": "approved",
            "cp_name": cp_name,
            "approved_count": len(approved_cps),
            "excel_sync": sync_res,
        })

    def _handle_reset_session(self):
        """POST /api/reset-session — clear approved CPs for a fresh session."""
        approved_cps.clear()
        current_session.bbg_benchmarks.clear()
        session_manager.save_session(current_session.to_dict(), approved_cps)

        return self._json_response({
            "status": "reset",
            "approved_count": 0,
        })

    def _handle_remove_cp(self):
        """POST /api/remove-cp — remove a specific approved counterparty from session and auto-sync."""
        body = self._read_body()
        raw_cp = body.get("cp_name", "")
        cp_name = factory.normalize_cp_name(raw_cp)

        to_remove = [k for k in list(approved_cps.keys()) if factory.normalize_cp_name(k) == cp_name or k.upper().strip() == raw_cp.upper().strip()]
        if to_remove:
            for k in to_remove:
                del approved_cps[k]
            session_manager.save_session(current_session.to_dict(), approved_cps)
            sync_res = self._auto_sync_master()
        else:
            sync_res = {"success": True, "message": "No change"}

        return self._json_response({
            "status": "removed",
            "cp_name": cp_name,
            "approved_count": len(approved_cps),
            "excel_sync": sync_res,
        })

    def _handle_get_summary(self):
        """GET /api/summary — calculate the active session using canonical rules."""
        try:
            query = parse_qs(urlparse(self.path).query)
            include_synthetic = query.get("include_synthetic", ["false"])[0].lower() == "true"
            result = calculate_session_summary(
                current_session.to_dict(),
                approved_cps,
                include_synthetic=include_synthetic,
            )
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
            query = parse_qs(urlparse(self.path).query)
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
            include_synthetic = query.get("include_synthetic", ["false"])[0].lower() == "true"

            metrics = session_manager.get_cumulative_metrics(
                scope=scope,
                month_str=month_str,
                date_from=date_from,
                date_to=date_to,
                selected_session_ids=selected_ids or None,
                include_synthetic=include_synthetic,
            )
            return self._json_response(metrics)
        except ValueError as exc:
            return self._json_response({"error": str(exc)}, status=400)
        except Exception as exc:
            import traceback
            traceback.print_exc()
            return self._json_response({"error": str(exc)}, status=500)

    def _handle_save_insight_ratings(self):
        """POST /api/insight-ratings — save auditable FO insight scores."""
        body = self._read_body()
        session_id = str(body.get("session_id") or current_session.session_id)
        ratings = body.get("ratings", {})
        if not isinstance(ratings, dict) or not ratings:
            return self._json_response({"error": "ratings object is required"}, status=400)
        try:
            session_manager.save_insight_scores(
                session_id,
                ratings,
                rated_by=str(body.get("rated_by") or ""),
            )
        except ValueError as exc:
            return self._json_response({"error": str(exc)}, status=400)
        return self._json_response(
            {"status": "saved", "session_id": session_id, "rating_count": len(ratings)}
        )

    def _compute_summary_data(self) -> dict:
        result = calculate_session_summary(current_session.to_dict(), approved_cps)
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
            target_sess = current_session.to_dict()
            target_approved = approved_cps

            if "session_id" in query:
                s_id = query["session_id"][0]
                loaded = session_manager.load_session(s_id)
                if loaded:
                    target_sess = loaded.get("session", target_sess)
                    target_approved = loaded.get("approved_cps", target_approved)

            out_path = export_session_to_excel(target_sess, target_approved)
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

            monthly_sessions = session_manager.get_monthly_sessions(month_str)

            raw_ids = query.get("session_id", []) + query.get("session_ids", [])
            body_ids = body.get("session_ids", [])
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
                }

            if not monthly_sessions:
                return self._json_response(
                    {"error": "No sessions found for the selected month/date combination"},
                    status=404,
                )

            include_synthetic = (
                query.get("include_synthetic", [str(body.get("include_synthetic", "false"))])[0]
                .lower()
                == "true"
            )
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
            if ALLOWED_ORIGIN:
                self.send_header("Access-Control-Allow-Origin", ALLOWED_ORIGIN)
            self.send_header("Access-Control-Expose-Headers", "Content-Disposition, Content-Type, Content-Length")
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
        length = int(self.headers.get("Content-Length", 0))
        raw = self.rfile.read(length)
        try:
            return json.loads(raw)
        except json.JSONDecodeError:
            return {}

    def _json_response(self, data: dict, status: int = 200):
        body = json.dumps(data, indent=2, default=str).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        if ALLOWED_ORIGIN:
            self.send_header("Access-Control-Allow-Origin", ALLOWED_ORIGIN)
        self.end_headers()
        self.wfile.write(body)


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------
def main():
    if not WEB_DIR.exists():
        print(f"ERROR: Web directory not found: {WEB_DIR}")
        print("Make sure the 'web/' folder exists alongside web_app.py")
        sys.exit(1)

    ThreadingHTTPServer.allow_reuse_address = True
    server = ThreadingHTTPServer((HOST, PORT), DashboardHandler)
    display_host = "localhost" if HOST in {"127.0.0.1", "::1"} else HOST
    url = f"http://{display_host}:{PORT}"
    print(f"\n{'='*60}")
    print(f"  RFQ Review Dashboard")
    print(f"  {url}")
    print(f"{'='*60}")
    print(f"  Press Ctrl+C to stop\n")

    while True:
        try:
            server.serve_forever(poll_interval=0.5)
        except KeyboardInterrupt:
            print("\n  Server stopped.")
            try:
                server.server_close()
            except Exception:
                pass
            break
        except BaseException as exc:
            import traceback
            traceback.print_exc()
            time.sleep(1)
            continue


if __name__ == "__main__":
    main()
