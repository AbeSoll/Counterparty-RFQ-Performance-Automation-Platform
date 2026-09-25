"""Comprehensive tests for Flexible Cumulative Analysis and Standard Parity."""
import copy
import http.client
import json
import pathlib
import sys
import tempfile
import threading
import unittest
from decimal import Decimal
from http.server import ThreadingHTTPServer

if str(pathlib.Path(__file__).parent) not in sys.path:
    sys.path.insert(0, str(pathlib.Path(__file__).parent))

from cp_parser.models import SessionConfig
from flexible_rfq_helpers import flexible_example
from rfq_platform.application.flexible_history import calculate_flexible_cumulative, flexible_history
from rfq_platform.application.structure_composer import (
    apply_configuration,
    build_structure_matrix,
    expand_preset_period,
    preview_configuration,
)
from session_manager import SessionManager
import web_app


class TestFlexibleCumulativeParity(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.storage = pathlib.Path(self.temp.name) / "sessions"
        self.db_path = pathlib.Path(self.temp.name) / "rfq.db"
        self.manager = SessionManager(
            self.storage, self.db_path, enable_flexible_structures=True
        )

        # Build two flexible sessions in Sep 2026
        # Session 1: 2026-09-23
        self.session1, self.approved1 = flexible_example()
        self.session1["session_id"] = "20260923-01"
        self.session1["date"] = "2026-09-23"
        self.session1["structure_schema_version"] = 2
        # Add a second active CP (CITI) and third (MSCG) to have active rankings
        citi_quotes = [dict(q, buy_leg_premium=str(Decimal(q["buy_leg_premium"]) + Decimal("0.05")), calculated_net=str(Decimal(q["net_premium"]) + Decimal("0.05")), net_premium=str(Decimal(q["net_premium"]) + Decimal("0.05"))) for q in self.approved1["ANZ"]["quotes"]]
        mscg_quotes = [dict(q, buy_leg_premium=str(Decimal(q["buy_leg_premium"]) + Decimal("0.10")), calculated_net=str(Decimal(q["net_premium"]) + Decimal("0.10")), net_premium=str(Decimal(q["net_premium"]) + Decimal("0.10"))) for q in self.approved1["ANZ"]["quotes"]]
        self.approved1["CITI"] = dict(cp_name="CITI", quotes=citi_quotes, received_at="2030-09-24T16:12:00+08:00")
        self.approved1["MSCG"] = dict(cp_name="MSCG", quotes=mscg_quotes, received_at="2030-09-24T16:13:00+08:00")
        self.manager.save_session(self.session1, self.approved1)

        # Session 2: 2026-09-24
        self.session2, self.approved2 = flexible_example()
        self.session2["session_id"] = "20260924-01"
        self.session2["date"] = "2026-09-24"
        self.session2["structure_schema_version"] = 2
        self.approved2["CITI"] = dict(cp_name="CITI", quotes=citi_quotes, received_at="2030-09-24T16:12:00+08:00")
        self.approved2["MSCG"] = dict(cp_name="MSCG", quotes=mscg_quotes, received_at="2030-09-24T16:13:00+08:00")
        self.manager.save_session(self.session2, self.approved2)

    def tearDown(self):
        self.temp.cleanup()

    def test_flexible_cumulative_metrics_structure(self):
        """Verify that calculate_flexible_cumulative matches the Standard Cumulative contract."""
        cum = self.manager.get_cumulative_metrics(month_str="2026-09")

        # Top level keys
        self.assertEqual(cum["structure_schema_version"], 2)
        self.assertEqual(cum["session_count"], 2)
        self.assertEqual(cum["month"], "2026-09")
        self.assertIn("period_label", cum)
        self.assertIn("rankings", cum)
        self.assertIn("summary", cum)
        self.assertIn("sessions", cum)
        self.assertIn("available_sessions", cum)
        self.assertIn("structure_choices", cum)
        self.assertIn("performance_tier_policy", cum)
        self.assertIn("analysis_scope", cum)

        # Check available_sessions
        self.assertEqual(len(cum["available_sessions"]), 2)
        s0 = cum["available_sessions"][0]
        self.assertEqual(s0["session_id"], "20260923-01")
        self.assertTrue(s0["is_flexible"])
        self.assertGreater(s0["approved_count"], 0)

        # Check summary metrics parity
        sm = cum["summary"]
        self.assertEqual(sm["total_sessions"], 2)
        self.assertGreater(sm["total_structures"], 0)
        self.assertGreater(sm["active_cps_count"], 0)
        self.assertIn("avg_market_delta_bbg", sm)
        self.assertIn("avg_market_speed_mins", sm)
        self.assertIn("market_delta_sum", sm)
        self.assertIn("market_delta_observation_count", sm)
        self.assertIn("market_speed_total_mins", sm)
        self.assertIn("market_speed_observation_count", sm)

        # Check CP rankings rows parity with standard
        rankings = cum["rankings"]
        self.assertGreater(len(rankings), 0)
        top_cp = rankings[0]
        self.assertIn("cp_name", top_cp)
        self.assertIn("isda_category", top_cp)
        self.assertIn("rank", top_cp)
        self.assertIn("weighted_score", top_cp)
        self.assertIn("performance_tier", top_cp)
        self.assertIn("rank_bbg", top_cp)
        self.assertIn("rank_best", top_cp)
        self.assertIn("rank_best_quotes", top_cp)
        self.assertIn("rank_resp", top_cp)
        self.assertIn("rank_insight", top_cp)
        self.assertIn("win_rate_pct", top_cp)
        self.assertIn("coverage_pct", top_cp)
        self.assertIn("avg_delta_bbg", top_cp)
        self.assertIn("avg_delta_best", top_cp)
        self.assertIn("avg_speed_minutes", top_cp)

        # Check sessions matrix rows
        sess_rows = cum["sessions"]
        self.assertEqual(len(sess_rows), 2)
        self.assertIn("cp_metrics", sess_rows[0])
        cp_m = sess_rows[0]["cp_metrics"]
        first_cp = next(iter(cp_m.values()))
        self.assertIn("avg_delta_bbg", first_cp)
        self.assertIn("avg_delta_best", first_cp)
        self.assertIn("raw_avg_delta_bbg", first_cp)
        self.assertIn("raw_avg_delta_best", first_cp)
        self.assertIn("isda_category", first_cp)
        self.assertIn("speed_minutes", first_cp)
        self.assertIn("win_count", first_cp)
        self.assertIn("quote_count", first_cp)
        self.assertIn("requested_structures", sess_rows[0])

    def test_flexible_cumulative_with_specific_structure_filter(self):
        """Selecting an exact economic structure calculates metrics scoped to that structure."""
        cum_all = self.manager.get_cumulative_metrics(month_str="2026-09")
        choices = cum_all["structure_choices"]
        self.assertGreater(len(choices), 0)
        target_choice = choices[0]
        target_key = target_choice["key"]

        cum_struct = self.manager.get_cumulative_metrics(
            month_str="2026-09", structure_key=target_key
        )
        self.assertEqual(cum_struct["selected_structure_key"], target_key)
        self.assertEqual(cum_struct["session_count"], 2)
        self.assertGreater(len(cum_struct["rankings"]), 0)

    def test_flexible_cumulative_counterparty_exclusion(self):
        """Hiding a CP recalculates rankings immediately without the excluded CP."""
        cum_full = self.manager.get_cumulative_metrics(month_str="2026-09")
        full_cps = [r["cp_name"] for r in cum_full["rankings"]]
        excluded_target = full_cps[0]

        cum_filtered = self.manager.get_cumulative_metrics(
            month_str="2026-09", excluded_cps=[excluded_target]
        )
        filtered_cps = [r["cp_name"] for r in cum_filtered["rankings"]]
        self.assertNotIn(excluded_target, filtered_cps)
        self.assertEqual(len(filtered_cps), len(full_cps) - 1)
        # Active CPs must be contiguous starting from 1
        active_ranks = [r["rank"] for r in cum_filtered["rankings"] if r["has_activity"]]
        self.assertEqual(active_ranks, [1, 2])

    def test_flexible_cumulative_selected_session_subset(self):
        """Selecting only one session filters the cumulative analysis to that session."""
        cum = self.manager.get_cumulative_metrics(
            month_str="2026-09", selected_session_ids=["20260924-01"]
        )
        self.assertEqual(cum["session_count"], 1)
        self.assertEqual(cum["selected_session_ids"], ["20260924-01"])
        # All available sessions in month remain in available_sessions
        self.assertEqual(len(cum["available_sessions"]), 2)


class TestFlexibleCumulativeHTTP(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.storage = pathlib.Path(self.temp.name) / "sessions"
        self.db_path = pathlib.Path(self.temp.name) / "rfq.db"
        self.manager = SessionManager(
            self.storage, self.db_path, enable_flexible_structures=True
        )

        self.session, self.approved = flexible_example()
        self.session["session_id"] = "20260924-01"
        self.session["date"] = "2026-09-24"
        self.session["structure_schema_version"] = 2
        self.manager.save_session(self.session, self.approved)

        names = ("session_manager", "current_session", "approved_cps")
        self.originals = {name: getattr(web_app, name) for name in names}
        web_app.session_manager = self.manager
        web_app.current_session = SessionConfig.from_dict(self.session)
        web_app.approved_cps = self.approved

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

    def request(self, method: str, path: str) -> tuple[int, dict]:
        conn = http.client.HTTPConnection("127.0.0.1", self.server.server_port, timeout=10)
        conn.request(method, path)
        res = conn.getresponse()
        raw = res.read()
        conn.close()
        return res.status, json.loads(raw.decode("utf-8"))

    def test_get_monthly_summary_http_flexible(self):
        status, data = self.request("GET", "/api/monthly-summary?scope=monthly&month=2026-09")
        self.assertEqual(status, 200)
        self.assertEqual(data["structure_schema_version"], 2)
        self.assertEqual(data["session_count"], 1)
        self.assertIn("rankings", data)
        self.assertIn("summary", data)
        self.assertIn("structure_choices", data)

    def test_get_monthly_summary_http_with_structure_key(self):
        status, data = self.request("GET", "/api/monthly-summary?scope=monthly&month=2026-09")
        self.assertEqual(status, 200)
        choice_key = data["structure_choices"][0]["key"]

        status2, data2 = self.request(
            "GET", f"/api/monthly-summary?scope=monthly&month=2026-09&structure_key={choice_key}"
        )
        self.assertEqual(status2, 200)
        self.assertEqual(data2["selected_structure_key"], choice_key)


if __name__ == "__main__":
    unittest.main()
