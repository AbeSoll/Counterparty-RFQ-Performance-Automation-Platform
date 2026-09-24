from copy import deepcopy
from pathlib import Path
import sys
import unittest

if str(Path(__file__).parent) not in sys.path:
    sys.path.insert(0, str(Path(__file__).parent))

from flexible_rfq_helpers import flexible_example
from rfq_platform.application.flexible_quotes import extract_quotes, approve_quotes
from rfq_platform.domain.structure_snapshot import flexible_payload


class TestFlexibleQuoteHardening(unittest.TestCase):
    def setUp(self):
        self.session, _ = flexible_example()

    def parse(self, text):
        return extract_quotes(text, self.session)

    def test_integer_chain_never_matches_fractional_requested_strike(self):
        for s in self.session['requested_structures']:
            if s['buy_put_strike'] == '80':
                s['buy_put_strike'] = '80.5'
        result = self.parse('Tenor Q131 1H31\nBuy 80P 3.25 4.25\nSell 70P 1.15 1.25')
        self.assertFalse(result['candidates'])

    def test_decimal_chain_matches_exactly_and_preserves_both_leg_sources(self):
        for s in self.session['requested_structures']:
            if s['buy_put_strike'] == '80':
                s['buy_put_strike'] = '80.50'
        result = self.parse('Tenor Q131 1H31\nBuy 80.5P 3.25 4.25\nSell 70.00P 1.15 1.25')
        self.assertEqual(len(result['candidates']), 2)
        for q in result['candidates']:
            self.assertEqual(q['mapping_status'], 'matched')
            self.assertEqual(q['source_lines'], [2, 3])
            self.assertIsNone(q['values']['net_premium'])
            self.assertEqual(q['arithmetic_status'], 'derived_only')

    def test_swap_before_and_after_transposed_table_is_not_lost(self):
        body = 'Tenor Q131 1H31\n80/70 2.10 (3.25/1.15) 3.00 (4.25/1.25)'
        for text in ('Swap 88.01 86.02\n' + body, r'\[Swap 88.01 86.02' + '\n' + body, body + '\nSwap ref 88.01 86.02'):
            with self.subTest(text=text):
                result = self.parse(text)
                self.assertEqual([q['values']['swap_ref'] for q in result['candidates']], ['88.01', '86.02'])
                swap_line = 3 if text.startswith('Tenor') else 1
                self.assertTrue(all(swap_line in q['source_lines'] for q in result['candidates']))

    def test_chain_tables_do_not_mix_periods_prices_or_clocks(self):
        text = ('17:00:00\nTenor Q131 1H31\nSwap 88 86\nBuy 80P 3.25 4.25\nSell 70P 1.15 1.25\n'
                '17:05:00\nTenor 2H31 Cal31\nSwap 82 84\nBuy 80P 6.25 5.25\nSell 70P 2.15 2.25')
        result = self.parse(text)
        self.assertEqual(len(result['candidates']), 4)
        self.assertEqual([q['effective_net'] for q in result['candidates']], ['2.1', '3', '4.1', '3'])
        self.assertEqual([q['values']['swap_ref'] for q in result['candidates']], ['88', '86', '82', '84'])
        self.assertEqual([q['quoted_at'][11:19] for q in result['candidates']], ['17:00:00'] * 2 + ['17:05:00'] * 2)

    def test_swap_between_tables_is_not_assigned_to_either_table_by_guessing(self):
        result = self.parse('Tenor Q131 1H31\n80/70 2.1 3\nSwap 82 84\n'
                            '17:05:00\nTenor 2H31 Cal31\n80/70 4.1 3')
        self.assertEqual(len(result['candidates']), 4)
        self.assertTrue(all(q['values']['swap_ref'] is None for q in result['candidates']))
        self.assertIn(3, [line['source_line'] for line in result['unmapped_lines']])

    def test_old_saved_net_is_not_relabelled_as_cp_supplied(self):
        quote = dict(structure_id=self.session['requested_structures'][0]['structure_id'],
                     net_premium='2.1', buy_leg_premium='3.25', sell_leg_premium='1.15',
                     source_evidence={'original_values': {'net_premium': '2.1'}})
        response = {'ANZ': {'quotes': [quote]}}
        original = deepcopy(response)
        payload = flexible_payload(self.session, response, {})
        saved = payload['approved_cps']['ANZ']['quotes'][0]
        self.assertEqual(saved['net_basis'], 'legacy_recorded')
        self.assertEqual(saved['effective_net'], '2.1')
        again = flexible_payload(self.session, payload['approved_cps'], {})
        self.assertEqual(again['approved_cps']['ANZ']['quotes'][0]['net_basis'], 'legacy_recorded')
        self.assertEqual(response, original)

    def test_review_cannot_approve_when_all_prices_are_cleared(self):
        raw = 'Q131 80/70 2.1'
        result = self.parse(raw)
        q = result['candidates'][0]
        draft = dict(raw_text=raw, cp_name='ANZ', rfq_a='17:00:00', received_at='2030-09-24T17:00:00+08:00',
                     parsed_at='2030-09-24T17:01:00+08:00', base_revision_id='test', result=result)
        body = dict(terms_confirmed=True, review_note='Partial response', selections=[dict(
            candidate_id=q['candidate_id'], structure_id=q['structure_id'], values={}, reason='Cleared')])
        with self.assertRaisesRegex(ValueError, 'missing net'):
            approve_quotes(draft, body, self.session, None, reviewer='test', reviewed_at='2030-09-24T17:02:00+08:00')

    def test_conflicting_or_differently_timed_chain_legs_need_manual_review(self):
        for extra in ('Buy 80P 9 10\n', '17:05:00\n'):
            result = self.parse('17:00:00\nTenor Q131 1H31\nBuy 80P 3.25 4.25\n' + extra + 'Sell 70P 1.15 1.25')
            self.assertFalse(result['candidates'])
            self.assertTrue(result['unmapped_lines'])

    def test_decimal_mli_totsa_and_single_rows_do_not_drop_trailing_text(self):
        for s in self.session['requested_structures']:
            if s['buy_put_strike'] == '80': s['buy_put_strike'] = '80.5'
        for raw in ("Q1'31 x88\n80.5/70 ... 3.25/1.15",
                    'put spread low put high put swap\nQ131 70/80.5 2.10 1.15 3.25 88',
                    'Q131 80.5/70 2.10'):
            with self.subTest(raw=raw):
                self.assertEqual(self.parse(raw)['candidates'][0]['mapping_status'], 'matched')
                self.assertFalse(self.parse(raw + ' unexpected column')['candidates'])

    def test_nearby_block_clocks_are_not_collapsed(self):
        result = self.parse('17:06:16\nQ131 80/70 2.10\n17:06:26\n1H31 80/70 3.00')
        self.assertEqual([q['quoted_at'][11:19] for q in result['candidates']], ['17:06:16', '17:06:26'])
        self.assertTrue(all(q['timestamp_basis'] == 'message_clock_on_rfq_date_MYT_review_required' for q in result['candidates']))

    def test_derived_net_approval_preserves_null_supplied_net_and_source(self):
        raw = "17:34:54\nQ1'31 x88.01\n80/70 ... 3.25/1.15"
        draft = dict(raw_text=raw, cp_name='ANZ', rfq_a='17:34:54', received_at='2030-09-24T17:34:54+08:00',
                     parsed_at='2030-09-24T17:35:00+08:00', base_revision_id='test', result=self.parse(raw))
        original = deepcopy(draft)
        q = draft['result']['candidates'][0]
        body = dict(terms_confirmed=True, review_note='Partial leg-only response reviewed',
                    selections=[dict(candidate_id=q['candidate_id'], structure_id=q['structure_id'])])
        saved = approve_quotes(draft, body, self.session, None, reviewer='test', reviewed_at='2030-09-24T17:36:00+08:00')
        quote = saved['quotes'][0]
        self.assertIsNone(quote['net_premium'])
        self.assertEqual(quote['calculated_net'], '2.1')
        self.assertEqual(quote['effective_net'], '2.1')
        self.assertEqual(quote['net_basis'], 'derived_from_legs')
        self.assertEqual(quote['arithmetic_status'], 'derived_only')
        self.assertIsNone(quote['source_evidence']['original_values']['net_premium'])
        self.assertEqual(draft, original)

    def test_missing_and_negative_derived_net_block_approval_zero_is_valid(self):
        for buy, sell, allowed in [('0', '0', True), ('1', '2', False)]:
            with self.subTest(buy=buy, sell=sell):
                raw = f"Q1'31 x88.01\n80/70 ... {buy}/{sell}"
                result = self.parse(raw)
                q = result['candidates'][0]
                draft = dict(raw_text=raw, cp_name='ANZ', rfq_a='17:00:00', received_at='2030-09-24T17:00:00+08:00',
                             parsed_at='2030-09-24T17:01:00+08:00', base_revision_id='test', result=result)
                body = dict(terms_confirmed=True, review_note='Partial response',
                            selections=[dict(candidate_id=q['candidate_id'], structure_id=q['structure_id'])])
                if allowed:
                    saved = approve_quotes(draft, body, self.session, None, reviewer='test', reviewed_at='2030-09-24T17:02:00+08:00')
                    self.assertEqual(saved['quotes'][0]['effective_net'], '0')
                else:
                    with self.assertRaises(ValueError):
                        approve_quotes(draft, body, self.session, None, reviewer='test', reviewed_at='2030-09-24T17:02:00+08:00')
