"""Persistence regression tests for the normalized SQLite source of truth."""

import json
import shutil
import sqlite3
import tempfile
import unittest
from pathlib import Path

from session_manager import SessionManager


class TestSQLitePersistence(unittest.TestCase):
    def setUp(self):
        self.temp_dir = Path(tempfile.mkdtemp())
        self.manager = SessionManager(
            storage_dir=self.temp_dir,
            write_json_backup=False,
        )
        self.session = {
            "session_id": "20260821-AM",
            "date": "2026-08-21",
            "session_type": "AM",
            "commodity": "Brent (CO1)",
            "rfq_t": "16:40:00",
            "tenors": ["Jan27"],
            "bands": ["-5"],
            "bbg_benchmarks": {
                "Jan27|-5": {"premium": 2.5, "timestamp": "16:35:00"}
            },
        }
        self.approved = {
            "CITI": {
                "cp_name": "CITI",
                "rfq_a": "2026-08-21T16:45:00",
                "quotes": [
                    {"tenor": "Jan27", "band": "-5", "premium": 2.45}
                ],
            }
        }

    def tearDown(self):
        shutil.rmtree(self.temp_dir, ignore_errors=True)

    def test_transaction_writes_normalized_rows_and_audit_event(self):
        self.manager.save_session(self.session, self.approved)
        connection = sqlite3.connect(self.manager.db_path)
        try:
            self.assertEqual(
                connection.execute("SELECT COUNT(*) FROM rfq_sessions").fetchone()[0], 1
            )
            self.assertEqual(
                connection.execute("SELECT COUNT(*) FROM bbg_benchmarks").fetchone()[0], 1
            )
            self.assertEqual(
                connection.execute("SELECT COUNT(*) FROM cp_responses").fetchone()[0], 1
            )
            self.assertEqual(
                connection.execute("SELECT COUNT(*) FROM cp_quotes").fetchone()[0], 1
            )
            event = connection.execute(
                "SELECT event_type,payload_json FROM audit_events"
            ).fetchone()
        finally:
            connection.close()
        self.assertEqual(event[0], "session_saved")
        self.assertEqual(json.loads(event[1])["approved_count"], 1)

    def test_soft_delete_and_fo_insight_validation(self):
        self.manager.save_session(self.session, self.approved)
        self.manager.save_insight_scores(
            "20260821-AM",
            {"CITI": {"score": 4.5, "rationale": "Useful colour"}},
            rated_by="tester",
        )
        metrics = self.manager.get_monthly_cumulative_metrics("2026-08")
        citi = next(row for row in metrics["rankings"] if row["cp_name"] == "CITI")
        self.assertEqual(citi["insight_score"], 4.5)
        self.assertEqual(metrics["ranking_status"], "official")

        with self.assertRaisesRegex(ValueError, "between 0 and 5"):
            self.manager.save_insight_scores("20260821-AM", {"CITI": 6})

        self.assertTrue(self.manager.delete_session("20260821-AM"))
        self.assertIsNone(self.manager.load_session("20260821-AM"))
        connection = sqlite3.connect(self.manager.db_path)
        try:
            deleted_at = connection.execute(
                "SELECT deleted_at FROM rfq_sessions WHERE session_id='20260821-AM'"
            ).fetchone()[0]
            deleted_events = connection.execute(
                "SELECT COUNT(*) FROM audit_events WHERE event_type='session_deleted'"
            ).fetchone()[0]
        finally:
            connection.close()
        self.assertTrue(deleted_at)
        self.assertEqual(deleted_events, 1)


if __name__ == "__main__":
    unittest.main()
