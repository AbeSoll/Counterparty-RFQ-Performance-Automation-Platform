"""Exact-structure review for manual logs; no database writes or price rounding."""
from copy import deepcopy
from decimal import Decimal

from rfq_platform.application.manual_price_import import (
    SeparateRoundConflict, _log_identity, _separately_logged, holds_other_request, plan_import,
    record_identity, same_record, structure_identity)
from rfq_platform.domain.quote_review import performance_quote_eligible
from rfq_platform.domain.structure_snapshot import flexible_payload
from .models import ImportFailure
from .review import token


def flexible_entry(entry):
    return entry.get('snapshot', {}).get('session', {}).get('structure_schema_version') == 2


def entry_payload(entry):
    business = entry['snapshot']
    return flexible_payload(business['session'], business['responses'], business['insights'])


def _number(value):
    if value in (None, '', 'NA', 'N/A', '-'):
        return None
    number = Decimal(str(value))
    if not number.is_finite():
        raise ValueError('Invalid decimal')
    text = format(number, 'f')
    return (text.rstrip('0').rstrip('.') if '.' in text else text) if number else '0'


def _mapping(payload):
    session = payload['session']
    periods = {p['period_id']: p for p in session['delivery_periods']}
    mapping = {structure_identity(s, periods): s['structure_id'] for s in session['requested_structures']}
    if len(mapping) != len(session['requested_structures']):
        raise ValueError('This log cannot distinguish structures with different settlement terms')
    return mapping


def _quote_values(quote):
    evidence = quote.get('source_evidence') or {}
    original = evidence.get('manual_workbook') or evidence.get('original_record') or {}
    return dict(net=_number(quote.get('net_premium')),
                initial=_number(quote.get('premium_initial')), final=_number(quote.get('premium_final')),
                swap=_number(quote.get('swap_ref')), requested_at=quote.get('requested_at'),
                quoted_at=quote.get('quoted_at'), type=quote.get('quote_type'),
                mandate=_number(original.get('mandate_premium')))


def _benchmark_values(row):
    return dict(net=_number(row.get('net_premium')), swap=_number(row.get('swap_ref')),
                valuation_at=row.get('valuation_at'))


def _match_count(rows, payload):
    try:
        mapping = _mapping(payload)
    except ValueError:
        return 0
    count = 0
    for row in rows:
        sid = mapping.get(record_identity(row))
        quotes = payload['approved_cps'].get(row['cp'], {}).get('quotes', [])
        count += any(q['structure_id'] == sid and same_record(q, row) for q in quotes)
    return count


def _preserves_saved_records(previous, incoming):
    """Automatic additions may not replace any saved quote, term or benchmark."""
    for collection, identity in (('delivery_periods', 'period_id'), ('requested_structures', 'structure_id'),
                                 ('benchmarks', 'structure_id')):
        after = {row[identity]: row for row in incoming['session'].get(collection, [])}
        if any(after.get(row[identity]) != row for row in previous['session'].get(collection, [])):
            return False
    for cp, response in previous['approved_cps'].items():
        after = {q['structure_id']: q for q in incoming['approved_cps'].get(cp, {}).get('quotes', [])}
        if any(after.get(q['structure_id']) != q for q in response.get('quotes', [])):
            return False
    return previous['insight_ratings'] == incoming['insight_ratings']


def _only_value_updates(previous, incoming):
    """Allow changed quote/benchmark values; structures, periods and ratings must stay identical."""
    for collection, identity in (('delivery_periods', 'period_id'), ('requested_structures', 'structure_id')):
        after = {row[identity]: row for row in incoming['session'].get(collection, [])}
        if any(after.get(row[identity]) != row for row in previous['session'].get(collection, [])):
            return False
    return previous['insight_ratings'] == incoming['insight_ratings']


_CHANGE_FIELDS = (('net_premium', 'Premium'), ('swap_ref', 'Swap'), ('quoted_at', 'Quoted at'), ('quote_type', 'Quote type'))


def _same_value(old, new):
    if old in (None, '') and new in (None, ''):
        return True
    try:
        return Decimal(str(old)) == Decimal(str(new))
    except (ArithmeticError, ValueError, TypeError):
        return old == new


def _value_changes(previous, incoming, limit=60):
    """Meaningful saved-value differences (not re-stamped review metadata)."""
    session = incoming['session']
    periods = {p['period_id']: p for p in session.get('delivery_periods', [])}
    structures = {s['structure_id']: s for s in session.get('requested_structures', [])}

    def label(structure_id):
        structure = structures.get(structure_id)
        if not structure:
            return str(structure_id)
        period = periods.get(structure.get('period_id'), {})
        return f"{period.get('label') or structure.get('period_id')} {structure.get('buy_put_strike')}/{structure.get('sell_put_strike')}"

    changes = []
    for cp, response in previous['approved_cps'].items():
        after = {q['structure_id']: q for q in incoming['approved_cps'].get(cp, {}).get('quotes', [])}
        for old in response.get('quotes', []):
            new = after.get(old['structure_id'])
            if new is None:
                continue
            for field, name in _CHANGE_FIELDS:
                if not _same_value(old.get(field), new.get(field)):
                    changes.append(dict(cp=cp, structure=label(old['structure_id']), field=name,
                                        old=old.get(field), new=new.get(field)))
    saved = {b['structure_id']: b for b in previous['session'].get('benchmarks', [])}
    for new in session.get('benchmarks', []):
        old = saved.get(new['structure_id'])
        if old and not _same_value(old.get('net_premium'), new.get('net_premium')):
            changes.append(dict(cp='BBG', structure=label(new['structure_id']), field='Benchmark premium',
                                old=old.get('net_premium'), new=new.get('net_premium')))
    return changes[:limit]


def _distinct_request(rows, entries):
    """Different request AND response instants prove a new same-day round.

    Disjoint counterparties, approximate times, missing timestamps or ambiguous
    structure identities do not prove that an incoming round is new.
    """
    if not entries:
        return True
    proof = False
    for entry in entries:
        previous = entry_payload(entry)
        try:
            mapping = _mapping(previous)
        except ValueError:
            return False
        for row in rows:
            quotes = previous['approved_cps'].get(row['cp'], {}).get('quotes', [])
            for quote in quotes:
                if _separately_logged(quote, row):
                    # A request logged again under its own clip repeats the instants of the first: only the log tells them apart.
                    original = (quote.get('source_evidence') or {}).get('original_record') or {}
                    saved = _log_identity(original.get('clip'), original.get('dealer'))
                    if saved is None or saved == _log_identity(row.get('clip'), row.get('dealer')):
                        return False
                    if quote['structure_id'] == mapping.get(record_identity(row)):
                        proof = True
                    continue
                # A missing time is never "the same instant" as another missing time.
                same_request = row['requested_at'] is not None and quote.get('requested_at') == row['requested_at']
                same_response = row['quoted_at'] is not None and quote.get('quoted_at') == row['quoted_at']
                if same_request or same_response:
                    return False
                if row['requested_at'] is None and row['quoted_at'] is None:
                    # No instants to compare: only the log's own clip/dealer identity can tell rounds apart.
                    original = (quote.get('source_evidence') or {}).get('original_record') or {}
                    saved = _log_identity(original.get('clip'), original.get('dealer'))
                    if saved is None or saved == _log_identity(row.get('clip'), row.get('dealer')):
                        return False
                    if quote['structure_id'] == mapping.get(record_identity(row)):
                        proof = True
                    continue
                if quote['structure_id'] == mapping.get(record_identity(row)):
                    if not quote.get('requested_at') or not quote.get('quoted_at'):
                        return False
                    proof = True
    return proof


def automatic_manual_plan(preview, catalogue, allow_updates=False):
    """Prepare safe defaults, never write RFQs or silently correct saved data."""
    by_id = {entry['session_id']: entry for entry in catalogue}
    decisions, targets = [], {}
    summary = dict(create=0, append=0, update=0, duplicate=0, attention=0, importable=0,
                   update_details=[], allow_updates=bool(allow_updates), blank_volume_rows=0, initial_from_final_rows=0,
                   untimed_rows=0, bbg_untimed_rows=0, second_dealer_rows=0, separate_round_rows=0,
                   records=0, order_rows=0, duplicate_rows=len(preview.get('duplicate_source_rows', [])),
                   duplicate_row_details=[f"{d['workbook_row']} (same as {d['duplicate_of_row']})"
                                          for d in preview.get('duplicate_source_rows', [])][:20])
    for candidate in preview['candidates']:
        candidate.pop('changes', None)
        decision = dict(candidate_id=candidate['candidate_id'], action='skip', confirmed_order_rows=[])
        status, reason = 'attention', 'The match is uncertain. Saved data will not be changed.'
        matches = [o for o in candidate.get('target_options', []) if o['match_count'] and not o['deleted']]
        payload = None
        try:
            if len(matches) == 1:
                target = matches[0]
                previous = entry_payload(by_id[target['session_id']])
                payload, differences = proposed_payload(candidate, preview, decision, previous)
                if not differences or _preserves_saved_records(previous, payload):
                    status = 'duplicate' if not differences else 'append'
                    reason = ('Already saved; no changes.' if status == 'duplicate'
                              else 'Add missing records only; existing records stay unchanged.')
                    decision.update(action='no_change' if status == 'duplicate' else 'revision',
                        target_session_id=target['session_id'], expected_target_token=target['target_token'],
                        expected_revision_id=target['active_revision_id'], expected_row_version=target['row_version'],
                        reason='Add missing manual workbook records; preserve all saved records.')
                    targets.setdefault(target['session_id'], []).append(candidate)
                else:
                    changes = _value_changes(previous, payload)
                    if changes:
                        candidate['changes'] = changes
                    if allow_updates and changes and _only_value_updates(previous, payload):
                        status = 'update'
                        reason = (f'{len(changes)} saved {"value" if len(changes) == 1 else "values"} will be updated. '
                                  'The previous revision is kept and can be rolled back.')
                        decision.update(action='revision',
                            target_session_id=target['session_id'], expected_target_token=target['target_token'],
                            expected_revision_id=target['active_revision_id'], expected_row_version=target['row_version'],
                            reason='Operator-enabled update of changed saved values; previous revision retained.')
                        targets.setdefault(target['session_id'], []).append(candidate)
                    else:
                        reason = 'Some saved values differ. This RFQ is held for review.'
                        if changes and not allow_updates:
                            reason += ' Turn on "Update changed values" to apply them.'
            elif not matches:
                entries = [e for e in catalogue if e['date'] == candidate['snapshot']['date'] and flexible_entry(e)]
                if _distinct_request(candidate['manual_records'], entries):
                    payload, _ = proposed_payload(candidate, preview, decision)
                    status, reason = 'new', 'New RFQ.'
                    timed = all(r['requested_at'] and r['quoted_at'] for r in candidate['manual_records'])
                    separate = any(r.get('separate_request') for r in candidate['manual_records'])
                    decision.update(action='create', distinct_exercise=True,
                        reason='New manual workbook round logged again under its own clip; identified by clip and dealer.' if separate else
                        'New manual workbook round identified by explicit source request and response times.' if timed else
                        'New manual workbook round identified by its clip and dealer; some request or response times were not stated.')
        except SeparateRoundConflict:
            payload = None
            reason = ('These clips repeat quotes already saved from other clips, so they cannot be added to that RFQ. '
                      'Saved data is unchanged: roll back the earlier import of this log and import the worksheet again.')
        except (ValueError, TypeError, KeyError, ArithmeticError):
            payload = None
            reason = 'The records cannot be added safely. Review this RFQ or correct the worksheet.'
        candidate['automatic_import'] = dict(status=status, reason=reason, decision=decision)
        if payload and status in ('new', 'append', 'update'):
            pending = {(cp, q['structure_id']) for cp, r in payload['approved_cps'].items() for q in r['quotes']
                       if q.get('quote_type') == 'Order' and not performance_quote_eligible(q)}
            candidate['automatic_import']['order_rows'] = sum(
                r['quote_type'] == 'Order' and (r['cp'], _mapping(payload).get(record_identity(r))) in pending
                for r in candidate['manual_records'])
        decisions.append(decision)
    # Never pick an arbitrary winner when separate incoming rounds touch one head.
    for candidates in targets.values():
        if len(candidates) > 1:
            for candidate in candidates:
                plan = candidate['automatic_import']
                if all(c['automatic_import']['status'] == 'duplicate' for c in candidates):
                    plan['decision']['action'] = 'skip'
                else:
                    plan.update(status='attention', reason='Several incoming RFQs match the same saved RFQ. Review these together.')
                    plan['decision'].clear()
                    plan['decision'].update(candidate_id=candidate['candidate_id'], action='skip', confirmed_order_rows=[])
    for candidate in preview['candidates']:
        plan = candidate['automatic_import']
        summary[{'new': 'create', 'append': 'append', 'update': 'update', 'duplicate': 'duplicate', 'attention': 'attention'}[plan['status']]] += 1
        if plan['status'] == 'update':
            summary['update_details'].extend(candidate.get('changes', [])[:10])
        summary['records'] += len(candidate['manual_records'])
        if plan['status'] in ('new', 'append', 'update'):
            summary['importable'] += 1
            summary['blank_volume_rows'] += sum(r['quantity'] is None for r in candidate['manual_records'])
            summary['initial_from_final_rows'] += sum(bool(r.get('initial_premium_basis')) for r in candidate['manual_records'])
            summary['untimed_rows'] += sum(r['requested_at'] is None or r['quoted_at'] is None for r in candidate['manual_records'])
            summary['bbg_untimed_rows'] += sum(r['bbg_premium'] is not None and r['valuation_at'] is None for r in candidate['manual_records'])
            summary['second_dealer_rows'] += sum(bool(r.get('second_dealer')) for r in candidate['manual_records'])
            summary['separate_round_rows'] += sum(bool(r.get('separate_request')) for r in candidate['manual_records'])
            summary['order_rows'] += plan.get('order_rows', 0)
    return dict(decisions=decisions, summary=summary)


def proposed_payload(candidate, preview, decision, previous=None):
    """Merge only supplied rows; preserve other CPs, terms, ratings and benchmarks."""
    rows = candidate['manual_records']
    # A shared structure has one valuation in the operational model. Refuse a
    # log that would silently select the last of conflicting BBG inputs.
    seen = {}
    for row in rows:
        if row['bbg_premium'] is not None:
            key = record_identity(row)
            value = (row['bbg_premium'], row['bbg_swap'], row['valuation_at'])
            if key in seen and seen[key] != value:
                raise ValueError('Conflicting benchmarks for one structure; separate the refresh rounds')
            seen[key] = value
    plans = plan_import(rows, {}, source_sha256=preview['source_sha256'],
                        source_name=preview['source_name'], reviewed_at=preview.get('reviewed_at', preview['created_at']))
    if len(plans) != 1:
        raise ValueError('One candidate must represent one request round')
    incoming = plans[0]['payload']
    payload = deepcopy(previous or incoming)
    session = payload['session']
    mapping, incoming_mapping = _mapping(payload), _mapping(incoming)
    reverse = {v: k for k, v in incoming_mapping.items()}
    period_map = {(tuple(p['delivery_months']), tuple(p['monthly_quantities_bbl'] or [])): p['period_id']
                  for p in session['delivery_periods']}
    for structure in incoming['session']['requested_structures']:
        identity = reverse[structure['structure_id']]
        if identity in mapping:
            continue
        period = next(p for p in incoming['session']['delivery_periods'] if p['period_id'] == structure['period_id'])
        key = (tuple(period['delivery_months']), tuple(period['monthly_quantities_bbl'] or []))
        if key not in period_map:
            session['delivery_periods'].append(deepcopy(period))
            period_map[key] = period['period_id']
        structure = dict(structure, period_id=period_map[key])
        session['requested_structures'].append(structure)
        mapping[identity] = structure['structure_id']
    confirmed = set(decision.get('confirmed_order_rows', []))
    differences = []
    for row in rows:
        identity = record_identity(row)
        sid, source_sid = mapping[identity], incoming_mapping[identity]
        cp = row['cp']
        response = payload['approved_cps'].setdefault(cp, dict(cp_name=cp, quotes=[], source_messages=[]))
        old = next((q for q in response['quotes'] if q['structure_id'] == sid), None) if previous else None
        if old and holds_other_request(old, row):
            raise SeparateRoundConflict(f'Row {row["workbook_row"]} repeats a quote already saved from another clip')
        new = deepcopy(next(q for q in incoming['approved_cps'][cp]['quotes'] if q['structure_id'] == source_sid))
        new['structure_id'] = sid
        new['source_evidence'].update(source_id=preview['source_id'], sheet=candidate['sheet_name'], workbook_row=row['workbook_row'])
        target_structure = next(s for s in session['requested_structures'] if s['structure_id'] == sid)
        if previous and (target_structure.get('quote_basis') or target_structure.get('settlement_convention')):
            if not old or _quote_values(old) != _quote_values(new):
                raise ValueError('This log does not supply confirmed settlement terms; review changes in the RFQ quote editor')
        # Repeat uploads keep the original review, including confirmed Orders.
        if old and _quote_values(old) == _quote_values(new):
            new = deepcopy(old)
        elif old:
            # A compact log supplies the net, not replacement leg prices or
            # parser evidence. Keep fields it cannot express in the new revision.
            fresh = new
            new = deepcopy(old)
            for field in ('net_premium', 'swap_ref', 'premium_initial', 'premium_final',
                          'requested_at', 'quoted_at', 'received_at', 'request_time_basis',
                          'timestamp_basis', 'quote_type', 'review_status', 'terms_confirmed',
                          'reviewed_by', 'reviewed_at', 'review_method', 'source_message_id',
                          'source_evidence', 'import_notes'):
                new[field] = fresh.get(field)
            new['submitted_values'] = dict(net_premium=new['net_premium'],
                buy_leg_premium=new.get('buy_leg_premium'), sell_leg_premium=new.get('sell_leg_premium'))
            new['pricing_basis'] = 'unverified_order_basis' if row['quote_type'] == 'Order' else 'counterparty_quote'
        if row['quote_type'] == 'Order' and row['workbook_row'] in confirmed:
            new.update(review_status='approved', terms_confirmed=True, pricing_basis='counterparty_quote',
                       reviewed_by='local_operator', reviewed_at=preview.get('reviewed_at', preview['created_at']),
                       review_method='manual_log_explicit_cp_price_confirmation', import_notes=[])
        if old:
            before, after = _quote_values(old), _quote_values(new)
            for key in before:
                if before[key] != after[key]:
                    differences.append(dict(path=f'Row {row["workbook_row"]} / {key}', existing=before[key], incoming=after[key]))
            if performance_quote_eligible(old) != performance_quote_eligible(new):
                differences.append(dict(path=f'Row {row["workbook_row"]} / CP price confirmed',
                                        existing=performance_quote_eligible(old), incoming=performance_quote_eligible(new)))
        else:
            differences.append(dict(path=f'Row {row["workbook_row"]} / new CP record', existing=None, incoming=cp))
        response['quotes'] = [q for q in response['quotes'] if q['structure_id'] != sid] + [new]
    benchmarks = {b['structure_id']: b for b in session.get('benchmarks', [])}
    for row in incoming['session']['benchmarks']:
        sid = mapping[reverse[row['structure_id']]]
        new = dict(deepcopy(row), structure_id=sid)
        old = benchmarks.get(sid) if previous else None
        if old and _benchmark_values(old) == _benchmark_values(new):
            continue
        differences.append(dict(path=f'Benchmark / {sid}', existing=_benchmark_values(old) if old else None,
                                incoming=_benchmark_values(new)))
        benchmarks[sid] = new
    session['benchmarks'] = list(benchmarks.values())
    for response in payload['approved_cps'].values():
        times = [q['quoted_at'] for q in response['quotes'] if q.get('quoted_at')]
        if times:
            response.update(rfq_a=min(times), first_quoted_at=min(times), received_at=min(times))
        direct = sum(performance_quote_eligible(q) for q in response['quotes'])
        response['coverage'] = dict(direct_count=direct, expected_count=len(mapping), missing_count=len(mapping)-direct)
        response['review_status'] = 'approved' if direct else 'needs_review'
    if not previous or session.get('manual_price_import') or session.get('manual_log_import'):
        session['rfq_t'] = min((q['requested_at'] for r in payload['approved_cps'].values()
                                for q in r['quotes'] if q.get('requested_at')), default=session.get('rfq_t') or '')
    session['manual_log_import'] = dict(source_id=preview['source_id'], sheet=candidate['sheet_name'],
                                      source_rows=candidate['source_rows'], reviewed_at=preview['created_at'])
    return flexible_payload(session, payload['approved_cps'], payload['insight_ratings']), differences


def evaluate_manual_review(preview, catalogue, decisions=None, excluded_sheets=None):
    """Review against immutable revision heads; commit reevaluates under lock."""
    decisions = decisions or []
    by_decision = {d['candidate_id']: d for d in decisions}
    by_id = {e['session_id']: e for e in catalogue}
    dependencies, targets = {}, {}
    counts = dict(create=0, revision=0, no_change=0, skip=0, undecided=0)
    for candidate in preview['candidates']:
        rows = candidate['manual_records']
        day = candidate['snapshot']['date']
        options = []
        for entry in catalogue:
            if entry['date'] != day or not flexible_entry(entry):
                continue
            match_count = 0 if entry['deleted'] else _match_count(rows, entry_payload(entry))
            options.append({**{k: entry.get(k) for k in ('session_id', 'date', 'exercise_sequence', 'deleted',
                                                       'target_token', 'active_revision_id', 'row_version')}, 'match_count': match_count})
        candidate.update(target_options=options, diff=[], review_errors=[], acknowledgements_required=[])
        matches = [o for o in options if o['match_count'] and not o['deleted']]
        candidate['suggested_target_session_id'] = matches[0]['session_id'] if len(matches) == 1 else None
        candidate['suggested_action'] = 'revision' if len(matches) == 1 else ('create' if not matches else None)
        if len(matches) == 1:
            try:
                _, diff = proposed_payload(candidate, preview, {}, entry_payload(by_id[matches[0]['session_id']]))
                if not diff:
                    candidate['suggested_action'] = 'no_change'
            except ValueError:
                pass
        decision = by_decision.get(candidate['candidate_id'])
        candidate['decision'] = decision
        action = decision['action'] if decision else 'undecided'
        errors = candidate['review_errors']
        candidate.pop('manual_payload', None)
        if decision is None:
            errors.append('Choose an action for this RFQ round.')
        elif action != 'skip':
            if not preview.get('confirm_manual_terms'):
                errors.append('Confirm the source prices and session-date policy before importing.')
            target = by_id.get(decision.get('target_session_id'))
            previous = None
            if action == 'create':
                if matches:
                    errors.append('This round matches saved RFQs. Compare an existing RFQ or skip it; do not duplicate it.')
                if any(e['date'] == day for e in catalogue) and not (decision.get('distinct_exercise') and decision.get('reason', '').strip()):
                    errors.append('Confirm a separate round and give a reason for another RFQ on this date.')
            elif (not target or target['deleted'] or not flexible_entry(target) or target['date'] != day):
                errors.append('Select an active Flexible RFQ on the same session date.')
            else:
                targets.setdefault(target['session_id'], []).append(candidate)
                dependencies[target['session_id']] = target['target_token']
                if any(decision.get(key) != target.get(source) for key, source in (
                    ('expected_target_token', 'target_token'), ('expected_revision_id', 'active_revision_id'),
                    ('expected_row_version', 'row_version'))):
                    errors.append('This RFQ changed. Refresh matches and review again.')
                previous = entry_payload(target)
            if action == 'create' or previous is not None:
                try:
                    payload, differences = proposed_payload(candidate, preview, decision, previous)
                    candidate['manual_payload'] = payload
                    candidate['diff'] = differences if previous else []
                    if previous and not differences:
                        action = 'no_change'
                    elif previous:
                        if action == 'no_change':
                            errors.append('The records differ. Choose Create revision or Skip.')
                        if not decision.get('reason', '').strip():
                            errors.append('Give a reason for this correction.')
                    candidate['content_hash'] = token(payload['business'])
                except (ValueError, TypeError, KeyError, ArithmeticError):
                    errors.append('This round cannot be merged safely. Check its exact terms and benchmark consistency.')
        candidate['effective_action'] = action
        counts[action] += 1
    for candidates in targets.values():
        if len(candidates) > 1:
            for candidate in candidates:
                candidate['review_errors'].append('Two incoming rounds target the same RFQ. Keep them separate or skip one.')
    preview.update(decisions=decisions, excluded_sheets=[], review_errors=[], decision_counts=counts,
                   dependency_versions=dependencies,
                   catalogue_token=token([(e['session_id'], e['target_token']) for e in catalogue]),
                   ready_for_import=bool(preview['candidates']) and all(not c['review_errors'] for c in preview['candidates']), can_commit=False)
    preview['automatic_summary'] = automatic_manual_plan(preview, catalogue, preview.get('allow_updates', False))['summary']
    return preview


def validate_manual_decisions(decisions, preview):
    from .review import validate_decisions
    clean = validate_decisions(decisions, preview)
    candidates = {c['candidate_id']: c for c in preview['candidates']}
    for result, incoming in zip(clean, decisions):
        rows = incoming.get('confirmed_order_rows', [])
        allowed = {r['workbook_row'] for r in candidates[result['candidate_id']]['manual_records'] if r['quote_type'] == 'Order'}
        if (not isinstance(rows, list) or any(type(n) is not int or n not in allowed for n in rows)
                or len(set(rows)) != len(rows)):
            raise ImportFailure('INVALID_DECISION', 'Confirm only distinct Order rows in the selected round.', 400)
        result['confirmed_order_rows'] = rows
    return clean
