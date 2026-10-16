"""Read-only, comparable indicative pricing metrics for the treasury dashboard."""
from decimal import Decimal, localcontext
from statistics import median
from analytics_engine import _decimal, _float, _average, _find_quote, _canonical_approved, exact_response_seconds
from analytics_engine import _benchmark_mismatch_reason, _peer_eligible_cps, STRIKE_MATCH_TOLERANCE
from rfq_platform.domain.counterparties import session_cps, session_category, combined_category
from rfq_platform.domain.rules import CALCULATION_VERSION, session_tenor_band_pairs
from rfq_platform.domain.time import infer_response_datetime, normalize_valuation_timestamp, recorded_arrival_seconds, quote_request_time
from rfq_platform.domain.structures import exact_difference


# Numeric representation tolerance only. Market drift is not a strike match.


def _positive_decimal(value):
    number = _decimal(value)
    return number if number is not None and number > 0 else None


def _same_strike(left, right, tolerance=STRIKE_MATCH_TOLERANCE):
    left_number = _positive_decimal(left)
    right_number = _positive_decimal(right)
    return (left_number is not None and right_number is not None
            and abs(left_number - right_number) <= tolerance)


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
    invitation_unknown = sum(1 for row in rows if row.get('source') == 'Unavailable'
                             and row.get('disposition') not in {'no_response', 'invited'})
    panel_invited = max(0, panel_total - uninvited) if not invitation_unknown else None
    panel_participating = direct + declined  # Actively engaged (quoted or formal decline)
    response_rate = round(panel_participating / panel_invited, 3) if panel_invited else None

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
        'invitation_status_unknown': invitation_unknown,
        'panel_participating': panel_participating,
        'official_response_rate': response_rate,
        'excluded_from_comparison': panel_total - matched,
    }


def _is_quarterly(tenor):
    text = str(tenor or '').strip().lower()
    return text.startswith('q') or text.startswith('1q') or text.startswith('2q') or text.startswith('3q') or text.startswith('4q')


def _number(value):
    """JSON number at the boundary only; never quantise a calculation input."""
    return float(value) if value is not None else None


def _quantile_decimal(sorted_vals, q):
    if not sorted_vals:
        return Decimal('0')
    with localcontext() as context:
        context.prec = 100
        idx = Decimal(len(sorted_vals) - 1) * Decimal(str(q))
        low = int(idx)
        high = min(low + 1, len(sorted_vals) - 1)
        weight = idx - low
        return sorted_vals[low] * (1 - weight) + sorted_vals[high] * weight


def _quantile(sorted_vals, q):
    """Linear interpolation percentile (method='linear', standard in stats)."""
    return float(_quantile_decimal([Decimal(str(v)) for v in sorted_vals], q))


def _distribution_stats(raw_values, min_box_samples=5):
    """Calculate five-number summary, IQR, whiskers, outliers, and raw points.

    If len(raw_values) < min_box_samples, is_box_eligible is False, signaling
    the UI to render as a strip plot (individual points + median tick) rather
    than an unrepresentative box plot.
    """
    if not raw_values:
        return None
    vals = sorted(value for value in map(_decimal, raw_values) if value is not None)
    if not vals:
        return None
    n = len(vals)
    med = _quantile_decimal(vals, '0.5')
    q1 = _quantile_decimal(vals, '0.25')
    q3 = _quantile_decimal(vals, '0.75')
    with localcontext() as context:
        context.prec = 100
        iqr = q3 - q1
        lower_fence, upper_fence = q1 - Decimal('1.5') * iqr, q3 + Decimal('1.5') * iqr
    inliers = [v for v in vals if lower_fence <= v <= upper_fence]
    lower_whisker, upper_whisker = min(inliers), max(inliers)
    outliers = [v for v in vals if v < lower_fence or v > upper_fence]
    exact = dict(min=vals[0], q1=q1, median=med, q3=q3, max=vals[-1], iqr=iqr,
                 lower_whisker=lower_whisker, upper_whisker=upper_whisker)
    return {
        'n': n,
        **{key: float(value) for key, value in exact.items()},
        **{'raw_' + key: str(value) for key, value in exact.items()},
        'outliers': list(map(float, outliers)),
        'raw_outliers': list(map(str, outliers)),
        'points': list(map(float, vals)),
        'raw_points': list(map(str, vals)),
        'is_box_eligible': n >= min_box_samples,
        'quantile_method': 'linear',
        'whisker_method': 'observed_extrema_within_1.5_iqr',
        'min_box_samples': min_box_samples,
    }


def _compute_pairwise_matrix(observations, all_cps, structure_labels=None, structure_details=None):
    """Compute head-to-head match-up win rates and pairwise overlap for rotating panels.

    Only observations in the same RFQ session with comparable quotes are compared.
    Price differences use row A minus column B: negative means A is cheaper.
    Quote time differences also use A minus B: negative means A quoted earlier.
    Historical ``*_advantage`` payload keys retain their names for compatibility.
    Legacy ``time_gap_seconds`` stays B minus A for older browser releases;
    current readers use ``quote_time_difference_seconds`` and its convention.
    """
    session_cp_deltas = {}
    session_cp_latencies = {}
    session_quote_details = {}
    for r in observations:
        if not r.get('comparable') or r.get('delta') is None:
            continue
        sid = r.get('session_id')
        cp = r.get('cp')
        if not sid or not cp:
            continue
        if sid not in session_cp_deltas:
            session_cp_deltas[sid] = {}
            session_cp_latencies[sid] = {}
            session_quote_details[sid] = {}
        # Combined records retain structure-level deltas: independently
        # averaged baskets cannot establish a head-to-head price advantage.
        values = r.get('structure_deltas')
        if values is None:
            values = {r.get('structure_key', 'selected_structure'): r.get('raw_delta', r['delta'])}
        session_cp_deltas[sid][cp] = {
            key: Decimal(str(value)) for key, value in values.items()
            if value is not None and Decimal(str(value)).is_finite()
        }
        # Never infer matched timing from an average over a different basket.
        details = r.get('structure_quote_details') or {}
        arrivals = r.get('structure_arrival_seconds')
        if arrivals is None and details:
            arrivals = {key: recorded_arrival_seconds(value.get('date', r.get('date')),
                        value.get('rfq_t'), value.get('quoted_at')) for key, value in details.items()}
        # Old caller fixtures without any quote evidence share a common time
        # origin. Current producers always supply an explicit arrivals map;
        # an empty map must stay missing rather than inherit response latency.
        if arrivals is None:
            arrivals = r.get('structure_seconds') or {}
        session_cp_latencies[sid][cp] = {key: _decimal(value) for key, value in arrivals.items()}
        session_quote_details[sid][cp] = details

    pairwise = {}
    overlap_matrix = {cp1: {cp2: 0 for cp2 in all_cps} for cp1 in all_cps}

    for cp1 in all_cps:
        pairwise[cp1] = {}
        for cp2 in all_cps:
            if cp1 == cp2:
                pairwise[cp1][cp2] = {
                    'shared_sessions': 0,
                    'wins': 0,
                    'losses': 0,
                    'ties': 0,
                    'win_rate_pct': None,
                    'structure_wins': 0,
                    'structure_losses': 0,
                    'structure_ties': 0,
                    'median_advantage': None,
                    'mean_advantage': None,
                    'price_difference_convention': 'A_MINUS_B',
                    'quote_time_difference_convention': 'A_MINUS_B',
                    'matched_quote_count': 0,
                }
                continue

            shared = 0
            cp1_wins = 0
            cp2_wins = 0
            ties = 0
            struct_wins = 0
            struct_losses = 0
            struct_ties = 0
            advantages = []  # Historical payload name; A - B is negative when A is cheaper.
            evidence = []

            for sid, cp_map in session_cp_deltas.items():
                if cp1 in cp_map and cp2 in cp_map:
                    d1 = cp_map[cp1]
                    d2 = cp_map[cp2]
                    common = sorted(set(d1) & set(d2))
                    if not common:
                        continue
                    shared += 1
                    # No display quantisation in financial aggregation. The
                    # domain accepts 28-digit terms; use guard precision for
                    # differences, basket means and equal-per-RFQ statistics.
                    with localcontext() as context:
                        context.prec = 100
                        structure_advantages = {key: d1[key] - d2[key] for key in common}
                        diff = sum(structure_advantages.values(), Decimal('0')) / len(common)
                    advantages.append(diff)
                    for k in common:
                        s_diff = structure_advantages[k]
                        if abs(s_diff) <= Decimal('0.001'):
                            struct_ties += 1
                        elif s_diff < 0:
                            struct_wins += 1
                        else:
                            struct_losses += 1

                    t1 = session_cp_latencies[sid].get(cp1, {})
                    t2 = session_cp_latencies[sid].get(cp2, {})
                    gaps = [t1[k] - t2[k] for k in common
                            if t1.get(k) is not None and t2.get(k) is not None]
                    time_difference = _number(_average(gaps))

                    labels = {k: (structure_labels or {}).get(k) or
                              session_quote_details[sid].get(cp1, {}).get(k, {}).get('label') or k
                              for k in common}
                    evidence.append({
                        'session_id': sid,
                        'structure_keys': common,
                        'structure_labels': [labels[k] for k in common],
                        'structure_details': [structure_details[key] for key in common if key in structure_details] if structure_details else [],
                        'advantage': float(diff),
                        'raw_advantage': str(diff),
                        'matched_quotes': [dict(exact_key=k,
                            label=labels[k],
                            a=session_quote_details[sid].get(cp1, {}).get(k),
                            b=session_quote_details[sid].get(cp2, {}).get(k),
                            advantage=str(structure_advantages[k])) for k in common],
                        'shared_count': len(common),
                        'quote_time_difference_seconds': time_difference,
                        # Preserve the old B - A field during mixed-version
                        # rollout. Never relabel its existing sign as A - B.
                        'time_gap_seconds': -time_difference if time_difference is not None else None,
                        'max_abs_gap_seconds': float(max(map(abs, gaps))) if gaps else None,
                        'timestamp_coverage': {'matched': len(gaps), 'total': len(common)},
                    })
                    if abs(diff) <= Decimal('0.001'):  # tie within 0.1 cent/bbl
                        ties += 1
                    elif diff < 0:
                        cp1_wins += 1
                    else:
                        cp2_wins += 1

            overlap_matrix[cp1][cp2] = shared
            win_rate = round((cp1_wins / shared) * 100.0, 1) if shared > 0 else None
            with localcontext() as context:
                context.prec = 100
                med_decimal = median(advantages) if advantages else None
                mean_decimal = sum(advantages) / len(advantages) if advantages else None
            med_adv = float(med_decimal) if advantages else None
            mean_adv = float(mean_decimal) if advantages else None

            pairwise[cp1][cp2] = {
                'shared_sessions': shared,
                'wins': cp1_wins,
                'losses': cp2_wins,
                'ties': ties,
                'win_rate_pct': win_rate,
                'structure_wins': struct_wins,
                'structure_losses': struct_losses,
                'structure_ties': struct_ties,
                'median_advantage': med_adv,
                'mean_advantage': mean_adv,
                'price_difference_convention': 'A_MINUS_B',
                'quote_time_difference_convention': 'A_MINUS_B',
                'raw_median_advantage': str(med_decimal) if advantages else None,
                'raw_mean_advantage': str(mean_decimal) if advantages else None,
                'matched_quote_count': struct_wins + struct_losses + struct_ties,
                'tie_tolerance': 0.001,
                'evidence': evidence,
            }

    active_cps = sorted({r['cp'] for r in observations
                         if r.get('source') == 'Quoted' or r.get('comparable')})
    return {
        'matrix': pairwise,
        'overlap_matrix': overlap_matrix,
        'active_cps': active_cps,
    }


def _standard_quote_evidence(session, response, quote, tenor, band):
    """Carry recorded Standard prices/times, without inventing message times.

    Older responses record one user-supplied arrival for the response, not a
    separate clock for every quote. Expose that basis explicitly in evidence.
    """
    recorded = quote.get('quoted_at')
    if not recorded and not any(isinstance(item, dict) and item.get('quoted_at') for item in response.get('quotes', [])):
        recorded = response.get('received_at') or response.get('rfq_a')
    quoted_at = None
    if recorded:
        try:
            if 'T' not in str(recorded) and ' ' not in str(recorded):
                quoted_at = infer_response_datetime(session.get('date'), quote_request_time(quote, session), recorded).isoformat()
            else:
                quoted_at = normalize_valuation_timestamp(recorded, 'MYT')
        except (TypeError, ValueError):
            # Invalid or absent clocks must not create a timing observation.
            pass
    upper, lower = quote.get('atm_strike'), quote.get('lower_strike')
    label = f'{tenor} · {upper}/{lower}' if upper is not None and lower is not None else f'{tenor} · USD{abs(Decimal(band))}/bbl wide'
    source = quote.get('source_evidence') or {}
    return dict(premium=quote.get('premium'), label=label,
                rfq_t=quote_request_time(quote, session), date=session.get('date'), quoted_at=quoted_at,
                timestamp_basis=(quote.get('timestamp_basis') or
                    ('recorded_quote_time_MYT' if quote.get('quoted_at') else 'recorded_response_arrival_MYT')) if quoted_at else None,
                review_method=quote.get('review_method') or response.get('review_method'),
                source_lines=source.get('source_lines', []),
                source_message_id=quote.get('source_message_id'))


def comparison(payload, tenor, band):
    session = payload.get('session', {})
    approved = _canonical_approved(payload.get('approved_cps', {}))
    dispositions = session.get('cp_dispositions', {})
    requested = any(p['tenor'] == tenor and p['band'] == band for p in session_tenor_band_pairs(session))
    benchmark = session.get('bbg_benchmarks', {}).get(f'{tenor}|{band}', {}) if requested else {}
    bp = _positive_decimal(benchmark.get('premium'))
    rows = []
    for cp in session_cps(session, approved):
        obj = approved.get(cp, {})
        disp = dispositions.get(cp)
        q = _find_quote(obj, tenor, band, True) if requested else None
        direct = q is not None and not q.get('is_synthetic')
        premium = _positive_decimal(q.get('premium')) if q else None

        same = False
        mismatch_reason = None
        if direct and premium is not None and bp is not None:
            mismatch_reason = _benchmark_mismatch_reason(q, benchmark, band)
            same = mismatch_reason is None

        delta = exact_difference(premium, bp) if same else None
        key = f'{tenor}|{band}'
        evidence = _standard_quote_evidence(session, obj, q, tenor, band) if direct else None
        quote_seconds = exact_response_seconds(evidence['rfq_t'], evidence['quoted_at'], session.get('date')) if evidence else None
        arrival_seconds = recorded_arrival_seconds(session.get('date'), evidence['rfq_t'], evidence['quoted_at']) if evidence else None

        if q:
            source = 'Calculated' if not direct else 'Quoted'
            if same:
                status, comparison_reason = 'Valid quote', 'matched'
            elif not direct:
                status, comparison_reason = 'Calculated; excluded', 'calculated'
            elif premium is None:
                status, comparison_reason = 'Missing or non-positive premium', 'invalid_premium'
            elif bp is None:
                status, comparison_reason = 'Benchmark premium unavailable', 'missing_benchmark'
            elif mismatch_reason == 'structure_mismatch':
                status, comparison_reason = 'Structure mismatch; excluded', 'structure_mismatch'
            elif mismatch_reason == 'strike_mismatch':
                status, comparison_reason = 'Different strikes; comparison excluded', 'strike_mismatch'
            elif mismatch_reason == 'missing_strikes':
                status, comparison_reason = 'Missing strikes; verify quote', mismatch_reason
            elif mismatch_reason == 'assumed_terms':
                status, comparison_reason = 'Assumed RFQ terms; verify strikes', mismatch_reason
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

        rows.append(dict(cp=cp, isda_category=session_category(session, cp), structure_key=f'{tenor}|{band}', premium=q.get('premium') if q else None,
            upper=q.get('atm_strike') if q else None, lower=q.get('lower_strike') if q else None,
            raw_premium=str(premium) if premium is not None else None,
            swap=q.get('swap_ref') if q else None, delta=_number(delta), raw_delta=str(delta) if delta is not None else None,
            comparable=bool(same), source=source, status=status, comparison_reason=comparison_reason, disposition=disp,
            comparison_basis=('confirmed' if same else 'assumed' if mismatch_reason in {'missing_strikes', 'assumed_terms'} else 'not_comparable'),
            seconds=_number(quote_seconds),
            arrival=evidence['quoted_at'] if evidence else None,
            structure_quote_details={key: evidence} if evidence else {},
            structure_seconds={key: float(quote_seconds)} if quote_seconds is not None else {},
            structure_arrival_seconds={key: str(arrival_seconds)} if arrival_seconds is not None else {}))

    comparable_rows = [r for r in rows if r['comparable'] and r['premium'] is not None]
    quoted_rows = [r for r in rows if r.get('source') == 'Quoted' and r['premium'] is not None]
    peer_cps = _peer_eligible_cps(
        {cp: quote for cp, response in approved.items()
         if (quote := _find_quote(response, tenor, band, False)) is not None} if requested else {},
        benchmark, band, include_synthetic=False,
    )
    candidate_rows = [r for r in quoted_rows if r['cp'] in peer_cps]
    if candidate_rows:
        best_prem_dec = min(_decimal(r['premium']) for r in candidate_rows)
        best_premium = float(best_prem_dec)
        best_cps = [r['cp'] for r in candidate_rows if abs(_decimal(r['premium']) - best_prem_dec) <= Decimal('0.0001')]
    else:
        best_prem_dec = None
        best_premium = None
        best_cps = []

    for r in rows:
        r['peer_comparable'] = r['cp'] in peer_cps
        if r['peer_comparable'] and r['premium'] is not None and best_prem_dec is not None:
            d_best = exact_difference(_decimal(r['premium']), best_prem_dec)
            r['delta_best'] = float(d_best)
            r['raw_delta_best'] = str(d_best)
            r['is_best'] = r['cp'] in best_cps
        else:
            r['delta_best'] = None
            r['raw_delta_best'] = None
            r['is_best'] = False
        r['delta_bbg'] = r['delta']
        r['raw_delta_bbg'] = r['raw_delta']

    rows.sort(key=lambda r: (not r['comparable'], _decimal(r['premium']) if _decimal(r['premium']) is not None else Decimal('Infinity'),r['cp']))
    return dict(
        rows=rows,
        benchmark=benchmark,
        best_premium=best_premium,
        raw_best_premium=str(best_prem_dec) if best_prem_dec is not None else None,
        best_cps=best_cps,
        requested=requested,
        session_id=session.get('session_id'),
        date=session.get('date'),
        rfq_t=session.get('rfq_t'),
        scope={'mode': 'current_rfq', 'structure': f'{tenor}|{band}', 'tenor': tenor, 'band': band},
        method=_method('current_rfq', 'not_applicable', 'one tenor and one protection width'),
        quality=_quality(rows),
    )


def _historical_premium_comparable(observations):
    """Raw historical prices require one explicit strike pair, not just ATM width.

    This is display eligibility for a single selected tenor, not a claim that
    asynchronous historical prices are simultaneously executable.
    """
    pairs = set()
    for row in observations:
        if row.get('source') != 'Quoted' or _positive_decimal(row.get('premium')) is None:
            continue
        upper, lower = _decimal(row.get('upper')), _decimal(row.get('lower'))
        if (upper is None or lower is None or upper <= lower or row.get('comparison_basis') == 'assumed'
                or row.get('comparison_reason') in {'structure_mismatch', 'missing_strikes', 'assumed_terms'}):
            return False
        pairs.add((upper, lower))
    return len(pairs) == 1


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
        times = sorted(_decimal(r['seconds']) for r in group if r['seconds'] is not None)
        deltas = [_decimal(r['raw_delta']) for r in matched]
        deltas_best = [_decimal(r['raw_delta_best']) for r in group if r.get('raw_delta_best') is not None]
        mean_delta_decimal = _average(deltas)
        mean_best_decimal = _average(deltas_best)
        mean_delta = _number(mean_delta_decimal)
        mean_delta_best = _number(mean_best_decimal)
        mean_premium_decimal = _average(quoted_premiums)
        mean_premium = _number(mean_premium_decimal)
        best_wins = sum(1 for r in group if r.get('is_best'))
        dist_bbg = _distribution_stats(deltas)
        dist_best = _distribution_stats(deltas_best)
        dist_prem = _distribution_stats(quoted_premiums)
        rows.append(dict(cp=cp, isda_category=combined_category(r['isda_category'] for r in group),
            delta=mean_delta,
            delta_bbg=mean_delta,
            raw_delta=str(mean_delta_decimal) if mean_delta_decimal is not None else None,
            raw_delta_bbg=str(mean_delta_decimal) if mean_delta_decimal is not None else None,
            delta_best=mean_delta_best,
            raw_delta_best=str(mean_best_decimal) if mean_best_decimal is not None else None,
            mean_premium=mean_premium,
            raw_mean_premium=str(mean_premium_decimal) if mean_premium_decimal is not None else None,
            premium_samples=len(quoted_premiums),
            best_wins=best_wins,
            best_samples=len(deltas_best),
            samples=len(matched), responses=sum(r['source']=='Quoted' for r in group),
            median_seconds=_number(_quantile_decimal(times, '0.5')) if times else None,
            p90_seconds=float(times[max(0, (9*len(times)+9)//10-1)]) if times else None,
            distribution=dist_bbg,
            distribution_bbg=dist_bbg,
            distribution_best=dist_best,
            distribution_premium=dist_prem))
    rows.sort(key=lambda r:(r['raw_delta'] is None, _decimal(r['raw_delta']) or 0,r['cp']))
    all_observed_cps = sorted(set(r['cp'] for r in observations))
    pair_records = [dict(row, comparable=row['peer_comparable'], delta=row['delta_best'],
                    structure_deltas={row['structure_key']: row['raw_premium']} if row['peer_comparable'] else {})
                    for row in observations]
    pairwise_info = _compute_pairwise_matrix(pair_records, all_observed_cps)
    return dict(rows=rows, observations=observations, rfqs=applicable,
        premium_comparable=_historical_premium_comparable(observations),
        premium_unavailable_reason=('Quoted premium requires one explicit strike pair across the selected RFQs; ATM strikes may change.'
                                    if not _historical_premium_comparable(observations) else ''),
        scope={'mode': 'historical', 'tenor': tenor, 'band': band},
        method=_method('historical', 'equal_per_observation', 'one selected tenor and one protection width'),
        method_note='Equal weight per RFQ across comparable panel quotes.',
        quality=_quality(observations),
        pairwise=pairwise_info['matrix'],
        overlap_matrix=pairwise_info['overlap_matrix'],
        active_pairwise_cps=pairwise_info['active_cps'],
        calculation_version=CALCULATION_VERSION)


def history_combined(sessions, tenor_scope, band):
    """Return cumulative performance for a monthly or quarterly structure family.

    Mean performance pools original eligible quotes. RFQ-level observations
    remain separate for trends, distributions and head-to-head outcomes.
    Monthly and quarterly scopes are intentionally handled in separate calls.
    """
    if tenor_scope not in {'monthly', 'quarterly'}:
        raise ValueError('tenor_scope must be monthly or quarterly')

    records = []
    all_cps = set()
    scoped_rfq_ids = []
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
        scoped_rfq_ids.append(sid)
        results = [comparison(payload, pair['tenor'], band) for pair in structures]
        cp_names = set(session_cps(session, _canonical_approved(payload.get('approved_cps', {}))))
        all_cps.update(cp_names)
        requested_observations += len(structures) * len(cp_names)
        for cp in sorted(cp_names):
            matched = []
            best_deltas = []
            quoted_premiums = []
            peer_rows = []
            response_seen = False
            response_times = []
            for result in results:
                row = next((item for item in result['rows'] if item['cp'] == cp), None)
                if not row:
                    continue
                if row.get('raw_delta_best') is not None:
                    best_deltas.append(_decimal(row['raw_delta_best']))
                    peer_rows.append(row)
                if row['source'] == 'Quoted':
                    response_seen = True
                    if row.get('seconds') is not None:
                        response_times.append(_decimal(row['seconds']))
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
            rfq_delta = _average(deltas)
            rfq_best = _average(best_deltas)
            rfq_premium = _average(quoted_premiums)
            records.append({
                'session_id': sid,
                'date': session.get('date'),
                'cp': cp,
                'isda_category': session_category(session, cp),
                'delta': _number(rfq_delta),
                'raw_delta': str(rfq_delta) if rfq_delta is not None else None,
                'delta_best': _number(rfq_best),
                'raw_delta_best': str(rfq_best) if rfq_best is not None else None,
                'premium': _number(rfq_premium),
                'raw_premium': str(rfq_premium) if rfq_premium is not None else None,
                'source': 'Quoted' if quoted_premiums else 'Unavailable',
                'comparable': rfq_delta is not None,
                'matched_count': len(matched),
                'quoted_count': len(quoted_premiums),
                'requested_count': len(structures),
                'coverage': _float(Decimal(len(matched)) / Decimal(len(structures)), 4) if structures else None,
                'response': response_seen,
                'seconds': _number(_average(response_times)),
                'quote_deltas': list(map(str, deltas)),
                'quote_best_deltas': list(map(str, best_deltas)),
                'quote_premiums': list(map(str, quoted_premiums)),
                'structure_keys': [f"{pair['tenor']}|{pair['band']}" for pair in structures],
                'structure_deltas': {row['structure_key']: row['raw_delta'] for row in matched},
                'structure_seconds': {key: value for row in matched for key, value in row['structure_seconds'].items()},
                'structure_arrival_seconds': {key: value for row in matched for key, value in row['structure_arrival_seconds'].items()},
                'structure_quote_details': {key: value for row in matched for key, value in row['structure_quote_details'].items()},
                'pairwise_prices': {row['structure_key']: row['raw_premium'] for row in peer_rows},
                'pairwise_arrivals': {key: value for row in peer_rows for key, value in row['structure_arrival_seconds'].items()},
                'pairwise_quote_details': {key: value for row in peer_rows for key, value in row['structure_quote_details'].items()},
            })

    rows = []
    for cp in sorted(all_cps):
        group = [record for record in records if record['cp'] == cp]
        rfq_values = [_decimal(record['raw_delta']) for record in group if record['raw_delta'] is not None]
        rfq_best_values = [_decimal(record['raw_delta_best']) for record in group if record['raw_delta_best'] is not None]
        rfq_premiums = [_decimal(record['raw_premium']) for record in group if record['raw_premium'] is not None]
        quote_values = [_decimal(value) for record in group for value in record['quote_deltas']]
        quote_best_values = [_decimal(value) for record in group for value in record['quote_best_deltas']]
        quote_premiums = [_decimal(value) for record in group for value in record['quote_premiums']]
        mean_delta, mean_best, mean_premium = map(_average, (quote_values, quote_best_values, quote_premiums))
        matched_observations = sum(record['matched_count'] for record in group)
        requested_for_cp = sum(record['requested_count'] for record in group)
        times = sorted(_decimal(record['seconds']) for record in group if record['seconds'] is not None)
        dist_bbg = _distribution_stats(rfq_values)
        dist_best = _distribution_stats(rfq_best_values)
        dist_prem = _distribution_stats(rfq_premiums)
        rows.append({
            'cp': cp,
            'isda_category': combined_category(r['isda_category'] for r in group),
            'delta': _number(mean_delta),
            'raw_delta': str(mean_delta) if mean_delta is not None else None,
            'delta_best': _number(mean_best),
            'raw_delta_best': str(mean_best) if mean_best is not None else None,
            'mean_premium': _number(mean_premium),
            'raw_mean_premium': str(mean_premium) if mean_premium is not None else None,
            'samples': len(rfq_values),
            'best_samples': len(rfq_best_values),
            'premium_samples': len(rfq_premiums),
            'quote_samples': len(quote_values),
            'best_quote_samples': len(quote_best_values),
            'responses': sum(1 for record in group if record['response']),
            'rfqs_with_response': sum(1 for record in group if record['response']),
            'matched_observations': matched_observations,
            'requested_observations': requested_for_cp,
            'coverage': _float(Decimal(matched_observations) / Decimal(requested_for_cp), 4) if requested_for_cp else None,
            'median_seconds': _number(_quantile_decimal(times, '0.5')) if times else None,
            'p90_seconds': float(times[max(0, (9 * len(times) + 9) // 10 - 1)]) if times else None,
            'distribution': dist_bbg,
            'distribution_bbg': dist_bbg,
            'distribution_best': dist_best,
            'distribution_premium': dist_prem,
        })
    rows.sort(key=lambda row: (row['raw_delta'] is None, _decimal(row['raw_delta']) or 0, row['cp']))

    rfq_ids = sorted(scoped_rfq_ids)
    matched_records = [record for record in records if record['raw_delta'] is not None]
    pair_records = [dict(row, comparable=bool(row['pairwise_prices']), delta=0,
                    structure_deltas=row['pairwise_prices'], structure_arrival_seconds=row['pairwise_arrivals'],
                    structure_quote_details=row['pairwise_quote_details']) for row in records]
    pairwise_info = _compute_pairwise_matrix(pair_records, sorted(all_cps))
    return {
        'rows': rows,
        'observations': records,
        'rfqs': len(rfq_ids),
        'premium_comparable': False,
        'premium_unavailable_reason': 'Select a single tenor and explicit strike pair before viewing raw historical premiums.',
        'scope': {'mode': 'historical_combined', 'tenor_scope': tenor_scope, 'band': band},
        'method': _method('historical_combined', 'equal_per_eligible_quote', f'{tenor_scope} structures and one protection width'),
        'method_note': 'Mean performance pools original eligible quotes. Trends and distributions use one average per RFQ; pairwise outcomes count each shared RFQ once. Monthly and quarterly scopes are separate.',
        'quality': {
            'rfqs_in_scope': len(rfq_ids),
            'rfqs_with_matched_data': len({record['session_id'] for record in matched_records}),
            'matched_observations': sum(record['matched_count'] for record in records),
            'requested_observations': requested_observations,
            'excluded_observations': max(0, requested_observations - sum(record['matched_count'] for record in records)),
            'status_counts': status_counts,
        },
        'pairwise': pairwise_info['matrix'],
        'overlap_matrix': pairwise_info['overlap_matrix'],
        'active_pairwise_cps': pairwise_info['active_cps'],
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
        for cp in session_cps(session, _canonical_approved(payload.get('approved_cps', {}))):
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
                    'raw_premium': row.get('raw_premium'),
                    'raw_delta': row.get('raw_delta'),
                    'detail': row.get('status'),
                })
            matched = [cell for cell in cells if cell['status'] == 'matched']
            quoted = [cell for cell in cells if cell['status'] in {'matched', 'quoted_unmatched'}]
            premium_values = [_decimal(r['raw_premium']) for r in matched]
            delta_values = [_decimal(r['raw_delta']) for r in matched]
            mean_premium, mean_delta = _average(premium_values), _average(delta_values)
            row_data = {
                'cp': cp,
                'isda_category': session_category(session, cp),
                'avg_premium': _number(mean_premium),
                'raw_avg_premium': str(mean_premium) if mean_premium is not None else None,
                'avg_delta': _number(mean_delta),
                'raw_avg_delta': str(mean_delta) if mean_delta is not None else None,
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
        complete = sorted([r for r in rows if r['complete']], key=lambda r: (_decimal(r['raw_avg_premium']) is None, _decimal(r['raw_avg_premium']) or 0, r['cp']))
        rows = sorted(rows, key=lambda r: (not r['complete'], _decimal(r['raw_avg_premium']) is None, _decimal(r['raw_avg_premium']) or 0, r['cp']))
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
