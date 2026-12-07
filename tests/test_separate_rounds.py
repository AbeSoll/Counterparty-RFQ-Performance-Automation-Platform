"""The same quotes logged again under another clip are another request, recorded as its own RFQ (synthetic data only)."""
from datetime import date
import unittest
from unittest.mock import patch

import test_manual_log_import as support
import test_manual_auto_import as auto
from rfq_platform.application.manual_price_import import (
    SeparateRoundConflict, group_records, holds_other_request, same_record)
from workbook_import import manual_review
from workbook_import.models import ImportFailure

DAY = date(2030, 10, 1)


def quote(clip, tenor, cp, **changes):
    return support.synthetic_row(A=str(clip), E=tenor, L=cp, C=DAY, **changes)


# Clips 1 and 2 share the counterparty request instants, so they are one request round.
FIRST = [quote(1, 'Jan-31', 'ANZ'), quote(1, 'Jan-31', 'CITI'), quote(2, 'Feb-31', 'ANZ'), quote(2, 'Feb-31', 'CITI')]
# Clips 3 and 4 repeat clips 1 and 2 value for value (clip 3 adds MLIL): a second request, logged again.
AGAIN = [quote(3, 'Jan-31', 'ANZ'), quote(3, 'Jan-31', 'CITI'), quote(3, 'Jan-31', 'MLIL'),
         quote(4, 'Feb-31', 'ANZ'), quote(4, 'Feb-31', 'CITI')]


class SeparateRoundTests(unittest.TestCase):
    setUp = support.ManualLogImportTests.setUp
    # Borrow helper methods only; inheriting would collect those suites again.
    preview = support.ManualLogImportTests.preview
    decision = support.ManualLogImportTests.decision
    review = support.ManualLogImportTests.review
    commit = support.ManualLogImportTests.commit
    count = support.ManualLogImportTests.count
    automatic_review = auto.ManualAutoImportTests.automatic_review

    def statuses(self, rows):
        reviewed = self.automatic_review(self.preview(rows))
        return [c['automatic_import']['status'] for c in reviewed['candidates']], reviewed

    def automatic_import(self, rows):
        return self.commit(self.statuses(rows)[1])

    def quotes_per_cp(self, batch):
        found = {}
        for item in batch['items']:
            for cp, response in self.repo.load(item['session_id'])['approved_cps'].items():
                found[cp] = found.get(cp, 0) + len(response['quotes'])
        return found

    def test_quotes_repeated_under_another_clip_are_their_own_round_not_skipped(self):
        preview = self.preview(FIRST + AGAIN)
        self.assertEqual(preview['duplicate_source_rows'], [])
        self.assertEqual([c['records'] for c in preview['candidates']], [4, 5])
        self.assertEqual([sorted({r['clip'] for r in c['manual_records']}) for c in preview['candidates']],
                         [['1', '2'], ['3', '4']])
        self.assertTrue(all(r['separate_request'] for c in preview['candidates'] for r in c['manual_records']))

    def test_a_log_without_repeats_is_untouched(self):
        preview = self.preview(FIRST)
        self.assertEqual(len(preview['candidates']), 1)
        self.assertFalse(any('separate_request' in r for r in preview['candidates'][0]['manual_records']))
        self.assertEqual(self.automatic_review(preview)['automatic_summary']['separate_round_rows'], 0)

    def test_every_clip_is_recorded_as_its_own_rfq_with_all_of_its_quotes(self):
        statuses, reviewed = self.statuses(FIRST + AGAIN)
        self.assertEqual(statuses, ['new', 'new'])
        self.assertEqual(reviewed['automatic_summary']['separate_round_rows'], 9)
        batch = self.commit(reviewed)
        self.assertEqual(self.count('rfq_sessions'), 2)
        self.assertEqual(self.quotes_per_cp(batch), {'ANZ': 4, 'CITI': 4, 'MLIL': 1})
        for item in batch['items']:
            for response in self.repo.load(item['session_id'])['approved_cps'].values():
                self.assertTrue(all(q['source_evidence']['separate_request'] for q in response['quotes']))

    def test_reuploading_the_same_log_is_all_duplicate(self):
        self.automatic_import(FIRST + AGAIN)
        revisions = self.count('rfq_revisions')
        statuses, reviewed = self.statuses(FIRST + AGAIN)
        self.assertEqual(statuses, ['duplicate', 'duplicate'])
        self.assertEqual(reviewed['automatic_summary']['importable'], 0)
        self.assertEqual(self.count('rfq_revisions'), revisions)

    def test_a_later_upload_adds_the_repeat_beside_the_saved_rfq_without_touching_it(self):
        first = self.automatic_import(FIRST)
        saved = first['items'][0]['session_id']
        statuses, reviewed = self.statuses(FIRST + AGAIN)
        self.assertEqual(statuses, ['duplicate', 'new'])
        batch = self.commit(reviewed)
        self.assertEqual(batch['counts']['create'], 1)
        self.assertEqual(self.count('rfq_sessions'), 2)
        self.assertEqual(len(self.repo.list_revisions(saved)['revisions']), 1)

    def test_a_fragment_saved_when_the_repeats_were_skipped_is_completed_not_duplicated(self):
        """The earlier import dropped the repeated rows and kept only clip 3's MLIL quote as an RFQ of its own."""
        self.automatic_import(FIRST + [quote(3, 'Jan-31', 'MLIL')])
        self.assertEqual(self.count('rfq_sessions'), 2)
        statuses, reviewed = self.statuses(FIRST + AGAIN)
        self.assertEqual(statuses, ['duplicate', 'append'])
        batch = self.commit(reviewed)
        self.assertEqual(batch['counts']['revision'], 1)
        self.assertEqual(self.count('rfq_sessions'), 2)
        with self.service.store.connection() as db:
            ids = [row[0] for row in db.execute('SELECT session_id FROM rfq_sessions')]
        everything = {}
        for session_id in ids:
            for cp, response in self.repo.load(session_id)['approved_cps'].items():
                everything[cp] = everything.get(cp, 0) + len(response['quotes'])
        self.assertEqual(everything, {'ANZ': 4, 'CITI': 4, 'MLIL': 1})

    def test_different_values_for_one_request_instant_still_have_to_be_fixed(self):
        with self.assertRaises(ImportFailure) as caught:
            self.preview(FIRST + [quote(3, 'Jan-31', 'ANZ', N='9.99')])
        self.assertEqual(caught.exception.code, 'INVALID_MANUAL_RECORD')
        self.assertIn('Clips 1, 3', str(caught.exception))
        self.assertIn('different values', str(caught.exception))

    def test_a_row_repeated_inside_its_own_clip_is_still_skipped(self):
        preview = self.preview(FIRST + [quote(2, 'Feb-31', 'CITI')])
        self.assertEqual(len(preview['duplicate_source_rows']), 1)
        self.assertEqual(len(preview['candidates']), 1)
        self.assertEqual(preview['candidates'][0]['records'], 4)

    def test_a_third_copy_gets_a_third_round(self):
        third = [quote(5, 'Jan-31', 'ANZ'), quote(5, 'Jan-31', 'CITI')]
        preview = self.preview(FIRST + AGAIN + third)
        self.assertEqual([c['records'] for c in preview['candidates']], [4, 5, 2])

    def test_clips_that_never_repeat_stay_merged_by_their_shared_request_time(self):
        rows = group_records(self.preview(FIRST)['candidates'][0]['manual_records'])
        self.assertEqual([len(g) for g in rows], [4])

    def test_saved_rfq_holding_another_clips_quote_is_never_overwritten(self):
        saved = self.automatic_import(FIRST)['items'][0]['session_id']
        preview = self.preview(FIRST + AGAIN)
        with self.assertRaises(SeparateRoundConflict):
            manual_review.proposed_payload(preview['candidates'][1], preview, {}, self.repo.load(saved))
        with patch.object(manual_review, '_match_count', return_value=1):
            reviewed = self.automatic_review(self.preview(FIRST + AGAIN))
        held = [c['automatic_import'] for c in reviewed['candidates'] if c['automatic_import']['status'] == 'attention']
        self.assertTrue(held)
        self.assertIn('roll back', held[0]['reason'])
        self.assertEqual(held[0]['decision']['action'], 'skip')


class SameRecordTests(unittest.TestCase):
    saved = dict(requested_at='2030-10-01T23:57:00', quoted_at='2030-10-02T00:03:00',
                 source_evidence=dict(original_record=dict(clip='1', dealer='AM')))

    def row(self, clip, dealer='AM', **extra):
        return dict(requested_at='2030-10-01T23:57:00', quoted_at='2030-10-02T00:03:00', clip=clip, dealer=dealer, **extra)

    def test_ordinary_rows_are_the_same_request_when_their_instants_match(self):
        self.assertTrue(same_record(self.saved, self.row('3')))
        self.assertFalse(holds_other_request(self.saved, self.row('3')))

    def test_a_separately_logged_row_is_matched_by_clip_and_dealer_only(self):
        self.assertFalse(same_record(self.saved, self.row('3', separate_request=True)))
        self.assertTrue(holds_other_request(self.saved, self.row('3', separate_request=True)))
        self.assertTrue(same_record(self.saved, self.row('1', separate_request=True)))
        self.assertFalse(holds_other_request(self.saved, self.row('1', separate_request=True)))
        self.assertFalse(same_record(self.saved, self.row('1', dealer='', separate_request=True)))

    def test_a_saved_separately_logged_quote_is_not_claimed_by_an_ordinary_row(self):
        saved = dict(self.saved, source_evidence=dict(self.saved['source_evidence'], separate_request=True))
        self.assertFalse(same_record(saved, self.row('3')))
        self.assertTrue(holds_other_request(saved, self.row('3')))
        self.assertTrue(same_record(saved, self.row('1')))


if __name__ == '__main__':
    unittest.main()
