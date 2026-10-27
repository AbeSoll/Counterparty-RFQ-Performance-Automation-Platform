"""BOP integration: synthetic API data, real HTTP/SQLite; no Terminal contact."""
from copy import deepcopy
import http.client
import io
from http.server import ThreadingHTTPServer
import json
from pathlib import Path
import shutil
import subprocess
import tempfile
import threading
import unittest
from unittest.mock import patch
from decimal import Decimal, localcontext

from rfq_platform.application.bop_benchmarks import fetch_bop_benchmarks, prepare_bop_request
from rfq_platform.application.benchmark_workflow import BenchmarkRequestError
from rfq_platform.application.flexible_benchmarks import reviewed_exact_benchmarks, PRICE_FIELDS
from rfq_platform.domain.benchmark import reviewed_benchmarks
from cp_parser.models import SessionConfig
from session_manager import SessionManager
from rfq_platform.domain.monthly_strip import aggregate_monthly_strip
import web_app

ROOT = Path(__file__).resolve().parents[1]
NET = '0.8613456789012345678901234'


def fixture(*, legacy=False):
    session = dict(session_id='20261004-01', date='2026-10-04', exercise_sequence=1,
                   rfq_t='16:00:00', commodity='Brent (CO1)', structure_schema_version=2,
                   delivery_periods=[dict(period_id='jan', label='Jan27', delivery_months=['2027-01'], monthly_quantities_bbl=['500000'])],
                   requested_structures=[dict(structure_id='s1', period_id='jan', buy_put_strike='72', sell_put_strike='65')],
                   benchmarks=[])
    if legacy:
        session = dict(session_id=session['session_id'], date=session['date'], rfq_t=session['rfq_t'],
                       exercise_sequence=1, commodity='Brent (CO1)', tenor_band_pairs=[dict(tenor='Jan27', band='-7')], bbg_benchmarks={})
    config = dict(schema_version=1, verified=True, verification_note='Synthetic test only: units/signs/terms/source time verified.',
                  premium_unit='USD/bbl', valuation_timezone='Asia/Kuala_Lumpur',
                  fields=dict(premium='TEST_PREMIUM', strike='TEST_STRIKE', swap_ref='TEST_FORWARD', valuation_at='TEST_TIME'),
                  mappings=[dict(product='BRENT_APO_PUT_SPREAD', quote_unit='USD/bbl', delivery_months=['2027-01'],
                      monthly_quantities_bbl=['500000'], buy_put_strike='72', sell_put_strike='65',
                      buy_bop_id='BOPJAN72', sell_bop_id='BOPJAN65', buy_premium_multiplier=1, sell_premium_multiplier=-1)])
    provider = FakeClient()
    provider.response['securities'] = {
        'BOPJAN72 Comdty': dict(fields=dict(TEST_PREMIUM='1.4823456789012345678901234', TEST_STRIKE='72', TEST_FORWARD='72', TEST_TIME='2026-10-04T16:30:00.123456+08:00')),
        'BOPJAN65 Comdty': dict(fields=dict(TEST_PREMIUM='-0.621', TEST_STRIKE='65', TEST_FORWARD='72', TEST_TIME='2026-10-04T16:30:00.123456+08:00'))}
    return session, config, provider


class FakeClient:
    available = True

    def __init__(self):
        self.calls = []
        self.response = dict(complete=True, response_received=True, errors=[], warnings=[], request_id='fake', retrieved_at='2026-10-04T08:31:00Z')

    def reference_data(self, securities, fields, overrides=None):
        self.calls.append((securities, fields, overrides))
        return deepcopy(self.response)


def monthly_fixture(label="Q1'27", months=None, quantities=None):
    from rfq_platform.domain.structures import preset_months
    session, config, client = fixture()
    months = list(months or preset_months(label))
    quantities = quantities or ['500000'] * len(months)
    session['delivery_periods'] = [dict(period_id='strip', label=label, delivery_months=months,
                                       monthly_quantities_bbl=quantities)]
    session['requested_structures'] = [dict(structure_id='s1', period_id='strip', buy_put_strike='72', sell_put_strike='65',
        quote_basis='MONTHLY_STRIP', settlement_convention='INDEPENDENT_MONTHLY')]
    mapping = dict(config['mappings'][0], delivery_months=months, monthly_quantities_bbl=quantities,
                   quote_basis='MONTHLY_STRIP', settlement_convention='INDEPENDENT_MONTHLY',
                   valuation_method='monthly_strip', monthly_settlement_verified=True, monthly_legs=[])
    for name in ('buy_bop_id', 'sell_bop_id', 'buy_premium_multiplier', 'sell_premium_multiplier'):
        mapping.pop(name)
    client.response['securities'] = {}
    for i, month in enumerate(months):
        buy, sell = f'BOPM{month.replace("-", "")}72', f'BOPM{month.replace("-", "")}65'
        mapping['monthly_legs'].append(dict(month=month, buy_bop_id=buy, sell_bop_id=sell,
                                            buy_premium_multiplier=1, sell_premium_multiplier=-1))
        for identifier, strike, premium in ((buy, '72', ['1.48','2.04','2.6'][i % 3]),
                                            (sell, '65', ['-0.62','-0.92','-1.22'][i % 3])):
            client.response['securities'][identifier + ' Comdty'] = dict(fields=dict(
                TEST_PREMIUM=premium, TEST_STRIKE=strike, TEST_FORWARD=['90','84','81'][i % 3],
                TEST_TIME='2026-10-04T16:30:00.123456+08:00'))
    config['mappings'] = [mapping]
    return session, config, client


def saved_option_clock(config, client, *, clock='1521', source_date='2026-10-04'):
    previous = config['fields']['valuation_at']
    config['fields'].update(valuation_at='OPT_TRADE_TIME', valuation_date='FXOPT_TRADE_DATE')
    for row in client.response['securities'].values():
        row['fields'].pop(previous)
        row['fields'].update(OPT_TRADE_TIME=clock, FXOPT_TRADE_DATE=source_date)


class MonthlyBopTests(unittest.TestCase):
    def test_hhmm_monthly_strip_retains_raw_clocks_and_minute_precision(self):
        session, config, client = monthly_fixture()
        saved_option_clock(config, client)
        result = fetch_bop_benchmarks(session, config, client)
        self.assertTrue(result['complete'], result)
        row = result['benchmarks']['s1']
        self.assertEqual(row['valuation_at'], '2026-10-04T15:21:00+08:00')
        self.assertEqual(row['provenance']['valuation_time_precision'], 'minute')
        for month in row['provenance']['monthly_values']:
            self.assertEqual(month['raw_legs']['buy']['raw_values']['OPT_TRADE_TIME'], '1521')
            self.assertEqual(month['raw_legs']['sell']['valuation_time_precision'], 'minute')

    def test_quarter_halves_calendar_and_cross_year_custom_schedules(self):
        for label in ("Q1'27", "Q2'27", "Q3'27", "Q4'27", "1H'27", "2H'27", "Cal'27"):
            with self.subTest(label=label):
                session, config, client = monthly_fixture(label)
                result = fetch_bop_benchmarks(session, config, client)
                self.assertTrue(result['complete'], result)
                row = result['benchmarks']['s1']
                self.assertEqual(row['net_premium'], '1.12')
                self.assertEqual(row['buy_leg_premium'], '2.04')
                self.assertEqual(row['sell_leg_premium'], '0.92')
                self.assertEqual(len(row['provenance']['monthly_values']), len(session['delivery_periods'][0]['delivery_months']))
        session, config, client = monthly_fixture('Winter', ['2027-01', '2028-03'], ['100000', '300000'])
        row = fetch_bop_benchmarks(session, config, client)['benchmarks']['s1']
        self.assertEqual(row['net_premium'], '1.055')
        self.assertEqual(row['swap_ref'], '85.5')
        self.assertEqual(row['provenance']['aggregation']['total_quantity_bbl'], '400000')
        self.assertEqual(row['provenance']['aggregation']['weighted_totals_usd']['net_premium'], '422000')
        self.assertEqual(row['provenance']['aggregation']['rounding'], 'none')

    def test_unequal_weights_are_exact_even_under_low_ambient_precision(self):
        session, config, client = monthly_fixture(quantities=['100000', '200000', '100000'])
        with localcontext() as ctx:
            ctx.prec = 3
            row = fetch_bop_benchmarks(session, config, client)['benchmarks']['s1']
        self.assertEqual(row['net_premium'], '1.12')
        self.assertEqual(row['swap_ref'], '84.75')
        self.assertEqual(row['provenance']['monthly_values'][0]['raw_legs']['sell']['raw_values']['TEST_PREMIUM'], '-0.62')

    def test_missing_month_wrong_fields_and_unsynchronized_times_block_entire_batch(self):
        session, config, client = monthly_fixture()
        for field, value in [('TEST_STRIKE','73'), ('TEST_PREMIUM',None), ('TEST_FORWARD','0'),
                             ('TEST_TIME','2026-10-04T16:31:00+08:00')]:
            provider = deepcopy(client)
            provider.response['securities']['BOPM20270272 Comdty']['fields'][field] = value
            with self.subTest(field=field):
                result = fetch_bop_benchmarks(session, config, provider)
                self.assertFalse(result['complete'], result)
                self.assertEqual(result['benchmarks'], {})
                self.assertEqual(result['count'], 0)
                self.assertIn('2027-02', ' '.join(result['errors']))
        provider = deepcopy(client)
        del provider.response['securities']['BOPM20270365 Comdty']
        self.assertFalse(fetch_bop_benchmarks(session, config, provider)['complete'])
        # Same instant within each month but a stale February still cannot be blended.
        for side in ('72', '65'):
            client.response['securities'][f'BOPM202702{side} Comdty']['fields']['TEST_TIME'] = '2026-10-04T16:31:00+08:00'
        self.assertIn('Monthly source', ' '.join(fetch_bop_benchmarks(session, config, client)['errors']))

    def test_zero_premiums_remain_in_denominator_and_midnight_source_is_preserved(self):
        session, config, client = monthly_fixture(quantities=['100000', '200000', '100000'])
        session['rfq_t'] = '23:50:00'
        stamp = '2026-10-05T00:10:00.123456+08:00'
        for row in client.response['securities'].values(): row['fields']['TEST_TIME'] = stamp
        for strike in ('72', '65'):
            client.response['securities'][f'BOPM202702{strike} Comdty']['fields']['TEST_PREMIUM'] = '0'
        result = fetch_bop_benchmarks(session, config, client)
        self.assertTrue(result['complete'], result)
        row = result['benchmarks']['s1']
        self.assertEqual(row['net_premium'], '0.56')
        self.assertEqual(row['valuation_at'], stamp)
        self.assertEqual(row['provenance']['monthly_values'][1]['net_premium'], '0')

    def test_basis_quantity_and_schedule_are_never_guessed(self):
        session, config, client = monthly_fixture()
        for change in [dict(quote_basis=None, settlement_convention=None),
                       dict(quote_basis='WHOLE_PERIOD_APO', settlement_convention='SINGLE_PERIOD')]:
            requested = deepcopy(session)
            requested['requested_structures'][0].update(change)
            self.assertFalse(prepare_bop_request(requested, config)['ready'])
        for field, value in [('monthly_quantities_bbl',None), ('monthly_settlement_verified',False),
                             ('valuation_method','guess'), ('quote_basis',None), ('monthly_legs',config['mappings'][0]['monthly_legs'][:2])]:
            invalid = deepcopy(config); invalid['mappings'][0][field] = value
            with self.subTest(field=field), self.assertRaises(BenchmarkRequestError):
                fetch_bop_benchmarks(session, invalid, client)
        requested = deepcopy(session); requested['delivery_periods'][0]['monthly_quantities_bbl'] = None
        self.assertFalse(prepare_bop_request(requested, config)['ready'])
        legacy, _, _ = fixture(legacy=True); legacy['tenor_band_pairs'][0]['tenor'] = 'Q127'
        self.assertFalse(prepare_bop_request(legacy, config)['ready'])
        self.assertEqual(client.calls, [])

    def test_duplicate_months_ids_and_ambiguous_mapping_fail_before_api(self):
        session, config, client = monthly_fixture()
        for problem in ('duplicate_month', 'reversed', 'reused_id', 'ambiguous', 'direct_and_monthly'):
            invalid = deepcopy(config); mapping = invalid['mappings'][0]
            if problem == 'duplicate_month': mapping['monthly_legs'][1]['month'] = '2027-01'
            if problem == 'reversed': mapping['monthly_legs'].reverse()
            if problem == 'reused_id': mapping['monthly_legs'][1]['buy_bop_id'] = mapping['monthly_legs'][0]['buy_bop_id']
            if problem == 'ambiguous': invalid['mappings'].append(deepcopy(mapping))
            if problem == 'direct_and_monthly': mapping['buy_bop_id'] = 'BOPINVALID'
            with self.subTest(problem=problem), self.assertRaises(BenchmarkRequestError):
                fetch_bop_benchmarks(session, invalid, client)
        self.assertEqual(client.calls, [])

    def test_overlapping_periods_deduplicate_api_legs_not_weights(self):
        session, config, client = monthly_fixture("Cal'27")
        quarter, quarter_config, _ = monthly_fixture()
        quarter['delivery_periods'][0]['period_id'] = 'q1'
        quarter['requested_structures'][0].update(period_id='q1', structure_id='s2')
        session['delivery_periods'] += quarter['delivery_periods']
        session['requested_structures'] += quarter['requested_structures']
        config['mappings'] += quarter_config['mappings']
        result = fetch_bop_benchmarks(session, config, client)
        self.assertTrue(result['complete'], result)
        self.assertEqual(len(client.calls), 1)
        self.assertEqual(len(client.calls[0][0]), 24)
        self.assertEqual(result['benchmarks']['s1']['net_premium'], result['benchmarks']['s2']['net_premium'])
        self.assertEqual(result['benchmarks']['s1']['provenance']['aggregation']['total_quantity_bbl'], '6000000')
        self.assertEqual(result['benchmarks']['s2']['provenance']['aggregation']['total_quantity_bbl'], '1500000')

    def test_recurring_mean_retains_exact_fraction_and_explicit_decimal_projection(self):
        session, config, client = monthly_fixture()
        for row in client.response['securities'].values():
            row['fields']['TEST_PREMIUM'] = '0'; row['fields']['TEST_FORWARD'] = '80'
        client.response['securities']['BOPM20270172 Comdty']['fields']['TEST_PREMIUM'] = '1'
        result = fetch_bop_benchmarks(session, config, client)
        self.assertTrue(result['complete'], result)
        row = result['benchmarks']['s1']
        self.assertEqual(row['net_premium'], '0.' + '3'*28)
        evidence = row['provenance']['aggregation']
        self.assertEqual(evidence['exact_ratios']['net_premium'], dict(numerator='1', denominator='3'))
        self.assertEqual(evidence['rounding'], 'final_decimal_projection')
        self.assertEqual(evidence['decimal_projection']['significant_digits'], 28)

    def test_source_precision_and_oversized_mean_contract(self):
        session, config, client = monthly_fixture(quantities=['1','1','2'])
        for row in client.response['securities'].values():
            row['fields']['TEST_PREMIUM'] = '0'; row['fields']['TEST_FORWARD'] = '80'
        client.response['securities']['BOPM20270172 Comdty']['fields']['TEST_PREMIUM'] = '1.000000000000000000000000001'
        result = fetch_bop_benchmarks(session, config, client)
        self.assertTrue(result['complete'], result)
        self.assertEqual(result['benchmarks']['s1']['net_premium'], '0.2500000000000000000000000002')
        self.assertIn('net_premium', result['benchmarks']['s1']['provenance']['aggregation']['decimal_projection']['fields'])
        # A finite, supported mean keeps all digits; the presentation alone rounds.
        for row in client.response['securities'].values():
            if row['fields']['TEST_STRIKE'] == '72': row['fields']['TEST_PREMIUM'] = '1.000000000000000000000000001'
        result = fetch_bop_benchmarks(session, config, client)
        self.assertTrue(result['complete'], result)
        self.assertEqual(result['benchmarks']['s1']['net_premium'], '1.000000000000000000000000001')

    def test_transport_bound_rejects_before_request_and_explicit_subset_still_works(self):
        session, config, client = monthly_fixture()
        with patch('rfq_platform.application.bop_benchmarks.MAX_SECURITIES', 2):
            with self.assertRaisesRegex(BenchmarkRequestError, 'smaller explicit scope'):
                fetch_bop_benchmarks(session, config, client)
        self.assertEqual(client.calls, [])
        session['requested_structures'].append(dict(session['requested_structures'][0], structure_id='unmapped', buy_put_strike='87'))
        self.assertFalse(prepare_bop_request(session, config)['ready'])
        self.assertTrue(fetch_bop_benchmarks(session, config, client, ['s1'])['complete'])

    def test_domain_rejects_missing_extra_or_duplicate_months(self):
        period = dict(period_id='test', label='Custom', delivery_months=['2027-01', '2027-03'], monthly_quantities_bbl=['1','3'])
        valid = [dict(month=m, buy_leg_premium='1.000000000000000000000000001', sell_leg_premium='0', swap_ref='80')
                 for m in period['delivery_months']]
        with localcontext() as ctx:
            ctx.prec = 3
            values, _ = aggregate_monthly_strip(period, valid)
        self.assertEqual(values.net_premium, Decimal('1.000000000000000000000000001'))
        for rows in [valid[:1], valid + [valid[0]], [valid[0], valid[0]], list(reversed(valid))]:
            with self.subTest(rows=rows), self.assertRaises(ValueError): aggregate_monthly_strip(period, rows)


class BopMappingTests(unittest.TestCase):
    def setUp(self):
        self.session, self.config, self.client = fixture()

    def fetch(self):
        return fetch_bop_benchmarks(self.session, self.config, self.client)

    def test_saved_option_hhmm_uses_source_date_and_retains_minute_precision(self):
        saved_option_clock(self.config, self.client)
        result = self.fetch()
        self.assertTrue(result['complete'], result)
        row = result['benchmarks']['s1']
        self.assertEqual(row['valuation_at'], '2026-10-04T15:21:00+08:00')
        self.assertEqual(row['net_premium'], NET)
        self.assertEqual(row['provenance']['valuation_time_precision'], 'minute')
        self.assertEqual(row['provenance']['raw_legs']['buy']['raw_values']['OPT_TRADE_TIME'], '1521')
        self.assertEqual(row['provenance']['retrieved_at'], self.client.response['retrieved_at'])
        self.assertIn('FXOPT_TRADE_DATE', self.client.calls[0][1])

    def test_hhmm_missing_stale_invalid_or_unsynchronized_source_is_rejected(self):
        saved_option_clock(self.config, self.client)
        for field, value in [('OPT_TRADE_TIME', '1522'), ('OPT_TRADE_TIME', '2360'),
                             ('OPT_TRADE_TIME', None), ('FXOPT_TRADE_DATE', None),
                             ('FXOPT_TRADE_DATE', '2026-10-03'), ('FXOPT_TRADE_DATE', '2026-10-05')]:
            with self.subTest(field=field, value=value):
                client = deepcopy(self.client)
                client.response['securities']['BOPJAN65 Comdty']['fields'][field] = value
                result = fetch_bop_benchmarks(self.session, self.config, client)
                self.assertFalse(result['complete'])
                self.assertEqual(result['benchmarks'], {})
        self.config['fields'].pop('valuation_date')
        self.client.calls.clear()
        with self.assertRaisesRegex(BenchmarkRequestError, 'explicit source valuation date'):
            self.fetch()
        self.assertEqual(self.client.calls, [])

    def test_hhmm_midnight_source_date_and_precision_survive_both_save_contracts(self):
        for legacy in (False, True):
            with self.subTest(legacy=legacy):
                session, config, client = fixture(legacy=legacy)
                session['rfq_t'] = '23:50:00'
                saved_option_clock(config, client, clock=10, source_date='2026-10-05')
                result = fetch_bop_benchmarks(session, config, client)
                self.assertTrue(result['complete'], result)
                if legacy:
                    saved = reviewed_benchmarks(result['benchmarks'], ['Jan27|-7'], {}, result['benchmarks'],
                                                rfq_date=session['date'], blast_time=session['rfq_t'])['Jan27|-7']
                else:
                    saved = self.save_flexible(session, result)[0]
                self.assertEqual(saved['valuation_at'], '2026-10-05T00:10:00+08:00')
                evidence = saved['provenance'] if legacy else saved['provenance']['original_capture']['provenance']
                self.assertEqual(evidence['valuation_time_precision'], 'minute')
                self.assertEqual(evidence['raw_legs']['buy']['raw_values']['OPT_TRADE_TIME'], 10)

    def test_example_uses_discovered_fields_but_cannot_enable_prices(self):
        config = json.loads((ROOT / 'config/bloomberg-bop.example.json').read_text(encoding='utf-8'))
        self.assertFalse(config['verified'])
        self.assertEqual(config['fields']['valuation_at'], 'OPT_TRADE_TIME')
        self.assertEqual(config['fields']['valuation_date'], 'FXOPT_TRADE_DATE')
        self.assertEqual(config['fields']['strike'], 'FXOPT_STRIKE')
        self.assertFalse(prepare_bop_request(self.session, config)['ready'])
        with self.assertRaises(BenchmarkRequestError):
            fetch_bop_benchmarks(self.session, config, self.client)
        self.assertEqual(self.client.calls, [])

    def test_exact_signed_legs_source_evidence_and_full_precision(self):
        result = self.fetch()
        self.assertTrue(result['complete'], result)
        row = result['benchmarks']['s1']
        self.assertEqual(row['net_premium'], NET)
        self.assertEqual(row['sell_leg_premium'], '0.621')
        self.assertEqual(row['valuation_at'], '2026-10-04T16:30:00.123456+08:00')
        self.assertEqual(row['provenance']['raw_legs']['sell']['raw_values']['TEST_PREMIUM'], '-0.621')
        self.assertEqual(self.client.calls[0][2], {})
        self.assertEqual(self.session['benchmarks'], [])

    def test_unverified_units_fields_signs_and_ambiguous_mappings_block_request(self):
        for change in [dict(verified=False), dict(schema_version=True), dict(premium_unit='USD'),
                       dict(fields={}), dict(mappings=[]), dict(mappings=self.config['mappings'] * 2)]:
            with self.subTest(change=change):
                config = dict(self.config, **change)
                with self.assertRaises(BenchmarkRequestError):
                    fetch_bop_benchmarks(self.session, config, self.client)
        self.assertEqual(self.client.calls, [])

    def test_config_without_note_or_review_metadata_retains_exact_prices(self):
        self.config.pop('verification_note')
        result = self.fetch()
        self.assertTrue(result['complete'], result)
        self.assertEqual(result['benchmarks']['s1']['net_premium'], NET)
        self.assertNotIn('verification_note', result['benchmarks']['s1']['provenance'])

    def test_economic_matching_uses_months_quantities_basis_not_labels(self):
        for field, value in [('delivery_months', ['2027-02']), ('monthly_quantities_bbl', ['1']),
                             ('buy_put_strike', '73'), ('quote_basis', 'different'), ('settlement_convention', 'different')]:
            config = deepcopy(self.config)
            config['mappings'][0][field] = value
            with self.subTest(field=field): self.assertFalse(prepare_bop_request(self.session, config)['ready'])
        self.session['delivery_periods'][0]['label'] = 'Custom Jan'
        self.assertTrue(prepare_bop_request(self.session, self.config)['ready'])

    def test_explicit_subset_does_not_skip_unmapped_requests_automatically(self):
        self.session['requested_structures'].append(dict(structure_id='s2', period_id='jan', buy_put_strike='87', sell_put_strike='77'))
        self.assertFalse(prepare_bop_request(self.session, self.config)['ready'])
        result = fetch_bop_benchmarks(self.session, self.config, self.client, ['s1'])
        self.assertEqual(list(result['benchmarks']), ['s1'])
        for keys in [[], ['unknown'], ['s1', 's1'], 's1']:
            with self.subTest(keys=keys), self.assertRaises(BenchmarkRequestError):
                prepare_bop_request(self.session, self.config, keys)

    def test_mapped_batch_in_mixed_month_and_whole_period_scope_is_explicit(self):
        self.session['requested_structures'].append(dict(structure_id='s2', period_id='jan', buy_put_strike='87', sell_put_strike='77'))
        self.config['mappings'].append(dict(self.config['mappings'][0], buy_put_strike='87', sell_put_strike='77',
            buy_bop_id='BOPJAN87', sell_bop_id='BOPJAN77'))
        for side, strike in (('72', '87'), ('65', '77')):
            row = deepcopy(self.client.response['securities']['BOPJAN' + side + ' Comdty'])
            row['fields']['TEST_STRIKE'] = strike
            self.client.response['securities']['BOPJAN' + strike + ' Comdty'] = row
        self.session['delivery_periods'].append(dict(period_id='q1', label="Q1'27",
            delivery_months=['2027-01','2027-02','2027-03'], monthly_quantities_bbl=['500000'] * 3))
        self.session['requested_structures'].append(dict(structure_id='whole-q1', period_id='q1',
            buy_put_strike='72', sell_put_strike='65', quote_basis='WHOLE_PERIOD_APO', settlement_convention='SINGLE_PERIOD'))
        before = deepcopy(self.session)
        with self.assertRaisesRegex(BenchmarkRequestError, 'No exact mapping'):
            fetch_bop_benchmarks(self.session, self.config, self.client)
        self.assertEqual(self.client.calls, [])
        result = fetch_bop_benchmarks(self.session, self.config, self.client, ['s1','s2'])
        self.assertTrue(result['complete'], result)
        self.assertEqual(set(result['benchmarks']), {'s1','s2'})
        self.assertEqual(result['count'], 2)
        self.assertEqual(len(self.client.calls), 1)
        self.assertEqual(len(self.client.calls[0][0]), 4)
        self.assertEqual(self.session, before)

    def test_source_errors_times_strikes_signs_and_partial_results_fail_closed(self):
        for field, value in [('TEST_TIME', '16:30:00'), ('TEST_TIME', '2026-10-03T16:30:00+08:00'),
                             ('TEST_TIME', '2026-10-04T16:31:00+08:00'), ('TEST_PREMIUM', '0.621'),
                             ('TEST_STRIKE', '66'), ('TEST_FORWARD', '73')]:
            client = deepcopy(self.client)
            client.response['securities']['BOPJAN65 Comdty']['fields'][field] = value
            with self.subTest(field=field, value=value):
                result = fetch_bop_benchmarks(self.session, self.config, client)
                self.assertFalse(result['complete']); self.assertEqual(result['benchmarks'], {})
        for change in [dict(complete=False), dict(response_received=False), dict(errors=['entitlement denied']), dict(securities={})]:
            client = deepcopy(self.client); client.response.update(change)
            self.assertFalse(fetch_bop_benchmarks(self.session, self.config, client)['complete'])

    def test_timeout_reports_transport_error_without_cascading_missing_leg_errors(self):
        for legacy in (False, True):
            with self.subTest(legacy=legacy):
                session, config, client = fixture(legacy=legacy)
                session_before = deepcopy(session)
                client.response.update(complete=False, response_received=False, securities={},
                    errors=['Bloomberg reference-data request timed out.'])
                with patch('rfq_platform.application.bop_benchmarks._read_legs') as read_legs:
                    result = fetch_bop_benchmarks(session, config, client)
                read_legs.assert_not_called()
                self.assertEqual(result['errors'], ['Bloomberg reference-data request timed out.',
                    'Bloomberg request did not complete. No prices were applied.'])
                self.assertFalse(result['success'])
                self.assertFalse(result['complete'])
                self.assertEqual(result['benchmarks'], {})
                self.assertEqual(result['count'], 0)
                self.assertEqual(session, session_before)

    def test_partial_transport_failure_keeps_errors_and_warnings_but_stages_nothing(self):
        for complete, received in ((False, False), (False, True), (True, False)):
            with self.subTest(complete=complete, response_received=received):
                session, config, client = fixture()
                client.response.update(complete=complete, response_received=received,
                    errors=['Bloomberg connection interrupted.'], warnings=['Partial response received.'])
                with patch('rfq_platform.application.bop_benchmarks._read_legs') as read_legs:
                    result = fetch_bop_benchmarks(session, config, client)
                read_legs.assert_not_called()
                self.assertEqual(result['errors'][0], 'Bloomberg connection interrupted.')
                self.assertEqual(result['warnings'], ['Partial response received.'])
                self.assertFalse(result['complete'])
                self.assertEqual(result['benchmarks'], {})
                self.assertEqual(result['count'], 0)
                self.assertEqual(session['benchmarks'], [])

    def test_zero_and_separate_source_date_are_not_missing_values(self):
        self.config['fields']['valuation_date'] = 'TEST_DATE'
        for row in self.client.response['securities'].values():
            row['fields'].update(TEST_PREMIUM='0', TEST_TIME='16:30:00', TEST_DATE='2026-10-04')
        result = self.fetch()
        self.assertTrue(result['complete'], result)
        self.assertEqual(result['benchmarks']['s1']['net_premium'], '0')

    def test_standard_atm_guard_and_exact_save(self):
        session, config, client = fixture(legacy=True)
        result = fetch_bop_benchmarks(session, config, client)
        self.assertTrue(result['complete'], result)
        values = reviewed_benchmarks(result['benchmarks'], ['Jan27|-7'], {}, result['benchmarks'], rfq_date=session['date'])
        self.assertEqual(values['Jan27|-7']['premium'], NET)
        self.assertEqual(values['Jan27|-7']['source'], 'BOP_API')
        for row in client.response['securities'].values(): row['fields']['TEST_FORWARD'] = '91.82'
        self.assertFalse(fetch_bop_benchmarks(session, config, client)['complete'])

    def test_midnight_source_date_survives_both_save_contracts(self):
        for legacy in (True, False):
            session, config, client = fixture(legacy=legacy); session['rfq_t'] = '23:50:00'
            stamp = '2026-10-05T00:10:00.123456+08:00'
            for row in client.response['securities'].values(): row['fields']['TEST_TIME'] = stamp
            result = fetch_bop_benchmarks(session, config, client)
            self.assertTrue(result['complete'], result)
            if legacy:
                saved = reviewed_benchmarks(result['benchmarks'], ['Jan27|-7'], {}, result['benchmarks'],
                                            rfq_date=session['date'], blast_time=session['rfq_t'])['Jan27|-7']
            else:
                saved = self.save_flexible(session, result)[0]
            self.assertEqual(saved['valuation_at'], stamp)

    @staticmethod
    def save_flexible(session, preview, *, original=None, use_preview=True):
        rows = [dict(structure_id=key, valuation_at=q['valuation_at'], **{f:q[f] for f in PRICE_FIELDS})
                for key, q in preview['benchmarks'].items()]
        return reviewed_exact_benchmarks(session, dict(benchmarks=rows), (original or preview) if use_preview else None, reviewer='test', reviewed_at='2026-10-04T16:40:00+08:00')

    def test_flexible_save_reload_and_manual_change_retain_raw_origin(self):
        result = self.fetch()
        saved = self.save_flexible(self.session, result)
        self.assertEqual(saved[0]['net_premium'], NET)
        self.assertEqual(saved[0]['source'], 'BOP_API')
        self.session['benchmarks'] = saved
        resaved = self.save_flexible(self.session, result, use_preview=False)
        self.assertEqual(resaved[0]['source'], 'BOP_API')
        self.assertEqual(resaved[0]['provenance'], saved[0]['provenance'])
        changed = deepcopy(result); changed['benchmarks']['s1']['net_premium'] = '0.86'
        edited = self.save_flexible(self.session, changed, original=result)[0]
        self.assertEqual(edited['source'], 'MANUAL')
        self.assertEqual(edited['provenance']['original_capture']['net_premium'], NET)


class BopHTTPTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.manager = SessionManager(storage_dir=Path(self.directory.name)/'sessions', db_path=Path(self.directory.name)/'rfq.db', write_json_backup=False)
        self.session, self.config, self.client = fixture()
        self.originals = {k:getattr(web_app, k) for k in ('session_manager', 'current_session', 'approved_cps', 'bbg_previews', 'benchmark_workflow')}
        web_app.session_manager = self.manager; web_app.approved_cps = {}; web_app.bbg_previews = web_app.ParseDraftStore(900); web_app.benchmark_workflow = None
        self.activate(self.session)
        self.resources = patch.object(web_app, 'bop_api_resources', side_effect=lambda:(self.config, self.client, [])); self.resources.start()
        self.sync = patch.object(web_app.DashboardHandler, '_auto_sync_master', return_value=dict(success=True)); self.sync.start()
        self.server = ThreadingHTTPServer(('127.0.0.1', 0), web_app.DashboardHandler)
        self.thread = threading.Thread(target=self.server.serve_forever, kwargs={'poll_interval':.01}, daemon=True); self.thread.start()

    def tearDown(self):
        self.server.shutdown(); self.server.server_close(); self.thread.join(3)
        self.resources.stop(); self.sync.stop()
        for key, value in self.originals.items(): setattr(web_app, key, value)
        self.directory.cleanup()

    def activate(self, session):
        self.session = session
        self.manager.save_session(session, {})
        web_app.current_session = SessionConfig.from_dict(session)

    def context(self):
        row = self.manager.load_session(self.session['session_id'])
        return dict(session_id=self.session['session_id'], expected_revision_id=row['active_revision_id'], expected_row_version=row['row_version'])

    def request(self, path='/api/bbg-api-prices', **extra):
        connection = http.client.HTTPConnection('127.0.0.1', self.server.server_port, timeout=10)
        try:
            connection.request('POST', path, json.dumps(dict(self.context(), **extra)), {'Content-Type':'application/json'})
            response = connection.getresponse()
            return response.status, json.loads(response.read())
        finally: connection.close()

    def test_fetch_review_save_persists_exact_values_in_both_schemas(self):
        for legacy in (False, True):
            session, self.config, self.client = fixture(legacy=legacy)
            session['session_id'] = '20261004-02' if legacy else '20261004-01'
            session['exercise_sequence'] = 2 if legacy else 1
            if legacy: self.activate(session)
            before = self.context()
            status, plan = self.request(action='plan')
            self.assertEqual(status, 200, plan); self.assertTrue(plan['ready'])
            status, preview = self.request(action='fetch')
            self.assertEqual(status, 200, preview); self.assertEqual(before, self.context())
            self.assertEqual(preview['context'], before)
            if legacy: values = preview['benchmarks']
            else: values = [dict(structure_id=k, valuation_at=q['valuation_at'], **{f:q[f] for f in PRICE_FIELDS}) for k,q in preview['benchmarks'].items()]
            status, result = self.request('/api/bbg-benchmark', preview_id=preview['preview_id'], benchmarks=values)
            self.assertEqual(status, 200, result)
            stored = self.manager.load_session(self.session['session_id'])['session']
            row = stored['bbg_benchmarks']['Jan27|-7'] if legacy else stored['benchmarks'][0]
            self.assertEqual(row['premium'] if legacy else row['net_premium'], NET)
            self.assertEqual(row['source'], 'BOP_API')
            self.assertNotEqual(before['expected_revision_id'], self.context()['expected_revision_id'])

    def test_unit_price_preview_save_reload_preserves_optional_volume(self):
        from test_monthly_benchmark_path import monthly_catalogue
        for quantity in (None, ['250000'] * 3):
            with self.subTest(quantity_known=quantity is not None):
                session, self.config, self.client = monthly_catalogue("Q1'27")
                session['delivery_periods'][0]['monthly_quantities_bbl'] = quantity
                self.config['quantity_basis'] = 'unit_price'
                for mapping in self.config['mappings']:
                    mapping.pop('monthly_quantities_bbl')
                self.activate(session)
                before = self.context()
                status, preview = self.request(action='fetch')
                self.assertEqual(status, 200, preview)
                self.assertEqual(before, self.context())
                values = [dict(structure_id=k, valuation_at=q['valuation_at'], **{f:q[f] for f in PRICE_FIELDS})
                          for k,q in preview['benchmarks'].items()]
                status, saved = self.request('/api/bbg-benchmark', preview_id=preview['preview_id'], benchmarks=values)
                self.assertEqual(status, 200, saved)
                stored = self.manager.load_session(session['session_id'])['session']
                self.assertEqual(stored['delivery_periods'][0]['monthly_quantities_bbl'], quantity)
                self.assertEqual(stored['benchmarks'][0]['net_premium'], '1.12')
                evidence = stored['benchmarks'][0]['provenance']['original_capture']['provenance']
                self.assertEqual(evidence['quantity_basis'], 'unit_price')
                self.assertEqual(evidence['valuation_method'], 'monthly_reference_average')
                self.assertNotIn('total_quantity_bbl', evidence['aggregation'])

    def test_reference_average_preview_save_reload_preserves_method_and_original_values(self):
        from test_monthly_benchmark_path import monthly_catalogue
        session, self.config, self.client = monthly_catalogue("Q1'27")
        session['requested_structures'][0].update(quote_basis=None, settlement_convention=None)
        for mapping in self.config['mappings']:
            mapping.pop('monthly_settlement_verified', None)
        self.activate(session)
        before = self.context()
        status, preview = self.request(action='fetch')
        self.assertEqual(status, 200, preview)
        self.assertEqual(before, self.context())
        values = [dict(structure_id=k, valuation_at=q['valuation_at'], **{f:q[f] for f in PRICE_FIELDS})
                  for k,q in preview['benchmarks'].items()]
        status, saved = self.request('/api/bbg-benchmark', preview_id=preview['preview_id'], benchmarks=values)
        self.assertEqual(status, 200, saved)
        stored = self.manager.load_session(session['session_id'])['session']['benchmarks'][0]
        evidence = stored['provenance']['original_capture']['provenance']
        self.assertEqual(evidence['valuation_method'], 'monthly_reference_average')
        self.assertEqual(len(evidence['monthly_values']), 3)
        self.assertEqual(stored['net_premium'], '1.12')
        self.assertEqual(stored['source'], 'BOP_API')

    def test_monthly_strip_preview_save_reload_retains_complete_evidence(self):
        session, self.config, self.client = monthly_fixture(quantities=['100000','200000','100000'])
        self.activate(session)
        before = self.context()
        status, plan = self.request(action='plan')
        self.assertEqual(status, 200, plan)
        self.assertTrue(plan['ready'])
        self.assertEqual(plan['rows'][0]['mapping']['valuation_method'], 'monthly_strip')
        status, preview = self.request(action='fetch')
        self.assertEqual(status, 200, preview)
        self.assertEqual(before, self.context(), 'Fetch must not write SQLite')
        values = [dict(structure_id=k, valuation_at=q['valuation_at'], **{f:q[f] for f in PRICE_FIELDS})
                  for k,q in preview['benchmarks'].items()]
        status, result = self.request('/api/bbg-benchmark', preview_id=preview['preview_id'], benchmarks=values)
        self.assertEqual(status, 200, result)
        stored = self.manager.load_session(session['session_id'])['session']['benchmarks'][0]
        self.assertEqual(stored['net_premium'], '1.12')
        self.assertEqual(stored['swap_ref'], '84.75')
        evidence = stored['provenance']['original_capture']['provenance']
        self.assertEqual(evidence['aggregation']['total_quantity_bbl'], '400000')
        self.assertEqual([r['month'] for r in evidence['monthly_values']], ['2027-01','2027-02','2027-03'])
        self.assertEqual(evidence['monthly_values'][1]['raw_legs']['sell']['raw_values']['TEST_PREMIUM'], '-0.92')
        self.assertEqual(stored['source'], 'BOP_API')
        status, _ = self.request('/api/bbg-benchmark', benchmarks=values)
        self.assertEqual(status, 200)
        self.assertEqual(self.manager.load_session(session['session_id'])['session']['benchmarks'][0]['provenance'], stored['provenance'])

    def test_auto_monthly_repeating_mean_preview_save_reload_and_export_in_both_schemas(self):
        from test_monthly_benchmark_path import monthly_catalogue
        import openpyxl
        for legacy in (False,True):
            with self.subTest(legacy=legacy):
                session,self.config,self.client=monthly_catalogue("Q1'27",standard=legacy)
                session.update(session_id='20261004-04' if legacy else '20261004-03',exercise_sequence=4 if legacy else 3)
                for row in self.client.response['securities'].values(): row['fields']['TEST_PREMIUM']='0'
                self.client.response['securities']['BOPM20270172 Comdty']['fields']['TEST_PREMIUM']='1'
                self.activate(session)
                before=self.context()
                status,preview=self.request(action='fetch')
                self.assertEqual(status,200,preview)
                self.assertEqual(before,self.context())
                values=preview['benchmarks'] if legacy else [dict(structure_id=k,valuation_at=q['valuation_at'],
                    **{f:q[f] for f in PRICE_FIELDS}) for k,q in preview['benchmarks'].items()]
                status,result=self.request('/api/bbg-benchmark',preview_id=preview['preview_id'],benchmarks=values)
                self.assertEqual(status,200,result)
                stored=self.manager.load_session(session['session_id'])['session']
                q=next(iter(stored['bbg_benchmarks'].values())) if legacy else stored['benchmarks'][0]
                self.assertEqual(q['premium'] if legacy else q['net_premium'],'0.'+'3'*28)
                evidence=q['provenance'] if legacy else q['provenance']['original_capture']['provenance']
                self.assertEqual(evidence['aggregation']['exact_ratios']['net_premium'],dict(numerator='1',denominator='3'))
                self.assertEqual(q['source'],'BOP_API')
                self.assertEqual(self.request('/api/bbg-benchmark',preview_id=preview['preview_id'],benchmarks=values)[0],409)
                connection=http.client.HTTPConnection('127.0.0.1',self.server.server_port,timeout=20)
                try:
                    connection.request('GET','/api/export-excel?session_id='+session['session_id'])
                    response=connection.getresponse()
                    self.assertEqual(response.status,200)
                    exported=response.read()
                finally:
                    connection.close()
                workbook=openpyxl.load_workbook(io.BytesIO(exported),data_only=False)
                try:
                    sheets=[s for s in workbook if s.title[:1].isdigit()]
                    self.assertEqual(len(sheets),1)
                    # Excel's own numeric serialization is a presentation boundary.
                    self.assertAlmostEqual(sheets[0]['I17'].value,1/3,places=14)
                    self.assertNotEqual(sheets[0]['I17'].value,0.33)
                finally:
                    workbook.close()

    def test_hhmm_preview_save_reload_retains_source_date_and_precision_in_both_schemas(self):
        for legacy in (False, True):
            with self.subTest(legacy=legacy):
                session, self.config, self.client = fixture(legacy=legacy)
                session['session_id'] = '20261004-02' if legacy else '20261004-01'
                session['exercise_sequence'] = 2 if legacy else 1
                saved_option_clock(self.config, self.client)
                self.activate(session)
                before = self.context()
                status, preview = self.request(action='fetch')
                self.assertEqual(status, 200, preview)
                self.assertEqual(before, self.context())
                values = preview['benchmarks'] if legacy else [
                    dict(structure_id=k, valuation_at=q['valuation_at'], **{f: q[f] for f in PRICE_FIELDS})
                    for k, q in preview['benchmarks'].items()]
                status, result = self.request('/api/bbg-benchmark', preview_id=preview['preview_id'], benchmarks=values)
                self.assertEqual(status, 200, result)
                stored = self.manager.load_session(session['session_id'])['session']
                row = stored['bbg_benchmarks']['Jan27|-7'] if legacy else stored['benchmarks'][0]
                evidence = row['provenance'] if legacy else row['provenance']['original_capture']['provenance']
                self.assertEqual(row['source'], 'BOP_API')
                self.assertEqual(row['valuation_at'], '2026-10-04T15:21:00+08:00')
                self.assertEqual(evidence['valuation_time_precision'], 'minute')
                self.assertEqual(evidence['raw_legs']['sell']['raw_values']['FXOPT_TRADE_DATE'], '2026-10-04')

    def test_incomplete_monthly_preview_never_changes_existing_benchmarks(self):
        session, self.config, self.client = monthly_fixture()
        self.activate(session)
        before = self.context()
        del self.client.response['securities']['BOPM20270365 Comdty']
        status, result = self.request(action='fetch')
        self.assertEqual(status, 422, result)
        self.assertNotIn('preview_id', result)
        self.assertEqual(before, self.context())
        self.assertEqual(self.manager.load_session(session['session_id'])['session']['benchmarks'], [])

    def test_setup_failure_partial_results_and_missing_sdk_never_create_preview(self):
        for condition in ('unverified', 'partial', 'sdk'):
            _, self.config, self.client = fixture()
            if condition == 'unverified': self.config['verified'] = False
            if condition == 'partial': self.client.response['complete'] = False
            if condition == 'sdk': self.client.available = False
            status, result = self.request(action='fetch')
            self.assertIn(status, (422, 503), result); self.assertNotIn('preview_id', result)
            self.assertEqual(self.manager.load_session(self.session['session_id'])['session']['benchmarks'], [])

    def test_revision_changes_while_fetching_reject_late_result_without_holding_lock(self):
        original = self.client.reference_data
        def late(*args, **kwargs):
            acquired = []
            def check():
                with web_app.state_lock: acquired.append(True)
            worker = threading.Thread(target=check); worker.start(); worker.join(2)
            self.assertEqual(acquired, [True], 'Fetch must not hold the RFQ lock during API I/O')
            updated = deepcopy(self.session); updated['rfq_t'] = '16:01:00'
            self.manager.save_session(updated, {})
            return original(*args, **kwargs)
        self.client.reference_data = late
        status, result = self.request(action='fetch')
        self.assertEqual(status, 409, result); self.assertNotIn('preview_id', result)

    def test_viewer_busy_and_retired_routes_remain_guarded(self):
        with patch.object(web_app, 'is_viewer_mode', return_value=True):
            self.assertEqual(self.request(action='fetch')[0], 403)
        web_app.bbg_request_slot.acquire()
        try: self.assertEqual(self.request(action='fetch')[0], 503)
        finally: web_app.bbg_request_slot.release()
        self.assertEqual(self.request('/api/bbg-bop-extract', mode='api')[0], 410)


@unittest.skipUnless(shutil.which('node'), 'Node required for presentation contracts')
class BopFrontendTests(unittest.TestCase):
    def test_shared_errors_are_actionable_and_preserve_validation(self):
        self.run_js("""
require('./web/ui.js');
const format=globalThis.RFQUI.errorMessage;
assert(format(new Error('Bloomberg SessionStarted timed out.')).includes('Sign in to Terminal'));
assert(format('Bloomberg ServiceOpened timed out.').includes('data service'));
assert(format('Failed to fetch').includes('check whether it completed'));
assert(!format('Traceback sqlite3.OperationalError: private path').includes('private path'));
assert.equal(format('Buy volatility must be a positive percentage.'),'Buy volatility must be a positive percentage.');
assert(format('Unexpected token < in JSON').includes('unreadable response'));
assert(!format('Failed to fetch').includes('No values saved'));
const mapping={valuation_method:'monthly_reference_average',monthly_legs:[{month:'2027-01',buy_bop_id:'BOPTEST1',sell_bop_id:'BOPTEST2'}]};
const html=api.mappingHTML({label:'Q1',mapping});
assert(html.includes('Monthly average'));
assert(html.includes('not a directly priced period option'));
assert(!html.includes('Independently settled'));
""")

    def run_js(self, script):
        result = subprocess.run([shutil.which('node'), '-e', "const assert = require('assert'); require('./web/date_format.js'); const b = require('./web/bloomberg.js'); const api = require('./web/bop_benchmarks.js');\n" + script], cwd=ROOT, capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_scope_choices_keep_all_requested_distinct_from_explicit_mapped_subset(self):
        self.run_js("""
const plan={rows:[{key:'jan',label:'Jan27 · 72/65',mapping:{}},
 {key:'feb',label:'Feb27 · 72/65',mapping:{}},
 {key:'q1',label:'Q1 <test>',mapping:null}]}, before=JSON.stringify(plan);
assert.deepEqual(api.scopeKeys(plan,'__all__'),['jan','feb','q1']);
assert.deepEqual(api.scopeKeys(plan,'__mapped__'),['jan','feb']);
assert.deepEqual(api.scopeKeys(plan,'jan'),['jan']);
assert.deepEqual(api.scopeKeys(null,'__mapped__'),[]);
assert.deepEqual(api.scopeKeys(plan,''),[]);
const html=api.scopeOptionsHTML(plan);
assert(html.indexOf('All requested structures')<html.indexOf('All mapped structures (2/3)'));
assert(html.includes('value="q1" disabled')); assert(html.includes('Q1 &lt;test&gt;'));
assert(!api.scopeOptionsHTML({rows:plan.rows.slice(0,2)}).includes('__mapped__'));
assert(!api.scopeOptionsHTML({rows:[plan.rows[2]]}).includes('__mapped__'));
assert.equal(JSON.stringify(plan),before);
""")

    def test_mapped_scope_fetch_sends_only_explicit_mapped_keys_without_saving(self):
        self.run_js("""
(async () => {
 const plan={rows:[{key:'jan',mapping:{}},{key:'feb',mapping:{}},{key:'q1',mapping:null}]};
 const context={session_id:'a',expected_revision_id:'r1',expected_row_version:1}, calls=[];
 let staged;
 const response={context,complete:true,preview_id:'preview',benchmarks:{jan:{net_premium:'1.00'},feb:{net_premium:'1.10'}}};
 await api.fetchPreview({context:()=>context,valid:()=>true,preview:p=>{staged=p;},fetch:async(path,options)=>{
  calls.push([path,JSON.parse(options.body)]);return {ok:true,json:async()=>response};
 }},api.scopeKeys(plan,'__mapped__'),{context});
 assert.equal(calls.length,1); assert.equal(calls[0][0],'/api/bbg-api-prices');
 assert.deepEqual(calls[0][1].structure_ids,['jan','feb']);
 assert.deepEqual(Object.keys(staged.benchmarks),['jan','feb']);
 assert(!('q1' in staged.benchmarks));
})().catch(e=>{console.error(e);process.exitCode=1;});
""")

    def test_standard_draft_decimal_strings_and_zero_survive_serialization(self):
        self.run_js("""
const row = {source:'BOP_API',premium:'0.861345678901234567890123456789',atm_strike:'72',lower_strike:'65',swap_ref:'72',timestamp:'2026-10-04T16:30:00.123456+08:00',bop_id:'BOPJAN72'};
const values = Object.fromEntries(b.fields.map(f => [f, row[f] ?? '']));
assert.equal(b.editedRow(row, values).source, 'BOP_API');
assert.equal(b.editedRow(row, {...values,premium:'0.861345678901234567890123456788'}).source, 'MANUAL_EDIT');
assert.equal(b.serialize({'Jan27|-7':row})['Jan27|-7'].premium, row.premium);
assert.equal(b.serialize({'Jan27|-7':{...row,premium:'0'}})['Jan27|-7'].premium, '0');
assert.throws(() => b.serialize({'Jan27|-7':{...row,premium:'NaN'}}));
""")

    def test_monthly_review_is_ordered_escaped_and_presentation_only(self):
        self.run_js("""
const mapping={valuation_method:'monthly_strip', buy_put_strike:'72',sell_put_strike:'65',
 monthly_legs:[{month:'2027-01',buy_bop_id:'<script>',sell_bop_id:'BOPJAN65'},{month:'2027-03',buy_bop_id:'BOPMAR72',sell_bop_id:'BOPMAR65'}]};
const details=api.mappingHTML({label:'Winter <test>',mapping});
assert(details.includes('Monthly strip')); assert(details.includes('&lt;script&gt;')); assert(!details.includes('<script>'));
assert(details.indexOf('2027-01')<details.indexOf('2027-03'));
const row={structure_id:'s1',net_premium:'1.055',valuation_at:'2026-10-04T16:30:00+08:00',
 provenance:{valuation_method:'monthly_strip',requested_label:'Winter <test> · 72/65',mapping,aggregation:{total_quantity_bbl:'400000'},
 monthly_values:[{month:'2027-01',quantity_bbl:'100000',buy_leg_premium:'1.48',sell_leg_premium:'0.62',net_premium:'0.86',swap_ref:'90'},
 {month:'2027-03',quantity_bbl:'300000',buy_leg_premium:'2.04',sell_leg_premium:'0.92',net_premium:'1.12',swap_ref:'84'}]}};
const data={benchmarks:{s1:row}}, original=JSON.stringify(data), html=api.reviewHTML(data);
assert(html.includes('04-10-2026 16:30:00 MYT')); assert(!html.includes('2026-10-04'));
assert(html.includes('Σ(barrels'));assert(html.includes('Weighted net: 1.05')); // existing JS toFixed semantics
assert(html.includes('Winter &lt;test&gt;')); assert.equal(JSON.stringify(data),original);
assert.equal(api.reviewHTML({benchmarks:{s1:{provenance:{valuation_method:'direct'}}}}),'');
assert(api.reviewHTML({benchmarks:{s1:{...row,source:'BOP_API',provenance:{original_capture:{provenance:row.provenance}}}}}).includes('Weighted net: 1.05'));
const standard={...row,premium:'0.'+'3'.repeat(28),net_premium:undefined};
standard.provenance.aggregation.decimal_projection={significant_digits:28,max_decimal_places:28};
const standardHTML=api.reviewHTML({benchmarks:{'Q127|-7':standard}});
assert(standardHTML.includes('Weighted net: 0.33'));
assert(standardHTML.includes('Exact fractions are retained'));
assert(!standardHTML.includes('NaN'));
const reference=JSON.parse(JSON.stringify(row));
reference.source='BOP_API';
reference.provenance.valuation_method='monthly_reference_average';
delete reference.provenance.aggregation.total_quantity_bbl;
const referenceHTML=api.reviewHTML({benchmarks:{s1:reference}});
assert(referenceHTML.includes('Month weight'));
assert(referenceHTML.includes('Equal average: 2 months · Net benchmark: 1.05'));
assert(!referenceHTML.includes('undefined'));
assert(!referenceHTML.includes('Total:'));
""")
        css = (ROOT / 'web' / 'styles.css').read_text(encoding='utf-8')
        self.assertRegex(css, r'\.bbg-strip-table table\s*\{[^}]*min-width:\s*960px')
        self.assertRegex(css, r'\.bbg-strip-table td\s*\{[^}]*white-space:\s*nowrap')

    def test_monthly_evidence_cannot_enter_benchmark_row_operations(self):
        source = (ROOT / 'web' / 'flexible_benchmarks.js').read_text(encoding='utf-8')
        self.assertNotIn("root.querySelectorAll('tbody tr')", source)
        self.assertNotIn("root.querySelector('tbody')", source)
        self.run_js("""
const fs=require('fs'),vm=require('vm');
const source=fs.readFileSync('./web/flexible_benchmarks.js','utf8');
const start=source.indexOf('const rows = () =>'),end=source.indexOf('const readyRows',start);
const benchmark={dataset:{id:'s1'}},evidence={dataset:{}};
const context={root:{querySelectorAll:selector=>selector==='.flex-review-table tbody tr[data-id]'?[benchmark]:[evidence,benchmark]}};
vm.runInNewContext(source.slice(start,end)+'result=rows()',context);
assert.equal(context.result.length,1);assert.equal(context.result[0].dataset.id,'s1');
""")

    def test_late_preview_rejected_after_session_revision_or_input_changes(self):
        self.run_js("""
(async () => {
  for (const change of ['session_id','expected_revision_id','inputs']) {
    let finish, applied=false, valid=true;
    const context={session_id:'a',expected_revision_id:'r1',expected_row_version:1};
    let current={...context};
    const pending=api.fetchPreview({context:()=>current, valid:()=>valid, preview:()=>{applied=true;},
      fetch:()=>new Promise(resolve=>{finish=resolve;})}, ['s1'], {context});
    if (change === 'inputs') valid=false; else current[change]='changed';
    finish({ok:true,json:async()=>({context,complete:true,preview_id:'preview',benchmarks:{s1:{net_premium:'0'}}})});
    await assert.rejects(pending,/changed/); assert.equal(applied,false);
  }
})().catch(e=>{console.error(e);process.exitCode=1;});
""")

    def test_fetch_uses_only_explicit_keys_and_does_not_save_automatically(self):
        self.run_js("""
(async () => {
  const context={session_id:'a',expected_revision_id:'r1',expected_row_version:1}, calls=[];
  let staged;
  const result={context,complete:true,preview_id:'preview',benchmarks:{s1:{net_premium:'0'}}};
  await api.fetchPreview({context:()=>context,valid:()=>true,preview:p=>{staged=p;},fetch:async(path,options)=>{
    calls.push([path,JSON.parse(options.body)]); return {ok:true,json:async()=>result};
  }}, ['s1'], {context});
  assert.equal(calls.length,1); assert.equal(calls[0][0],'/api/bbg-api-prices');
  assert.deepEqual(calls[0][1].structure_ids,['s1']); assert.equal(staged.preview_id,'preview');
})().catch(e=>{console.error(e);process.exitCode=1;});
""")
