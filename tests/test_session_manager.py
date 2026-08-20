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
        sessions = self.sm.list_sessions()
        self.assertGreaterEqual(len(sessions), 2)  # Seed sessions 06-Aug and 11-Aug

        aug_sessions = self.sm.get_monthly_sessions("2026-08")
        self.assertIn("20260806-PM", aug_sessions)
        self.assertIn("20260811-AM", aug_sessions)


if __name__ == "__main__":
    unittest.main()
