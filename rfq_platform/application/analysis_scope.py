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
