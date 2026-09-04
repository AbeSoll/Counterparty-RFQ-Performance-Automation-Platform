"""
tests/test_session_manager.py — Unit tests for SessionManager
"""
import json
import shutil
import sqlite3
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

    def _save_empty_session(
        self,
        session_id,
        date_str,
        sequence=1,
        *,
        inherit_insights=False,
    ):
        return self.sm.save_session(
            {
                "session_id": session_id,
                "date": date_str,
                "exercise_sequence": sequence,
            },
            {},
            inherit_insights=inherit_insights,
        )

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

    def test_insight_inheritance_uses_latest_prior_snapshot(self):
        self._save_empty_session("20260821-01", "2026-08-21", 1)
        self.sm.save_insight_scores(
            "20260821-01",
            {"CITI": {"score": 4.25, "rationale": "Strong market colour"}},
            rated_by="fo-user",
        )

        self._save_empty_session(
            "20260821-02", "2026-08-21", 2, inherit_insights=True
        )
        inherited = self.sm.load_insight_scores("20260821-02")["CITI"]
        self.assertEqual(inherited["score"], 4.25)
        self.assertEqual(inherited["source_type"], "inherited")
        self.assertEqual(inherited["source_session_id"], "20260821-01")
        self.assertTrue(inherited["inherited_at"])

        # A snapshot is immutable when the earlier session is edited later.
        self.sm.save_insight_scores(
            "20260821-01",
            {"CITI": {"score": 2.0, "rationale": "Reassessed source"}},
            rated_by="fo-user",
        )
        self.assertEqual(
            self.sm.load_insight_scores("20260821-02")["CITI"]["score"],
            4.25,
        )

        # A later day inherits the most recent session snapshot, not live source data.
        self._save_empty_session(
            "20260822-01", "2026-08-22", 1, inherit_insights=True
        )
        next_day = self.sm.load_insight_scores("20260822-01")["CITI"]
        self.assertEqual(next_day["score"], 4.25)
        self.assertEqual(next_day["source_session_id"], "20260821-02")

    def test_insight_inheritance_ignores_future_and_existing_sessions(self):
        self._save_empty_session("20260825-01", "2026-08-25", 1)
        self.sm.save_insight_scores("20260825-01", {"CITI": 4.0})

        self._save_empty_session(
            "20260820-01", "2026-08-20", 1, inherit_insights=True
        )
        self.assertEqual(self.sm.load_insight_scores("20260820-01"), {})

        # R4 activation is deliberately deferred: a normal save has no inheritance,
        # and opting in on a later re-save does not retroactively seed the session.
        self._save_empty_session("20260826-01", "2026-08-26", 1)
        self.assertEqual(self.sm.load_insight_scores("20260826-01"), {})
        self._save_empty_session(
            "20260826-01", "2026-08-26", 1, inherit_insights=True
        )
        self.assertEqual(self.sm.load_insight_scores("20260826-01"), {})

    def test_json_migration_does_not_activate_insight_inheritance(self):
        self._save_empty_session("20260821-01", "2026-08-21", 1)
        self.sm.save_insight_scores("20260821-01", {"CITI": 4.0})
        migration_file = self.temp_dir / "20260822-01.json"
        migration_file.write_text(
            json.dumps(
                {
                    "session": {
                        "session_id": "20260822-01",
                        "date": "2026-08-22",
                        "exercise_sequence": 1,
                    },
                    "approved_cps": {},
                }
            ),
            encoding="utf-8",
        )

        migrated = SessionManager(storage_dir=self.temp_dir)
        self.assertIsNotNone(migrated.load_session("20260822-01"))
        self.assertEqual(migrated.load_insight_scores("20260822-01"), {})

    def test_inherited_insight_override_requires_rationale_and_can_reset(self):
        self._save_empty_session("20260821-01", "2026-08-21", 1)
        self.sm.save_insight_scores(
            "20260821-01",
            {"CITI": {"score": 3.5, "rationale": "Source rationale"}},
            rated_by="fo-user",
        )
        self._save_empty_session(
            "20260822-01", "2026-08-22", 1, inherit_insights=True
        )

        with self.assertRaisesRegex(ValueError, "Rationale is required"):
            self.sm.save_insight_scores("20260822-01", {"CITI": 4.5})

        self.sm.save_insight_scores(
            "20260822-01",
            {"CITI": {"score": 4.5, "rationale": "Session-specific update"}},
            rated_by="override-user",
        )
        overridden = self.sm.load_insight_scores("20260822-01")["CITI"]
        self.assertEqual(overridden["source_type"], "override")
        self.assertIsNone(overridden["source_session_id"])
        self.assertIsNone(overridden["inherited_at"])

        self.sm.save_insight_scores(
            "20260822-01",
            {"CITI": {"score": 4.0, "rationale": "Refined override"}},
            rated_by="override-user",
        )
        self.assertEqual(
            self.sm.load_insight_scores("20260822-01")["CITI"]["source_type"],
            "override",
        )

        self.sm.reset_insight_scores_to_inherited("20260822-01", ["CITI"])
        reset = self.sm.load_insight_scores("20260822-01")["CITI"]
        self.assertEqual(reset["score"], 3.5)
        self.assertEqual(reset["source_type"], "inherited")
        self.assertEqual(reset["source_session_id"], "20260821-01")

        connection = sqlite3.connect(self.sm.db_path)
        try:
            events = [
                row[0]
                for row in connection.execute(
                    "SELECT event_type FROM audit_events "
                    "WHERE entity_id='20260822-01' ORDER BY id"
                ).fetchall()
            ]
        finally:
            connection.close()
        self.assertIn("insight_scores_inherited", events)
        self.assertIn("insight_scores_updated", events)
        self.assertIn("insight_score_reset", events)

    def test_reset_without_prior_rating_removes_current_value(self):
        self._save_empty_session("20260821-01", "2026-08-21", 1)
        self.sm.save_insight_scores("20260821-01", {"CITI": 3.0})
        self.sm.reset_insight_scores_to_inherited("20260821-01", ["CITI"])
        self.assertEqual(self.sm.load_insight_scores("20260821-01"), {})


if __name__ == "__main__":
    unittest.main()
