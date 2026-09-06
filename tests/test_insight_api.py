"""HTTP integration tests for the R4 Insight API contract."""

import http.client
import json
import shutil
import tempfile
import threading
import unittest
from http.server import ThreadingHTTPServer
from pathlib import Path

import web_app
from cp_parser.models import SessionConfig
from session_manager import SessionManager


class TestInsightAPI(unittest.TestCase):
    def setUp(self):
        self.temp_dir = Path(tempfile.mkdtemp())
        self.manager = SessionManager(
            storage_dir=self.temp_dir,
            write_json_backup=False,
        )
        self.source_session = {
            "session_id": "20260821-01",
            "date": "2026-08-21",
            "exercise_sequence": 1,
            "commodity": "Brent (CO1)",
            "rfq_t": "10:00:00",
            "tenor_band_pairs": [{"tenor": "Jan27", "band": "-5"}],
            "bbg_benchmarks": {"Jan27|-5": {"premium": 1.0}},
        }
        self.source_approved = {
            "CITI": {
                "cp_name": "CITI",
                "rfq_a": "10:01:00",
                "quotes": [
                    {"tenor": "Jan27", "band": "-5", "premium": 1.0}
                ],
            }
        }
        self.manager.save_session(self.source_session, self.source_approved)
        self.manager.save_insight_scores(
            "20260821-01",
            {"CITI": {"score": 4.0, "rationale": "Source insight"}},
            rated_by="source-user",
        )

        self.original_manager = web_app.session_manager
        self.original_session = web_app.current_session
        self.original_approved = web_app.approved_cps
        web_app.session_manager = self.manager
        web_app.current_session = SessionConfig.from_dict(self.source_session)
        web_app.approved_cps = self.source_approved

        self.server = ThreadingHTTPServer(
            ("127.0.0.1", 0),
            web_app.DashboardHandler,
        )
        self.server_thread = threading.Thread(
            target=self.server.serve_forever,
            kwargs={"poll_interval": 0.01},
            daemon=True,
        )
        self.server_thread.start()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.server_thread.join(timeout=5)
        web_app.session_manager = self.original_manager
        web_app.current_session = self.original_session
        web_app.approved_cps = self.original_approved
        shutil.rmtree(self.temp_dir, ignore_errors=True)

    def request(self, method, path, payload=None):
        if method=='POST' and path in web_app.REVISION_MUTATIONS:
            payload=dict(payload or {})
            sid=payload.get('session_id') or web_app.current_session.session_id
            stored=self.manager.load_session(sid)
            payload.update(session_id=sid,expected_revision_id=(stored or {}).get('active_revision_id'),expected_row_version=(stored or {}).get('row_version',0))
        connection = http.client.HTTPConnection(
            "127.0.0.1",
            self.server.server_address[1],
            timeout=5,
        )
        body = json.dumps(payload).encode("utf-8") if payload is not None else None
        headers = {"Content-Type": "application/json"} if body is not None else {}
        try:
            connection.request(method, path, body=body, headers=headers)
            response = connection.getresponse()
            data = json.loads(response.read().decode("utf-8"))
            return response.status, data
        finally:
            connection.close()

    def create_target_session(self):
        status, payload = self.request(
            "POST",
            "/api/sessions/new",
            {
                "date": "2026-08-22",
                "commodity": "Brent (CO1)",
                "rfq_t": "10:00:00",
                "tenor_band_pairs": [{"tenor": "Jan27", "band": "-5"}],
            },
        )
        self.assertEqual(status, 200)
        self.assertEqual(payload["status"], "created")
        self.assertEqual(payload["session"]["session_id"], "20260822-01")
        return payload

    def test_new_session_inherits_and_get_exposes_provenance(self):
        created = self.create_target_session()
        inherited = created["insight"]["ratings"]["CITI"]
        self.assertEqual(inherited["score"], 4.0)
        self.assertEqual(inherited["source_type"], "inherited")
        self.assertEqual(inherited["source_session_id"], "20260821-01")

        status, payload = self.request(
            "GET", "/api/insight-ratings?session_id=20260822-01"
        )
        self.assertEqual(status, 200)
        self.assertEqual(payload["rating_count"], 1)
        self.assertEqual(payload["ratings"]["CITI"], inherited)
        self.assertEqual(payload["ranking_policy_version"], "r4-weighted-ranks-v1")

    def test_override_validation_reset_and_daily_summary_integration(self):
        created = self.create_target_session()

        status, payload = self.request(
            "POST",
            "/api/insight-ratings",
            {"session_id": "20260822-01", "ratings": {"CITI": 2.0}},
        )
        self.assertEqual(status, 400)
        self.assertIn("Rationale is required", payload["error"])

        status, payload = self.request(
            "POST",
            "/api/insight-ratings",
            {
                "session_id": "20260822-01",
                "rated_by": "override-user",
                "ratings": {
                    "CITI": {
                        "score": 2.0,
                        "rationale": "Session-specific view",
                    }
                },
            },
        )
        self.assertEqual(status, 200)
        self.assertEqual(payload["status"], "saved")
        self.assertEqual(payload["ratings"]["CITI"]["source_type"], "override")

        status, payload = self.request(
            "POST",
            "/api/insight-ratings/reset",
            {"session_id": "20260822-01", "cp_codes": ["CITI"]},
        )
        self.assertEqual(status, 200)
        self.assertEqual(payload["status"], "reset")
        self.assertEqual(payload["ratings"]["CITI"]["score"], 4.0)
        self.assertEqual(payload["ratings"]["CITI"]["source_type"], "inherited")

        target_session = created["session"]
        web_app.current_session = SessionConfig.from_dict(target_session)
        web_app.approved_cps = self.source_approved
        self.manager.save_session(target_session, self.source_approved)

        status, summary = self.request("GET", "/api/summary")
        self.assertEqual(status, 200)
        row = summary["cp_summaries"][0]
        self.assertEqual(row["cp_name"], "CITI")
        self.assertEqual(row["insight_score"], 4.0)
        self.assertEqual(row["rank_insight"], 1)
        self.assertEqual(summary["ranking_status"], "official")

    def test_insight_endpoints_validate_session_and_reset_payload(self):
        status, payload = self.request(
            "GET", "/api/insight-ratings?session_id=missing"
        )
        self.assertEqual(status, 404)
        self.assertIn("not found", payload["error"])

        status, payload = self.request(
            "POST",
            "/api/insight-ratings/reset",
            {"session_id": "20260821-01", "cp_codes": []},
        )
        self.assertEqual(status, 400)
        self.assertIn("non-empty array", payload["error"])


if __name__ == "__main__":
    unittest.main()
