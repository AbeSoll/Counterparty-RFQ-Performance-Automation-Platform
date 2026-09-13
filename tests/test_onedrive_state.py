import json
import os
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from onedrive_state import (
    OneDriveSnapshotPublisher,
    OneDriveStateError,
    bootstrap_local_database,
)
from session_manager import SessionManager


class TestOneDriveLocalState(unittest.TestCase):
    def setUp(self):
        self.temp_dir = Path(tempfile.mkdtemp())
        self.source_dir = self.temp_dir / "source"
        self.shared_dir = self.temp_dir / "onedrive" / "Shared State"
        self.source_manager = SessionManager(storage_dir=self.source_dir)
        self.source_manager.save_session(
            {
                "session_id": "20260824-01",
                "date": "2026-08-24",
                "exercise_sequence": 1,
                "commodity": "Brent (CO1)",
                "tenor_band_pairs": [{"tenor": "Jan27", "band": "-5"}],
                "bbg_benchmarks": {"Jan27|-5": {"premium": "2.590"}},
            },
            {
                "ANZ": {
                    "cp_name": "ANZ",
                    "rfq_a": "17:04:59",
                    "quotes": [{"tenor": "Jan27", "band": "-5", "premium": "2.660"}],
                }
            },
        )

    def tearDown(self):
        shutil.rmtree(self.temp_dir, ignore_errors=True)

    def _publisher(self):
        return OneDriveSnapshotPublisher(
            self.source_manager.db_path,
            self.shared_dir,
            interval_seconds=10,
        )

    def test_publish_and_first_run_restore_preserve_session(self):
        with patch.dict(os.environ, {"RFQ_ONEDRIVE_WRITER_ID": "writer-a"}):
            published = self._publisher().publish_if_changed(force=True)

        self.assertEqual(published["status"], "published")
        manifest = json.loads((self.shared_dir / "latest.json").read_text(encoding="utf-8"))
        self.assertEqual(manifest["policy"], "single-writer-local-db")
        self.assertEqual(manifest["writer_id"], "writer-a")
        shared_files = {
            path.relative_to(self.shared_dir).as_posix()
            for path in self.shared_dir.rglob("*")
            if path.is_file()
        }
        self.assertEqual(
            shared_files,
            {"latest.json", manifest["snapshot"]},
            "Snapshot validation must not create SQLite WAL/SHM sidecars in OneDrive.",
        )
        self.assertFalse(
            any((self.source_manager.db_path.parent / "snapshot-tmp").iterdir()),
            "Disposable local snapshot files must be cleaned up.",
        )

        restored_db = self.temp_dir / "new-device" / "rfq_platform.db"
        restored = bootstrap_local_database(restored_db, self.shared_dir)
        self.assertEqual(restored["status"], "restored_onedrive_snapshot")

        restored_manager = SessionManager(
            storage_dir=restored_db.parent / "sessions",
            db_path=restored_db,
        )
        session = restored_manager.load_session("20260824-01")
        self.assertIsNotNone(session)
        self.assertEqual(session["approved_cps"]["ANZ"]["quotes"][0]["premium"], "2.660")

    def test_bootstrap_never_overwrites_existing_local_database(self):
        with patch.dict(os.environ, {"RFQ_ONEDRIVE_WRITER_ID": "writer-a"}):
            self._publisher().publish_if_changed(force=True)

        local_dir = self.temp_dir / "existing-device"
        local_manager = SessionManager(storage_dir=local_dir)
        local_manager.save_session(
            {"session_id": "20260913-01", "date": "2026-09-13", "exercise_sequence": 1},
            {},
        )
        result = bootstrap_local_database(local_manager.db_path, self.shared_dir)

        self.assertEqual(result["status"], "existing_local")
        self.assertIsNotNone(local_manager.load_session("20260913-01"))
        self.assertIsNone(local_manager.load_session("20260824-01"))

    def test_restore_rejects_tampered_snapshot(self):
        with patch.dict(os.environ, {"RFQ_ONEDRIVE_WRITER_ID": "writer-a"}):
            published = self._publisher().publish_if_changed(force=True)
        snapshot = Path(published["path"])
        with snapshot.open("ab") as handle:
            handle.write(b"tampered")

        with self.assertRaisesRegex(OneDriveStateError, "checksum"):
            bootstrap_local_database(self.temp_dir / "target" / "rfq_platform.db", self.shared_dir)

    def test_second_writer_requires_explicit_handover(self):
        with patch.dict(os.environ, {"RFQ_ONEDRIVE_WRITER_ID": "writer-a"}):
            self._publisher().publish_if_changed(force=True)

        self.source_manager.save_session(
            {"session_id": "20260913-01", "date": "2026-09-13", "exercise_sequence": 1},
            {},
        )
        with patch.dict(
            os.environ,
            {"RFQ_ONEDRIVE_WRITER_ID": "writer-b"},
            clear=False,
        ):
            os.environ.pop("RFQ_ONEDRIVE_ALLOW_TAKEOVER", None)
            with self.assertRaisesRegex(OneDriveStateError, "Another designated writer"):
                self._publisher().publish_if_changed(force=True)

    def test_explicit_handover_updates_writer_even_when_content_is_identical(self):
        with patch.dict(os.environ, {"RFQ_ONEDRIVE_WRITER_ID": "writer-a"}):
            self._publisher().publish_if_changed(force=True)

        with patch.dict(
            os.environ,
            {
                "RFQ_ONEDRIVE_WRITER_ID": "writer-b",
                "RFQ_ONEDRIVE_ALLOW_TAKEOVER": "1",
            },
            clear=False,
        ):
            publisher_b = self._publisher()
            result = publisher_b.publish_if_changed(force=True)

        self.assertEqual(result["status"], "writer_handover_completed")
        manifest = json.loads((self.shared_dir / "latest.json").read_text(encoding="utf-8"))
        self.assertEqual(manifest["writer_id"], "writer-b")
        self.assertIn("writer_handover_at_utc", manifest)

        # Takeover permission is single-use for this running publisher.
        manifest["writer_id"] = "writer-c"
        (self.shared_dir / "latest.json").write_text(
            json.dumps(manifest), encoding="utf-8"
        )
        with patch.dict(
            os.environ,
            {"RFQ_ONEDRIVE_WRITER_ID": "writer-b"},
            clear=False,
        ):
            with self.assertRaisesRegex(OneDriveStateError, "Another designated writer"):
                publisher_b.publish_if_changed(force=True)

    def test_handover_restores_remote_over_stale_local_and_keeps_backup(self):
        with patch.dict(os.environ, {"RFQ_ONEDRIVE_WRITER_ID": "writer-a"}):
            self._publisher().publish_if_changed(force=True)

        stale_dir = self.temp_dir / "previously-used-device"
        stale_manager = SessionManager(storage_dir=stale_dir)
        stale_manager.save_session(
            {"session_id": "20260913-01", "date": "2026-09-13", "exercise_sequence": 1},
            {},
        )
        with patch.dict(
            os.environ,
            {
                "RFQ_ONEDRIVE_WRITER_ID": "writer-b",
                "RFQ_ONEDRIVE_ALLOW_TAKEOVER": "1",
            },
            clear=False,
        ):
            result = bootstrap_local_database(stale_manager.db_path, self.shared_dir)

        self.assertEqual(result["status"], "restored_onedrive_handover")
        active = SessionManager(storage_dir=stale_dir, db_path=stale_manager.db_path)
        self.assertIsNotNone(active.load_session("20260824-01"))
        self.assertIsNone(active.load_session("20260913-01"))

        backup_path = Path(result["replaced_local_backup"]["path"])
        self.assertTrue(backup_path.is_file())
        backup = SessionManager(
            storage_dir=stale_dir / "backup-json",
            db_path=backup_path,
            write_json_backup=False,
        )
        self.assertIsNotNone(backup.load_session("20260913-01"))

    def test_session_manager_respects_local_state_environment(self):
        configured_db = self.temp_dir / "local-app-data" / "rfq_platform.db"
        configured_sessions = self.temp_dir / "local-app-data" / "sessions"
        with patch.dict(
            os.environ,
            {
                "RFQ_DB_PATH": str(configured_db),
                "RFQ_SESSION_BACKUP_DIR": str(configured_sessions),
            },
            clear=False,
        ):
            manager = SessionManager()

        self.assertEqual(manager.db_path, configured_db.resolve())
        self.assertEqual(manager.storage_dir, configured_sessions.resolve())


if __name__ == "__main__":
    unittest.main()
