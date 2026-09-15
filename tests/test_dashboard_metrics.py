from copy import deepcopy
from dashboard_metrics import comparison, history, history_combined, package_summary


def fixture():
    q = dict(tenor='Jan27', band='-5', premium=2.5, atm_strike=80, lower_strike=75)
    return dict(session=dict(session_id='s1', date='2026-08-24', rfq_t='23:58:00',
        tenor_band_pairs=[dict(tenor='Jan27',band='-5')],
        bbg_benchmarks={'Jan27|-5':dict(premium=2.6,atm_strike=80,lower_strike=75)}),
        approved_cps={'ANZ':dict(rfq_a='00:03:00',quotes=[q])})


def test_strike_matching_and_midnight():
    p=fixture()
    result = comparison(p,'Jan27','-5')
    row=result['rows'][0]
    assert row['delta']==-0.1 and row['seconds']==300
    assert result['method']['mode'] == 'current_rfq'
    assert result['quality']['matched_direct_quotes'] == 1
    assert row['status'] == 'Valid quote'
    p['approved_cps']['ANZ']['quotes'][0]['atm_strike']='80.0000000001'
    p['approved_cps']['ANZ']['quotes'][0]['lower_strike']='75.0000000001'
    row=next(r for r in comparison(p,'Jan27','-5')['rows'] if r['cp']=='ANZ')
    assert row['comparable'] and row['comparison_reason'] == 'matched'
    assert row['status'] == 'Valid quote'
    # Width mismatch: 6-wide instead of requested 5-wide
    p['approved_cps']['ANZ']['quotes'][0]['atm_strike']=81
    row=next(r for r in comparison(p,'Jan27','-5')['rows'] if r['cp']=='ANZ')
    assert row['delta'] is None and row['premium']==2.5
    assert row['comparison_reason'] == 'structure_mismatch'
    assert row['status'] == 'Structure mismatch; excluded'
    # Strike drift outside tolerance (> $1.50):
    p['approved_cps']['ANZ']['quotes'][0]['atm_strike']=83
    p['approved_cps']['ANZ']['quotes'][0]['lower_strike']=78
    row=next(r for r in comparison(p,'Jan27','-5')['rows'] if r['cp']=='ANZ')
    assert row['delta'] is None
    assert row['comparison_reason'] == 'strike_mismatch'
    assert row['status'] == 'Different strikes; comparison excluded'


def test_calculated_missing_and_unrequested():
    p=fixture()
    p['approved_cps']['ANZ']['quotes'][0]['is_synthetic']=True
    row=next(r for r in comparison(p,'Jan27','-5')['rows'] if r['cp']=='ANZ')
    assert not row['comparable'] and row['source']=='Calculated'
    assert not comparison(p,'Q127','-5')['requested']
    p['session']['bbg_benchmarks']={}
    assert all(r['delta'] is None for r in comparison(p,'Jan27','-5')['rows'])


def test_equal_rfq_weight_and_scope():
    p=fixture(); other=deepcopy(p)
    other['approved_cps']['ANZ']['quotes'][0]['premium']=2.3
    result=history({'one':p,'two':other},'Jan27','-5')
    row=next(r for r in result['rows'] if r['cp']=='ANZ')
    assert result['rfqs']==2 and row['samples']==2 and row['delta']==-0.2
    assert row['median_seconds']==300 and row['p90_seconds']==300
    assert history({'one':p},'Q127','-5')['rfqs']==0


def test_history_keeps_direct_premiums_when_strikes_are_not_comparable():
    p = fixture()
    # Strike difference of $5.00 exceeds market drift tolerance ($1.50)
    p['approved_cps']['ANZ']['quotes'][0]['atm_strike'] = 75.0
    p['approved_cps']['ANZ']['quotes'][0]['lower_strike'] = 70.0
    result = history({'one': p}, 'Jan27', '-5')
    row = next(item for item in result['rows'] if item['cp'] == 'ANZ')
    observation = next(item for item in result['observations'] if item['cp'] == 'ANZ')
    assert row['delta'] is None
    assert row['mean_premium'] == 2.5
    assert row['premium_samples'] == 1
    assert observation['premium'] == 2.5
    assert not observation['comparable']
    assert result['quality']['priced_direct_quotes'] == 1


def test_market_drift_does_not_make_different_contractual_strikes_comparable():
    p = fixture()
    # Brent spot drifted by $0.40 between blast and CP quote arrival
    p['approved_cps']['ANZ']['quotes'][0]['atm_strike'] = 80.40
    p['approved_cps']['ANZ']['quotes'][0]['lower_strike'] = 75.40
    result = comparison(p, 'Jan27', '-5')
    row = next(r for r in result['rows'] if r['cp'] == 'ANZ')
    assert not row['comparable']
    assert row['comparison_basis'] == 'not_comparable'
    assert row['delta'] is None and row['premium'] == 2.5


def test_missing_or_assumed_strikes_are_not_confirmed_matches():
    for target, field in [('cp', 'atm_strike'), ('cp', 'lower_strike'),
                          ('bbg', 'atm_strike'), ('bbg', 'lower_strike')]:
        p = fixture()
        item = p['approved_cps']['ANZ']['quotes'][0] if target == 'cp' else p['session']['bbg_benchmarks']['Jan27|-5']
        item.pop(field)
        row = next(r for r in comparison(p, 'Jan27', '-5')['rows'] if r['cp'] == 'ANZ')
        assert row['comparison_basis'] == 'assumed'
        assert not row['comparable'] and row['delta'] is None
        assert row['premium'] == 2.5
    p = fixture()
    p['approved_cps']['ANZ']['quotes'][0]['strike_source'] = 'assumed'
    assert next(r for r in comparison(p, 'Jan27', '-5')['rows'] if r['cp'] == 'ANZ')['comparison_basis'] == 'assumed'


def test_swap_reference_drift_does_not_exclude_matching_strikes():
    p = fixture()
    p['approved_cps']['ANZ']['quotes'][0]['swap_ref'] = 81.5
    p['session']['bbg_benchmarks']['Jan27|-5']['swap_ref'] = 80
    assert next(r for r in comparison(p, 'Jan27', '-5')['rows'] if r['cp'] == 'ANZ')['comparable']


def test_package_keeps_widths_and_quarterly_separate():
    p=fixture()
    p['session']['tenor_band_pairs'] += [
        {'tenor':'Q127','band':'-5'}, {'tenor':'Jan27','band':'-10'}
    ]
    p['session']['bbg_benchmarks'].update({
        'Q127|-5': {'premium':4.0,'atm_strike':80,'lower_strike':75},
        'Jan27|-10': {'premium':4.0,'atm_strike':80,'lower_strike':70},
    })
    p['approved_cps']['ANZ']['quotes'] += [
        {'tenor':'Q127','band':'-5','premium':3.9,'atm_strike':80,'lower_strike':75},
        {'tenor':'Jan27','band':'-10','premium':3.8,'atm_strike':80,'lower_strike':70},
    ]
    result=package_summary(p,'all',['both'])
    assert {(s['label'],s['band']) for s in result['sections']} == {
        ('Monthly tenors','-5'),('Monthly tenors','-10'),('Quarterly tenor','-5')}
    assert all(s['structure_count']==1 for s in result['sections'])
    assert result['sections'][0]['best']['cp']=='ANZ'
    assert result['sections'][0]['matrix'][0]['cells'][0]['status'] == 'matched'
    assert result['method']['mode'] == 'package'


def test_combined_history_averages_within_rfq_then_across_rfqs():
    first = fixture()
    first['session']['tenor_band_pairs'].append({'tenor': 'Feb27', 'band': '-5'})
    first['session']['bbg_benchmarks']['Feb27|-5'] = {'premium': 3.0, 'atm_strike': 80, 'lower_strike': 75}
    first['approved_cps']['ANZ']['quotes'].append(
        {'tenor': 'Feb27', 'band': '-5', 'premium': 2.9, 'atm_strike': 80, 'lower_strike': 75}
    )
    second = deepcopy(first)
    second['approved_cps']['ANZ']['quotes'][0]['premium'] = 2.7  # Jan delta +0.1
    second['approved_cps']['ANZ']['quotes'][1]['premium'] = 3.3  # Feb delta +0.3

    result = history_combined({'one': first, 'two': second}, 'monthly', '-5')
    row = next(item for item in result['rows'] if item['cp'] == 'ANZ')
    assert result['rfqs'] == 2
    assert row['samples'] == 2
    assert row['matched_observations'] == 4
    assert row['requested_observations'] == 4
    assert row['coverage'] == 1.0
    assert row['mean_premium'] == 2.85
    assert row['premium_samples'] == 2
    assert row['responses'] == 2
    assert row['delta'] == 0.05
    assert result['method']['weighting'] == 'equal_per_rfq_after_equal_per_structure'
    assert result['quality']['requested_observations'] == 60
    assert result['quality']['matched_observations'] == 4



def test_cp_disposition_and_panel_engagement():
    p = fixture()
    p['session']['cp_dispositions'] = {'JPM': 'declined', 'MERC': 'uninvited'}
    res = comparison(p, 'Jan27', '-5')
    jpm = next(r for r in res['rows'] if r['cp'] == 'JPM')
    merc = next(r for r in res['rows'] if r['cp'] == 'MERC')
    assert jpm['source'] == 'Declined' and jpm['status'] == 'Explicit decline (passed)'
    assert merc['source'] == 'Uninvited' and merc['status'] == 'Not invited / excluded'
    q = res['quality']
    assert q['explicit_declines'] == 1
    assert q['uninvited_counterparties'] == 1
    assert q['panel_invited'] is None  # Unrecorded invitations cannot be inferred.
    assert q['panel_participating'] == 2  # 1 direct quote (ANZ) + 1 explicit decline (JPM)
    assert q['official_response_rate'] is None


def test_delta_best_metrics():
    p = fixture()
    # Add BNP with higher premium (2.55 vs ANZ's 2.50)
    p['approved_cps']['BNP'] = dict(
        rfq_a='00:04:00',
        quotes=[dict(tenor='Jan27', band='-5', premium=2.55, atm_strike=80, lower_strike=75)]
    )
    res = comparison(p, 'Jan27', '-5')
    assert res['best_premium'] == 2.5
    assert res['best_cps'] == ['ANZ']
    anz = next(r for r in res['rows'] if r['cp'] == 'ANZ')
    bnp = next(r for r in res['rows'] if r['cp'] == 'BNP')
    assert anz['delta_best'] == 0.0 and anz['is_best'] is True
    assert bnp['delta_best'] == 0.05 and bnp['is_best'] is False

    # Check history calculation with delta_best
    hist = history({'s1': p}, 'Jan27', '-5')
    h_anz = next(r for r in hist['rows'] if r['cp'] == 'ANZ')
    h_bnp = next(r for r in hist['rows'] if r['cp'] == 'BNP')
    assert h_anz['delta_best'] == 0.0 and h_anz['best_wins'] == 1
    assert h_bnp['delta_best'] == 0.05 and h_bnp['best_wins'] == 0


def test_delta_best_excludes_different_strikes():
    p = fixture()
    # ANZ and BNP both have strikes differing from BBG's (80/75)
    p['approved_cps']['ANZ']['quotes'][0]['atm_strike'] = 74.5
    p['approved_cps']['ANZ']['quotes'][0]['lower_strike'] = 69.5
    p['approved_cps']['BNP'] = dict(
        rfq_a='00:04:00',
        quotes=[dict(tenor='Jan27', band='-5', premium=2.56, atm_strike=74.18, lower_strike=69.18)]
    )
    res = comparison(p, 'Jan27', '-5')
    assert res['best_premium'] is None
    assert res['best_cps'] == []
    anz = next(r for r in res['rows'] if r['cp'] == 'ANZ')
    bnp = next(r for r in res['rows'] if r['cp'] == 'BNP')
    # Both benchmark and best-quote analysis require comparable strikes.
    assert anz['delta'] is None
    assert bnp['delta'] is None
    assert anz['delta_best'] is None and anz['is_best'] is False
    assert bnp['delta_best'] is None and bnp['is_best'] is False
