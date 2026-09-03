"""
tests/test_session_manager.py — Unit tests for SessionManager
"""
import shutil
import tempfile
import unittest
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from session_manager import SessionManager


class TestSessionManager(unittest.TestCase):

    def setUp(self):
        self.temp_dir = Path(tempfile.mkdtemp())
        self.sm = SessionManager(storage_dir=self.temp_dir)

    def tearDown(self):
        shutil.rmtree(self.temp_dir, ignore_errors=True)

    def test_save_and_load_session(self):
        s_data = {
            "session_id": "20260818-01",
            "date": "2026-08-18",
            "exercise_sequence": 1,
            "commodity": "Brent (CO1)",
            "tenors": ["Jan27", "Feb27"],
            "bands": ["-5"],
            "rfq_t": "16:40:00",
            "bbg_benchmarks": {}
        }
        approved = {
            "SCBB/S": {
                "cp_name": "SCBB/S",
                "rfq_a": "16:55:00",
                "quotes": [{"tenor": "Jan27", "band": "-5", "premium": 2.50}]
            }
        }

        path = self.sm.save_session(s_data, approved)
        self.assertTrue(path.exists())

        loaded = self.sm.load_session("20260818-01")
        self.assertIsNotNone(loaded)
        self.assertEqual(loaded["session"]["session_id"], "20260818-01")
        self.assertIn("SCBB/S", loaded["approved_cps"])

    def test_list_and_monthly_sessions(self):
        self.sm.save_session({"session_id": "20260115-01", "date": "2026-01-15"}, {"CITI": {"cp_name": "CITI"}})
        self.sm.save_session({"session_id": "20260806-01", "date": "2026-08-06"}, {"ANZ": {"cp_name": "ANZ"}})
        self.sm.save_session({"session_id": "20260811-01", "date": "2026-08-11"}, {"TOTSA": {"cp_name": "TOTSA"}})
        self.sm.save_session({"session_id": "20260901-01", "date": "2026-09-01"}, {"BNP": {"cp_name": "BNP"}})

        sessions = self.sm.list_sessions()
        self.assertEqual(len(sessions), 4)

        aug_sessions = self.sm.get_monthly_sessions("2026-08")
        self.assertIn("20260806-01", aug_sessions)
        self.assertIn("20260811-01", aug_sessions)

        selected = self.sm.get_monthly_cumulative_metrics(
            "2026-08", selected_session_ids=["20260806-01"]
        )
        self.assertEqual(selected["selected_session_ids"], ["20260806-01"])
        self.assertEqual(
            {row["session_id"] for row in selected["available_sessions"]},
            {"20260806-01", "20260811-01"},
        )

        ytd = self.sm.get_cumulative_metrics(scope="ytd", month_str="2026-08")
        self.assertEqual(ytd["scope"], "ytd")
        self.assertEqual(ytd["date_from"], "2026-01-01")
        self.assertEqual(ytd["date_to"], "2026-08-31")
        self.assertEqual(
            {row["session_id"] for row in ytd["available_sessions"]},
            {"20260115-01", "20260806-01", "20260811-01"},
        )

        custom = self.sm.get_cumulative_metrics(
            scope="custom",
            month_str="2026-09",
            date_from="2026-08-07",
            date_to="2026-09-01",
        )
        self.assertEqual(
            {row["session_id"] for row in custom["available_sessions"]},
            {"20260811-01", "20260901-01"},
        )

    def test_custom_cumulative_range_is_validated(self):
        with self.assertRaisesRegex(ValueError, "on or before"):
            self.sm.get_cumulative_metrics(
                scope="custom",
                month_str="2026-08",
                date_from="2026-08-31",
                date_to="2026-08-01",
            )

    def test_same_date_rfqs_get_distinct_never_reused_sequences(self):
        self.assertEqual(self.sm.next_session_id("2026-08-21"), "20260821-01")
        self.sm.save_session(
            {"session_id": "20260821-01", "date": "2026-08-21", "exercise_sequence": 1},
            {},
        )
        self.assertEqual(self.sm.next_session_id("2026-08-21"), "20260821-02")
        self.sm.save_session(
            {
                "session_id": "20260821-02",
                "date": "2026-08-21",
                "exercise_sequence": 2,
                "commodity": "Updated Brent",
            },
            {},
        )
        self.sm.save_session(
            {"session_id": "20260821-03", "date": "2026-08-21", "exercise_sequence": 3},
            {},
        )
        self.assertEqual(len(self.sm.list_sessions()), 3)
        self.assertEqual(self.sm.load_session("20260821-02")["session"]["commodity"], "Updated Brent")
        self.assertTrue(self.sm.delete_session("20260821-03"))
        self.assertEqual(self.sm.next_session_id("2026-08-21"), "20260821-04")

    def test_legacy_unsuffixed_session_remains_loadable(self):
        self.sm.save_session(
            {"session_id": "20260811", "date": "2026-08-11", "exercise_sequence": 1},
            {},
        )
        self.assertIsNotNone(self.sm.load_session("20260811"))
        self.assertEqual(self.sm.next_session_id("2026-08-11"), "20260811-02")


if __name__ == "__main__":
    unittest.main()
