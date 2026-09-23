"""Persistence regression tests for the normalized SQLite source of truth."""

import json
import shutil
import sqlite3
import tempfile
import unittest
from pathlib import Path

from session_manager import SessionManager
from database import SQLiteSessionRepository, LegacySQLiteSessionRepository, SCHEMA_VERSION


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
                connection.execute("SELECT COUNT(*) FROM revision_benchmarks").fetchone()[0], 1
            )
            benchmark_columns = {
                row[1] for row in connection.execute("PRAGMA table_info(bbg_benchmarks)")
            }
            self.assertNotIn("dealer_code", benchmark_columns)
            self.assertIn("upper_avg_vol", benchmark_columns)
            self.assertIn("lower_avg_vol", benchmark_columns)
            session_json = connection.execute(
                "SELECT session_json FROM rfq_sessions"
            ).fetchone()[0]
            self.assertNotIn("dealer", session_json.lower())
            self.assertEqual(
                connection.execute("SELECT COUNT(*) FROM revision_responses").fetchone()[0], 1
            )
            self.assertEqual(
                connection.execute("SELECT COUNT(*) FROM revision_quotes").fetchone()[0], 1
            )
            event = connection.execute(
                "SELECT event_type,payload_json FROM audit_events WHERE event_type='session_saved'"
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

        self.manager.save_insight_scores("20260821-01", {"CITI": 6.125})
        self.assertEqual(
            self.manager.load_insight_scores("20260821-01")["CITI"]["score"],
            6.125,
        )
        with self.assertRaisesRegex(ValueError, "finite number"):
            self.manager.save_insight_scores("20260821-01", {"CITI": float("inf")})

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

    def test_schema_supports_multiple_active_sessions_per_date(self):
        self.manager.save_session(self.session, self.approved)
        second = dict(self.session)
        second.update({
            "session_id": "20260821-02",
            "exercise_sequence": 2,
            "source_workbook": "",
            "source_sheet_name": "",
        })
        self.manager.save_session(second, {})

        connection = sqlite3.connect(self.manager.db_path)
        try:
            rows = connection.execute(
                "SELECT session_id,exercise_sequence FROM rfq_sessions "
                "WHERE exercise_date='2026-08-21' ORDER BY exercise_sequence"
            ).fetchall()
            version = connection.execute(
                "SELECT value FROM schema_metadata WHERE key='schema_version'"
            ).fetchone()[0]
            indexes = {row[1] for row in connection.execute("PRAGMA index_list(rfq_sessions)")}
        finally:
            connection.close()

        self.assertEqual(rows, [("20260821-01", 1), ("20260821-02", 2)])
        self.assertEqual(version, str(SCHEMA_VERSION))
        self.assertIn("idx_rfq_sessions_date_sequence", indexes)
        self.assertNotIn("idx_rfq_sessions_one_active_date", indexes)

    def test_v5_insight_rows_migrate_with_manual_provenance(self):
        legacy_path=self.temp_dir/'v5.db'
        legacy=LegacySQLiteSessionRepository(legacy_path)
        legacy.save(self.session,self.approved)
        legacy.save_insight_scores(
            "20260821-01",
            {"CITI": {"score": 4.0, "rationale": "Legacy rating"}},
            rated_by="legacy-user",
        )

        connection = sqlite3.connect(legacy_path)
        try:
            connection.executescript(
                """
                ALTER TABLE fo_insight_ratings RENAME TO fo_insight_ratings_v6;
                CREATE TABLE fo_insight_ratings (
                    session_id TEXT NOT NULL,
                    cp_code TEXT NOT NULL,
                    score TEXT NOT NULL,
                    rationale TEXT,
                    rated_by TEXT,
                    rated_at TEXT NOT NULL,
                    PRIMARY KEY (session_id, cp_code),
                    FOREIGN KEY (session_id) REFERENCES rfq_sessions(session_id) ON DELETE CASCADE,
                    FOREIGN KEY (cp_code) REFERENCES counterparties(code)
                );
                INSERT INTO fo_insight_ratings(
                    session_id, cp_code, score, rationale, rated_by, rated_at
                )
                SELECT session_id, cp_code, score, rationale, rated_by, rated_at
                FROM fo_insight_ratings_v6;
                DROP TABLE fo_insight_ratings_v6;
                UPDATE schema_metadata SET value='5' WHERE key='schema_version';
                """
            )
        finally:
            connection.close()

        repository = SQLiteSessionRepository(legacy_path)
        rating = repository.load_insight_scores("20260821-01")["CITI"]
        self.assertEqual(rating["score"], 4.0)
        self.assertEqual(rating["rationale"], "Legacy rating")
        self.assertEqual(rating["source_type"], "manual")
        self.assertIsNone(rating["source_session_id"])
        self.assertIsNone(rating["inherited_at"])

        # Re-initialising an already migrated database must be idempotent.
        SQLiteSessionRepository(legacy_path)
        connection = sqlite3.connect(legacy_path)
        try:
            version = connection.execute(
                "SELECT value FROM schema_metadata WHERE key='schema_version'"
            ).fetchone()[0]
            columns = {
                row[1]
                for row in connection.execute("PRAGMA table_info(fo_insight_ratings)")
            }
        finally:
            connection.close()
        self.assertEqual(version, str(SCHEMA_VERSION))
        self.assertTrue(
            {"source_type", "source_session_id", "inherited_at"}.issubset(columns)
        )

    def test_session_and_inherited_insights_are_one_transaction(self):
        self.manager.save_session(self.session, self.approved)
        self.manager.save_insight_scores("20260821-01", {"CITI": 4.0})

        connection = sqlite3.connect(self.manager.db_path)
        try:
            connection.execute(
                """
                CREATE TRIGGER reject_inherited_insight
                BEFORE INSERT ON revision_insights
                WHEN NEW.source_kind='inherited'
                BEGIN
                    SELECT RAISE(ABORT, 'test inheritance failure');
                END
                """
            )
            connection.commit()
        finally:
            connection.close()

        with self.assertRaisesRegex(sqlite3.IntegrityError, "inheritance failure"):
            self.manager.save_session(
                {
                    "session_id": "20260822-01",
                    "date": "2026-08-22",
                    "exercise_sequence": 1,
                },
                {},
                inherit_insights=True,
            )
        self.assertIsNone(self.manager.load_session("20260822-01"))

    def test_v4_auto_archived_duplicate_is_restored_and_sequenced(self):
        db_path = self.temp_dir / "legacy-v4.db"
        connection = sqlite3.connect(db_path)
        try:
            connection.executescript(
                """
                CREATE TABLE rfq_sessions (
                    session_id TEXT PRIMARY KEY, exercise_date TEXT NOT NULL,
                    session_type TEXT NOT NULL DEFAULT '', exercise_sequence INTEGER NOT NULL DEFAULT 1,
                    source_workbook TEXT, source_sheet_name TEXT, commodity TEXT NOT NULL,
                    rfq_t TEXT, session_json TEXT NOT NULL, saved_at TEXT NOT NULL, deleted_at TEXT
                );
                CREATE TABLE audit_events (
                    id INTEGER PRIMARY KEY AUTOINCREMENT, event_type TEXT NOT NULL,
                    entity_type TEXT NOT NULL, entity_id TEXT NOT NULL,
                    payload_json TEXT NOT NULL, created_at TEXT NOT NULL
                );
                CREATE UNIQUE INDEX idx_rfq_sessions_one_active_date
                    ON rfq_sessions(exercise_date) WHERE deleted_at IS NULL;
                """
            )
            payload1 = json.dumps({"session_id": "20260821-01", "date": "2026-08-21"})
            payload2 = json.dumps({"session_id": "20260821-02", "date": "2026-08-21"})
            connection.execute(
                "INSERT INTO rfq_sessions VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                ("20260821-01", "2026-08-21", "", 1, None, None, "Brent", "", payload1, "2026-08-21T10:00:00", None),
            )
            connection.execute(
                "INSERT INTO rfq_sessions VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                ("20260821-02", "2026-08-21", "", 1, None, None, "Brent", "", payload2, "2026-08-21T11:00:00", "2026-08-21T12:00:00"),
            )
            connection.execute(
                "INSERT INTO audit_events(event_type,entity_type,entity_id,payload_json,created_at) VALUES(?,?,?,?,?)",
                ("duplicate_date_archived", "rfq_session", "20260821-02", "{}", "2026-08-21T12:00:00"),
            )
            connection.commit()
        finally:
            connection.close()

        repository = SQLiteSessionRepository(db_path)
        self.assertEqual(repository.next_exercise_sequence("2026-08-21"), 3)
        self.assertIsNotNone(repository.load("20260821-02"))


if __name__ == "__main__":
    unittest.main()
