"""Exact-structure extraction and human review. No pricing, learning or execution.

Recognised layouts require explicit headers; uncertain text remains source evidence
for manual mapping. The request resolves aliases, never the machine/RFQ year.
"""
from __future__ import annotations

from copy import deepcopy
from datetime import datetime, timedelta, timezone
from decimal import Decimal
import re

from rfq_platform.domain.structures import (QuoteValues, fingerprint, preset_months, validate_request,
    requested_structure, structure_quote_values, OUTRIGHT_PUT, PRODUCT)
from rfq_platform.domain.time import infer_response_datetime

VERSION = "exact-quotes-v6"
MYT = timezone(timedelta(hours=8))
FIELDS = tuple(QuoteValues.__dataclass_fields__)
ALLOWED_QUOTE_FIELDS = set(FIELDS) | {
    "upper_volume_allocation_pct", "lower_volume_allocation_pct",
    "upper_put_volume_pct", "lower_put_volume_pct"
}
NUMBER = r"[+-]?(?:\d+(?:\.\d*)?|\.\d+)"
PAIR = re.compile(rf"({NUMBER})p?\s*/\s*({NUMBER})p?(?:\s*ps|\s*put\s*spread)?", re.I)
CLOCK = re.compile(r"\b([0-2]\d:[0-5]\d:[0-5]\d)\b")
MONTHS_ABBR = ("JAN", "FEB", "MAR", "APR", "MAY", "JUN", "JUL", "AUG", "SEP", "OCT", "NOV", "DEC")


def _label(text):
    text = re.sub(r"[\s'’\-]", "", text).upper()
    text = re.sub(r"^([1-4])Q", r"Q\1", text)
    text = re.sub(r"^H([12])", r"\1H", text)
    return re.sub(r"^C(?=\d{2}(?:\d{2})?$)", "CAL", text)


def resolve_periods(label, periods):
    """Resolve full aliases by months, yearless aliases only when unique in scope."""
    m_range = re.match(r"^([A-Za-z]{3})[\s'’\-]*(\d{2}|\d{4})\s+([A-Za-z]{3})[\s'’\-]*(\d{2}|\d{4})$", label.strip())
    if m_range:
        m1, y1, m2, y2 = m_range.groups()
        if m1.upper() in MONTHS_ABBR and m2.upper() in MONTHS_ABBR:
            m1_idx = MONTHS_ABBR.index(m1.upper()) + 1
            m2_idx = MONTHS_ABBR.index(m2.upper()) + 1
            y1_full = int(y1) + (2000 if len(y1) == 2 else 0)
            y2_full = int(y2) + (2000 if len(y2) == 2 else 0)
            if y1_full == y2_full:
                if m1_idx == 1 and m2_idx == 3: label = f"Q1'{y1_full % 100:02d}"
                elif m1_idx == 1 and m2_idx == 6: label = f"1H'{y1_full % 100:02d}"
                elif m1_idx == 7 and m2_idx == 12: label = f"2H'{y1_full % 100:02d}"
                elif m1_idx == 1 and m2_idx == 12: label = f"Cal'{y1_full % 100:02d}"

    token = _label(label)
    try:
        months = preset_months(token)
    except ValueError:
        months = None
    matches = []
    for period in periods:
        if (_label(period.label) == token or (months and period.delivery_months == months)):
            matches.append(period.period_id)
        elif re.fullmatch(r"Q[1-4]|[12]H|CAL|JAN|FEB|MAR|APR|MAY|JUN|JUL|AUG|SEP|OCT|NOV|DEC", token):
            years = {month[:4] for month in period.delivery_months}
            if len(years) == 1 and preset_months(token + next(iter(years))) == period.delivery_months:
                matches.append(period.period_id)
    return list(dict.fromkeys(matches))


def _numbers(text, count):
    # Do not turn an unknown/missing token into zero or discard extra columns.
    tokens = text.strip().rstrip("]").split()
    if len(tokens) != count:
        return None
    values = []
    for token in tokens:
        if token in ("-", "—", "N/A", "NA"):
            values.append(None)
        elif re.fullmatch(r"\$?" + NUMBER, token):
            values.append(token.lstrip("$"))
        else:
            return None
    return values


def _table_labels(text, periods):
    tokens = re.sub(r"^(Structures?|Strikes?|Tenor)\s+", "", text, flags=re.I).split()
    return tokens if len(tokens) >= 2 and all(resolve_periods(w, periods) for w in tokens) else []


def _leg_tables(lines, periods):
    """Read explicitly labelled put tables; adjacent ordered tables join later.

    Return individual put observations grouped by table and clock, with original
    line references. A role (buy/sell) comes from the requested exact structure.
    """
    facts, recognized, invalid_groups = [], set(), set()
    mode, headers, header_line, clock, group = None, [], None, None, 0
    swaps = None
    for number, raw in enumerate(lines, 1):
        text = re.sub(r"\\([\[\]&])", r"\1", raw).strip(" []")
        stamp = CLOCK.search(text)
        if stamp:
            clock = stamp.group(1)
            text = CLOCK.sub("", text).strip(" :[]")
        if not text:
            continue
        m = re.fullmatch(r"(Tenor\s+Swap\s+Ref|Swap\s+Ref\s+Strikes)\s+(.+)", text, re.I)
        if m:
            tokens = m[2].split()
            if all(re.fullmatch(NUMBER + r"p?", t, re.I) for t in tokens) and len(tokens) == len(set(tokens)):
                mode = "tenor_first" if m[1].lower().startswith("tenor") else "swap_first"
                headers = [Decimal(t.rstrip("pP")) for t in tokens]
                header_line, group, swaps = number, group + 1, None
                recognized.add(number)
                continue
        if re.match(r"^Strike\s", text, re.I) and (labels := _table_labels(text, periods)):
            mode, headers = "strike_first", labels
            header_line, group, swaps = number, group + 1, None
            recognized.add(number)
            continue
        single = re.fullmatch(rf"(.+?)\s+({NUMBER})\s*(?:put|p)\s+(?:@\s*)?(\$?{NUMBER})(?:\s+(?:swap\s+ref|ref)\s+({NUMBER}))?", text, re.I)
        if single and len(resolve_periods(single[1], periods)) == 1:
            facts.append((group, clock, single[1], Decimal(single[2]), single[3].lstrip('$'), single[4], [number]))
            recognized.add(number)
            mode = None
            continue
        if mode == "strike_first" and re.match(r"^Swap\s+Ref\s", text, re.I):
            nums = _numbers(re.sub(r"^Swap\s+Ref\s+", "", text, flags=re.I), len(headers))
            if nums is not None:
                if swaps is not None and [Decimal(v) if v is not None else None for v in nums] != [Decimal(v) if v is not None else None for v in swaps[1]]:
                    invalid_groups.add(group)
                    mode = None
                    continue
                swaps = (number, nums)
                recognized.add(number)
                continue
        if mode in ("tenor_first", "swap_first"):
            tokens = text.split()
            if len(tokens) == len(headers) + 2:
                label = tokens[0] if mode == "tenor_first" else tokens[1]
                swap = tokens[1] if mode == "tenor_first" else tokens[0]
                nums, ref = _numbers(' '.join(tokens[2:]), len(headers)), _numbers(swap, 1)
                if len(resolve_periods(label, periods)) == 1 and nums is not None and ref is not None:
                    for strike, value in zip(headers, nums):
                        if value is not None:
                            facts.append((group, clock, label, strike, value, ref[0], [header_line, number]))
                    recognized.add(number)
                    continue
        if mode == "strike_first":
            tokens = text.split()
            if tokens and re.fullmatch(NUMBER, tokens[0]):
                nums = _numbers(' '.join(tokens[1:]), len(headers))
                if nums is not None:
                    for idx, (label, value) in enumerate(zip(headers, nums)):
                        if value is not None:
                            refs = [header_line, number] + ([swaps[0]] if swaps else [])
                            facts.append((group, clock, label, Decimal(tokens[0]), value,
                                          swaps[1][idx] if swaps else None, refs))
                    recognized.add(number)
                    continue
        mode = None  # unknown header or malformed row ends this table
    return [fact for fact in facts if fact[0] not in invalid_groups], recognized


def _merge_ordered_put_table(lines, periods, candidates, consumed):
    """Join an adjacent unlabelled outright-put matrix to ordered net rows.

    Row order is evidence only when both tables are contiguous, their row counts
    agree, tenors are unique, and each row has a reconciling requested spread.
    Disagreeing prices remain visible as mismatches, never corrected or approved.
    """
    visible = [(number, CLOCK.sub('', raw).strip(' :[]'))
               for number, raw in enumerate(lines, 1) if CLOCK.sub('', raw).strip(' :[]')]
    net_rows = {}
    for candidate in candidates:
        if candidate['layout'] == 'tenor_rows' and candidate['values'].get('net_premium') is not None:
            net_rows.setdefault(candidate['source_lines'][0], []).append(candidate)

    def is_spread_header(text):
        return len(PAIR.findall(text)) >= 2

    for header_index, (header_line, header) in enumerate(visible):
        strikes = re.findall(rf'({NUMBER})\s*(?:PUT|P)\b', header, re.I)
        if (len(strikes) < 2 or len(set(map(Decimal, strikes))) != len(strikes)
                or re.sub(rf'{NUMBER}\s*(?:PUT|P)\b', '', header, flags=re.I).strip()):
            continue
        row_index, put_rows = header_index + 1, []
        while row_index < len(visible):
            line_no, text = visible[row_index]
            values = _numbers(text, len(strikes))
            if values is None or any(value is None for value in values):
                break
            put_rows.append((line_no, {Decimal(strike): value for strike, value in zip(strikes, values)}))
            row_index += 1
        if not put_rows:
            continue

        ordered_lines = []
        # The spread header must immediately border the put table on either side.
        before = header_index - 1
        while before >= 0 and visible[before][0] in net_rows:
            ordered_lines.insert(0, visible[before][0])
            before -= 1
        if before < 0 or not is_spread_header(visible[before][1]):
            ordered_lines = []
        if not ordered_lines and row_index < len(visible) and is_spread_header(visible[row_index][1]):
            after = row_index + 1
            while after < len(visible) and visible[after][0] in net_rows:
                ordered_lines.append(visible[after][0])
                after += 1
        if len(ordered_lines) != len(put_rows):
            continue

        period_ids, matches = [], []
        for net_line, (_, puts) in zip(ordered_lines, put_rows):
            quotes = net_rows[net_line]
            resolved = resolve_periods(quotes[0]['period_label'], periods)
            if len(resolved) != 1 or any(q['structure_id'] is None for q in quotes):
                break
            period_ids.append(resolved[0])
            matches.append(sum(
                q['buy_put_strike'] is not None and
                Decimal(q['values']['net_premium']) == Decimal(puts[Decimal(q['buy_put_strike'])]) - Decimal(puts[Decimal(q['sell_put_strike'])])
                for q in quotes
                if Decimal(q['buy_put_strike']) in puts and Decimal(q['sell_put_strike']) in puts
            ))
        if (len(period_ids) != len(put_rows) or len(set(period_ids)) != len(period_ids)
                or len(matches) != len(put_rows) or any(count == 0 for count in matches)):
            continue

        for net_line, (put_line, puts) in zip(ordered_lines, put_rows):
            for quote in net_rows[net_line]:
                buy, sell = Decimal(quote['buy_put_strike']), Decimal(quote['sell_put_strike'])
                if buy not in puts or sell not in puts:
                    continue
                values = quote['values']
                if values.get('buy_leg_premium') is not None or values.get('sell_leg_premium') is not None:
                    continue
                values.update(buy_leg_premium=puts[buy], sell_leg_premium=puts[sell])
                quote['source_lines'] = sorted(set(quote['source_lines'] + [header_line, put_line]))
                consumed.update((header_line, put_line))


def extract_quotes(raw_text, session):
    if not isinstance(raw_text, str) or not raw_text.strip() or len(raw_text) > 200_000:
        raise ValueError("Paste a non-empty response of at most 200,000 characters")
    periods, structures = validate_request(session["delivery_periods"], session["requested_structures"])
    lines = raw_text.splitlines()
    candidates, issues, consumed = [], [], set()

    header_pairs, column_periods = None, None
    column_swaps = None
    swap_pos = None
    leg_header, block_period, block_swap, source_clock = False, None, None, None
    tables, table, pending_swap = [], None, None
    leg_facts, leg_lines = _leg_tables(lines, periods)
    shorthand_pair, shorthand_groups, corrections = None, [], []
    shorthand_header_line, candidate_sequence = None, 0

    def add(line_no, label, buy, sell, values, layout, *, evidence_lines=None, clock_value=...):
        nonlocal candidate_sequence
        candidate_sequence += 1
        buy_s = str(Decimal(buy) if sell is None else max(Decimal(buy), Decimal(sell)))
        sell_s = None if sell is None else str(min(Decimal(buy), Decimal(sell)))
        product = OUTRIGHT_PUT if sell is None else PRODUCT

        candidate = dict(candidate_id=f"q{candidate_sequence}", period_label=label,
                         buy_put_strike=buy_s, sell_put_strike=sell_s, product=product, values=values,
                         source_lines=sorted(set(evidence_lines or [line_no])), layout=layout, quoted_at=None,
                         timestamp_basis=None, structure_id=None, warnings=[])
        effective_clock = source_clock if clock_value is ... else clock_value
        if effective_clock:
            try:
                candidate["quoted_at"] = infer_response_datetime(session["date"], session.get("rfq_t"), effective_clock).isoformat()
                candidate["timestamp_basis"] = ("message_clock_inferred_next_day_MYT_review_required"
                    if candidate["quoted_at"][:10] != session["date"] else
                    "message_clock_on_rfq_date_MYT_review_required")
            except ValueError:
                candidate["warnings"].append("Invalid message time; not inferred")
        period_ids = resolve_periods(label, periods)
        matched = [s.structure_id for s in structures if s.period_id in period_ids
                   and s.product == product and s.buy_put_strike == Decimal(buy_s)
                   and s.sell_put_strike == (Decimal(sell_s) if sell_s is not None else None)]
        candidate["mapping_status"] = "ambiguous" if len(period_ids) > 1 or len(matched) > 1 else "out_of_scope"
        if len(period_ids) == 1 and len(matched) == 1:
            candidate.update(structure_id=matched[0], mapping_status="matched")
        try:
            structure = next((s for s in structures if s.structure_id == candidate['structure_id']), None)
            if structure is None and product == OUTRIGHT_PUT:
                structure = requested_structure(dict(structure_id='unmapped', period_id='unmapped',
                    product=OUTRIGHT_PUT, buy_put_strike=buy_s))
            prices = (structure_quote_values(values, structure, derive=True) if structure else
                      QuoteValues.from_dict(QuoteValues.derive_missing(values, derive_net=False)))
            candidate.update(values=prices.to_dict(), **prices.price_summary())
            if prices.effective_net is None:
                candidate["warnings"].append("Net premium missing; review required")
            if prices.arithmetic_status in ("mismatch", "invalid_leg_order_or_values"):
                candidate["warnings"].append("Net and leg prices disagree; resolve before approval")
        except ValueError as exc:
            candidate.update(arithmetic_status="invalid", calculated_net=None)
            candidate["warnings"].append(str(exc))
        candidates.append(candidate)
        consumed.add(line_no)
        return candidate

    def table_quote(line_no, index, buy, sell, values, layout):
        candidate = add(line_no, column_periods[index], buy, sell, values, layout)
        table['quotes'].append((candidate, index))
        return candidate

    for line_no, raw_line in enumerate(lines, 1):
        text = raw_line.strip()
        if not text:
            continue
        clock = CLOCK.search(text)
        if clock:
            source_clock = clock.group(1)
            text = text[:clock.start()] + text[clock.end():]
            text = text.strip(" :[]")
            if not text:
                consumed.add(line_no)
                continue
        # Markdown copies may escape the surrounding BBG table brackets.
        # Normalize only the working text; raw source evidence is unchanged.
        text = re.sub(r"\\([\[\]])", r"\1", text).strip("[] ")
        if line_no in leg_lines:
            header_pairs = column_periods = block_period = None
            leg_header = False
            table = pending_swap = None
            continue

        correction = re.fullmatch(rf"(.+?)\s+({NUMBER})p?\s*/\s*({NUMBER})p?\s+\$?({NUMBER})\s+instead[.!]?", text, re.I)
        if correction and resolve_periods(correction[1], periods):
            corrections.append((line_no, correction.groups(), clock.group(1) if clock else None))
            continue

        # Multiple explicitly priced spreads in one prose line share only the
        # tenor and swap stated ON THAT LINE; never carry a tenor across prose.
        prose_prices = list(re.finditer(rf"({NUMBER})p?\s*/\s*({NUMBER})p?\s*@\s*\$?({NUMBER})(?!\d|\.\d)", text, re.I))
        if prose_prices:
            label = re.sub(r'^(?:for|fpr)\s+(?:the\s+)?', '', text[:prose_prices[0].start()], flags=re.I).strip(' :')
            if resolve_periods(label, periods):
                swaps = re.findall(rf'\bswap\s+ref\s+\$?({NUMBER})', text, re.I)
                swap = swaps[0] if len(swaps) == 1 else None
                for price in prose_prices:
                    candidate = add(line_no, label, price[1], price[2],
                        dict(net_premium=price[3], swap_ref=swap), 'prose_spreads')
                    if len(swaps) > 1:
                        candidate['warnings'].append('Conflicting swap references; confirm before approval')
                shorthand_pair = None
                header_pairs = column_periods = block_period = None
                leg_header = False
                continue

        shorthand_header = re.fullmatch(rf'({NUMBER})p?\s*/\s*({NUMBER})p?\s+p/s', text, re.I)
        if shorthand_header:
            shorthand_pair = shorthand_header.groups()
            shorthand_header_line = line_no
            shorthand_groups.append([])
            header_pairs = column_periods = block_period = None
            leg_header = False
            consumed.add(line_no)
            continue
        shorthand = re.fullmatch(rf"([A-Za-z0-9'’\-]+)\s+\.{{2,3}}\s*/\s*({NUMBER})", text)
        if shorthand_pair and shorthand and resolve_periods(shorthand[1], periods):
            # FO-confirmed single-price p/s shorthand: .../price is net premium.
            # The full row match excludes two-sided prices and leg pairs.
            candidate = add(line_no, shorthand[1], *shorthand_pair,
                            {'net_premium': shorthand[2]}, 'slash_net_premium',
                            evidence_lines=[shorthand_header_line, line_no])
            shorthand_groups[-1].append(candidate)
            continue
        # An unrelated content line closes the active shorthand price block.
        shorthand_pair = None

        # 1. CITI-like block header
        m_citi_header = re.search(r"(?:Net\s+Prem(?:ium)?\s+)?Lower\s+Put\s+Higher\s+Put", text, re.I)
        if m_citi_header:
            leg_header, block_period, block_swap = True, None, None
            header_pairs = column_periods = None
            consumed.add(line_no)
            continue

        block = re.match(r"^(.+?)\s*\(\s*swap\s+ref\s+\$?(" + NUMBER + r")\s*\)\s*(.*)", text, re.I)
        if block:
            block_period, block_swap, remainder = block.groups()
            consumed.add(line_no)
            if remainder.strip():
                nums = _numbers(remainder.strip(), 5)
                if nums and nums[0] and nums[1]:
                    add(line_no, block_period, nums[1], nums[0],
                        dict(net_premium=nums[2], sell_leg_premium=nums[3], buy_leg_premium=nums[4], swap_ref=block_swap),
                        "tenor_blocks_with_legs")
            continue

        if leg_header and block_period:
            nums = _numbers(text, 5)
            if nums and nums[0] and nums[1]:
                add(line_no, block_period, nums[1], nums[0],
                    dict(net_premium=nums[2], sell_leg_premium=nums[3], buy_leg_premium=nums[4], swap_ref=block_swap),
                    "tenor_blocks_with_legs")
                continue

        # 2. MLI layout: "Q1'27 x87.10" followed by "72/62 ... 2.74/0.98"
        m_mli_header = re.fullmatch(r"([A-Za-z0-9'’\-]+)\s+x\s*(" + NUMBER + r")", text, re.I)
        if m_mli_header and resolve_periods(m_mli_header.group(1), periods):
            block_period = m_mli_header.group(1)
            block_swap = m_mli_header.group(2)
            header_pairs = column_periods = None
            consumed.add(line_no)
            continue

        m_mli_row = re.fullmatch(rf"({NUMBER})\s*/\s*({NUMBER})\s*(?:\.{{2,3}}|\:|\-)?\s*({NUMBER})\s*/\s*({NUMBER})", text)
        if block_period and m_mli_row:
            b_strk, s_strk, p_high, p_low = m_mli_row.groups()
            add(line_no, block_period, b_strk, s_strk,
                dict(buy_leg_premium=p_high, sell_leg_premium=p_low, swap_ref=block_swap), "mli_legs")
            continue

        # 3. TOTSA layout: "put spread low put high put swap"
        if re.fullmatch(r"put\s+spread\s+(?:upfront\s+premium\s+)?(?:Petronas\s+sell\s+)?low(?:er)?\s+put\s+(?:Petronas\s+buy\s+)?high(?:er)?\s+put\s+swap", text, re.I):
            leg_header = "totsa"
            header_pairs = column_periods = block_period = None
            consumed.add(line_no)
            continue
        if leg_header == "totsa":
            m_totsa = re.fullmatch(rf"([A-Za-z0-9'’\-]+)\s+({NUMBER}/{NUMBER})\s+({NUMBER})\s+({NUMBER})\s+({NUMBER})\s+({NUMBER})", text)
            if m_totsa:
                p_lbl, pair_txt, net_p, low_p, high_p, swp = m_totsa.groups()
                p_parts = pair_txt.split("/")
                add(line_no, p_lbl, p_parts[1], p_parts[0],
                    dict(net_premium=net_p, sell_leg_premium=low_p, buy_leg_premium=high_p, swap_ref=swp), "totsa_table")
                continue

        # 4. MSCG line-by-line: "1q27 72/62 1.76" followed by "ref=86.68"
        m_mscg = re.fullmatch(rf"([A-Za-z0-9'’\-]+)\s+({NUMBER}/{NUMBER})\s+(\$?{NUMBER})", text)
        if m_mscg and resolve_periods(m_mscg.group(1), periods):
            p_lbl, pair_txt, net_p = m_mscg.groups()
            p_parts = pair_txt.split("/")
            add(line_no, p_lbl, p_parts[0], p_parts[1], dict(net_premium=net_p.lstrip('$')), "mscg_line")
            continue
        if candidates and candidates[-1]['layout'] == 'mscg_line' and text.lower().startswith("ref="):
            detail = re.fullmatch(rf"ref=\s*({NUMBER})\s+({NUMBER})\s*\\?&\s*({NUMBER})", text, re.I)
            previous_clock = (candidates[-1].get('quoted_at') or '')[11:19]
            if detail and previous_clock == source_clock:
                candidates[-1]['values'].update(swap_ref=detail[1], buy_leg_premium=detail[2], sell_leg_premium=detail[3])
                candidates[-1]['source_lines'].append(line_no)
                consumed.add(line_no)
                continue
            nums = _numbers(text.split("=", 1)[1].strip(), 1)
            if nums is not None:
                candidates[-1]["values"]["swap_ref"] = nums[0]
                candidates[-1]['source_lines'].append(line_no)
                consumed.add(line_no)
                continue

        # 5. Transposed layouts. Bind swap rows before OR after quotes to this
        # table only; never attach a subsequent table's swap values backwards.
        if re.match(r"^swap(?:\s+ref)?\s", text, re.I):
            tokens = re.sub(r"^swap(?:\s+ref)?\s+", "", text, flags=re.I)
            nums = _numbers(tokens, len(column_periods) if column_periods else len(tokens.split()))
            if nums is not None:
                if table is not None and column_periods:
                    if table['quotes'] or table['chains']:
                        # Between two tables this could be the old table's
                        # footer OR the new table's prefix. Do not guess.
                        following = ''
                        for next_line in lines[line_no:]:
                            following = re.sub(r"\\([\[\]])", r"\1", CLOCK.sub('', next_line)).strip(" :[]")
                            if following:
                                break
                        if _table_labels(following, periods):
                            continue  # retain as unmapped source for FO review
                    table['swaps'].append((line_no, nums))
                else:
                    pending_swap = (line_no, nums)
                continue

        labels = _table_labels(text, periods)
        if labels:
            column_periods = labels
            column_swaps = None
            table = dict(periods=labels, swaps=[], chains={}, quotes=[])
            tables.append(table)
            if pending_swap and len(pending_swap[1]) == len(labels):
                table['swaps'].append(pending_swap)
            pending_swap = None
            header_pairs = block_period = None
            leg_header = False
            consumed.add(line_no)
            continue

        if column_periods:
            # NATIXIS option chain layout e.g. "Buy 72P  2.68  3.57  6.32  4.95"
            m_chain = re.fullmatch(r"(Buy|Sell)\s*(" + NUMBER + r")P?\s+(.+)", text, re.I)
            if m_chain:
                side, strike_val, nums_str = m_chain.groups()
                nums = _numbers(nums_str, len(column_periods))
                if nums:
                    table['chains'].setdefault((side.lower(), Decimal(strike_val)), []).append((line_no, nums, source_clock))
                    continue

            pair = PAIR.match(text)
            if pair:
                rem = text[pair.end():].strip()
                # ICBC format cell: "1.72 (2.65/0.93)"
                cell_pattern = re.compile(rf"({NUMBER})\s*\(({NUMBER})\s*/\s*({NUMBER})\)")
                cell_matches = list(cell_pattern.finditer(rem))
                if len(cell_matches) == len(column_periods) and not cell_pattern.sub('', rem).strip():
                    for idx, cm in enumerate(cell_matches):
                        net_val, buy_val, sell_val = cm.groups()
                        table_quote(line_no, idx, pair.group(1), pair.group(2),
                            dict(net_premium=net_val, buy_leg_premium=buy_val, sell_leg_premium=sell_val,
                                 swap_ref=(column_swaps or [None]*len(cell_matches))[idx]), "icbc_table")
                    consumed.add(line_no)
                    continue

                nums = _numbers(rem, len(column_periods))
                if nums is None and '\t' in raw_line:
                    # Preserve empty cells only when actual tab separators give
                    # their coordinates. Never pad a short space-delimited row.
                    raw_pair = PAIR.search(raw_line)
                    cells = raw_line[raw_pair.end():].split('\t') if raw_pair else []
                    if cells and not cells[0].strip():
                        cells = cells[1:]
                    if len(cells) == len(column_periods):
                        nums = _numbers(' '.join(cell.strip() or '-' for cell in cells), len(column_periods))
                if nums is not None:
                    for index, label in enumerate(column_periods):
                        if nums[index] is not None:
                            table_quote(line_no, index, pair.group(1), pair.group(2),
                                dict(net_premium=nums[index], swap_ref=(column_swaps or [None] * len(nums))[index]), "strike_rows")
                    consumed.add(line_no)
                    continue

        # 6. Tenor Rows (CIMB, ANZ, MACQ, JPM, BNP)
        # Slash-separated leg premiums are data under the prior strike header,
        # not a new set of strike pairs. Preserve supplied net separately.
        if header_pairs:
            row = text.split(maxsplit=1)
            if len(row) == 2 and resolve_periods(row[0], periods):
                cells = row[1].split()
                leg_cells = [re.fullmatch(rf"({NUMBER})/({NUMBER})", cell) for cell in cells]
                if len(cells) == len(header_pairs) and all(leg_cells):
                    for (buy, sell), cell in zip(header_pairs, leg_cells):
                        add(line_no, row[0], buy, sell,
                            dict(buy_leg_premium=cell[1], sell_leg_premium=cell[2]), "paired_leg_rows")
                    continue
        pair_matches = list(PAIR.finditer(text))
        if len(pair_matches) >= 2 and not resolve_periods(text.split()[0], periods):
            pending_swap = None
            first_pair_pos = pair_matches[0].start()
            prefix = text[:first_pair_pos].strip()
            suffix = text[pair_matches[-1].end():].strip()
            header_pairs = [(m.group(1), m.group(2)) for m in pair_matches]
            if re.search(r"Swap\s+Ref|Ref", prefix, re.I):
                swap_pos = "first"
            elif re.search(r"Swap\s+Ref|Ref", suffix, re.I):
                swap_pos = "last"
            else:
                swap_pos = "none"
            column_periods = block_period = None
            leg_header = False
            consumed.add(line_no)
            continue

        if header_pairs:
            # Check BNP Date Range tenor e.g. "Jan-27 Mar-27 86.61 1.77 1.38 2.90 4.54"
            m_bnp = re.match(r"^([A-Za-z]{3}[\s'’\-]*\d{2,4}\s+[A-Za-z]{3}[\s'’\-]*\d{2,4})\s+([0-9.]+.*)$", text)
            if m_bnp:
                tenor_str, nums_str = m_bnp.groups()
                expected_num_count = len(header_pairs) + (1 if swap_pos != "none" else 0)
                nums = _numbers(nums_str, expected_num_count)
                if nums:
                    swp = nums[0] if swap_pos == "first" else (nums[-1] if swap_pos == "last" else None)
                    p_nums = nums[1:] if swap_pos == "first" else (nums[:-1] if swap_pos == "last" else nums)
                    for idx, (b, s) in enumerate(header_pairs):
                        if p_nums[idx]:
                            add(line_no, tenor_str, b, s, dict(net_premium=p_nums[idx], swap_ref=swp), "tenor_rows")
                    consumed.add(line_no)
                    continue

            # Standard Tenor row: e.g. "Q1'27 $1.74 $1.39 ... $87.16" or "1Q27 87.20 1.75 1.39 ..."
            m_row = re.match(r"^([A-Za-z0-9'’\-]+)\s+(\$?" + NUMBER + r"(?:\s|$).*)$", text)
            if m_row:
                tenor_str, nums_str = m_row.groups()
                expected_num_count = len(header_pairs) + (1 if swap_pos != "none" else 0)
                nums = _numbers(nums_str, expected_num_count)
                if nums is not None:
                    swp = nums[0] if swap_pos == "first" else (nums[-1] if swap_pos == "last" else None)
                    p_nums = nums[1:] if swap_pos == "first" else (nums[:-1] if swap_pos == "last" else nums)
                    for index, (buy, sell) in enumerate(header_pairs):
                        if p_nums[index] is not None:
                            add(line_no, tenor_str, buy, sell, dict(net_premium=p_nums[index], swap_ref=swp), "tenor_rows")
                    consumed.add(line_no)
                    continue

        # Do not carry an old layout through an unrecognized header/tenor
        if re.search(r"\b(?:prem|premium|put|tenor|swap|structure)\b", text, re.I):
            header_pairs = column_periods = block_period = None
            leg_header = False
            table = pending_swap = None

    # A separately timed "swap level ... respectively" supplement can attach
    # only when every shorthand group lists the same unique period order.
    for number, raw in enumerate(lines, 1):
        if not re.fullmatch(r'swap\s+level', CLOCK.sub('', raw).strip(' :'), re.I):
            continue
        refs, values = [number], []
        end = None
        for offset, following in enumerate(lines[number:], number + 1):
            token = following.strip()
            if not token:
                continue
            if re.fullmatch(r'respectively[.]?', token, re.I):
                refs.append(offset)
                end = offset
                break
            if not re.fullmatch(NUMBER, token):
                break
            values.append(token)
            refs.append(offset)
        groups_before = [g for g in shorthand_groups if g and max(q['source_lines'][0] for q in g) < number]
        orders = [[tuple(resolve_periods(q['period_label'], periods)) for q in g] for g in groups_before]
        # Allow whitespace and uppercase sender names between the price block
        # and its supplement; another pricing block makes the reference unclear.
        between = lines[max(n for g in groups_before for q in g for n in q['source_lines']):number - 1] if groups_before else []
        adjacent = all(not line.strip() or re.fullmatch(r'[A-Z]+(?:\s+[A-Z]+)+', line.strip()) for line in between)
        if (end and values and orders and all(order == orders[0] for order in orders)
                and len(values) == len(orders[0]) and all(len(ids) == 1 for ids in orders[0])
                and len(set(orders[0])) == len(orders[0]) and adjacent):
            for group in groups_before:
                for candidate, swap in zip(group, values):
                    if candidate['values'].get('swap_ref') is None:
                        candidate['values']['swap_ref'] = swap
                        candidate['source_lines'] = sorted(set(candidate['source_lines'] + refs))
                        candidate['swap_timestamp'] = CLOCK.search(raw).group(1) if CLOCK.search(raw) else None
            consumed.update(refs)

    # Assemble chains per table using exact Decimal keys. Repeated conflicting
    # legs and differently timed legs remain unmapped, not last-write-wins.
    for table in tables:
        chains, column_periods = table['chains'], table['periods']
        for s in structures:
            b_key = ("buy", s.buy_put_strike)
            s_key = ("sell", s.sell_put_strike)
            if s.product == OUTRIGHT_PUT and b_key in chains:
                period = next(p for p in periods if p.period_id == s.period_id)
                bought = chains[b_key]
                if len({(tuple(n), t) for _, n, t in bought}) == 1:
                    number, nums, quote_clock = bought[0]
                    for idx, label in enumerate(column_periods):
                        if resolve_periods(label, periods) == [period.period_id] and nums[idx] is not None:
                            refs = [n for n, _, _ in bought]
                            candidate = add(number, period.label, str(s.buy_put_strike), None,
                                dict(net_premium=nums[idx]), 'outright_put_chain',
                                evidence_lines=refs, clock_value=quote_clock)
                            table['quotes'].append((candidate, idx))
                            consumed.update(refs)
            elif b_key in chains and s_key in chains:
                bought, sold = chains[b_key], chains[s_key]
                if len({(tuple(n), t) for _, n, t in bought}) > 1 or len({(tuple(n), t) for _, n, t in sold}) > 1:
                    continue
                b_line, b_nums, b_clock = bought[0]
                s_line, s_nums, s_clock = sold[0]
                if b_clock != s_clock:
                    continue
                p = next((p for p in periods if p.period_id == s.period_id), None)
                for c_idx, cp in enumerate(column_periods):
                    if p and resolve_periods(cp, periods) == [p.period_id]:
                        if b_nums[c_idx] is not None and s_nums[c_idx] is not None:
                            refs = sorted({line for line, _, _ in bought + sold})
                            candidate = add(b_line, p.label, str(s.buy_put_strike), str(s.sell_put_strike),
                                dict(buy_leg_premium=b_nums[c_idx], sell_leg_premium=s_nums[c_idx],
                                     swap_ref=None), "option_chains", evidence_lines=refs, clock_value=b_clock)
                            table['quotes'].append((candidate, c_idx))
                            consumed.update(refs)
        # Swap rows may follow the table. Conflicting references require review.
        if table['swaps']:
            signatures = {tuple(nums) for _, nums in table['swaps']}
            for candidate, idx in table['quotes']:
                if len(signatures) == 1:
                    candidate['values']['swap_ref'] = table['swaps'][0][1][idx]
                    refs = [line for line, _ in table['swaps']]
                    candidate['source_lines'] = sorted(set(candidate['source_lines'] + refs))
                    consumed.update(refs)
                else:
                    candidate['warnings'].append('Conflicting swap references; confirm before approval')

    # Map explicitly located individual puts to requested structures. Conflicting
    # repeated strike prices remain unmapped, never last-write-wins.
    groups = {}
    for group, clock, label, strike, value, swap, refs in leg_facts:
        period_ids = resolve_periods(label, periods)
        if len(period_ids) == 1:
            groups.setdefault((group, clock, period_ids[0]), {}).setdefault(strike, []).append((value, swap, refs))
    for (_, clock, period_id), puts in groups.items():
        for structure in structures:
            if structure.period_id != period_id:
                continue
            values, refs, ambiguous = {}, [], False
            for field, strike in (("buy_leg_premium", structure.buy_put_strike), ("sell_leg_premium", structure.sell_put_strike)):
                if strike is None:
                    continue
                observations = puts.get(strike, [])
                if len({(Decimal(v), Decimal(s) if s is not None else None) for v, s, _ in observations}) > 1:
                    ambiguous = True
                elif observations:
                    values[field] = observations[0][0]
                    swap = observations[0][1]
                    if swap is not None:
                        if values.get('swap_ref') is not None and Decimal(values['swap_ref']) != Decimal(swap):
                            ambiguous = True
                        values['swap_ref'] = swap
                    refs.extend(n for _, _, ns in observations for n in ns)
            if values and not ambiguous:
                period = next(p for p in periods if p.period_id == period_id)
                add(min(refs), period.label, str(structure.buy_put_strike),
                    str(structure.sell_put_strike) if structure.sell_put_strike is not None else None,
                    values, 'individual_puts', evidence_lines=refs, clock_value=clock)
                consumed.update(refs)

    # A later breakdown can supplement an earlier net matrix. Preserve the net
    # quote's clock; join only unique, identical supplied net/swap values.
    for leg in list(candidates):
        if leg.get('product') == OUTRIGHT_PUT:
            continue  # No spread arithmetic or complementary sold leg exists.
        if leg['layout'] not in ('paired_leg_rows', 'individual_puts', 'mscg_line') or not leg['structure_id'] or not leg['quoted_at']:
            continue
        peers = [q for q in candidates if q is not leg and q['structure_id'] == leg['structure_id']
                 and q['values'].get('net_premium') is not None
                 and q['quoted_at'] <= leg['quoted_at']
                 and (q['quoted_at'] == leg['quoted_at'] or
                      (leg['layout'] == 'mscg_line' and leg['values'].get('net_premium') is not None))
                 and q['layout'] not in ('paired_leg_rows', 'individual_puts', 'mscg_line')
                 and (leg['values'].get('net_premium') is None or
                      Decimal(q['values']['net_premium']) == Decimal(leg['values']['net_premium']))]
        if len(peers) == 1:
            net = peers[0]
            if all(net['values'].get(k) is None or v is None or Decimal(net['values'][k]) == Decimal(v)
                   for k, v in leg['values'].items()):
                net['values'].update({k: v for k, v in leg['values'].items() if v is not None})
                net['values'] = QuoteValues.derive_missing(net['values'], derive_net=False)
                net['source_lines'] = sorted(set(net['source_lines'] + leg['source_lines']))
                candidates.remove(leg)

    _merge_ordered_put_table(lines, periods, candidates, consumed)

    # Apply explicit corrections after attaching table footers and leg evidence.
    # Supersede only one unambiguous earlier observation and retain its history.
    for number, (label, buy, sell, net), correction_clock in corrections:
        peers = [q for q in candidates if q['source_lines'][0] < number
                 and resolve_periods(q['period_label'], periods) == resolve_periods(label, periods)
                 and Decimal(q['buy_put_strike']) == max(Decimal(buy), Decimal(sell))
                 and q['sell_put_strike'] is not None
                 and Decimal(q['sell_put_strike']) == min(Decimal(buy), Decimal(sell))]
        previous = peers[0] if len(peers) == 1 and peers[0]['structure_id'] else None
        values = dict(previous['values']) if previous else {}
        values['net_premium'] = net
        corrected = add(number, label, buy, sell, values, 'explicit_correction', clock_value=correction_clock)
        if previous:
            corrected['correction_history'] = previous.get('correction_history', []) + [
                dict(values=deepcopy(previous['values']), quoted_at=previous['quoted_at'],
                     source_lines=list(previous['source_lines']))]
            corrected['source_lines'] = sorted(set(previous['source_lines'] + [number]))
            candidates.remove(previous)
        corrected['warnings'].append('Explicit price correction; review original and corrected source')

    # Exact duplicate observations collapse but preserve every source occurrence.
    unique = {}
    for candidate in candidates:
        # Late table metadata has the same decimal contract as inline values.
        try:
            structure = next((s for s in structures if s.structure_id == candidate['structure_id']), None)
            if structure is None and candidate.get('product') == OUTRIGHT_PUT:
                structure = requested_structure(dict(structure_id='unmapped', period_id='unmapped',
                    product=OUTRIGHT_PUT, buy_put_strike=candidate['buy_put_strike']))
            prices = (structure_quote_values(candidate['values'], structure, derive=True) if structure else
                      QuoteValues.from_dict(QuoteValues.derive_missing(candidate['values'], derive_net=False)))
            candidate.update(values=prices.to_dict(), **prices.price_summary())
            if prices.arithmetic_status in ('mismatch', 'invalid_leg_order_or_values'):
                warning = 'Net and leg prices disagree; resolve before approval'
                if warning not in candidate['warnings']:
                    candidate['warnings'].append(warning)
            elif prices.arithmetic_status == 'consistent':
                warning = 'Net and leg prices disagree; resolve before approval'
                if warning in candidate['warnings']:
                    candidate['warnings'].remove(warning)
        except ValueError as exc:
            candidate['arithmetic_status'] = 'invalid'
            if str(exc) not in candidate['warnings']:
                candidate['warnings'].append(str(exc))
        key = fingerprint({k: candidate[k] for k in ("period_label", "buy_put_strike", "sell_put_strike", "values", "quoted_at")}, VERSION)
        if key in unique:
            unique[key]["source_lines"].extend(candidate["source_lines"])
        else:
            unique[key] = candidate
    candidates = list(unique.values())
    for candidate in candidates:
        peers = [q for q in candidates if candidate["structure_id"] and q["structure_id"] == candidate["structure_id"]]
        candidate["conflict"] = len(peers) > 1
    for number, line in enumerate(lines, 1):
        if number not in consumed and line.strip():
            issues.append(dict(source_line=number, text=line, reason="Not mapped; inspect source before approval"))
    mapped = {q["structure_id"] for q in candidates if q["structure_id"]}
    direct = {q["structure_id"] for q in candidates if q["structure_id"] and not q["conflict"] and q.get('effective_net') is not None}
    return dict(parser_version=VERSION, review_status='review_required',
                candidates=candidates, unmapped_lines=issues,
                missing_structure_ids=[s.structure_id for s in structures if s.structure_id not in mapped],
                expected_count=len(structures),
                coverage=dict(direct_count=len(direct), expected_count=len(structures),
                              missing_count=len(structures) - len(direct)),
                source_lines=[dict(line=i, text=text) for i, text in enumerate(lines, 1)])


def manual_quote_draft(session):
    """A review-only draft: no invented message, price, timestamp or CP response."""
    _, structures = validate_request(session['delivery_periods'], session['requested_structures'])
    return dict(parser_version=VERSION, entry_mode='manual', review_status='review_required',
        candidates=[], unmapped_lines=[], source_lines=[], expected_count=len(structures),
        missing_structure_ids=[s.structure_id for s in structures],
        coverage=dict(direct_count=0, expected_count=len(structures), missing_count=len(structures)))


def reviewed_quote_timestamp(raw, session):
    """User-supplied clock uses the shared overnight policy; explicit dates stay explicit."""
    if not isinstance(raw, str) or not raw.strip():
        raise ValueError('Enter a quote time for each manually entered structure')
    text = raw.strip()
    if re.fullmatch(r'\d{4}|\d{6}', text):
        text = f'{text[:2]}:{text[2:4]}:{text[4:] or "00"}'
    try:
        if re.fullmatch(r'\d{2}:\d{2}(?::\d{2})?', text):
            return infer_response_datetime(session['date'], session.get('rfq_t'), text).isoformat()
        if not re.fullmatch(r'\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}(?::\d{2}(?:\.\d+)?)?(?:Z|[+-]\d{2}:\d{2})?', text):
            raise ValueError('format')
        stamp = datetime.fromisoformat(text.replace('Z', '+00:00'))
        return (stamp.replace(tzinfo=MYT) if stamp.tzinfo is None else stamp.astimezone(MYT)).isoformat()
    except ValueError as exc:
        raise ValueError('Enter a valid quote time (HH:MM:SS) or full ISO date/time in MYT') from exc


def approve_quotes(draft, body, session, previous, *, reviewer, reviewed_at):
    """Explicit row choices, immutable source and server-owned audit metadata."""
    if body.get("terms_confirmed") is not True:
        raise ValueError("Confirm the selected structures, USD/bbl units and quote terms before approval")
    selections = body.get("selections")
    if not isinstance(selections, list) or not selections or len(selections) > len(session["requested_structures"]):
        raise ValueError("Select at least one quote, at most one per requested structure")
    requested = {s["structure_id"] for s in session["requested_structures"]}
    request_objects = {s['structure_id']: requested_structure(s) for s in session['requested_structures']}
    candidates = {c["candidate_id"]: c for c in draft["result"]["candidates"]}
    source_lines = draft["raw_text"].splitlines()
    quote_rows, seen = [], set()
    note = body.get("review_note", "")
    if not isinstance(note, str) or len(note) > 2000:
        raise ValueError("Review note must be text of at most 2,000 characters")
    message_id = fingerprint({"text": draft["raw_text"], "parsed_at": draft["parsed_at"]}, VERSION)
    for selection in selections:
        if not isinstance(selection, dict) or set(selection) - {"candidate_id", "source_line", "structure_id", "values", "reason", "change_confirmed", "quoted_at"}:
            raise ValueError("Unsupported quote review fields")
        structure_id = selection.get("structure_id")
        if structure_id not in requested or structure_id in seen:
            raise ValueError("Choose exactly one quote for each selected requested structure")
        seen.add(structure_id)
        candidate = candidates.get(selection.get("candidate_id"))
        if selection.get("candidate_id") is not None and candidate is None:
            raise ValueError("Unknown source candidate; parse again")
        manual = candidate is None
        manual_entry = draft.get('entry_mode') == 'manual'
        if manual and manual_entry:
            original_values, lines = {}, []
        elif manual:
            line = selection.get("source_line")
            if type(line) is not int or not 1 <= line <= len(source_lines) or not source_lines[line - 1].strip():
                raise ValueError("Manual mapping requires a non-empty original source line")
            original_values, lines = {}, [line]
        else:
            original_values, lines = candidate["values"], candidate["source_lines"]
        supplied = selection.get("values", original_values)
        if not isinstance(supplied, dict) or set(supplied) - ALLOWED_QUOTE_FIELDS:
            raise ValueError("Only net, optional leg premiums and swap reference can be edited")
        values = structure_quote_values(supplied, request_objects[structure_id], derive=True)
        if values.effective_net is None or values.arithmetic_status == "invalid_leg_order_or_values":
            raise ValueError("Resolve missing net or invalid leg prices before approval")
        if candidate and 'Conflicting swap references; confirm before approval' in candidate['warnings'] and values.swap_ref is None:
            raise ValueError('Resolve conflicting swap references before approval')
        reason = selection.get("reason", "")
        if not isinstance(reason, str) or len(reason) > 1000:
            raise ValueError("Quote change reason must be text of at most 1,000 characters")
        orig_dict = QuoteValues.from_dict(original_values).to_dict() if original_values else {}
        needs_reason = manual or (candidate and (candidate["structure_id"] != structure_id or
            candidate["conflict"] or values.to_dict() != orig_dict))
        if 'quoted_at' in selection:
            reviewed_time = reviewed_quote_timestamp(selection['quoted_at'], session)
            needs_reason = needs_reason or reviewed_time != (candidate or {}).get('quoted_at')
        replacing = any(q["structure_id"] == structure_id for q in (previous or {}).get("quotes", []))
        confirmed = selection.get('change_confirmed', False)
        if type(confirmed) is not bool:
            raise ValueError('Change confirmation must be a boolean')
        if (needs_reason or replacing) and not reason.strip() and not confirmed:
            raise ValueError("Confirm each manual mapping, correction, conflict choice or replacement")
        quoted_at = candidate.get('quoted_at') if candidate else None
        timestamp_basis = candidate.get('timestamp_basis') if candidate else None
        if 'quoted_at' in selection:
            quoted_at = reviewed_time
            timestamp_basis = 'user_entered_quote_time_MYT'
        elif manual_entry:
            raise ValueError('Enter a quote time for each manually entered structure')
        elif not quoted_at:
            # Arrival was explicitly supplied by the reviewer. Do not claim it
            # was extracted from a chat block or substitute the computer clock.
            quoted_at = draft['received_at']
            timestamp_basis = 'user_provided_arrival_MYT'
        quote_rows.append(dict(structure_id=structure_id, **values.to_dict(), **values.price_summary(), review_status="approved",
            terms_confirmed=True, reviewed_by=reviewer, reviewed_at=reviewed_at,
            received_at=draft["received_at"], quoted_at=quoted_at, timestamp_basis=timestamp_basis,
            quote_type="unspecified", source_message_id=message_id,
            source_evidence=dict(source_lines=lines, candidate=deepcopy(candidate), original_values=original_values),
            review_method="manual_entry" if manual_entry else "manual_mapping" if manual else "reviewed_extraction", review_reason=reason.strip(),
            change_confirmed=confirmed))
    result = deepcopy(previous or {})
    result.setdefault("source_messages", [])
    if previous and not result["source_messages"]:
        result["source_messages"].append(dict(raw_text=previous.get("raw_text"), provenance="previous_saved_response"))
    result["source_messages"].append(dict(source_message_id=message_id, raw_text=draft["raw_text"],
        parsed_at=draft["parsed_at"], parser_version=VERSION, extraction=deepcopy(draft["result"]),
        review_note=note.strip(), reviewed_by=reviewer, reviewed_at=reviewed_at,
        entry_mode=draft.get('entry_mode', 'parsed'),
        selected_structure_ids=sorted(seen), base_revision_id=draft["base_revision_id"]))
    merged = {q["structure_id"]: q for q in result.get("quotes", [])}
    merged.update({q["structure_id"]: q for q in quote_rows})
    block_times = [q['quoted_at'] for q in merged.values() if q.get('quoted_at')]
    result.update(cp_name=draft["cp_name"], raw_text=draft["raw_text"], rfq_a=draft["rfq_a"],
        received_at=draft["received_at"], quotes=list(merged.values()), review_status="approved",
        first_quoted_at=min(block_times) if block_times else None,
        response_coverage="complete" if set(merged) == requested else "partial",
        missing_structure_ids=sorted(requested - set(merged)),
        coverage=dict(direct_count=len(merged), expected_count=len(requested),
                      missing_count=len(requested - set(merged))))
    return result


def revise_saved_quotes(record, session, edits, *, reviewer, reviewed_at):
    """Revise approved prices in place without replacing immutable source evidence."""
    if not isinstance(edits, list) or not edits:
        raise ValueError('Edit at least one saved quote before re-approving')
    requested = {s['structure_id'] for s in session['requested_structures']}
    request_objects = {s['structure_id']: requested_structure(s) for s in session['requested_structures']}
    result = deepcopy(record)
    quotes = {q['structure_id']: q for q in result.get('quotes', [])}
    seen = set()
    changed_count = 0
    for edit in edits:
        if (not isinstance(edit, dict) or 'structure_id' not in edit
                or set(edit) - {'structure_id', 'values', 'quoted_at'}):
            raise ValueError('Unsupported saved quote edit')
        key = edit['structure_id']
        if key not in requested or key not in quotes or key in seen:
            raise ValueError('Edit exactly one existing quote per requested structure')
        seen.add(key)
        changes = edit.get('values', {})
        if not isinstance(changes, dict) or (not changes and 'quoted_at' not in edit) or set(changes) - set(FIELDS):
            raise ValueError('Only quote prices, volumes and swap reference can be edited')
        quote = quotes[key]
        before = {field: quote.get(field) for field in FIELDS}
        before_time = quote.get('quoted_at')
        new_time = reviewed_quote_timestamp(edit['quoted_at'], session) if 'quoted_at' in edit else before_time
        values = structure_quote_values({**before, **changes}, request_objects[key], derive=True)
        if values.effective_net is None or values.arithmetic_status == 'invalid_leg_order_or_values':
            raise ValueError('Resolve missing net or invalid leg prices before re-approval')
        if values.to_dict() == QuoteValues.from_dict(before).to_dict() and new_time == before_time:
            continue
        changed_count += 1
        quote.setdefault('edit_history', []).append(dict(values=before, quoted_at=before_time,
            timestamp_basis=quote.get('timestamp_basis'), reviewed_by=quote.get('reviewed_by'),
            reviewed_at=quote.get('reviewed_at')))
        quote.update(values.to_dict())
        quote.update(values.price_summary())
        if 'quoted_at' in edit:
            quote.update(quoted_at=new_time, timestamp_basis='user_entered_quote_time_MYT')
        quote.update(review_status='approved', reviewed_by=reviewer, reviewed_at=reviewed_at,
                     review_method='manual_correction', review_reason='In-place reviewed quote correction',
                     change_confirmed=True)
    if not changed_count:
        raise ValueError('No quote values or times changed')
    result['quotes'] = list(quotes.values())
    result['review_status'] = 'approved'
    times = [q['quoted_at'] for q in result['quotes'] if q.get('quoted_at')]
    result['first_quoted_at'] = min(times) if times else None
    return result
