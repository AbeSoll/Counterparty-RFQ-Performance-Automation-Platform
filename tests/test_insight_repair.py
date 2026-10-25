"""Synthetic preservation, rollback and retry tests for missing-score repair."""
from copy import deepcopy
from contextlib import closing
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from flexible_rfq_helpers import flexible_example, legacy_example
from database import SQLiteSessionRepository
from scripts.restore_missing_insights import apply_proposal
from revision_store import RevisionRepositoryMixin


class InsightRepairTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.repo = SQLiteSessionRepository(self.root/'test.db', enable_flexible_structures=True)
        source, _ = legacy_example()
        source.update(session_id='20300923-01',date='2030-09-23')
        self.repo.save(source,{})
        self.repo.save_insight_scores(source['session_id'],{'ANZ':4})
        self.source = self.repo.load(source['session_id'])
        target, quotes = flexible_example()
        self.repo.save(target,quotes)
        self.target = self.repo.load(target['session_id'])
        self.plan = dict(database=str(self.repo.db_path),targets=[dict(session_id=target['session_id'],
            expected_revision_id=self.target['active_revision_id'],expected_row_version=self.target['row_version'],
            fill_only={'ANZ':dict(score='4',source_session_id=source['session_id'],source_revision_id=self.source['active_revision_id'])})])

    def test_fill_only_preserves_quotes_history_backup_and_retry(self):
        result = apply_proposal(self.plan,self.root/'backups')
        saved = self.repo.load(self.plan['targets'][0]['session_id'])
        self.assertEqual(saved['session'],self.target['session'])
        self.assertEqual(saved['approved_cps'],self.target['approved_cps'])
        self.assertEqual(saved['insight_ratings']['ANZ']['score'],'4')
        self.assertEqual(saved['insight_ratings']['ANZ']['source_type'],'inherited')
        self.assertEqual(self.repo.load(self.source['session']['session_id']),self.source)
        with closing(sqlite3.connect(result['backup'])) as backup:
            self.assertEqual(backup.execute('SELECT active_revision_id FROM rfq_sessions WHERE session_id=?',
                (saved['session']['session_id'],)).fetchone()[0],self.target['active_revision_id'])
        self.assertTrue(apply_proposal(self.plan,self.root/'backups')['replayed'])
        self.assertEqual(self.repo.load(saved['session']['session_id'])['row_version'],saved['row_version'])

    def test_changed_source_aborts_without_writes(self):
        self.repo.save_insight_scores(self.source['session']['session_id'],{'ANZ':2})
        with self.assertRaisesRegex(ValueError,'source changed'):
            apply_proposal(self.plan,self.root/'backups')
        self.assertEqual(self.repo.load(self.target['session']['session_id']),self.target)

    def test_existing_score_is_never_overwritten(self):
        sid = self.target['session']['session_id']
        self.repo.save_insight_scores(sid,{'ANZ':1})
        before = self.repo.load(sid)
        plan = deepcopy(self.plan)
        plan['targets'][0].update(expected_revision_id=before['active_revision_id'],expected_row_version=before['row_version'])
        with self.assertRaisesRegex(ValueError,'no longer missing'):
            apply_proposal(plan,self.root/'backups')
        self.assertEqual(self.repo.load(sid),before)

    def test_error_after_revision_insert_rolls_back_the_transaction(self):
        original = RevisionRepositoryMixin._append_revision
        def fail_after_write(*args,**kwargs):
            original(*args,**kwargs)
            raise RuntimeError('Synthetic interruption')
        with patch.object(RevisionRepositoryMixin,'_append_revision',autospec=True,side_effect=fail_after_write):
            with self.assertRaisesRegex(RuntimeError,'Synthetic interruption'):
                apply_proposal(self.plan,self.root/'backups')
        self.assertEqual(self.repo.load(self.target['session']['session_id']),self.target)
