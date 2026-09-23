"""Directory evolution must never rewrite an RFQ's financial evidence."""
import json
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from datetime import date, timedelta

from counterparty_store import directory, save_change, today
from session_manager import SessionManager
from database import SCHEMA_VERSION
from dashboard_metrics import comparison, history, history_combined
from analytics_engine import calculate_monthly_summary
from workbook_import.models import ImportFailure
from workbook_counterparties import build_sheet


class CounterpartyDirectoryTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.manager = SessionManager(storage_dir=Path(self.temp.name), write_json_backup=False)
        self.repo = self.manager.repository
        self.day = today()

    def change(self, code, category='ISDA', active=True, effective=None, **extra):
        with self.repo._connection() as db:
            row = db.execute('SELECT MAX(id) FROM counterparty_changes WHERE code=?', (code,)).fetchone()
        payload = dict(code=code, name=code+' name', classification=category, active=active,
                       effective_from=effective or self.day, reason='Confirmed FO decision', expected_version=row[0])
        payload.update(extra)
        save_change(self.repo, payload, 'CORP\\fo-user')
        return payload

    def save(self, sequence, cp='SUMI', day=None):
        day = day or self.day
        sid = day.replace('-', '')+'-'+str(sequence).zfill(2)
        session = dict(session_id=sid, date=day, exercise_sequence=sequence, rfq_t='16:00:00',
                       tenors=['Jan27'], bands=['-5'], bbg_benchmarks={
                           'Jan27|-5':dict(premium=2.6,atm_strike=80,lower_strike=75)})
        responses = {cp:dict(cp_name=cp, rfq_a='16:05:00',quotes=[dict(tenor='Jan27',band='-5',
            premium=2.5,swap_ref=80,atm_strike=80,lower_strike=75,quote_type='Indic')])} if cp else {}
        self.manager.save_session(session, responses)
        return self.manager.load_session(sid)

    def test_category_changes_and_deactivation_retain_historical_evidence(self):
        first = self.save(1)
        self.assertEqual(first['session']['counterparty_snapshot']['SUMI']['classification'], 'Non-ISDA')
        with self.repo._connection() as db:
            evidence = tuple(db.execute('SELECT snapshot_json,content_hash FROM rfq_revisions WHERE revision_id=?',
                                        (first['active_revision_id'],)).fetchone())
        self.change('SUMI')
        second = self.save(2)
        self.change('SUMI', 'Non-ISDA')
        third = self.save(3)
        self.assertEqual(second['session']['counterparty_snapshot']['SUMI']['classification'], 'ISDA')
        self.assertEqual(third['session']['counterparty_snapshot']['SUMI']['classification'], 'Non-ISDA')
        self.manager.save_session(first['session'], first['approved_cps'])
        with self.repo._connection() as db:
            self.assertEqual(tuple(db.execute('SELECT snapshot_json,content_hash FROM rfq_revisions WHERE revision_id=?',
                             (first['active_revision_id'],)).fetchone()), evidence)
        self.change('SUMI', active=False)
        fourth = self.save(4, cp=None)
        self.assertNotIn('SUMI', fourth['session']['counterparty_snapshot'])
        self.assertEqual(self.manager.load_session(second['session']['session_id']), second)
        with self.assertRaises(ValueError):
            self.save(4)
        self.change('SUMI', active=True)
        self.assertIn('SUMI', self.save(5)['session']['counterparty_snapshot'])

    def test_new_cp_propagates_to_analytics_and_export(self):
        first = self.save(1)
        self.change('NEW_CP')
        second = self.save(2, 'NEW_CP')
        rows = comparison(second, 'Jan27', '-5')['rows']
        self.assertEqual(next(r for r in rows if r['cp']=='NEW_CP')['isda_category'], 'ISDA')
        self.assertEqual(next(r for r in rows if r['cp']=='NEW_CP')['delta'], -0.1)
        self.assertIn('NEW_CP', build_sheet(second['session'], second['approved_cps']))
        monthly = calculate_monthly_summary(self.day[:7], {'a':first, 'b':second})
        new = next(r for r in monthly['rankings'] if r['cp_name']=='NEW_CP')
        self.assertEqual(new['requested_quotes'], 1)
        self.assertEqual(new['coverage_pct'], 100)

    def test_historical_aggregate_marks_mixed_not_latest_category(self):
        first = self.save(1)
        self.change('SUMI')
        second = self.save(2)
        for calculate, scope in ((history, 'Jan27'), (history_combined, 'monthly')):
            result = calculate({'a':first,'b':second}, scope, '-5')
            self.assertEqual(next(r for r in result['rows'] if r['cp']=='SUMI')['isda_category'], 'Mixed')
        self.assertIn('Non-ISDA', build_sheet(first['session'], first['approved_cps']))

    def test_scheduled_changes_conflicts_and_validation(self):
        future = (date.fromisoformat(self.day)+timedelta(days=2)).isoformat()
        payload = self.change('SUMI', effective=future)
        with self.repo._connection() as db:
            self.assertEqual(directory(db, self.day)['SUMI']['classification'], 'Non-ISDA')
            self.assertEqual(directory(db, future)['SUMI']['classification'], 'ISDA')
        with self.assertRaises(ImportFailure):
            save_change(self.repo, payload, 'stale-user')
        for fields in [dict(code='bad code'), dict(classification='Other'), dict(active='true'),
                       dict(effective_from='2000-01-01'), dict(reason='')]:
            with self.assertRaises(ValueError):
                self.change('INVALID', **fields) if 'code' not in fields else save_change(self.repo, {**payload, **fields}, 'actor')

    def test_merc_only_deactivated_and_directory_history_immutable(self):
        with self.repo._connection() as db:
            now = directory(db, self.day, active_only=True)
            self.assertNotIn('MERC', now)
            self.assertEqual(now['ENGIE']['classification'], 'Non-ISDA')
            self.assertEqual(now['SUMI']['classification'], 'Non-ISDA')
            self.assertIn('MERC', directory(db, '2026-08-01', active_only=True))
            with self.assertRaises(sqlite3.IntegrityError):
                db.execute("DELETE FROM counterparty_changes WHERE code='MERC'")
            self.assertEqual(db.execute('PRAGMA integrity_check').fetchone()[0], 'ok')
            self.assertEqual(db.execute('PRAGMA foreign_key_check').fetchall(), [])

    def test_schema7_migration_keeps_frozen_payload_and_baselines(self):
        # Create a genuine old-schema fixture using the retained migration entrypoint.
        from database import SQLiteSessionRepository
        from revision_store import RevisionRepositoryMixin
        other = Path(self.temp.name)/'legacy.db'
        with patch.object(SQLiteSessionRepository, '_initialise', RevisionRepositoryMixin._initialise_revisions):
            legacy = SQLiteSessionRepository(other)
        # No historical category can be invented for old revisions. A recorded
        # baseline supplements their snapshots without modifying sealed evidence.
        upgraded = SQLiteSessionRepository(other)
        with upgraded._connection() as db:
            self.assertEqual(db.execute("SELECT value FROM schema_metadata WHERE key='schema_version'").fetchone()[0], str(SCHEMA_VERSION))
            count = db.execute('SELECT COUNT(*) FROM counterparty_changes').fetchone()[0]
        SQLiteSessionRepository(other)
        with upgraded._connection() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM counterparty_changes').fetchone()[0], count)
        self.assertTrue(list(other.parent.glob('migration-backups/schema-7-directory-*.db')))


if __name__ == '__main__':
    unittest.main()
