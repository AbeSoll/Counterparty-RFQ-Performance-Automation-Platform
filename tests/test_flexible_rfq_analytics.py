"""Phase 6: Executive Analytics, Scoring, and Dashboard Tests for Flexible RFQs."""
from decimal import Decimal
import http.client
import json
from pathlib import Path
import sys
import threading
import unittest
import uuid

if str(Path(__file__).parent) not in sys.path:
    sys.path.insert(0, str(Path(__file__).parent))

from flexible_rfq_helpers import flexible_example
from rfq_platform.application.flexible_comparison import flexible_dashboard_metrics
from rfq_platform.domain.structures import DeliveryPeriod, PutSpreadStructure
import web_app


class TestFlexibleAnalyticsDomain(unittest.TestCase):
    def setUp(self):
        self.session, self.responses = flexible_example()
        self.session["structure_schema_version"] = 2
        self.period = DeliveryPeriod.from_dict(self.session["delivery_periods"][0])
        self.structure = PutSpreadStructure.from_dict(self.session["requested_structures"][0])

    def test_daily_scope_defaults_to_first_structure_and_canonical_rows(self):
        result = flexible_dashboard_metrics(self.session, self.responses, {})
        self.assertIn(result["status"], ("ready", "planning"))
        self.assertEqual(result["structure_schema_version"], 2)
        self.assertTrue(result["requested"])
        self.assertIn("rows", result)
        self.assertTrue(len(result["rows"]) >= 15)  # All canonical panel rows

        # Quoted CP (ANZ) must be marked comparable and Quoted
        anz_row = next((r for r in result["rows"] if r["cp"] == "ANZ"), None)
        self.assertIsNotNone(anz_row)
        self.assertTrue(anz_row["comparable"])
        self.assertEqual(anz_row["source"], "Quoted")
        self.assertIsNotNone(anz_row["premium"])

        # Unquoted CP (ENGIE) must be marked Unavailable
        engie_row = next((r for r in result["rows"] if r["cp"] == "ENGIE"), None)
        self.assertIsNotNone(engie_row)
        self.assertFalse(engie_row["comparable"])
        self.assertEqual(engie_row["source"], "Unavailable")

        # Quality metrics
        q = result["quality"]
        self.assertGreater(q["matched_direct_quotes"], 0)
        self.assertGreater(q["official_response_rate"], 0.0)

    def test_daily_scope_specific_structure_selection(self):
        # Query by structure_id
        target_sid = self.session["requested_structures"][1]["structure_id"]
        result = flexible_dashboard_metrics(self.session, self.responses, {"structure_id": [target_sid]})
        self.assertEqual(result["scope"]["structure_id"], target_sid)

        # Query by tenor and band
        p_label = self.session["delivery_periods"][0]["label"]
        buy = self.session["requested_structures"][0]["buy_put_strike"]
        sell = self.session["requested_structures"][0]["sell_put_strike"]
        pair_str = f"{float(buy):.0f}/{float(sell):.0f}"
        result2 = flexible_dashboard_metrics(self.session, self.responses, {"tenor": [p_label], "band": [pair_str]})
        self.assertEqual(result2["scope"]["tenor"], p_label)

    def test_package_scope_aggregates_panel_rankings_and_matrix(self):
        result = flexible_dashboard_metrics(self.session, self.responses, {"scope": ["package"]})
        self.assertIn(result["status"], ("ready", "planning"))
        self.assertEqual(result["scope"]["mode"], "package")
        self.assertIn("package_stats", result)
        self.assertEqual(result["package_stats"]["total_structures"], len(self.session["requested_structures"]))
        self.assertIn("rankings", result)
        self.assertGreater(len(result["rankings"]), 0)
        self.assertIn("overview_matrix", result)

        # ANZ rankings entry
        anz_rank = next((r for r in result["rankings"] if r["cp_name"] == "ANZ"), None)
        self.assertIsNotNone(anz_rank)
        self.assertGreater(anz_rank["quote_count"], 0)
        self.assertIn("avg_delta_best", anz_rank)
        self.assertIn("rank", anz_rank)

    def test_history_scope_returns_performance_without_pooling_premiums(self):
        result = flexible_dashboard_metrics(self.session, self.responses, {"scope": ["history"]})
        self.assertEqual(result["status"], "ready")
        self.assertGreater(len(result["rows"]), 0)
        self.assertFalse(result['premium_comparable'])
        self.assertTrue(all(r['mean_premium'] is None for r in result['rows']))
        self.assertIn("method_note", result)

    def test_empty_session_handling(self):
        result = flexible_dashboard_metrics({}, {})
        self.assertEqual(result["status"], "empty")
        self.assertEqual(result["rows"], [])


class TestFlexibleAnalyticsHTTP(unittest.TestCase):
    def setUp(self):
        import tempfile
        from session_manager import SessionManager
        self.temp = tempfile.TemporaryDirectory()
        self.manager = SessionManager(
            storage_dir=Path(self.temp.name) / "sessions",
            db_path=Path(self.temp.name) / "db.sqlite",
            write_json_backup=False,
        )
        self.session, self.responses = flexible_example()
        self.session["structure_schema_version"] = 2
        # Patch web_app state
        self.orig_sess = web_app.current_session
        self.orig_approved = web_app.approved_cps
        self.orig_manager = web_app.session_manager
        web_app.session_manager = self.manager
        web_app.current_session = web_app.SessionConfig.from_dict(self.session)
        web_app.approved_cps = self.responses
        # Save into session_manager
        web_app.session_manager.save_session(self.session, self.responses)

        self.server = web_app.ThreadingHTTPServer(("127.0.0.1", 0), web_app.DashboardHandler)
        self.thread = threading.Thread(target=self.server.serve_forever)
        self.thread.daemon = True
        self.thread.start()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=3)
        web_app.current_session = self.orig_sess
        web_app.approved_cps = self.orig_approved
        web_app.session_manager = self.orig_manager
        self.temp.cleanup()

    def request(self, method: str, path: str) -> tuple[int, dict]:
        conn = http.client.HTTPConnection("127.0.0.1", self.server.server_port, timeout=5)
        conn.request(method, path)
        res = conn.getresponse()
        raw = res.read()
        conn.close()
        return res.status, json.loads(raw.decode("utf-8"))

    def test_http_dashboard_daily_structure_scope(self):
        status, data = self.request("GET", "/api/dashboard?scope=daily")
        self.assertEqual(status, 200)
        self.assertEqual(data["structure_schema_version"], 2)
        self.assertIn("rows", data)
        self.assertIn("benchmark", data)
        self.assertIn("quality", data)

    def test_http_dashboard_package_scope(self):
        status, data = self.request("GET", "/api/dashboard?scope=package")
        self.assertEqual(status, 200)
        self.assertEqual(data["structure_schema_version"], 2)
        self.assertEqual(data["scope"]["mode"], "package")
        self.assertIn("package_stats", data)
        self.assertIn("rankings", data)

    def test_regression_bug_b_history_scope_with_empty_session_and_sessions_dict(self):
        # Even when active session has no structures, history scope using sessions_dict must return table data
        sessions_dict = {"s1": {"session": self.session, "approved_cps": self.responses}}
        result = flexible_dashboard_metrics({}, {}, {"scope": "history"}, sessions_dict=sessions_dict)
        self.assertEqual(result["status"], "ready")
        self.assertGreater(len(result["rows"]), 0, "Historical table rows must not be empty")
        self.assertGreater(len(result["structure_choices"]), 0, "Structure choices must be populated")

    def _save_reconciliation_fixture(self):
        from tests.test_manual_reconciliation import fixture, ready
        from tests.test_manual_price_import import synthetic_row
        records, existing = fixture(synthetic_row(kind='Order', price='5'), synthetic_row(cp='CITI', price='6'))
        payload = next(iter(ready(records, existing).values()))
        web_app.current_session = web_app.SessionConfig.from_dict(payload['session'])
        web_app.approved_cps = payload['approved_cps']
        self.manager.save_session(payload['session'], payload['approved_cps'])

    def test_http_reconciliation_is_explicit_and_preserves_pending_order(self):
        from tests.test_manual_reconciliation import DATASET
        self._save_reconciliation_fixture()
        path = '/api/dashboard?scope=history&from=2030-10-01&to=2030-10-01'
        status, normal = self.request('GET', path)
        self.assertEqual(status, 200)
        self.assertNotEqual(normal.get('mode'), 'manual_reconciliation')
        self.assertEqual(len(normal['manual_datasets']), 1)
        status, actual = self.request('GET', path + '&reconcile_source=' + DATASET)
        self.assertEqual(status, 200)
        self.assertEqual(actual['mode'], 'manual_reconciliation')
        self.assertEqual(actual['record_count'], 2)
        self.assertEqual(actual['order_basis_records'], 1)
        self.assertEqual(actual['method']['weighting'], 'equal_per_record')
        saved = self.manager.load_session(web_app.current_session.session_id)
        self.assertEqual(saved['approved_cps']['ANZ']['quotes'][0]['review_status'], 'needs_review')

    def test_http_reconciliation_rejects_daily_unknown_and_duplicate_dataset(self):
        from tests.test_manual_reconciliation import DATASET
        self._save_reconciliation_fixture()
        for path in ('/api/dashboard?scope=daily&reconcile_source=' + DATASET,
            '/api/dashboard?scope=history&from=2030-10-01&to=2030-10-01&reconcile_source=' + 'a'*64,
            '/api/dashboard?scope=history&from=2030-10-01&to=2030-10-01&reconcile_source=' + DATASET + '&reconcile_source=' + DATASET):
            with self.subTest(path=path):
                self.assertEqual(self.request('GET', path)[0], 400)


if __name__ == "__main__":
    unittest.main()
