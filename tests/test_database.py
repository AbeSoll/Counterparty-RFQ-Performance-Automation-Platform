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
            "session_id": "20260821-01",
            "date": "2026-08-21",
            "exercise_sequence": 1,
            "commodity": "Brent (CO1)",
            "rfq_t": "16:40:00",
            "tenors": ["Jan27"],
            "bands": ["-5"],
            "bbg_benchmarks": {
                "Jan27|-5": {
                    "premium": 2.5,
                    "timestamp": "16:35:00",
                    "dealer": "AM",
                }
            },
            "source_workbook": "master.xlsx",
            "source_sheet_name": "21_Aug_26",
            # Legacy fields must be accepted but removed from active storage.
            "dealer_by_structure": {"Jan27|-5": "AM"},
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
            benchmark_columns = {
                row[1] for row in connection.execute("PRAGMA table_info(bbg_benchmarks)")
            }
            self.assertNotIn("dealer_code", benchmark_columns)
            session_json = connection.execute(
                "SELECT session_json FROM rfq_sessions"
            ).fetchone()[0]
            self.assertNotIn("dealer", session_json.lower())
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
        resolution = self.manager.resolve_excel_import(
            "2026-08-21", 1, "master.xlsx", "21_Aug_26"
        )
        self.assertEqual(resolution["session_id"], "20260821-01")
        self.assertTrue(resolution["exists"])

    def test_soft_delete_and_fo_insight_validation(self):
        self.manager.save_session(self.session, self.approved)
        self.manager.save_insight_scores(
            "20260821-01",
            {"CITI": {"score": 4.5, "rationale": "Useful colour"}},
            rated_by="tester",
        )
        metrics = self.manager.get_monthly_cumulative_metrics("2026-08")
        citi = next(row for row in metrics["rankings"] if row["cp_name"] == "CITI")
        self.assertEqual(citi["insight_score"], 4.5)
        self.assertEqual(metrics["ranking_status"], "official")

        with self.assertRaisesRegex(ValueError, "between 0 and 5"):
            self.manager.save_insight_scores("20260821-01", {"CITI": 6})

        self.assertTrue(self.manager.delete_session("20260821-01"))
        self.assertIsNone(self.manager.load_session("20260821-01"))
        connection = sqlite3.connect(self.manager.db_path)
        try:
            deleted_at = connection.execute(
                "SELECT deleted_at FROM rfq_sessions WHERE session_id='20260821-01'"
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
