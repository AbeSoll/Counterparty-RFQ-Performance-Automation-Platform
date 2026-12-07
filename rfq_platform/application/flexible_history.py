"""Read-only flexible cumulative performance and exact-economic-structure history.

Match deltas within each RFQ. Cumulative and historical means pool eligible
observations; trends, distributions and Pairwise retain RFQ samples. Never pool raw premiums from
different risks. Incomplete terms allow performance filtering only.
"""
from collections import defaultdict
from decimal import Decimal, localcontext
from statistics import median

from analytics_engine import (_apply_weighted_ranking, _average, _float, _insight_score, average_insight_scores,
                              exact_response_seconds)
from dashboard_metrics import _compute_pairwise_matrix, _distribution_stats
from rfq_platform.application.analysis_scope import project_payload, scope_metadata
from rfq_platform.application.flexible_comparison import (
    compare_structure, _canonical_quotes, _eligible_quote, _response_latencies,
)
from rfq_platform.domain.counterparties import combined_category, session_category, session_cps
from rfq_platform.domain.structures import (
    decimal_text, display_period_label, exact_sum, fingerprint, preset_months, validate_request)
from rfq_platform.domain.time import quote_request_time, recorded_arrival_seconds

VERSION = '2026.10.15.flex-history-pooled2'
NOTE = ('Mean performance pools original eligible quote deltas using each metric\'s own quote count. '
        'Trend points, distributions, median/P90 response times and Pairwise retain RFQ-level samples. '
        'Coverage and RFQ baskets can differ. This is indicative performance, not a package price. '
        'R4 weights and the best-quote-count pillar are unchanged.')
CUMULATIVE_VERSION = '2026.10.25.flex-cumulative-insight1'
CUMULATIVE_NOTE = ('Original eligible quote deltas and timed observations are pooled across the selected RFQs. '
                   'Each metric uses its own eligible observation count. This is indicative performance, not a package price. '
                   'R4 weights and the best-quote-count pillar are unchanged.')


def _exact_total(values):
    total = Decimal(0)
    for value in values:
        total = exact_sum(total, value)
    return total


def _pooled_metric(metrics, sum_key, count_key, unit=Decimal(1)):
    """Combine original sums/counts, never rounded or equal-weight RFQ means."""
    total = _exact_total(Decimal(m[sum_key]) for m in metrics)
    count = sum(m[count_key] for m in metrics)
    with localcontext() as context:
        context.prec = 100
        average = total / Decimal(count) / unit if count else None
    return average, total, count


def _catalogue(sessions):
    """Group identical terms across RFQs without claiming unknown terms comparable."""
    choices, entries = {}, {}
    for sid, payload in sorted(sessions.items()):
        session = payload['session']
        periods, structures = validate_request(session['delivery_periods'], session['requested_structures'])
        periods = {p.period_id: p for p in periods}
        entries[sid] = []
        for structure in structures:
            period = periods[structure.period_id]
            incomplete = not (period.monthly_quantities_bbl and structure.quote_basis and structure.settlement_convention)
            buy_strike = decimal_text(structure.buy_put_strike)
            sell_strike = decimal_text(structure.sell_put_strike)
            # Mar-27, Mar27 and Mar'27 are one delivery window: group by its months and show one spelling.
            period_label = display_period_label(period.label, period.delivery_months)
            legacy_key = fingerprint([period.label.replace('CAL', 'Cal'), buy_strike, sell_strike], 'rfq-history-scope-v1')
            key = fingerprint([list(period.delivery_months), period_label, buy_strike, sell_strike], 'rfq-history-scope-v2')
            quantity = period.monthly_quantities_bbl
            size = (f'{decimal_text(quantity[0])} bbl/month' if quantity and len(set(quantity)) == 1 else
                    'Variable monthly size' if quantity else 'Size unconfirmed')
            label = f'{period_label} · {structure.strike_label}' + (' Put Spread' if sell_strike is not None else '')
            if key not in choices:
                choices[key] = dict(
                    key=key,
                    legacy_keys=[legacy_key],
                    label=label,
                    period_label=period_label,
                    delivery_months=list(period.delivery_months),
                    buy_put_strike=buy_strike,
                    sell_put_strike=sell_strike,
                    quantity_label=size,
                    economic_terms=structure.economic_terms(period),
                    cross_session_comparable=not incomplete,
                    session_ids=[sid],
                    _sizes={size} if not incomplete else set(),
                    _terms={fingerprint(structure.economic_terms(period), 'rfq-econ-terms-v1')} if not incomplete else set(),
                )
            else:
                choice = choices[key]
                if legacy_key not in choice['legacy_keys']:
                    choice['legacy_keys'].append(legacy_key)
                if sid not in choice['session_ids']:
                    choice['session_ids'].append(sid)
                if incomplete:
                    choice['cross_session_comparable'] = False
                else:
                    choice['_sizes'].add(size)
                    choice['_terms'].add(fingerprint(structure.economic_terms(period), 'rfq-econ-terms-v1'))
                    if len(choice['_sizes']) > 1 or len(choice['_terms']) > 1:
                        choice['cross_session_comparable'] = False
                        if len(choice['_sizes']) > 1:
                            choice['quantity_label'] = 'Variable monthly size'
            entries[sid].append((structure, period, key, structure.economic_key(period)))
    for c in choices.values():
        c.pop('_sizes', None)
        c.pop('_terms', None)
    return sorted(choices.values(), key=lambda c: (c['delivery_months'][0][:4], len(c['delivery_months']),
                   c['delivery_months'], Decimal(c['buy_put_strike']), Decimal(c['sell_put_strike'] or '0'), c['key'])), entries


def _resolve_key(choices, structure_key):
    """Accept a bookmarked pre-merge key and map it to its merged structure."""
    if not structure_key or any(c['key'] == structure_key for c in choices):
        return structure_key
    return next((c['key'] for c in choices if structure_key in c['legacy_keys']), structure_key)


def _records(sessions, structure_key='', excluded_cps=()):
    flex = {sid: p for sid, p in sessions.items() if p.get('session', {}).get('structure_schema_version') == 2}
    choices, entries = _catalogue(flex)
    structure_key = _resolve_key(choices, structure_key)
    if structure_key and structure_key not in {c['key'] for c in choices}:
        raise ValueError('Selected structure is not in this date/session scope; choose a structure again.')
    premium_comparable = any(c['key'] == structure_key and c['cross_session_comparable'] for c in choices)
    records, session_rows, used = [], [], {}
    for sid, original in sorted(flex.items()):
        scoped = [(s, p, k, ek) for s, p, k, ek in entries[sid] if not structure_key or k == structure_key]
        if not scoped:
            continue
        used[sid] = original
        payload = project_payload(original, excluded_cps)
        session, approved = payload['session'], payload['approved_cps']
        requested_ids = {s.structure_id for s, _, _, _ in scoped}
        clean = {cp: dict(response, quotes=list(_canonical_quotes(response, requested_ids).values()))
                 for cp, response in approved.items()}
        benchmarks = {b['structure_id']: b for b in session.get('benchmarks', []) if _eligible_quote(b)}
        results = [(compare_structure(s, p, clean, benchmarks.get(s.structure_id)), k, ek) for s, p, k, ek in scoped]
        cp_metrics = {}
        for cp in session_cps(session, clean):
            details = []
            quote_times = {q['structure_id']: q.get('quoted_at')
                           for q in clean.get(cp, {}).get('quotes', [])}
            quote_rows = {q['structure_id']: q for q in clean.get(cp, {}).get('quotes', [])}
            for result, key, ek in results:
                row = next((r for r in result['leaderboard'] if r['cp_name'] == cp), None)
                if row:
                    details.append(dict(row, economic_scope_key=key, exact_key=ek, structure_id=result['structure_id']))
            bbg = [Decimal(r['delta_vs_bbg']) for r in details if r['delta_vs_bbg'] is not None]
            best = [Decimal(r['delta_vs_best']) for r in details if not r['is_sole_quote']]
            premiums = [Decimal(r['effective_net']) for r in details]
            latencies = _response_latencies(session, approved.get(cp, {}), details)
            seconds = _average(latencies)
            structure_seconds, structure_arrivals = {}, {}
            for row in details:
                requested = quote_request_time(row, session)
                duration = exact_response_seconds(requested, row.get('quoted_at'), session.get('date'))
                arrival = recorded_arrival_seconds(session.get('date'), requested, row.get('quoted_at'))
                if duration is not None:
                    structure_seconds[row['exact_key']] = float(duration)
                if arrival is not None:
                    structure_arrivals[row['exact_key']] = decimal_text(arrival)
            delta, delta_best = _average(bbg), _average(best)
            premium = _average(premiums) if premium_comparable else None
            wins = sum(r['is_best'] for r in details)
            record = dict(session_id=sid, date=session.get('date'), exercise_sequence=session.get('exercise_sequence', 1),
                cp=cp, isda_category=session_category(session, cp), source='Quoted' if details else 'Unavailable',
                comparable=delta is not None, delta=float(delta) if delta is not None else None,
                delta_bbg=float(delta) if delta is not None else None, raw_delta=decimal_text(delta),
                raw_delta_bbg=decimal_text(delta), delta_best=float(delta_best) if delta_best is not None else None,
                raw_delta_best=decimal_text(delta_best), premium=float(premium) if premium is not None else None,
                raw_premium=decimal_text(premium), seconds=float(seconds) if seconds is not None else None,
                raw_seconds=decimal_text(seconds), is_best=wins > 0,
                quoted_count=len(details), matched_count=len(bbg), requested_count=len(scoped), win_count=wins,
                competitive_count=len(best), insight_score=_insight_score(original.get('insight_ratings', {}).get(cp)),
                quote_details=details,
                # Pairwise compares only common exact structures within ONE RFQ;
                # using exact economic key ensures zero collision across custom periods.
                pairwise_prices={r['exact_key']: r['effective_net'] for r in details},
                structure_quote_details={r['exact_key']: dict(
                    premium=r['effective_net'], quoted_at=quote_times.get(r['structure_id']),
                    requested_at=quote_rows[r['structure_id']].get('requested_at'),
                    rfq_t=quote_request_time(quote_rows[r['structure_id']], session), date=session.get('date'),
                    timestamp_basis=quote_rows[r['structure_id']].get('timestamp_basis'),
                    source_lines=quote_rows[r['structure_id']].get('source_evidence', {}).get('source_lines', []),
                    source_message_id=quote_rows[r['structure_id']].get('source_message_id'),
                    review_method=quote_rows[r['structure_id']].get('review_method')) for r in details},
                structure_seconds=structure_seconds, structure_arrival_seconds=structure_arrivals)
            records.append(record)
            cp_metrics[cp] = dict(
                avg_delta_bbg=float(delta) if delta is not None else None,
                avg_delta_best=float(delta_best) if delta_best is not None else None,
                raw_avg_delta_bbg=float(delta) if delta is not None else None,
                raw_avg_delta_best=float(delta_best) if delta_best is not None else None,
                speed_minutes=float(seconds / Decimal(60)) if seconds is not None else None,
                raw_delta_bbg_sum=decimal_text(_exact_total(bbg)), bbg_quote_count=len(bbg),
                raw_delta_best_sum=decimal_text(_exact_total(best)), competitive_quote_count=len(best),
                raw_response_seconds_sum=decimal_text(_exact_total(latencies)),
                response_observation_count=len(latencies),
                quote_count=len(details),
                win_count=wins,
                requested_count=len(scoped),
                isda_category=record['isda_category'],
            )
        session_rows.append(dict(
            session_id=sid,
            date=session.get('date'),
            exercise_sequence=session.get('exercise_sequence', 1),
            structures_count=len(scoped),
            requested_structures=len(scoped),
            approved_count=len(approved),
            cp_metrics=cp_metrics,
        ))
    return records, session_rows, used, choices, entries


def calculate_flexible_cumulative(sessions, *, structure_key='', excluded_cps=(), **scope):
    excluded_cps = tuple(excluded_cps)
    records, session_rows, used, choices, entries = _records(sessions, structure_key, excluded_cps)
    structure_key = _resolve_key(choices, structure_key)
    insights = average_insight_scores(used)
    rows = []
    for cp in sorted({r['cp'] for r in records}):
        group = [r for r in records if r['cp'] == cp]
        metrics = [s['cp_metrics'][cp] for s in session_rows if cp in s['cp_metrics']]
        avg_bbg, _, bbg_count = _pooled_metric(metrics, 'raw_delta_bbg_sum', 'bbg_quote_count')
        avg_best, _, best_count = _pooled_metric(metrics, 'raw_delta_best_sum', 'competitive_quote_count')
        avg_speed, _, response_count = _pooled_metric(metrics, 'raw_response_seconds_sum', 'response_observation_count', Decimal(60))
        insight = insights.get(cp)
        quotes, requested = sum(r['quoted_count'] for r in group), sum(r['requested_count'] for r in group)
        wins = sum(r['win_count'] for r in group)
        row = dict(cp_name=cp, isda_category=combined_category(r['isda_category'] for r in group), has_activity=quotes > 0,
            sessions_participated=sum(r['quoted_count'] > 0 for r in group), total_quotes=quotes, requested_quotes=requested,
            coverage_pct=round(quotes/requested*100, 1) if requested else 0, best_quote_count=wins,
            win_rate_pct=round((wins / quotes) * 100, 1) if quotes else 0.0,
            competitive_quotes=best_count,
            avg_delta_bbg=float(avg_bbg) if avg_bbg is not None else None,
            avg_delta_best=float(avg_best) if avg_best is not None else None,
            raw_avg_delta_bbg=float(avg_bbg) if avg_bbg is not None else None,
            raw_avg_delta_best=float(avg_best) if avg_best is not None else None,
            avg_speed_minutes=float(avg_speed) if avg_speed is not None else None,
            raw_avg_speed_minutes=float(avg_speed) if avg_speed is not None else None, insight_score=_float(insight),
            bbg_quote_count=bbg_count, response_observation_count=response_count,
            bbg_rfq_count=sum(r['raw_delta'] is not None for r in group),
            best_rfq_count=sum(r['raw_delta_best'] is not None for r in group),
            synthetic_quote_count=0, synthetic_excluded_count=0,
            _metric_bbg=avg_bbg, _metric_best=avg_best, _metric_best_quotes=Decimal(wins),
            _metric_speed=avg_speed, _metric_insight=insight)
        rows.append(row)
    rankings, scoring = _apply_weighted_ranking(rows)
    market_metrics = [m for s in session_rows for m in s['cp_metrics'].values()]
    market_bbg, delta_sum, delta_count = _pooled_metric(market_metrics, 'raw_delta_bbg_sum', 'bbg_quote_count')
    market_speed, response_sum, response_count = _pooled_metric(market_metrics, 'raw_response_seconds_sum', 'response_observation_count', Decimal(60))
    return dict(scope, structure_schema_version=2, calculation_version=CUMULATIVE_VERSION, method_note=CUMULATIVE_NOTE,
        method=dict(mode='flexible_cumulative', weighting='equal_per_eligible_quote',
                    eligibility='approved_exact_structure_quotes; independent BBG, peer and timing denominators',
                    response_basis='quote_times; legacy response-level fallback only when quote times are absent'),
        **scoring, analysis_scope=scope_metadata(list(used.values()), excluded_cps), rankings=rankings,
        session_count=len(session_rows), selected_session_ids=list(used), sessions=session_rows,
        structure_choices=choices, selected_structure_key=structure_key,
        include_synthetic=False,
        performance_tier_policy={"tier_1_max": 3.0, "tier_2_max": 5.0, "lower_is_better": True},
        unknown_terms_count=sum(not c['cross_session_comparable'] for c in choices),
        summary=dict(total_sessions=len(session_rows), total_structures=sum(s['structures_count'] for s in session_rows),
            active_cps_count=sum(r['has_activity'] for r in rankings),
            avg_market_delta_bbg=float(market_bbg) if market_bbg is not None else None,
            avg_market_speed_mins=float(market_speed) if market_speed is not None else None,
            market_delta_sum=float(delta_sum), market_delta_observation_count=delta_count,
            market_speed_total_mins=float(response_sum / Decimal(60)), market_speed_observation_count=response_count,
            synthetic_quote_count=0))


def flexible_history(sessions, *, structure_key='', excluded_cps=()):
    excluded_cps = tuple(excluded_cps)
    records, session_rows, used, choices, entries = _records(sessions, structure_key, excluded_cps)
    structure_key = _resolve_key(choices, structure_key)
    rows = []
    for cp in sorted({r['cp'] for r in records}):
        group = [r for r in records if r['cp'] == cp]
        bbg = [Decimal(r['raw_delta']) for r in group if r['raw_delta'] is not None]
        best = [Decimal(r['raw_delta_best']) for r in group if r['raw_delta_best'] is not None]
        premiums = [Decimal(r['raw_premium']) for r in group if r['raw_premium'] is not None]
        metrics = [s['cp_metrics'][cp] for s in session_rows if cp in s['cp_metrics']]
        avg_bbg, bbg_sum, bbg_count = _pooled_metric(metrics, 'raw_delta_bbg_sum', 'bbg_quote_count')
        avg_best, best_sum, best_count = _pooled_metric(metrics, 'raw_delta_best_sum', 'competitive_quote_count')
        times = sorted(Decimal(r['raw_seconds']) for r in group if r['raw_seconds'] is not None)
        with localcontext() as context:
            context.prec = 100
            median_seconds = median(times) if times else None
        p90_seconds = times[(9*len(times)+9)//10-1] if times else None
        mean_premium = _average(premiums)
        rows.append(dict(cp=cp, isda_category=combined_category(r['isda_category'] for r in group),
            delta=float(avg_bbg) if avg_bbg is not None else None,
            delta_bbg=float(avg_bbg) if avg_bbg is not None else None, raw_delta=decimal_text(avg_bbg),
            delta_best=float(avg_best) if avg_best is not None else None, raw_delta_best=decimal_text(avg_best),
            raw_delta_bbg_sum=decimal_text(bbg_sum), bbg_quote_count=bbg_count,
            raw_delta_best_sum=decimal_text(best_sum), competitive_quote_count=best_count,
            mean_premium=float(mean_premium) if mean_premium is not None else None,
            raw_mean_premium=decimal_text(mean_premium),
            premium_samples=len(premiums), samples=len(bbg), best_samples=len(best),
            responses=sum(r['quoted_count'] > 0 for r in group), best_wins=sum(r['win_count'] for r in group),
            median_seconds=float(median_seconds) if median_seconds is not None else None,
            p90_seconds=float(p90_seconds) if p90_seconds is not None else None,
            raw_median_seconds=decimal_text(median_seconds), raw_p90_seconds=decimal_text(p90_seconds),
            distribution=_distribution_stats(bbg), distribution_bbg=_distribution_stats(bbg),
            distribution_best=_distribution_stats(best), distribution_premium=_distribution_stats(premiums)))
    rows.sort(key=lambda r: (r['raw_delta'] is None,
                            Decimal(r['raw_delta']) if r['raw_delta'] is not None else Decimal(0), r['cp']))
    pair_records = [dict(r, comparable=bool(r['pairwise_prices']), delta=r['delta_best'] if r['delta_best'] is not None else 0,
                         structure_deltas=r['pairwise_prices'], seconds=r.get('seconds')) for r in records]
    exact_labels = {}
    exact_details = {}
    label_schedules = defaultdict(set)
    label_quantities = defaultdict(set)
    for s_entries in entries.values():
        for s, p, k, ek in s_entries:
            label_key = (p.label, s.buy_put_strike, s.sell_put_strike)
            label_schedules[label_key].add(tuple(p.delivery_months))
            label_quantities[label_key].add(p.monthly_quantities_bbl)
    for s_entries in entries.values():
        for s, p, k, ek in s_entries:
            if ek not in exact_labels:
                try:
                    custom = tuple(preset_months(p.label)) != tuple(p.delivery_months)
                except ValueError:
                    custom = True
                label_key = (p.label, s.buy_put_strike, s.sell_put_strike)
                show_schedule = custom or len(label_schedules[label_key]) > 1
                m_str = f" ({','.join(p.delivery_months)})" if show_schedule else ""
                quantities = [decimal_text(q) for q in (p.monthly_quantities_bbl or ())]
                quantity_label = (f"{quantities[0]} bbl/month" if quantities and len(set(quantities)) == 1
                                  else "Varied monthly quantity" if quantities else "Quantity not recorded")
                q_str = f" · {quantity_label}" if len(label_quantities[label_key]) > 1 else ""
                strikes = s.strike_label
                exact_labels[ek] = f"{p.label} · {strikes}{m_str}{q_str}"
                exact_details[ek] = dict(exact_key=ek, tenor=p.label, strikes=strikes, product=s.product,
                    delivery_months=list(p.delivery_months), monthly_quantities_bbl=quantities,
                    quantity_label=quantity_label, show_schedule=show_schedule,
                    quote_basis=s.quote_basis, settlement_convention=s.settlement_convention)
    pairwise = _compute_pairwise_matrix(pair_records, [r['cp'] for r in rows], exact_labels, exact_details)
    observations = [{k: v for k, v in r.items() if k != 'insight_score'} for r in records]
    return dict(structure_schema_version=2, calculation_version=VERSION, rows=rows, observations=observations,
        history_scope=dict(rfq_type='flexible', excluded_other_type_sessions=sum(p.get('session', {}).get('structure_schema_version') != 2 for p in sessions.values())),
        rfqs=len(session_rows), structure_choices=choices, selected_structure_key=structure_key,
        premium_comparable=any(c['key'] == structure_key and c['cross_session_comparable'] for c in choices), method_note=NOTE,
        premium_unavailable_reason=('Select one structure with matching delivery schedules, quantities and confirmed terms across RFQs.'
                                    if not any(c['key'] == structure_key and c['cross_session_comparable'] for c in choices) else ''),
        scope=dict(mode='flexible_history', structure_key=structure_key),
        method=dict(mode='flexible_history', weighting='equal_per_eligible_quote',
                    observation_weighting='equal_per_rfq_after_equal_per_structure',
                    distribution_weighting='equal_per_rfq_after_equal_per_structure',
                    response_sample_unit='rfq_mean_seconds', pairwise_sample_unit='shared_rfq',
                    eligibility='approved_exact_structure_quotes; pairwise common structures within RFQ', scope=structure_key or 'performance_only'),
        quality=dict(rfqs_in_scope=len(session_rows), rows=len(records),
                     matched_observations=sum(r['matched_count'] for r in records),
                     requested_observations=sum(r['requested_count'] for r in records)),
        analysis_scope=scope_metadata(list(used.values()), excluded_cps),
        pairwise=pairwise['matrix'], overlap_matrix=pairwise['overlap_matrix'], active_pairwise_cps=pairwise['active_cps'])
