"""Synthetic volatility evidence. Never reads a real terminal or RFQ database."""
from copy import deepcopy
from pathlib import Path
import sys
import tempfile
import unittest

if str(Path(__file__).parent) not in sys.path:
    sys.path.insert(0, str(Path(__file__).parent))

from test_bbg_ovml_bot import FakeController
from test_flexible_rfq_benchmarks import job_for, captured_result
import test_bop_benchmarks as bop_tests
from test_bop_benchmarks import fixture, monthly_fixture
from flexible_rfq_helpers import flexible_example
from rfq_platform.application.bop_benchmarks import fetch_bop_benchmarks, prepare_bop_request
from rfq_platform.application.benchmark_workflow import BenchmarkRequestError
from rfq_platform.application.flexible_benchmarks import validate_exact_result, reviewed_exact_benchmarks
from rfq_platform.application.screen_automation import ScreenAutomationValidationError
from rfq_platform.domain.benchmark import benchmark_volatilities, reviewed_benchmarks
from rfq_platform.domain.structures import preset_months


def add_vols(config, client):
    config['fields']['volatility'] = 'TEST_VOL'
    config['volatility_unit'] = 'percent'
    for row in client.response['securities'].values():
        row['fields']['TEST_VOL'] = '32.1234567890123456789' if row['fields']['TEST_STRIKE'] == '72' else '104.5'


class VolatilityContracts(unittest.TestCase):
    def test_exact_positive_percentages_not_allocation_or_rounded_prices(self):
        self.assertEqual(benchmark_volatilities(dict(upper_avg_vol=' 32.1234567890123456789% ', lower_avg_vol='104.5')),
                         dict(upper_avg_vol='32.1234567890123456789', lower_avg_vol='104.5'))
        self.assertEqual(benchmark_volatilities(dict(upper_volume_pct='50', lower_volume_pct='50')),
                         dict(upper_avg_vol=None, lower_avg_vol=None))
        for value in (None, '', ' '):
            self.assertIsNone(benchmark_volatilities(dict(upper_avg_vol=value))['upper_avg_vol'])
        for value in ('0', '-1', 'NaN', 'Infinity', True, '50% allocation', '1e29'):
            with self.subTest(value=value), self.assertRaises(ValueError):
                benchmark_volatilities(dict(upper_avg_vol=value))

    def exact_job(self):
        session, _ = flexible_example()
        session['benchmarks'] = []
        return session, job_for(session, [session['requested_structures'][0]['structure_id']])

    def test_capture_both_raw_volatilities_and_review_keeps_exact_values(self):
        session, job = self.exact_job()
        controller = FakeController(values={(7,7):'2.1', (8,8):'88',
            (9,9):session['date']+'T16:30:00+08:00', (14,14):'32.1234567890123456789%', (15,15):'104.5%'})
        with tempfile.TemporaryDirectory() as root:
            result = captured_result(job, root, controller=controller)
        preview = validate_exact_result(job, result)
        key = job['structures'][0]['key']
        q = preview['benchmarks'][key]
        self.assertEqual(q['upper_avg_vol'], '32.1234567890123456789')
        self.assertEqual(q['lower_avg_vol'], '104.5')
        self.assertEqual(q['provenance']['raw_values']['upper_avg_vol'], '32.1234567890123456789%')
        self.assertIsNone(q['upper_volume_pct'])
        # An older client omitting new fields cannot silently discard captured vols.
        row = dict(structure_id=key, net_premium=q['net_premium'], swap_ref=q['swap_ref'], valuation_at=q['valuation_at'])
        saved = reviewed_exact_benchmarks(session, dict(benchmarks=[row]), preview,
                                         reviewer='SYNTHETIC', reviewed_at=session['date']+'T16:40:00+08:00')[0]
        self.assertEqual(saved['upper_avg_vol'], q['upper_avg_vol'])
        self.assertEqual(saved['source'], 'SCREEN_AUTOMATION')
        edited = reviewed_exact_benchmarks(session, dict(benchmarks=[dict(row, upper_avg_vol='31')]), preview,
                                          reviewer='SYNTHETIC', reviewed_at=session['date']+'T16:40:00+08:00')[0]
        self.assertEqual(edited['source'], 'MANUAL')
        self.assertEqual(edited['provenance']['original_capture']['upper_avg_vol'], q['upper_avg_vol'])

    def test_incomplete_or_tampered_volatility_cannot_enter_review(self):
        session, job = self.exact_job()
        with tempfile.TemporaryDirectory() as root:
            good = captured_result(job, root)
            for bad in ('', '0', '-1', 'NaN', '10% 20%'):
                c = FakeController(values={(7,7):'2.1', (8,8):'88',
                    (9,9):session['date']+'T16:30:00+08:00', (15,15):bad})
                result = captured_result(job, root, controller=c)
                self.assertEqual(result['status'], 'partial')
                with self.assertRaises(ScreenAutomationValidationError): validate_exact_result(job, result)
        for field in ('upper_avg_vol', 'lower_avg_vol'):
            for mode in ('missing', 'number', 'raw'):
                bad = deepcopy(good)
                if mode == 'missing': bad['rows'][0].pop(field)
                if mode == 'number': bad['rows'][0][field] = '99'
                if mode == 'raw': bad['rows'][0]['raw_values'][field] = '99%'
                with self.subTest(field=field, mode=mode), self.assertRaises(ScreenAutomationValidationError):
                    validate_exact_result(job, bad)

    def test_direct_api_both_modes_and_saved_provenance(self):
        for legacy in (False, True):
            session, config, client = fixture(legacy=legacy)
            add_vols(config, client)
            result = fetch_bop_benchmarks(session, config, client)
            self.assertTrue(result['complete'], result)
            q = next(iter(result['benchmarks'].values()))
            self.assertEqual(q['upper_avg_vol'], '32.1234567890123456789')
            self.assertEqual(q['lower_avg_vol'], '104.5')
            self.assertIn('TEST_VOL', client.calls[0][1])
            if legacy:
                saved = reviewed_benchmarks(result['benchmarks'], ['Jan27|-7'], {}, result['benchmarks'],
                                           rfq_date=session['date'])['Jan27|-7']
            else:
                saved = bop_tests.BopMappingTests.save_flexible(session, result)[0]
            self.assertEqual(saved['upper_avg_vol'], q['upper_avg_vol'])
            self.assertEqual(saved['source'], 'BOP_API')

    def test_configured_vol_is_required_on_both_legs_no_partial_import(self):
        for legacy in (False, True):
            session, config, client = fixture(legacy=legacy)
            add_vols(config, client)
            for value in (None, '', '0', '-1', 'NaN'):
                provider = deepcopy(client)
                provider.response['securities']['BOPJAN65 Comdty']['fields']['TEST_VOL'] = value
                result = fetch_bop_benchmarks(session, config, provider)
                self.assertFalse(result['complete'])
                self.assertEqual(result['benchmarks'], {})
            config['volatility_unit'] = 'fraction'
            with self.assertRaises(BenchmarkRequestError): fetch_bop_benchmarks(session, config, client)
            self.assertEqual(client.calls, [])

    def test_old_mapping_still_fetches_prices_but_never_fabricates_vol(self):
        session, config, client = fixture()
        result = fetch_bop_benchmarks(session, config, client)
        self.assertTrue(result['complete'])
        self.assertIsNone(result['benchmarks']['s1']['upper_avg_vol'])
        self.assertIsNone(result['benchmarks']['s1']['lower_avg_vol'])

    def test_monthly_vols_are_retained_and_averaged_separately_by_leg(self):
        session, config, client = monthly_fixture()
        add_vols(config, client)
        result = fetch_bop_benchmarks(session, config, client)
        self.assertTrue(result['complete'], result)
        q = result['benchmarks']['s1']
        self.assertEqual(q['upper_avg_vol'], '32.1234567890123456789')
        self.assertEqual(q['lower_avg_vol'], '104.5')
        for month in q['provenance']['monthly_values']:
            self.assertEqual(month['upper_avg_vol'], '32.1234567890123456789')
            self.assertEqual(month['lower_avg_vol'], '104.5')

    def test_direct_quarter_half_calendar_and_year_rollover_are_explicit(self):
        for year in (27, 28):
            for label in ('Q1', 'Q2', 'Q3', 'Q4', '1H', '2H', 'Cal'):
                with self.subTest(label=label, year=year):
                    session, config, client = fixture()
                    months = list(preset_months(f"{label}'{year}"))
                    session['delivery_periods'][0].update(label=f"{label}'{year}", delivery_months=months,
                        monthly_quantities_bbl=['500000']*len(months))
                    config['mappings'][0].update(delivery_months=months, monthly_quantities_bbl=['500000']*len(months))
                    add_vols(config, client)
                    self.assertTrue(fetch_bop_benchmarks(session, config, client)['complete'])
                    # A prior-year saved deal must never be silently rolled to a new contract.
                    config['mappings'][0]['delivery_months'] = list(preset_months(f"{label}'{year-1}"))
                    self.assertFalse(prepare_bop_request(session, config)['ready'])


if __name__ == '__main__': unittest.main()
