"""Reviewed manual TSV records -> exact-structure RFQs, without calendar-date loss.

The input date is a confirmed session/shift date. Clock-only entries before the
explicit import cutoff belong to its following calendar day. Explicit dates are
never moved. Orders are retained for review, never promoted to CP quotations.
"""
from collections import defaultdict
from copy import deepcopy
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from itertools import count
import re

from rfq_platform.domain.rules import canonical_cp_name
from rfq_platform.domain.structures import (
    OUTRIGHT_PUT, PRODUCT, decimal_text, decimal_value, display_period_label, fingerprint,
    preset_months, requested_structure,
)
from rfq_platform.domain.structure_snapshot import flexible_payload
from rfq_platform.domain.quote_review import performance_quote_eligible
from rfq_platform.domain.time import MYT, normalize_valuation_timestamp

VERSION = 'manual-price-tsv-v1'
FIELDS = ('clip', 'dealer', 'session_date', 'mandate_strike', 'tenor',
          'volume_per_month', 'mandate_premium', 'strikes', 'bbg_premium',
          'bbg_swap', 'bbg_time', 'cp', 'premium_initial', 'premium_final',
          'swap_ref', 'quote_type', 'rfq_t', 'rfq_a')


def _number(value, field, *, optional=False):
    text = str(value).strip()
    if optional and text.upper() in ('', 'NA', 'N/A', 'NONE', 'NON', '-'):
        return None
    number = decimal_value(text, field)
    if number < 0:
        raise ValueError(f'{field} cannot be negative')
    return decimal_text(number)


def _blank(raw):
    """A cell the operator left empty (or marked not-available): recorded as missing, never invented."""
    return str(raw).strip().upper() in ('', 'NA', 'N/A', 'NONE', '-')


def _dated(raw, business_day, cutoff):
    text = str(raw).strip()
    if re.fullmatch(r'\d{2}:\d{2}(?::\d{2})?', text):
        clock = time.fromisoformat(text)
        actual_day = business_day + timedelta(days=int(clock < cutoff))
        return datetime.combine(actual_day, clock, MYT).isoformat(), 'shift_date_clock_cutoff_MYT'
    return normalize_valuation_timestamp(text, 'MYT'), 'explicit_source_datetime_MYT'


def _dated_field(raw, business_day, cutoff, label):
    """Like _dated, but name the column so operators know which cell to fix."""
    try:
        return _dated(raw, business_day, cutoff)
    except ValueError as exc:
        raise ValueError(f'{label} must be a valid time or date and time. {exc}') from None


def parse_manual_records(text, *, year, early_morning_cutoff='05:00:00'):
    """Strict 18-column parsing; inherit the worksheet's merged request context."""
    cutoff = time.fromisoformat(early_morning_cutoff)
    if cutoff > time(8):
        raise ValueError('Early-morning cutoff must not exceed 08:00 MYT')
    if type(year) is not int or not 2000 <= year <= 2099:
        raise ValueError('Supply the explicit record year')
    records, context = [], None
    for line_number, line in enumerate(text.splitlines(), 1):
        if not line.strip() or line.lstrip().startswith(('Clip\t', 'Mandate\t')):
            continue
        columns = line.split('\t')
        if len(columns) != len(FIELDS):
            # The top, merged category header is not a record.
            if not records and 'Mandate' in line and 'BBG' in line:
                continue
            raise ValueError(f'Line {line_number}: expected exactly 18 tab-separated fields')
        if columns[0].strip():
            context = columns[:11]
        elif context is None or any(v.strip() for v in columns[:11]):
            raise ValueError(f'Line {line_number}: invalid inherited request context')
        row = dict(zip(FIELDS, [*context, *columns[11:]]))
        try:
            raw_day = row['session_date'].strip()
            business_day = (date.fromisoformat(raw_day) if re.fullmatch(r'\d{4}-\d{2}-\d{2}', raw_day)
                            else datetime.strptime(raw_day + f'-{year}', '%d-%b-%Y').date())
            if business_day.year != year:
                raise ValueError('Session date conflicts with the supplied year')
            cp = canonical_cp_name(row['cp'])
            if not cp:
                raise ValueError('Counterparty is required')
            qty_text = row['volume_per_month'].strip()
            if not qty_text:
                # Volume not stated in the record: keep it empty; never invent a quantity.
                quantity = None
            else:
                qty_match = re.fullmatch(r'(\d+(?:\.\d+)?)([kK]?)', qty_text)
                if not qty_match:
                    raise ValueError('Volume/Mo must be an explicit positive monthly quantity')
                quantity = Decimal(qty_match[1]) * (1000 if qty_match[2] else 1)
                if quantity <= 0:
                    raise ValueError('Volume/Mo must be positive')
            strikes = row['strikes'].strip().split('/')
            if len(strikes) not in (1, 2):
                raise ValueError('Expected bought strike or explicit buy/sell strikes')
            buy = decimal_text(decimal_value(strikes[0], 'bought strike', positive=True))
            sell = decimal_text(decimal_value(strikes[1], 'sold strike', positive=True)) if len(strikes) == 2 else None
            if sell is not None and Decimal(buy) <= Decimal(sell):
                raise ValueError('Bought strike must be above sold strike')
            months = list(preset_months(row['tenor']))
            times, bad_times = {}, []
            for key, label in (('rfq_t', 'RFQ.T'), ('rfq_a', 'RFQ.A')):
                if _blank(row[key]):
                    # Not stated in the log: stays empty; no response time is derived from it.
                    times[key] = (None, None)
                    continue
                try:
                    times[key] = _dated(row[key], business_day, cutoff)
                except ValueError:
                    bad_times.append(label)
            if bad_times:
                raise ValueError(' and '.join(bad_times) + ' must be a valid time or date and time')
            (sent, sent_basis), (arrived, arrival_basis) = times['rfq_t'], times['rfq_a']
            # A late request may cross midnight after the configured cutoff's
            # following-day band, but a small negative clock delta is not a day.
            if sent and arrived and datetime.fromisoformat(arrived) < datetime.fromisoformat(sent):
                raise ValueError('RFQ.A precedes RFQ.T; confirm the actual dates')
            kind = row['quote_type'].strip()
            if kind not in ('Indic', 'Live', 'Order'):
                raise ValueError('Quote type must be Indic, Live or Order')
            benchmark = _number(row['bbg_premium'], 'BBG premium', optional=True)
            # A BBG premium without a BBG Time is kept as stated; it is held for review, not ranked.
            valuation, valuation_basis = ((None, None) if benchmark is None or _blank(row['bbg_time']) else
                _dated_field(row['bbg_time'], business_day, cutoff, 'BBG Time'))
            premium_final = _number(row['premium_final'], 'final premium')
            premium_initial = _number(row['premium_initial'], 'initial premium', optional=True)
            initial_basis = {}
            if premium_initial is None:
                # Pricing is taken from Prem.Fin; a blank Prem.Init is not revised, so it equals Prem.Fin.
                premium_initial, initial_basis = premium_final, dict(initial_premium_basis='final_premium_used')
            records.append(dict(
                source_line=line_number, original_record=row, **initial_basis, business_date=business_day.isoformat(),
                clip=row['clip'].strip(), cp=cp, dealer=row['dealer'].strip(),
                months=months, quantity=None if quantity is None else decimal_text(quantity), buy=buy, sell=sell,
                product=OUTRIGHT_PUT if sell is None else PRODUCT,
                requested_at=sent, quoted_at=arrived, request_time_basis=sent_basis,
                timestamp_basis=arrival_basis, quote_type=kind,
                premium_initial=premium_initial, premium_final=premium_final,
                swap_ref=_number(row['swap_ref'], 'CP swap reference', optional=True),
                mandate_premium=_number(row['mandate_premium'], 'mandate premium', optional=True),
                bbg_premium=benchmark, bbg_swap=_number(row['bbg_swap'], 'BBG swap reference', optional=True),
                valuation_at=valuation, valuation_time_basis=valuation_basis))
        except (ValueError, TypeError) as exc:
            raise ValueError(f'Line {line_number}: {exc}') from None
    if not records:
        raise ValueError('No manual price records found')
    return records


class DuplicateRoundError(ValueError):
    """One request round would hold the same CP/structure twice; carries the offending rows and clips."""

    def __init__(self, found):
        super().__init__('A request round contains duplicate CP/structures; review before importing')
        found = sorted(set(found), key=lambda item: (item[0], str(item[1])))
        self.rows = [row for row, _ in found]
        self.clips = sorted({clip for _, clip in found}, key=lambda c: (not str(c).isdigit(), int(c) if str(c).isdigit() else 0, str(c)))


class SeparateRoundConflict(ValueError):
    """A separately logged request would land on a quote slot another logged request already holds."""


class _Round:
    """Clips accepted into one request round; ``keys`` maps (cp, structure) to the row that fills it."""
    __slots__ = ('order', 'rows', 'keys', 'anchors', 'separate')

    def __init__(self, order):
        self.order, self.rows, self.keys, self.anchors, self.separate = order, [], {}, set(), False

    def add(self, rows, keys, anchors):
        self.rows.extend(rows)
        self.keys.update(keys)
        self.anchors |= anchors


def repeat_signature(row):
    """What a logged quote says, apart from where in the log it was written (clip, dealer, row)."""
    ignored = ('workbook_row', 'source_line', 'original_record', 'clip', 'dealer', 'second_dealer', 'separate_request')
    body = {k: v for k, v in row.items() if k not in ignored}
    body['mandate_strike'] = (row.get('original_record') or {}).get('mandate_strike')
    return fingerprint(body, VERSION)


def _reference(row):
    return row.get('workbook_row', row['source_line']), row['clip']


def group_records(records):
    """Build request rounds from worksheet clips.

    Clips that share a counterparty request instant are one round. When a later clip would put the same
    counterparty/structure into that round again, with the same values, it is another request that was
    logged under its own clip: it becomes its own round. Every round with such a twin is marked
    ``separate_request``, so saved data is matched by clip rather than by time. The same counterparty/structure with different values at one
    request instant stays an error, because one request cannot hold two answers.
    """
    clips = defaultdict(list)
    for row in records:
        clips[(row['business_date'], row['clip'])].append(row)
    rounds, by_anchor, created = [], defaultdict(list), count()
    for rows in sorted(clips.values(), key=lambda rs: min(r['source_line'] for r in rs)):
        keys = {}
        for r in rows:
            keys.setdefault((r['cp'], record_identity(r)), []).append(r)
        if any(len(v) > 1 for v in keys.values()):
            raise DuplicateRoundError(_reference(r) for v in keys.values() if len(v) > 1 for r in v)
        keys = {k: v[0] for k, v in keys.items()}
        anchors = {(r['business_date'], r['cp'], r['requested_at']) for r in rows if r['requested_at'] is not None}
        candidates = sorted({id(rd): rd for a in anchors for rd in by_anchor[a]}.values(), key=lambda rd: rd.order)
        target, repeated = None, False
        for rd in candidates:
            shared = rd.keys.keys() & keys.keys()
            if shared:
                if any(repeat_signature(rd.keys[k]) != repeat_signature(keys[k]) for k in shared):
                    raise DuplicateRoundError(_reference(r) for k in shared for r in (rd.keys[k], keys[k]))
                repeated = rd.separate = True
            elif target is None:
                target = rd
            elif not target.keys.keys() & rd.keys.keys():
                target.add(rd.rows, rd.keys, rd.anchors)
                target.separate |= rd.separate
                rounds.remove(rd)
                for a in rd.anchors:
                    by_anchor[a] = [target if x is rd else x for x in by_anchor[a]]
        if target is None:
            target = _Round(next(created))
            rounds.append(target)
        target.separate |= repeated
        target.add(rows, keys, anchors)
        for a in anchors:
            if target not in by_anchor[a]:
                by_anchor[a].append(target)
    result = []
    for rd in rounds:
        rows = sorted(rd.rows, key=lambda r: r['source_line'])
        result.append([dict(r, separate_request=True) for r in rows] if rd.separate else rows)
    return sorted(result, key=lambda rs: (rs[0]['business_date'], min((r['requested_at'] or '' for r in rs)), rs[0]['source_line']))


def record_identity(row):
    return (row['product'], tuple(row['months']), row['buy'], row['sell'],
            None if row['quantity'] is None else tuple([row['quantity']] * len(row['months'])))


def structure_identity(structure, periods):
    s = requested_structure(structure)
    p = periods[s.period_id]
    quantities = p.get('monthly_quantities_bbl')
    return (s.product, tuple(p['delivery_months']), decimal_text(s.buy_put_strike),
            decimal_text(s.sell_put_strike), None if quantities is None else
            tuple(decimal_text(Decimal(q)) for q in quantities))


def _log_identity(clip, dealer):
    clip, dealer = str(clip or '').strip(), str(dealer or '').strip()
    return (clip, dealer) if clip and dealer else None


def _separately_logged(quote, row):
    """Either side comes from a request that repeats another clip's quotes, so only the clip can tell them apart."""
    return bool(row.get('separate_request') or (quote.get('source_evidence') or {}).get('separate_request'))


def same_record(quote, row, field='requested_at'):
    """Does a saved quote come from the same logged request as an incoming record?

    Two stated instants decide it. When either side has no time, or either side is a request logged again
    under its own clip, the log's own identity (clip number and dealer, for the same date/CP/structure)
    decides it; a missing time never equals another missing time.
    """
    wanted, saved = row.get(field), quote.get(field)
    if wanted and saved and not _separately_logged(quote, row):
        return wanted == saved
    original = (quote.get('source_evidence') or {}).get('original_record') or {}
    incoming = _log_identity(row.get('clip'), row.get('dealer'))
    return incoming is not None and incoming == _log_identity(original.get('clip'), original.get('dealer'))


def holds_other_request(quote, row):
    """A saved quote from another logged request already fills the slot this separately logged row needs."""
    return _separately_logged(quote, row) and not same_record(quote, row)


def plan_import(records, existing, *, source_sha256, source_name='datas.txt', reviewed_at, sequence_floor=None):
    """Return validated new snapshots/revisions. Never guess a conflicting target."""
    groups = group_records(records)
    next_sequence = defaultdict(lambda: 1)
    next_sequence.update(sequence_floor or {})
    for payload in existing.values():
        s = payload['session']
        next_sequence[s['date']] = max(next_sequence[s['date']], int(s['exercise_sequence']) + 1)
    plans, targets = [], set()
    for rows in groups:
        group_sha = fingerprint(rows, VERSION)
        same = [p for p in existing.values() if p['session'].get('manual_price_import', {}).get('group_sha256') == group_sha]
        if len(same) > 1:
            raise ValueError('Duplicate prior manual-import groups require review')
        if same:
            plans.append(dict(action='no_change', session_id=same[0]['session']['session_id'], records=len(rows)))
            continue
        candidates = []
        for sid, p in existing.items():
            s = p['session']
            if s.get('manual_import_separation', {}).get('source_sha256') == source_sha256:
                continue
            if s['date'] != rows[0]['business_date'] or s.get('structure_schema_version') != 2:
                continue
            periods = {v['period_id']: v for v in s['delivery_periods']}
            mapping = {structure_identity(v, periods): v['structure_id'] for v in s['requested_structures']}
            matches = 0
            for r in rows:
                old = next((q for q in p.get('approved_cps', {}).get(r['cp'], {}).get('quotes', [])
                            if q['structure_id'] == mapping.get(record_identity(r))), None)
                matches += bool(old and same_record(old, r, 'quoted_at'))
            if matches:
                candidates.append((matches, sid, p))
        candidates.sort(key=lambda c: c[0], reverse=True)
        if candidates and (len(candidates) > 1 and candidates[0][0] == candidates[1][0]):
            raise ValueError('Multiple saved RFQs match this request round; choose the target explicitly')
        previous = candidates[0][2] if candidates else None
        if previous:
            s = deepcopy(previous['session'])
            cp_records = deepcopy(previous['approved_cps'])
            periods = {v['period_id']: v for v in s['delivery_periods']}
            mapping = {structure_identity(v, periods): v['structure_id'] for v in s['requested_structures']}
            if any(record_identity(r) not in mapping for r in rows):
                raise ValueError('Matched RFQ has different structures; explicit target/configuration review required')
            action = 'revision'
        else:
            sequence = next_sequence[rows[0]['business_date']]
            next_sequence[rows[0]['business_date']] += 1
            sid = rows[0]['business_date'].replace('-', '') + f'-{sequence:02d}'
            s = dict(session_id=sid, date=rows[0]['business_date'], exercise_sequence=sequence,
                commodity='Brent (CO1)', structure_schema_version=2, workflow_status='pricing',
                rfq_t=min((r['requested_at'] for r in rows if r['requested_at']), default=''), delivery_periods=[], requested_structures=[], benchmarks=[])
            mapping, cp_records, periods_by_identity = {}, {}, {}
            for r in rows:
                key = record_identity(r)
                if key in mapping:
                    continue
                pk = (tuple(r['months']), r['quantity'])
                pid = periods_by_identity.get(pk)
                if not pid:
                    pid = 'p_' + fingerprint(pk, VERSION)[:24]
                    periods_by_identity[pk] = pid
                    s['delivery_periods'].append(dict(period_id=pid, label=display_period_label(r['original_record']['tenor'], r['months']),
                        delivery_months=r['months'],
                        monthly_quantities_bbl=None if r['quantity'] is None else [r['quantity']] * len(r['months'])))
                struct_id = 's_' + fingerprint(key, VERSION)[:24]
                s['requested_structures'].append(dict(structure_id=struct_id, period_id=pid,
                    buy_put_strike=r['buy'], sell_put_strike=r['sell'], product=r['product'],
                    quote_unit='USD/bbl', strike_mode='EXPLICIT_STRIKES', quote_basis=None, settlement_convention=None))
                mapping[key] = struct_id
            action = 'create'
        if s['session_id'] in targets:
            raise ValueError('Distinct source request rounds matched one saved RFQ; explicit review required')
        targets.add(s['session_id'])
        price_conflicts = 0
        benchmarks = {b['structure_id']: b for b in s.get('benchmarks', [])}
        for r in rows:
            struct_id = mapping[record_identity(r)]
            response = cp_records.setdefault(r['cp'], dict(cp_name=r['cp'], quotes=[], source_messages=[]))
            old = next((q for q in response['quotes'] if q['structure_id'] == struct_id), None)
            if old and holds_other_request(old, r):
                raise SeparateRoundConflict('Matched RFQ already holds another logged request for this counterparty and structure')
            if old and Decimal(str(old.get('net_premium'))) != Decimal(r['premium_final']):
                price_conflicts += 1
            q = dict(structure_id=struct_id, net_premium=r['premium_final'], swap_ref=r['swap_ref'],
                premium_initial=r['premium_initial'], premium_final=r['premium_final'],
                requested_at=r['requested_at'], quoted_at=r['quoted_at'], received_at=r['quoted_at'],
                request_time_basis=r['request_time_basis'], timestamp_basis=r['timestamp_basis'],
                quote_type=r['quote_type'], review_status='needs_review' if r['quote_type'] == 'Order' else 'approved',
                terms_confirmed=r['quote_type'] != 'Order', reviewed_by='user_authorized_manual_record_import',
                reviewed_at=reviewed_at, review_method='manual_record_import', is_synthetic=False,
                source_message_id='manual_' + fingerprint([group_sha, r['cp']], VERSION),
                source_evidence=dict(source_file=source_name, source_sha256=source_sha256,
                    source_lines=[r['source_line']], original_record=r['original_record'],
                    chat_verified=False, settlement_basis='not_supplied',
                    **(dict(separate_request=True) if r.get('separate_request') else {})),
                import_notes=(['Order-basis record requires review before RFQ performance comparison.'] if r['quote_type'] == 'Order' else [])
                + (['Initial premium not supplied; final premium used.'] if r.get('initial_premium_basis') else [])
                + (['Volume/Mo not stated in the source record; stored without a quantity.'] if r['quantity'] is None else [])
                + (['RFQ.T not stated in the source record; stored without a request time.'] if r['requested_at'] is None else [])
                + (['RFQ.A not stated in the source record; stored without a response time.'] if r['quoted_at'] is None else []))
            if old:
                q['edit_history'] = deepcopy(old.get('edit_history', [])) + [deepcopy(old)]
            response['quotes'] = [v for v in response['quotes'] if v['structure_id'] != struct_id] + [q]
            if r['bbg_premium'] is not None:
                # An approved benchmark needs its valuation time; one without is kept for review, never ranked.
                timed = r['valuation_at'] is not None
                b = dict(structure_id=struct_id, net_premium=r['bbg_premium'], swap_ref=r['bbg_swap'],
                    valuation_at=r['valuation_at'], source='MANUAL_BBG_RECORD',
                    review_status='approved' if timed else 'needs_review',
                    terms_confirmed=True, reviewed_by='user_authorized_manual_record_import', reviewed_at=reviewed_at,
                    source_evidence=deepcopy(q['source_evidence']))
                if not timed:
                    b['import_notes'] = ['BBG Time not stated in the source record; held for review and not used in rankings.']
                if struct_id in benchmarks and Decimal(str(benchmarks[struct_id].get('net_premium'))) != Decimal(r['bbg_premium']):
                    price_conflicts += 1
                benchmarks[struct_id] = b
        for cp in {r['cp'] for r in rows}:
            response = cp_records[cp]
            times = [q['quoted_at'] for q in response['quotes'] if q.get('quoted_at')]
            response.update(rfq_a=min(times, default=None), received_at=min(times, default=None),
                first_quoted_at=min(times, default=None),
                review_status='approved' if any(q.get('review_status') == 'approved' for q in response['quotes']) else 'needs_review')
            requested_count = len(s['requested_structures'])
            direct_count = sum(performance_quote_eligible(q) for q in response['quotes'])
            response['coverage'] = dict(direct_count=direct_count, expected_count=requested_count,
                missing_count=requested_count - direct_count)
            cp_rows = [r for r in rows if r['cp'] == cp]
            message = dict(source_message_id='manual_' + fingerprint([group_sha, cp], VERSION),
                raw_text='\t'.join(FIELDS) + '\n' + '\n'.join('\t'.join(r['original_record'][f] for f in FIELDS) for r in cp_rows),
                source_file=source_name, source_sha256=source_sha256, parser_version=VERSION, reviewed_at=reviewed_at)
            response.setdefault('source_messages', []).append(message)
            response['raw_text'] = message['raw_text']
        s.update(benchmarks=list(benchmarks.values()), manual_price_import=dict(
            source_file=source_name, source_sha256=source_sha256, group_sha256=group_sha,
            source_lines=[r['source_line'] for r in rows],
            dealer_codes=sorted({r['dealer'] for r in rows} | {r['second_dealer'] for r in rows if r.get('second_dealer')}),
            date_policy='source_session_date; clock-only before 05:00 is following calendar day; explicit dates preserved',
            records=len(rows),
            actual_date_from=min((r['requested_at'][:10] for r in rows if r['requested_at']), default=rows[0]['business_date']),
            actual_date_to=max((r['quoted_at'][:10] for r in rows if r['quoted_at']), default=rows[0]['business_date'])))
        validated = flexible_payload(s, cp_records, (previous or {}).get('insight_ratings', {}))
        plans.append(dict(action=action, session_id=s['session_id'], records=len(rows),
            previous=previous, payload=validated, price_conflicts=price_conflicts))
    return plans


