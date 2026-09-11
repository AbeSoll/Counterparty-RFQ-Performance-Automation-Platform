"""Read-only, comparable indicative pricing metrics for the treasury dashboard."""
from decimal import Decimal
from statistics import median
from analytics_engine import _decimal, _float, _find_quote, _canonical_approved, response_seconds
from rfq_platform.domain.rules import CANONICAL_CPS, CALCULATION_VERSION, session_tenor_band_pairs


# This tolerance is deliberately much smaller than any executable strike tick.
# It only absorbs imported decimal representation noise; it must never turn a
# materially different CP strike into a Bloomberg-matched quote.
STRIKE_MATCH_EPSILON = Decimal('0.000000001')


def _positive_decimal(value):
    number = _decimal(value)
    return number if number is not None and number > 0 else None


def _same_strike(left, right):
    left_number = _positive_decimal(left)
    right_number = _positive_decimal(right)
    return (left_number is not None and right_number is not None
            and abs(left_number - right_number) <= STRIKE_MATCH_EPSILON)


def _method(mode, weighting, scope_text, eligibility='direct_positive_matching_strikes'):
    return {
        'mode': mode,
        'weighting': weighting,
        'scope': scope_text,
        'eligibility': eligibility,
        'calculation_version': CALCULATION_VERSION,
    }


def _quality(rows):
    matched = sum(1 for row in rows if row.get('comparable'))
    direct = sum(1 for row in rows if row.get('source') == 'Quoted')
    calculated = sum(1 for row in rows if row.get('source') == 'Calculated')
    declined = sum(1 for row in rows if row.get('source') == 'Declined')
    uninvited = sum(1 for row in rows if row.get('source') == 'Uninvited')
    no_response = sum(1 for row in rows if row.get('source') == 'Unavailable')
    unmatched = sum(1 for row in rows if row.get('source') == 'Quoted' and not row.get('comparable'))
    priced_direct = sum(1 for row in rows if row.get('source') == 'Quoted' and _positive_decimal(row.get('premium')) is not None)

    panel_total = len(rows)
    panel_invited = max(0, panel_total - uninvited)
    panel_participating = direct + declined  # Actively engaged (quoted or formal decline)
    response_rate = round(panel_participating / panel_invited, 3) if panel_invited > 0 else None

    return {
        'rows': panel_total,
        'matched_direct_quotes': matched,
        'direct_quotes': direct,
        'priced_direct_quotes': priced_direct,
        'calculated_quotes': calculated,
        'unmatched_direct_quotes': unmatched,
        'explicit_declines': declined,
        'uninvited_counterparties': uninvited,
        'no_approved_response': no_response,
        'panel_invited': panel_invited,
        'panel_participating': panel_participating,
        'official_response_rate': response_rate,
        'excluded_from_comparison': panel_total - matched,
    }


def _is_quarterly(tenor):
    text = str(tenor or '').strip().lower()
    return text.startswith('q') or text.startswith('1q') or text.startswith('2q') or text.startswith('3q') or text.startswith('4q')


def comparison(payload, tenor, band):
    session = payload.get('session', {})
    approved = _canonical_approved(payload.get('approved_cps', {}))
    dispositions = session.get('cp_dispositions', {})
    requested = any(p['tenor'] == tenor and p['band'] == band for p in session_tenor_band_pairs(session))
    benchmark = session.get('bbg_benchmarks', {}).get(f'{tenor}|{band}', {}) if requested else {}
    bp = _positive_decimal(benchmark.get('premium'))
    rows = []
    for cp in sorted(set(CANONICAL_CPS) | set(approved)):
        obj = approved.get(cp, {})
        disp = dispositions.get(cp)
        q = _find_quote(obj, tenor, band, True) if requested else None
        direct = q is not None and not q.get('is_synthetic')
        premium = _positive_decimal(q.get('premium')) if q else None
        same = bool(direct and premium is not None and bp is not None
                    and _same_strike(q.get('atm_strike'), benchmark.get('atm_strike'))
                    and _same_strike(q.get('lower_strike'), benchmark.get('lower_strike')))
        delta = premium - bp if same else None

        if q:
            source = 'Calculated' if not direct else 'Quoted'
            if same:
                status, comparison_reason = 'Matched strikes', 'matched'
            elif not direct:
                status, comparison_reason = 'Calculated; excluded', 'calculated'
            elif premium is None:
                status, comparison_reason = 'Missing or non-positive premium', 'invalid_premium'
            elif bp is None:
                status, comparison_reason = 'Benchmark premium unavailable', 'missing_benchmark'
            elif not _same_strike(q.get('atm_strike'), benchmark.get('atm_strike')) or not _same_strike(q.get('lower_strike'), benchmark.get('lower_strike')):
                status, comparison_reason = 'Different strikes; comparison excluded', 'strike_mismatch'
            else:
                status, comparison_reason = 'Not eligible for comparison', 'ineligible'
        else:
            if disp == 'declined':
                source = 'Declined'
                status, comparison_reason = 'Explicit decline (passed)', 'declined'
            elif disp == 'uninvited':
                source = 'Uninvited'
                status, comparison_reason = 'Not invited / excluded', 'uninvited'
            elif disp == 'no_response':
                source = 'Unavailable'
                status, comparison_reason = 'No response', 'no_response'
            else:
                source = 'Unavailable'
                status, comparison_reason = 'No approved response', 'no_response'

        rows.append(dict(cp=cp, premium=q.get('premium') if q else None,
            upper=q.get('atm_strike') if q else None, lower=q.get('lower_strike') if q else None,
            swap=q.get('swap_ref') if q else None, delta=_float(delta), raw_delta=str(delta) if delta is not None else None,
            comparable=bool(same), source=source, status=status, comparison_reason=comparison_reason, disposition=disp,
            seconds=response_seconds(session.get('rfq_t'),obj.get('rfq_a'),session.get('date')) if direct else None,
            arrival=obj.get('rfq_a')))

    comparable_rows = [r for r in rows if r['comparable'] and r['premium'] is not None]
    quoted_rows = [r for r in rows if r.get('source') == 'Quoted' and r['premium'] is not None]
    candidate_rows = comparable_rows if comparable_rows else quoted_rows
    if candidate_rows:
        best_prem_dec = min(_decimal(r['premium']) for r in candidate_rows)
        best_premium = _float(best_prem_dec)
        best_cps = [r['cp'] for r in candidate_rows if abs(_decimal(r['premium']) - best_prem_dec) <= Decimal('0.0001')]
    else:
        best_prem_dec = None
        best_premium = None
        best_cps = []

    for r in rows:
        if (r['comparable'] or r.get('source') == 'Quoted') and r['premium'] is not None and best_prem_dec is not None:
            d_best = _decimal(r['premium']) - best_prem_dec
            r['delta_best'] = _float(d_best)
            r['raw_delta_best'] = str(d_best)
            r['is_best'] = r['cp'] in best_cps
        else:
            r['delta_best'] = None
            r['raw_delta_best'] = None
            r['is_best'] = False
        r['delta_bbg'] = r['delta']
        r['raw_delta_bbg'] = r['raw_delta']

    rows.sort(key=lambda r: (not r['comparable'], float(r['premium']) if r['premium'] is not None else float('inf'),r['cp']))
    return dict(
        rows=rows,
        benchmark=benchmark,
        best_premium=best_premium,
        best_cps=best_cps,
        requested=requested,
        session_id=session.get('session_id'),
        date=session.get('date'),
        rfq_t=session.get('rfq_t'),
        scope={'mode': 'current_rfq', 'structure': f'{tenor}|{band}', 'tenor': tenor, 'band': band},
        method=_method('current_rfq', 'not_applicable', 'one tenor and one protection width'),
        quality=_quality(rows),
    )


def history(sessions, tenor, band):
    observations = []
    applicable = 0
    for sid, payload in sorted(sessions.items()):
        result = comparison(payload, tenor, band)
        if not result['requested']:
            continue
        applicable += 1
        for row in result['rows']:
            observations.append(dict(row, session_id=sid, date=result['date']))
    rows = []
    for cp in sorted(set(r['cp'] for r in observations)):
        group = [r for r in observations if r['cp'] == cp]
        matched = [r for r in group if r['comparable']]
        quoted_premiums = [_positive_decimal(r.get('premium')) for r in group if r.get('source') == 'Quoted']
        quoted_premiums = [value for value in quoted_premiums if value is not None]
        times = sorted(r['seconds'] for r in group if r['seconds'] is not None)
        deltas = [_decimal(r['raw_delta']) for r in matched]
        deltas_best = [_decimal(r['raw_delta_best']) for r in group if r.get('raw_delta_best') is not None]
        mean_delta = _float(sum(deltas)/Decimal(len(deltas))) if deltas else None
        mean_delta_best = _float(sum(deltas_best)/Decimal(len(deltas_best))) if deltas_best else None
        mean_premium_decimal = sum(quoted_premiums, Decimal('0')) / Decimal(len(quoted_premiums)) if quoted_premiums else None
        mean_premium = _float(mean_premium_decimal) if mean_premium_decimal is not None else None
        best_wins = sum(1 for r in group if r.get('is_best'))
        rows.append(dict(cp=cp,
            delta=mean_delta,
            delta_bbg=mean_delta,
            raw_delta=str(mean_delta) if mean_delta is not None else None,
            raw_delta_bbg=str(mean_delta) if mean_delta is not None else None,
            delta_best=mean_delta_best,
            raw_delta_best=str(mean_delta_best) if mean_delta_best is not None else None,
            mean_premium=mean_premium,
            raw_mean_premium=str(mean_premium_decimal) if mean_premium_decimal is not None else None,
            premium_samples=len(quoted_premiums),
            best_wins=best_wins,
            samples=len(matched), responses=sum(r['source']=='Quoted' for r in group),
            median_seconds=median(times) if times else None,
            p90_seconds=times[max(0, (9*len(times)+9)//10-1)] if times else None))
    rows.sort(key=lambda r:(r['delta'] is None, r['delta'] or 0,r['cp']))
    return dict(rows=rows, observations=observations, rfqs=applicable,
        scope={'mode': 'historical', 'tenor': tenor, 'band': band},
        method=_method('historical', 'equal_per_observation', 'one selected tenor and one protection width'),
        method_note='Equal weight per RFQ; direct quotes with matching BBG strikes only. Timing and contract conventions still require review. Response counts use in-scope RFQs, not confirmed invitations.',
        quality=_quality(observations),
        calculation_version=CALCULATION_VERSION)


def history_combined(sessions, tenor_scope, band):
    """Return cumulative performance for a monthly or quarterly structure family.

    Each RFQ contributes one average delta per counterparty. Structures within
    that RFQ have equal weight, then RFQs have equal weight across the period.
    Monthly and quarterly scopes are intentionally handled in separate calls.
    """
    if tenor_scope not in {'monthly', 'quarterly'}:
        raise ValueError('tenor_scope must be monthly or quarterly')

    records = []
    all_cps = set(CANONICAL_CPS)
    requested_observations = 0
    status_counts = {'matched': 0, 'quoted_unmatched': 0, 'calculated': 0, 'no_response': 0}
    for sid, payload in sorted(sessions.items()):
        session = payload.get('session', {}) or {}
        structures = [
            pair for pair in session_tenor_band_pairs(session)
            if pair['band'] == band and (_is_quarterly(pair['tenor']) if tenor_scope == 'quarterly' else not _is_quarterly(pair['tenor']))
        ]
        if not structures:
            continue
        results = [comparison(payload, pair['tenor'], band) for pair in structures]
        cp_names = set(CANONICAL_CPS) | set(_canonical_approved(payload.get('approved_cps', {})))
        all_cps.update(cp_names)
        requested_observations += len(structures) * len(cp_names)
        for cp in sorted(cp_names):
            matched = []
            quoted_premiums = []
            response_seen = False
            seconds = None
            for result in results:
                row = next((item for item in result['rows'] if item['cp'] == cp), None)
                if not row:
                    continue
                if row['source'] == 'Quoted':
                    response_seen = True
                    seconds = row.get('seconds') if row.get('seconds') is not None else seconds
                    quoted_premium = _positive_decimal(row.get('premium'))
                    if quoted_premium is not None:
                        quoted_premiums.append(quoted_premium)
                if row['comparable']:
                    matched.append(row)
                    status_counts['matched'] += 1
                elif row['source'] == 'Calculated':
                    status_counts['calculated'] += 1
                elif row['source'] == 'Quoted':
                    status_counts['quoted_unmatched'] += 1
                else:
                    status_counts['no_response'] += 1
            deltas = [_decimal(row['raw_delta']) for row in matched]
            rfq_delta = sum(deltas, Decimal('0')) / Decimal(len(deltas)) if deltas else None
            rfq_premium = sum(quoted_premiums, Decimal('0')) / Decimal(len(quoted_premiums)) if quoted_premiums else None
            records.append({
                'session_id': sid,
                'date': session.get('date'),
                'cp': cp,
                'delta': _float(rfq_delta),
                'raw_delta': str(rfq_delta) if rfq_delta is not None else None,
                'premium': _float(rfq_premium),
                'raw_premium': str(rfq_premium) if rfq_premium is not None else None,
                'source': 'Quoted' if quoted_premiums else 'Unavailable',
                'comparable': rfq_delta is not None,
                'matched_count': len(matched),
                'quoted_count': len(quoted_premiums),
                'requested_count': len(structures),
                'coverage': _float(Decimal(len(matched)) / Decimal(len(structures)), 4),
                'response': response_seen,
                'seconds': seconds,
                'structure_keys': [f"{pair['tenor']}|{pair['band']}" for pair in structures],
            })

    rows = []
    for cp in sorted(all_cps):
        group = [record for record in records if record['cp'] == cp]
        rfq_values = [_decimal(record['raw_delta']) for record in group if record['raw_delta'] is not None]
        rfq_premiums = [_decimal(record['raw_premium']) for record in group if record['raw_premium'] is not None]
        matched_observations = sum(record['matched_count'] for record in group)
        requested_for_cp = sum(record['requested_count'] for record in group)
        times = sorted(record['seconds'] for record in group if record['seconds'] is not None)
        rows.append({
            'cp': cp,
            'delta': _float(sum(rfq_values, Decimal('0')) / Decimal(len(rfq_values))) if rfq_values else None,
            'mean_premium': _float(sum(rfq_premiums, Decimal('0')) / Decimal(len(rfq_premiums))) if rfq_premiums else None,
            'raw_mean_premium': str(sum(rfq_premiums, Decimal('0')) / Decimal(len(rfq_premiums))) if rfq_premiums else None,
            'samples': len(rfq_values),
            'premium_samples': len(rfq_premiums),
            'responses': sum(1 for record in group if record['response']),
            'rfqs_with_response': sum(1 for record in group if record['response']),
            'matched_observations': matched_observations,
            'requested_observations': requested_for_cp,
            'coverage': _float(Decimal(matched_observations) / Decimal(requested_for_cp), 4) if requested_for_cp else None,
            'median_seconds': median(times) if times else None,
            'p90_seconds': times[max(0, (9 * len(times) + 9) // 10 - 1)] if times else None,
        })
    rows.sort(key=lambda row: (row['delta'] is None, row['delta'] if row['delta'] is not None else 0, row['cp']))

    rfq_ids = sorted({record['session_id'] for record in records})
    matched_records = [record for record in records if record['raw_delta'] is not None]
    return {
        'rows': rows,
        'observations': records,
        'rfqs': len(rfq_ids),
        'scope': {'mode': 'historical_combined', 'tenor_scope': tenor_scope, 'band': band},
        'method': _method('historical_combined', 'equal_per_rfq_after_equal_per_structure', f'{tenor_scope} structures and one protection width'),
        'method_note': 'Each RFQ contributes one equal-weight average across its comparable structures; the period average then weights each RFQ equally. Monthly and quarterly scopes are separate. Direct quotes with matching BBG strikes only. Response counts use in-scope RFQs, not confirmed invitations.',
        'quality': {
            'rfqs_in_scope': len(rfq_ids),
            'rfqs_with_matched_data': len({record['session_id'] for record in matched_records}),
            'matched_observations': sum(record['matched_count'] for record in records),
            'requested_observations': requested_observations,
            'excluded_observations': max(0, requested_observations - sum(record['matched_count'] for record in records)),
            'status_counts': status_counts,
        },
        'calculation_version': CALCULATION_VERSION,
    }


def package_summary(payload, tenor_scope='monthly', bands=None):
    """Aggregate a single RFQ only across explicitly comparable structures.

    Monthly and quarterly structures are returned as separate sections. Widths are
    also separate sections; the endpoint never creates a blended USD5/USD10 value.
    """
    session = payload.get('session', {}) or {}
    requested = session_tenor_band_pairs(session)
    bands = [str(b).strip() for b in (bands or ['-5']) if str(b).strip()]
    if 'both' in bands:
        bands = sorted({p['band'] for p in requested}, key=lambda b: abs(float(b)))
    sections = []
    scope_groups = ['monthly', 'quarterly'] if tenor_scope == 'all' else [tenor_scope]
    for current_scope in scope_groups:
      scoped_requested = [p for p in requested if (_is_quarterly(p['tenor']) if current_scope == 'quarterly' else not _is_quarterly(p['tenor']))]
      for band in bands:
        structures = [p for p in scoped_requested if p['band'] == band]
        if not structures:
            continue
        observations = [comparison(payload, p['tenor'], band) for p in structures]
        rows = []
        matrix = []
        structure_keys = [f"{p['tenor']}|{p['band']}" for p in structures]
        for cp in sorted(set(CANONICAL_CPS) | set(_canonical_approved(payload.get('approved_cps', {})))):
            cells = []
            for structure, result in zip(structures, observations):
                row = next((r for r in result['rows'] if r['cp'] == cp), None)
                row = row or {'source': 'Unavailable', 'comparable': False, 'premium': None, 'delta': None, 'status': 'No approved response'}
                status = 'matched' if row['comparable'] else (
                    'calculated' if row['source'] == 'Calculated' else
                    'quoted_unmatched' if row['source'] == 'Quoted' else
                    'declined' if row['source'] == 'Declined' else
                    'uninvited' if row['source'] == 'Uninvited' else 'no_response'
                )
                cells.append({
                    'key': f"{structure['tenor']}|{structure['band']}",
                    'tenor': structure['tenor'],
                    'band': structure['band'],
                    'status': status,
                    'premium': row.get('premium'),
                    'delta': row.get('delta'),
                    'detail': row.get('status'),
                })
            matched = [cell for cell in cells if cell['status'] == 'matched']
            quoted = [cell for cell in cells if cell['status'] in {'matched', 'quoted_unmatched'}]
            premium_values = [_decimal(r['premium']) for r in matched]
            delta_values = [_decimal(r['delta']) for r in matched]
            row_data = {
                'cp': cp,
                'avg_premium': _float(sum(premium_values, Decimal('0')) / Decimal(len(premium_values))) if premium_values else None,
                'avg_delta': _float(sum(delta_values, Decimal('0')) / Decimal(len(delta_values))) if delta_values else None,
                'matched_count': len(matched),
                'quoted_count': len(quoted),
                'requested_count': len(structures),
                'complete': len(matched) == len(structures),
                'coverage': _float(Decimal(len(matched)) / Decimal(len(structures)), 4) if structures else None,
                'matched_structures': [cell['key'] for cell in matched],
                'cells': cells,
            }
            rows.append(row_data)
            matrix.append({'cp': cp, 'cells': cells})
        complete = sorted([r for r in rows if r['complete']], key=lambda r: (r['avg_premium'] is None, r['avg_premium'] or 0, r['cp']))
        rows = sorted(rows, key=lambda r: (not r['complete'], r['avg_premium'] is None, r['avg_premium'] or 0, r['cp']))
        sections.append({
            'label': 'Quarterly tenor' if current_scope == 'quarterly' else 'Monthly tenors',
            'band': band,
            'width_label': f'ATM put spread — USD{abs(float(band)):g}/bbl wide',
            'tenors': [p['tenor'] for p in structures],
            'rows': rows,
            'matrix': matrix,
            'structure_keys': structure_keys,
            'best': complete[0] if complete else None,
            'complete_count': len(complete),
            'structure_count': len(structures),
            'matched_observation_count': sum(row['matched_count'] for row in rows),
            'requested_observation_count': len(structures) * len(rows),
        })
    total = sum(section['structure_count'] for section in sections)
    return {
        'session_id': session.get('session_id'), 'date': session.get('date'),
        'tenor_scope': tenor_scope, 'sections': sections,
        'section_count': len(sections), 'structure_count': total,
        'method': _method('package', 'equal_per_structure', 'displayed structures within one tenor family and one width'),
        'method_note': 'Average delta is calculated from comparable direct quotes only. Monthly and quarterly tenors, and USD5/USD10 widths, remain separate. Complete package ranking requires matched direct quotes for every displayed structure.',
        'quality': {
            'sections': len(sections),
            'complete_sections': sum(1 for section in sections if section['best']),
            'matched_observations': sum(section['matched_observation_count'] for section in sections),
            'requested_observations': sum(section['requested_observation_count'] for section in sections),
        },
        'calculation_version': CALCULATION_VERSION,
    }
