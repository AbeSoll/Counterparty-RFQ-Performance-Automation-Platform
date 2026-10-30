"""Map saved BOP legs to requested economics and return unsaved valuations."""
from __future__ import annotations

from copy import deepcopy
from datetime import date
from fractions import Fraction
import re

from rfq_platform.application.benchmark_workflow import BenchmarkRequestError
from rfq_platform.application.flexible_benchmarks import valuation_timestamp
from rfq_platform.domain.structures import (
    PRODUCT, QUOTE_UNIT, QuoteValues, decimal_value, decimal_text,
    exact_difference, fingerprint, preset_months, validate_request,
)
from rfq_platform.domain.time import normalize_valuation_timestamp
from rfq_platform.domain.rules import session_tenor_band_pairs
from rfq_platform.domain.monthly_strip import (
    MONTHLY_STRIP, MONTHLY_SETTLEMENT, aggregate_monthly_strip, _project_average,
)

SOURCE = 'BOP_API'
MAX_BATCH = 100
MAX_SECURITIES = 2400  # bounded transport, not an RFQ schedule/business limit


def bop_failure_message(errors):
    """Short operator guidance; detailed source errors remain diagnostic evidence."""
    detail = ' '.join(str(error) for error in errors).lower()
    if any(term in detail for term in ('sessionstarted', 'sessionstartupfailure', 'session could not start',
                                       'sessionterminated', 'sessionconnectiondown')):
        message = 'Could not connect to Bloomberg. Sign in to Terminal, then try again.'
    elif any(term in detail for term in ('serviceopened', 'serviceopenfailure')):
        message = 'Bloomberg data is unavailable. Check Terminal access, then try again.'
    elif 'timed out' in detail or 'timeout' in detail:
        message = 'Bloomberg took too long to respond. Try a smaller scope or fetch again.'
    elif any(term in detail for term in ('not_entitled', 'not entitled', 'not authorized', 'not_authorized')):
        message = 'Bloomberg denied access to some values. Check Terminal data access.'
    elif any(term in detail for term in ('unknown security', 'invalid security', 'bad_sec')):
        message = 'Some saved options are unavailable. Check the BOP mappings, then refresh setup.'
    elif any(term in detail for term in ('field error', 'fieldexception', 'invalid field', 'bad_fld')):
        message = 'Some Bloomberg fields are unavailable. Check the field setup, then try again.'
    elif 'valuation time' in detail or 'valuation date' in detail:
        message = 'Bloomberg valuation times do not match this request. Recalculate the options, then fetch again.'
    else:
        message = 'Some benchmark values could not be verified. Refresh Bloomberg, then fetch again.'
    return message + ' No values were applied.'


def _leg_mappings(mapping):
    return mapping['monthly_legs'] if mapping.get('valuation_method') in ('monthly_strip', 'monthly_reference_average') else [mapping]


def request_rows(session):
    if 'brent' not in str(session.get('commodity') or 'Brent').lower():
        raise ValueError('Direct saved BOP leg retrieval supports Brent APO put spreads only.')
    if session.get('structure_schema_version') == 2:
        periods, structures = validate_request(session['delivery_periods'], session['requested_structures'])
        by_period = {p.period_id: p for p in periods}
        return [dict(key=s.structure_id, label=f'{by_period[s.period_id].label} · {s.strike_label}',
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
    if config.get('verified') is not True:
        raise ValueError('Complete the live Excel comparison and verify BOP terms, units, signs and source time before enabling direct prices.')
    if config.get('premium_unit') != QUOTE_UNIT or not config.get('valuation_timezone'):
        raise ValueError('Verified BOP premiums must be USD/bbl and retain a source timezone.')
    quantity_basis = config.get('quantity_basis', 'trade_quantity')
    if quantity_basis not in ('trade_quantity', 'unit_price'):
        raise ValueError('BOP quantity_basis must be trade_quantity or unit_price.')
    fields = config.get('fields', {})
    for field in ('premium', 'strike', 'swap_ref', 'valuation_at'):
        if not re.fullmatch(r'[A-Za-z0-9_]+', str(fields.get(field) or '')):
            raise ValueError(f'Configure a live-verified Bloomberg {field} field.')
    if fields.get('valuation_date') and not re.fullmatch(r'[A-Za-z0-9_]+', fields['valuation_date']):
        raise ValueError('Invalid source valuation date field.')
    if fields.get('volatility'):
        if not re.fullmatch(r'[A-Za-z0-9_]+', str(fields['volatility'])) or config.get('volatility_unit') != 'percent':
            raise ValueError('Configure a verified volatility field in percent (not a decimal fraction).')
    if fields['valuation_at'].upper() == 'OPT_TRADE_TIME' and not fields.get('valuation_date'):
        raise ValueError('OPT_TRADE_TIME is HHMM and requires an explicit source valuation date field.')
    mappings = config.get('mappings')
    if not isinstance(mappings, list) or not mappings:
        raise ValueError('Configure at least one exact BOP leg mapping.')
    security_terms = {}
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
        method = mapping.get('valuation_method', 'direct')
        if method not in ('direct', 'monthly_strip'):
            raise ValueError('BOP valuation_method must be direct or monthly_strip.')
        if quantity_basis == 'unit_price' and (method != 'direct' or len(months) != 1):
            raise ValueError('Unit-price BOP setup requires individual monthly leg mappings. Keep saved period contracts in a trade-quantity setup.')
        if method == 'monthly_strip':
            if (mapping.get('quote_basis') != MONTHLY_STRIP or mapping.get('settlement_convention') != MONTHLY_SETTLEMENT
                    or mapping.get('monthly_settlement_verified') is not True):
                raise ValueError('Monthly aggregation needs a verified independently settled MONTHLY_STRIP basis.')
            if quantities is None:
                raise ValueError('Monthly strip mappings require explicit quantities for every month.')
            legs = mapping.get('monthly_legs')
            if (not isinstance(legs, list) or any(not isinstance(leg, dict) for leg in legs)
                    or [leg.get('month') for leg in legs] != months):
                raise ValueError('Monthly BOP legs must cover every requested month exactly once, in order.')
            if any(mapping.get(f) is not None for f in ('buy_bop_id', 'sell_bop_id', 'buy_premium_multiplier', 'sell_premium_multiplier')):
                raise ValueError('Do not mix direct BOP IDs with monthly strip legs.')
        elif 'monthly_legs' in mapping:
            raise ValueError('Monthly legs require the explicit monthly_strip valuation method.')
        for index, leg in enumerate(_leg_mappings(mapping)):
            for side, strike in (('buy', upper), ('sell', lower)):
                if not re.fullmatch(r'BOP[A-Za-z0-9]+(?: Comdty)?', str(leg.get(side + '_bop_id') or ''), re.I):
                    raise ValueError('Supply valid saved BOP leg IDs.')
                sign = leg.get(side + '_premium_multiplier')
                if type(sign) is not int or sign not in (-1, 1):
                    raise ValueError('Each leg needs its verified premium sign (+1 or -1).')
                security = _security(leg[side + '_bop_id'])
                basis, settlement = mapping.get('quote_basis'), mapping.get('settlement_convention')
                if (method == 'direct' and len(months) == 1 and mapping.get('monthly_settlement_verified') is True
                        and basis in (None, MONTHLY_STRIP) and settlement in (None, MONTHLY_SETTLEMENT)):
                    basis, settlement = MONTHLY_STRIP, MONTHLY_SETTLEMENT
                terms = (tuple(months) if method == 'direct' else (leg['month'],), strike, sign,
                         None if quantity_basis == 'unit_price' else
                         tuple(decimal_value(q, 'quantity') for q in quantities) if quantities is not None and method == 'direct'
                         else (decimal_value(quantities[index], 'quantity'),) if quantities is not None else None,
                         basis, settlement)
                if security in security_terms and security_terms[security] != terms:
                    raise ValueError(f'{security}: one BOP ID cannot represent different months, strikes, quantities or conventions.')
                security_terms[security] = terms
            if _security(leg['buy_bop_id']) == _security(leg['sell_bop_id']):
                raise ValueError('Bought and sold strikes cannot share one BOP ID.')


def _matches(terms, mapping, *, unit_price=False):
    standard_monthly = 'width' in terms and mapping.get('valuation_method') == 'monthly_strip'
    if standard_monthly and mapping.get('standard_atm_verified') is not True:
        return False
    fields = ('product', 'quote_unit', 'delivery_months')
    if not standard_monthly:
        fields += ('quote_basis', 'settlement_convention')
    for field in fields:
        if terms.get(field) != mapping.get(field):
            return False
    quantities = terms.get('monthly_quantities_bbl')
    if not unit_price and quantities is not None and [decimal_value(q, 'quantity') for q in quantities] != [
            decimal_value(q, 'quantity') for q in (mapping.get('monthly_quantities_bbl') or [])]:
        return False
    upper, lower = (decimal_value(mapping[f], f) for f in ('buy_put_strike', 'sell_put_strike'))
    if 'width' in terms:
        return exact_difference(upper, lower) == decimal_value(terms['width'], 'width')
    return all(decimal_value(terms[f], f) == decimal_value(mapping[f], f)
               for f in ('buy_put_strike', 'sell_put_strike'))


def _monthly_mapping_candidates(terms, mappings, *, reference_average=False, unit_price=False):
    """Build a period only from a complete, unique set of verified monthly IDs.

    Explicit period mappings retain priority. No year rollover, missing-month
    substitution, strike averaging, or whole-period payoff conversion.
    """
    if terms.get('product') != PRODUCT or terms.get('quote_unit') != QUOTE_UNIT:
        return []
    standard = 'width' in terms
    if unit_price and not standard and not reference_average:
        return []  # Flexible unit-price benchmarks use equal-month comparisons.
    if reference_average and (standard or len(terms['delivery_months']) < 2
                              or terms.get('quote_basis') not in ((None, MONTHLY_STRIP) if unit_price else (None,))
                              or terms.get('settlement_convention') not in ((None, MONTHLY_SETTLEMENT) if unit_price else (None,))):
        return []
    if not standard and not reference_average and (terms.get('quote_basis') != MONTHLY_STRIP
                         or terms.get('settlement_convention') != MONTHLY_SETTLEMENT):
        return []
    months, groups = terms['delivery_months'], {}
    quantities = terms.get('monthly_quantities_bbl')
    for mapping in mappings:
        if (mapping.get('valuation_method', 'direct') != 'direct'
                or len(mapping['delivery_months']) != 1
                or not reference_average and mapping.get('monthly_settlement_verified') is not True
                or mapping.get('quote_basis') not in (None, MONTHLY_STRIP)
                or mapping.get('settlement_convention') not in (None, MONTHLY_SETTLEMENT)
                or not unit_price and not mapping.get('monthly_quantities_bbl')
                or standard and mapping.get('standard_atm_verified') is not True):
            continue
        month = mapping['delivery_months'][0]
        if month not in months:
            continue
        upper, lower = (decimal_value(mapping[f], f) for f in ('buy_put_strike', 'sell_put_strike'))
        if standard:
            if exact_difference(upper, lower) != decimal_value(terms['width'], 'width'):
                continue
        elif (upper != decimal_value(terms['buy_put_strike'], 'strike')
              or lower != decimal_value(terms['sell_put_strike'], 'strike')):
            continue
        if not unit_price and quantities and decimal_value(mapping['monthly_quantities_bbl'][0], 'quantity') != decimal_value(quantities[months.index(month)], 'quantity'):
            continue
        groups.setdefault((upper, lower), {}).setdefault(month, []).append(mapping)
    candidates = []
    for (upper, lower), by_month in groups.items():
        if any(len(by_month.get(month, [])) != 1 for month in months):
            continue
        selected = [by_month[month][0] for month in months]
        # Unit-price BOPs carry no RFQ notional; each month has one weight.
        sizes = ['1'] * len(months) if unit_price else [m['monthly_quantities_bbl'][0] for m in selected]
        if not sizes:
            continue
        if (standard or reference_average) and len({decimal_value(q, 'quantity') for q in sizes}) != 1:
            continue  # Standard requests do not carry a variable monthly schedule.
        candidate = dict(product=PRODUCT, quote_unit=QUOTE_UNIT, delivery_months=list(months),
            monthly_quantities_bbl=sizes, quote_basis=MONTHLY_STRIP, settlement_convention=MONTHLY_SETTLEMENT,
            buy_put_strike=decimal_text(upper), sell_put_strike=decimal_text(lower),
            valuation_method='monthly_strip', monthly_settlement_verified=True,
            standard_atm_verified=standard, derived_from_monthly_mappings=True,
            monthly_legs=[dict(month=month, **{f:m[f] for f in (
                'buy_bop_id', 'sell_bop_id', 'buy_premium_multiplier', 'sell_premium_multiplier')})
                for month, m in zip(months, selected)])
        if reference_average:
            # A desk comparison average does not assert a period-option payoff
            # or certify settlement terms. Preserve that distinction in evidence.
            candidate.update(valuation_method='monthly_reference_average',
                             quote_basis=None, settlement_convention=None)
            candidate.pop('monthly_settlement_verified')
            candidate.pop('standard_atm_verified')
            if unit_price:
                candidate['monthly_averaging_weights'] = candidate.pop('monthly_quantities_bbl')
        if unit_price:
            candidate['quantity_basis'] = 'unit_price'
        candidates.append(candidate)
    return candidates


def _unmapped_monthly_issue(terms, mappings, *, unit_price=False):
    """Explain failed monthly assembly without changing matching or verification."""
    months = terms['delivery_months']
    if len(months) < 2 or terms.get('product') != PRODUCT:
        return 'No exact mapping'
    problems = []
    reference = 'width' not in terms and not terms.get('quote_basis') and not terms.get('settlement_convention')
    if not reference and 'width' not in terms and (terms.get('quote_basis') != MONTHLY_STRIP
                                 or terms.get('settlement_convention') != MONTHLY_SETTLEMENT):
        problems.append('confirm MONTHLY_STRIP / INDEPENDENT_MONTHLY RFQ terms')
    monthly = []
    for mapping in mappings:
        if (mapping.get('valuation_method', 'direct') != 'direct'
                or len(mapping['delivery_months']) != 1 or mapping['delivery_months'][0] not in months):
            continue
        upper, lower = (decimal_value(mapping[f], f) for f in ('buy_put_strike', 'sell_put_strike'))
        if 'width' in terms:
            matches = exact_difference(upper, lower) == decimal_value(terms['width'], 'width')
        else:
            matches = all(decimal_value(terms[f], f) == decimal_value(mapping[f], f)
                          for f in ('buy_put_strike', 'sell_put_strike'))
        if matches:
            monthly.append(mapping)
    covered = {m['delivery_months'][0] for m in monthly}
    missing = [month for month in months if month not in covered]
    if missing:
        problems.append('missing monthly mappings: ' + ', '.join(missing))
    if not reference and any(m.get('monthly_settlement_verified') is not True for m in monthly):
        problems.append('monthly settlement is not verified in the BOP setup')
    if 'width' in terms and any(m.get('standard_atm_verified') is not True for m in monthly):
        problems.append('common strikes for standard ATM averaging are not verified')
    quantities = terms.get('monthly_quantities_bbl')
    if not reference and 'width' not in terms and not quantities:
        problems.append('RFQ monthly quantities are required')
    if not unit_price and any(not m.get('monthly_quantities_bbl') for m in monthly):
        problems.append('BOP monthly quantities are required')
    if not unit_price and reference and len({decimal_value(m['monthly_quantities_bbl'][0], 'quantity')
                          for m in monthly if m.get('monthly_quantities_bbl')}) > 1:
        problems.append('monthly quantities must match for an equal-month comparison average')
    if len(covered) < len(monthly):
        problems.append('more than one mapping exists for the same month and strikes')
    if not unit_price and quantities and any(m.get('monthly_quantities_bbl') and
            decimal_value(m['monthly_quantities_bbl'][0], 'quantity') !=
            decimal_value(quantities[months.index(m['delivery_months'][0])], 'quantity') for m in monthly):
        problems.append('BOP monthly quantities differ from this RFQ')
    return 'No exact mapping. Monthly averaging unavailable: ' + '; '.join(problems) if problems else 'No exact mapping'


def prepare_bop_request(session, config, selected=None):
    rows = request_rows(session)
    errors = [config['configuration_error']] if isinstance(config, dict) and config.get('configuration_error') else []
    try:
        validate_config(config)
    except (ValueError, TypeError, AttributeError, KeyError) as exc:
        if not errors:
            errors.append(str(exc))
    unit_price = not errors and config.get('quantity_basis') == 'unit_price'
    for row in rows:
        matches = [] if errors else [m for m in config['mappings'] if _matches(row['terms'], m, unit_price=unit_price)]
        if not errors and not matches:
            matches = _monthly_mapping_candidates(row['terms'], config['mappings'], unit_price=unit_price)
        if not errors and not matches:
            matches = _monthly_mapping_candidates(row['terms'], config['mappings'], reference_average=True, unit_price=unit_price)
        row['mapping'] = deepcopy(matches[0]) if len(matches) == 1 else None
        row['issue'] = '' if len(matches) == 1 else 'No exact mapping' if not matches else 'Multiple mappings; resolve the ambiguity'
        if row['mapping'] and row['mapping'].get('valuation_method') == 'monthly_strip':
            if session.get('structure_schema_version') != 2:
                sizes = row['mapping']['monthly_quantities_bbl']
                if row['mapping'].get('standard_atm_verified') is not True or len({decimal_value(q, 'quantity') for q in sizes}) != 1:
                    row['mapping'] = None
                    row['issue'] = 'Standard ATM monthly averaging needs verified common strikes and equal monthly quantities.'
            elif not row['terms'].get('monthly_quantities_bbl'):
                row['mapping'] = None
                row['issue'] = 'Monthly strips need explicit-strike RFQ terms and a requested monthly quantity schedule.'
        if not errors and not row['mapping'] and not matches:
            row['issue'] = _unmapped_monthly_issue(row['terms'], config['mappings'], unit_price=unit_price)
    if selected is not None:
        keys = {row['key'] for row in rows}
        if (not isinstance(selected, list) or not 1 <= len(selected) <= MAX_BATCH
                or any(not isinstance(k, str) for k in selected)
                or len(set(selected)) != len(selected) or set(selected) - keys):
            raise BenchmarkRequestError('Select 1–100 distinct requested structures.', status=422)
        rows = [row for row in rows if row['key'] in selected]
    return dict(rows=rows, errors=errors, ready=bool(rows) and not errors and all(r['mapping'] for r in rows),
                volatility_mapped=not errors and bool(config.get('fields', {}).get('volatility')),
                source=SOURCE, structure_schema_version=session.get('structure_schema_version', 1))


def _security(identifier):
    return identifier.upper().removesuffix(' COMDTY') + ' Comdty'


def _read_legs(session, config, mapping, leg, source_rows):
    fields, captured, prices, stamps = config['fields'], {}, {}, []
    for side in ('buy', 'sell'):
        security = _security(leg[side + '_bop_id'])
        row = source_rows.get(security.upper())
        if not row or row.get('security_error') or row.get('field_errors'):
            raise ValueError(f'{security}: missing security or field error; check Bloomberg entitlements and field mapping.')
        raw = row.get('fields', {})
        captured[side] = dict(security=security, raw_values=deepcopy(raw))
        if fields.get('volatility'):
            captured[side]['volatility_pct'] = decimal_text(decimal_value(
                str(raw.get(fields['volatility'])), 'source volatility', positive=True))
        strike = decimal_value(str(raw[fields['strike']]), 'source strike', positive=True)
        expected = decimal_value(mapping['buy_put_strike' if side == 'buy' else 'sell_put_strike'], 'mapped strike')
        if strike != expected:
            raise ValueError(f'{security}: returned strike differs from the requested strike.')
        premium = decimal_value(str(raw[fields['premium']]), 'source premium')
        prices[side] = premium if leg[side + '_premium_multiplier'] == 1 else premium.copy_negate()
        if prices[side] < 0:
            raise ValueError(f'{security}: normalized leg premium is negative; verify its sign and units.')
        prices[side + '_swap'] = decimal_value(str(raw[fields['swap_ref']]), 'swap reference', positive=True)
        saved_option_time = fields['valuation_at'].upper() == 'OPT_TRADE_TIME'
        source_stamp = normalize_valuation_timestamp(raw[fields['valuation_at']], config['valuation_timezone'],
                                                     raw.get(fields.get('valuation_date')),
                                                     clock_format='HHMM' if saved_option_time else None)
        if saved_option_time:
            captured[side]['valuation_time_precision'] = 'minute'
        stamps.append(valuation_timestamp(source_stamp, session['date'], session.get('rfq_t')))
    if stamps[0] != stamps[1]:
        raise ValueError('Bought and sold leg source valuation times differ; refresh both legs together.')
    if prices['buy_swap'] != prices['sell_swap']:
        raise ValueError('Bought and sold leg swap references differ; verify the saved BOP terms.')
    if prices['buy'] < prices['sell']:
        raise ValueError('Bought put premium is below sold put premium; verify the saved BOP terms.')
    return QuoteValues(net_premium=exact_difference(prices['buy'], prices['sell']),
                       buy_leg_premium=prices['buy'], sell_leg_premium=prices['sell'], swap_ref=prices['buy_swap']), stamps[0], captured


def fetch_bop_benchmarks(session, config, client, selected=None):
    plan = prepare_bop_request(session, config, selected)
    if not plan['ready']:
        details = plan['errors'] or [r['label'] + ': ' + r['issue'] for r in plan['rows'] if r['issue']]
        raise BenchmarkRequestError('; '.join(details), status=422, code='BOP_MAPPING_NOT_READY')
    if len(plan['rows']) > MAX_BATCH:
        raise BenchmarkRequestError('Fetch at most 100 requested structures per batch.', status=422)
    fields = config['fields']
    securities = list(dict.fromkeys(_security(leg[side + '_bop_id'])
                                    for row in plan['rows'] for leg in _leg_mappings(row['mapping']) for side in ('buy', 'sell')))
    if len(securities) > MAX_SECURITIES:
        raise BenchmarkRequestError('This batch exceeds 2,400 BOP legs; fetch a smaller explicit scope.', status=422)
    response = client.reference_data(securities, list(dict.fromkeys(f for f in fields.values() if f)), overrides={})
    result = dict(source=SOURCE, structure_schema_version=plan['structure_schema_version'],
                  success=False, complete=False, benchmarks={}, errors=list(response.get('errors', [])),
                  warnings=list(response.get('warnings', [])), count=0)
    if not response.get('complete') or not response.get('response_received'):
        result['errors'].append('Bloomberg request did not complete. No prices were applied.')
        # A transport failure does not establish missing or invalid BOP IDs.
        # Keep the request-level errors and never stage a partial batch.
        return result
    source_rows = {key.upper(): value for key, value in response.get('securities', {}).items()}
    for item in plan['rows']:
        mapping = item['mapping']
        try:
            upper = decimal_value(mapping['buy_put_strike'], 'upper strike')
            lower = decimal_value(mapping['sell_put_strike'], 'lower strike')
            method = mapping.get('valuation_method', 'direct')
            monthly = []
            aggregation = None
            if method in ('monthly_strip', 'monthly_reference_average'):
                quantities = (mapping.get('monthly_averaging_weights', mapping.get('monthly_quantities_bbl')) if method == 'monthly_reference_average' else
                              item['terms'].get('monthly_quantities_bbl')
                              if plan['structure_schema_version'] == 2 else mapping['monthly_quantities_bbl'])
                for leg, quantity in zip(mapping['monthly_legs'], quantities):
                    try:
                        values, stamp, captured = _read_legs(session, config, mapping, leg, source_rows)
                    except (ValueError, KeyError, TypeError) as exc:
                        raise ValueError(f"{leg['month']}: {exc}") from exc
                    monthly.append(dict(month=leg['month'], quantity_bbl=decimal_text(decimal_value(quantity, 'quantity')),
                                        **values.to_dict(), valuation_at=stamp, raw_legs=captured,
                                        upper_avg_vol=captured['buy'].get('volatility_pct'),
                                        lower_avg_vol=captured['sell'].get('volatility_pct')))
                if len({r['valuation_at'] for r in monthly}) != 1:
                    raise ValueError('Monthly source valuation times differ; refresh all required months together.')
                period = dict(period_id='strip', label='Requested strip', delivery_months=item['terms']['delivery_months'],
                              monthly_quantities_bbl=quantities)
                values, aggregation = aggregate_monthly_strip(period, monthly)
                if method == 'monthly_reference_average':
                    aggregation.update(method='equal_monthly_reference_average',
                                       formula='sum(monthly_value) / number_of_months',
                                       purpose='comparison_benchmark; not a directly valued period option')
                    if config.get('quantity_basis') == 'unit_price':
                        # Dimensionless averaging weights must not be reported
                        # as traded barrels or dollar premium totals.
                        aggregation.pop('total_quantity_bbl')
                        aggregation.pop('weighted_totals_usd')
                        requested_sizes = item['terms'].get('monthly_quantities_bbl')
                        for index, month in enumerate(monthly):
                            month['averaging_weight'] = month.pop('quantity_bbl')
                            month['quantity_bbl'] = requested_sizes[index] if requested_sizes else None
                stamp, captured = monthly[0]['valuation_at'], None
            else:
                values, stamp, captured = _read_legs(session, config, mapping, mapping, source_rows)
            if plan['structure_schema_version'] == 1 and abs(exact_difference(upper, values.swap_ref)) > decimal_value('0.001', 'tolerance'):
                raise ValueError('Standard ATM mode requires the bought strike to match this valuation’s swap reference.')
            provenance = dict(mapping=deepcopy(mapping), field_map=deepcopy(fields), raw_legs=captured,
                              mapping_verified=True,
                              mapping_fingerprint=fingerprint(mapping, 'bop-mapping-v1'),
                              premium_unit=config['premium_unit'], valuation_timezone=config['valuation_timezone'],
                              retrieved_at=response.get('retrieved_at'), valuation_at=stamp,
                              request_id=response.get('request_id'), net_method='bought_put_minus_sold_put',
                              valuation_method=method, requested_label=item['label'])
            provenance.update(quantity_basis=config.get('quantity_basis', 'trade_quantity'),
                              requested_terms=deepcopy(item['terms']))
            if config.get('verification_note'):
                provenance['verification_note'] = config['verification_note']
            if fields['valuation_at'].upper() == 'OPT_TRADE_TIME':
                provenance['valuation_time_precision'] = 'minute'
            if aggregation:
                provenance.update(monthly_values=monthly, aggregation=aggregation)
            # User-requested comparison means; retain individual monthly vols
            # and exact fractions rather than implying a priced strip volatility.
            average_vols = {}
            if monthly and fields.get('volatility'):
                fractions = {}
                for field in ('upper_avg_vol', 'lower_avg_vol'):
                    ratio = sum((Fraction(row[field]) for row in monthly), Fraction(0)) / len(monthly)
                    value, _ = _project_average(ratio, field)
                    average_vols[field] = decimal_text(value)
                    fractions[field] = dict(numerator=str(ratio.numerator), denominator=str(ratio.denominator))
                provenance['volatility_aggregation'] = dict(method='equal_monthly_reference_average',
                    formula='sum(monthly_volatility_pct) / number_of_months', exact_fractions=fractions)
            benchmark = dict(source=SOURCE, validation_status='ready', valuation_at=stamp, provenance=provenance,
                             upper_avg_vol=captured['buy'].get('volatility_pct') if captured else average_vols.get('upper_avg_vol'),
                             lower_avg_vol=captured['sell'].get('volatility_pct') if captured else average_vols.get('lower_avg_vol'))
            if plan['structure_schema_version'] == 2:
                benchmark.update(structure_id=item['key'], **values.to_dict(), **values.price_summary())
            else:
                tenor, band = item['key'].split('|')
                benchmark.update(tenor=tenor, band=band, premium=decimal_text(values.net_premium),
                                 atm_strike=decimal_text(upper), lower_strike=decimal_text(lower),
                                 swap_ref=decimal_text(values.swap_ref), timestamp=stamp,
                                 bop_id=_security(mapping['buy_bop_id']) if method == 'direct' else '')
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
