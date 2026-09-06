"""Phase 3 acceptance for semantic comparison and audited staging decisions."""
import io
import json
import sqlite3
import tempfile
import unittest
from contextlib import closing
from copy import deepcopy
from pathlib import Path

from test_workbook_import import known_cells, workbook_bytes
from workbook_import.fingerprint import content_hash, field_diff
from workbook_import.models import ImportFailure
from workbook_import.review import evaluate_review, load_catalogue
from workbook_import.service import WorkbookImportService


class TestWorkbookReview(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.service = WorkbookImportService(self.root / 'test.db', self.root / 'sources')
        self.source = self.service.upload(io.BytesIO(workbook_bytes()), 'review.xlsx')
        self.preview = self.service.create_preview(self.source['source_id'])

    def tearDown(self):
        self.temp.cleanup()

    def save(self, **changes):
        result = self.service.save_decisions(self.preview['preview_id'], {'expected_version': self.preview['version'], **changes})
        self.preview = result
        return result

    def decision(self, action='create', **extra):
        candidate = self.preview['candidates'][0]
        return {'candidate_id': candidate['candidate_id'], 'action': action,
                'acknowledged_findings': candidate['acknowledgements_required'], **extra}

    def catalogue(self):
        return [{'session_id': 'existing', 'date': '2026-09-06', 'exercise_sequence': 1,
                 'deleted': False, 'target_token': 'token1', 'snapshot': deepcopy(self.preview['candidates'][0]['snapshot'])}]

    def seed_business(self):
        snapshot = self.preview['candidates'][0]['snapshot']
        session = {'date': snapshot['date'], 'rfq_t': '10:00:00', 'commodity': 'Brent (CO1)',
                   'tenor_band_pairs': snapshot['structures'], 'bbg_benchmarks': {'Apr28|-6': {**snapshot['benchmarks'][0], 'timestamp': snapshot['benchmarks'][0]['valuation_at']}}}
        with self.service.store.connection() as db:
            db.executescript('''CREATE TABLE rfq_sessions(session_id TEXT PRIMARY KEY, exercise_date TEXT, exercise_sequence INTEGER, session_json TEXT, saved_at TEXT, deleted_at TEXT);
            CREATE TABLE cp_responses(session_id TEXT,cp_code TEXT,response_json TEXT);
            CREATE TABLE fo_insight_ratings(session_id TEXT,cp_code TEXT,score TEXT,rationale TEXT,source_type TEXT,source_session_id TEXT);''')
            db.execute('INSERT INTO rfq_sessions VALUES(?,?,?,?,?,NULL)', ('existing', snapshot['date'], 1, json.dumps(session), 'today'))
            response = snapshot['responses'][0]
            db.execute('INSERT INTO cp_responses VALUES(?,?,?)', ('existing', response['cp'], json.dumps({'rfq_a': '10:02:00', 'quotes': response['quotes']})))
            db.execute("INSERT INTO fo_insight_ratings VALUES('existing','ANZ','4','reviewed','manual',NULL)")

    def test_fingerprint_normalizes_decimal_alias_order_and_timezone(self):
        first = self.preview['candidates'][0]['snapshot']
        second = deepcopy(first)
        second['responses'][0]['quotes'][0].update(premium='2.45001000', tenor='Apr-28', band='6.00', quote_type='Indic')
        second['sent_at']['value'] = '2026-09-06T02:00:00Z'
        self.assertEqual(content_hash(first), content_hash(second))
        second['responses'][0]['quotes'][0]['premium'] = '2.450010001'
        self.assertNotEqual(content_hash(first), content_hash(second))
        self.assertEqual(len(field_diff(first, second)), 1)

    def test_fingerprint_rejects_nonfinite_and_duplicate_keys(self):
        snapshot = deepcopy(self.preview['candidates'][0]['snapshot'])
        snapshot['responses'][0]['quotes'][0]['premium'] = 'NaN'
        with self.assertRaises(ImportFailure): content_hash(snapshot)
        snapshot = deepcopy(self.preview['candidates'][0]['snapshot'])
        snapshot['responses'].append(deepcopy(snapshot['responses'][0]))
        with self.assertRaises(ImportFailure): content_hash(snapshot)

    def test_staged_ready_audit_and_stale_version(self):
        result = self.save(decisions=[self.decision()])
        self.assertTrue(result['ready_for_import'])
        self.assertFalse(result['can_commit'])
        self.assertEqual(self.service.get_preview(result['preview_id']), result)
        with self.assertRaises(ImportFailure) as error:
            self.service.save_decisions(result['preview_id'], {'expected_version': 1})
        self.assertEqual(error.exception.code, 'PREVIEW_CONFLICT')
        with self.service.store.connection() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM audit_events WHERE event_type='workbook_review_saved'").fetchone()[0], 1)
            self.assertIsNone(db.execute("SELECT name FROM sqlite_master WHERE name='rfq_sessions'").fetchone())

    def test_correction_preserves_evidence_reason_and_resets_acknowledgements(self):
        self.save(decisions=[self.decision()])
        before = self.service.store.ready_path(self.source['source_id']).read_bytes()
        self.save(corrections=[{'sheet_name': '6_Sep_26_RFQ1', 'cell': 'N17', 'value': '0', 'reason': 'Confirmed zero premium'}])
        candidate = self.preview['candidates'][0]
        self.assertEqual(candidate['snapshot']['responses'][0]['quotes'][0]['premium'], '0')
        self.assertEqual(candidate['provenance']['N17']['raw_value'], '2.45001')
        self.assertEqual(candidate['provenance']['N17']['correction']['reason'], 'Confirmed zero premium')
        self.assertEqual(self.preview['decisions'], [])
        self.assertFalse(self.preview['ready_for_import'])
        self.assertEqual(before, self.service.store.ready_path(self.source['source_id']).read_bytes())

    def test_formula_and_date_corrections_resolve_blocking_findings(self):
        cells = known_cells(); cells['N17'] = {'formula': '[remote.xlsx]Sheet1!A1', 'value': '2.4'}
        source = self.service.upload(io.BytesIO(workbook_bytes(cells)), 'formula.xlsx')
        self.preview = self.service.create_preview(source['source_id'])
        self.assertEqual(self.preview['candidates'][0]['status'], 'blocked')
        self.save(corrections=[{'sheet_name': '6_Sep_26_RFQ1', 'cell': 'N17', 'value': '2.4', 'reason': 'Verified literal'},
                               {'sheet_name': '6_Sep_26_RFQ1', 'cell': '@rfq_date', 'value': '2026-09-07', 'reason': 'Confirmed exercise date'}])
        candidate = self.preview['candidates'][0]
        self.assertEqual(candidate['status'], 'review')
        self.assertEqual(candidate['snapshot']['date'], '2026-09-07')
        self.assertIn('remote.xlsx', candidate['provenance']['N17']['formula'])

    def test_unchanged_target_is_no_change_and_changed_requires_reason(self):
        catalogue = self.catalogue()
        decision = self.decision('revision', target_session_id='existing', expected_target_token='token1')
        evaluate_review(self.preview, catalogue, [decision])
        self.assertTrue(self.preview['ready_for_import'])
        self.assertEqual(self.preview['decision_counts']['no_change'], 1)
        catalogue[0]['snapshot']['responses'][0]['quotes'][0]['premium'] = '9'
        evaluate_review(self.preview, catalogue, [decision])
        self.assertFalse(self.preview['ready_for_import'])
        self.assertEqual(self.preview['candidates'][0]['effective_action'], 'revision')
        decision['reason'] = 'Repriced premium'
        evaluate_review(self.preview, catalogue, [decision])
        self.assertTrue(self.preview['ready_for_import'])

    def test_removal_and_null_are_explicit(self):
        catalogue = self.catalogue()
        catalogue[0]['snapshot']['responses'][0]['quotes'][0]['atm_strike'] = '75'
        decision = self.decision('revision', target_session_id='existing', expected_target_token='token1', reason='Partial workbook')
        evaluate_review(self.preview, catalogue, [decision])
        self.assertFalse(self.preview['ready_for_import'])
        self.assertTrue(any(d['incoming'] is None for d in self.preview['candidates'][0]['diff']))
        decision['acknowledge_removals'] = True
        evaluate_review(self.preview, catalogue, [decision])
        self.assertTrue(self.preview['ready_for_import'])

    def test_distinct_exercise_deleted_target_and_duplicate_batch(self):
        catalogue = self.catalogue(); decision = self.decision()
        evaluate_review(self.preview, catalogue, [decision]); self.assertFalse(self.preview['ready_for_import'])
        decision.update(distinct_exercise=True, reason='Separate solicitation')
        evaluate_review(self.preview, catalogue, [decision]); self.assertTrue(self.preview['ready_for_import'])
        catalogue[0]['deleted'] = True
        decision.update(action='revision', target_session_id='existing', expected_target_token='token1')
        evaluate_review(self.preview, catalogue, [decision]); self.assertFalse(self.preview['ready_for_import'])
        catalogue[0]['deleted'] = False
        other = deepcopy(self.preview['candidates'][0]); other['candidate_id'] = 'other'; self.preview['candidates'].append(other)
        evaluate_review(self.preview, catalogue, [decision, {**decision, 'candidate_id': 'other'}])
        self.assertTrue(all(any('Multiple incoming' in e for e in c['review_errors']) for c in self.preview['candidates']))

    def test_skip_blocked_and_exclude_unknown(self):
        self.preview['candidates'][0]['status'] = 'blocked'
        self.preview['sheets'].append({'sheet_name': 'Other', 'type': 'unknown'})
        evaluate_review(self.preview, [], [self.decision('skip')])
        self.assertFalse(self.preview['ready_for_import'])
        evaluate_review(self.preview, [], [self.decision('skip')], ['Other'])
        self.assertTrue(self.preview['ready_for_import'])

    def test_business_change_requires_refresh_and_freezes_insight(self):
        self.seed_business()
        with self.assertRaises(ImportFailure) as error: self.save(decisions=[self.decision()])
        self.assertEqual(error.exception.code, 'TARGETS_CHANGED')
        self.save(refresh_matches=True)
        before = load_catalogue(self.service.store.db_path.resolve())
        incoming = deepcopy(self.preview['candidates'][0]['snapshot'])
        incoming['insights'] = before[0]['snapshot']['insights']
        self.assertEqual(field_diff(before[0]['snapshot'], incoming), [])
        self.save(decisions=[self.decision(distinct_exercise=True, reason='Second exercise')])
        self.assertEqual(self.preview['candidates'][0]['proposed_snapshot']['insights'][0]['score'], '4')
        self.assertEqual(before, load_catalogue(self.service.store.db_path.resolve()))
        with self.service.store.connection() as db: db.execute("UPDATE fo_insight_ratings SET score='5'")
        with self.assertRaises(ImportFailure): self.save()
        self.save(refresh_matches=True)
        self.assertEqual(self.preview['decisions'], [])

    def test_invalid_requests_have_no_staging_update(self):
        for changes in ({'decisions': [{'candidate_id': [], 'action': 'create'}]},
                        {'corrections': [{'sheet_name': '6_Sep_26_RFQ1', 'cell': '../N17', 'value': '1', 'reason': 'bad'}]},
                        {'corrections': [{'sheet_name': '6_Sep_26_RFQ1', 'cell': 'N17', 'value': 1, 'reason': 'bad'}]},
                        {'excluded_sheets': [{}]}, {'decisions': [self.decision(reason=None)]}):
            with self.subTest(changes=changes), self.assertRaises(ImportFailure): self.save(**changes)
        self.assertEqual(self.service.get_preview(self.preview['preview_id'])['version'], 1)


if __name__ == '__main__':
    unittest.main()
