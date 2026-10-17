"""Read-only counterparty projections for interactive analysis, never RFQ edits."""
from rfq_platform.domain.counterparties import session_directory, session_cps
from rfq_platform.domain.rules import canonical_cp_name


def excluded_from_query(query):
    return frozenset(canonical_cp_name(cp) for cp in query.get('exclude_cp', []) if cp.strip())


def project_payload(payload, excluded=()):
    """Filter BEFORE best-price and rank calculations, including frozen panel rows.

    An explicitly empty snapshot is intentional: it must not fall back to the
    legacy panel when the user hides every CP. Nested quotes remain read-only.
    """
    excluded = frozenset(canonical_cp_name(cp) for cp in excluded)
    session = payload.get('session', {}) or {}
    responses = payload.get('approved_cps', {}) or {}
    if isinstance(responses, list):
        responses = {r['cp_name']: r for r in responses if r.get('cp_name')}
    return {
        **payload,
        'session': {**session, 'counterparty_snapshot': {
            cp: profile for cp, profile in session_directory(session).items()
            if canonical_cp_name(cp) not in excluded
        }},
        'approved_cps': {cp: row for cp, row in responses.items()
                         if canonical_cp_name(cp) not in excluded},
    }


def scope_metadata(payloads, excluded=()):
    """Keep the unfiltered catalogue so hidden/historical CPs can be restored."""
    names = set()
    for payload in payloads:
        responses = payload.get('approved_cps', {}) or {}
        if isinstance(responses, list):
            responses = {r['cp_name']: r for r in responses if r.get('cp_name')}
        names.update(canonical_cp_name(cp) for cp in session_cps(payload.get('session', {}), responses))
    excluded = sorted({canonical_cp_name(cp) for cp in excluded})
    return {'available_cps': sorted(names), 'excluded_cps': excluded,
            'visible_cps': sorted(names.difference(excluded)),
            'filtered': bool(names.intersection(excluded)),
            'basis': 'visible_counterparties', 'records_changed': False}


def historical_session_selection(sessions, query, *, flexible):
    """Select RFQs within a business-date range, without mixing contracts."""
    from rfq_platform.domain.time import session_activity_dates
    eligible = {sid: p for sid, p in sessions.items()
                if (p['session'].get('structure_schema_version') == 2) == flexible}
    available = [dict(session_id=sid, date=p['session']['date'],
        exercise_sequence=p['session'].get('exercise_sequence', 1), rfq_t=p['session'].get('rfq_t', ''),
        **session_activity_dates(p['session'], p.get('approved_cps', {}))) for sid, p in eligible.items()]
    raw = query.get('session_ids', [''])
    if isinstance(raw, list):
        if len(raw) != 1:
            raise ValueError('Supply one session_ids parameter')
        raw = raw[0]
    selected = [part.strip() for part in str(raw or '').split(',')] if raw else []
    if 'session_ids' in query and (not selected or any(not sid for sid in selected)):
        raise ValueError('Select at least one RFQ')
    if len(selected) > 500 or len(selected) != len(set(selected)) or set(selected) - eligible.keys():
        raise ValueError('Selected RFQs are outside the session-date range or RFQ mode')
    return ({sid: eligible[sid] for sid in selected} if selected else eligible), available, len(sessions) - len(eligible)
