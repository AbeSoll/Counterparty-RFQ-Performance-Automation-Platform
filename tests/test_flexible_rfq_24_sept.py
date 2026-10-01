"""Regression evidence from the opt-in real 24 September response corpus.

Coverage is not a confidence probability and mismatches do not imply dealer error.
"""
from decimal import Decimal
from pathlib import Path
import unittest

from test_flexible_rfq_23_sept import load_23_sept_session
from rfq_platform.application.response_corpus import read_response_blocks
from rfq_platform.application.flexible_quotes import extract_quotes, approve_quotes

SOURCE = Path(__file__).resolve().parents[1] / 'data/rfq-data-collection/24-Sept.md'


@unittest.skipUnless(SOURCE.is_file(), 'Optional RFQ corpus absent; use run_isolated_qa.py --response-corpus')
class Test24SeptResponses(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.session = load_23_sept_session()
        cls.session['date'] = '2026-09-24'
        cls.blocks = {b['counterparty_label'].upper(): b['text'] for b in read_response_blocks(SOURCE)}

    def parse(self, cp):
        return extract_quotes(self.blocks[cp], self.session)

    def test_full_and_partial_structure_coverage_not_approval(self):
        self.assertEqual(len(self.blocks), 13)
        for cp in self.blocks:
            with self.subTest(cp=cp):
                result = self.parse(cp)
                count = len({q['structure_id'] for q in result['candidates'] if q['structure_id']})
                self.assertEqual(count, 14 if cp == 'ENGIE' else 16)
                self.assertEqual(len(result['missing_structure_ids']), 2 if cp == 'ENGIE' else 0)

    def test_cimb_supplements_merge_by_terms_with_exact_values_and_evidence(self):
        result = self.parse('CIMB')
        self.assertEqual(len(result['candidates']), 16)
        q = next(q for q in result['candidates'] if q['structure_id'] == 'P_Q1_72_62')
        self.assertEqual(Decimal(q['values']['net_premium']), Decimal('1.54'))
        self.assertEqual(Decimal(q['values']['buy_leg_premium']), Decimal('2.34'))
        self.assertEqual(Decimal(q['values']['sell_leg_premium']), Decimal('0.80'))
        self.assertEqual(q['arithmetic_status'], 'consistent')
        evidence = '\n'.join(self.blocks['CIMB'].splitlines()[n-1] for n in q['source_lines'])
        self.assertIn('1.54', evidence)
        self.assertIn('2.34', evidence)

    def test_partial_leg_auto_derives_missing_sell_leg(self):
        for q in self.parse('SCB')['candidates']:
            self.assertIsNotNone(q['values']['buy_leg_premium'])
            self.assertIsNotNone(q['values']['sell_leg_premium'])
            expected_sell = Decimal(q['values']['buy_leg_premium']) - Decimal(q['values']['net_premium'])
            self.assertEqual(Decimal(q['values']['sell_leg_premium']), expected_sell)
            self.assertEqual(q['arithmetic_status'], 'consistent')

    def test_anz_adjacent_unlabelled_leg_matrix_preserves_disagreements(self):
        result = self.parse('ANZ')
        self.assertEqual(len(result['candidates']), 16)
        self.assertTrue(all(q['values']['buy_leg_premium'] is not None and
                            q['values']['sell_leg_premium'] is not None for q in result['candidates']))
        self.assertEqual(sum(q['arithmetic_status'] == 'consistent' for q in result['candidates']), 13)
        self.assertEqual(sum(q['arithmetic_status'] == 'mismatch' for q in result['candidates']), 3)
        self.assertFalse(any('7.62' in line['text'] for line in result['unmapped_lines']))
        mismatch = next(q for q in result['candidates'] if q['structure_id'] == 'P_Q1_87_77')
        self.assertEqual(Decimal(mismatch['values']['net_premium']), Decimal('3.44'))
        self.assertEqual(Decimal(mismatch['calculated_net']), Decimal('3.43'))
        draft = dict(result=result, raw_text=self.blocks['ANZ'], cp_name='ANZ', rfq_a='17:53:48',
                     received_at='2026-09-24T17:53:48+08:00', parsed_at='2026-09-24T18:30:00+08:00', base_revision_id='test')
        body = dict(terms_confirmed=True, review_note='', selections=[dict(
            candidate_id=mismatch['candidate_id'], structure_id=mismatch['structure_id'])])
        approved = approve_quotes(draft, body, self.session, None, reviewer='test', reviewed_at='2026-09-24T18:31:00+08:00')
        self.assertEqual(approved['quotes'][0]['effective_net'], '3.44')
        self.assertEqual(approved['quotes'][0]['arithmetic_status'], 'mismatch')

    def test_net_and_legs_disagreements_remain_visible_and_allow_approval_retaining_original_net(self):
        for cp, mismatches in [('JPM', 7), ('BNP', 16), ('ICBC', 2)]:
            with self.subTest(cp=cp):
                result = self.parse(cp)
                bad = [q for q in result['candidates'] if q['arithmetic_status'] == 'mismatch']
                self.assertEqual(len(bad), mismatches)
                q = bad[0]
                self.assertIn('Net and leg prices disagree; resolve before approval', q['warnings'])
                draft = dict(result=result, raw_text=self.blocks[cp], cp_name=cp, rfq_a='17:00:00',
                             received_at='2026-09-24T17:00:00+08:00', parsed_at='2026-09-24T18:30:00+08:00', base_revision_id='test')
                body = dict(terms_confirmed=True, review_note='Test only', selections=[dict(candidate_id=q['candidate_id'], structure_id=q['structure_id'])])
                approved = approve_quotes(draft, body, self.session, None, reviewer='test', reviewed_at='2026-09-24T18:31:00+08:00')
                self.assertEqual(approved['quotes'][0]['effective_net'], q['values']['net_premium'])
                self.assertEqual(approved['quotes'][0]['arithmetic_status'], 'mismatch')

    def test_ms_later_leg_supplements_join_without_overwriting_net_or_clock(self):
        result = self.parse('MS')
        self.assertEqual(len(result['candidates']), 16)
        peers = [q for q in result['candidates'] if q['structure_id'] == 'P_Q1_72_62']
        self.assertEqual(len(peers), 1)
        self.assertFalse(peers[0]['conflict'])
        self.assertIn('17:50:50', peers[0]['quoted_at'])
        self.assertEqual(Decimal(peers[0]['values']['buy_leg_premium']), Decimal('2.33'))
        self.assertGreater(len(peers[0]['source_lines']), 2)
        # Source's 1H 72/62 and Q1 72/65 leg arithmetic differs by 0.01;
        # joining evidence must not silently declare them consistent.
        self.assertEqual(sum(q['arithmetic_status'] == 'mismatch' for q in result['candidates']), 2)

    def test_contradictions_keep_original_net_and_calculated_net_distinct(self):
        for cp, sid, net, buy, sell, calculated in [
            ('JPM', 'P_H1_87_77', '4.42', '9.01', '4.63', '4.38'),
            ('BNP', 'P_Q1_72_62', '1.52', '2.51', '0.91', '1.60'),
            ('ICBC', 'P_H1_72_65', '1.48', '3.22', '1.78', '1.44'),
        ]:
            with self.subTest(cp=cp):
                q = next(q for q in self.parse(cp)['candidates'] if q['structure_id'] == sid)
                self.assertEqual([Decimal(q['values'][k]) for k in ('net_premium', 'buy_leg_premium', 'sell_leg_premium')],
                                 list(map(Decimal, (net, buy, sell))))
                self.assertEqual(Decimal(q['calculated_net']), Decimal(calculated))
                self.assertEqual(q['net_basis'], 'supplied')

    def test_totsa_reverse_strikes_and_engie_missing_cells(self):
        q = self.parse('TOTSA')['candidates'][0]
        self.assertEqual((q['buy_put_strike'], q['sell_put_strike']), ('72', '62'))
        self.assertEqual(Decimal(q['values']['net_premium']), Decimal('1.5'))
        result = self.parse('ENGIE')
        self.assertEqual(set(result['missing_structure_ids']), {'P_H2_87_77', 'P_CAL_87_77'})
        self.assertTrue(all(q['effective_net'] is not None for q in result['candidates']))
        self.assertTrue(all(q['net_basis'] == 'supplied' for q in result['candidates']))
        # Preserve source values, including a suspicious repeated swap; never "fix" market data.
        q = next(q for q in result['candidates'] if q['structure_id'] == 'P_CAL_72_62')
        self.assertEqual(Decimal(q['values']['swap_ref']), Decimal('89.56'))
