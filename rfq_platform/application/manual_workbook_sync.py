"""Pure revision planning for explicitly authorized workbook precision repair."""
from collections import defaultdict
from copy import deepcopy
from datetime import datetime
from decimal import Decimal

from rfq_platform.application.manual_price_import import record_identity, structure_identity
from rfq_platform.domain.structure_snapshot import flexible_payload
from rfq_platform.domain.quote_review import performance_quote_eligible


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
                response_seconds=(int((datetime.fromisoformat(r['quoted_at']) - datetime.fromisoformat(r['requested_at'])).total_seconds())
                    if r['quoted_at'] and r['requested_at'] else None),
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
            if q['quote_type'] == 'Order' and not performance_quote_eligible(q):
                q['pricing_basis'] = 'unverified_order_basis'
                q['import_notes'] = ['Order-basis record: pending review; included only in workbook reconciliation.']
            response = payload['approved_cps'][r['cp']]
            times = [v['quoted_at'] for v in response['quotes'] if v.get('quoted_at')]
            if times:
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


def plan_cp_price_confirmation(records, existing, *, dataset_id, confirmed_rows,
        workbook_sha256, source_file, sheet, reviewer, reviewed_at):
    """Confirm selected, source-matched Order prices without changing economics.

    This is an explicit review, not a general import or an Order auto-approval.
    Whole-source validation prevents confirming a stale or partial workbook.
    """
    if (not isinstance(confirmed_rows, (list, tuple)) or not confirmed_rows
            or any(type(n) is not int for n in confirmed_rows)
            or len(set(confirmed_rows)) != len(confirmed_rows)):
        raise ValueError('Select distinct workbook rows for CP price confirmation')
    stamp = datetime.fromisoformat(reviewed_at)
    if not isinstance(reviewer, str) or not reviewer.strip() or stamp.tzinfo is None:
        raise ValueError('Confirmation requires a reviewer and timezone-aware review time')
    # Reuse the existing all-record identity, exact price and terms guards.
    validation = plan_workbook_sync(records, existing, dataset_id=dataset_id,
        workbook_sha256=workbook_sha256, source_file=source_file, sheet=sheet, reviewed_at=reviewed_at)
    if any(p['timestamp_records_corrected'] for p in validation):
        raise ValueError('Quote timestamps changed; reconcile them before CP price confirmation')
    wanted = set(confirmed_rows)
    chosen = [r for r in records if r['workbook_row'] in wanted]
    if len(chosen) != len(wanted) or any(r['quote_type'].lower() != 'order' for r in chosen):
        raise ValueError('Selected rows must be recorded Order prices in the reviewed workbook')
    plans = {}
    for r in chosen:
        matches = [(sid, q) for sid, p in existing.items()
            if p['session']['date'] == r['business_date']
            for q in p.get('approved_cps', {}).get(r['cp'], {}).get('quotes', [])
            if q.get('source_evidence', {}).get('source_sha256') == dataset_id
            and q['source_evidence']['original_record']['clip'] == r['clip']
            and q['source_evidence']['original_record']['dealer'] == r['dealer']]
        if len(matches) != 1:
            raise ValueError('CP price identity is absent or ambiguous')
        sid, quote = matches[0]
        if quote.get('review_status') == 'rejected' or quote.get('is_synthetic'):
            raise ValueError('Rejected or synthetic records need a separate review')
        if quote.get('pricing_basis') in ('front_office_target', 'executed_trade'):
            raise ValueError('Targets and executed trades cannot be confirmed as CP quotes')
        if quote.get('net_premium') is None or Decimal(str(quote['net_premium'])) != Decimal(r['premium_final']):
            raise ValueError('Saved net price differs from the reviewed CP record')
        if any(quote.get(field) != r[field] for field in ('requested_at', 'quoted_at')):
            raise ValueError('Saved quote timestamps differ from the reviewed CP record')
        confirmation = dict(workbook_sha256=workbook_sha256, source_file=source_file,
            sheet=sheet, workbook_row=r['workbook_row'], basis='confirmed_cp_quote')
        prior = quote.get('source_evidence', {}).get('cp_price_confirmation')
        same = prior and all(prior.get(k) == v for k, v in confirmation.items())
        if same and performance_quote_eligible(quote):
            continue
        if sid not in plans:
            plans[sid] = dict(action='revision', session_id=sid, previous=existing[sid],
                payload=deepcopy(existing[sid]), records=0)
        plan = plans[sid]
        response = plan['payload']['approved_cps'][r['cp']]
        updated = next(q for q in response['quotes'] if q['structure_id'] == quote['structure_id'])
        updated.setdefault('edit_history', []).append(deepcopy(quote))
        updated.update(review_status='approved', terms_confirmed=True, pricing_basis='confirmed_cp_quote',
            reviewed_by=reviewer.strip(), reviewed_at=reviewed_at, review_method='manual_cp_price_confirmation',
            review_reason='User confirmed the recorded price is a counterparty quotation, not an FO target or trade.',
            import_notes=['Recorded CP price explicitly confirmed; original quote type retained.'])
        updated['source_evidence']['cp_price_confirmation'] = dict(confirmation,
            reviewed_by=reviewer.strip(), reviewed_at=reviewed_at)
        count = sum(performance_quote_eligible(q) for q in response['quotes'])
        expected = len(plan['payload']['session']['requested_structures'])
        response.update(review_status='approved' if count else 'needs_review',
            coverage=dict(direct_count=count, expected_count=expected, missing_count=expected-count))
        plan['records'] += 1
    for plan in plans.values():
        p = plan['payload']
        plan['payload'] = flexible_payload(p['session'], p['approved_cps'], p.get('insight_ratings', {}))
    return list(plans.values())
