"""Opt-in 'update changed values' mode for the automatic manual-log import (synthetic data only)."""
from datetime import date
import json
import unittest

import test_manual_log_import as support
import test_manual_auto_import as auto


class ManualUpdateValuesTests(unittest.TestCase):
    setUp = support.ManualLogImportTests.setUp
    # Borrow helper methods only; inheriting would collect those suites again.
    preview = support.ManualLogImportTests.preview
    decision = support.ManualLogImportTests.decision
    review = support.ManualLogImportTests.review
    commit = support.ManualLogImportTests.commit
    import_rows = support.ManualLogImportTests.import_rows
    count = support.ManualLogImportTests.count
    automatic_review = auto.ManualAutoImportTests.automatic_review

    def update_review(self, preview):
        return self.service.save_decisions(preview['preview_id'], dict(
            expected_version=preview['version'], automatic=True, confirm_manual_terms=True, allow_updates=True))

    def seed(self):
        initial = self.import_rows([support.synthetic_row(C=date(2030, 10, 1))])
        return initial['items'][0]['session_id']

    def changed_rows(self):
        return [support.synthetic_row(C=date(2030, 10, 1), M='7.5', N='7.4')]

    def test_default_mode_holds_changed_values_and_lists_what_changed(self):
        self.seed()
        preview = self.preview(self.changed_rows())
        reviewed = self.automatic_review(preview)
        plan = reviewed['candidates'][0]
        self.assertEqual(plan['automatic_import']['status'], 'attention')
        self.assertIn('Update changed values', plan['automatic_import']['reason'])
        self.assertEqual(reviewed['decisions'][0]['action'], 'skip')
        change = next(c for c in plan['changes'] if c['field'] == 'Premium')
        self.assertEqual((change['cp'], change['old'], change['new']), ('ANZ', '7.123456789', '7.4'))
        self.assertEqual(reviewed['automatic_summary']['update'], 0)

    def test_update_mode_applies_changed_values_as_a_new_revision_and_keeps_the_old_one(self):
        session_id = self.seed()
        revisions = self.count('rfq_revisions')
        preview = self.preview(self.changed_rows())
        reviewed = self.update_review(preview)
        self.assertEqual(reviewed['candidates'][0]['automatic_import']['status'], 'update')
        self.assertEqual(reviewed['decisions'][0]['action'], 'revision')
        summary = reviewed['automatic_summary']
        self.assertEqual((summary['update'], summary['importable'], summary['attention']), (1, 1, 0))
        self.assertTrue(summary['update_details'])
        batch = self.commit(reviewed)
        self.assertEqual(batch['counts']['revision'], 1)
        self.assertEqual(self.count('rfq_revisions'), revisions + 1)
        quote = self.repo.load(session_id)['approved_cps']['ANZ']['quotes'][0]
        self.assertEqual(quote['net_premium'], '7.4')
        with self.service.store.connection() as db:
            premiums = [json.loads(row[0])['approved_cps']['ANZ']['quotes'][0]['net_premium']
                        for row in db.execute('SELECT snapshot_json FROM rfq_revisions WHERE session_id=? ORDER BY rowid', (session_id,))]
        self.assertEqual(premiums, ['7.123456789', '7.4'])

    def test_update_mode_still_skips_unchanged_and_adds_new_rfqs(self):
        self.seed()
        preview = self.preview(self.changed_rows() + [support.synthetic_row(C=date(2030, 10, 2))])
        reviewed = self.update_review(preview)
        summary = reviewed['automatic_summary']
        self.assertEqual((summary['update'], summary['create'], summary['attention']), (1, 1, 0))
        unchanged = self.update_review(self.preview([support.synthetic_row(C=date(2030, 10, 1))]))
        self.assertEqual((unchanged['automatic_summary']['update'], unchanged['automatic_summary']['duplicate']), (0, 1))

    def test_blank_volume_and_initial_premium_import_without_inventing_values(self):
        preview = self.preview([support.synthetic_row(C=date(2030, 10, 5), F=None, M=None)])
        summary = preview['automatic_summary']
        self.assertEqual((summary['blank_volume_rows'], summary['initial_from_final_rows']), (1, 1))
        batch = self.commit(self.automatic_review(preview))
        saved = self.repo.load(batch['items'][0]['session_id'])
        period = saved['session']['delivery_periods'][0]
        self.assertIsNone(period['monthly_quantities_bbl'])
        quote = saved['approved_cps']['ANZ']['quotes'][0]
        self.assertEqual((quote['premium_initial'], quote['premium_final']), ('7.123456789', '7.123456789'))
        self.assertIn('Initial premium not supplied; final premium used.', quote['import_notes'])
        self.assertTrue(any('without a quantity' in note for note in quote['import_notes']))
        again = self.automatic_review(self.preview([support.synthetic_row(C=date(2030, 10, 5), F=None, M=None)]))
        self.assertEqual(again['automatic_summary']['duplicate'], 1)

    def test_update_flag_must_be_boolean(self):
        self.seed()
        preview = self.preview(self.changed_rows())
        with self.assertRaises(support.ImportFailure):
            self.service.save_decisions(preview['preview_id'], dict(
                expected_version=preview['version'], automatic=True, confirm_manual_terms=True, allow_updates='yes'))


if __name__ == '__main__':
    unittest.main()
