"""Corpus plumbing and negative cases stay testable without confidential fixtures."""
from pathlib import Path
import unittest
from unittest.mock import patch

from rfq_platform.application.response_corpus import read_response_blocks
from rfq_platform.application.flexible_quotes import extract_quotes
from flexible_rfq_helpers import flexible_example


class CorpusReaderTests(unittest.TestCase):
    def test_wrapper_normalization_keeps_evidence_and_anonymous_sender(self):
        raw = "|<br />CP_NEW: 17:10:00<br />A \\& B &#x20;|\n|-|\n||\n|17:12:00<br />unlabelled|"
        with patch.object(Path, 'read_text', return_value=raw):
            rows = read_response_blocks('examples.md')
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[0]['counterparty_label'], 'CP_NEW')
        self.assertIn('A & B', rows[0]['text'])
        self.assertEqual(rows[0]['raw_source'], raw.splitlines()[0])
        self.assertEqual(rows[0]['source_line'], 1)
        self.assertIsNone(rows[1]['counterparty_label'])
        self.assertEqual(len(rows[0]['source_sha256']), 64)

    def test_strike_role_comes_from_request_not_column_order(self):
        session, _ = flexible_example()
        raw = "17:10:00\nTenor Swap Ref 70p 80p\nQ1'31 81 1.0 3.0"
        result = extract_quotes(raw, session)
        q = next(q for q in result['candidates'] if q['sell_put_strike'] == '70')
        self.assertEqual(q['values']['buy_leg_premium'], '3')
        self.assertEqual(q['values']['sell_leg_premium'], '1')
        self.assertEqual(q['calculated_net'], '2')
        self.assertIsNone(q['values']['net_premium'])

    def test_ambiguous_unlabelled_leg_rows_never_get_positional_tenors(self):
        session, _ = flexible_example()
        result = extract_quotes("17:10:00\n80 PUT 70 PUT\n3.0 1.0\n4.0 1.5", session)
        self.assertEqual(result['candidates'], [])
        self.assertTrue(result['unmapped_lines'])

    def test_conflicting_strike_rows_do_not_use_last_value(self):
        session, _ = flexible_example()
        raw = "17:10:00\nStrike Q1'31 1H'31\n80 3 4\n80 9 9\n70 1 2"
        result = extract_quotes(raw, session)
        self.assertFalse(any(q['buy_put_strike'] == '80' for q in result['candidates']))
        self.assertTrue(any('80 9 9' in x['text'] for x in result['unmapped_lines']))

    def test_separate_timestamps_and_swaps_cannot_be_silently_merged(self):
        session, _ = flexible_example()
        prefix = "17:10:00\nTenor Ref 80/70 80/73\nQ1'31 81 2 1.5\n"
        for stamp, swap in [('17:11:00', '81'), ('17:10:00', '82')]:
            with self.subTest(stamp=stamp, swap=swap):
                raw = prefix + f"{stamp}\nTenor Swap Ref 80p 70p\nQ1'31 {swap} 3 1"
                result = extract_quotes(raw, session)
                peers = [q for q in result['candidates'] if q['buy_put_strike'] == '80' and q['sell_put_strike'] == '70']
                self.assertEqual(len(peers), 2)
                self.assertTrue(all(q['conflict'] for q in peers))
                self.assertIsNone(peers[0]['values']['buy_leg_premium'])

    def test_unknown_layout_retains_evidence_not_fabricated_quotes(self):
        session, _ = flexible_example()
        result = extract_quotes("dealer new-format: green / seven / forty-two", session)
        self.assertFalse(result['candidates'])
        self.assertEqual(len(result['missing_structure_ids']), 16)
        self.assertEqual(len(result['unmapped_lines']), 1)

    def test_tab_empty_cells_do_not_shift_quotes_or_zero_fill(self):
        session, _ = flexible_example()
        raw = "17:10:00\nStrikes Q1'31 1H'31 2H'31 Cal'31\n80/70\t2\t\t3\t "
        result = extract_quotes(raw, session)
        self.assertEqual([(q['period_label'], q['values']['net_premium']) for q in result['candidates']],
                         [("Q1'31", '2'), ("2H'31", '3')])
        # Ambiguous short, space-delimited rows are NOT assigned by position.
        result = extract_quotes(raw.replace('80/70\t2\t\t3\t ', '80/70 2 3'), session)
        self.assertEqual(result['candidates'], [])

    def test_no_time_means_no_automatic_net_leg_join(self):
        session, _ = flexible_example()
        raw = "Tenor Ref 80/70 80/73\nQ1'31 81 2 1.5\nTenor Swap Ref 80p 70p\nQ1'31 81 3 1"
        result = extract_quotes(raw, session)
        peers = [q for q in result['candidates'] if q['sell_put_strike'] == '70']
        self.assertEqual(len(peers), 2)
        self.assertTrue(all(q['quoted_at'] is None and q['conflict'] for q in peers))

    def test_wrong_year_individual_put_table_is_not_fitted_to_request(self):
        session, _ = flexible_example()
        raw = "17:10:00\nTenor Swap Ref 80p 70p\nQ1'32 81 3 1"
        result = extract_quotes(raw, session)
        self.assertFalse(result['candidates'])
        self.assertTrue(result['unmapped_lines'])

    def test_conflicting_swap_headers_never_use_last_reference(self):
        session, _ = flexible_example()
        raw = "17:10:00\nStrike Q1'31 1H'31\nSwap Ref 81 82\nSwap Ref 91 92\n80 3 4\n70 1 2"
        result = extract_quotes(raw, session)
        self.assertFalse(result['candidates'])
        self.assertTrue(result['unmapped_lines'])
