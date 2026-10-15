"""Append-only separation of an imported basket from an existing RFQ identity."""
from copy import deepcopy
import re

from rfq_platform.domain.structure_snapshot import flexible_payload
from rfq_platform.domain.structures import fingerprint


def plan_separation(existing, baseline, *, source_session_id, dataset_id, next_sequence):
    """Restore only imported replacements; move their complete evidence unchanged.

    The baseline is the reviewed pre-import revision, not an inferred reconstruction.
    Abort on unrelated edits in affected responses rather than overwriting them.
    """
    if not re.fullmatch(r'[0-9a-f]{64}', dataset_id or ''):
        raise ValueError('A verified manual dataset ID is required')
    source = existing.get(source_session_id)
    if not source or source['session'].get('structure_schema_version') != 2:
        raise ValueError('Source must be an existing Flexible RFQ')
    marker = source['session'].get('manual_import_separation', {})
    if marker.get('source_sha256') == dataset_id:
        destination = existing.get(marker.get('destination_session_id'))
        if not destination or destination['session'].get('manual_price_import', {}).get('group_sha256') != marker['group_sha256']:
            raise ValueError('Separated destination is missing or changed; review required')
        moved = {cp: [q for q in r['quotes'] if q.get('source_evidence', {}).get('source_sha256') == dataset_id]
                 for cp, r in destination['approved_cps'].items()}
        if (sum(map(len, moved.values())) != marker['records'] or
                fingerprint(moved, 'manual-separation-v1') != marker['quotes_sha256'] or
                any(q.get('source_evidence', {}).get('source_sha256') == dataset_id
                    for r in source['approved_cps'].values() for q in r['quotes'])):
            raise ValueError('Separated record population changed; review required')
        return [dict(action='no_change', session_id=source_session_id, records=marker['records']),
                dict(action='no_change', session_id=marker['destination_session_id'], records=marker['records'])]
    if baseline['session'].get('session_id') != source_session_id:
        raise ValueError('Baseline belongs to a different RFQ')
    for key in set(source['session']) | set(baseline['session']):
        if key not in {'manual_price_import', 'manual_workbook_sync'} and source['session'].get(key) != baseline['session'].get(key):
            raise ValueError('Source session terms changed after import; review required')
    meta = source['session'].get('manual_price_import', {})
    if meta.get('source_sha256') != dataset_id:
        raise ValueError('Source RFQ does not contain the selected manual import')
    moved = {cp: deepcopy([q for q in r['quotes'] if q.get('source_evidence', {}).get('source_sha256') == dataset_id])
             for cp, r in source['approved_cps'].items()}
    moved = {cp: quotes for cp, quotes in moved.items() if quotes}
    count = sum(map(len, moved.values()))
    if not count or count != meta['records'] or any(not q.get('source_evidence', {}).get('manual_workbook') for qs in moved.values() for q in qs):
        raise ValueError('A complete reconciled manual basket is required')
    if type(next_sequence) is not int or next_sequence < 1:
        raise ValueError('Destination sequence must be a positive integer')
    destination_id = source['session']['date'].replace('-', '') + f'-{next_sequence:02d}'
    if destination_id in existing:
        raise ValueError('Destination RFQ already exists; rerun the plan')
    restored = deepcopy(source['approved_cps'])
    responses = {}
    changed_headers = {'quotes', 'source_messages', 'coverage', 'rfq_a', 'received_at', 'first_quoted_at', 'raw_text', 'review_status'}
    for cp, quotes in moved.items():
        old = baseline['approved_cps'].get(cp)
        current = source['approved_cps'][cp]
        expected_time = min(q['quoted_at'] for q in current['quotes'] if q.get('quoted_at'))
        if any(current.get(field) != expected_time for field in ('rfq_a', 'received_at', 'first_quoted_at')):
            raise ValueError('Response timestamp changed after import; review required')
        for quote in quotes:
            recorded = quote['source_evidence']['manual_workbook']
            if any(quote.get(field) != recorded.get(field) for field in ('requested_at', 'quoted_at')):
                raise ValueError('Recorded quote timestamp changed after reconciliation; review required')
        if not old:
            raise ValueError('Affected original response is missing from the baseline')
        ids = {q['structure_id'] for q in quotes}
        if {q['structure_id'] for q in old['quotes']} != {q['structure_id'] for q in current['quotes']}:
            raise ValueError('Affected response population changed; review required')
        if ([q for q in old['quotes'] if q['structure_id'] not in ids] !=
                [q for q in current['quotes'] if q['structure_id'] not in ids]):
            raise ValueError('Unrelated quotes changed in an affected response')
        if any(current.get(k) != old.get(k) for k in set(current) | set(old) if k not in changed_headers):
            raise ValueError('Unrelated response fields changed; review required')
        baseline_messages = old.get('source_messages', [])
        retained_messages = [m for m in current.get('source_messages', []) if m.get('source_sha256') != dataset_id]
        if retained_messages != baseline_messages:
            raise ValueError('Unrelated source messages changed; review required')
        restored[cp] = deepcopy(old)
        response = deepcopy(current)
        times = [q['quoted_at'] for q in quotes]
        response.update(quotes=quotes, rfq_a=min(times), first_quoted_at=min(times), received_at=min(times),
                        source_messages=[deepcopy(m) for m in current.get('source_messages', []) if m.get('source_sha256') == dataset_id])
        approved = sum(q.get('review_status') == 'approved' and q.get('quote_type') != 'Order' for q in quotes)
        response['review_status'] = 'approved' if approved else 'needs_review'
        responses[cp] = response
    structure_ids = {q['structure_id'] for qs in moved.values() for q in qs}
    dest = deepcopy(source['session'])
    dest.update(session_id=destination_id, exercise_sequence=next_sequence, workflow_status='pricing',
                rfq_t=min(q['requested_at'] for qs in moved.values() for q in qs),
                requested_structures=[s for s in dest['requested_structures'] if s['structure_id'] in structure_ids],
                benchmarks=[b for b in dest['benchmarks'] if b.get('source_evidence', {}).get('source_sha256') == dataset_id])
    period_ids = {s['period_id'] for s in dest['requested_structures']}
    dest['delivery_periods'] = [p for p in dest['delivery_periods'] if p['period_id'] in period_ids]
    dest['counterparty_snapshot'] = {cp: dest['counterparty_snapshot'][cp] for cp in moved}
    dest['manual_price_import']['split_from_session_id'] = source_session_id
    for response in responses.values():
        direct = sum(q.get('review_status') == 'approved' and q.get('quote_type') != 'Order' for q in response['quotes'])
        response['coverage'] = dict(direct_count=direct, expected_count=len(structure_ids), missing_count=len(structure_ids)-direct)
    restored_session = deepcopy(source['session'])
    restored_session.pop('manual_price_import', None)
    restored_session.pop('manual_workbook_sync', None)
    restored_session['manual_import_separation'] = dict(source_sha256=dataset_id,
        destination_session_id=destination_id, group_sha256=meta['group_sha256'], records=count,
        baseline_revision_id=baseline['active_revision_id'], quotes_sha256=fingerprint(moved, 'manual-separation-v1'))
    return [dict(action='revision', session_id=source_session_id, previous=source, records=count,
                 payload=flexible_payload(restored_session, restored, source.get('insight_ratings', {}))),
            dict(action='create', session_id=destination_id, previous=None, records=count, preserve_frozen_panel=True,
                 payload=flexible_payload(dest, responses, {}))]
