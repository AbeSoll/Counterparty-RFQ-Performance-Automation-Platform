"""Synthetic monthly-first pricing contracts; no real Bloomberg or RFQ data."""
from copy import deepcopy
from decimal import Decimal, localcontext
from fractions import Fraction
from pathlib import Path
import sys
import unittest

if str(Path(__file__).parent) not in sys.path:
    sys.path.insert(0, str(Path(__file__).parent))

from test_bop_benchmarks import fixture, monthly_fixture
from rfq_platform.application.bop_benchmarks import fetch_bop_benchmarks, prepare_bop_request, validate_config
from rfq_platform.application.benchmark_workflow import BenchmarkRequestError
from rfq_platform.domain.monthly_strip import aggregate_monthly_strip, _project_average


def monthly_catalogue(label="Cal'27", *, standard=False):
    session, config, client = monthly_fixture(label)
    parent = config['mappings'][0]
    entries = []
    for i, leg in enumerate(parent['monthly_legs']):
        mapping = {k:deepcopy(v) for k,v in parent.items() if k not in ('monthly_legs','valuation_method')}
        mapping.update(delivery_months=[leg['month']], monthly_quantities_bbl=[parent['monthly_quantities_bbl'][i]],
                       **{k:v for k,v in leg.items() if k!='month'}, standard_atm_verified=True)
        entries.append(mapping)
    config['mappings'] = entries
    if standard:
        session = dict(session_id='20261004-01', date='2026-10-04', exercise_sequence=1,
            rfq_t='16:00:00', commodity='Brent', tenor_band_pairs=[dict(tenor=label,band='-7')], bbg_benchmarks={})
        for row in client.response['securities'].values():
            row['fields']['TEST_FORWARD'] = '72'
    return session, config, client


class MonthlyBenchmarkPathTests(unittest.TestCase):
    def test_unverified_months_explain_the_block_without_enabling_aggregation(self):
        session, config, client = monthly_catalogue("Q1'27")
        for mapping in config['mappings']:
            mapping.pop('monthly_settlement_verified')
        before = deepcopy(config)
        plan = prepare_bop_request(session, config)
        self.assertFalse(plan['ready'])
        self.assertIn('monthly settlement is not verified', plan['rows'][0]['issue'])
        self.assertEqual(config, before)
        with self.assertRaises(BenchmarkRequestError):
            fetch_bop_benchmarks(session, config, client)
        self.assertEqual(client.calls, [])

    def test_missing_months_and_rfq_terms_are_identified_together(self):
        session, config, client = monthly_catalogue("Q3'27")
        config['mappings'] = config['mappings'][2:]
        session['requested_structures'][0].update(quote_basis=None, settlement_convention=None)
        plan = prepare_bop_request(session, config)
        self.assertFalse(plan['ready'])
        self.assertIn('missing monthly mappings: 2027-07, 2027-08', plan['rows'][0]['issue'])
        self.assertNotIn('MONTHLY_STRIP / INDEPENDENT_MONTHLY', plan['rows'][0]['issue'])
        self.assertEqual(client.calls, [])

    def test_standard_monthly_issue_identifies_atm_verification(self):
        session, config, client = monthly_catalogue("Q1'27", standard=True)
        config['mappings'][0]['standard_atm_verified'] = False
        plan = prepare_bop_request(session, config)
        self.assertFalse(plan['ready'])
        self.assertIn('common strikes for standard ATM averaging are not verified', plan['rows'][0]['issue'])

    def test_monthly_quantity_mismatch_is_reported(self):
        session, config, client = monthly_catalogue("Q1'27")
        config['mappings'][0]['monthly_quantities_bbl'] = ['100000']
        plan = prepare_bop_request(session, config)
        self.assertFalse(plan['ready'])
        self.assertIn('BOP monthly quantities differ from this RFQ', plan['rows'][0]['issue'])

    def test_monthly_catalogue_covers_every_quarter_half_calendar_in_both_modes(self):
        for standard in (False, True):
            for year in (27,28):
                for label in ('Q1','Q2','Q3','Q4','1H','2H','Cal'):
                    with self.subTest(standard=standard,year=year,label=label):
                        session, config, client = monthly_catalogue(f"{label}'{year}", standard=standard)
                        plan = prepare_bop_request(session, config)
                        self.assertTrue(plan['ready'], plan)
                        self.assertTrue(plan['rows'][0]['mapping']['derived_from_monthly_mappings'])
                        result = fetch_bop_benchmarks(session, config, client)
                        self.assertTrue(result['complete'], result)
                        row = next(iter(result['benchmarks'].values()))
                        self.assertEqual(row['premium' if standard else 'net_premium'], '1.12')
                        self.assertEqual(len(client.calls[0][0]),len(config['mappings'])*2)
                        self.assertEqual(len(row['provenance']['monthly_values']),len(config['mappings']))
                        if standard:
                            self.assertEqual(row['atm_strike'], '72')
                            self.assertEqual(row['lower_strike'], '65')
                            self.assertEqual(row['bop_id'], '')

    def test_one_twelve_month_catalogue_prices_all_requested_overlapping_periods(self):
        session, config, client = monthly_catalogue()
        session['delivery_periods'], session['requested_structures'] = [], []
        for label in ('Q1','Q2','Q3','Q4','1H','2H','Cal'):
            period_session, _, _ = monthly_fixture(f"{label}'27")
            period = period_session['delivery_periods'][0]
            structure = period_session['requested_structures'][0]
            period['period_id'] = label
            structure.update(period_id=label,structure_id=label)
            session['delivery_periods'].append(period)
            session['requested_structures'].append(structure)
        result = fetch_bop_benchmarks(session, config, client)
        self.assertTrue(result['complete'], result)
        self.assertEqual(result['count'], 7)
        self.assertEqual(len(client.calls),1)
        self.assertEqual(len(client.calls[0][0]),24)
        self.assertTrue(all(q['net_premium']=='1.12' for q in result['benchmarks'].values()))

    def test_missing_ambiguous_unverified_or_wrong_year_never_fetches(self):
        for problem in ('missing','duplicate','unverified','wrong_year','different_strikes','different_size'):
            session, config, client = monthly_catalogue("Q1'27", standard=True)
            if problem=='missing': config['mappings'].pop()
            if problem=='duplicate': config['mappings'].append(deepcopy(config['mappings'][0]))
            if problem=='unverified': config['mappings'][0]['standard_atm_verified']=False
            if problem=='wrong_year': config['mappings'][0]['delivery_months']=['2028-01']
            if problem=='different_strikes': config['mappings'][0].update(buy_put_strike='73',sell_put_strike='66')
            if problem=='different_size': config['mappings'][0]['monthly_quantities_bbl']=['100000']
            with self.subTest(problem=problem):
                self.assertFalse(prepare_bop_request(session,config)['ready'])
                with self.assertRaises(BenchmarkRequestError): fetch_bop_benchmarks(session,config,client)
                self.assertEqual(client.calls,[])

    def test_flexible_does_not_infer_monthly_settlement_or_substitute_a_whole_period(self):
        for basis, settlement in (('WHOLE_PERIOD_APO','SINGLE_PERIOD'),):
            session, config, client = monthly_catalogue("Q1'27")
            session['requested_structures'][0].update(quote_basis=basis, settlement_convention=settlement)
            self.assertFalse(prepare_bop_request(session,config)['ready'])
            with self.assertRaises(BenchmarkRequestError): fetch_bop_benchmarks(session,config,client)
            self.assertEqual(client.calls,[])

    def test_reference_average_uses_all_months_without_claiming_settlement_verification(self):
        from test_bop_benchmarks import BopMappingTests
        for label in ('Q1','Q2','Q3','Q4','1H','2H','Cal'):
            with self.subTest(label=label):
                session, config, client = monthly_catalogue(f"{label}'27")
                session['requested_structures'][0].update(quote_basis=None, settlement_convention=None)
                session['delivery_periods'][0].pop('monthly_quantities_bbl')
                for mapping in config['mappings']:
                    for field in ('monthly_settlement_verified', 'standard_atm_verified', 'quote_basis', 'settlement_convention'):
                        mapping.pop(field, None)
                before = deepcopy((session, config))
                plan = prepare_bop_request(session, config)
                self.assertTrue(plan['ready'], plan)
                result = fetch_bop_benchmarks(session, config, client)
                self.assertTrue(result['complete'], result)
                row = result['benchmarks']['s1']
                self.assertEqual(row['net_premium'], '1.12')
                self.assertEqual(row['provenance']['valuation_method'], 'monthly_reference_average')
                self.assertNotIn('monthly_settlement_verified', row['provenance']['mapping'])
                self.assertEqual(row['provenance']['aggregation']['method'], 'equal_monthly_reference_average')
                self.assertEqual(len(client.calls), 1)
                self.assertEqual(len(client.calls[0][0]), len(config['mappings']) * 2)
                self.assertEqual((session, config), before)
                saved = BopMappingTests.save_flexible(session, result)[0]
                self.assertEqual(saved['net_premium'], '1.12')
                self.assertEqual(saved['provenance']['original_capture']['provenance']['valuation_method'], 'monthly_reference_average')

    def test_reference_average_rejects_missing_duplicate_quantity_and_time_mismatch(self):
        for problem in ('missing', 'duplicate', 'quantity', 'time'):
            session, config, client = monthly_catalogue("Q1'27")
            session['requested_structures'][0].update(quote_basis=None, settlement_convention=None)
            if problem == 'missing': config['mappings'].pop()
            if problem == 'duplicate': config['mappings'].append(deepcopy(config['mappings'][0]))
            if problem == 'quantity': config['mappings'][0]['monthly_quantities_bbl'] = ['1']
            if problem == 'time':
                next(iter(client.response['securities'].values()))['fields']['TEST_TIME'] = '2026-10-04T16:35:00+08:00'
                self.assertFalse(fetch_bop_benchmarks(session, config, client)['complete'])
            else:
                self.assertFalse(prepare_bop_request(session, config)['ready'])

    def test_four_pairs_cover_48_months_and_28_period_averages_in_one_fetch(self):
        from rfq_platform.domain.structures import preset_months
        session, config, client = monthly_catalogue()
        original = deepcopy(config['mappings'])
        source = deepcopy(client.response['securities'])
        session['delivery_periods'], session['requested_structures'] = [], []
        config['mappings'], client.response['securities'] = [], {}
        labels = [f"{month}'27" for month in ('Jan','Feb','Mar','Apr','May','Jun','Jul','Aug','Sep','Oct','Nov','Dec','Q1','Q2','Q3','Q4','1H','2H','Cal')]
        for label in labels:
            session['delivery_periods'].append(dict(period_id=label.replace("'", ''),label=label,delivery_months=list(preset_months(label))))
        for pair in range(4):
            upper, lower = str(80 + pair), str(70 + pair)
            for mapping in original:
                item = deepcopy(mapping)
                item.update(buy_put_strike=upper, sell_put_strike=lower, quote_basis=None, settlement_convention=None)
                item.pop('monthly_settlement_verified')
                for side, strike in (('buy',upper),('sell',lower)):
                    old = item[side+'_bop_id']
                    item[side+'_bop_id'] = old + str(pair)
                    row = deepcopy(source[old+' Comdty'])
                    row['fields']['TEST_STRIKE'] = strike
                    client.response['securities'][item[side+'_bop_id']+' Comdty'] = row
                config['mappings'].append(item)
            for label in labels:
                key = label.replace("'", '')
                session['requested_structures'].append(dict(structure_id=key+str(pair),period_id=key,
                    buy_put_strike=upper,sell_put_strike=lower))
        plan = prepare_bop_request(session, config)
        self.assertTrue(plan['ready'], plan)
        self.assertEqual(len(plan['rows']), 76)
        self.assertEqual(sum(r['mapping'].get('valuation_method') == 'monthly_reference_average' for r in plan['rows']), 28)
        result = fetch_bop_benchmarks(session, config, client)
        self.assertTrue(result['complete'], result)
        self.assertEqual(result['count'], 76)
        self.assertEqual(len(client.calls), 1)
        self.assertEqual(len(client.calls[0][0]), 96)

    def test_outright_put_never_becomes_a_monthly_put_spread(self):
        session,config,client=monthly_catalogue("Q1'27")
        session['requested_structures'][0].update(product='BRENT_APO_PUT')
        session['requested_structures'][0].pop('sell_put_strike')
        self.assertFalse(prepare_bop_request(session,config)['ready'])
        with self.assertRaises(BenchmarkRequestError): fetch_bop_benchmarks(session,config,client)
        self.assertEqual(client.calls,[])

    def test_explicit_period_mapping_retains_priority_and_monthly_ids_can_coexist(self):
        session, config, client = monthly_catalogue("Q1'27")
        _, original, _ = monthly_fixture("Q1'27")
        config['mappings'].append(original['mappings'][0])
        validate_config(config)
        plan=prepare_bop_request(session,config)
        self.assertTrue(plan['ready'],plan)
        self.assertNotIn('derived_from_monthly_mappings', plan['rows'][0]['mapping'])
        self.assertTrue(fetch_bop_benchmarks(session,config,client)['complete'])

    def test_standard_explicit_monthly_mapping_needs_atm_verification_and_equal_weights(self):
        session, config, client = monthly_catalogue("Q1'27",standard=True)
        _, original, _ = monthly_fixture("Q1'27")
        config['mappings']=[original['mappings'][0]]
        self.assertFalse(prepare_bop_request(session,config)['ready'])
        config['mappings'][0]['standard_atm_verified']=True
        self.assertTrue(fetch_bop_benchmarks(session,config,client)['complete'])
        config['mappings'][0]['monthly_quantities_bbl'][0]='1'
        self.assertFalse(prepare_bop_request(session,config)['ready'])

    def test_standard_common_strike_must_match_final_period_swap(self):
        session, config, client=monthly_catalogue("Q1'27",standard=True)
        for row in client.response['securities'].values(): row['fields']['TEST_FORWARD']='80'
        result=fetch_bop_benchmarks(session,config,client)
        self.assertFalse(result['complete'])
        self.assertEqual(result['benchmarks'],{})
        self.assertIn('bought strike', ' '.join(result['errors']))

    def test_flexible_unequal_monthly_quantities_are_not_replaced_by_equal_weights(self):
        session, config, client=monthly_catalogue("Q1'27")
        quantities=['100000','200000','100000']
        session['delivery_periods'][0]['monthly_quantities_bbl']=quantities
        for mapping, quantity in zip(config['mappings'],quantities): mapping['monthly_quantities_bbl']=[quantity]
        result=fetch_bop_benchmarks(session,config,client)
        self.assertTrue(result['complete'],result)
        self.assertEqual(result['benchmarks']['s1']['swap_ref'],'84.75')
        config['mappings'][0]['monthly_quantities_bbl']=['999']
        self.assertFalse(prepare_bop_request(session,config)['ready'])

    def test_repeating_average_is_exact_in_evidence_and_28_digit_in_calculation_fields(self):
        session, config, client=monthly_catalogue("Q1'27")
        for row in client.response['securities'].values(): row['fields']['TEST_PREMIUM']='0'
        client.response['securities']['BOPM20270172 Comdty']['fields']['TEST_PREMIUM']='0.01'
        with localcontext() as context:
            context.prec=3
            result=fetch_bop_benchmarks(session,config,client)
        self.assertTrue(result['complete'],result)
        q=result['benchmarks']['s1']
        self.assertEqual(q['net_premium'],'0.00'+'3'*26)
        evidence=q['provenance']['aggregation']
        ratio=evidence['exact_ratios']['net_premium']
        self.assertEqual(Fraction(int(ratio['numerator']),int(ratio['denominator'])),Fraction(1,300))
        self.assertEqual(evidence['decimal_projection']['max_decimal_places'],28)
        self.assertEqual(q['provenance']['monthly_values'][0]['buy_leg_premium'],'0.01')
        self.assertIsNone(q['upper_avg_vol'])

    def test_projection_never_turns_positive_sub_resolution_value_into_zero(self):
        period=dict(period_id='p',label='Custom',delivery_months=['2027-01','2027-02','2027-03'],monthly_quantities_bbl=['1']*3)
        rows=[dict(month=m,buy_leg_premium='1e-28' if i==0 else '0',sell_leg_premium='0',swap_ref='80')
              for i,m in enumerate(period['delivery_months'])]
        with self.assertRaisesRegex(ValueError,'nonzero monthly mean'):
            aggregate_monthly_strip(period,rows)

    def test_projection_rounds_once_from_fraction_not_from_an_intermediate_decimal(self):
        ratio=Fraction('0.00'+'12345678901234567890123457'+'4999')
        with localcontext() as context:
            context.prec=3
            projected, changed=_project_average(ratio,'synthetic')
        self.assertTrue(changed)
        self.assertEqual(projected,Decimal('0.00'+'12345678901234567890123457'))

    def test_finite_average_and_zero_months_keep_the_original_contract(self):
        period=dict(period_id='p',label='Custom',delivery_months=['2027-01','2027-02','2027-03'],monthly_quantities_bbl=['1']*3)
        rows=[dict(month=m,buy_leg_premium=price,sell_leg_premium='0',swap_ref='80')
              for m,price in zip(period['delivery_months'],['0','0.003','0.006'])]
        values,evidence=aggregate_monthly_strip(period,rows)
        self.assertEqual(values.net_premium,Decimal('0.003'))
        self.assertEqual(evidence['rounding'],'none')
        self.assertNotIn('decimal_projection',evidence)


if __name__=='__main__': unittest.main()
