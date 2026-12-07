"""Read-only Excel-record population; never changes approval or RFQ weighting."""
from collections import defaultdict
from copy import deepcopy
from decimal import Decimal
import re

from rfq_platform.application.analysis_scope import scope_metadata
from rfq_platform.domain.structures import decimal_text


def manual_datasets(sessions):
    choices = {}
    for payload in sessions.values():
        for response in payload.get('approved_cps', {}).values():
            for q in response.get('quotes', []):
                evidence = q.get('source_evidence', {})
                record = evidence.get('manual_workbook')
                source = evidence.get('source_sha256')
                if not record or not re.fullmatch(r'[0-9a-f]{64}', source or ''):
                    continue
                item = choices.setdefault(source, dict(source_sha256=source,
                    source_file=record['source_file'], sheet=record['sheet'], records=0))
                item['records'] += 1
    return sorted(choices.values(), key=lambda r: (r['source_file'], r['source_sha256']))


def _mean(values):
    return decimal_text(sum(values, Decimal(0)) / len(values)) if values else None


def reconcile_records(sessions, source_sha256, *, excluded_cps=()):
    """Source-only prices/benchmarks, quote-weighted means, recorded Order basis.

    This is a workbook reconciliation, NOT an executable-price leaderboard or
    a replacement for equal-per-RFQ performance. Missing BBG stays missing.
    """
    choices = manual_datasets(sessions)
    if source_sha256 not in {r['source_sha256'] for r in choices}:
        raise ValueError('Recorded workbook dataset is unavailable in this RFQ/date scope')
    excluded = set(excluded_cps)
    records, seen = [], set()
    for sid, payload in sessions.items():
        if payload.get('session', {}).get('structure_schema_version') != 2:
            continue
        for cp, response in payload.get('approved_cps', {}).items():
            if cp in excluded:
                continue
            for q in response.get('quotes', []):
                evidence = q.get('source_evidence', {})
                saved = evidence.get('manual_workbook')
                if evidence.get('source_sha256') != source_sha256 or not saved:
                    continue
                identity = (saved['workbook_sha256'], saved['sheet'], saved['workbook_row'])
                if identity in seen:
                    raise ValueError('Duplicate workbook records require review')
                seen.add(identity)
                r = deepcopy(saved)
                r.update(session_id=sid, date=payload['session']['date'], cp=cp,
                    review_status=q.get('review_status'), quote_type=q.get('quote_type', saved['quote_type']))
                records.append(r)
    baskets = defaultdict(list)
    for r in records:
        economic = (r['product'], tuple(r['delivery_months']), r['buy'], r['sell'], r['quantity'])
        baskets[(r['date'], r['dealer'], r['clip'], economic)].append(r)
    for basket in baskets.values():
        best = min(Decimal(r['premium_final']) for r in basket)
        for r in basket:
            final = Decimal(r['premium_final'])
            r.update(delta_vs_best=decimal_text(final-best),
                delta_vs_bbg=decimal_text(final-Decimal(r['bbg_premium'])) if r['bbg_premium'] is not None else None,
                delta_vs_mandate=decimal_text(final-Decimal(r['mandate_premium'])) if r['mandate_premium'] is not None else None,
                elasticity=decimal_text(final-Decimal(r['premium_initial'])))
    records.sort(key=lambda r: (r['workbook_row'], r['cp']))
    rows = []
    for cp in sorted({r['cp'] for r in records}):
        group = [r for r in records if r['cp'] == cp]
        rows.append(dict(cp=cp, quote_count=len(group),
            best_quote_count=sum(Decimal(r['delta_vs_best']) == 0 for r in group),
            mean_vs_bbg=_mean([Decimal(r['delta_vs_bbg']) for r in group if r['delta_vs_bbg'] is not None]),
            mean_vs_best=_mean([Decimal(r['delta_vs_best']) for r in group]),
            mean_response_seconds=_mean([Decimal(str(r['response_seconds'])) for r in group if r['response_seconds'] is not None])))
    for row in rows:
        row['rank_vs_best'] = 1 + sum(Decimal(other['mean_vs_best']) < Decimal(row['mean_vs_best']) for other in rows)
    choice = next(c for c in choices if c['source_sha256'] == source_sha256)
    return dict(mode='manual_reconciliation', structure_schema_version=2, status='ready' if records else 'empty',
        source_sha256=source_sha256, source_file=choice['source_file'], sheet=choice['sheet'],
        rows=rows, records=records, record_count=len(records), rfqs=len({r['session_id'] for r in records}),
        order_basis_records=sum(r['quote_type'] == 'Order' for r in records),
        manual_datasets=choices, analysis_scope=scope_metadata(list(sessions.values()), excluded),
        method=dict(mode='manual_reconciliation', weighting='equal_per_record',
            eligibility='recorded_workbook_population_including_unverified_order_basis', scope=source_sha256),
        method_note='Workbook record reconciliation only. Quotes may arrive at different times. '
            'Order-basis records remain pending; RFQ performance and approvals are unchanged.')
