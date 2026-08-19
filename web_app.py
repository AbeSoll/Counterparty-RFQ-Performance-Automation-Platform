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
import webbrowser
from datetime import datetime
from http.server import HTTPServer, SimpleHTTPRequestHandler
from pathlib import Path
from urllib.parse import urlparse

# Ensure cp_parser is importable
sys.path.insert(0, str(Path(__file__).resolve().parent))

from cp_parser import CPParserFactory

from cp_parser.models import SessionConfig
from excel_writer import export_session_to_excel

# ---------------------------------------------------------------------------
# Config & In-Memory State
# ---------------------------------------------------------------------------
PORT = 8080
WEB_DIR = Path(__file__).resolve().parent / "web"
factory = CPParserFactory()

# Active Session State
current_session = SessionConfig(
    session_id=datetime.now().strftime("%Y%m%d-AM"),
    date=datetime.now().strftime("%Y-%m-%d"),
    session_type="AM",
    commodity="Brent (CO1)",
    tenors=["Jan27", "Feb27", "Mar27", "Q127"],
    bands=["-5", "-10"],
    rfq_t="16:40:21",
    bbg_benchmarks={},
)

# Store approved CP responses for current session {cp_name: CPQuote_dict}
approved_cps: dict[str, dict] = {}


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

        if path == "/api/session":
            return self._handle_get_session()

        if path == "/api/summary":
            return self._handle_get_summary()

        return super().do_GET()

    def do_POST(self):
        path = urlparse(self.path).path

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

        if path == "/api/export":
            return self._handle_export()

        self.send_error(404)

    # ------------------------------------------------------------------ #
    # API Handlers
    # ------------------------------------------------------------------ #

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

        current_session.session_id = f"{current_session.date.replace('-', '')}-{current_session.session_type}"
        return self._json_response({
            "status": "updated",
            "session": current_session.to_dict(),
        })

    def _handle_save_bbg_benchmark(self):
        """POST /api/bbg-benchmark — save Bloomberg benchmark readings."""
        body = self._read_body()
        benchmarks = body.get("benchmarks", {})
        current_session.bbg_benchmarks = benchmarks
        return self._json_response({
            "status": "saved",
            "benchmark_count": len(benchmarks),
            "benchmarks": benchmarks,
        })

    def _handle_parse(self):
        """POST /api/parse — parse raw CP text with dynamic expected count."""
        body = self._read_body()
        cp_name  = body.get("cp_name", "")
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
        """POST /api/approve — save approved quotes for the current CP."""
        body = self._read_body()
        cp_name = body.get("cp_name", "")
        if not cp_name:
            return self._json_response({"error": "Missing cp_name"}, status=400)

        body["approved_at"] = datetime.now().isoformat()
        approved_cps[cp_name.upper()] = body

        return self._json_response({
            "status": "approved",
            "cp_name": cp_name,
            "approved_count": len(approved_cps),
        })

    def _handle_reset_session(self):
        """POST /api/reset-session — clear approved CPs for a fresh session."""
        approved_cps.clear()
        current_session.bbg_benchmarks.clear()
        return self._json_response({
            "status": "reset",
            "approved_count": 0,
        })

    def _handle_remove_cp(self):
        """POST /api/remove-cp — remove a specific approved counterparty from session."""
        body = self._read_body()
        cp_name = body.get("cp_name", "").upper().strip()
        if cp_name in approved_cps:
            del approved_cps[cp_name]
        return self._json_response({
            "status": "removed",
            "cp_name": cp_name,
            "approved_count": len(approved_cps),
        })

    def _handle_get_summary(self):
        """GET /api/summary — compute cross-CP comparison matrix & rankings."""
        tenors = current_session.tenors
        bands  = current_session.bands
        bbg    = current_session.bbg_benchmarks

        def clean_t(t: str) -> str:
            return str(t or "").replace(" Avg", "").replace(" avg", "").strip().lower()

        # Build structure keys (e.g. "Jan27|-5")
        structures = []
        for t in tenors:
            for b in bands:
                structures.append({"tenor": t, "band": b, "key": f"{t}|{b}"})

        # Calculate best quote per structure across all approved CPs
        best_quotes = {} # key -> min premium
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

        # Calculate CP stats (average delta vs BBG, average delta vs Best)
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
                            # BBG delta
                            if key in bbg and bbg[key].get("premium"):
                                bbg_prem = float(bbg[key]["premium"])
                                deltas_bbg.append(prem - bbg_prem)
                            # Best delta
                            if key in best_quotes:
                                best_p = best_quotes[key]["best_premium"]
                                deltas_best.append(prem - best_p)
                                if best_quotes[key]["best_cp"] == cp_name:
                                    win_count += 1
                        except (ValueError, TypeError):
                            pass

            avg_delta_bbg = round(sum(deltas_bbg) / len(deltas_bbg), 4) if deltas_bbg else None
            avg_delta_best = round(sum(deltas_best) / len(deltas_best), 4) if deltas_best else None

            # Responsiveness calculation (seconds between RFQ.T and RFQ.A)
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

        # Rank CPs by win count descending, then avg_delta_best ascending
        cp_summaries.sort(key=lambda x: (-x["win_count"], x["avg_delta_best"] if x["avg_delta_best"] is not None else 999))

        return self._json_response({
            "session": current_session.to_dict(),
            "structures": structures,
            "best_quotes": best_quotes,
            "cp_summaries": cp_summaries,
            "approved_cps": approved_cps,
        })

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

        cp_summaries.sort(key=lambda x: (-x["win_count"], x["avg_delta_best"] if x["avg_delta_best"] is not None else 999))
        return {"structures": structures, "best_quotes": best_quotes, "cp_summaries": cp_summaries}

    def _handle_export_excel(self):
        """POST /api/export-excel — populate and stream the master Excel workbook."""
        try:
            out_path = export_session_to_excel(current_session.to_dict(), approved_cps)
            with open(out_path, "rb") as f:
                data = f.read()

            filename = out_path.name
            self.send_response(200)
            self.send_header("Content-Type", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
            self.send_header("Content-Disposition", f'attachment; filename="{filename}"')
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Access-Control-Allow-Origin", "*")
            self.end_headers()
            self.wfile.write(data)
        except Exception as exc:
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
# Summary helpers
# ---------------------------------------------------------------------------

def get_isda_category(cp_name: str) -> str:
    """Return the correct peer group for a counterparty."""
    normalized = str(cp_name or "").upper().strip()
    isda_names = {
        "ANZ", "BNP", "CIMB", "CIMB/I", "CITI", "JPM", "MACQ", "MLIL",
        "MSCG", "MS", "MORGAN STANLEY", "NATIXIS", "SCB", "SCBB", "SCBB/S"
    }
    return "ISDA" if normalized in isda_names else "Non-ISDA"


def generate_executive_narrative(session, approved_cps, cp_summaries, best_quotes):
    """Generate a short plain-language summary without the extra management commentary workflow."""
    session_name = session.get("session_id") or "current session"
    ranked = sorted(cp_summaries, key=lambda x: (
        -(x.get("win_count", 0)),
        x.get("avg_delta_best") if x.get("avg_delta_best") is not None else 999,
        x.get("responsiveness_sec") if x.get("responsiveness_sec") is not None else 999999,
    ))
    if not ranked:
        return f"No approved counterparty data available for {session_name}."

    top = ranked[0]
    return (
        f"Session {session_name}: {top.get('cp_name')} leads the ranking with "
        f"{top.get('win_count', 0)} best quotes won. "
        f"Average delta vs best = {top.get('avg_delta_best', '—')} and responsiveness = "
        f"{top.get('responsiveness_str', '—')}."
    )


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------
def main():
    if not WEB_DIR.exists():
        print(f"ERROR: Web directory not found: {WEB_DIR}")
        print("Make sure the 'web/' folder exists alongside web_app.py")
        sys.exit(1)

    server = HTTPServer(("0.0.0.0", PORT), DashboardHandler)
    url = f"http://localhost:{PORT}"
    print(f"\n{'='*60}")
    print(f"  RFQ Review Dashboard")
    print(f"  {url}")
    print(f"{'='*60}")
    print(f"  Press Ctrl+C to stop\n")

    try:
        webbrowser.open(url)
    except Exception:
        pass

    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n  Server stopped.")
        server.server_close()


if __name__ == "__main__":
    main()
