"""Synthetic, in-memory regressions for Flexible calculation integrity."""
from copy import deepcopy
from decimal import Decimal
import json
import unittest

from rfq_platform.application.flexible_comparison import (
    calculate_flexible_summary, flexible_dashboard_metrics,
)
from rfq_platform.application.flexible_history import calculate_flexible_cumulative, flexible_history


def fixture(size=2, session_id='synthetic-1'):
    session = dict(session_id=session_id, date='2031-01-01', exercise_sequence=1,
        structure_schema_version=2, rfq_t='10:00:00',
        counterparty_snapshot={cp: dict(code=cp, classification='ISDA', active=True)
                               for cp in ('ANZ', 'CITI', 'MSCG', 'ENGIE')},
        delivery_periods=[dict(period_id='p', label='Jan31', delivery_months=['2031-01'],
                               monthly_quantities_bbl=['100'])],
        requested_structures=[dict(structure_id=f's{i}', period_id='p', buy_put_strike=str(80+i),
            sell_put_strike=str(75+i), quote_basis='synthetic_test', settlement_convention='synthetic_test')
            for i in range(size)],
        benchmarks=[dict(structure_id=f's{i}', net_premium='5') for i in range(size)])
    return session


def quote(index=0, net='5', **fields):
    return dict(structure_id=f's{index}', net_premium=net, **fields)


def payload(session, responses):
    return {session['session_id']: dict(session=session, approved_cps=responses)}


def cp_row(result, cp='ANZ', key='rows', name='cp'):
    return next(row for row in result[key] if row[name] == cp)


class FlexibleTimingIntegrityTests(unittest.TestCase):
    def test_one_missing_clock_does_not_inherit_first_response_or_dilute_average(self):
        session = fixture()
        responses = {'ANZ': dict(first_quoted_at='10:01:00', quotes=[
            quote(quoted_at='10:05:00'), quote(1)])}
        before = deepcopy(responses)
        summary = calculate_flexible_summary(session, responses)
        row = cp_row(summary, key='cp_summaries', name='cp_name')
        self.assertEqual(row['responsiveness_sec'], 300)
        self.assertEqual(row['response_observation_count'], 1)
        self.assertIsNone(summary['structures'][1]['leaderboard'][0]['quoted_at'])
        cumulative = calculate_flexible_cumulative(payload(session, responses))
        self.assertEqual(cp_row(cumulative, key='rankings', name='cp_name')['response_observation_count'], 1)
        self.assertEqual(cumulative['sessions'][0]['cp_metrics']['ANZ']['raw_response_seconds_sum'], '300')
        history = flexible_history(payload(session, responses))
        observation = cp_row(history, key='observations')
        self.assertEqual(observation['seconds'], 300)
        self.assertEqual(len(observation['structure_seconds']), 1)
        self.assertEqual(len(observation['structure_arrival_seconds']), 1)
        self.assertEqual(responses, before)
        json.dumps(summary, allow_nan=False)
        json.dumps(history, allow_nan=False)

    def test_two_missing_clocks_allow_only_one_response_fallback(self):
        session = fixture()
        responses = {'ANZ': dict(first_quoted_at='10:01:00', quotes=[quote(), quote(1)])}
        summary = cp_row(calculate_flexible_summary(session, responses), key='cp_summaries', name='cp_name')
        self.assertEqual(summary['responsiveness_sec'], 60)
        self.assertEqual(summary['response_observation_count'], 1)
        cumulative = calculate_flexible_cumulative(payload(session, responses))
        metric = cumulative['sessions'][0]['cp_metrics']['ANZ']
        self.assertEqual(metric['response_observation_count'], 1)
        self.assertEqual(metric['raw_response_seconds_sum'], '60')
        observation = cp_row(flexible_history(payload(session, responses)), key='observations')
        self.assertEqual(observation['seconds'], 60)
        self.assertEqual(observation['structure_seconds'], {})
        self.assertEqual(observation['structure_arrival_seconds'], {})
        self.assertTrue(all(q['quoted_at'] is None for q in observation['quote_details']))

    def test_invalid_explicit_clock_never_triggers_response_fallback(self):
        session = fixture()
        for clock in ('09:59:59', 'not-a-clock'):
            with self.subTest(clock=clock):
                responses = {'ANZ': dict(first_quoted_at='10:01:00', quotes=[quote(quoted_at=clock), quote(1)])}
                summary = cp_row(calculate_flexible_summary(session, responses), key='cp_summaries', name='cp_name')
                self.assertIsNone(summary['responsiveness_sec'])
                metric = calculate_flexible_cumulative(payload(session, responses))['sessions'][0]['cp_metrics']['ANZ']
                self.assertEqual(metric['response_observation_count'], 0)
                observation = cp_row(flexible_history(payload(session, responses)), key='observations')
                self.assertEqual(observation['structure_seconds'], {})
                # A recorded arrival can still precede its request; retain the
                # actual instant, but never turn it into a valid response time.
                self.assertEqual(len(observation['structure_arrival_seconds']), int(clock == '09:59:59'))

    def test_no_eligible_quotes_have_no_response_observation(self):
        session = fixture(1)
        responses = {'ANZ': dict(first_quoted_at='10:01:00', quotes=[quote(quote_type='Order')])}
        row = cp_row(calculate_flexible_summary(session, responses), key='cp_summaries', name='cp_name')
        self.assertEqual(row['response_observation_count'], 0)
        self.assertIsNone(row['responsiveness_sec'])

    def test_structure_filter_does_not_reintroduce_response_fallback(self):
        session = fixture()
        responses = {'ANZ': dict(first_quoted_at='10:01:00', quotes=[quote(), quote(1, quoted_at='10:05:00')])}
        sessions = payload(session, responses)
        choices = calculate_flexible_cumulative(sessions)['structure_choices']
        key = next(c['key'] for c in choices if c['buy_put_strike'] == '80')
        metric = calculate_flexible_cumulative(sessions, structure_key=key)['sessions'][0]['cp_metrics']['ANZ']
        self.assertEqual(metric['response_observation_count'], 0)
        self.assertIsNone(cp_row(flexible_history(sessions, structure_key=key))['median_seconds'])

    def test_arrival_map_uses_actual_instants_with_different_cp_requests(self):
        session = fixture(1)
        responses = {
            'ANZ': dict(quotes=[quote(requested_at='2031-01-01T10:00:00+08:00',
                                      quoted_at='2031-01-01T10:05:00+08:00')]),
            'CITI': dict(quotes=[quote(requested_at='2031-01-01T10:04:00+08:00',
                                       quoted_at='2031-01-01T10:05:10+08:00')])}
        history = flexible_history(payload(session, responses))
        a, b = (cp_row(history, cp, key='observations') for cp in ('ANZ', 'CITI'))
        self.assertEqual(list(a['structure_seconds'].values()), [300.0])
        self.assertEqual(list(b['structure_seconds'].values()), [70.0])
        a_arrival = next(iter(a['structure_arrival_seconds'].values()))
        b_arrival = next(iter(b['structure_arrival_seconds'].values()))
        self.assertIsInstance(a_arrival, str)
        self.assertIsInstance(b_arrival, str)
        self.assertEqual(Decimal(b_arrival) - Decimal(a_arrival), Decimal(10))
        self.assertEqual(next(iter(b['structure_quote_details'].values()))['requested_at'],
                         responses['CITI']['quotes'][0]['requested_at'])
        # This verifies the shared Pairwise consumer as well as the producer contract.
        self.assertEqual(history['pairwise']['ANZ']['CITI']['evidence'][0]['time_gap_seconds'], 10)
        json.dumps(history, allow_nan=False)

    def test_subsecond_daily_history_and_cumulative_preserve_actual_request(self):
        session = fixture(1)
        requested = '2031-01-01T23:59:59.900000+08:00'
        responses = {'ANZ': dict(quotes=[quote(requested_at=requested,
            quoted_at='2031-01-02T00:00:00.150000+08:00')])}
        daily = cp_row(flexible_dashboard_metrics(session, responses))
        self.assertEqual(daily['seconds'], .25)
        self.assertEqual(daily['requested_at'], requested)
        history = flexible_history(payload(session, responses))
        row = cp_row(history)
        self.assertEqual(row['median_seconds'], .25)
        self.assertEqual(row['p90_seconds'], .25)
        observation = cp_row(history, key='observations')
        self.assertEqual(list(observation['structure_seconds'].values()), [.25])
        metric = calculate_flexible_cumulative(payload(session, responses))['sessions'][0]['cp_metrics']['ANZ']
        self.assertEqual(metric['raw_response_seconds_sum'], '0.25')


class FlexiblePriceIntegrityTests(unittest.TestCase):
    def test_daily_sort_uses_original_decimal_prices(self):
        session = fixture(1)
        responses = {'ANZ': dict(quotes=[quote(net='5.00000000000000000002')]),
                     'CITI': dict(quotes=[quote(net='5.00000000000000000001')])}
        daily = flexible_dashboard_metrics(session, responses)
        self.assertEqual([r['cp'] for r in daily['rows'] if r['source'] == 'Quoted'], ['CITI', 'ANZ'])
        self.assertEqual(daily['best_cps'], ['CITI'])

    def test_historical_sort_uses_original_deltas_below_display_precision(self):
        session = fixture(1)
        for lower, higher, delta in [('5.00001', '5.00002', '0.00001'),
                ('5.10000000000000000001', '5.10000000000000000002', '0.10000000000000000001')]:
            with self.subTest(lower=lower):
                responses = {'ANZ': dict(quotes=[quote(net=higher)]), 'CITI': dict(quotes=[quote(net=lower)])}
                history = flexible_history(payload(session, responses))
                self.assertEqual([r['cp'] for r in history['rows'][:2]], ['CITI', 'ANZ'])
                self.assertEqual(cp_row(history, 'CITI')['raw_delta'], delta)

    def test_historical_median_and_p90_use_exact_rfq_duration_samples(self):
        sessions = {}
        for index, clock in enumerate(('10:00:00.250000', '10:00:00.750000')):
            session = fixture(1, f'fraction-{index}')
            sessions.update(payload(session, {'ANZ': dict(quotes=[quote(quoted_at=clock)])}))
        row = cp_row(flexible_history(sessions))
        self.assertEqual(row['median_seconds'], .5)
        self.assertEqual(row['raw_median_seconds'], '0.5')
        self.assertEqual(row['p90_seconds'], .75)
        self.assertEqual(row['raw_p90_seconds'], '0.75')

    def test_historical_mean_pools_quotes_but_rfqs_and_distributions_keep_rfqs(self):
        sessions = {}
        for sid, prices in [('one', ['5.10']), ('three', ['5.02'] * 3)]:
            session = fixture(len(prices), sid)
            responses = {'ANZ': dict(quotes=[quote(i, net=p, quoted_at='10:00:00.250000') for i, p in enumerate(prices)]),
                         'CITI': dict(quotes=[quote(i, quoted_at='10:00:00.500000') for i in range(len(prices))])}
            sessions.update(payload(session, responses))
        before = deepcopy(sessions)
        history = flexible_history(sessions)
        row = cp_row(history)
        self.assertEqual(row['raw_delta'], '0.04')
        self.assertEqual(row['raw_delta_best'], '0.04')
        self.assertEqual(row['bbg_quote_count'], 4)
        self.assertEqual(row['samples'], 2)
        self.assertEqual(row['distribution_bbg']['n'], 2)
        self.assertEqual(row['distribution_bbg']['points'], [.02, .10])
        self.assertEqual(sorted(r['raw_delta'] for r in history['observations'] if r['cp'] == 'ANZ'), ['0.02', '0.1'])
        self.assertEqual(history['pairwise']['ANZ']['CITI']['shared_sessions'], 2)
        self.assertEqual(history['pairwise']['ANZ']['CITI']['losses'], 2)
        self.assertEqual(history['method']['weighting'], 'equal_per_eligible_quote')
        self.assertEqual(history['method']['distribution_weighting'], 'equal_per_rfq_after_equal_per_structure')
        self.assertEqual(cp_row(calculate_flexible_cumulative(sessions), key='rankings', name='cp_name')['avg_delta_bbg'], .04)
        self.assertEqual(sessions, before)


class FlexiblePackageIntegrityTests(unittest.TestCase):
    def test_eligibility_is_consistent_across_daily_summary_package_and_history(self):
        rejected = [dict(review_status='unreviewed'), dict(review_status='needs_review'),
                    dict(review_status='rejected'), dict(terms_confirmed=False),
                    dict(is_synthetic=True), dict(quote_type='Order'), dict(quote_type='order')]
        for fields in rejected:
            with self.subTest(fields=fields):
                session = fixture(1)
                responses = {'ANZ': dict(quotes=[quote(net='1', **fields)]), 'CITI': dict(quotes=[quote()])}
                summary = calculate_flexible_summary(session, responses)
                self.assertEqual(summary['total_quotes_count'], 1)
                self.assertEqual(summary['structures'][0]['best_cp'], 'CITI')
                package = cp_row(flexible_dashboard_metrics(session, responses, {'scope': 'package'}), key='rankings', name='cp_name')
                self.assertEqual(package['quote_count'], 0)
                self.assertEqual(package['rank'], '-')
                self.assertEqual(cp_row(flexible_dashboard_metrics(session, responses))['source'], 'Unavailable')
                self.assertEqual(cp_row(flexible_history(payload(session, responses)))['responses'], 0)

    def test_legacy_missing_review_metadata_remains_eligible_everywhere(self):
        session = fixture(1)
        responses = {'ANZ': dict(quotes=[quote()])}
        self.assertEqual(calculate_flexible_summary(session, responses)['total_quotes_count'], 1)
        self.assertEqual(cp_row(flexible_history(payload(session, responses)))['responses'], 1)
        self.assertEqual(cp_row(calculate_flexible_cumulative(payload(session, responses)), key='rankings', name='cp_name')['total_quotes'], 1)

    def test_duplicate_and_unrequested_quotes_cannot_inflate_coverage(self):
        session = fixture()
        responses = {'ANZ': dict(quotes=[quote(), quote(net='4'), quote(1), quote(99)]),
                     'CITI': dict(quotes=[quote(), quote(1)])}
        before = deepcopy(responses)
        summary = calculate_flexible_summary(session, responses)
        anz = cp_row(summary, key='cp_summaries', name='cp_name')
        self.assertEqual(anz['quote_count'], 1)
        self.assertEqual(summary['total_quotes_count'], 3)
        self.assertEqual(cp_row(summary, key='active_cps', name='cp_name')['quoted_structures_count'], 1)
        package = flexible_dashboard_metrics(session, responses, {'scope': 'package'})
        self.assertEqual(cp_row(package, key='rankings', name='cp_name')['coverage_pct'], 50)
        self.assertTrue(all(0 <= r['coverage_pct'] <= 100 for r in package['rankings']))
        self.assertEqual(cp_row(flexible_history(payload(session, responses)))['responses'], 1)
        self.assertEqual(cp_row(calculate_flexible_cumulative(payload(session, responses)), key='rankings', name='cp_name')['total_quotes'], 1)
        self.assertEqual(responses, before)

    def test_package_reuses_official_ranks_and_exact_aggregates_including_inactive(self):
        session = fixture(2)
        responses = {
            'ANZ': dict(quotes=[quote(net='5.00001'), quote(1, net='5.00001')]),
            'CITI': dict(quotes=[quote(net='5.00001', quoted_at='10:00:01'),
                                quote(1, net='5.00001', quoted_at='10:00:01')]),
            'MSCG': dict(quotes=[quote(quote_type='Order')])}
        summary = calculate_flexible_summary(session, responses)
        package = flexible_dashboard_metrics(session, responses, {'scope': 'package'})
        self.assertEqual([r['cp_name'] for r in package['rankings']], [r['cp_name'] for r in summary['cp_summaries']])
        for expected, actual in zip(summary['cp_summaries'], package['rankings']):
            for key in ('rank', 'rank_bbg', 'rank_best', 'rank_resp', 'weighted_score', 'quote_count', 'has_activity'):
                self.assertEqual(actual[key], expected[key], (expected['cp_name'], key))
        self.assertEqual(cp_row(package, key='rankings', name='cp_name')['avg_delta_bbg'], .00001)
        self.assertEqual(cp_row(package, 'MSCG', key='rankings', name='cp_name')['rank'], '-')
        self.assertEqual(cp_row(package, 'ENGIE', key='rankings', name='cp_name')['rank'], '-')
        self.assertEqual(package['rankings'][0]['cp_name'], 'CITI')
        self.assertEqual(cp_row(package, key='rankings', name='cp_name')['raw_avg_delta_bbg_text'], '0.00001')
        json.dumps(package, allow_nan=False)

    def test_quoted_net_remains_authoritative_even_when_legs_disagree(self):
        session = fixture(1)
        for buy, sell in [('7', '1'), ('1', '7')]:
            with self.subTest(buy=buy, sell=sell):
                responses = {'ANZ': dict(quotes=[quote(buy_leg_premium=buy, sell_leg_premium=sell)]),
                             'CITI': dict(quotes=[quote(net='5.01')])}
                summary = calculate_flexible_summary(session, responses)
                self.assertEqual(summary['structures'][0]['best_net'], '5')
                self.assertEqual(summary['structures'][0]['leaderboard'][0]['quoted_net'], '5')
                self.assertEqual(cp_row(flexible_history(payload(session, responses)))['raw_delta'], '0')


if __name__ == '__main__':
    unittest.main()
