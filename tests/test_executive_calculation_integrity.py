"""Synthetic original-value, timing and population proofs for Executive Analytics."""
from copy import deepcopy
from decimal import Decimal, localcontext

from dashboard_metrics import comparison, history, history_combined, package_summary, _distribution_stats
from rfq_platform.domain.time import recorded_arrival_seconds
from test_dashboard_metrics import fixture


def test_distribution_exact_fence_and_unrounded_statistics():
    stats = _distribution_stats(['0', '.01', '.02', '.04', '.085'])
    assert stats['outliers'] == []  # Exactly on the upper Tukey fence.
    assert stats['raw_upper_whisker'] == '0.085'
    one = _distribution_stats(['.00496'])
    assert one['median'] == .00496 and Decimal(one['raw_median']) == Decimal('.00496')
    assert one['raw_points'] == ['0.00496']
    assert _distribution_stats(['not numeric', 'NaN', None]) is None


def test_standard_original_prices_sort_and_package_averages():
    data = fixture()
    a = data['approved_cps']['ANZ']['quotes'][0]
    a['premium'] = '2.60000496'
    data['approved_cps']['BNP'] = deepcopy(data['approved_cps']['ANZ'])
    data['approved_cps']['BNP']['quotes'][0]['premium'] = '2.60000495'
    result = comparison(data, 'Jan27', '-5')
    assert result['rows'][0]['cp'] == 'BNP'
    row = next(row for row in result['rows'] if row['cp'] == 'ANZ')
    assert row['delta'] == .00000496
    assert Decimal(row['raw_delta']) == Decimal('.00000496')
    package = package_summary(data)['sections'][0]
    assert package['rows'][0]['cp'] == package['best']['cp'] == 'BNP'
    assert Decimal(next(row for row in package['rows'] if row['cp'] == 'ANZ')['raw_avg_delta']) == Decimal('.00000496')
    hist = history({'one': data}, 'Jan27', '-5')
    assert hist['rows'][0]['cp'] == 'BNP'


def test_matched_quote_arrival_not_response_duration_with_distinct_requests():
    data = fixture()
    data['session'].update(date='2026-10-01', rfq_t='10:00:00')
    a = data['approved_cps']['ANZ']['quotes'][0]
    a.update(requested_at='10:00:00', quoted_at='10:10:00.125')
    data['approved_cps']['BNP'] = deepcopy(data['approved_cps']['ANZ'])
    data['approved_cps']['BNP']['quotes'][0].update(requested_at='10:09:00', quoted_at='10:11:00.875')
    original = deepcopy(data)
    result = history({'one': data}, 'Jan27', '-5')
    pair = result['pairwise']['ANZ']['BNP']['evidence'][0]
    assert pair['quote_time_difference_seconds'] == -60.75
    assert pair['timestamp_coverage'] == {'matched': 1, 'total': 1}
    b = next(row for row in result['observations'] if row['cp'] == 'BNP')
    assert b['seconds'] == 120.875
    assert b['structure_quote_details']['Jan27|-5']['rfq_t'] == '10:09:00'
    assert data == original


def test_arrival_inference_keeps_actual_next_day_request_and_missing_evidence():
    after = recorded_arrival_seconds('2026-10-01', '2026-10-02T00:01:00+08:00', '00:02:00.125')
    before = recorded_arrival_seconds('2026-10-01', '23:59:00', '00:00:00.125')
    assert after - before == 120
    assert recorded_arrival_seconds('2026-10-01', '10:00:00', None) is None
    assert recorded_arrival_seconds('2026-10-01', '10:00:00', 'invalid') is None


def test_combined_mean_pools_original_quotes_but_distribution_and_outcomes_keep_rfq_basis():
    first = fixture()
    first['approved_cps']['ANZ']['quotes'][0]['premium'] = '2.62'
    first['session']['tenor_band_pairs'].append(dict(tenor='Feb27', band='-5'))
    first['session']['bbg_benchmarks']['Feb27|-5'] = dict(premium='2.6', atm_strike=80, lower_strike=75)
    first['approved_cps']['ANZ']['quotes'].append(dict(first['approved_cps']['ANZ']['quotes'][0], tenor='Feb27'))
    second = fixture()
    second['approved_cps']['ANZ']['quotes'][0]['premium'] = '2.70'
    result = history_combined({'one': first, 'two': second}, 'monthly', '-5')
    row = next(row for row in result['rows'] if row['cp'] == 'ANZ')
    with localcontext() as context:
        context.prec = 100
        assert Decimal(row['raw_delta']) == Decimal('.14') / Decimal(3)
    assert row['samples'] == 2 and row['quote_samples'] == 3
    assert row['distribution_bbg']['points'] == [.02, .1]
    assert result['method']['weighting'] == 'equal_per_eligible_quote'
