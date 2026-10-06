"""Synthetic exact-structure extraction/review, isolated from live pricing data."""
from copy import deepcopy
from decimal import Decimal
from pathlib import Path
import unittest

from flexible_rfq_helpers import flexible_example
from rfq_platform.application.flexible_quotes import extract_quotes, approve_quotes, resolve_periods
from rfq_platform.application.response_corpus import read_response_blocks
from rfq_platform.domain.structures import DeliveryPeriod
from test_flexible_rfq_23_sept import load_23_sept_session

FIXTURES = Path(__file__).parent / 'fixtures' / 'flexible_rfq'
SEPT24 = Path(__file__).resolve().parents[1] / 'data/rfq-data-collection/24-Sept.md'


class TestExactQuoteParsing(unittest.TestCase):
    def setUp(self):
        self.session, self.responses = flexible_example()
        self.text = (FIXTURES / 'tenor_rows.txt').read_text()

    def test_three_layouts_match_sixteen_distinct_structures_and_values(self):
        expected = {q['structure_id']: q for q in self.responses['ANZ']['quotes']}
        for name in ('tenor_rows', 'strike_rows', 'tenor_blocks_with_legs'):
            with self.subTest(layout=name):
                result = extract_quotes((FIXTURES / (name + '.txt')).read_text(), self.session)
                self.assertEqual(len(result['candidates']), 16)
                self.assertEqual(result['missing_structure_ids'], [])
                self.assertEqual(len({c['structure_id'] for c in result['candidates']}), 16)
                for candidate in result['candidates']:
                    self.assertEqual(candidate['mapping_status'], 'matched')
                    self.assertEqual(float(candidate['values']['net_premium']), float(expected[candidate['structure_id']]['net_premium']))
                    if name == 'tenor_blocks_with_legs':
                        self.assertEqual(candidate['arithmetic_status'], 'consistent')
                    else:
                        self.assertIsNone(candidate['values']['buy_leg_premium'])
                        self.assertIsNone(candidate['values']['sell_leg_premium'])

    @unittest.skipUnless(SEPT24.is_file(), 'Optional 24-Sept response corpus absent')
    def test_exact_anz_24_sept_unlabelled_put_table_joins_all_structures(self):
        raw = next(block['text'] for block in read_response_blocks(SEPT24)
                   if block['counterparty_label'] == 'ANZ')
        session = load_23_sept_session()
        session['date'] = '2026-09-24'
        result = extract_quotes(raw, session)
        self.assertEqual(len(result['candidates']), 16)
        self.assertEqual(result['missing_structure_ids'], [])
        self.assertTrue(all(q['mapping_status'] == 'matched' and
                            q['values']['net_premium'] is not None and
                            q['values']['buy_leg_premium'] is not None and
                            q['values']['sell_leg_premium'] is not None
                            for q in result['candidates']))
        q = next(q for q in result['candidates'] if q['structure_id'] == 'P_Q1_72_62')
        self.assertEqual([Decimal(q['values'][field]) for field in
                          ('net_premium', 'buy_leg_premium', 'sell_leg_premium')],
                         list(map(Decimal, ('1.39', '2.40', '1.01'))))
        self.assertEqual(q['arithmetic_status'], 'consistent')
        self.assertGreaterEqual(len(q['source_lines']), 3)
        self.assertEqual(sum(q['arithmetic_status'] == 'consistent' for q in result['candidates']), 13)
        self.assertEqual({q['structure_id'] for q in result['candidates']
                          if q['arithmetic_status'] == 'mismatch'},
                         {'P_Q1_87_77', 'P_CAL_72_62', 'P_CAL_79_69'})

    @unittest.skipUnless(SEPT24.is_file(), 'Optional 24-Sept response corpus absent')
    def test_exact_scb_24_sept_auto_derives_missing_sell_legs(self):
        raw = next(block['text'] for block in read_response_blocks(SEPT24)
                   if block['counterparty_label'] == 'SCB')
        session = load_23_sept_session()
        session['date'] = '2026-09-24'
        result = extract_quotes(raw, session)
        self.assertEqual(len(result['candidates']), 16)
        self.assertEqual(result['missing_structure_ids'], [])
        q = next(q for q in result['candidates'] if q['structure_id'] == 'P_Q1_72_62')
        self.assertEqual(Decimal(q['values']['net_premium']), Decimal('1.53'))
        self.assertEqual(Decimal(q['values']['buy_leg_premium']), Decimal('2.29'))
        self.assertEqual(Decimal(q['values']['sell_leg_premium']), Decimal('0.76'))
        self.assertEqual(q['arithmetic_status'], 'consistent')
        self.assertTrue(all(
            q['values']['net_premium'] is not None and
            q['values']['buy_leg_premium'] is not None and
            q['values']['sell_leg_premium'] is not None and
            q['arithmetic_status'] == 'consistent'
            for q in result['candidates']
        ))

    @unittest.skipUnless(SEPT24.is_file(), 'Optional 24-Sept response corpus absent')
    def test_ordered_put_rows_need_adjacent_complete_reconciling_table(self):
        raw = next(block['text'] for block in read_response_blocks(SEPT24)
                   if block['counterparty_label'] == 'ANZ')
        session = load_23_sept_session()
        session['date'] = '2026-09-24'
        lines = raw.splitlines()
        header = next(i for i, line in enumerate(lines) if line.startswith('87 PUT'))
        put_table = lines[header:]
        without_puts = lines[:header]
        net_header = next(i for i, line in enumerate(without_puts) if line.startswith('TENOR SWAP REF'))
        before = without_puts[:net_header] + put_table + without_puts[net_header:]
        result = extract_quotes('\n'.join(before), session)
        self.assertEqual(sum(q['values']['buy_leg_premium'] is not None for q in result['candidates']), 16)

        p_header = lines.copy()
        p_header[header] = p_header[header].replace(' PUT', 'p')
        result = extract_quotes('\n'.join(p_header), session)
        self.assertEqual(sum(q['values']['buy_leg_premium'] is not None for q in result['candidates']), 16)

        short = lines[:-1]
        result = extract_quotes('\n'.join(short), session)
        self.assertTrue(all(q['values']['buy_leg_premium'] is None for q in result['candidates']))

        separated = lines[:header] + ['Unrelated quote narrative'] + lines[header:]
        result = extract_quotes('\n'.join(separated), session)
        self.assertTrue(all(q['values']['buy_leg_premium'] is None for q in result['candidates']))

    def draft(self, text=None):
        raw = text if text is not None else self.text
        return dict(raw_text=raw, cp_name='ANZ', rfq_a='16:20:00', received_at='2030-09-24T16:20:00+08:00',
                    parsed_at='2030-09-24T16:21:00+08:00', base_revision_id='test-revision',
                    result=extract_quotes(raw, self.session))

    def body(self, draft):
        return dict(terms_confirmed=True, review_note='Reviewed source and omitted synthetic disclaimer.',
                    selections=[dict(candidate_id=c['candidate_id'], structure_id=c['structure_id'])
                                for c in draft['result']['candidates'] if c['structure_id']])

    def approve(self, draft, body, previous=None):
        return approve_quotes(draft, body, self.session, previous, reviewer='test-reviewer',
                              reviewed_at='2030-09-24T16:25:00+08:00')

    def test_net_only_approval_and_partial_merge_preserve_evidence(self):
        draft = self.draft()
        body = self.body(draft)
        body['selections'] = body['selections'][:2]
        first = self.approve(draft, body)
        self.assertEqual(first['response_coverage'], 'partial')
        self.assertEqual(len(first['missing_structure_ids']), 14)
        self.assertIsNone(first['quotes'][0]['buy_leg_premium'])
        second_body = self.body(draft)
        second_body['selections'] = second_body['selections'][2:]
        second = self.approve(draft, second_body, first)
        self.assertEqual(len(second['quotes']), 16)
        self.assertEqual(second['response_coverage'], 'complete')
        self.assertEqual(len(second['source_messages']), 2)
        self.assertEqual(second['source_messages'][0]['raw_text'], self.text)
        self.assertEqual(first['quotes'], second['quotes'][:2])

    def test_missing_source_clock_uses_explicit_arrival_with_honest_provenance(self):
        draft = self.draft()
        for candidate in draft['result']['candidates']:
            candidate['quoted_at'] = None
            candidate['timestamp_basis'] = None
        approved = self.approve(draft, self.body(draft))
        self.assertTrue(all(q['quoted_at'] == draft['received_at'] for q in approved['quotes']))
        self.assertTrue(all(q['timestamp_basis'] == 'user_provided_arrival_MYT' for q in approved['quotes']))
        self.assertEqual(approved['source_messages'][0]['raw_text'], draft['raw_text'])

    def test_source_clock_is_preserved_unless_explicitly_corrected(self):
        draft = self.draft()
        draft['result']['candidates'][0].update(quoted_at='2030-09-24T16:17:00+08:00', timestamp_basis='source_clock')
        body = self.body(draft)
        approved = self.approve(draft, body)
        self.assertEqual(approved['quotes'][0]['quoted_at'], '2030-09-24T16:17:00+08:00')
        body['selections'][0].update(quoted_at='1620', change_confirmed=True)
        corrected = self.approve(draft, body)
        self.assertEqual(corrected['quotes'][0]['quoted_at'], '2030-09-24T16:20:00+08:00')
        self.assertEqual(corrected['quotes'][0]['source_evidence']['candidate']['quoted_at'], '2030-09-24T16:17:00+08:00')

    def test_duplicates_collapse_conflicts_require_choice(self):
        row = self.text.splitlines()[3]
        exact = extract_quotes(self.text + '\n' + row, self.session)
        self.assertEqual(len(exact['candidates']), 16)
        self.assertEqual(len(exact['candidates'][0]['source_lines']), 2)
        draft = self.draft(self.text + '\n' + row.replace('$2.10', '$2.11'))
        self.assertTrue(draft['result']['candidates'][0]['conflict'])
        body = self.body(draft)
        with self.assertRaises(ValueError):
            self.approve(draft, body)
        body['selections'] = body['selections'][:16]
        body['selections'][0]['reason'] = 'Selected original quote; later alternative excluded.'
        self.assertEqual(len(self.approve(draft, body)['quotes']), 16)

    def test_yearless_uses_request_not_current_year(self):
        periods = [DeliveryPeriod.from_dict(p) for p in self.session['delivery_periods']]
        self.assertEqual(len(resolve_periods('q1', periods)), 1)
        self.assertEqual(resolve_periods('q1', periods), resolve_periods("Q1 '31", periods))
        self.assertEqual(resolve_periods('C31', periods), resolve_periods('Cal31', periods))
        second = deepcopy(self.session['delivery_periods'][0])
        second.update(period_id='next', delivery_months=[m.replace('2031', '2032') for m in second['delivery_months']], label="Q1'32")
        periods.append(DeliveryPeriod.from_dict(second))
        self.assertEqual(len(resolve_periods('q1', periods)), 2)

    def test_arithmetic_mismatch_never_silently_fixed(self):
        text = (FIXTURES / 'tenor_blocks_with_legs.txt').read_text().replace('2.10 1.15 3.25', '9.10 1.15 3.25')
        draft = self.draft(text)
        candidate = draft['result']['candidates'][0]
        self.assertEqual(candidate['arithmetic_status'], 'mismatch')
        self.assertEqual(candidate['values']['net_premium'], '9.1')
        self.assertEqual(candidate['calculated_net'], '2.1')
        approved = self.approve(draft, self.body(draft))
        self.assertEqual(approved['quotes'][0]['effective_net'], '9.1')
        self.assertEqual(approved['quotes'][0]['arithmetic_status'], 'mismatch')

    def test_unknown_roles_require_manual_mapping_with_source_and_reason(self):
        draft = self.draft('Q131 80/70 2.1 1.15 3.25')
        self.assertFalse(draft['result']['candidates'])
        sid = self.session['requested_structures'][0]['structure_id']
        body = dict(terms_confirmed=True, review_note='Partial response reviewed', selections=[
            dict(source_line=1, structure_id=sid, values=dict(net_premium='2.10'))])
        with self.assertRaisesRegex(ValueError, 'Confirm'):
            self.approve(draft, body)
        body['selections'][0]['reason'] = 'FO confirmed numeric column roles with the CP'
        result = self.approve(draft, body)
        self.assertEqual(result['quotes'][0]['review_method'], 'manual_mapping')
        self.assertEqual(result['raw_text'], draft['raw_text'])

    def test_extra_columns_or_unknown_headers_do_not_leak_old_layout(self):
        draft = self.draft(self.text + '\nLower Put Higher Put\nQ131 1 2 3 4 5\n')
        self.assertEqual(len(draft['result']['candidates']), 16)
        extra = self.text.replace('$2.10', '$2.10 $99.00')
        self.assertEqual(len(extract_quotes(extra, self.session)['candidates']), 12)

    def test_invalid_float_nonfinite_unrequested_or_forged_audit_rejected(self):
        draft = self.draft()
        for patch in [dict(values={'net_premium': 2.1}), dict(values={'net_premium': 'NaN'}),
                      dict(structure_id='unrequested'), dict(reviewed_by='forged'),
                      dict(candidate_id='forged'), dict(values={'net_premium': '-1'})]:
            with self.subTest(patch=patch):
                body = self.body(draft)
                body['selections'][0].update(patch)
                with self.assertRaises(ValueError):
                    self.approve(draft, body)

    def test_zero_is_valid_missing_not_zero_and_terms_are_required(self):
        draft = self.draft(self.text.replace('$2.10', '$0.00'))
        body = self.body(draft)
        self.assertEqual(self.approve(draft, body)['quotes'][0]['net_premium'], '0')
        body['terms_confirmed'] = 'true'
        with self.assertRaises(ValueError):
            self.approve(draft, body)

    def test_out_of_scope_preserved_not_mapped_by_width(self):
        result = extract_quotes(self.text.replace('80p/70p', '81p/71p'), self.session)
        self.assertEqual(sum(c['mapping_status'] == 'out_of_scope' for c in result['candidates']), 4)
        self.assertEqual(len(result['missing_structure_ids']), 4)

    def test_replacement_needs_explicit_reason(self):
        draft = self.draft()
        body = self.body(draft)
        saved = self.approve(draft, body)
        with self.assertRaisesRegex(ValueError, 'replacement'):
            self.approve(draft, body, saved)

    def test_confirmation_replaces_typed_reason_without_losing_evidence(self):
        draft = self.draft()
        body = self.body(draft)
        choice = body['selections'][0]
        original = draft['result']['candidates'][0]['values']
        choice['values'] = dict(original, net_premium='2.123')
        with self.assertRaises(ValueError):
            self.approve(draft, body)
        choice['change_confirmed'] = 'true'
        with self.assertRaises(ValueError):
            self.approve(draft, body)
        choice['change_confirmed'] = True
        saved = self.approve(draft, body)
        row = next(q for q in saved['quotes'] if q['structure_id'] == choice['structure_id'])
        self.assertEqual(row['net_premium'], '2.123')
        self.assertTrue(row['change_confirmed'])
        self.assertEqual(row['source_evidence']['original_values'], original)
        self.assertEqual(row['review_reason'], '')


if __name__ == '__main__':
    unittest.main()
