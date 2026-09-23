"""Phase 4 acceptance tests for revision persistence, atomic commit, and frozen history."""
import io
import json
import shutil
import sqlite3
import tempfile
import unittest
from copy import deepcopy
from pathlib import Path
from unittest.mock import patch

from business_rules import CANONICAL_CPS
from database import LegacySQLiteSessionRepository, SQLiteSessionRepository, SCHEMA_VERSION
from revision_store import mutation_expected
from test_workbook_import import known_cells, workbook_bytes
from workbook_import.commit import commit_preview, export_batch, get_batch
from workbook_import.models import ImportFailure
from workbook_import.review import evaluate_review, load_catalogue, token
from workbook_import.service import WorkbookImportService


class TestPhase4Commit(unittest.TestCase):
    def setUp(self):
        self.temp_dir = Path(tempfile.mkdtemp())
        self.db_path = self.temp_dir / "rfq_platform.db"
        self.sources_dir = self.temp_dir / "sources"
        self.service = WorkbookImportService(self.db_path, self.sources_dir)
        self.repo = SQLiteSessionRepository(self.db_path)

    def tearDown(self):
        shutil.rmtree(self.temp_dir, ignore_errors=True)

    def _sample_session_and_approved(self, date_str="2026-09-06", seq=1):
        session = {
            "session_id": f"{date_str.replace('-', '')}-{seq:02d}",
            "date": date_str,
            "exercise_sequence": seq,
            "commodity": "Brent (CO1)",
            "tenors": ["Apr-28"],
            "bands": ["-6"],
            "tenor_band_pairs": [{"tenor": "Apr-28", "band": "-6"}],
            "rfq_t": "10:00:00",
            "bbg_benchmarks": {
                "Apr-28|-6": {
                    "tenor": "Apr-28",
                    "band": "-6",
                    "premium": 2.60,
                    "atm_strike": 75.0,
                    "lower_strike": 69.0,
                    "swap_ref": 75.0,
                    "timestamp": "10:00:00",
                }
            },
        }
        approved = {
            "ANZ": {
                "cp_name": "ANZ",
                "rfq_a": "10:02:00",
                "quotes": [
                    {
                        "tenor": "Apr-28",
                        "band": "-6",
                        "premium": 2.45,
                        "atm_strike": 75.0,
                        "lower_strike": 69.0,
                        "swap_ref": 74.9,
                        "quote_type": "Indic",
                    }
                ],
            }
        }
        return session, approved

    def test_migration_schema6_to_schema7_creates_baseline_revisions(self):
        """Schema-6 database is migrated to schema 7 with baseline revisions and backup."""
        v6_path = self.temp_dir / "v6_test.db"
        legacy = LegacySQLiteSessionRepository(v6_path)
        session, approved = self._sample_session_and_approved("2026-09-05", 1)
        legacy.save(session, approved)
        legacy.save_insight_scores(session["session_id"], {"ANZ": {"score": 4.5, "rationale": "Strong pricing"}}, rated_by="test")

        # Confirm v6 has schema_version 6
        with sqlite3.connect(v6_path) as conn:
            v = conn.execute("SELECT value FROM schema_metadata WHERE key='schema_version'").fetchone()[0]
            self.assertEqual(v, "6")

        # Instantiate SQLiteSessionRepository to run the complete migration chain.
        repo = SQLiteSessionRepository(v6_path)

        with sqlite3.connect(v6_path) as conn:
            conn.row_factory = sqlite3.Row
            v7 = conn.execute("SELECT value FROM schema_metadata WHERE key='schema_version'").fetchone()[0]
            self.assertEqual(v7, str(SCHEMA_VERSION))

            # Check backup directory created
            backup_files = list((self.temp_dir / "migration-backups").glob("schema-6-*.db"))
            self.assertGreaterEqual(len(backup_files), 1)

            # Check baseline revision created
            session_row = conn.execute("SELECT * FROM rfq_sessions WHERE session_id=?", (session["session_id"],)).fetchone()
            self.assertIsNotNone(session_row["active_revision_id"])
            self.assertEqual(session_row["row_version"], 1)

            rev = conn.execute("SELECT * FROM rfq_revisions WHERE revision_id=?", (session_row["active_revision_id"],)).fetchone()
            self.assertEqual(rev["origin"], "baseline")
            self.assertIn("Schema 6 baseline", rev["reason"])

            # Check triggers block direct legacy table writes
            with self.assertRaises(sqlite3.IntegrityError):
                conn.execute(
                    "INSERT INTO cp_responses(session_id, cp_code, response_json) VALUES(?,?,?)",
                    (session["session_id"], "CITI", "{}")
                )

        # Loaded session returns same data via revision-backed load
        loaded = repo.load(session["session_id"])
        self.assertEqual(loaded["session"]["session_id"], session["session_id"])
        self.assertEqual(float(loaded["insight_ratings"]["ANZ"]["score"]), 4.5)

    def test_atomic_commit_creates_session_and_revision(self):
        """Committing a ready preview with a 'create' action creates session, revision, and batch records."""
        source = self.service.upload(io.BytesIO(workbook_bytes()), "test_create.xlsx")
        preview = self.service.create_preview(source["source_id"])
        candidate = preview["candidates"][0]

        decisions = [{
            "candidate_id": candidate["candidate_id"],
            "action": "create",
            "acknowledged_findings": candidate["acknowledgements_required"],
            "reason": "Initial RFQ batch import",
        }]
        preview = self.service.save_decisions(preview["preview_id"], {
            "expected_version": preview["version"],
            "decisions": decisions,
        })
        self.assertTrue(preview["ready_for_import"])
        self.assertTrue(preview["can_commit"])

        key = f"key-{preview['preview_id'][:16]}"
        res = commit_preview(self.service, preview["preview_id"], preview["version"], key)

        self.assertEqual(res["database_status"], "committed")
        self.assertFalse(res["replayed"])
        self.assertEqual(res["counts"]["create"], 1)
        self.assertEqual(len(res["items"]), 1)

        item = res["items"][0]
        self.assertEqual(item["action"], "create")
        created_sid = item["session_id"]
        self.assertIsNotNone(item["new_revision_id"])

        # Verify session is loadable and has active_revision_id
        loaded = self.repo.load(created_sid)
        self.assertIsNotNone(loaded)
        self.assertEqual(loaded["session"]["session_id"], created_sid)
        self.assertEqual(loaded["active_revision_id"], item["new_revision_id"])
        self.assertEqual(loaded["row_version"], 1)

    def test_idempotency_retried_requests_and_conflict_rejection(self):
        """Retrying the same commit returns replayed=True; altering parameters causes 409 conflict."""
        source = self.service.upload(io.BytesIO(workbook_bytes()), "idempotent.xlsx")
        preview = self.service.create_preview(source["source_id"])
        candidate = preview["candidates"][0]

        decisions = [{
            "candidate_id": candidate["candidate_id"],
            "action": "create",
            "acknowledged_findings": candidate["acknowledgements_required"],
        }]
        preview = self.service.save_decisions(preview["preview_id"], {
            "expected_version": preview["version"],
            "decisions": decisions,
        })

        key = f"key-{preview['preview_id'][:16]}"
        first = commit_preview(self.service, preview["preview_id"], preview["version"], key)
        self.assertFalse(first["replayed"])

        # Same key and preview replayed
        second = commit_preview(self.service, preview["preview_id"], preview["version"], key)
        self.assertTrue(second["replayed"])
        self.assertEqual(first["batch_id"], second["batch_id"])

        # Count of sessions and revisions should not increase
        with self.service.store.connection() as db:
            batch_count = db.execute("SELECT count(*) FROM import_batches").fetchone()[0]
            self.assertEqual(batch_count, 1)

        # Same key with different version raises IDEMPOTENCY_CONFLICT (409)
        with self.assertRaises(ImportFailure) as ctx:
            commit_preview(self.service, preview["preview_id"], 999, key)
        self.assertEqual(ctx.exception.code, "IDEMPOTENCY_CONFLICT")

    def test_injected_failure_leaves_no_partial_active_business_import(self):
        """Failure during commit rolls back completely; no partial sessions or revisions are saved."""
        source = self.service.upload(io.BytesIO(workbook_bytes()), "rollback.xlsx")
        preview = self.service.create_preview(source["source_id"])
        candidate = preview["candidates"][0]

        decisions = [{
            "candidate_id": candidate["candidate_id"],
            "action": "create",
            "acknowledged_findings": candidate["acknowledgements_required"],
        }]
        preview = self.service.save_decisions(preview["preview_id"], {
            "expected_version": preview["version"],
            "decisions": decisions,
        })

        key = f"key-{preview['preview_id'][:16]}"

        # Simulate unexpected failure during candidate processing
        with patch.object(SQLiteSessionRepository, "_append_revision", side_effect=RuntimeError("Injected failure")):
            with self.assertRaises(RuntimeError):
                commit_preview(self.service, preview["preview_id"], preview["version"], key)

        # Confirm no sessions, revisions, or batches were committed
        with self.service.store.connection() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM rfq_sessions").fetchone()[0], 0)
            self.assertEqual(db.execute("SELECT count(*) FROM rfq_revisions").fetchone()[0], 0)
            self.assertEqual(db.execute("SELECT count(*) FROM import_batches").fetchone()[0], 0)

            # Confirm audit failure logged
            audits = db.execute("SELECT * FROM audit_events WHERE event_type='workbook_batch_failed'").fetchall()
            self.assertGreaterEqual(len(audits), 1)

    def test_stale_preview_version_and_unready_state_rejected(self):
        """Committing an unready preview or stale preview version is rejected with 409."""
        source = self.service.upload(io.BytesIO(workbook_bytes()), "stale.xlsx")
        preview = self.service.create_preview(source["source_id"])

        # 1. State is 'review' (not 'ready') -> PREVIEW_CONFLICT
        with self.assertRaises(ImportFailure) as ctx:
            commit_preview(self.service, preview["preview_id"], preview["version"], "key-stale-12345")
        self.assertEqual(ctx.exception.code, "PREVIEW_CONFLICT")

        # Save decisions to make it ready
        candidate = preview["candidates"][0]
        decisions = [{
            "candidate_id": candidate["candidate_id"],
            "action": "create",
            "acknowledged_findings": candidate["acknowledgements_required"],
        }]
        preview = self.service.save_decisions(preview["preview_id"], {
            "expected_version": preview["version"],
            "decisions": decisions,
        })

        # 2. Version mismatch -> PREVIEW_CONFLICT
        with self.assertRaises(ImportFailure) as ctx:
            commit_preview(self.service, preview["preview_id"], preview["version"] - 1, "key-stale-12345")
        self.assertEqual(ctx.exception.code, "PREVIEW_CONFLICT")

    def test_catalogue_drift_rejects_commit(self):
        """If database RFQs change after decisions are saved, commit is rejected with TARGETS_CHANGED."""
        source = self.service.upload(io.BytesIO(workbook_bytes()), "drift.xlsx")
        preview = self.service.create_preview(source["source_id"])
        candidate = preview["candidates"][0]

        decisions = [{
            "candidate_id": candidate["candidate_id"],
            "action": "create",
            "acknowledged_findings": candidate["acknowledgements_required"],
        }]
        preview = self.service.save_decisions(preview["preview_id"], {
            "expected_version": preview["version"],
            "decisions": decisions,
        })

        # Modify database behind the preview's back
        session, approved = self._sample_session_and_approved("2026-09-06", 1)
        self.repo.save(session, approved)

        # Attempt commit
        with self.assertRaises(ImportFailure) as ctx:
            commit_preview(self.service, preview["preview_id"], preview["version"], "key-drift-12345")
        self.assertEqual(ctx.exception.code, "TARGETS_CHANGED")

    def test_no_change_and_skip_decisions(self):
        """'no_change' and 'skip' decisions do not create revisions or new sessions."""
        # Create an initial session via commit from workbook
        source1 = self.service.upload(io.BytesIO(workbook_bytes()), "first.xlsx")
        p1 = self.service.create_preview(source1["source_id"])
        c1 = p1["candidates"][0]
        d1 = [{"candidate_id": c1["candidate_id"], "action": "create", "acknowledged_findings": c1["acknowledgements_required"]}]
        p1 = self.service.save_decisions(p1["preview_id"], {"expected_version": p1["version"], "decisions": d1})
        res1 = commit_preview(self.service, p1["preview_id"], p1["version"], "key-first-commit-1")
        created_sid = res1["items"][0]["session_id"]

        # Now upload identical workbook to test 'no_change'
        source2 = self.service.upload(io.BytesIO(workbook_bytes(sheet_name="6_Sep_26_RFQ2")), "second.xlsx")
        p2 = self.service.create_preview(source2["source_id"])
        c2 = p2["candidates"][0]
        target_opt = next((opt for opt in c2["target_options"] if opt["session_id"] == created_sid), None)
        self.assertIsNotNone(target_opt)

        d2 = [{
            "candidate_id": c2["candidate_id"],
            "action": "no_change",
            "target_session_id": created_sid,
            "expected_target_token": target_opt["target_token"],
            "expected_revision_id": target_opt["active_revision_id"],
            "expected_row_version": target_opt["row_version"],
            "acknowledged_findings": c2["acknowledgements_required"],
        }]
        p2 = self.service.save_decisions(p2["preview_id"], {"expected_version": p2["version"], "decisions": d2})
        self.assertTrue(p2["ready_for_import"])
        self.assertEqual(p2["candidates"][0]["effective_action"], "no_change")

        with self.service.store.connection() as db:
            rev_count_before = db.execute("SELECT count(*) FROM rfq_revisions").fetchone()[0]

        res2 = commit_preview(self.service, p2["preview_id"], p2["version"], "key-no-change-1234")
        self.assertEqual(res2["counts"]["no_change"], 1)
        # For no_change, new_revision_id equals prior_revision_id and row_version is unchanged
        self.assertEqual(res2["items"][0]["prior_revision_id"], res2["items"][0]["new_revision_id"])
        self.assertEqual(res2["items"][0]["before_row_version"], res2["items"][0]["after_row_version"])

        with self.service.store.connection() as db:
            rev_count_after = db.execute("SELECT count(*) FROM rfq_revisions").fetchone()[0]
            self.assertEqual(rev_count_before, rev_count_after)

    def test_revision_decision_replaces_active_revision_and_freezes_prior(self):
        """'revision' action updates active_revision_id, increments row_version, and seals prior revision."""
        session, approved = self._sample_session_and_approved("2026-09-06", 1)
        self.repo.save(session, approved)
        initial_load = self.repo.load(session["session_id"])
        rev1_id = initial_load["active_revision_id"]
        v1 = initial_load["row_version"]

        source = self.service.upload(io.BytesIO(workbook_bytes()), "revision.xlsx")
        preview = self.service.create_preview(source["source_id"])
        candidate = preview["candidates"][0]
        target_opt = next((opt for opt in candidate["target_options"] if opt["session_id"] == session["session_id"]), None)
        self.assertIsNotNone(target_opt)

        decisions = [{
            "candidate_id": candidate["candidate_id"],
            "action": "revision",
            "target_session_id": session["session_id"],
            "expected_target_token": target_opt["target_token"],
            "expected_revision_id": target_opt["active_revision_id"],
            "expected_row_version": target_opt["row_version"],
            "acknowledge_removals": True,
            "reason": "Updated quotes from workbook",
            "acknowledged_findings": candidate["acknowledgements_required"],
        }]
        preview = self.service.save_decisions(preview["preview_id"], {
            "expected_version": preview["version"],
            "decisions": decisions,
        })
        self.assertTrue(preview["ready_for_import"])
        self.assertEqual(preview["candidates"][0]["effective_action"], "revision")

        res = commit_preview(self.service, preview["preview_id"], preview["version"], "key-revision-1234")
        self.assertEqual(res["counts"]["revision"], 1)
        item = res["items"][0]
        self.assertEqual(item["session_id"], session["session_id"])
        self.assertEqual(item["prior_revision_id"], rev1_id)
        self.assertNotEqual(item["new_revision_id"], rev1_id)

        # Load updated session
        updated_load = self.repo.load(session["session_id"])
        self.assertEqual(updated_load["active_revision_id"], item["new_revision_id"])
        self.assertEqual(updated_load["row_version"], v1 + 1)

        # Prior revision is frozen: verify direct update is blocked by trigger
        with self.service.store.connection() as db:
            with self.assertRaises(sqlite3.IntegrityError):
                db.execute("UPDATE rfq_revisions SET reason='Illegal update' WHERE revision_id=?", (rev1_id,))

    def test_missing_times_never_invented(self):
        """Missing sent_at or arrival_at in workbook never gets invented as a fabricated timestamp."""
        cells = known_cells()
        cells["Q17"] = ""  # Missing sent time
        cells["R17"] = ""  # Missing arrival time
        source = self.service.upload(io.BytesIO(workbook_bytes(cells)), "missing_times.xlsx")
        preview = self.service.create_preview(source["source_id"])
        candidate = preview["candidates"][0]

        self.assertEqual(candidate["snapshot"]["sent_at"]["status"], "missing")
        self.assertIsNone(candidate["snapshot"]["sent_at"]["value"])

        decisions = [{
            "candidate_id": candidate["candidate_id"],
            "action": "create",
            "acknowledged_findings": candidate["acknowledgements_required"],
        }]
        preview = self.service.save_decisions(preview["preview_id"], {
            "expected_version": preview["version"],
            "decisions": decisions,
        })
        res = commit_preview(self.service, preview["preview_id"], preview["version"], "key-missing-times-1")

        created_sid = res["items"][0]["session_id"]
        loaded = self.repo.load(created_sid)
        self.assertIsNone(loaded["session"].get("rfq_t"))

    def test_export_batch_from_frozen_revisions(self):
        """export_batch generates Excel reports and registers manifests from frozen revision snapshots."""
        source = self.service.upload(io.BytesIO(workbook_bytes()), "export_test.xlsx")
        preview = self.service.create_preview(source["source_id"])
        candidate = preview["candidates"][0]

        decisions = [{
            "candidate_id": candidate["candidate_id"],
            "action": "create",
            "acknowledged_findings": candidate["acknowledgements_required"],
        }]
        preview = self.service.save_decisions(preview["preview_id"], {
            "expected_version": preview["version"],
            "decisions": decisions,
        })
        res = commit_preview(self.service, preview["preview_id"], preview["version"], "key-export-batch-1")
        batch_id = res["batch_id"]

        export_res = export_batch(self.service, batch_id)
        self.assertEqual(export_res["output_status"], "succeeded")
        self.assertGreaterEqual(len(export_res["outputs"]), 1)

        output_file = Path(export_res["outputs"][0]["path"])
        self.assertTrue(output_file.exists())
        self.assertGreater(output_file.stat().st_size, 0)

        # Verify report manifest in database
        with self.service.store.connection() as db:
            manifest = db.execute("SELECT * FROM report_manifests WHERE report_id=?", (export_res["outputs"][0]["report_id"],)).fetchone()
            self.assertIsNotNone(manifest)
            self.assertEqual(manifest["output_status"], "succeeded")
            self.assertEqual(manifest["output_path"], str(output_file))

    def test_legacy_mutation_paths_honor_revision_tokens_and_concurrency(self):
        """Legacy mutations in web_app/revision_store respect expected revision tokens."""
        session, approved = self._sample_session_and_approved("2026-09-06", 1)
        self.repo.save(session, approved)
        loaded = self.repo.load(session["session_id"])
        rev_id = loaded["active_revision_id"]
        row_ver = loaded["row_version"]

        # Mutating with wrong expected_revision_id raises 409
        mutation_expected.set({"expected_revision_id": "stale_rev_id", "expected_row_version": row_ver})
        try:
            with self.assertRaises(ImportFailure) as ctx:
                self.repo.save_insight_scores(session["session_id"], {"ANZ": {"score": 3.0}})
            self.assertEqual(ctx.exception.code, "RFQ_CONFLICT")
        finally:
            mutation_expected.set(None)

        # Mutating with matching expected tokens succeeds
        mutation_expected.set({"expected_revision_id": rev_id, "expected_row_version": row_ver})
        try:
            self.repo.save_insight_scores(session["session_id"], {"ANZ": {"score": 3.0}})
        finally:
            mutation_expected.set(None)

        updated = self.repo.load(session["session_id"])
        self.assertNotEqual(updated["active_revision_id"], rev_id)
        self.assertEqual(updated["row_version"], row_ver + 1)
        self.assertEqual(float(updated["insight_ratings"]["ANZ"]["score"]), 3.0)


if __name__ == "__main__":
    unittest.main()
