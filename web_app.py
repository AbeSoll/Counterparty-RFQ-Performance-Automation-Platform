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
from datetime import datetime
from http.server import ThreadingHTTPServer, SimpleHTTPRequestHandler
from pathlib import Path
from urllib.parse import urlparse, parse_qs

# Ensure cp_parser is importable
sys.path.insert(0, str(Path(__file__).resolve().parent))

from cp_parser import CPParserFactory

from cp_parser.models import SessionConfig
from excel_writer import RFQExcelWriter, export_session_to_excel, export_monthly_to_excel
from excel_reader import RFQExcelReader
from session_manager import SessionManager

# ---------------------------------------------------------------------------
# Config & In-Memory State
# ---------------------------------------------------------------------------
PORT = 8080
WEB_DIR = Path(__file__).resolve().parent / "web"
factory = CPParserFactory()
session_manager = SessionManager()

# Startup Auto-Scan: Ingest existing dated sheets from Master Excel into session storage
try:
    RFQExcelReader().ingest_all_dated_sheets()
except Exception as e:
    sys.stderr.write(f"  [Startup Ingest Warning] {e}\n")

# Load Latest Session or Initialize Fresh
latest_sessions = session_manager.list_sessions()
if latest_sessions:
    initial_data = session_manager.load_session(latest_sessions[0]["session_id"])
    if initial_data:
        current_session = SessionConfig.from_dict(initial_data.get("session", {}))
        approved_cps = initial_data.get("approved_cps", {})
    else:
        current_session = SessionConfig(
            session_id=datetime.now().strftime("%Y%m%d"),
            date=datetime.now().strftime("%Y-%m-%d"),
            commodity="Brent (CO1)",
            tenors=["Jan27", "Feb27", "Mar27", "Q127"],
            bands=["-5", "-10"],
            rfq_t="16:40:21",
            bbg_benchmarks={},
        )
        approved_cps = {}
else:
    current_session = SessionConfig(
        session_id=datetime.now().strftime("%Y%m%d"),
        date=datetime.now().strftime("%Y-%m-%d"),
        commodity="Brent (CO1)",
        tenors=["Jan27", "Feb27", "Mar27", "Q127"],
        bands=["-5", "-10"],
        rfq_t="16:40:21",
        bbg_benchmarks={},
    )
    approved_cps = {}

# Canonical Category Definitions
ISDA_CPS = {"ANZ", "BNP", "CIMB", "CIMB/I", "CITI", "JPM", "MACQ", "MLIL", "BOFA", "MSCG", "MS", "MORGAN STANLEY", "SCB", "SCBB", "SCBB/S", "TOTSA"}
NON_ISDA_CPS = {"SUMI", "SUMITOMO", "MERC", "MERCURIA", "ICBC", "ENGIE", "NATIXIS"}


def get_isda_category(cp_name: str) -> str:
    key = str(cp_name or "").upper().strip()
    return "ISDA" if key in ISDA_CPS else "Non-ISDA"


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
        f"Sharing the updated counterparty performance review for the {date_formatted} FY2027 PCHP indicative pricing exercise.\n",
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
        """POST /api/sessions/new — initialize a fresh pricing session."""
        global current_session, approved_cps
        body = self._read_body()
        date_str = body.get("date") or datetime.now().strftime("%Y-%m-%d")
        session_type = body.get("session_type") or "AM"
        commodity = body.get("commodity") or "Brent (CO1)"
        tenors = body.get("tenors") or ["Jan27", "Feb27", "Mar27", "Q127"]
        bands = body.get("bands") or ["-5", "-10"]
        rfq_t = body.get("rfq_t") or ""

        sess_id = date_str.replace('-', '')
        current_session = SessionConfig(
            session_id=sess_id,
            date=date_str,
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
                    session_id=datetime.now().strftime("%Y%m%d"),
                    date=datetime.now().strftime("%Y-%m-%d"),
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

        if "date" in body:
            current_session.date = str(body["date"])
        if "session_type" in body:
            current_session.session_type = str(body["session_type"])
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

        current_session.session_id = current_session.date.replace('-', '')
        session_manager.save_session(current_session.to_dict(), approved_cps)
        sync_res = self._auto_sync_master()

        return self._json_response({
            "status": "updated",
            "session": current_session.to_dict(),
            "excel_sync": sync_res,
        })

    def _auto_sync_master(self) -> dict:
        """Helper to automatically synchronize the current session to the master Excel workbook in-place."""
        try:
            writer = RFQExcelWriter()
            res = writer.sync_to_master(current_session.to_dict(), approved_cps)
            return res
        except Exception as e:
            return {"success": False, "locked": False, "message": str(e)}

    def _handle_sync_master_excel(self):
        """POST /api/sync-master-excel — force immediate sync to master Excel workbook."""
        sync_res = self._auto_sync_master()
        return self._json_response(sync_res)

    def _handle_ingest_master_excel(self):
        """POST /api/ingest-master-excel — scan master Excel and ingest all dated sheets into session storage."""
        try:
            reader = RFQExcelReader()
            results = reader.ingest_all_dated_sheets()
            return self._json_response({
                "status": "ingested",
                "imported_count": len(results),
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
        """GET /api/summary — compute cross-CP comparison matrix & rankings."""
        try:
            tenors = current_session.tenors
            bands  = current_session.bands
            bbg    = current_session.bbg_benchmarks

            def clean_t(t: str) -> str:
                return str(t or "").replace(" Avg", "").replace(" avg", "").strip().lower()

            structures = []
            for t in tenors:
                for b in bands:
                    structures.append({"tenor": t, "band": b, "key": f"{t}|{b}"})

            best_quotes = {}
            for s in structures:
                key = s["key"]
                premiums = []
                s_tenor_clean = clean_t(s["tenor"])
                for cp_name, cp_data in approved_cps.items():
                    for q in cp_data.get("quotes", []):
                        if clean_t(q.get("tenor", "")) == s_tenor_clean and q.get("band") == s["band"]:
                            try:
                                p = float(q.get("premium", 0))
                                if p > 0:
                                    premiums.append((p, cp_name))
                            except (ValueError, TypeError):
                                pass
                if premiums:
                    best_val, best_cp = min(premiums, key=lambda x: x[0])
                    best_quotes[key] = {"best_premium": best_val, "best_cp": best_cp}

            cp_summaries = []
            for cp_name, cp_data in approved_cps.items():
                deltas_bbg = []
                deltas_best = []
                win_count = 0

                if not isinstance(cp_data, dict):
                    continue

                for s in structures:
                    key = s["key"]
                    s_tenor_clean = clean_t(s["tenor"])
                    for q in cp_data.get("quotes", []):
                        if clean_t(q.get("tenor", "")) == s_tenor_clean and q.get("band") == s["band"]:
                            try:
                                prem = float(q.get("premium", 0))
                                if prem <= 0:
                                    continue
                                if key in bbg and bbg[key].get("premium"):
                                    bbg_prem = float(bbg[key]["premium"])
                                    deltas_bbg.append(prem - bbg_prem)
                                if key in best_quotes:
                                    best_p = best_quotes[key]["best_premium"]
                                    deltas_best.append(prem - best_p)
                                    if best_quotes[key]["best_cp"] == cp_name:
                                        win_count += 1
                            except (ValueError, TypeError):
                                pass

                avg_delta_bbg = round(sum(deltas_bbg) / len(deltas_bbg), 4) if deltas_bbg else None
                avg_delta_best = round(sum(deltas_best) / len(deltas_best), 4) if deltas_best else None

                latency_sec = None
                latency_str = "—"
                if cp_data.get("rfq_a") and current_session.rfq_t:
                    try:
                        t_parts = [int(p) for p in current_session.rfq_t.split(":")[:3]]
                        a_parts = [int(p) for p in str(cp_data["rfq_a"]).split(":")[:3]]
                        t_sec = t_parts[0]*3600 + t_parts[1]*60 + (t_parts[2] if len(t_parts)>2 else 0)
                        a_sec = a_parts[0]*3600 + a_parts[1]*60 + (a_parts[2] if len(a_parts)>2 else 0)
                        diff = max(0, a_sec - t_sec)
                        latency_sec = diff
                        hrs = diff // 3600
                        mins = (diff % 3600) // 60
                        secs = diff % 60
                        latency_str = f"{hrs:02d}:{mins:02d}:{secs:02d}"
                    except Exception:
                        pass

                isda_cat = get_isda_category(cp_name)

                cp_summaries.append({
                    "cp_name": cp_name,
                    "isda_category": isda_cat,
                    "quote_count": len(cp_data.get("quotes", [])),
                    "confidence": cp_data.get("confidence", 0),
                    "avg_delta_bbg": avg_delta_bbg,
                    "avg_delta_best": avg_delta_best,
                    "win_count": win_count,
                    "rfq_a": cp_data.get("rfq_a"),
                    "responsiveness_sec": latency_sec,
                    "responsiveness_str": latency_str,
                    "is_slow": (latency_sec is not None and latency_sec > 1200),
                })

            def ranking_key(item: dict) -> tuple:
                # Lower delta and faster responsiveness should rank higher after win count.
                responsiveness = item["responsiveness_sec"] if item["responsiveness_sec"] is not None else 10**9
                avg_delta_best = item["avg_delta_best"] if item["avg_delta_best"] is not None else 10**6
                confidence = float(item.get("confidence", 0) or 0)
                return (
                    -int(item.get("win_count", 0)),
                    float(avg_delta_best),
                    int(responsiveness),
                    -confidence,
                    str(item.get("cp_name", "")),
                )

            cp_summaries.sort(key=ranking_key)

            return self._json_response({
                "session": current_session.to_dict(),
                "structures": structures,
                "best_quotes": best_quotes,
                "cp_summaries": cp_summaries,
                "approved_cps": approved_cps,
                "ranking_basis": [
                    "Best quotes won (descending)",
                    "Average delta vs best (ascending)",
                    "Responsiveness RFQ.A - RFQ.T (ascending)",
                    "Parser confidence (descending)",
                ],
            })
        except Exception as exc:
            import traceback
            traceback.print_exc()
            return self._json_response({
                "error": "summary failed",
                "detail": str(exc),
                "approved_cps": list(approved_cps.values()),
                "cp_summaries": [],
                "structures": [],
                "ranking_basis": [],
            }, status=500)

    def _handle_get_monthly_summary(self):
        """GET /api/monthly-summary?month=YYYY-MM — return aggregated monthly performance analytics."""
        try:
            query = parse_qs(urlparse(self.path).query)
            month_str = query.get("month", [""])[0]
            if not month_str:
                month_str = current_session.date[:7] if current_session.date else datetime.now().strftime("%Y-%m")

            # Ensure current active session is persisted so metrics reflect any live edits
            if current_session.session_id and approved_cps:
                try:
                    session_manager.save_session(current_session.to_dict(), approved_cps)
                except Exception:
                    pass

            metrics = session_manager.get_monthly_cumulative_metrics(month_str)
            return self._json_response(metrics)
        except Exception as exc:
            import traceback
            traceback.print_exc()
            return self._json_response({"error": str(exc)}, status=500)

    def _compute_summary_data(self) -> dict:
        tenors = current_session.tenors
        bands  = current_session.bands
        bbg    = current_session.bbg_benchmarks

        def clean_t(t: str) -> str:
            return str(t or "").replace(" Avg", "").replace(" avg", "").strip().lower()

        structures = []
        for t in tenors:
            for b in bands:
                structures.append({"tenor": t, "band": b, "key": f"{t}|{b}"})

        best_quotes = {}
        for s in structures:
            key = s["key"]
            premiums = []
            s_tenor_clean = clean_t(s["tenor"])
            for cp_name, cp_data in approved_cps.items():
                for q in cp_data.get("quotes", []):
                    if clean_t(q.get("tenor", "")) == s_tenor_clean and q.get("band") == s["band"]:
                        try:
                            p = float(q.get("premium", 0))
                            if p > 0:
                                premiums.append((p, cp_name))
                        except (ValueError, TypeError):
                            pass
            if premiums:
                best_val, best_cp = min(premiums, key=lambda x: x[0])
                best_quotes[key] = {"best_premium": best_val, "best_cp": best_cp}

        cp_summaries = []
        for cp_name, cp_data in approved_cps.items():
            deltas_bbg = []
            deltas_best = []
            win_count = 0

            for s in structures:
                key = s["key"]
                s_tenor_clean = clean_t(s["tenor"])
                for q in cp_data.get("quotes", []):
                    if clean_t(q.get("tenor", "")) == s_tenor_clean and q.get("band") == s["band"]:
                        try:
                            prem = float(q.get("premium", 0))
                            if prem <= 0:
                                continue
                            if key in bbg and bbg[key].get("premium"):
                                bbg_prem = float(bbg[key]["premium"])
                                deltas_bbg.append(prem - bbg_prem)
                            if key in best_quotes:
                                best_p = best_quotes[key]["best_premium"]
                                deltas_best.append(prem - best_p)
                                if best_quotes[key]["best_cp"] == cp_name:
                                    win_count += 1
                        except (ValueError, TypeError):
                            pass

            avg_delta_bbg = round(sum(deltas_bbg) / len(deltas_bbg), 4) if deltas_bbg else None
            avg_delta_best = round(sum(deltas_best) / len(deltas_best), 4) if deltas_best else None

            latency_sec = None
            latency_str = "—"
            if cp_data.get("rfq_a") and current_session.rfq_t:
                try:
                    t_parts = [int(p) for p in current_session.rfq_t.split(":")[:3]]
                    a_parts = [int(p) for p in cp_data["rfq_a"].split(":")[:3]]
                    t_sec = t_parts[0]*3600 + t_parts[1]*60 + (t_parts[2] if len(t_parts)>2 else 0)
                    a_sec = a_parts[0]*3600 + a_parts[1]*60 + (a_parts[2] if len(a_parts)>2 else 0)
                    diff = max(0, a_sec - t_sec)
                    latency_sec = diff
                    hrs = diff // 3600
                    mins = (diff % 3600) // 60
                    secs = diff % 60
                    latency_str = f"{hrs:02d}:{mins:02d}:{secs:02d}"
                except Exception:
                    pass

            isda_cat = get_isda_category(cp_name)

            cp_summaries.append({
                "cp_name": cp_name,
                "isda_category": isda_cat,
                "quote_count": len(cp_data.get("quotes", [])),
                "confidence": cp_data.get("confidence", 0),
                "avg_delta_bbg": avg_delta_bbg,
                "avg_delta_best": avg_delta_best,
                "win_count": win_count,
                "rfq_a": cp_data.get("rfq_a"),
                "responsiveness_sec": latency_sec,
                "responsiveness_str": latency_str,
                "is_slow": (latency_sec is not None and latency_sec > 1200),
            })

        def ranking_key(item: dict) -> tuple:
            responsiveness = item["responsiveness_sec"] if item["responsiveness_sec"] is not None else 10**9
            avg_delta_best = item["avg_delta_best"] if item["avg_delta_best"] is not None else 10**6
            confidence = float(item.get("confidence", 0) or 0)
            return (
                -int(item.get("win_count", 0)),
                float(avg_delta_best),
                int(responsiveness),
                -confidence,
                str(item.get("cp_name", "")),
            )

        cp_summaries.sort(key=ranking_key)
        return {"structures": structures, "best_quotes": best_quotes, "cp_summaries": cp_summaries}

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
            self.send_header("Access-Control-Allow-Origin", "*")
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
            month_str = query.get("month", [None])[0]
            if not month_str and self.command == "POST":
                body = self._read_body()
                month_str = body.get("month")
            if not month_str:
                month_str = current_session.date[:7]

            monthly_sessions = session_manager.get_monthly_sessions(month_str)

            # Ensure active session is included/persisted
            monthly_sessions[current_session.session_id] = {
                "session": current_session.to_dict(),
                "approved_cps": approved_cps,
            }

            out_path = export_monthly_to_excel(month_str, monthly_sessions)
            with open(out_path, "rb") as f:
                data = f.read()

            filename = out_path.name
            self.send_response(200)
            self.send_header("Content-Type", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
            self.send_header("Content-Disposition", f'attachment; filename="{filename}"')
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Access-Control-Allow-Origin", "*")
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
        self.send_header("Access-Control-Allow-Origin", "*")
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
    server = ThreadingHTTPServer(("0.0.0.0", PORT), DashboardHandler)
    url = f"http://localhost:{PORT}"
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
