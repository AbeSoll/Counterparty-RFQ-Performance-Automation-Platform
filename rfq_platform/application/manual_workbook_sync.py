"""Pure revision planning for explicitly authorized workbook precision repair."""
from collections import defaultdict
from copy import deepcopy
from datetime import datetime
from decimal import Decimal

from rfq_platform.application.manual_price_import import record_identity, structure_identity
from rfq_platform.domain.structure_snapshot import flexible_payload


def plan_workbook_sync(records, existing, *, dataset_id, workbook_sha256, source_file, sheet, reviewed_at):
    saved = {}
    for sid, payload in existing.items():
        for cp, response in payload.get('approved_cps', {}).items():
            for q in response.get('quotes', []):
                evidence = q.get('source_evidence', {})
                if evidence.get('source_sha256') != dataset_id:
                    continue
                raw = evidence['original_record']
                key = (payload['session']['date'], raw['clip'], raw['dealer'], cp)
                if key in saved:
                    raise ValueError('Duplicate imported manual identities require review')
                saved[key] = (sid, q)
    if len(saved) != len(records):
        raise ValueError('Workbook population must exactly match the imported dataset')
    grouped = defaultdict(list)
    used = set()
    for r in records:
        key = (r['business_date'], r['clip'], r['dealer'], r['cp'])
        if key not in saved or key in used:
            raise ValueError('Workbook identities differ from the imported dataset')
        used.add(key)
        sid, q = saved[key]
        p = existing[sid]
        periods = {v['period_id']: v for v in p['session']['delivery_periods']}
        structure = next(s for s in p['session']['requested_structures'] if s['structure_id'] == q['structure_id'])
        if structure_identity(structure, periods) != record_identity(r):
            raise ValueError('Economic terms changed; workbook sync cannot alter requested structures')
        for field in ('premium_initial', 'premium_final', 'swap_ref'):
            old, new = q.get(field), r[field]
            if (old is None) != (new is None) or old is not None and Decimal(str(old)) != Decimal(new):
                raise ValueError('Quoted prices changed; explicitly review a price revision instead')
        if q.get('quote_type') != r['quote_type']:
            raise ValueError('Quote type changed; classification needs separate review')
        grouped[sid].append(r)
    plans = []
    for sid, source_rows in grouped.items():
        previous = existing[sid]
        payload = deepcopy(previous)
        changed_times, changed_mandates = 0, 0
        for r in source_rows:
            q = next(q for q in payload['approved_cps'][r['cp']]['quotes']
                if q.get('source_evidence', {}).get('source_sha256') == dataset_id
                and q['source_evidence']['original_record']['clip'] == r['clip'])
            recorded = dict(source_file=source_file, workbook_sha256=workbook_sha256, sheet=sheet,
                workbook_row=r['workbook_row'], clip=r['clip'], dealer=r['dealer'], tenor=r['original_record']['tenor'],
                quantity=r['quantity'], buy=r['buy'], sell=r['sell'], strikes=r['buy'] + ('/' + r['sell'] if r['sell'] else ''),
                product=r['product'], delivery_months=r['months'], premium_initial=r['premium_initial'],
                premium_final=r['premium_final'], swap_ref=r['swap_ref'], quote_type=r['quote_type'],
                bbg_premium=r['bbg_premium'], bbg_swap=r['bbg_swap'], valuation_at=r['valuation_at'],
                mandate_premium=r['mandate_premium'], requested_at=r['requested_at'], quoted_at=r['quoted_at'],
                response_seconds=int((datetime.fromisoformat(r['quoted_at']) - datetime.fromisoformat(r['requested_at'])).total_seconds()),
                worksheet_note=r.get('worksheet_note'))
            if q['source_evidence'].get('manual_workbook') == recorded:
                continue
            old = deepcopy(q)
            changed_times += (q.get('requested_at'), q.get('quoted_at')) != (r['requested_at'], r['quoted_at'])
            original_mandate = q['source_evidence'].get('manual_workbook', {}).get('mandate_premium')
            if 'manual_workbook' not in q['source_evidence']:
                raw_mandate = q['source_evidence']['original_record'].get('mandate_premium', '').strip()
                original_mandate = raw_mandate if raw_mandate.upper() not in ('', 'NA', 'N/A', '-') else None
            changed_mandates += ((original_mandate is None) != (r['mandate_premium'] is None) or
                original_mandate is not None and r['mandate_premium'] is not None and
                Decimal(original_mandate) != Decimal(r['mandate_premium']))
            q.update(requested_at=r['requested_at'], quoted_at=r['quoted_at'], received_at=r['quoted_at'],
                request_time_basis=r['request_time_basis'], timestamp_basis=r['timestamp_basis'])
            q['source_evidence']['manual_workbook'] = recorded
            q['edit_history'] = deepcopy(q.get('edit_history', [])) + [old]
            if q['quote_type'] == 'Order':
                q['pricing_basis'] = 'unverified_order_basis'
                q['import_notes'] = ['Order-basis record: pending review; included only in workbook reconciliation.']
            response = payload['approved_cps'][r['cp']]
            times = [v['quoted_at'] for v in response['quotes'] if v.get('quoted_at')]
            response.update(rfq_a=min(times), received_at=min(times), first_quoted_at=min(times))
        action = 'revision' if payload != previous else 'no_change'
        if action == 'revision':
            payload['session']['manual_workbook_sync'] = dict(dataset_id=dataset_id, source_file=source_file,
                workbook_sha256=workbook_sha256, sheet=sheet, records=len(source_rows), reviewed_at=reviewed_at)
            payload = flexible_payload(payload['session'], payload['approved_cps'], payload.get('insight_ratings', {}))
        plans.append(dict(action=action, session_id=sid, previous=previous, payload=payload,
            records=len(source_rows), timestamp_records_corrected=changed_times,
            mandate_records_corrected=changed_mandates))
    return plans
