"""Contextual extraction must retain evidence and never invent price meanings."""
import sys
from pathlib import Path
import unittest

sys.path.insert(0, str(Path(__file__).parent))
from test_flexible_rfq_23_sept import load_23_sept_session
from rfq_platform.application.flexible_quotes import extract_quotes, approve_quotes


def request():
    session = load_23_sept_session()
    session.update(date='2026-10-01', rfq_t='16:00:00')
    session['delivery_periods'] = [p for p in session['delivery_periods'] if not p['label'].startswith('1H')]
    session['requested_structures'] = [dict(structure_id=p['period_id']+'_'+b+'_'+s,
        period_id=p['period_id'], buy_put_strike=b, sell_put_strike=s)
        for p in session['delivery_periods'] for b, s in [('87', '80'), ('72', '62')]]
    return session


class ContextualResponseTests(unittest.TestCase):
    def parse(self, raw):
        return extract_quotes(raw, request())

    def test_explicit_correction_preserves_prior_value_and_source(self):
        raw = "16:44:14 [Tenor Swap ref 87/80 PS 72/62 PS\nQ127 90.25 1.43 1.43]\nq127 87/80 2.9 instead"
        result = self.parse(raw)
        row = next(q for q in result['candidates'] if q['buy_put_strike'] == '87')
        self.assertEqual(row['values']['net_premium'], '2.9')
        self.assertEqual(row['values']['swap_ref'], '90.25')
        self.assertFalse(row['conflict'])
        self.assertEqual(row['correction_history'][0]['values']['net_premium'], '1.43')
        self.assertEqual(row['source_lines'], [2, 3])
        self.assertIsNone(row['quoted_at'])  # Correction clock was not supplied.

    def test_repeated_unlabelled_quotes_are_not_silently_replaced(self):
        result = self.parse('16:00:00 Q127 87/80 1.43\n16:01:00 Q127 87/80 2.9')
        self.assertEqual(len(result['candidates']), 2)
        self.assertTrue(all(q['conflict'] for q in result['candidates']))

    def test_multiple_explicit_corrections_keep_unique_candidate_ids(self):
        result = self.parse('16:00:00 Q127 87/80 1.43\nq127 87/80 2.9 instead\nq127 87/80 2.8 instead\n16:02:00 Q127 72/62 1.49')
        self.assertEqual(len({q['candidate_id'] for q in result['candidates']}), 2)
        row = next(q for q in result['candidates'] if q['buy_put_strike'] == '87')
        self.assertEqual(row['values']['net_premium'], '2.8')
        self.assertEqual(len(row['correction_history']), 2)

    def test_correction_retains_swap_from_transposed_table_footer(self):
        result = self.parse('16:44:14 Strikes Q127 H227 Cal27\n87/80 1.43 3.83 3.52\nswap ref 90.25 81.80 85.00\nq127 87/80 2.9 instead')
        row = next(q for q in result['candidates'] if q['structure_id'] == 'P_Q1_87_80')
        self.assertEqual(row['values']['net_premium'], '2.9')
        self.assertEqual(row['values']['swap_ref'], '90.25')
        self.assertIn(3, row['source_lines'])

    def test_prose_multiple_prices_same_tenor_and_swap(self):
        result = self.parse('16:41:55 for the cal 27 : 72/62 @ 2.44 /bbl, 87/80 @ 3.60. swap ref 85.00\nfpr q1 27: 72/62 @1.48, 87/80 @2.97, swap ref 90.33')
        self.assertEqual(len(result['candidates']), 4)
        self.assertTrue(all(q['mapping_status'] == 'matched' for q in result['candidates']))
        self.assertEqual([q['values']['net_premium'] for q in result['candidates']], ['2.44', '3.6', '1.48', '2.97'])
        self.assertEqual([q['values']['swap_ref'] for q in result['candidates']], ['85', '85', '90.33', '90.33'])

    def test_missing_tenor_cannot_inherit_previous_prose_tenor(self):
        result = self.parse('cal27 72/62 @2.44\n87/80 @3.6')
        self.assertEqual(len(result['candidates']), 1)
        self.assertTrue(any('87/80' in x['text'] for x in result['unmapped_lines']))

    def test_slash_shorthand_requires_price_meaning_review(self):
        raw = "16:37:47 87/80 p/s\ncal27 .../3.78\nh2'27 .../3.91\nq1'27 .../3.01\n72/62 p/s\ncal27 .../2.43\nh2'27 .../2.92\nq1'27 .../1.49\n16:52:22 swap level\n85.05\n81.85\n90.30\nrespectively"
        result = self.parse(raw)
        self.assertEqual(len(result['candidates']), 6)
        self.assertEqual(result['coverage']['direct_count'], 0)
        self.assertEqual([q['unlabelled_price'] for q in result['candidates']], ['3.78', '3.91', '3.01', '2.43', '2.92', '1.49'])
        self.assertTrue(all(q['effective_net'] is None for q in result['candidates']))
        self.assertEqual([q['values']['swap_ref'] for q in result['candidates']], ['85.05', '81.85', '90.3'] * 2)
        self.assertTrue(all('16:37:47' in q['quoted_at'] for q in result['candidates']))
        q = result['candidates'][0]
        draft = dict(result=result, raw_text=raw, cp_name='MLIL', received_at='2026-10-01T17:00:00+08:00',
                     rfq_a='16:37:47', parsed_at='2026-10-01T17:00:00+08:00', base_revision_id='test')
        body = dict(terms_confirmed=True, selections=[dict(candidate_id=q['candidate_id'], structure_id=q['structure_id'])])
        with self.assertRaisesRegex(ValueError, 'missing net'):
            approve_quotes(draft, body, request(), None, reviewer='test', reviewed_at='now')
        body['selections'][0].update(values={**q['values'], 'net_premium':'3.78'}, change_confirmed=True)
        approved = approve_quotes(draft, body, request(), None, reviewer='test', reviewed_at='now')
        self.assertEqual(approved['quotes'][0]['net_premium'], '3.78')

    def test_respectively_requires_matching_period_order_across_groups(self):
        result = self.parse('87/80 p/s\ncal27 .../3.78\nh227 .../3.91\n72/62 p/s\nh227 .../2.92\ncal27 .../2.43\nswap level\n85.05\n81.85\nrespectively')
        self.assertTrue(all(q['values']['swap_ref'] is None for q in result['candidates']))
        self.assertTrue(any('85.05' in x['text'] for x in result['unmapped_lines']))

    def test_respectively_does_not_attach_across_another_quote_block(self):
        result = self.parse('87/80 p/s\ncal27 .../3.78\nh227 .../3.91\nQ127 72/62 1.49\nswap level\n85.05\n81.85\nrespectively')
        self.assertTrue(all(q['values']['swap_ref'] is None for q in result['candidates']))


if __name__ == '__main__':
    unittest.main()
