"""Read-only, comparable indicative pricing metrics for the treasury dashboard."""
from decimal import Decimal
from statistics import median
from analytics_engine import _decimal, _float, _find_quote, _canonical_approved, response_seconds
from business_rules import CANONICAL_CPS, session_tenor_band_pairs


def _is_quarterly(tenor):
    text = str(tenor or '').strip().lower()
    return text.startswith('q') or text.startswith('1q') or text.startswith('2q') or text.startswith('3q') or text.startswith('4q')


def comparison(payload, tenor, band):
    session = payload.get('session', {})
    approved = _canonical_approved(payload.get('approved_cps', {}))
    requested = any(p['tenor'] == tenor and p['band'] == band for p in session_tenor_band_pairs(session))
    benchmark = session.get('bbg_benchmarks', {}).get(f'{tenor}|{band}', {}) if requested else {}
    bp = _decimal(benchmark.get('premium'))
    rows = []
    for cp in sorted(set(CANONICAL_CPS) | set(approved)):
        obj = approved.get(cp, {})
        q = _find_quote(obj, tenor, band, True) if requested else None
        direct = q is not None and not q.get('is_synthetic')
        same = direct and bp is not None and bp > 0 and all(
            _decimal(q.get(k)) is not None and _decimal(q.get(k)) > 0 and _decimal(q.get(k)) == _decimal(benchmark.get(k))
            for k in ('atm_strike', 'lower_strike'))
        delta = _decimal(q['premium']) - bp if same else None
        rows.append(dict(cp=cp, premium=q.get('premium') if q else None,
            upper=q.get('atm_strike') if q else None, lower=q.get('lower_strike') if q else None,
            swap=q.get('swap_ref') if q else None, delta=_float(delta), raw_delta=str(delta) if delta is not None else None,
            comparable=bool(same), source='Calculated' if q and not direct else 'Quoted' if q else 'Unavailable',
            status='Matched strikes' if same else 'Calculated; excluded' if q and not direct else 'Unmatched / missing benchmark' if q else 'No approved response',
            seconds=response_seconds(session.get('rfq_t'),obj.get('rfq_a'),session.get('date')) if direct else None,
            arrival=obj.get('rfq_a')))
    rows.sort(key=lambda r: (not r['comparable'], float(r['premium']) if r['premium'] is not None else float('inf'),r['cp']))
    return dict(rows=rows, benchmark=benchmark, requested=requested, session_id=session.get('session_id'), date=session.get('date'), rfq_t=session.get('rfq_t'))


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
        times = sorted(r['seconds'] for r in group if r['seconds'] is not None)
        deltas = [_decimal(r['raw_delta']) for r in matched]
        rows.append(dict(cp=cp, delta=_float(sum(deltas)/Decimal(len(deltas))) if deltas else None,
            samples=len(matched), responses=sum(r['source']=='Quoted' for r in group),
            median_seconds=median(times) if times else None,
            p90_seconds=times[max(0, (9*len(times)+9)//10-1)] if times else None))
    rows.sort(key=lambda r:(r['delta'] is None, r['delta'] or 0,r['cp']))
    return dict(rows=rows, observations=observations, rfqs=applicable,
        method='Equal weight per RFQ; one selected tenor and width. Direct quotes with matching BBG strikes only. Timing and contract conventions still require review. Response counts use in-scope RFQs, not confirmed invitations.')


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
        for cp in sorted(set(CANONICAL_CPS) | set(_canonical_approved(payload.get('approved_cps', {})))):
            matched = [next((r for r in result['rows'] if r['cp'] == cp and r['comparable']), None) for result in observations]
            matched = [r for r in matched if r]
            quoted = [next((r for r in result['rows'] if r['cp'] == cp and r['source'] == 'Quoted'), None) for result in observations]
            quoted = [r for r in quoted if r]
            premium_values = [_decimal(r['premium']) for r in matched]
            delta_values = [_decimal(r['raw_delta']) for r in matched]
            rows.append({
                'cp': cp,
                'avg_premium': _float(sum(premium_values, Decimal('0')) / Decimal(len(premium_values))) if premium_values else None,
                'avg_delta': _float(sum(delta_values, Decimal('0')) / Decimal(len(delta_values))) if delta_values else None,
                'matched_count': len(matched),
                'quoted_count': len(quoted),
                'requested_count': len(structures),
                'complete': len(matched) == len(structures),
            })
        complete = sorted([r for r in rows if r['complete']], key=lambda r: (r['avg_premium'] is None, r['avg_premium'] or 0, r['cp']))
        rows = sorted(rows, key=lambda r: (not r['complete'], r['avg_premium'] is None, r['avg_premium'] or 0, r['cp']))
        sections.append({
            'label': 'Quarterly tenor' if current_scope == 'quarterly' else 'Monthly tenors',
            'band': band,
            'width_label': f'ATM put spread — USD{abs(float(band)):g}/bbl wide',
            'tenors': [p['tenor'] for p in structures],
            'rows': rows,
            'best': complete[0] if complete else None,
            'complete_count': len(complete),
            'structure_count': len(structures),
        })
    total = sum(section['structure_count'] for section in sections)
    return {
        'session_id': session.get('session_id'), 'date': session.get('date'),
        'tenor_scope': tenor_scope, 'sections': sections,
        'section_count': len(sections), 'structure_count': total,
        'method': 'Equal-weight average across the displayed structures. Monthly and quarterly tenors, and USD5/USD10 widths, remain separate. Complete package ranking requires matched direct quotes for every displayed structure.',
    }
