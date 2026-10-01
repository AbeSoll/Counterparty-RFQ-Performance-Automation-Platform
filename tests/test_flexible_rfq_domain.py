from copy import deepcopy
from decimal import Decimal, localcontext
import unittest

from flexible_rfq_helpers import flexible_example, legacy_example
from rfq_platform.domain.structures import (
    DeliveryPeriod,
    PutSpreadStructure,
    QuoteValues,
    calculate_leg_barrels,
    preset_months,
    validate_request,
)
from rfq_platform.domain.structure_snapshot import flexible_payload, flexible_content_hash, structure_read_model


class TestFlexiblePeriods(unittest.TestCase):
    def test_supported_presets_and_aliases(self):
        cases = {'Jan 27': (1, '2027-01', '2027-01'), "Q1 '27": (3, '2027-01', '2027-03'),
                 'Q4 2027': (3, '2027-10', '2027-12'), "1H'27": (6, '2027-01', '2027-06'),
                 'H127': (6, '2027-01', '2027-06'), '2h27': (6, '2027-07', '2027-12'),
                 'H227': (6, '2027-07', '2027-12'), 'Cal27': (12, '2027-01', '2027-12')}
        for label, expected in cases.items():
            with self.subTest(label=label):
                months = preset_months(label)
                self.assertEqual((len(months), months[0], months[-1]), expected)

    def test_no_year_or_unknown_alias_is_invented(self):
        for label in ('q1', '1H', 'Cal', 'C27', 'Q527', 'Q10000', ''):
            with self.subTest(label=label), self.assertRaises(ValueError):
                preset_months(label)

    def test_custom_schedule_can_cross_year_without_claiming_bot_support(self):
        period = DeliveryPeriod('custom', 'Winter alternatives', ['2027-11', '2027-12', '2028-02'])
        self.assertEqual(period.delivery_months, ('2027-11', '2027-12', '2028-02'))
        self.assertIsNone(period.monthly_quantities_bbl)

    def test_invalid_schedules_and_quantities_rejected(self):
        for months in ([], ['2027-13'], ['2027-00'], ['2027-01', '2027-01'], ['2027-02', '2027-01'], ['27-01']):
            with self.subTest(months=months), self.assertRaises(ValueError):
                DeliveryPeriod('p', 'Custom', months)
        for quantities in ([], ['-1'], ['0'], [True], ['NaN'], ['500000', '500000']):
            with self.subTest(quantities=quantities), self.assertRaises(ValueError):
                DeliveryPeriod('p', 'Jan27', ['2027-01'], quantities)

    def test_preset_label_must_agree_with_saved_months(self):
        with self.assertRaisesRegex(ValueError, 'conflicts'):
            DeliveryPeriod('p', '1H27', ['2027-01'])

    def test_unknown_or_missing_terms_are_not_silently_dropped(self):
        for row in ({'period_id': 'p'}, {'period_id': 'p', 'label': 'Jan27', 'delivery_months': ['2027-01'], 'unit': 'tonnes'}):
            with self.assertRaises(ValueError):
                DeliveryPeriod.from_dict(row)
        with self.assertRaises(ValueError):
            PutSpreadStructure.from_dict(dict(structure_id='s', period_id='p', buy_put_strike='72', sell_put_strike='62', ratio='2:1'))


class TestExactStructures(unittest.TestCase):
    def setUp(self):
        self.period = DeliveryPeriod('p', "Q1'27", preset_months('Q127'))

    def test_three_same_width_pairs_have_distinct_economic_keys(self):
        pairs = [('72', '62'), ('79', '69'), ('87', '77')]
        rows = [PutSpreadStructure(f's{i}', 'p', upper, lower) for i, (upper, lower) in enumerate(pairs)]
        self.assertEqual({s.width for s in rows}, {Decimal('10')})
        self.assertEqual(len({s.economic_key(self.period) for s in rows}), 3)

    def test_ids_labels_and_decimal_spelling_do_not_define_economics(self):
        first = PutSpreadStructure('one', 'p', '72.00', '62')
        other_period = DeliveryPeriod('other', 'First quarter', self.period.delivery_months)
        second = PutSpreadStructure('two', 'other', '72', '62.000')
        self.assertEqual(first.economic_key(self.period), second.economic_key(other_period))
        quantities = DeliveryPeriod('p', 'Q127', self.period.delivery_months, ['500000'] * 3)
        self.assertNotEqual(first.economic_key(self.period), first.economic_key(quantities))

    def test_decimal_precision_independent_of_process_context(self):
        with localcontext() as context:
            context.prec = 6
            row = PutSpreadStructure('s', 'p', '72.00000000000000000000000001', '72')
            self.assertEqual(row.width, Decimal('0.00000000000000000000000001'))

    def test_bad_strikes_types_and_other_products_rejected(self):
        for upper, lower in [('62', '72'), ('72', '72'), ('0', '-10'), ('NaN', '62'), ('Infinity', '62'),
                             (72.1, '62'), (True, '62'), ('1e9999', '62'), ('1e28', '62')]:
            with self.subTest(upper=upper), self.assertRaises(ValueError):
                PutSpreadStructure('s', 'p', upper, lower)
        with self.assertRaises(ValueError):
            PutSpreadStructure('s', 'p', '72', '62', product='COLLAR')

    def test_sparse_requests_and_duplicate_economics(self):
        session, _ = flexible_example()
        session['requested_structures'] = session['requested_structures'][:3] + session['requested_structures'][-1:]
        periods, rows = validate_request(session['delivery_periods'], session['requested_structures'])
        self.assertEqual(len(rows), 4)
        duplicate = {**session['requested_structures'][0], 'structure_id': 'another-id'}
        with self.assertRaisesRegex(ValueError, 'Duplicate economic'):
            validate_request(session['delivery_periods'], session['requested_structures'] + [duplicate])


class TestQuoteContract(unittest.TestCase):
    def test_put_spread_five_case_derivation(self):
        cases = (
            ({'buy_leg_premium': '2.29', 'sell_leg_premium': '0.76'}, '1.53', '2.29', '0.76', 'consistent'),
            ({'net_premium': '1.53', 'buy_leg_premium': '2.29'}, '1.53', '2.29', '0.76', 'consistent'),
            ({'net_premium': '1.53', 'sell_leg_premium': '0.76'}, '1.53', '2.29', '0.76', 'consistent'),
            ({'net_premium': '1.53'}, '1.53', None, None, 'not_checkable'),
            ({'net_premium': '1.54', 'buy_leg_premium': '2.29', 'sell_leg_premium': '0.76'},
             '1.54', '2.29', '0.76', 'mismatch'),
        )
        for supplied, net, buy, sell, status in cases:
            with self.subTest(supplied=supplied):
                original = supplied.copy()
                derived = QuoteValues.derive_missing(supplied)
                values = QuoteValues.from_dict(derived)
                self.assertEqual(supplied, original)
                self.assertEqual(values.net_premium, Decimal(net))
                self.assertEqual(values.buy_leg_premium, Decimal(buy) if buy else None)
                self.assertEqual(values.sell_leg_premium, Decimal(sell) if sell else None)
                self.assertEqual(values.effective_net, Decimal(net))
                self.assertEqual(values.arithmetic_status, status)
                # Verify direct constructor with auto_derive=True matches
                direct = QuoteValues(**supplied, auto_derive=True)
                self.assertEqual(direct.effective_net, Decimal(net))
                self.assertEqual(direct.arithmetic_status, status)
        insufficient_buy = QuoteValues.derive_missing({'net_premium': '2.50', 'buy_leg_premium': '1.50'})
        self.assertIsNone(insufficient_buy.get('sell_leg_premium'))

    def test_net_only_and_missing_values_are_not_filled(self):
        values = QuoteValues(net_premium='2.10')
        self.assertIsNone(values.buy_leg_premium)
        self.assertIsNone(values.sell_leg_premium)
        self.assertIsNone(values.calculated_net)
        self.assertEqual(values.arithmetic_status, 'not_checkable')
        self.assertEqual(QuoteValues(net_premium='0').net_premium, Decimal('0'))

    def test_leg_math_keeps_quoted_and_calculated_net_separate(self):
        values = QuoteValues(net_premium='6', buy_leg_premium='6.50', sell_leg_premium='1.50')
        self.assertEqual(values.calculated_net, Decimal('5'))
        self.assertEqual(values.net_premium, Decimal('6'))
        self.assertEqual(values.arithmetic_status, 'mismatch')
        self.assertEqual(QuoteValues(buy_leg_premium='6.50', sell_leg_premium='1.50').arithmetic_status, 'derived_only')

    def test_auto_derive_missing_legs(self):
        # 1. Net & Buy present -> derive Sell
        v1 = QuoteValues(net_premium='1.53', buy_leg_premium='2.29', auto_derive=True)
        self.assertEqual(v1.sell_leg_premium, Decimal('0.76'))
        self.assertEqual(v1.calculated_net, Decimal('1.53'))
        self.assertEqual(v1.arithmetic_status, 'consistent')

        # 2. Net & Sell present -> derive Buy
        v2 = QuoteValues(net_premium='1.53', sell_leg_premium='0.76', auto_derive=True)
        self.assertEqual(v2.buy_leg_premium, Decimal('2.29'))
        self.assertEqual(v2.calculated_net, Decimal('1.53'))
        self.assertEqual(v2.arithmetic_status, 'consistent')

        # 3. Buy & Sell present, net missing -> does not derive net if derive_net=False
        v3 = QuoteValues(buy_leg_premium='2.29', sell_leg_premium='0.76', auto_derive=True, derive_net=False)
        self.assertIsNone(v3.net_premium)
        self.assertEqual(v3.arithmetic_status, 'derived_only')

        # 4. Buy & Sell present, net missing -> derives net if derive_net=True
        v4 = QuoteValues(buy_leg_premium='2.29', sell_leg_premium='0.76', auto_derive=True, derive_net=True)
        self.assertEqual(v4.net_premium, Decimal('1.53'))
        self.assertEqual(v4.arithmetic_status, 'consistent')

        # 5. Buy < Net -> does not derive negative sell
        v5 = QuoteValues(net_premium='2.50', buy_leg_premium='1.50', auto_derive=True)
        self.assertIsNone(v5.sell_leg_premium)

        # 6. derive_missing classmethod dict roundtrip
        d = QuoteValues.derive_missing({'net_premium': '1.53', 'buy_leg_premium': '2.29'})
        self.assertEqual(d['sell_leg_premium'], '0.76')

    def test_volume_allocation_percentage_parsing_and_validation(self):
        # Explicit percentage parsing and string stripping
        values = QuoteValues(net_premium='2.10', upper_volume_allocation_pct='50%', lower_volume_allocation_pct='50%')
        self.assertEqual(values.upper_volume_allocation_pct, Decimal('50'))
        self.assertEqual(values.lower_volume_allocation_pct, Decimal('50'))

        # Dict alias parsing (upper_put_volume_pct / lower_put_volume_pct)
        from_dict_values = QuoteValues.from_dict({
            'net_premium': '2.10',
            'upper_put_volume_pct': '60',
            'lower_put_volume_pct': '40',
        })
        self.assertEqual(from_dict_values.upper_volume_allocation_pct, Decimal('60'))
        self.assertEqual(from_dict_values.lower_volume_allocation_pct, Decimal('40'))

        # Negative percentages rejected
        with self.assertRaises(ValueError):
            QuoteValues(upper_volume_allocation_pct='-10')

    def test_calculate_leg_barrels_with_arbitrary_precision(self):
        # 500k bbl at 50% = 250k bbl
        self.assertEqual(calculate_leg_barrels(500000, 50), Decimal('250000'))
        self.assertEqual(calculate_leg_barrels('500000', '50%'), Decimal('250000'))
        # 750k bbl at 33.3333%
        self.assertEqual(calculate_leg_barrels('750000', '33.3333'), Decimal('249999.7500'))
        # Missing values return None safely
        self.assertIsNone(calculate_leg_barrels(None, 50))
        self.assertIsNone(calculate_leg_barrels(500000, None))
        self.assertIsNone(calculate_leg_barrels('invalid', 50))

    def test_quote_values_leg_barrels_helpers_and_price_summary(self):
        values = QuoteValues(net_premium='2.10', upper_volume_allocation_pct='60', lower_volume_allocation_pct='40')
        self.assertEqual(values.upper_leg_barrels(500000), Decimal('300000'))
        self.assertEqual(values.lower_leg_barrels(500000), Decimal('200000'))
        summary = values.price_summary(monthly_quantity_bbl=500000)
        self.assertEqual(summary.get('upper_leg_barrels'), '300000')
        self.assertEqual(summary.get('lower_leg_barrels'), '200000')

    def test_net_only_can_be_reviewed_and_retains_absent_legs(self):
        session, responses = flexible_example(net_only=True)
        result = flexible_payload(session, responses, {})
        self.assertTrue(all(q['buy_leg_premium'] is None and q['sell_leg_premium'] is None
                            for q in result['approved_cps']['ANZ']['quotes']))
        self.assertEqual(result['approved_cps']['ANZ']['quotes'][0]['review_status'], 'approved')
        self.assertEqual(result['approved_cps']['ANZ']['quotes'][0]['submitted_values']['net_premium'], '2.10')

    def test_unreviewed_rows_never_auto_approve_and_invalid_legs_block_approval(self):
        session, responses = flexible_example()
        quote = responses['ANZ']['quotes'][0]
        quote['net_premium'] = '999'
        result = flexible_payload(session, responses, {})
        self.assertEqual(result['approved_cps']['ANZ']['quotes'][0]['arithmetic_status'], 'mismatch')
        self.assertEqual(result['approved_cps']['ANZ']['quotes'][0]['effective_net'], '999')
        quote['buy_leg_premium'] = '1.00'
        quote['sell_leg_premium'] = '3.00'
        with self.assertRaisesRegex(ValueError, 'invalid leg prices'):
            flexible_payload(session, responses, {})

    def test_reference_unknown_duplicate_and_naive_time_rejected(self):
        for edit in ('unknown', 'duplicate', 'timestamp', 'reviewer', 'terms'):
            with self.subTest(edit=edit), self.assertRaises(ValueError):
                session, responses = flexible_example()
                quote = responses['ANZ']['quotes'][0]
                if edit == 'unknown': quote['structure_id'] = 'missing'
                if edit == 'duplicate': responses['ANZ']['quotes'].append(deepcopy(quote))
                if edit == 'timestamp': quote['quoted_at'] = '16:00:00'
                if edit == 'reviewer': quote.pop('reviewed_by')
                if edit == 'terms': quote['terms_confirmed'] = False
                flexible_payload(session, responses, {})

    def test_canonical_hash_ignores_collection_order_not_price_changes(self):
        session, responses = flexible_example()
        before = flexible_content_hash(flexible_payload(session, responses, {}))
        session['delivery_periods'].reverse()
        session['requested_structures'].reverse()
        responses['ANZ']['quotes'].reverse()
        self.assertEqual(before, flexible_content_hash(flexible_payload(session, responses, {})))
        responses['ANZ']['quotes'][0].update(net_premium='5.66', review_status='needs_review')
        self.assertNotEqual(before, flexible_content_hash(flexible_payload(session, responses, {})))

    def test_legacy_projection_retains_recorded_values_without_mutation(self):
        session, responses = legacy_example()
        payload = dict(session=session, approved_cps=responses, insight_ratings={})
        before = deepcopy(payload)
        result = structure_read_model(payload)
        self.assertEqual(payload, before)
        self.assertEqual(result['source_snapshot_version'], 1)
        self.assertEqual(len(result['session']['requested_structures']), 8)
        self.assertTrue(all(s['buy_put_strike'] is None for s in result['session']['requested_structures']))
        quote = result['responses']['ANZ']['quotes'][0]
        self.assertEqual(quote['recorded_buy_put_strike'], '80')
        self.assertEqual(quote['swap_ref'], '81')
        self.assertIsNone(quote['buy_leg_premium'])

    def test_unknown_legacy_schedule_and_strike_stay_unknown(self):
        session = dict(tenor_band_pairs=[dict(tenor='legacy unusual', band='-5')])
        result = structure_read_model(dict(session=session, approved_cps={}))
        self.assertIsNone(result['session']['delivery_periods'][0]['delivery_months'])
        self.assertIn('Unverified delivery schedule', result['warnings'][0])


if __name__ == '__main__':
    unittest.main()
