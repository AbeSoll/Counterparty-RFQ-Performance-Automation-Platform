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

# ---------------------------------------------------------------------------
# Config
# ---------------------------------------------------------------------------
PORT = 8080
WEB_DIR = Path(__file__).resolve().parent / "web"
factory = CPParserFactory()

# In-memory session store (approved quotes)
approved_sessions: list[dict] = []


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
            return self._json_response({
                "sessions": approved_sessions,
            })

        return super().do_GET()

    def do_POST(self):
        path = urlparse(self.path).path

        if path == "/api/parse":
            return self._handle_parse()

        if path == "/api/approve":
            return self._handle_approve()

        if path == "/api/export":
            return self._handle_export()

        self.send_error(404)

    # ------------------------------------------------------------------ #
    # API Handlers
    # ------------------------------------------------------------------ #

    def _handle_parse(self):
        """POST /api/parse  — parse raw CP text."""
        body = self._read_body()
        cp_name  = body.get("cp_name", "")
        raw_text = body.get("raw_text", "")

        if not cp_name or not raw_text.strip():
            return self._json_response(
                {"error": "cp_name and raw_text are required"}, status=400
            )

        result = factory.parse(cp_name, raw_text.strip(), datetime.now())
        return self._json_response(result.to_dict())

    def _handle_approve(self):
        """POST /api/approve  — save approved (possibly edited) quotes."""
        body = self._read_body()
        body["approved_at"] = datetime.now().isoformat()
        approved_sessions.append(body)
        return self._json_response({
            "status": "approved",
            "session_count": len(approved_sessions),
        })

    def _handle_export(self):
        """POST /api/export  — return all approved sessions as downloadable JSON."""
        return self._json_response({
            "sessions": approved_sessions,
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
