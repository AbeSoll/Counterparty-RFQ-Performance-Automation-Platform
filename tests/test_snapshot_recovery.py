import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from onedrive_state import OneDriveSnapshotPublisher, bootstrap_local_database, default_shared_directory
from session_manager import SessionManager


class SnapshotRecoveryTests(unittest.TestCase):
    def test_explicit_restore_same_writer_preserves_previous_database(self):
        with tempfile.TemporaryDirectory() as temp, patch.dict(os.environ, {'RFQ_ONEDRIVE_WRITER_ID': 'same-machine'}):
            root = Path(temp)
            manager = SessionManager(storage_dir=root / 'source')
            manager.save_session({'session_id': '20260901-01', 'date': '2026-09-01'}, {})
            shared = root / 'shared'
            OneDriveSnapshotPublisher(manager.db_path, shared).publish_if_changed(force=True)
            local = root / 'local' / 'test.db'
            bootstrap_local_database(local, shared)
            original_manifest = (shared / 'latest.json').read_bytes()
            result = bootstrap_local_database(local, shared, restore_snapshot=True)
            self.assertTrue(Path(result['replaced_local_backup']['path']).exists())
            self.assertEqual(result['status'], 'restored_onedrive_handover')
            self.assertEqual(original_manifest, (shared / 'latest.json').read_bytes())

    def test_relative_shared_path_survives_account_path_changes(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp) / 'project'
            (root / 'config').mkdir(parents=True)
            (root / 'config' / 'shared-state-path.txt').write_text('../RFQ Shared State')
            with patch('onedrive_state.ROOT', root), patch.dict(os.environ, {'RFQ_ONEDRIVE_STATE_DIR': ''}):
                self.assertEqual(default_shared_directory(), (root.parent / 'RFQ Shared State').resolve())
