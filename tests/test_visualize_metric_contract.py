"""Executive analytics eligibility must follow the selected reference, not BBG."""
from copy import deepcopy
from decimal import Decimal

import pytest

from dashboard_metrics import history, history_combined
from flexible_rfq_helpers import flexible_example, legacy_example
from rfq_platform.application.flexible_comparison import flexible_dashboard_metrics
from rfq_platform.application.flexible_history import flexible_history


def flexible_fixture(peer=True, benchmark=False):
    session, cps = flexible_example(net_only=True)
    structure = session['requested_structures'][0]
    session['requested_structures'] = [structure]
    session['delivery_periods'] = [p for p in session['delivery_periods'] if p['period_id'] == structure['period_id']]
    cps['ANZ']['quotes'] = [q for q in cps['ANZ']['quotes'] if q['structure_id'] == structure['structure_id']]
    if peer:
        cps['MSCG'] = deepcopy(cps['ANZ'])
        cps['MSCG']['cp_name'] = 'MSCG'
        cps['MSCG']['quotes'][0]['net_premium'] = str(Decimal(cps['ANZ']['quotes'][0]['net_premium']) + Decimal('.1'))
    if not benchmark:
        session['benchmarks'] = []
    return session, cps


def test_daily_peer_comparison_does_not_require_bbg():
    session, cps = flexible_fixture()
    result = flexible_dashboard_metrics(session, cps, {'scope': 'daily'})
    quoted = [r for r in result['rows'] if r['source'] == 'Quoted']
    assert len(quoted) == 2
    assert all(not r['comparable'] and r['delta'] is None for r in quoted)
    assert [Decimal(r['raw_delta_best']) for r in quoted] == [Decimal('0'), Decimal('.1')]


def test_daily_single_quote_is_not_a_peer_win():
    session, cps = flexible_fixture(peer=False, benchmark=True)
    result = flexible_dashboard_metrics(session, cps, {'scope': 'daily'})
    row = next(r for r in result['rows'] if r['cp'] == 'ANZ')
    assert row['premium'] is not None and row['delta'] is not None
    assert row['delta_best'] is None and row['raw_delta_best'] is None
    assert row['is_sole_quote'] and not row['is_best']


@pytest.mark.parametrize('query', [{'structure_id': 'missing'}, {'tenor': 'Feb31', 'band': '80/70'}, {'band': '80/7'}])
def test_invalid_daily_structure_never_falls_back(query):
    session, cps = flexible_fixture()
    with pytest.raises(ValueError, match='requested structure'):
        flexible_dashboard_metrics(session, cps, dict(scope='daily', **query))


def test_same_label_different_quantity_requires_exact_structure_id():
    session, cps = flexible_fixture()
    period = deepcopy(session['delivery_periods'][0])
    period.update(period_id='small', monthly_quantities_bbl=['25000'] * len(period['delivery_months']))
    structure = dict(session['requested_structures'][0], structure_id='small_quote', period_id='small')
    session['delivery_periods'].append(period)
    session['requested_structures'].append(structure)
    quote = dict(cps['ANZ']['quotes'][0], structure_id='small_quote', net_premium='9.991234')
    cps['ANZ']['quotes'].append(quote)
    with pytest.raises(ValueError, match='ambiguous'):
        flexible_dashboard_metrics(session, cps, {'tenor': period['label'], 'band': '80/70'})
    result = flexible_dashboard_metrics(session, cps, {'structure_id': 'small_quote'})
    assert result['scope']['structure_id'] == 'small_quote'
    assert next(r for r in result['rows'] if r['cp'] == 'ANZ')['raw_premium'] == '9.991234'


def test_history_reference_counts_and_schema_separation():
    session, cps = flexible_fixture()
    legacy, legacy_cps = legacy_example()
    result = flexible_history({'flex': dict(session=session, approved_cps=cps), 'atm': dict(session=legacy, approved_cps=legacy_cps)})
    assert result['rfqs'] == 1
    assert {r['session_id'] for r in result['observations']} == {'flex'}
    row = next(r for r in result['rows'] if r['cp'] == 'ANZ')
    assert row['samples'] == 0 and row['best_samples'] == 1
    assert row['distribution_best']['n'] == 1
    assert not result['premium_comparable']
    assert result['premium_unavailable_reason']


def test_standard_history_premium_has_explicit_safe_availability():
    session, cps = legacy_example()
    payload = dict(session=session, approved_cps=cps)
    result = history({'one': payload}, 'Jan27', '-10')
    assert result['premium_comparable']
    row = next(r for r in result['rows'] if r['cp'] == 'ANZ')
    assert row['best_samples'] == row['distribution_best']['n']
    # A different explicit ATM strike pair must not become a pooled raw price.
    from dashboard_metrics import _historical_premium_comparable
    assert not _historical_premium_comparable([dict(source='Quoted', premium=1, upper='80', lower='70'), dict(source='Quoted', premium=1, upper='81', lower='71')])
    assert not _historical_premium_comparable([dict(source='Quoted', premium=1, upper=None, lower=None)])
    changed = deepcopy(payload)
    for q in changed['approved_cps']['ANZ']['quotes']:
        if q['tenor'] == 'Jan27' and q['band'] == '-10':
            q.update(atm_strike='81', lower_strike='71')
    result = history({'one': payload, 'two': changed}, 'Jan27', '-10')
    assert not result['premium_comparable'] and result['premium_unavailable_reason']


def test_combined_history_best_contract_keeps_equal_rfq_weight():
    session, cps = legacy_example()
    result = history_combined({'one': dict(session=session, approved_cps=cps)}, 'monthly', '-10')
    row = next(r for r in result['rows'] if r['cp'] == 'ANZ')
    assert row['delta_best'] == 0
    assert row['best_samples'] == 1 and row['distribution_best']['n'] == 1
    assert Decimal(next(r for r in result['observations'] if r['cp'] == 'ANZ')['raw_delta_best']) == 0
    assert not result['premium_comparable'] and result['premium_unavailable_reason']


def test_combined_best_mean_pools_quotes_but_distribution_keeps_rfq_samples():
    session, cps = legacy_example()
    cps['BNP'] = deepcopy(cps['ANZ'])
    cps['BNP']['cp_name'] = 'BNP'
    peer_prices = {'Jan27': '2.4', 'Feb27': '2.2', 'Mar27': '2.0'}
    for quote in cps['BNP']['quotes']:
        if quote['band'] == '-10' and quote['tenor'] in peer_prices:
            quote['premium'] = peer_prices[quote['tenor']]
    first = dict(session=session, approved_cps=cps)
    second = deepcopy(first)
    second['session']['tenor_band_pairs'] = [dict(tenor='Jan27', band='-10')]
    for cp, price in [('ANZ', '2.9'), ('BNP', '2.0')]:
        quote = next(q for q in second['approved_cps'][cp]['quotes'] if q['tenor'] == 'Jan27' and q['band'] == '-10')
        second['approved_cps'][cp]['quotes'] = [dict(quote, premium=price)]
    result = history_combined({'one': first, 'two': second}, 'monthly', '-10')
    row = next(r for r in result['rows'] if r['cp'] == 'ANZ')
    assert row['best_samples'] == 2
    assert Decimal(row['raw_delta_best']) == Decimal('.45')  # Four original quotes, not the mean of two RFQ means.
    assert row['distribution_best']['points'] == [.3, .9]
