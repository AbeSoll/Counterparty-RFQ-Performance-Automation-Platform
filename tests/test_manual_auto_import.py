"""Synthetic acceptance tests for the opt-in automatic manual-log plan.

Import the existing synthetic support as a module, then borrow helper methods
only: inheriting its test class would collect the reviewed-import suite again.
No application bootstrap, production workbook, or private configuration is used.
"""
from copy import deepcopy
from datetime import date, time
import unittest
from unittest.mock import patch

import test_manual_log_import as support
from workbook_import import manual_review


class ManualAutoImportTests(unittest.TestCase):
    setUp = support.ManualLogImportTests.setUp
    preview = support.ManualLogImportTests.preview
    decision = support.ManualLogImportTests.decision
    review = support.ManualLogImportTests.review
    commit = support.ManualLogImportTests.commit
    import_rows = support.ManualLogImportTests.import_rows
    business_state = support.ManualLogImportTests.business_state
    count = support.ManualLogImportTests.count
    head = support.ManualLogImportTests.head
    revision = support.ManualLogImportTests.revision
    content = support.ManualLogImportTests.content
    assert_failure = support.ManualLogImportTests.assert_failure
    assert_review_blocked = support.ManualLogImportTests.assert_review_blocked
    rollback = support.ManualLogImportTests.rollback

    def automatic_review(self, preview, **overrides):
        request = dict(expected_version=preview['version'], automatic=True,
                       confirm_manual_terms=True)
        request.update(overrides)
        return self.service.save_decisions(preview['preview_id'], request)

    def test_new_manual_flexible_rfq_inherits_same_insights_as_new_atm(self):
        prior = dict(session_id='20300930-01', date='2030-09-30', exercise_sequence=1,
                     commodity='Brent (CO1)', rfq_t='10:00:00', tenor_band_pairs=[dict(tenor='Jan31', band='-5')])
        self.repo.save(prior, {})
        self.repo.save_insight_scores(prior['session_id'], {'ANZ': dict(score='3.5', rationale='Synthetic source')})
        batch = self.commit(self.automatic_review(self.preview([support.synthetic_row()])))
        imported_id = batch['items'][0]['session_id']
        ratings = self.repo.load_insight_scores(imported_id)
        self.assertIn('ANZ', ratings)
        self.assertEqual(ratings['ANZ']['score'], 3.5)
        self.assertEqual(ratings['ANZ']['source_session_id'], prior['session_id'])
        self.repo.save_insight_scores(imported_id, {'ANZ': dict(score='4.5', rationale='Synthetic flexible update')})
        atm = dict(prior, session_id='20301002-01', date='2030-10-02')
        self.repo.save(atm, {}, inherit_insights=True)
        self.assertEqual(self.repo.load_insight_scores(atm['session_id'])['ANZ']['score'], 4.5)
        self.assertEqual(self.repo.load_insight_scores(prior['session_id'])['ANZ']['score'], 3.5)

    def test_multi_round_import_freezes_prior_scores_and_remains_reversible(self):
        prior = dict(session_id='20300930-01', date='2030-09-30', exercise_sequence=1,
                     commodity='Brent (CO1)', rfq_t='10:00:00', tenor_band_pairs=[dict(tenor='Jan31',band='-5')])
        self.repo.save(prior,{})
        self.repo.save_insight_scores(prior['session_id'],{'ANZ':4})
        preview = self.preview([support.synthetic_row(),support.synthetic_row(A='2',Q=time(1,10),R=time(1,12))])
        batch = self.commit(self.automatic_review(preview))
        for item in batch['items']:
            rating = self.repo.load_insight_scores(item['session_id'])['ANZ']
            self.assertEqual(rating['score'],4)
            self.assertEqual(rating['source_session_id'],prior['session_id'])
        self.assertEqual(self.rollback(batch)['state'],'rolled_back')

    def assert_plan(self, preview, statuses, **counts):
        self.assertEqual(set(preview['automatic_summary']), {
            'create', 'append', 'update', 'duplicate', 'attention', 'importable',
            'records', 'order_rows', 'duplicate_rows', 'duplicate_row_details',
            'update_details', 'allow_updates', 'blank_volume_rows', 'initial_from_final_rows',
            'untimed_rows', 'bbg_untimed_rows', 'second_dealer_rows', 'separate_round_rows',
        })
        candidates = preview['candidates']
        self.assertEqual([c['automatic_import']['status'] for c in candidates], statuses)
        actions = dict(new='create', append='revision', duplicate='no_change', attention='skip')
        for candidate in candidates:
            automatic = candidate['automatic_import']
            self.assertIsInstance(automatic['reason'], str)
            self.assertTrue(automatic['reason'].strip())
            decision = automatic['decision']
            self.assertEqual(decision['candidate_id'], candidate['candidate_id'])
            self.assertEqual(decision['action'], actions[automatic['status']])
            self.assertEqual(decision.get('confirmed_order_rows', []), [])
        summary = preview['automatic_summary']
        for key, expected in counts.items():
            self.assertEqual(summary[key], expected, key)
        self.assertEqual(summary['importable'], summary['create'] + summary['append'])

    def catalogue_entry(self, preview, session_id):
        """Use only this test's saved snapshot and already-public target tokens."""
        option = next(option for candidate in preview['candidates']
                      for option in candidate['target_options']
                      if option['session_id'] == session_id)
        return dict(deepcopy(option), snapshot=deepcopy(self.repo.load(session_id)['business']))

    def assert_helper_attention(self, preview, catalogue):
        planned = deepcopy(preview)
        untouched = deepcopy(catalogue)
        manual_review.evaluate_manual_review(planned, catalogue)
        plan = manual_review.automatic_manual_plan(planned, catalogue)
        self.assertEqual(set(plan), {'decisions', 'summary'})
        decisions, summary = plan['decisions'], plan['summary']
        self.assertEqual(catalogue, untouched)
        self.assertEqual(decisions, [c['automatic_import']['decision'] for c in planned['candidates']])
        self.assertEqual(summary['attention'], len(planned['candidates']))
        self.assertEqual(summary['importable'], 0)
        for candidate, decision in zip(planned['candidates'], decisions):
            self.assertEqual(candidate['automatic_import']['status'], 'attention')
            self.assertTrue(candidate['automatic_import']['reason'].strip())
            self.assertEqual(decision['action'], 'skip')
            self.assertEqual(decision.get('confirmed_order_rows', []), [])

    def test_source_duplicates_and_plan_helper_preserve_read_only_contract(self):
        before = self.business_state()
        preview = self.preview([
            support.synthetic_row(), support.synthetic_row(L='CITI', P='Order'),
            support.synthetic_row(), support.synthetic_row(L='CITI', P='Order'),
        ])
        self.assertEqual(preview['duplicate_source_rows'], [
            dict(workbook_row=20, duplicate_of_row=18),
            dict(workbook_row=21, duplicate_of_row=19),
        ])
        self.assertEqual(preview['candidates'][0]['source_rows'], [18, 19])
        self.assertEqual(preview['candidates'][0]['records'], 2)
        self.assert_plan(preview, ['new'], create=1, append=0, duplicate=0, attention=0,
                         importable=1, records=2, order_rows=1, duplicate_rows=2)
        self.assertFalse(preview['can_commit'])
        planned = deepcopy(preview)
        plan = manual_review.automatic_manual_plan(planned, [])
        self.assertEqual(set(plan), {'decisions', 'summary'})
        decisions, summary = plan['decisions'], plan['summary']
        self.assertEqual(summary, preview['automatic_summary'])
        self.assertEqual(decisions, [c['automatic_import']['decision'] for c in planned['candidates']])
        clean = manual_review.validate_manual_decisions(decisions, planned)
        for decision, validated in zip(decisions, clean):
            self.assertEqual({key: validated[key] for key in decision}, decision)
        for changes in (dict(N='7.1234567891'), dict(M='7.2345678911'), dict(O='55')):
            with self.subTest(conflicting_source_duplicate=changes):
                self.assert_failure('INVALID_MANUAL_RECORD', lambda: self.preview([
                    support.synthetic_row(), support.synthetic_row(A='2', **changes)]))
        self.assertEqual(self.business_state(), before)
        self.assertEqual(self.count('import_batches'), 0)

    def test_automatic_rejects_nonboolean_flags_and_supplied_decisions(self):
        preview = self.preview()
        before = self.business_state()
        requests = [dict(automatic=value) for value in (None, 0, 1, 'true', 'false', [], {})]
        requests.append(dict(automatic=True, decisions=[self.decision(preview['candidates'][0])]))
        for request in requests:
            with self.subTest(request=request):
                self.assert_failure('INVALID_REQUEST', lambda: self.automatic_review(preview, **request), 400)
                self.assertEqual(self.service.get_preview(preview['preview_id'])['version'], preview['version'])
                self.assertEqual(self.business_state(), before)

    def test_automatic_requires_terms_confirmation_and_keeps_manual_path(self):
        for supplied in (False, True):
            with self.subTest(confirmation_supplied=supplied):
                preview = self.preview()
                request = dict(expected_version=preview['version'], automatic=True)
                if supplied:
                    request['confirm_manual_terms'] = False
                reviewed = self.service.save_decisions(preview['preview_id'], request)
                self.assertFalse(reviewed['confirm_manual_terms'])
                self.assert_review_blocked(reviewed)
        for explicit_false in (False, True):
            with self.subTest(automatic_false_supplied=explicit_false):
                preview = self.preview()
                request = dict(expected_version=preview['version'], confirm_manual_terms=True, decisions=[])
                if explicit_false:
                    request['automatic'] = False
                undecided = self.service.save_decisions(preview['preview_id'], request)
                self.assertEqual(undecided['decisions'], [])
                self.assertFalse(undecided['can_commit'])
                self.assertEqual(undecided['candidates'][0]['effective_action'], 'undecided')
                reviewed = self.review(undecided)
                self.assertTrue(reviewed['can_commit'])
        self.assertEqual(self.count('rfq_sessions'), 0)

    def test_automatic_duplicate_preserves_revision_and_order_review(self):
        rows = [support.synthetic_row(P='Order'), support.synthetic_row(L='CITI', P='Order')]
        initial = self.import_rows(rows, confirmed_order_rows=[18])
        sid = initial['items'][0]['session_id']
        before, head = self.repo.load(sid), self.head(sid)
        revisions = self.count('rfq_revisions')
        preview = self.preview([rows[1], [None] * 18, rows[0]],
                               filename='SYNTHETIC-renamed.xlsx', header_row=25)
        self.assert_plan(preview, ['duplicate'], duplicate=1, importable=0,
                         duplicate_rows=0, order_rows=0)
        reviewed = self.automatic_review(preview)
        batch = self.commit(reviewed)
        self.assertEqual(batch['counts']['no_change'], 1)
        self.assertEqual(self.count('rfq_revisions'), revisions)
        self.assertEqual(self.head(sid), head)
        self.assertEqual(self.repo.load(sid), before)
        self.assertTrue(support.performance_quote_eligible(before['approved_cps']['ANZ']['quotes'][0]))
        self.assertFalse(support.performance_quote_eligible(before['approved_cps']['CITI']['quotes'][0]))

    def test_automatic_creates_new_day_and_proven_distinct_same_day_round(self):
        self.import_rows()
        preview = self.preview([
            support.synthetic_row(A='2', Q=time(1, 10), R=time(1, 12)),
            support.synthetic_row(A='3', C=date(2030, 10, 2)),
        ])
        self.assert_plan(preview, ['new', 'new'], create=2, attention=0, importable=2)
        separate = preview['candidates'][0]['automatic_import']['decision']
        self.assertTrue(separate['distinct_exercise'])
        self.assertTrue(separate['reason'].strip())
        reviewed = self.automatic_review(preview)
        self.assertTrue(reviewed['decisions'][0]['distinct_exercise'])
        self.assertTrue(reviewed['decisions'][0]['reason'].strip())
        batch = self.commit(reviewed)
        self.assertEqual(batch['counts']['create'], 2)
        self.assertEqual(self.count('rfq_sessions'), 3)
        same_day = self.repo.load(batch['items'][0]['session_id'])['session']
        self.assertEqual((same_day['date'], same_day['exercise_sequence']), ('2030-10-01', 2))

    def test_automatic_holds_unknown_anchors_and_uncertain_round_timestamps(self):
        initial = self.import_rows()
        sid = initial['items'][0]['session_id']
        before = self.business_state()
        uncertain = [dict(L='CITI'), dict(H='45/35'), dict(F='13k'),
                     dict(Q=time(23, 56)), dict(R=time(0, 4))]
        for changes in uncertain:
            with self.subTest(changes=changes):
                preview = self.preview([support.synthetic_row(**changes)])
                self.assert_plan(preview, ['attention'], create=0, append=0, attention=1, importable=0)
                reviewed = self.automatic_review(preview)
                self.assertEqual(reviewed['decisions'][0]['action'], 'skip')
                self.assertEqual(self.business_state(), before)
        separate = self.preview([support.synthetic_row(Q=time(1, 10), R=time(1, 12))])
        original = self.catalogue_entry(separate, sid)
        for field in ('requested_at', 'quoted_at'):
            # Saved optional timestamps are null/omitted; empty strings are
            # invalid snapshots and cannot reach the round classifier.
            for representation in ('null', 'omitted'):
                with self.subTest(saved_field=field, representation=representation):
                    entry = deepcopy(original)
                    quote = entry['snapshot']['responses']['ANZ']['quotes'][0]
                    if representation == 'null':
                        quote[field] = None
                    else:
                        quote.pop(field)
                    normalised = manual_review.entry_payload(entry)
                    self.assertIsNone(normalised['approved_cps']['ANZ']['quotes'][0].get(field))
                    self.assert_helper_attention(separate, [entry])
            with self.subTest(saved_field=field, representation='invalid_empty_string'):
                entry = deepcopy(original)
                entry['snapshot']['responses']['ANZ']['quotes'][0][field] = ''
                with self.assertRaisesRegex(ValueError, field + ' must be an ISO timestamp with timezone, or null'):
                    manual_review.entry_payload(entry)
        self.assertEqual(self.business_state(), before)

    def test_automatic_append_preserves_quotes_terms_benchmarks_and_pending_order(self):
        initial = self.import_rows()
        sid = initial['items'][0]['session_id']
        payload = self.repo.load(sid)
        old_quote = payload['approved_cps']['ANZ']['quotes'][0]
        old_quote.update(buy_leg_premium='10.0000000009', sell_leg_premium='2.8765432119')
        old_quote['submitted_values'] = {k: old_quote.get(k) for k in (
            'net_premium', 'buy_leg_premium', 'sell_leg_premium')}
        self.repo.save(payload['session'], payload['approved_cps'])
        self.repo.save_insight_scores(sid, {'ANZ': {'score': '4.123456789', 'rationale': 'Synthetic rating'}})
        before, old_head = self.repo.load(sid), self.head(sid)
        frozen = self.revision(old_head['active_revision_id'])
        preview = self.preview([
            support.synthetic_row(), support.synthetic_row(L='CITI', P='Order'),
            support.synthetic_row(A='2', E='Q1-31', H='45/35'),
        ])
        self.assert_plan(preview, ['append'], append=1, attention=0, importable=1, order_rows=1)
        batch = self.commit(self.automatic_review(preview))
        item, = batch['items']
        self.assertEqual((item['action'], item['session_id']), ('revision', sid))
        self.assertEqual(item['prior_revision_id'], old_head['active_revision_id'])
        self.assertNotEqual(item['new_revision_id'], item['prior_revision_id'])
        self.assertEqual(self.revision(old_head['active_revision_id']), frozen)
        after = self.repo.load(sid)
        for prior in before['approved_cps']['ANZ']['quotes']:
            saved = next(q for q in after['approved_cps']['ANZ']['quotes']
                         if q['structure_id'] == prior['structure_id'])
            self.assertEqual(saved, prior)
        for collection, key in (('requested_structures', 'structure_id'), ('delivery_periods', 'period_id'),
                                ('benchmarks', 'structure_id')):
            saved = {row[key]: row for row in after['session'][collection]}
            for prior in before['session'][collection]:
                self.assertEqual(saved[prior[key]], prior)
        self.assertEqual(after['insight_ratings'], before['insight_ratings'])
        self.assertEqual(after['session']['counterparty_snapshot']['ANZ'],
                         before['session']['counterparty_snapshot']['ANZ'])
        order, = after['approved_cps']['CITI']['quotes']
        self.assertEqual(order['quote_type'], 'Order')
        self.assertFalse(order['terms_confirmed'])
        self.assertFalse(support.performance_quote_eligible(order))

    def test_automatic_conflicts_skip_whole_round_with_visible_attention(self):
        initial = self.import_rows()
        sid = initial['items'][0]['session_id']
        before = self.business_state()
        conflicts = [dict(N='7.1234567891'), dict(M='7.2345678911'), dict(O='55'),
                     dict(P='Live'), dict(I='6.1234567891'), dict(J='55.0000000001'),
                     dict(K=time(23, 59))]
        for changes in conflicts:
            with self.subTest(changes=changes):
                shared_benchmark = {key: value for key, value in changes.items() if key in ('I', 'J', 'K')}
                preview = self.preview([support.synthetic_row(**changes),
                                        support.synthetic_row(L='CITI', **shared_benchmark)])
                self.assert_plan(preview, ['attention'], attention=1, append=0, importable=0)
                reviewed = self.automatic_review(preview)
                self.assertEqual(reviewed['decisions'][0]['action'], 'skip')
                self.assertTrue(reviewed['candidates'][0]['automatic_import']['reason'].strip())
                self.assertEqual(self.business_state(), before)
                self.assertNotIn('CITI', self.repo.load(sid)['approved_cps'])
        payload = self.repo.load(sid)
        payload['session']['requested_structures'][0]['settlement_convention'] = 'whole_period_option'
        self.repo.save(payload['session'], payload['approved_cps'])
        preview = self.preview([support.synthetic_row(), support.synthetic_row(L='CITI')])
        self.assert_plan(preview, ['attention'], attention=1, importable=0)

    def test_automatic_mixed_duplicate_append_new_and_conflict_imports_only_safe_rounds(self):
        seed = [support.synthetic_row(C=date(2030, 10, day)) for day in (1, 2, 3)]
        initial = self.import_rows(seed)
        saved = {self.repo.load(item['session_id'])['session']['date']: item['session_id']
                 for item in initial['items']}
        before = {day: self.repo.load(sid) for day, sid in saved.items()}
        revisions = self.count('rfq_revisions')
        preview = self.preview([
            seed[0], support.synthetic_row(L='CITI'), seed[1],
            support.synthetic_row(C=date(2030, 10, 3), N='7.1234567891'),
            support.synthetic_row(C=date(2030, 10, 4), P='Order'),
        ])
        self.assert_plan(preview, ['append', 'duplicate', 'attention', 'new'],
                         create=1, append=1, duplicate=1, attention=1, importable=2,
                         order_rows=1, duplicate_rows=0)
        reviewed = self.automatic_review(preview)
        self.assertEqual([d['action'] for d in reviewed['decisions']],
                         ['revision', 'no_change', 'skip', 'create'])
        self.assertTrue(reviewed['can_commit'])
        self.assertTrue(reviewed['candidates'][2]['automatic_import']['reason'].strip())
        batch = self.commit(reviewed)
        self.assertEqual(batch['counts'], dict(create=1, revision=1, no_change=1, skip=1, undecided=0))
        self.assertEqual(self.count('rfq_revisions'), revisions + 2)
        for day in ('2030-10-02', '2030-10-03'):
            self.assertEqual(self.repo.load(saved[day]), before[day])
        self.assertIn('CITI', self.repo.load(saved['2030-10-01'])['approved_cps'])
        created = next(item for item in batch['items'] if item['action'] == 'create')
        quote = self.repo.load(created['session_id'])['approved_cps']['ANZ']['quotes'][0]
        self.assertEqual(quote['quote_type'], 'Order')
        self.assertFalse(quote['terms_confirmed'])
        self.assertFalse(support.performance_quote_eligible(quote))
        stored = self.service.get_preview(preview['preview_id'])
        self.assertEqual(stored['automatic_summary']['attention'], 1)
        self.assertTrue(stored['candidates'][2]['automatic_import']['reason'].strip())

    def test_automatic_ambiguous_and_competing_targets_are_all_held(self):
        initial = self.import_rows([support.synthetic_row(), support.synthetic_row(L='CITI')])
        sid = initial['items'][0]['session_id']
        before = self.business_state()
        preview = self.preview([support.synthetic_row()])
        first = self.catalogue_entry(preview, sid)
        second = deepcopy(first)
        second.update(session_id='b' * 32, exercise_sequence=2, target_token='c' * 64,
                      active_revision_id='d' * 32)
        second['snapshot']['session'].update(session_id=second['session_id'], exercise_sequence=2)
        self.assert_helper_attention(preview, [first, second])
        incompatible = deepcopy(first)
        structure = incompatible['snapshot']['session']['requested_structures'][0]
        incompatible['snapshot']['session']['requested_structures'].append(dict(
            structure, structure_id='other_settlement', settlement_convention='whole_period_option'))
        self.assert_helper_attention(preview, [incompatible])
        competing = self.preview([
            support.synthetic_row(), support.synthetic_row(A='2', E='Q1-31', H='45/35'),
            support.synthetic_row(A='3', L='CITI'),
            support.synthetic_row(A='4', L='CITI', E='Q2-31', H='45/35'),
        ])
        self.assertEqual(len(competing['candidates']), 2)
        self.assert_plan(competing, ['attention', 'attention'], attention=2, importable=0)
        reviewed = self.automatic_review(competing)
        self.assertEqual([d['action'] for d in reviewed['decisions']], ['skip', 'skip'])
        self.assertEqual(self.business_state(), before)

    def test_automatic_stale_preview_and_target_block_save_and_commit(self):
        initial = self.import_rows()
        sid = initial['items'][0]['session_id']
        preview = self.preview([support.synthetic_row(), support.synthetic_row(L='CITI')])
        reviewed = self.automatic_review(preview)
        before = self.business_state()
        self.assert_failure('PREVIEW_CONFLICT', lambda: self.automatic_review(preview), 409)
        self.assert_failure('PREVIEW_CONFLICT', lambda: support.commit_preview(
            self.service, preview['preview_id'], preview['version'], 'synthetic-auto-stale-preview'), 409)
        self.assertEqual(self.business_state(), before)
        payload = self.repo.load(sid)
        payload['session']['synthetic_concurrent_edit'] = True
        self.repo.save(payload['session'], payload['approved_cps'])
        before = self.business_state()
        self.assert_failure('TARGETS_CHANGED', lambda: self.automatic_review(reviewed), 409)
        self.assert_failure('TARGETS_CHANGED', lambda: support.commit_preview(
            self.service, reviewed['preview_id'], reviewed['version'], 'synthetic-auto-stale-target'), 409)
        self.assertEqual(self.business_state(), before)
        self.assertNotIn('CITI', self.repo.load(sid)['approved_cps'])

    def test_automatic_atomic_retry_replay_source_immutability_and_rollback(self):
        initial = self.import_rows()
        sid = initial['items'][0]['session_id']
        prior = self.repo.load(sid)
        preview = self.preview([
            support.synthetic_row(), support.synthetic_row(L='CITI'),
            support.synthetic_row(C=date(2030, 10, 2), P='Order'),
        ])
        self.assert_plan(preview, ['append', 'new'], append=1, create=1, importable=2)
        path = self.service.store.ready_path(preview['source_id'])
        source_bytes = path.read_bytes()
        reviewed = self.automatic_review(preview)
        before = self.business_state()
        batch_count, item_count = self.count('import_batches'), self.count('import_batch_items')
        append_revision = support.SQLiteSessionRepository._append_revision
        calls = []

        def fail_after_second(repository, *args, **kwargs):
            result = append_revision(repository, *args, **kwargs)
            calls.append(result)
            if len(calls) == 2:
                raise RuntimeError('Synthetic automatic transaction interruption')
            return result

        key = 'synthetic-auto-atomic-retry'
        with patch.object(support.SQLiteSessionRepository, '_append_revision', new=fail_after_second):
            with self.assertRaisesRegex(RuntimeError, 'Synthetic automatic transaction interruption'):
                self.commit(reviewed, key)
        self.assertEqual(len(calls), 2)
        self.assertEqual(self.business_state(), before)
        self.assertEqual(self.count('import_batches'), batch_count)
        self.assertEqual(self.count('import_batch_items'), item_count)
        self.assertEqual(self.service.get_preview(preview['preview_id'])['state'], 'ready')
        self.assertEqual(path.read_bytes(), source_bytes)
        batch = self.commit(reviewed, key)
        committed = self.business_state()
        replay = support.commit_preview(self.service, reviewed['preview_id'], reviewed['version'], key)
        self.assertEqual(replay, {**batch, 'replayed': True})
        self.assertEqual(self.business_state(), committed)
        self.assertEqual(self.count('import_batches'), batch_count + 1)
        self.assertEqual(self.count('import_batch_items'), item_count + 2)
        different = self.automatic_review(self.preview([support.synthetic_row(C=date(2030, 10, 3))]))
        self.assert_failure('IDEMPOTENCY_CONFLICT', lambda: support.commit_preview(
            self.service, different['preview_id'], different['version'], key), 409)
        self.assertEqual(self.business_state(), committed)
        history = {item['new_revision_id']: self.revision(item['new_revision_id']) for item in batch['items']}
        revision_count = self.count('rfq_revisions')
        self.assertEqual(self.rollback(batch)['state'], 'rolled_back')
        self.assertEqual(self.content(self.repo.load(sid)), self.content(prior))
        created = next(item for item in batch['items'] if item['action'] == 'create')
        self.assertIsNone(self.repo.load(created['session_id']))
        self.assertIsNotNone(self.head(created['session_id'])['deleted_at'])
        self.assertEqual(self.count('rfq_revisions'), revision_count)
        for revision_id, frozen in history.items():
            self.assertEqual(self.revision(revision_id), frozen)
        self.assertEqual(path.read_bytes(), source_bytes)


if __name__ == '__main__':
    unittest.main()
