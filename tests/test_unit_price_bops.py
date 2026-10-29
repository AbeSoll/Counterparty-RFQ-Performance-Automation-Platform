"""Unit-price BOP references never inherit the RFQ's trade notional."""
from copy import deepcopy
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).parent))
from test_bop_benchmarks import fixture
from test_monthly_benchmark_path import monthly_catalogue
from rfq_platform.application.bop_benchmarks import fetch_bop_benchmarks, prepare_bop_request


def unit_catalogue(label="Cal'27", *, standard=False):
    session, config, client = monthly_catalogue(label, standard=standard)
    config['quantity_basis'] = 'unit_price'
    for mapping in config['mappings']:
        mapping.pop('monthly_quantities_bbl')
    return session, config, client


class UnitPriceBopTests(unittest.TestCase):
    def test_direct_unit_premium_is_unchanged_for_different_rfq_notionals(self):
        for quantity in ('1', '250000', '500000', '1000000'):
            with self.subTest(quantity=quantity):
                session, config, client = fixture()
                session['delivery_periods'][0]['monthly_quantities_bbl'] = [quantity]
                config['quantity_basis'] = 'unit_price'
                config['mappings'][0].pop('monthly_quantities_bbl')
                before = deepcopy((session, config))
                result = fetch_bop_benchmarks(session, config, client)
                self.assertTrue(result['complete'], result)
                row = result['benchmarks']['s1']
                self.assertEqual(row['net_premium'], '0.8613456789012345678901234')
                self.assertEqual(row['provenance']['quantity_basis'], 'unit_price')
                self.assertEqual(row['provenance']['requested_terms']['monthly_quantities_bbl'], [quantity])
                self.assertEqual((session, config), before)
                self.assertEqual(client.calls[0][2], {})

    def test_legacy_trade_quantity_mapping_still_requires_exact_quantities(self):
        session, config, _ = fixture()
        session['delivery_periods'][0]['monthly_quantities_bbl'] = ['250000']
        self.assertFalse(prepare_bop_request(session, config)['ready'])

    def test_configured_monthly_buy_and_sell_vols_are_preserved(self):
        session, config, client = unit_catalogue("Q1'27")
        session['requested_structures'][0].update(quote_basis=None, settlement_convention=None)
        config['fields']['volatility'] = 'TEST_VOL'
        config['volatility_unit'] = 'percent'
        for mapping in config['mappings']:
            for side, value in (('buy', '21.123456789'), ('sell', '23.987654321')):
                client.response['securities'][mapping[side+'_bop_id']+' Comdty']['fields']['TEST_VOL'] = value
        row = fetch_bop_benchmarks(session, config, client)['benchmarks']['s1']
        self.assertTrue(all(r['upper_avg_vol'] == '21.123456789' and r['lower_avg_vol'] == '23.987654321'
                            for r in row['provenance']['monthly_values']))
        self.assertEqual(row['upper_avg_vol'], '21.123456789')
        self.assertEqual(row['lower_avg_vol'], '23.987654321')

    def test_one_catalogue_fetches_76_structures_for_250000_barrels_per_month(self):
        from rfq_platform.domain.structures import preset_months
        session, config, client = unit_catalogue()
        original, source = deepcopy(config['mappings']), deepcopy(client.response['securities'])
        session['delivery_periods'], session['requested_structures'] = [], []
        config['mappings'], client.response['securities'] = [], {}
        labels = [f"{month}'27" for month in ('Jan','Feb','Mar','Apr','May','Jun','Jul','Aug','Sep','Oct','Nov','Dec','Q1','Q2','Q3','Q4','1H','2H','Cal')]
        for label in labels:
            months = list(preset_months(label))
            session['delivery_periods'].append(dict(period_id=label.replace("'", ''), label=label, delivery_months=months,
                                                     monthly_quantities_bbl=['250000'] * len(months)))
        for pair in range(4):
            upper, lower = str(80 + pair), str(70 + pair)
            for mapping in original:
                item = deepcopy(mapping)
                item.update(buy_put_strike=upper, sell_put_strike=lower, quote_basis=None, settlement_convention=None)
                item.pop('monthly_settlement_verified')
                for side, strike in (('buy', upper), ('sell', lower)):
                    old = item[side+'_bop_id']
                    item[side+'_bop_id'] = old + str(pair)
                    row = deepcopy(source[old+' Comdty'])
                    row['fields']['TEST_STRIKE'] = strike
                    client.response['securities'][item[side+'_bop_id']+' Comdty'] = row
                config['mappings'].append(item)
            for label in labels:
                key = label.replace("'", '')
                session['requested_structures'].append(dict(structure_id=key+str(pair), period_id=key,
                                                            buy_put_strike=upper, sell_put_strike=lower))
        before = deepcopy((session, config))
        result = fetch_bop_benchmarks(session, config, client)
        self.assertTrue(result['complete'], result)
        self.assertEqual(result['count'], 76)
        self.assertEqual(len(client.calls), 1)
        self.assertEqual(len(client.calls[0][0]), 96)
        self.assertEqual(sum(r['provenance']['valuation_method'] == 'monthly_reference_average'
                             for r in result['benchmarks'].values()), 28)
        self.assertEqual((session, config), before)

    def test_unit_reference_average_covers_every_quarter_half_and_calendar(self):
        expected = {'Q1':'1.75', 'Q2':'4.75', 'Q3':'7.75', 'Q4':'10.75',
                    '1H':'3.25', '2H':'9.25', 'Cal':'6.25'}
        for label, net in expected.items():
            with self.subTest(label=label):
                session, config, client = unit_catalogue(f"{label}'27")
                months = session['delivery_periods'][0]['delivery_months']
                session['delivery_periods'][0]['monthly_quantities_bbl'] = ['250000'] * len(months)
                session['requested_structures'][0].update(quote_basis=None, settlement_convention=None)
                for mapping in config['mappings']:
                    month = int(mapping['delivery_months'][0][-2:])
                    client.response['securities'][mapping['buy_bop_id']+' Comdty']['fields']['TEST_PREMIUM'] = str(month)
                    client.response['securities'][mapping['sell_bop_id']+' Comdty']['fields']['TEST_PREMIUM'] = '-0.25'
                before = deepcopy((session, config))
                result = fetch_bop_benchmarks(session, config, client)
                self.assertTrue(result['complete'], result)
                row = result['benchmarks']['s1']
                self.assertEqual(row['net_premium'], net)
                evidence = row['provenance']
                self.assertEqual(evidence['valuation_method'], 'monthly_reference_average')
                self.assertNotIn('total_quantity_bbl', evidence['aggregation'])
                self.assertNotIn('weighted_totals_usd', evidence['aggregation'])
                self.assertTrue(all(r['averaging_weight'] == '1' for r in evidence['monthly_values']))
                self.assertTrue(all(r['quantity_bbl'] == '250000' for r in evidence['monthly_values']))
                self.assertEqual((session, config), before)

    def test_unit_reference_average_is_independent_of_an_unequal_rfq_volume_schedule(self):
        session, config, client = unit_catalogue("Q1'27")
        session['delivery_periods'][0]['monthly_quantities_bbl'] = ['250000', '750000', '500000']
        for i, mapping in enumerate(config['mappings'], 1):
            client.response['securities'][mapping['buy_bop_id']+' Comdty']['fields']['TEST_PREMIUM'] = str(i)
            client.response['securities'][mapping['sell_bop_id']+' Comdty']['fields']['TEST_PREMIUM'] = '-0.25'
        result = fetch_bop_benchmarks(session, config, client)
        self.assertTrue(result['complete'], result)
        evidence = result['benchmarks']['s1']['provenance']
        self.assertNotIn('total_quantity_bbl', evidence['aggregation'])
        self.assertEqual(evidence['valuation_method'], 'monthly_reference_average')
        self.assertEqual(result['benchmarks']['s1']['net_premium'], '1.75')
        self.assertEqual([r['quantity_bbl'] for r in evidence['monthly_values']], ['250000', '750000', '500000'])

    def test_missing_duplicate_wrong_strike_and_whole_period_remain_blocked(self):
        for problem in ('missing', 'duplicate', 'strike', 'whole_period', 'units', 'unknown_basis', 'unverified'):
            with self.subTest(problem=problem):
                session, config, client = unit_catalogue("Q1'27")
                session['requested_structures'][0].update(quote_basis=None, settlement_convention=None)
                if problem == 'missing': config['mappings'].pop()
                if problem == 'duplicate': config['mappings'].append(deepcopy(config['mappings'][0]))
                if problem == 'strike': config['mappings'][0]['buy_put_strike'] = '73'
                if problem == 'whole_period':
                    session['requested_structures'][0].update(quote_basis='WHOLE_PERIOD_APO', settlement_convention='SINGLE_PERIOD')
                if problem == 'units': config['premium_unit'] = 'USD'
                if problem == 'unknown_basis': config['quantity_basis'] = 'anything'
                if problem == 'unverified': config['verified'] = False
                self.assertFalse(prepare_bop_request(session, config)['ready'])
                self.assertEqual(client.calls, [])

    def test_unit_price_configuration_does_not_reinterpret_a_saved_period_contract(self):
        from test_bop_benchmarks import monthly_fixture
        session, config, _ = monthly_fixture()
        config['quantity_basis'] = 'unit_price'
        self.assertFalse(prepare_bop_request(session, config)['ready'])

    def test_standard_atm_keeps_strike_and_settlement_checks(self):
        session, config, client = unit_catalogue("Q1'27", standard=True)
        self.assertTrue(fetch_bop_benchmarks(session, config, client)['complete'])
        config['mappings'][0]['standard_atm_verified'] = False
        self.assertFalse(prepare_bop_request(session, config)['ready'])


if __name__ == '__main__':
    unittest.main()
