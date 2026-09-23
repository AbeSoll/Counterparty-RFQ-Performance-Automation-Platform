"""Synthetic Phase 1 request builders, not operational data or CP templates."""
from pathlib import Path
import json


def flexible_example(*, net_only=False):
    corpus = json.loads((Path(__file__).parent / 'fixtures/flexible_rfq/contract-corpus.json').read_text(encoding='utf-8'))
    request = corpus['request']
    pairs = {p['id']: p for p in request['strike_pairs']}
    session = dict(session_id=request['session_id'], date=request['rfq_date'], exercise_sequence=1,
                   structure_schema_version=2, commodity='Brent (CO1)', delivery_periods=[], requested_structures=[], benchmarks=[])
    for period in request['periods']:
        session['delivery_periods'].append(dict(period_id=period['id'], label=period['display_label'],
            delivery_months=period['delivery_months'], monthly_quantities_bbl=['500000'] * len(period['delivery_months'])))
    for row in request['structures']:
        pair = pairs[row['strike_pair_id']]
        session['requested_structures'].append(dict(structure_id=row['id'], period_id=row['period_id'],
            buy_put_strike=pair['buy_put_strike'], sell_put_strike=pair['sell_put_strike'],
            quote_basis='synthetic_strip_usd_per_bbl', settlement_convention='synthetic_test_only'))
    quotes = []
    for row in corpus['expected_quotes']:
        quote = dict(row, review_status='approved', terms_confirmed=True, reviewed_by='fixture-reviewer',
                     reviewed_at='2030-09-24T16:30:00+08:00', quoted_at='2030-09-24T16:10:00+08:00')
        if net_only:
            quote.pop('buy_leg_premium')
            quote.pop('sell_leg_premium')
        quotes.append(quote)
    session['benchmarks'] = [dict(quotes[0], source='SYNTHETIC_MANUAL', valuation_at='2030-09-24T16:00:00+08:00')]
    return session, {'ANZ': dict(cp_name='ANZ', received_at='2030-09-24T16:11:00+08:00',
                               raw_text='SYNTHETIC fixture, not a market quote', quotes=quotes)}


def legacy_example():
    pairs = [dict(tenor=tenor, band=band) for tenor in ('Jan27', 'Feb27', 'Mar27', 'Q127') for band in ('-5', '-10')]
    benchmarks = {p['tenor'] + '|' + p['band']: dict(p, premium='2.6', atm_strike='80',
                    lower_strike=str(80 + int(p['band'])), swap_ref='81', timestamp='16:00:00') for p in pairs}
    session = dict(session_id='20260824-01', date='2026-08-24', exercise_sequence=1, rfq_t='16:00:00',
                   commodity='Brent (CO1)', tenor_band_pairs=pairs, bbg_benchmarks=benchmarks)
    quotes = [dict(p, premium='2.5', atm_strike='80', lower_strike=str(80 + int(p['band'])),
                   swap_ref='81', quote_type='Indic') for p in pairs]
    return session, {'ANZ': dict(cp_name='ANZ', rfq_a='16:10:00', raw_text='SYNTHETIC legacy fixture', quotes=quotes)}
