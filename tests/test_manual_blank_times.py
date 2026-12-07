"""Blank RFQ.T / RFQ.A / BBG Time in manual logs: recorded as missing, never invented (synthetic data only)."""
from datetime import date
import unittest

import test_manual_log_import as support
import test_manual_auto_import as auto
from rfq_platform.application.flexible_comparison import calculate_flexible_summary

DAY = date(2030, 10, 1)


class ManualBlankTimeTests(unittest.TestCase):
    setUp = support.ManualLogImportTests.setUp
    # Borrow helper methods only; inheriting would collect those suites again.
    preview = support.ManualLogImportTests.preview
    decision = support.ManualLogImportTests.decision
    review = support.ManualLogImportTests.review
    commit = support.ManualLogImportTests.commit
    import_rows = support.ManualLogImportTests.import_rows
    count = support.ManualLogImportTests.count
    automatic_review = auto.ManualAutoImportTests.automatic_review

    def untimed(self, **changes):
        return support.synthetic_row(C=DAY, Q=None, R=None, **changes)

    def statuses(self, rows, **overrides):
        reviewed = self.automatic_review(self.preview(rows), **overrides)
        return [c['automatic_import']['status'] for c in reviewed['candidates']], reviewed

    def automatic_import(self, rows):
        return self.commit(self.automatic_review(self.preview(rows)))

    def test_blank_times_are_stored_as_missing_and_flagged(self):
        batch = self.automatic_import([self.untimed()])
        payload = self.repo.load(batch['items'][0]['session_id'])
        quote = payload['approved_cps']['ANZ']['quotes'][0]
        self.assertIsNone(quote['requested_at'])
        self.assertIsNone(quote['quoted_at'])
        self.assertTrue(any('RFQ.T not stated' in note for note in quote['import_notes']))
        self.assertTrue(any('RFQ.A not stated' in note for note in quote['import_notes']))
        self.assertIsNone(payload['approved_cps']['ANZ']['rfq_a'])
        self.assertEqual(payload['session']['rfq_t'], '')
        reason = self.repo.list_revisions(batch['items'][0]['session_id'])['revisions'][0]['reason']
        self.assertIn('clip and dealer', reason)
        self.assertNotIn('explicit source request and response times', reason)

    def test_timed_rfq_history_reason_cites_the_stated_times(self):
        batch = self.automatic_import([support.synthetic_row(C=DAY)])
        reason = self.repo.list_revisions(batch['items'][0]['session_id'])['revisions'][0]['reason']
        self.assertIn('explicit source request and response times', reason)

    def test_summary_counts_rows_without_times(self):
        _, reviewed = self.statuses([self.untimed(), support.synthetic_row(C=date(2030, 10, 2))])
        self.assertEqual(reviewed['automatic_summary']['untimed_rows'], 1)

    def test_reupload_of_untimed_rows_is_a_duplicate_not_a_new_rfq(self):
        self.import_rows([self.untimed()])
        revisions, sessions = self.count('rfq_revisions'), self.count('rfq_sessions')
        statuses, reviewed = self.statuses([self.untimed()])
        self.assertEqual(statuses, ['duplicate'])
        self.assertEqual(reviewed['automatic_summary']['importable'], 0)
        self.assertEqual((self.count('rfq_revisions'), self.count('rfq_sessions')), (revisions, sessions))

    def test_a_missing_time_never_matches_another_missing_time(self):
        """Different clips, same day/CP/structure, both untimed: two RFQs, not one."""
        self.import_rows([self.untimed()])
        statuses, reviewed = self.statuses([self.untimed(A='2', B='OTHER DEALER', N='8.5', M='8.6')])
        self.assertEqual(statuses, ['new'])
        batch = self.commit(reviewed)
        self.assertEqual(batch['counts']['create'], 1)
        self.assertEqual(self.count('rfq_sessions'), 2)

    def test_untimed_and_timed_versions_of_the_same_clip_are_the_same_rfq(self):
        session_id = self.import_rows([self.untimed()])['items'][0]['session_id']
        timed = support.synthetic_row(C=DAY)
        statuses, _ = self.statuses([timed])
        self.assertEqual(statuses, ['attention'])
        statuses, reviewed = self.statuses([timed], allow_updates=True)
        self.assertEqual(statuses, ['update'])
        self.commit(reviewed)
        quote = self.repo.load(session_id)['approved_cps']['ANZ']['quotes'][0]
        self.assertIsNotNone(quote['requested_at'])
        self.assertEqual(self.count('rfq_sessions'), 1)

    def test_bbg_premium_without_a_time_is_held_for_review_not_ranked(self):
        _, reviewed = self.statuses([support.synthetic_row(C=DAY, K=None)])
        self.assertEqual(reviewed['automatic_summary']['bbg_untimed_rows'], 1)
        session_id = self.commit(reviewed)['items'][0]['session_id']
        payload = self.repo.load(session_id)
        benchmark, = payload['session']['benchmarks']
        self.assertEqual(benchmark['net_premium'], '6.123456789')
        self.assertIsNone(benchmark['valuation_at'])
        self.assertEqual(benchmark['review_status'], 'needs_review')
        # The quote itself is unaffected, and the comparison still computes without a BBG delta.
        summary = calculate_flexible_summary(payload['session'], payload['approved_cps'], payload.get('insight_ratings'))
        self.assertTrue(summary)

    def test_timed_bbg_premium_stays_approved(self):
        session_id = self.import_rows([support.synthetic_row(C=DAY)])['items'][0]['session_id']
        benchmark, = self.repo.load(session_id)['session']['benchmarks']
        self.assertEqual(benchmark['review_status'], 'approved')
        self.assertIsNotNone(benchmark['valuation_at'])

    def test_second_dealer_on_a_clip_is_recorded_in_the_import_evidence(self):
        rows = [support.synthetic_row(C=DAY),
                [None, 'SECOND DEALER'] + [None] * 9 + support.synthetic_row(L='CITI')[11:]]
        session_id = self.import_rows(rows)['items'][0]['session_id']
        codes = self.repo.load(session_id)['session']['manual_price_import']['dealer_codes']
        self.assertEqual(codes, ['SECOND DEALER', 'SYNTHETIC ONLY'])


if __name__ == '__main__':
    unittest.main()
