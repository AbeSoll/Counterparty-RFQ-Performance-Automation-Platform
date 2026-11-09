"""Typed Excel inputs and surgical OOXML cell updates for the GCEM layout.

Worksheet markup, formulas, styles and drawings outside owned input cells are
retained. Numbers are never formatted as strings; times are Excel day fractions.
"""
from datetime import datetime, date, time, timedelta, timezone
from decimal import Decimal, InvalidOperation, ROUND_FLOOR
import re
from xml.sax.saxutils import escape

MYT = timezone(timedelta(hours=8))


def numeric(value):
    if value is None or str(value).strip() in ('', 'NA', 'N/A'):
        return None
    try:
        number = Decimal(str(value))
        if not number.is_finite():
            raise ValueError('Excel numeric inputs must be finite')
        return format(number, 'f')
    except InvalidOperation as exc:
        raise ValueError(f'Invalid Excel numeric input: {value!r}') from exc


def excel_date(value, date1904=False):
    day = date.fromisoformat(str(value))
    epoch = date(1904, 1, 1) if date1904 else date(1899, 12, 30)
    return str((day - epoch).days)


def excel_time(value, exercise_date, *, arrival=False, sent=None, date1904=False):
    if value is None or str(value).strip() in ('', 'NA', 'N/A'):
        return None
    text = str(value).strip()
    day = date.fromisoformat(exercise_date)
    try:
        dated = bool('T' in text or re.match(r'^\d{4}-\d{2}-\d{2} ', text))
        if dated:
            stamp = datetime.fromisoformat(text.replace('Z', '+00:00'))
            if stamp.tzinfo:
                stamp = stamp.astimezone(MYT)
            clock = stamp.time()
            actual_day = stamp.date()
        else:
            clock = time.fromisoformat(text)
            actual_day = day
    except ValueError as exc:
        raise ValueError(f'Invalid timestamp for Excel: {text!r}') from exc
    seconds = Decimal(clock.hour * 3600 + clock.minute * 60 + clock.second) + Decimal(clock.microsecond) / 1000000
    fraction = seconds / 86400
    if arrival:
        offset = (actual_day - day).days
        if not dated and sent is not None:
            request = Decimal(sent)
            offset = int(request.to_integral_value(rounding=ROUND_FLOOR))
            request_clock = request - offset
            if request_clock >= Decimal(18) / 24 and clock <= time(8):
                offset += 1
        fraction += offset
        # Fully dated values are preserved even when a legacy revision has an
        # inconsistent exercise date. Import review is the place to resolve
        # that inconsistency; export must not rewrite a supplied timestamp.
    elif actual_day != day:
        # Benchmark valuations may belong to a different date; keep that date.
        fraction += Decimal(excel_date(actual_day.isoformat(), date1904))
    return format(fraction, '.16f')


def patch_cells(source, updates):
    """Set owned inputs without reserializing the sheet or touching formulas.

Values are (kind, value), kind n or inlineStr. None clears the input.
Missing styled cells are added in column order using the adjacent row style.
"""
    pending = dict(updates)
    cell_pattern = re.compile(r'<c\b[^>]*?(?:/>|>.*?</c>)', re.S)

    def update_cell(match):
        cell = match.group(0)
        ref_match = re.search(r'\br="([A-Z]+\d+)"', cell)
        if not ref_match or ref_match[1] not in pending:
            return cell
        ref = ref_match[1]
        kind, value = pending.pop(ref)
        # Imported/generated input formulas would override new values on recalc.
        # Reject them rather than silently writing a cache that Excel will discard.
        opening = cell[:cell.index('>')+1].replace('/>', '>')
        opening = re.sub(r'\s+t="[^"]*"', '', opening)
        f = re.search(r'<f\b[^>]*>(.*?)</f>',cell,re.S)
        if re.search(r'<f\b',cell):
            # The original ANZ quarterly N/O cells are averages, not manual
            # inputs. Preserve their calculation and verify the supplied result.
            average = re.fullmatch(r'AVERAGE\(([NO]\d+(?:,[NO]\d+){2})\)', f[1] if f else '')
            guarded = re.fullmatch(r'IF\(COUNT\(([NO]\d+(?:,[NO]\d+){2})\)=3,AVERAGE\(\1\),""\)', f[1] if f else '')
            refs = (average or guarded)
            if refs is None:
                raise ValueError(f'Input cell {ref} contains an unsupported formula; source layout needs review')
            inputs = [updates.get(r,('n',None))[1] for r in refs[1].split(',')]
            computed = sum(Decimal(x) for x in inputs)/3 if all(x is not None for x in inputs) else None
            # Historical quarterly cells are formula-backed, while some
            # database revisions retain a three-decimal displayed value.
            # Keep that reviewed cache and let Excel recompute from the legs.
            if value is not None and (computed is None or abs(computed-Decimal(str(value)))>Decimal('0.0010001')):
                raise ValueError(f'{ref}: supplied quarterly value differs from the original average formula')
            formula = f[1] if value is not None else f'IF(COUNT({refs[1]})=3,AVERAGE({refs[1]}),"")'
            return opening+'<f>'+escape(formula)+'</f>'+('<v>'+str(value)+'</v>' if value is not None else '')+'</c>'
        if value is None:
            return opening[:-1] + '/>'
        if kind == 'inlineStr':
            return opening[:-1] + ' t="inlineStr"><is><t xml:space="preserve">' + escape(str(value)) + '</t></is></c>'
        return opening + '<v>' + escape(str(value)) + '</v></c>'

    result = cell_pattern.sub(update_cell, source)
    def column(ref):
        value = 0
        for char in re.match(r'[A-Z]+', ref)[0]:
            value = value * 26 + ord(char) - 64
        return value
    for ref in list(pending):
        if pending[ref][1] is None:
            pending.pop(ref)
            continue
        row = re.search(r'\d+', ref)[0]
        pattern = re.compile(rf'(<row\b[^>]*\br="{row}"[^>]*>)(.*?)(</row>)', re.S)
        match = pattern.search(result)
        if not match:
            raise ValueError(f'Template has no row for required input {ref}')
        cells = list(cell_pattern.finditer(match[2]))
        adjacent = min(cells, key=lambda c: abs(column(re.search(r'\br="([A-Z]+\d+)"', c[0])[1])-column(ref)))[0] if cells else ''
        style = re.search(r'\bs="\d+"', adjacent)
        new = f'<c r="{ref}"' + (' '+style[0] if style else '') + '/>'
        new = update_cell(cell_pattern.match(new))
        pos = next((c.start() for c in cells if column(re.search(r'\br="([A-Z]+\d+)"', c[0])[1]) > column(ref)),len(match[2]))
        body = match[2][:pos] + new + match[2][pos:]
        result = result[:match.start()] + match[1] + body + match[3] + result[match.end():]
    return result


def session_inputs(session, responses, blocks, cps, offsets, *, date1904=False):
    day = session['date']
    sent = excel_time(session.get('rfq_t'), day, date1904=date1904)
    updates = {}
    benchmarks = session.get('bbg_benchmarks') or {}
    from rfq_platform.domain.rules import session_tenor_band_pairs
    active = session_tenor_band_pairs(session)
    if not active:
        active = [{'tenor':b['tenor'],'band':b['band']} for b in blocks]
    keys = {(p['tenor'].lower(),numeric(p['band'])) for p in active}
    supported = {(b['tenor'].lower(),str(b['band'])) for b in blocks}
    if keys - supported:
        raise ValueError('RFQ structures exceed this workbook layout; export would omit quotes')
    for cp,response in (responses or {}).items():
        if cp.upper().strip() not in offsets:
            raise ValueError(f'Counterparty {cp} is not supported by this workbook layout')
        for quote in response.get('quotes',[]):
            if (quote.get('tenor','').lower(),numeric(quote.get('band'))) not in keys:
                raise ValueError(f'{cp}: quote outside configured RFQ structures')
    for b in blocks:
        row, tenor, band = b['header_row'], b['tenor'], b['band']
        enabled = (tenor.lower(),str(band)) in keys
        updates[f'A{row}'] = ('n',str(b['block_num']))
        updates[f'C{row}'] = ('n',excel_date(day,date1904))
        updates[f'E{row}'] = ('inlineStr',re.sub(r'(\d{2})$',r'-\1',tenor) if enabled else None)
        benchmark = benchmarks.get(f'{tenor}|{band}',{}) if enabled else {}
        upper, lower = numeric(benchmark.get('atm_strike')), numeric(benchmark.get('lower_strike'))
        updates[f'H{row}'] = ('inlineStr',f'{upper}/{lower}' if upper is not None and lower is not None else None)
        updates[f'I{row}'] = ('n',numeric(benchmark.get('premium')))
        updates[f'J{row}'] = ('n',numeric(benchmark.get('swap_ref')))
        updates[f'K{row}'] = ('n',excel_time(benchmark.get('valuation_at') or benchmark.get('timestamp'),day,date1904=date1904))
        for offset,cp in enumerate(cps):
            r = row + offset
            response = next((v for k,v in (responses or {}).items() if k.upper().strip()==cp or offsets.get(k.upper().strip())==offset),{})
            matches = [q for q in response.get('quotes',[]) if q.get('tenor','').lower()==tenor.lower() and str(q.get('band'))==str(band)] if enabled else []
            if len(matches)>1:
                raise ValueError(f'Duplicate quotes for {cp}/{tenor}/{band}')
            q = matches[0] if matches else {}
            updates[f'L{r}'] = ('inlineStr',cp)
            for col,field in [('M','premium_initial'),('N','premium'),('O','swap_ref')]:
                updates[f'{col}{r}'] = ('n',numeric(q.get(field)))
            updates[f'P{r}'] = ('inlineStr',('Synthetic' if q.get('is_synthetic') else q.get('quote_type') or 'Indic') if q else None)
            from rfq_platform.domain.time import quote_request_time
            requested = excel_time(quote_request_time(q, session), day, arrival=True, date1904=date1904) if q else None
            updates[f'Q{r}'] = ('n',requested)
            arrived = q.get('quoted_at') if 'quoted_at' in q else response.get('rfq_a')
            updates[f'R{r}'] = ('n',excel_time(arrived,day,
                                           arrival=True,sent=requested,date1904=date1904) if q else None)
    return updates


def structure_blocks(session, prototype):
    """Map up to eight explicit structures to the existing 15-row blocks."""
    from rfq_platform.domain.rules import session_tenor_band_pairs
    pairs = session_tenor_band_pairs(session)
    if not pairs:
        return prototype
    if len(pairs) > len(prototype):
        raise ValueError(f'Template supports {len(prototype)} structures; RFQ has {len(pairs)}. No quotes were exported.')
    # Retain original locations for the standard Q1 2027 layout.
    known = {(b['tenor'], str(b['band'])) for b in prototype}
    if all((p['tenor'],str(p['band'])) in known for p in pairs):
        return prototype
    pairs = sorted(pairs, key=lambda p: -Decimal(str(p['band'])))
    return [{**b, 'tenor': pairs[i]['tenor'], 'band': str(pairs[i]['band'])} if i < len(pairs)
            else {**b, 'tenor': '__unused'+str(i), 'band': '0'} for i,b in enumerate(prototype)]


def invalidate_result_caches(source):
    """Remove stale computed displays; retain validated quarterly input caches.

Excel recalculates all formulas on open. Input formulas N/O were independently
checked by patch_cells and must keep their cache for import without Excel.
"""
    def clear(m):
        cell=m[0]
        if not re.search(r'<f\b',cell): return cell
        ref=re.search(r'\br="([A-Z]+)(\d+)"',cell)
        if ref[1] in ('N','O') and int(ref[2])>=17: return cell
        cell=re.sub(r'<v\b[^>]*?(?:/>|>.*?</v>)','',cell,flags=re.S)
        return re.sub(r'\s+t="(?:e|str|d)"','',cell,count=1)
    return re.sub(r'<c\b[^>]*?(?:/>|>.*?</c>)',clear,source,flags=re.S)
