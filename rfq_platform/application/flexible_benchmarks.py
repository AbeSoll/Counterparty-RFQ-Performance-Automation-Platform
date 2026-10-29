"""Exact-strike benchmark jobs and reviewed values; no desktop or database I/O.

Schema 2 is deliberately separate from the legacy ATM/width job. A complete
batch is not a complete RFQ; saving it merges only its explicit structure IDs.
"""
from copy import deepcopy
from datetime import date, datetime, timezone
import calendar
import re
from uuid import uuid4

from rfq_platform.domain.structures import (DeliveryPeriod, PutSpreadStructure, QuoteValues,
    decimal_value, decimal_text, validate_request, requested_structure, structure_quote_values, OUTRIGHT_PUT)
from rfq_platform.domain.time import infer_response_datetime, normalize_valuation_timestamp
from rfq_platform.domain.benchmark import OPTIONAL_VALUE_FIELDS, benchmark_volatilities
from rfq_platform.application.screen_automation import (
    SOURCE, ScreenAutomationValidationError, _revision_context, _aware_timestamp, _freeze)

MAX_BATCH = 100  # transport/attended-capture bound, not a session business limit
PRICE_FIELDS = tuple(QuoteValues.__dataclass_fields__)
ALLOWED_BENCHMARK_FIELDS = {
    'structure_id', *PRICE_FIELDS, *OPTIONAL_VALUE_FIELDS,
    'upper_volume_allocation_pct', 'lower_volume_allocation_pct',
    'upper_put_volume_pct', 'lower_put_volume_pct', 'valuation_at'
}


def period_screen_inputs(period):
    """Only contiguous, equal-monthly-size strips are supported by this adapter."""
    p = DeliveryPeriod.from_dict(period)
    indexes = [int(m[:4]) * 12 + int(m[5:]) - 1 for m in p.delivery_months]
    if len(indexes) > 12:
        raise ValueError(f'{p.label}: screen capture currently supports up to 12 monthly striplets; use manual review')
    if indexes != list(range(indexes[0], indexes[0] + len(indexes))):
        raise ValueError(f'{p.label}: non-contiguous months require manual benchmark review')
    if p.monthly_quantities_bbl and len(set(p.monthly_quantities_bbl)) != 1:
        raise ValueError(f'{p.label}: unequal monthly quantities are not supported by the screen adapter')
    first, last = (date.fromisoformat(m + '-01') for m in (p.delivery_months[0], p.delivery_months[-1]))
    if not 2000 <= first.year <= last.year <= 2099:
        raise ValueError('Screen dates support years 2000–2099 only')
    return dict(date_start=first.strftime('%m%d%y'), strip_period_count=len(indexes),
                date_end=last.replace(day=calendar.monthrange(last.year, last.month)[1]).strftime('%m%d%y'))


def screen_date(raw, label):
    """Parse the adapter's explicit US date convention without swapping terms."""
    if not isinstance(raw, str):
        raise ValueError(f'{label}: original date clipboard text is required')
    text = raw.strip()
    if re.fullmatch(r'\d{6}', text):
        month, day, year = int(text[:2]), int(text[2:4]), 2000 + int(text[4:])
    elif re.fullmatch(r'\d{1,2}/\d{1,2}/(?:\d{2}|\d{4})', text):
        m, d, y = text.split('/')
        month, day, year = int(m), int(d), int(y) + (2000 if len(y) == 2 else 0)
    elif re.fullmatch(r'\d{4}-\d{2}-\d{2}', text):
        year, month, day = map(int, text.split('-'))
    else:
        raise ValueError(f'{label}: unsupported date readback')
    return date(year, month, day)


def validate_strip_readback(raw, structure):
    """Check original date/count evidence against the requested calendar terms."""
    if not all(isinstance(raw.get(field), str) for field in ('strip_date_start', 'strip_period_count')):
        raise ValueError('Delivery schedule requires original clipboard text')
    observed = screen_date(raw['strip_date_start'], 'strip_date_start')
    expected = structure['date_start']
    wanted = date(2000 + int(expected[4:]), int(expected[:2]), int(expected[2:4]))
    if observed != wanted:
        raise ValueError('strip_date_start: delivery date differs from requested strip')
    count = raw['strip_period_count'].strip()
    if not re.fullmatch(r'\d+(?:\.0+)?', count) or decimal_value(count, 'strip_period_count') != structure['strip_period_count']:
        raise ValueError('strip_period_count: delivery count differs from requested strip')


def _job_rows(session, selected):
    periods, structures = validate_request(session['delivery_periods'], session['requested_structures'])
    by_id = {s.structure_id: s for s in structures}
    if selected is None:
        selected = list(by_id)
    if (not isinstance(selected, (list, tuple)) or not 1 <= len(selected) <= MAX_BATCH
            or any(not isinstance(s, str) for s in selected) or len(set(selected)) != len(selected)
            or set(selected) - by_id.keys()):
        raise ValueError('Select 1–100 distinct requested structures per capture batch; nothing is skipped automatically')
    period_map = {p.period_id: p for p in periods}
    rows = []
    for s in structures:
        if s.structure_id not in selected:
            continue
        if s.product == OUTRIGHT_PUT:
            raise ValueError('Outright put screen capture is not calibrated. Enter a reviewed manual benchmark; no spread mapping is substituted.')
        p = period_map[s.period_id]
        if len(p.delivery_months) > 1 and (s.quote_basis == 'WHOLE_PERIOD_APO' or s.settlement_convention == 'SINGLE_PERIOD'):
            raise ValueError(f'{p.label}: cursor capture is calibrated for monthly striplets, not one whole-period option. Use a reviewed benchmark for the matching whole-period contract.')
        rows.append(dict(key=s.structure_id, structure_id=s.structure_id, terms=s.to_dict(),
            period=p.to_dict(), economic_key=s.economic_key(p), tenor=p.label, band='',
            upper_strike=decimal_text(s.buy_put_strike), lower_strike=decimal_text(s.sell_put_strike),
            width=decimal_text(s.width), **period_screen_inputs(p.to_dict())))
    return rows


def create_exact_job(session, context, selected=None):
    ctx, tokens = _revision_context(context['session_id'], session['date'],
        context['expected_revision_id'], context['expected_row_version'])
    if session.get('structure_schema_version') != 2 or session['session_id'] != ctx['session_id']:
        raise ValueError('Exact job requires the selected schema-2 RFQ')
    return _freeze(dict(schema_version=2, source=SOURCE, job_id='bbg-screen-' + uuid4().hex,
        job_token=None, generated_at=datetime.now(timezone.utc).isoformat(), context=ctx,
        revision_tokens=tokens, save_deal=False, structures=_job_rows(session, selected)))


def validate_exact_job(job, *, require_token=False):
    if not isinstance(job, dict) or type(job.get('schema_version')) is not int or job['schema_version'] != 2:
        raise ValueError('Exact job schema_version must be 2')
    if job.get('source') != SOURCE or not re.fullmatch(r'bbg-screen-[0-9a-f]{32}', str(job.get('job_id', ''))):
        raise ValueError('Invalid exact job source or identity')
    token = job.get('job_token')
    if (require_token or token is not None) and (not isinstance(token, str) or not re.fullmatch(r'[A-Za-z0-9_-]{20,128}', token)):
        raise ValueError('Exact job token is missing or invalid')
    ctx = job.get('context') or {}
    context, tokens = _revision_context(ctx.get('session_id'), ctx.get('rfq_date'), ctx.get('expected_revision_id'), ctx.get('expected_row_version'))
    if ctx != context or job.get('revision_tokens') != tokens:
        raise ValueError('Exact job revision context is inconsistent')
    _aware_timestamp(job.get('generated_at'), 'generated_at')
    if job.get('save_deal') is not False:
        raise ValueError('Exact capture cannot save Bloomberg deals')
    rows = job.get('structures')
    if not isinstance(rows, (list, tuple)) or not 1 <= len(rows) <= MAX_BATCH:
        raise ValueError('Exact capture batch must contain 1–100 rows')
    seen, economics = set(), set()
    for row in rows:
        if not isinstance(row, dict):
            raise ValueError('Invalid exact job row')
        p, s = DeliveryPeriod.from_dict(row.get('period')), PutSpreadStructure.from_dict(row.get('terms'))
        expected = dict(key=s.structure_id, structure_id=s.structure_id, terms=s.to_dict(), period=p.to_dict(),
            economic_key=s.economic_key(p), tenor=p.label, band='', upper_strike=decimal_text(s.buy_put_strike),
            lower_strike=decimal_text(s.sell_put_strike), width=decimal_text(s.width), **period_screen_inputs(p.to_dict()))
        if dict(row) != expected or s.structure_id in seen or expected['economic_key'] in economics:
            raise ValueError('Exact job structure terms, schedule or identity are inconsistent/duplicated')
        seen.add(s.structure_id); economics.add(expected['economic_key'])
    output = deepcopy(dict(job))
    for name in ('calc_wait_seconds', 'save_wait_seconds'):
        value = job.get(name, 3.0)
        if type(value) not in (int, float) or not 0 <= value <= 30:
            raise ValueError('Invalid capture wait interval')
        output[name] = float(value)
    return output


def valuation_timestamp(raw, rfq_date, blast_time=None, *, allow_clock=False):
    text = str(raw or '').strip()
    # Manual review explicitly supplies a clock. Its date is inferred from the
    # RFQ blast, while captured evidence still requires its own full timestamp.
    if allow_clock and re.fullmatch(r'\d{1,2}:\d{2}(?::\d{2})?', text):
        return infer_response_datetime(rfq_date, blast_time, text).isoformat()
    stamp = normalize_valuation_timestamp(raw, 'Asia/Kuala_Lumpur')
    allowed = {rfq_date}
    if blast_time is not None:
        allowed.add(infer_response_datetime(rfq_date, blast_time, stamp[11:19]).date().isoformat())
    if stamp[:10] not in allowed:
        raise ValueError('Source valuation date in MYT must match the RFQ date or inferred next morning')
    return stamp



def screen_valuation_timestamp(raw, rfq_date, source_date_raw=None):
    """Combine separately copied OVML date and clock; never infer a source date."""
    text = str(raw or '').strip()
    if re.fullmatch(r'\d{1,2}:\d{2}(?::\d{2})?', text):
        if source_date_raw is None:
            raise ValueError('Calibrate the OVML valuation date, then retry capture.')
        source_date = screen_date(source_date_raw, 'valuation_date')
        clock = text.split(':')
        text = source_date.isoformat() + 'T' + ':'.join([clock[0].zfill(2), *clock[1:]])
    stamp = valuation_timestamp(text, rfq_date)
    if source_date_raw is not None and screen_date(source_date_raw, 'valuation_date').isoformat() != stamp[:10]:
        raise ValueError('Source valuation date differs from captured timestamp')
    return stamp


def validate_exact_result(job, payload):
    try:
        expected = validate_exact_job(job, require_token=True)
        if not isinstance(payload, dict):
            raise ValueError('Result must be an object')
        for field in ('schema_version', 'source', 'job_id', 'job_token', 'context', 'revision_tokens'):
            if payload.get(field) != expected[field]:
                raise ValueError(f'Result {field} differs from issued job')
        if (payload.get('status') != 'completed' or payload.get('execution_mode') != 'LIVE_SCREEN'
                or payload.get('market_data_captured') is not True or payload.get('errors')):
            raise ValueError('Only complete live capture batches can enter review; retry stopped/partial/dry runs')
        _aware_timestamp(payload.get('completed_at'), 'completed_at')
        by_id = {s['key']: s for s in expected['structures']}
        rows = payload.get('rows')
        if not isinstance(rows, list) or len(rows) != len(by_id):
            raise ValueError('Result must contain every requested batch row exactly once')
        benchmarks = {}
        for row in rows:
            key = row.get('structure_id') if isinstance(row, dict) else None
            if key not in by_id or key in benchmarks:
                raise ValueError('Unexpected or duplicate result structure')
            s = by_id[key]
            if row.get('key') != key or row.get('economic_key') != s['economic_key'] or row.get('status') != 'ok' or row.get('errors'):
                raise ValueError(f'{key}: result identity/status is invalid')
            if row.get('delivery_months') != s['period']['delivery_months']:
                raise ValueError(f'{key}: delivery months differ from job')
            for field in ('date_start', 'strip_period_count', 'date_end', 'upper_strike', 'lower_strike', 'width'):
                if row.get('input', {}).get(field) != s[field]:
                    raise ValueError(f'{key}: input {field} differs from job')
            raw = row.get('raw_values')
            if not isinstance(raw, dict):
                raise ValueError('Raw clipboard evidence is required')
            validate_strip_readback(raw, s)
            for field in ('upper_strike', 'lower_strike'):
                number = decimal_value(row.get(field), field, positive=True)
                if number != decimal_value(s[field], field) or clipboard_decimal(raw.get(field), field) != number:
                    raise ValueError(f'{key}: exact strike readback mismatch')
            values = QuoteValues.from_dict(dict(net_premium=row.get('premium'), swap_ref=row.get('swap_ref')))
            if values.net_premium is None or values.swap_ref is None:
                raise ValueError('Premium and swap reference are required')
            for field, value in (('avg_price_premium', values.net_premium), ('swap_price_value', values.swap_ref)):
                if clipboard_decimal(raw.get(field), field) != value:
                    raise ValueError(f'{key}: numeric value differs from raw clipboard evidence')
            vols = benchmark_volatilities(row)
            for field in OPTIONAL_VALUE_FIELDS:
                if vols[field] is None or clipboard_decimal(raw.get(field), field) != decimal_value(vols[field], field):
                    raise ValueError(f'{key}: {field} requires matching positive volatility clipboard evidence')
            stamp = valuation_timestamp(row.get('valuation_time'), expected['context']['rfq_date'])
            if screen_valuation_timestamp(raw.get('valuation_time'), expected['context']['rfq_date'], raw.get('valuation_date')) != stamp:
                raise ValueError('Valuation time differs from raw source evidence')
            _aware_timestamp(row.get('captured_at'), 'captured_at')
            benchmarks[key] = dict(structure_id=key, **values.to_dict(), **values.price_summary(), **vols,
                valuation_at=stamp, source=SOURCE, validation_status='ready',
                provenance=dict(job_id=expected['job_id'], economic_key=s['economic_key'],
                    period=deepcopy(s['period']), terms=deepcopy(s['terms']), captured_at=row['captured_at'],
                    raw_values=deepcopy(raw), capture_method='clipboard', source_row=deepcopy(row)))
        return dict(structure_schema_version=2, success=True, complete=True, source=SOURCE,
            benchmarks=benchmarks, count=len(benchmarks), context=expected['context'],
            revision_tokens=expected['revision_tokens'], job_id=expected['job_id'], validation_status='validated_for_preview',
            warnings=['Complete selected batch only. Review before saving; other RFQ structures are unchanged.'])
    except (ValueError, TypeError, KeyError, AttributeError) as exc:
        raise ScreenAutomationValidationError(str(exc)) from exc


def clipboard_decimal(raw, label):
    """Strict single-value clipboard reader; no first-number search or floats."""
    if not isinstance(raw, str):
        raise ValueError(f'{label}: missing clipboard evidence')
    text = raw.strip()
    # OVML labels a paid spread premium with P. Do not accept receipt direction
    # or arbitrary units/extra numbers as an unsigned paid premium.
    if label == 'avg_price_premium' and text.endswith(' P'):
        text = text[:-2].rstrip()
    if not re.fullmatch(r'\$?[+-]?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?%?', text):
        raise ValueError(f'{label}: expected a single displayed decimal')
    return decimal_value(text.lstrip('$').rstrip('%').replace(',', ''), label)


def reviewed_exact_benchmarks(session, body, preview, *, reviewer, reviewed_at):
    rows = body.get('benchmarks')
    structures = {s['structure_id']: s for s in session['requested_structures']}
    if not isinstance(rows, list) or not 1 <= len(rows) <= len(structures):
        raise ValueError('Provide reviewed values for requested benchmark structures')
    periods = {p['period_id']: p for p in session['delivery_periods']}
    prior = {q['structure_id']: deepcopy(q) for q in session.get('benchmarks', [])}
    seen = set()
    note = body.get('review_note')
    if note is None:
        note = ''
    if not isinstance(note, str) or len(note) > 2000:
        raise ValueError('Source/review note must be text of at most 2,000 characters')
    if preview and (preview.get('complete') is not True or preview.get('structure_schema_version') != 2):
        raise ValueError('Only a complete exact-structure preview can be saved')
    for row in rows:
        if not isinstance(row, dict) or set(row) - ALLOWED_BENCHMARK_FIELDS:
            raise ValueError('Unsupported benchmark review fields')
        key = row.get('structure_id')
        if key not in structures or key in seen:
            raise ValueError('Unexpected or duplicate benchmark structure')
        seen.add(key)
        values = structure_quote_values(row, requested_structure(structures[key]))
        if values.net_premium is None or values.arithmetic_status == 'invalid_leg_order_or_values':
            raise ValueError('Benchmark requires a supplied net valuation; resolve invalid leg prices')
        stamp = valuation_timestamp(row.get('valuation_at'), session['date'], session.get('rfq_t'), allow_clock=True)
        original = (preview or {}).get('benchmarks', {}).get(key)
        prior_api = prior.get(key) if prior.get(key, {}).get('source') == 'BOP_API' else None
        original = original or prior_api
        baseline = original or prior.get(key, {})
        # Older clients may omit volatility fields. Preserve source evidence;
        # an explicit blank still clears a reviewed value.
        vols = benchmark_volatilities({f: row.get(f, baseline.get(f)) for f in OPTIONAL_VALUE_FIELDS})
        if structures[key].get('product') == OUTRIGHT_PUT and vols['lower_avg_vol'] is not None:
            raise ValueError('An outright put cannot have sell-leg volatility')
        if original and original.get('source') == 'BOP_API' and original.get('validation_status') != 'ready':
            raise ValueError('Direct Bloomberg preview must have verified fields and complete values')
        unchanged = (original and all(values.to_dict()[f] == original.get(f) for f in PRICE_FIELDS)
                     and vols == benchmark_volatilities(original) and stamp == original['valuation_at'])
        s = requested_structure(structures[key]); p = DeliveryPeriod.from_dict(periods[s.period_id])
        prior[key] = dict(structure_id=key, **values.to_dict(), **values.price_summary(), **vols, valuation_at=stamp,
            source=original.get('source', SOURCE) if unchanged else 'MANUAL', terms_confirmed=True, review_status='approved',
            validation_status='ready' if unchanged else 'manual_reviewed',
            reviewed_by=reviewer, reviewed_at=reviewed_at, review_note=note.strip(),
            provenance=dict(economic_key=s.economic_key(p), terms=s.to_dict(), period=p.to_dict(),
                method='reviewed_capture' if unchanged else 'manual_correction' if original else 'manual_entry',
                original_capture=deepcopy(original)))
        if unchanged and prior_api and not (preview or {}).get('benchmarks', {}).get(key):
            prior[key]['provenance'] = deepcopy(prior_api['provenance'])
    return list(prior.values())
