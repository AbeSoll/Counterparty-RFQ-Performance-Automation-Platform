"""Map saved BOP legs to requested economics and return unsaved valuations."""
from __future__ import annotations

from copy import deepcopy
from datetime import date
import re

from rfq_platform.application.benchmark_workflow import BenchmarkRequestError
from rfq_platform.application.flexible_benchmarks import valuation_timestamp
from rfq_platform.domain.structures import (
    PRODUCT, QUOTE_UNIT, QuoteValues, decimal_value, decimal_text,
    exact_difference, fingerprint, preset_months, validate_request,
)
from rfq_platform.domain.time import normalize_valuation_timestamp
from rfq_platform.domain.rules import session_tenor_band_pairs

SOURCE = 'BOP_API'
MAX_BATCH = 100


def request_rows(session):
    if 'brent' not in str(session.get('commodity') or 'Brent').lower():
        raise ValueError('Direct saved BOP leg retrieval supports Brent APO put spreads only.')
    if session.get('structure_schema_version') == 2:
        periods, structures = validate_request(session['delivery_periods'], session['requested_structures'])
        by_period = {p.period_id: p for p in periods}
        return [dict(key=s.structure_id, label=f'{by_period[s.period_id].label} · {decimal_text(s.buy_put_strike)}/{decimal_text(s.sell_put_strike)}',
                     terms=s.economic_terms(by_period[s.period_id])) for s in structures]
    rows = []
    for pair in session_tenor_band_pairs(session):
        rows.append(dict(key=pair['tenor'] + '|' + pair['band'], label=pair['tenor'] + ' · ' + pair['band'],
                         terms=dict(product=PRODUCT, quote_unit=QUOTE_UNIT,
                             delivery_months=list(preset_months(pair['tenor'])), monthly_quantities_bbl=None,
                             quote_basis=None, settlement_convention=None,
                             width=decimal_text(abs(decimal_value(pair['band'], 'band'))))))
    return rows


def validate_config(config):
    if not isinstance(config, dict) or type(config.get('schema_version')) is not int or config['schema_version'] != 1:
        raise ValueError('BOP mapping configuration requires schema_version 1.')
    if config.get('verified') is not True or not str(config.get('verification_note') or '').strip():
        raise ValueError('Complete the live Excel comparison and verify BOP terms, units, signs and source time before enabling direct prices.')
    if config.get('premium_unit') != QUOTE_UNIT or not config.get('valuation_timezone'):
        raise ValueError('Verified BOP premiums must be USD/bbl and retain a source timezone.')
    fields = config.get('fields', {})
    for field in ('premium', 'strike', 'swap_ref', 'valuation_at'):
        if not re.fullmatch(r'[A-Za-z0-9_]+', str(fields.get(field) or '')):
            raise ValueError(f'Configure a live-verified Bloomberg {field} field.')
    if fields.get('valuation_date') and not re.fullmatch(r'[A-Za-z0-9_]+', fields['valuation_date']):
        raise ValueError('Invalid source valuation date field.')
    mappings = config.get('mappings')
    if not isinstance(mappings, list) or not mappings:
        raise ValueError('Configure at least one exact BOP leg mapping.')
    for mapping in mappings:
        if mapping.get('product') != PRODUCT or mapping.get('quote_unit') != QUOTE_UNIT:
            raise ValueError('BOP mappings require Brent APO put spreads in USD/bbl.')
        months = mapping.get('delivery_months')
        if not isinstance(months, list) or not months or months != sorted(set(months)):
            raise ValueError('BOP delivery months must be unique and chronological.')
        for month in months:
            date.fromisoformat(month + '-01')
        quantities = mapping.get('monthly_quantities_bbl')
        if quantities is not None:
            if not isinstance(quantities, list) or len(quantities) != len(months):
                raise ValueError('BOP quantities must cover every delivery month.')
            for quantity in quantities:
                decimal_value(quantity, 'monthly quantity', positive=True)
        upper = decimal_value(mapping.get('buy_put_strike'), 'bought strike', positive=True)
        lower = decimal_value(mapping.get('sell_put_strike'), 'sold strike', positive=True)
        if upper <= lower:
            raise ValueError('BOP bought strike must exceed sold strike.')
        for side in ('buy', 'sell'):
            if not re.fullmatch(r'BOP[A-Za-z0-9]+(?: Comdty)?', str(mapping.get(side + '_bop_id') or ''), re.I):
                raise ValueError('Supply valid saved BOP leg IDs.')
            if type(mapping.get(side + '_premium_multiplier')) is not int or mapping[side + '_premium_multiplier'] not in (-1, 1):
                raise ValueError('Each leg needs its verified premium sign (+1 or -1).')
        if mapping['buy_bop_id'].upper().removesuffix(' COMDTY') == mapping['sell_bop_id'].upper().removesuffix(' COMDTY'):
            raise ValueError('Bought and sold strikes cannot share one BOP ID.')


def _matches(terms, mapping):
    for field in ('product', 'quote_unit', 'delivery_months', 'quote_basis', 'settlement_convention'):
        if terms.get(field) != mapping.get(field):
            return False
    quantities = terms.get('monthly_quantities_bbl')
    if quantities is not None and [decimal_value(q, 'quantity') for q in quantities] != [
            decimal_value(q, 'quantity') for q in (mapping.get('monthly_quantities_bbl') or [])]:
        return False
    upper, lower = (decimal_value(mapping[f], f) for f in ('buy_put_strike', 'sell_put_strike'))
    if 'width' in terms:
        return exact_difference(upper, lower) == decimal_value(terms['width'], 'width')
    return all(decimal_value(terms[f], f) == decimal_value(mapping[f], f)
               for f in ('buy_put_strike', 'sell_put_strike'))


def prepare_bop_request(session, config, selected=None):
    rows = request_rows(session)
    errors = [config['configuration_error']] if isinstance(config, dict) and config.get('configuration_error') else []
    try:
        validate_config(config)
    except (ValueError, TypeError, AttributeError, KeyError) as exc:
        if not errors:
            errors.append(str(exc))
    for row in rows:
        matches = [] if errors else [m for m in config['mappings'] if _matches(row['terms'], m)]
        row['mapping'] = deepcopy(matches[0]) if len(matches) == 1 else None
        row['issue'] = '' if len(matches) == 1 else 'No exact mapping' if not matches else 'Multiple mappings; resolve the ambiguity'
    if selected is not None:
        keys = {row['key'] for row in rows}
        if (not isinstance(selected, list) or not 1 <= len(selected) <= MAX_BATCH
                or any(not isinstance(k, str) for k in selected)
                or len(set(selected)) != len(selected) or set(selected) - keys):
            raise BenchmarkRequestError('Select 1–100 distinct requested structures.', status=422)
        rows = [row for row in rows if row['key'] in selected]
    return dict(rows=rows, errors=errors, ready=bool(rows) and not errors and all(r['mapping'] for r in rows),
                source=SOURCE, structure_schema_version=session.get('structure_schema_version', 1))


def _security(identifier):
    return identifier.upper().removesuffix(' COMDTY') + ' Comdty'


def fetch_bop_benchmarks(session, config, client, selected=None):
    plan = prepare_bop_request(session, config, selected)
    if not plan['ready']:
        details = plan['errors'] or [r['label'] + ': ' + r['issue'] for r in plan['rows'] if r['issue']]
        raise BenchmarkRequestError('; '.join(details), status=422, code='BOP_MAPPING_NOT_READY')
    if len(plan['rows']) > MAX_BATCH:
        raise BenchmarkRequestError('Fetch at most 100 requested structures per batch.', status=422)
    fields = config['fields']
    securities = list(dict.fromkeys(_security(row['mapping'][side + '_bop_id'])
                                    for row in plan['rows'] for side in ('buy', 'sell')))
    response = client.reference_data(securities, list(dict.fromkeys(f for f in fields.values() if f)), overrides={})
    result = dict(source=SOURCE, structure_schema_version=plan['structure_schema_version'],
                  success=False, complete=False, benchmarks={}, errors=list(response.get('errors', [])),
                  warnings=list(response.get('warnings', [])), count=0)
    if not response.get('complete') or not response.get('response_received'):
        result['errors'].append('Bloomberg request did not complete. No prices were applied.')
    source_rows = {key.upper(): value for key, value in response.get('securities', {}).items()}
    for item in plan['rows']:
        mapping, captured, prices, stamps = item['mapping'], {}, {}, []
        try:
            for side in ('buy', 'sell'):
                security = _security(mapping[side + '_bop_id'])
                row = source_rows.get(security.upper())
                if not row or row.get('security_error') or row.get('field_errors'):
                    raise ValueError(f'{security}: missing security or field error: {row}')
                raw = row.get('fields', {})
                captured[side] = dict(security=security, raw_values=deepcopy(raw))
                strike = decimal_value(str(raw[fields['strike']]), 'source strike', positive=True)
                expected = decimal_value(mapping['buy_put_strike' if side == 'buy' else 'sell_put_strike'], 'mapped strike')
                if strike != expected:
                    raise ValueError(f'{security}: returned strike differs from the requested strike.')
                premium = decimal_value(str(raw[fields['premium']]), 'source premium')
                prices[side] = premium if mapping[side + '_premium_multiplier'] == 1 else premium.copy_negate()
                if prices[side] < 0:
                    raise ValueError(f'{security}: normalized leg premium is negative; verify its sign and units.')
                prices[side + '_swap'] = decimal_value(str(raw[fields['swap_ref']]), 'swap reference', positive=True)
                source_stamp = normalize_valuation_timestamp(raw[fields['valuation_at']], config['valuation_timezone'],
                                                             raw.get(fields.get('valuation_date')))
                stamps.append(valuation_timestamp(source_stamp, session['date'], session.get('rfq_t')))
            if stamps[0] != stamps[1]:
                raise ValueError('Bought and sold leg source valuation times differ; refresh both legs together.')
            if prices['buy_swap'] != prices['sell_swap']:
                raise ValueError('Bought and sold leg swap references differ; verify the saved BOP terms.')
            if prices['buy'] < prices['sell']:
                raise ValueError('Bought put premium is below sold put premium; verify the saved BOP terms.')
            upper = decimal_value(mapping['buy_put_strike'], 'upper strike')
            lower = decimal_value(mapping['sell_put_strike'], 'lower strike')
            if plan['structure_schema_version'] == 1 and abs(exact_difference(upper, prices['buy_swap'])) > decimal_value('0.001', 'tolerance'):
                raise ValueError('Standard ATM mode requires the bought strike to match this valuation’s swap reference.')
            values = QuoteValues(net_premium=exact_difference(prices['buy'], prices['sell']),
                                 buy_leg_premium=prices['buy'], sell_leg_premium=prices['sell'], swap_ref=prices['buy_swap'])
            provenance = dict(mapping=deepcopy(mapping), field_map=deepcopy(fields), raw_legs=captured,
                              mapping_verified=True, verification_note=config['verification_note'],
                              mapping_fingerprint=fingerprint(mapping, 'bop-mapping-v1'),
                              premium_unit=config['premium_unit'], valuation_timezone=config['valuation_timezone'],
                              retrieved_at=response.get('retrieved_at'), valuation_at=stamps[0],
                              request_id=response.get('request_id'), net_method='bought_put_minus_sold_put')
            benchmark = dict(source=SOURCE, validation_status='ready', valuation_at=stamps[0], provenance=provenance)
            if plan['structure_schema_version'] == 2:
                benchmark.update(structure_id=item['key'], **values.to_dict(), **values.price_summary())
            else:
                tenor, band = item['key'].split('|')
                benchmark.update(tenor=tenor, band=band, premium=decimal_text(values.net_premium),
                                 atm_strike=decimal_text(upper), lower_strike=decimal_text(lower),
                                 swap_ref=decimal_text(values.swap_ref), timestamp=stamps[0],
                                 bop_id=_security(mapping['buy_bop_id']))
            result['benchmarks'][item['key']] = benchmark
        except (ValueError, KeyError, TypeError) as exc:
            result['errors'].append(item['label'] + ': ' + str(exc))
    result['complete'] = not result['errors'] and len(result['benchmarks']) == len(plan['rows'])
    result['success'] = result['complete']
    result['count'] = len(result['benchmarks'])
    if not result['complete']:
        # A batch enters review together, so a successful row cannot hide an
        # entitlement error or be mistaken for a complete selected request.
        result['benchmarks'] = {}
        result['count'] = 0
    return result
