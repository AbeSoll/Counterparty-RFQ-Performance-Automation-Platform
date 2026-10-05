import unittest

from bbg_time import normalize_valuation_timestamp, resolve_timezone
from tests import test_bbg_api as fixtures


class TestValuationTime(unittest.TestCase):
    def test_offset_and_day_first_timestamp_normalize_to_myt(self):
        self.assertEqual(normalize_valuation_timestamp('2026-09-07T08:30:00Z', 'UTC'), '2026-09-07T16:30:00+08:00')
        self.assertEqual(normalize_valuation_timestamp('07/09/2026 16:30:00', 'Asia/Kuala_Lumpur'), '2026-09-07T16:30:00+08:00')

    def test_clock_requires_explicit_date_and_applies_source_timezone(self):
        with self.assertRaisesRegex(ValueError, 'source valuation date'):
            normalize_valuation_timestamp('16:30:00', 'America/New_York')
        self.assertEqual(normalize_valuation_timestamp('16:30:00', '-04:00', '2026-09-07'), '2026-09-08T04:30:00+08:00')

    def test_invalid_date_and_clock_are_rejected_without_locale_guessing(self):
        for stamp in ('09/30/2026 16:30:00', '31/02/2026 16:30:00', '2026-09-07', '25:30:00', '1234'):
            with self.subTest(stamp=stamp), self.assertRaises(ValueError):
                normalize_valuation_timestamp(stamp, 'Asia/Kuala_Lumpur', '2026-09-07')

    def test_dst_gaps_and_ambiguous_clock_require_explicit_offset(self):
        try:
            resolve_timezone('America/New_York')
        except ValueError:
            self.skipTest('IANA timezone database unavailable; install core tzdata dependency.')
        for stamp in ('2026-03-08T02:30:00', '2026-11-01T01:30:00'):
            with self.assertRaisesRegex(ValueError, 'daylight-saving'):
                normalize_valuation_timestamp(stamp, 'America/New_York')
        self.assertEqual(normalize_valuation_timestamp('2026-11-01T01:30:00-04:00', 'America/New_York'), '2026-11-01T13:30:00+08:00')

    def test_date_field_conflicting_with_full_timestamp_is_rejected(self):
        with self.assertRaisesRegex(ValueError, 'conflicts'):
            normalize_valuation_timestamp('2026-09-07T08:30:00Z', 'UTC', '2026-09-08')

    def test_saved_option_hhmm_is_explicit_minute_clock_not_a_timestamp_guess(self):
        for raw, clock in [('1521', '15:21'), (1521, '15:21'), ('300', '03:00'),
                           ('0010', '00:10'), (10, '00:10'), (0, '00:00'), ('0000', '00:00')]:
            with self.subTest(raw=raw):
                self.assertEqual(normalize_valuation_timestamp(raw, 'Asia/Kuala_Lumpur',
                                                               '2026-10-05', clock_format='HHMM'),
                                 f'2026-10-05T{clock}:00+08:00')
        self.assertEqual(normalize_valuation_timestamp('1521', 'UTC', '2026-10-05', clock_format='HHMM'),
                         '2026-10-05T23:21:00+08:00')
        with self.assertRaisesRegex(ValueError, 'source valuation date'):
            normalize_valuation_timestamp('1521', 'MYT', clock_format='HHMM')
        with self.assertRaisesRegex(ValueError, 'source valuation timezone'):
            normalize_valuation_timestamp('1521', '', '2026-10-05', clock_format='HHMM')

    def test_saved_option_hhmm_rejects_invalid_clocks_and_other_formats(self):
        for raw in ('2400', '2360', '1261', '152100', '15:21', '-1', '1521.0',
                    1521.0, True, False, None, ''):
            with self.subTest(raw=raw), self.assertRaises(ValueError):
                normalize_valuation_timestamp(raw, 'MYT', '2026-10-05', clock_format='HHMM')
        with self.assertRaises(ValueError):
            normalize_valuation_timestamp('1521', 'MYT', '2026-10-05', clock_format='guess')

    def test_api_clock_only_needs_actual_bloomberg_date_field(self):
        mapping = fixtures.TestBloombergMapping()
        fields = mapping.valid_fields()
        fields['TEST_VALUATION'] = '16:30:00'
        self.assertFalse(mapping.fetch(fields)['complete'])
        settings = fixtures.verified_config()
        settings['field_map']['valuation_date'] = 'TEST_DATE'
        fields['TEST_DATE'] = '2026-09-07'
        result = mapping.fetch(fields, config=settings)
        self.assertTrue(result['complete'], result)
        row = result['benchmarks']['Jan27|-5']
        self.assertEqual(row['valuation_at'], '2026-09-07T16:30:00+08:00')
        self.assertEqual(row['timestamp'], '16:30:00')
        self.assertEqual(row['provenance']['valuation_date'], '2026-09-07')

    def test_unknown_timezone_cannot_mark_mapping_ready(self):
        settings = fixtures.verified_config()
        settings['valuation_timezone'] = 'Invalid/Timezone'
        mapping = fixtures.TestBloombergMapping()
        self.assertFalse(mapping.fetch(mapping.valid_fields(), config=settings)['mapping_ready'])


if __name__ == '__main__':
    unittest.main()
