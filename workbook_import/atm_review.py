"""Add-only ATM upload decisions; pricing, revisions and rollback stay shared."""
from copy import deepcopy
from decimal import Decimal

from cp_parser.normalizers import normalize_tenor
from rfq_platform.domain.rules import session_tenor_band_pairs

from .fingerprint import canonicalize
from .models import ImportFailure

SAFE_FINDINGS = {'TWO_DIGIT_YEAR', 'ASSUMED_CONTEXT', 'CP_STRIKES_DERIVED_FROM_ATM',
                 'PARTIAL_COVERAGE', 'SYNTHETIC_QUOTE', 'FORMULA_CACHE_UNVERIFIED'}
QUOTE_FIELDS = ('premium', 'premium_initial', 'premium_final', 'atm_strike',
                'lower_strike', 'swap_ref', 'quote_type', 'is_synthetic')
BENCHMARK_FIELDS = ('premium', 'atm_strike', 'lower_strike', 'swap_ref', 'valuation_at')


def _key(item):
    return normalize_tenor(item['tenor']) or item['tenor'], -abs(Decimal(str(item['band'])))


def append_payload(previous, imported):
    """Retain saved chat, review metadata, precise values and frozen scores."""
    result = deepcopy(previous)
    current, source = result['session'], imported['session']
    pairs = session_tenor_band_pairs(current)
    known = {_key(p) for p in pairs}
    additions = [p for p in source['tenor_band_pairs'] if _key(p) not in known]
    if additions:
        current['tenor_band_pairs'] = pairs + deepcopy(additions)
        for field, key in (('tenors', 'tenor'), ('bands', 'band')):
            current[field] = list(dict.fromkeys([p[key] for p in current['tenor_band_pairs']]))
    benchmarks = current.setdefault('bbg_benchmarks', {})
    keys = {_key(b) for b in previous['business']['benchmarks']}
    for key, benchmark in source['bbg_benchmarks'].items():
        if _key(benchmark) not in keys:
            benchmarks[key] = deepcopy(benchmark)
    for cp, response in imported['approved_cps'].items():
        if cp not in result['approved_cps']:
            result['approved_cps'][cp] = deepcopy(response)
        else:
            quotes = result['approved_cps'][cp]['quotes']
            known = {_key(q) for q in quotes}
            quotes.extend(deepcopy(q) for q in response['quotes'] if _key(q) not in known)
    result['business'] = deepcopy(imported['business'])
    return result


def _compatible(saved, incoming, fields):
    return all(incoming.get(field) is None or saved.get(field) == incoming[field] for field in fields)


def merge_missing(existing, incoming):
    """Preserve every saved field; append only genuinely missing records."""
    old, new = canonicalize(existing), canonicalize(incoming)
    if (old['date'] != new['date'] or old['context'] != new['context']
            or old['sent_at'].get('value') != new['sent_at'].get('value')):
        raise ImportFailure('ATM_CONFLICT', 'The RFQ date, request time or product differs from the saved RFQ.')
    merged = deepcopy(existing)
    changed = False
    for field, compare_fields in (('structures', ('delivery_start', 'delivery_end')),
                                  ('benchmarks', BENCHMARK_FIELDS)):
        known = {_key(item): item for item in old[field]}
        originals = {_key(item): item for item in incoming[field]}
        for item in new[field]:
            key = _key(item)
            if key in known:
                if not _compatible(known[key], item, compare_fields):
                    raise ImportFailure('ATM_CONFLICT', 'Some saved values differ. This RFQ is held for review.')
            else:
                merged[field].append(deepcopy(originals[key]))
                changed = True
    known = {r['cp']: r for r in old['responses']}
    originals = {r['cp']: r for r in incoming['responses']}
    destinations = {r['cp']: r for r in merged['responses']}
    for response in new['responses']:
        cp = response['cp']
        if cp not in known:
            merged['responses'].append(deepcopy(originals[cp]))
            changed = True
            continue
        if known[cp]['arrival_at'].get('value') != response['arrival_at'].get('value'):
            raise ImportFailure('ATM_CONFLICT', 'A saved response time differs. This RFQ is held for review.')
        quotes = {_key(q): q for q in known[cp]['quotes']}
        source_quotes = {_key(q): q for q in originals[cp]['quotes']}
        for quote in response['quotes']:
            key = _key(quote)
            if key in quotes:
                if not _compatible(quotes[key], quote, QUOTE_FIELDS):
                    raise ImportFailure('ATM_CONFLICT', 'Some saved prices or strikes differ. This RFQ is held for review.')
            else:
                destinations[cp]['quotes'].append(deepcopy(source_quotes[key]))
                changed = True
    return merged, changed


def automatic_atm_plan(preview, catalogue):
    summary = dict(create=0, append=0, duplicate=0, attention=0, importable=0,
                   records=0, order_rows=0, duplicate_rows=0, formula_results=0, synthetic_quotes=0)
    decisions, targets = [], {}
    confirmed = preview.get('confirm_formula_results') is True
    for candidate in preview['candidates']:
        source = candidate['snapshot']
        decision = dict(candidate_id=candidate['candidate_id'], action='skip')
        status, reason = 'attention', 'Correct the flagged source cells and upload the worksheet again.'
        findings = candidate['findings']
        codes = {f['code'] for f in findings}
        sent = source.get('sent_at', {}).get('value')
        entries = [e for e in catalogue if e['date'] == source['date'] and 'session' not in e['snapshot']]
        matches = [e for e in entries if e['snapshot'].get('sent_at', {}).get('value') == sent]
        valid = (candidate['status'] != 'blocked' and codes <= SAFE_FINDINGS and sent
                 and source.get('responses') and all(r['arrival_at'].get('value') for r in source['responses']))
        if valid:
            try:
                if len(matches) == 1 and not matches[0]['deleted']:
                    target = matches[0]
                    _, changed = merge_missing(target['snapshot'], source)
                    status = 'append' if changed else 'duplicate'
                    reason = 'Add missing records; saved values stay unchanged.' if changed else 'Already saved; no changes.'
                    if changed:
                        decision.update(action='revision', target_session_id=target['session_id'],
                            expected_target_token=target['target_token'], expected_revision_id=target['active_revision_id'],
                            expected_row_version=target['row_version'], reason='Add missing ATM workbook records only.')
                        targets.setdefault(target['session_id'], []).append(candidate)
                elif matches or any(not e['snapshot'].get('sent_at', {}).get('value') for e in entries):
                    reason = 'The saved RFQ match is uncertain. No saved data will be changed.'
                else:
                    status, reason = 'new', 'New ATM RFQ.'
                    decision.update(action='create', distinct_exercise=True,
                                    reason='New ATM worksheet with a distinct request time.')
            except (ImportFailure, ValueError, TypeError, KeyError):
                reason = 'Some saved prices, strikes or times differ. Correct the worksheet or review the saved RFQ.'
        if status in ('new', 'append'):
            decision['acknowledged_findings'] = [f['id'] for f in findings if f['requires_acknowledgement']
                and (f['code'] != 'FORMULA_CACHE_UNVERIFIED' or confirmed)]
        candidate['automatic_import'] = dict(status=status, reason=reason, decision=decision)
        decisions.append(decision)
    for candidates in targets.values():
        if len(candidates) > 1:
            for candidate in candidates:
                candidate['automatic_import'].update(status='attention', reason='Several incoming RFQs match the same saved RFQ.')
                candidate['automatic_import']['decision'].clear()
                candidate['automatic_import']['decision'].update(candidate_id=candidate['candidate_id'], action='skip')
    for candidate in preview['candidates']:
        status = candidate['automatic_import']['status']
        summary[{'new': 'create', 'append': 'append', 'duplicate': 'duplicate', 'attention': 'attention'}[status]] += 1
        summary['records'] += candidate['records']
        if status in ('new', 'append'):
            summary['importable'] += 1
            summary['formula_results'] += len({f['range'] for f in candidate['findings'] if f['code'] == 'FORMULA_CACHE_UNVERIFIED'})
            summary['synthetic_quotes'] += sum(q.get('is_synthetic', False) for r in candidate['snapshot']['responses'] for q in r['quotes'])
    return dict(decisions=decisions, summary=summary)
