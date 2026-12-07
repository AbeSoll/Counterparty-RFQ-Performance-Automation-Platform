"""One spelling per delivery window: Mar-27, Mar27 and Mar'27 are the same period (synthetic data only)."""
from datetime import date
from decimal import Decimal
import unittest

import test_manual_log_import as support
from rfq_platform.application.flexible_history import _catalogue, calculate_flexible_cumulative
from rfq_platform.domain.structures import (
    PRODUCT, canonical_period_label, display_period_label, fingerprint, preset_months)


class CanonicalLabelTests(unittest.TestCase):
    def test_every_spelling_of_one_window_reads_the_same(self):
        for spellings, expected in (
                (("Mar-27", "Mar'27", "Mar27", "MAR 27", "mar-27"), "Mar'27"),
                (("Q2-27", "Q227", "Q2'27", "q2 27"), "Q2'27"),
                (("1H27", "1H-27", "H1'27", "1H'27"), "1H'27"),
                (("2H27", "H2-27"), "2H'27"),
                (("Cal'27", "CAL27", "Cal-27"), "Cal'27"),
                (("Mar-May27", "Mar'May27", "Mar-May'27"), "Mar-May'27"),
                (("Feb-Dec27", "Feb'Dec27"), "Feb-Dec'27"),
                (("Nov'26-Feb'27",), "Nov'26-Feb'27")):
            for label in spellings:
                with self.subTest(label=label):
                    self.assertEqual(display_period_label(label, preset_months(label)), expected)

    def test_the_label_depends_only_on_the_months(self):
        self.assertEqual(canonical_period_label(["2027-01", "2027-02", "2027-03"]), "Q1'27")
        self.assertEqual(canonical_period_label(["2027-02", "2027-03", "2027-04"]), "Feb-Apr'27")
        self.assertEqual(canonical_period_label(["2027-04", "2027-05", "2027-06"]), "Q2'27")
        self.assertEqual(canonical_period_label([f"2027-{m:02d}" for m in range(1, 13)]), "Cal'27")
        self.assertEqual(canonical_period_label(["2027-01", "2027-03"]), "Jan'27 + Mar'27")

    def test_a_custom_name_is_never_overwritten(self):
        self.assertEqual(display_period_label("Hedge block A", ("2027-03",)), "Hedge block A")

    def test_a_label_that_contradicts_its_months_is_left_alone(self):
        self.assertEqual(display_period_label("Mar-27", ("2027-04",)), "Mar-27")


def stored(session_id, label, months=("2027-03",), strikes=("72", "62")):
    return dict(session=dict(
        session_id=session_id, date='2026-11-0' + session_id[-1], structure_schema_version=2,
        delivery_periods=[dict(period_id='p1', label=label, delivery_months=list(months), monthly_quantities_bbl=None)],
        requested_structures=[dict(structure_id='s1', period_id='p1', buy_put_strike=strikes[0], sell_put_strike=strikes[1],
                                   product=PRODUCT, quote_unit='USD/bbl', strike_mode='EXPLICIT_STRIKES',
                                   quote_basis=None, settlement_convention=None)]))


class StructureScopeCatalogueTests(unittest.TestCase):
    def sessions(self):
        return {f'20261101-0{n}': stored(f'20261101-0{n}', label)
                for n, label in enumerate(("Mar-27", "Mar27", "Mar'27"), 1)}

    def test_label_variants_become_one_structure_choice(self):
        choices, _ = _catalogue(self.sessions())
        self.assertEqual(len(choices), 1)
        choice = choices[0]
        self.assertEqual(choice['period_label'], "Mar'27")
        self.assertEqual(choice['label'], "Mar'27 · 72/62 Put Spread")
        self.assertEqual(sorted(choice['session_ids']), sorted(self.sessions()))

    def test_different_months_or_strikes_stay_separate(self):
        sessions = self.sessions()
        sessions['20261101-04'] = stored('20261101-04', "Apr-27", months=("2027-04",))
        sessions['20261101-05'] = stored('20261101-05', "Mar-27", strikes=("79", "69"))
        choices, _ = _catalogue(sessions)
        self.assertEqual(sorted(c['label'] for c in choices),
                         ["Apr'27 · 72/62 Put Spread", "Mar'27 · 72/62 Put Spread", "Mar'27 · 79/69 Put Spread"])

    def test_a_custom_label_is_not_merged_with_a_standard_one(self):
        sessions = {'20261101-01': stored('20261101-01', "Mar-27"), '20261101-02': stored('20261101-02', "Block A")}
        choices, _ = _catalogue(sessions)
        self.assertEqual(sorted(c['period_label'] for c in choices), ["Block A", "Mar'27"])

    def test_pre_merge_bookmarked_keys_still_select_the_merged_structure(self):
        sessions = self.sessions()
        choices, _ = _catalogue(sessions)
        choice, = choices
        self.assertEqual(len(choice['legacy_keys']), 3)
        legacy = fingerprint(["Mar-27", "72", "62"], 'rfq-history-scope-v1')
        self.assertIn(legacy, choice['legacy_keys'])
        for key in (choice['key'], *choice['legacy_keys']):
            with self.subTest(key=key[:8]):
                result = calculate_flexible_cumulative(sessions, structure_key=key)
                self.assertEqual(result['selected_structure_key'], choice['key'])
        with self.assertRaises(ValueError):
            calculate_flexible_cumulative(sessions, structure_key='unknown')


class ImportedLabelTests(unittest.TestCase):
    setUp = support.ManualLogImportTests.setUp
    preview = support.ManualLogImportTests.preview
    decision = support.ManualLogImportTests.decision
    review = support.ManualLogImportTests.review
    commit = support.ManualLogImportTests.commit
    import_rows = support.ManualLogImportTests.import_rows

    def test_new_rfqs_use_the_standard_spelling_whatever_the_sheet_says(self):
        rows = [support.synthetic_row(C=date(2030, 10, day), E=tenor)
                for day, tenor in ((1, 'Jan-31'), (2, 'Q1-31'), (3, 'Mar-May31'), (4, 'Feb-Dec31'), (5, 'Jan31'))]
        batch = self.import_rows(rows)
        labels = {self.repo.load(i['session_id'])['session']['date']:
                  self.repo.load(i['session_id'])['session']['delivery_periods'][0]['label'] for i in batch['items']}
        self.assertEqual(labels, {'2030-10-01': "Jan'31", '2030-10-02': "Q1'31", '2030-10-03': "Mar-May'31",
                                  '2030-10-04': "Feb-Dec'31", '2030-10-05': "Jan'31"})


if __name__ == '__main__':
    unittest.main()
