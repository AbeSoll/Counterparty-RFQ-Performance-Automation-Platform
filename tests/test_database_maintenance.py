import json
import sqlite3
import tempfile
import unittest
from pathlib import Path
from session_manager import SessionManager
from workbook_import.storage import SourceStore
from scripts.database_maintenance import audit, cleanup, protected_fingerprints, connect


class MaintenanceTests(unittest.TestCase):
    def test_only_uncommitted_unreferenced_staging_removed_with_verified_backup(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            manager = SessionManager(storage_dir=root, write_json_backup=False)
            manager.save_session({'session_id':'20260915-01','date':'2026-09-15',
                                  'commodity':'Brent (CO1)','tenors':['Jan27'],'bands':['-5'], 'rfq_t':'16:30:00'}, {})
            SourceStore(manager.db_path, root/'sources')
            with sqlite3.connect(manager.db_path) as db:
                db.execute("INSERT INTO workbook_sources(source_id,sha256,storage_key,original_filename,actor_kind,created_at,state) VALUES('unused','abc','unused.xlsx','unused.xlsx','local_operator','2026-09-15','ready')")
                db.execute("INSERT INTO import_previews VALUES('p1','unused',1,'1','1','review','{}','[]','{}','2026-09-15','2026-10-15','2026-09-15')")
            db.close()
            with connect(manager.db_path) as db: before = protected_fingerprints(db)
            db.close()
            result = cleanup(manager.db_path, root/'backups')
            self.assertTrue(Path(result['backup']).is_file())
            self.assertEqual(result['removed']['uncommitted_previews'], ['p1'])
            self.assertEqual(result['removed']['unreferenced_sources'], ['unused'])
            with connect(manager.db_path) as db: self.assertEqual(before, protected_fingerprints(db))
            db.close()
            self.assertEqual(audit(result['backup'])['table_counts']['import_previews'], 1)
            self.assertEqual(audit(manager.db_path)['table_counts']['rfq_sessions'], 1)
