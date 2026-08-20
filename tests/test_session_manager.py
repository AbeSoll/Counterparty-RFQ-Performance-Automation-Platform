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
            "session_id": "20260818-AM",
            "date": "2026-08-18",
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

        loaded = self.sm.load_session("20260818-AM")
        self.assertIsNotNone(loaded)
        self.assertEqual(loaded["session"]["session_id"], "20260818-AM")
        self.assertIn("SCBB/S", loaded["approved_cps"])

    def test_list_and_monthly_sessions(self):
        self.sm.save_session({"session_id": "20260806-AM", "date": "2026-08-06"}, {"ANZ": {"cp_name": "ANZ"}})
        self.sm.save_session({"session_id": "20260811-AM", "date": "2026-08-11"}, {"TOTSA": {"cp_name": "TOTSA"}})

        sessions = self.sm.list_sessions()
        self.assertEqual(len(sessions), 2)

        aug_sessions = self.sm.get_monthly_sessions("2026-08")
        self.assertIn("20260806-AM", aug_sessions)
        self.assertIn("20260811-AM", aug_sessions)

        selected = self.sm.get_monthly_cumulative_metrics(
            "2026-08", selected_session_ids=["20260806-AM"]
        )
        self.assertEqual(selected["selected_session_ids"], ["20260806-AM"])
        self.assertEqual(
            {row["session_id"] for row in selected["available_sessions"]},
            {"20260806-AM", "20260811-AM"},
        )

    def test_session_identity_supports_am_pm_and_repeated_slots(self):
        self.assertEqual(self.sm.next_session_id("2026-08-21", "AM"), "20260821-AM")
        self.sm.save_session(
            {"session_id": "20260821-AM", "date": "2026-08-21", "session_type": "AM"},
            {},
        )
        self.assertEqual(self.sm.next_session_id("2026-08-21", "PM"), "20260821-PM")
        self.assertEqual(self.sm.next_session_id("2026-08-21", "AM"), "20260821-AM-2")


if __name__ == "__main__":
    unittest.main()
