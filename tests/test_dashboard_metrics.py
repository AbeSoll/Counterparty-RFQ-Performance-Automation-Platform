from copy import deepcopy
from dashboard_metrics import comparison, history, package_summary


def fixture():
    q = dict(tenor='Jan27', band='-5', premium=2.5, atm_strike=80, lower_strike=75)
    return dict(session=dict(session_id='s1', date='2026-08-24', rfq_t='23:58:00',
        tenor_band_pairs=[dict(tenor='Jan27',band='-5')],
        bbg_benchmarks={'Jan27|-5':dict(premium=2.6,atm_strike=80,lower_strike=75)}),
        approved_cps={'ANZ':dict(rfq_a='00:03:00',quotes=[q])})


def test_strike_matching_and_midnight():
    p=fixture()
    row=comparison(p,'Jan27','-5')['rows'][0]
    assert row['delta']==-0.1 and row['seconds']==300
    p['approved_cps']['ANZ']['quotes'][0]['atm_strike']=81
    row=next(r for r in comparison(p,'Jan27','-5')['rows'] if r['cp']=='ANZ')
    assert row['delta'] is None and row['premium']==2.5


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
