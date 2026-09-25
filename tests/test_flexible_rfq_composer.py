"""Unit and API integration tests for Phase 2 RFQ Composer and Multi-Structure Planning."""
import copy
import http.client
import json
import os
from pathlib import Path
import sys
import tempfile
import threading
import unittest
from decimal import Decimal
from http.server import ThreadingHTTPServer
from unittest.mock import patch

if str(Path(__file__).parent) not in sys.path:
    sys.path.insert(0, str(Path(__file__).parent))

from flexible_rfq_helpers import flexible_example, legacy_example
from rfq_platform.application.structure_composer import (
    StructureWorkflowPending,
    build_structure_matrix,
    expand_preset_period,
    normalize_configuration,
    preview_configuration,
    apply_configuration,
    require_legacy_scope,
)
from rfq_platform.domain.structures import DeliveryPeriod, PutSpreadStructure
from session_manager import SessionManager
from cp_parser.models import SessionConfig
import web_app


class TestStructureComposer(unittest.TestCase):
    def setUp(self):
        self.period_q1 = expand_preset_period("Q1'27", period_id="p_q1")
        self.period_1h = expand_preset_period("1H'27", period_id="p_1h")
        self.strike_pairs = [
            {"buy_put_strike": "72", "sell_put_strike": "62"},
            {"buy_put_strike": "72", "sell_put_strike": "65"},
            {"buy_put_strike": "79", "sell_put_strike": "69"},
            {"buy_put_strike": "87", "sell_put_strike": "77"},
        ]

    def test_expand_preset_period_known_presets(self):
        p_q1 = expand_preset_period("Q1'27")
        self.assertEqual(p_q1["delivery_months"], ["2027-01", "2027-02", "2027-03"])
        p_1h = expand_preset_period("1H'27")
        self.assertEqual(p_1h["delivery_months"], ["2027-01", "2027-02", "2027-03", "2027-04", "2027-05", "2027-06"])
        p_cal = expand_preset_period("Cal'27")
        self.assertEqual(len(p_cal["delivery_months"]), 12)

    def test_expand_preset_period_yearless_requires_explicit_delivery_year(self):
        with self.assertRaises(ValueError):
            expand_preset_period("Q1", rfq_date="2026-09-24")
        p = expand_preset_period("Q1", delivery_year=2027)
        self.assertEqual(p["label"], "Q1'27")
        self.assertEqual(p["delivery_months"], ["2027-01", "2027-02", "2027-03"])

    def test_build_structure_matrix_full_and_sparse(self):
        periods = [self.period_q1, self.period_1h]
        # Full 2x4 = 8 structures
        full = build_structure_matrix(periods, self.strike_pairs)
        self.assertEqual(len(full), 8)
        self.assertEqual(len({s["structure_id"] for s in full}), 8)

        # Sparse selection: only 3 structures
        selected = {
            "p_q1|72|62",
            "p_q1|79|69",
            "p_1h|87|77",
        }
        sparse = build_structure_matrix(periods, self.strike_pairs, selected_keys=selected)
        self.assertEqual(len(sparse), 3)
        self.assertTrue({s['structure_id'] for s in sparse} <= {s['structure_id'] for s in full})

    def test_normalize_configuration_validates_and_sorts(self):
        structures = build_structure_matrix([self.period_1h, self.period_q1], self.strike_pairs)
        body = {
            "structure_schema_version": 2,
            "date": "2026-09-24",
            "rfq_t": "16:40:21",
            "commodity": "Brent (CO1)",
            "delivery_periods": [self.period_1h, self.period_q1],
            "requested_structures": structures,
        }
        norm = normalize_configuration(body, "20260924-01", 1)
        self.assertEqual(norm["workflow_status"], "planning")
        # Periods are chronologically sorted (Q1 before 1H)
        self.assertEqual(norm["delivery_periods"][0]["period_id"], "p_q1")
        self.assertEqual(norm["delivery_periods"][1]["period_id"], "p_1h")

    def test_normalize_rejects_unsupported_fields_and_invalid_values(self):
        body = {
            "structure_schema_version": 2,
            "date": "2026-09-24",
            "delivery_periods": [self.period_q1],
            "requested_structures": build_structure_matrix([self.period_q1], [("72", "62")]),
            "malicious_quotes": [{"hack": True}],
        }
        with self.assertRaisesRegex(ValueError, "Unsupported configuration fields"):
            normalize_configuration(body, "20260924-01", 1)

    def test_preview_and_apply_new_session(self):
        structures = build_structure_matrix([self.period_q1], [("72", "62"), ("79", "69")])
        body = {
            "structure_schema_version": 2,
            "date": "2026-09-24",
            "delivery_periods": [self.period_q1],
            "requested_structures": structures,
        }
        preview = preview_configuration(body, "20260924-01", 1, previous=None)
        self.assertEqual(preview["status"], "previewed")
        self.assertTrue(preview["impact"]["can_save"])
        self.assertFalse(preview["impact"]["requires_confirmation"])
        self.assertEqual(len(preview["impact"]["added"]), 2)
        self.assertEqual(len(preview["impact"]["removed"]), 0)

        # Apply configuration
        body["preview_hash"] = preview["preview_hash"]
        session, approved, reason = apply_configuration(preview, body, previous=None)
        self.assertEqual(session["structure_schema_version"], 2)
        self.assertEqual(len(session["requested_structures"]), 2)
        self.assertEqual(approved, {})

    def test_preview_blocks_removal_of_quoted_structure(self):
        structures = build_structure_matrix([self.period_q1], [("72", "62"), ("79", "69")])
        sid_1 = structures[0]["structure_id"]
        sid_2 = structures[1]["structure_id"]
        previous_session = {
            "session": {
                "session_id": "20260924-01",
                "date": "2026-09-24",
                "exercise_sequence": 1,
                "commodity": "Brent (CO1)",
                "structure_schema_version": 2,
                "workflow_status": "planning",
                "delivery_periods": [self.period_q1],
                "requested_structures": structures,
            },
            "approved_cps": {
                "CITI": {
                    "quotes": [{"structure_id": sid_1, "net_premium": "1.79"}]
                }
            },
            "active_revision_id": "rev_001",
        }

        # Try to remove sid_1
        new_structures = [structures[1]]
        body = {
            "structure_schema_version": 2,
            "date": "2026-09-24",
            "delivery_periods": [self.period_q1],
            "requested_structures": new_structures,
        }
        preview = preview_configuration(body, "20260924-01", 1, previous=previous_session)
        self.assertFalse(preview["impact"]["can_save"])
        self.assertIn(sid_1, preview["impact"]["blocked_structure_ids"])

        # Attempting apply should raise
        body["preview_hash"] = preview["preview_hash"]
        with self.assertRaisesRegex(StructureWorkflowPending, "affect saved quote/benchmark evidence"):
            apply_configuration(preview, body, previous=previous_session)

    def test_edit_unquoted_structures_requires_confirmation_and_reason(self):
        structures = build_structure_matrix([self.period_q1], [("72", "62")])
        previous_session = {
            "session": {
                "session_id": "20260924-01",
                "date": "2026-09-24",
                "exercise_sequence": 1,
                "commodity": "Brent (CO1)",
                "structure_schema_version": 2,
                "workflow_status": "planning",
                "delivery_periods": [self.period_q1],
                "requested_structures": structures,
            },
            "approved_cps": {},
            "active_revision_id": "rev_001",
        }
        # Add another structure
        expanded = build_structure_matrix([self.period_q1], [("72", "62"), ("87", "77")])
        body = {
            "structure_schema_version": 2,
            "date": "2026-09-24",
            "delivery_periods": [self.period_q1],
            "requested_structures": expanded,
        }
        preview = preview_configuration(body, "20260924-01", 1, previous=previous_session)
        self.assertTrue(preview["impact"]["can_save"])
        self.assertTrue(preview["impact"]["requires_confirmation"])

        # Apply without reason fails
        body["preview_hash"] = preview["preview_hash"]
        with self.assertRaisesRegex(ValueError, "supply a change reason"):
            apply_configuration(preview, body, previous=previous_session)

        # Apply with confirmation and reason succeeds
        body["impact_confirmed"] = True
        body["change_reason"] = "Added 87/77 put spread for wider coverage"
        sess, _, reason = apply_configuration(preview, body, previous=previous_session)
        self.assertEqual(len(sess["requested_structures"]), 2)
        self.assertEqual(reason, "Added 87/77 put spread for wider coverage")


class TestStructureSessionStorageAndHTTP(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory(prefix="test_rfq_composer_")
        self.addCleanup(self.temp_dir.cleanup)
        self.db_path = Path(self.temp_dir.name) / "test_rfq.db"
        self.manager = SessionManager(
            storage_dir=Path(self.temp_dir.name) / "sessions",
            db_path=self.db_path,
            enable_flexible_structures=True,
        )

    def test_create_and_load_sixteen_structure_session(self):
        periods = [
            expand_preset_period("Q1'27", period_id="p_q1"),
            expand_preset_period("1H'27", period_id="p_1h"),
            expand_preset_period("2H'27", period_id="p_2h"),
            expand_preset_period("Cal'27", period_id="p_cal"),
        ]
        strike_pairs = [
            ("72", "62"),
            ("72", "65"),
            ("79", "69"),
            ("87", "77"),
        ]
        structures = build_structure_matrix(periods, strike_pairs)
        self.assertEqual(len(structures), 16)

        config_body = {
            "structure_schema_version": 2,
            "date": "2026-09-24",
            "rfq_t": "16:40:21",
            "commodity": "Brent (CO1)",
            "delivery_periods": periods,
            "requested_structures": structures,
        }
        preview = preview_configuration(config_body, "20260924-01", 1, previous=None)
        config_body["preview_hash"] = preview["preview_hash"]
        session_dict, approved, reason = apply_configuration(preview, config_body, previous=None)

        self.manager.save_session(session_dict, approved, event_type=reason or "session_created")

        # Load back
        loaded = self.manager.load_session("20260924-01")
        self.assertIsNotNone(loaded)
        sess = loaded["session"]
        self.assertEqual(sess["structure_schema_version"], 2)
        self.assertEqual(sess["workflow_status"], "planning")
        self.assertEqual(len(sess["delivery_periods"]), 4)
        self.assertEqual(len(sess["requested_structures"]), 16)

        # Model wrapper
        model = SessionConfig.from_dict(sess)
        self.assertEqual(model.expected_quote_count, 16)
        self.assertEqual(model.date, "2026-09-24")

    def test_require_legacy_scope_blocks_v2_sessions(self):
        # Create a v2 session
        period = expand_preset_period("Q1'27", period_id="p_q1")
        structures = build_structure_matrix([period], [("72", "62")])
        config_body = {
            "structure_schema_version": 2,
            "date": "2026-09-24",
            "delivery_periods": [period],
            "requested_structures": structures,
        }
        preview = preview_configuration(config_body, "20260924-01", 1)
        config_body["preview_hash"] = preview["preview_hash"]
        session_dict, approved, _ = apply_configuration(preview, config_body)
        self.manager.save_session(session_dict, approved)

        # Monthly sessions call should raise StructureWorkflowPending
        with self.assertRaises(StructureWorkflowPending):
            self.manager.get_monthly_sessions("2026-09")

        # Flexible cumulative metrics are supported now
        cum = self.manager.get_cumulative_metrics(month_str="2026-09")
        self.assertEqual(cum["session_count"], 1)
        self.assertEqual(cum["structure_schema_version"], 2)


class TestStructureEndpointsHTTP(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.manager = SessionManager(
            storage_dir=Path(self.temp.name) / "sessions",
            db_path=Path(self.temp.name) / "rfq.db",
            write_json_backup=False,
            enable_flexible_structures=True,
        )
        self.period = expand_preset_period("Q1'27", period_id="p_q1")
        self.structures = build_structure_matrix([self.period], [("72", "62"), ("79", "69")])
        self.v2_config = {
            "structure_schema_version": 2,
            "date": "2026-09-24",
            "rfq_t": "16:40:00",
            "commodity": "Brent (CO1)",
            "delivery_periods": [self.period],
            "requested_structures": self.structures,
        }
        preview = preview_configuration(self.v2_config, "20260924-01", 1)
        self.v2_config["preview_hash"] = preview["preview_hash"]
        session_dict, approved, _ = apply_configuration(preview, self.v2_config)
        self.manager.save_session(session_dict, approved)

        names = ("session_manager", "current_session", "approved_cps", "bbg_previews", "bbg_screen_jobs")
        self.originals = {name: getattr(web_app, name) for name in names}
        web_app.session_manager = self.manager
        web_app.current_session = SessionConfig.from_dict(session_dict)
        web_app.approved_cps = {}
        web_app.bbg_previews = web_app.ParseDraftStore(900)
        web_app.bbg_screen_jobs = web_app.ParseDraftStore(4 * 60 * 60)

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), web_app.DashboardHandler)
        self.thread = threading.Thread(
            target=self.server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True
        )
        self.thread.start()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(3)
        for name, value in self.originals.items():
            setattr(web_app, name, value)
        self.temp.cleanup()

    def request(self, method: str, path: str, body: dict | None = None) -> tuple[int, dict]:
        conn = http.client.HTTPConnection("127.0.0.1", self.server.server_port, timeout=15)
        headers = {"Content-Type": "application/json"} if body is not None else {}
        payload = json.dumps(body) if body is not None else None
        conn.request(method, path, body=payload, headers=headers)
        res = conn.getresponse()
        raw = res.read()
        conn.close()
        try:
            data = raw.decode("utf-8")
            return res.status, json.loads(data)
        except Exception:
            return res.status, {"raw_bytes": len(raw)}

    def test_preview_endpoint(self):
        status, data = self.request("POST", "/api/rfq-structures/preview", {
            "structure_schema_version": 2,
            "date": "2026-09-25",
            "delivery_periods": [self.period],
            "requested_structures": self.structures,
            "creating": True,
        })
        self.assertEqual(status, 200)
        self.assertEqual(data["status"], "previewed")
        self.assertIn("preview_hash", data)
        self.assertEqual(data["structure_count"], 2)

    def test_new_session_endpoint_with_v2(self):
        status, data = self.request("POST", "/api/sessions/new", {
            "structure_schema_version": 2,
            "date": "2026-09-25",
            "rfq_t": "15:30:00",
            "delivery_periods": [self.period],
            "requested_structures": self.structures,
        })
        self.assertEqual(status, 200)
        self.assertEqual(data["status"], "created")
        self.assertEqual(data["workflow_status"], "planning")
        self.assertEqual(data["session"]["expected_quote_count"], 2)

    def test_downstream_endpoints_are_guarded(self):
        # Phase 3 requires revision-bound parsing, not the former planning guard.
        status, data = self.request("POST", "/api/parse", {
            "cp_name": "CITI", "raw_text": "Sample text", "rfq_a": "16:45:00"
        })
        self.assertEqual(status, 409)
        self.assertEqual(data["code"], "RFQ_CONFLICT")

        # Approval also requires a valid revision/draft.
        status, data = self.request("POST", "/api/approve", {
            "cp_name": "CITI", "parse_id": "dummy"
        })
        self.assertEqual(status, 409)
        self.assertEqual(data["code"], "RFQ_CONFLICT")

        # 3. BBG benchmark requires revision tokens
        status, data = self.request("POST", "/api/bbg-benchmark", {
            "benchmarks": {}
        })
        self.assertEqual(status, 409)
        self.assertEqual(data["code"], "RFQ_CONFLICT")

        # 4. BBG screen job requires revision tokens
        status, data = self.request("POST", "/api/bbg-screen-job", {
            "session_id": "20260924-01"
        })
        self.assertEqual(status, 409)
        self.assertEqual(data["code"], "RFQ_CONFLICT")

        # 5. Summary reports comparison ready
        status, data = self.request("GET", "/api/summary")
        self.assertEqual(status, 200)
        self.assertEqual(data["status"], "ready")
        self.assertEqual(data["structure_schema_version"], 2)

        # 6. Dashboard reports planning
        status, data = self.request("GET", "/api/dashboard")
        self.assertEqual(status, 200)
        self.assertEqual(data["status"], "planning")

        # 7. Excel export is active in Phase 6
        status, data = self.request("POST", "/api/export-excel?session_id=20260924-01")
        self.assertEqual(status, 200)


if __name__ == "__main__":
    unittest.main()
