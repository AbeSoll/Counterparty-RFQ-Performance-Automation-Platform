"""
universal_parser.py — Adaptive Multi-Format Universal Parser Engine
===================================================================
Handles unexpected format changes from any counterparty:
  • Day 1: CP sends TSV Table
  • Day 2: CP sends Free-Text / Bloomberg Chat bullets
  • Day 3: CP sends custom delimiters (| , - / @ :) or re-ordered columns
  • Day 4: CP sends combined/stacked structures

Uses fuzzy keyword matching, dynamic column detection, and line-level tokenization.
It is a guarded fallback for known financial structures, not an arbitrary-text NLP model.
"""
from __future__ import annotations

import re
from datetime import datetime
from typing import List, Optional, Tuple, Dict, Any

from cp_parser.base_parser import BaseCPParser
from cp_parser.contextual_blocks import (
    parse_contextual_spread_blocks,
)
from cp_parser.models import CPQuote, TenorQuote
from cp_parser.normalizers import (
    clean_price,
    detect_band,
    normalize_tenor,
    normalize_tenor_fuzzy,
    safe_float,
    split_table_line,
)


class UniversalAdaptiveParser(BaseCPParser):
    """
    Universal fallback for controlled RFQ Put Spread format variation
    (tables, mixed text, slash-delimited rows, and labelled sections).
    """
    CP_NAME = "UNIVERSAL"
    FORMAT_DESCRIPTION = "Universal Adaptive Regex & Token Stream Parser"

    # Regex patterns for line-by-line structure extraction
    # 1. Dual strikes with slash e.g. "Jan27 Put Spread 80.63/75.63 @ 2.71" or "80.63/75.63 @ 2.71"
    RE_SLASH_STRIKES = re.compile(
        r'(?i)\b([a-z]{3}[\s\-_]*\'?\d{0,2}|q[1-4][\s\-_]*\'?\d{0,2}|jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)'
        r'[\s\w\-\|\:,\(\)]*?'
        r'(\d{2,3}(?:\.\d{1,4})?)\s*[/\\-]\s*(\d{2,3}(?:\.\d{1,4})?)'
        r'[\s\w,a-z@:\(\)\$\/]*?'
        r'(\d{1,2}(?:\.\d{1,4})?)'
    )

    # 2. Tenor + Strike + Premium pattern with labels: "Jan27 ATM: 80.63, LWR: 75.63, PREM: 2.71"
    RE_LABELED = re.compile(
        r'(?i)\b([a-z]{3}[\s\-_]*\'?\d{0,2}|q[1-4][\s\-_]*\'?\d{0,2})'
        r'.*?(?:atm|strike|upper|k1)[:\s]+(\d{2,3}(?:\.\d{1,4})?)'
        r'.*?(?:lwr|lower|put|k2)[:\s]+(\d{2,3}(?:\.\d{1,4})?)'
        r'.*?(?:prem|premium|offer|price|p)[:\s]+(\d{1,2}(?:\.\d{1,4})?)'
    )

    # 3. Section Header Regexes (e.g. "$10 wide PS with same ATM strikes as above", "$5 wide PS", "10$ put spread")
    RE_SECTION_10 = re.compile(
        r'(?i)(?:\$?\s*10(?:\s*usd|\$)?\s*(?:wide|protection|band|ps|put\s*spread)|(?:-10|\b10\b)\s*(?:wide|ps|put\s*spread))'
    )
    RE_SECTION_5 = re.compile(
        r'(?i)(?:\$?\s*5(?:\s*usd|\$)?\s*(?:wide|protection|band|ps|put\s*spread)|(?:-5|\b5\b)\s*(?:wide|ps|put\s*spread))'
    )

    # 4. Tenor + Single Price (e.g. "Jan27 4.50" or "Jan27 @ 4.50" or "Jan27: 4.50")
    RE_TENOR_SINGLE = re.compile(
        r'(?i)^\s*([a-z]{3}[\s\-_]*\'?\d{0,2}|q[1-4][\s\-_]*\'?\d{0,2})'
        r'[\s:—–\-@\=]+'
        r'(\d{1,2}(?:\.\d{1,4})?)\s*$'
    )

    @staticmethod
    def _dual_band_widths(raw_text: str) -> List[str]:
        """Read ordered dual-premium widths from a table header when present."""
        width_pattern = re.compile(
            r"(?i)(?:[+\-]\s*)?(\d+(?:\.\d+)?)\s*(?:otm|wide)\b"
        )
        for line in raw_text.splitlines():
            matches = width_pattern.findall(line)
            if len(matches) < 2:
                continue
            labels: list[str] = []
            for value in matches:
                label = f"-{float(value):g}"
                if label not in labels:
                    labels.append(label)
            if len(labels) >= 2:
                return labels[:2]
        return []

    def _parse(self, raw_text: str, rfq_a: Optional[datetime]) -> CPQuote:
        errors: List[str] = []

        # Evaluate every independent strategy. A four-row false positive must not
        # short-circuit a more complete contextual or free-text interpretation.
        # Inline-reference and transposed-matrix strategies are orchestrated by
        # the factory because they require the active-tenor context.  Keeping
        # them out of this list prevents the same detector running twice.
        candidates = [
            ("universal.contextual_blocks", parse_contextual_spread_blocks(raw_text)),
            ("universal.dynamic_table", self._parse_dynamic_table(raw_text)),
            ("universal.line_tokens", self._parse_line_tokens(raw_text)),
        ]
        strategy, best = max(
            candidates,
            key=lambda item: len({(quote.tenor, quote.band) for quote in item[1]}),
        )
        result = self._make_quote(self.CP_NAME, rfq_a, best, raw_text, errors)
        result.selected_strategy = strategy
        result.provenance = {
            "selected_strategy": strategy,
            "quote_origin": "direct",
        }
        return result

    def _parse_dynamic_table(self, raw_text: str) -> List[TenorQuote]:
        """
        Dynamically detects table columns by classifying tokens into Tenor, Strikes, and Premiums.
        """
        lines = [line.strip() for line in raw_text.splitlines() if line.strip()]
        if not lines:
            return []

        quotes: List[TenorQuote] = []
        header_bands: List[str] = []
        header_tenor = None
        width_pattern = re.compile(
            r"(?i)(?:[+\-]\s*)?(\d+(?:\.\d+)?)\s*(?:otm|wide)\b"
        )

        for line in lines:
            # Width columns belong to the following block, in the stated order.
            # A tenor-labelled header applies only to that tenor.
            widths = width_pattern.findall(line)
            if widths:
                header_bands = [f"-{float(width):g}" for width in widths]
                prefix = line[:width_pattern.search(line).start()].strip().rstrip(":").strip()
                header_tenor = normalize_tenor(prefix)
                continue
            tokens = split_table_line(line)
            if len(tokens) < 2:
                continue

            # Identify tenor token
            tenor = None
            tenor_idx = -1
            for idx, tok in enumerate(tokens):
                t = normalize_tenor(tok)
                if t:
                    tenor = t
                    tenor_idx = idx
                    break

            if not tenor:
                continue

            # A matrix row has one tenor. Multi-tenor prose belongs to the
            # inline parser; its later tenor digits must never become prices.
            if sum(normalize_tenor(tok) is not None for tok in tokens) != 1:
                continue
            if '/' in line and re.search(r'\bswap\b', line, re.I):
                # The labelled line parser preserves a distinct swap ref.
                continue

            # Extract numeric tokens (excluding the tenor token itself)
            nums = []
            for idx, tok in enumerate(tokens):
                if idx == tenor_idx:
                    continue
                # Preserve explicit slash strikes (82.50/77.50) while
                # rejecting numbers embedded in labels or tenor tokens.
                for part in re.split(r"[/\\]", tok):
                    part = part.strip(',:;[]')
                    if re.fullmatch(r"\$?\d+(?:\.\d+)?", part):
                        nums.append(float(part.lstrip('$')))

            strikes = [n for n in nums if n >= 30.0]
            prems   = [n for n in nums if 0.01 <= n < 25.0]

            if header_bands:
                if header_tenor and tenor != header_tenor:
                    continue
                # Never guess which premium belongs to a missing/extra column.
                if len(prems) != len(header_bands) or not strikes:
                    continue
                if len(set(header_bands)) != len(header_bands):
                    continue
                ordered_strikes = sorted(strikes, reverse=True)
                swap = ordered_strikes[0]
                atm = (ordered_strikes[1] if len(ordered_strikes) > 1
                       and abs(swap - ordered_strikes[1]) < 1.0 else swap)
                for band, premium in zip(header_bands, prems):
                    lower = round(atm - abs(float(band)), 4)
                    explicit = any(abs(value - lower) < 0.0001 for value in strikes)
                    quotes.append(TenorQuote(
                        tenor, band, atm, lower, premium, swap,
                        strike_source="explicit" if explicit else "derived_from_configured_width",
                        structure_source="explicit_strike_columns" if explicit else "single_reference_dual_premium_row",
                    ))
                continue

            if len(prems) >= 2:
                if not strikes:
                    continue
                # Dual band in 1 row (like MACQ 7-col, ANZ, CIMB, SUMI)
                if header_bands:
                    dual_bands = header_bands
                    dual_premiums = prems[:2]
                else:
                    dual_bands = ["-5", "-10"]
                    dual_premiums = [min(prems[0], prems[1]), max(prems[0], prems[1])]

                sorted_s = sorted(strikes, reverse=True)
                atm = sorted_s[0] if len(sorted_s) >= 1 else 0.0
                swap = sorted_s[0]
                if len(sorted_s) >= 2 and abs(sorted_s[0] - sorted_s[1]) < 1.0:
                    swap = sorted_s[0]
                    atm  = sorted_s[1]

                lower_strikes = [s for s in sorted_s if s < atm - 1.0]
                dual_widths = [abs(float(label)) for label in dual_bands]
                derived_lowers = [round(atm - width, 4) for width in dual_widths]
                lwr5 = lower_strikes[0] if len(lower_strikes) >= 1 else derived_lowers[0]
                lwr10 = lower_strikes[-1] if len(lower_strikes) >= 2 else derived_lowers[1]
                strike_source = "explicit" if len(lower_strikes) >= 2 else "derived_from_configured_width"
                structure_source = (
                    "explicit_strike_columns"
                    if len(lower_strikes) >= 2
                    else "single_reference_dual_premium_row"
                )

                quotes.append(TenorQuote(
                    tenor, dual_bands[0], atm, lwr5, dual_premiums[0], swap,
                    strike_source=strike_source,
                    structure_source=structure_source,
                ))
                quotes.append(TenorQuote(
                    tenor, dual_bands[1], atm, lwr10, dual_premiums[1], swap,
                    strike_source=strike_source,
                    structure_source=structure_source,
                ))

            elif len(prems) == 1:
                prem = prems[0]
                if len(strikes) >= 3:
                    # [Swap Ref, Put 1, Put 2] e.g. JPM table
                    swap  = strikes[0]
                    put1  = strikes[1]
                    put2  = strikes[2]
                    band  = detect_band(max(put1, put2), min(put1, put2))
                    atm   = swap
                    width = 5.0 if band == "-5" else 10.0
                    lower = round(swap - width, 4)
                    quotes.append(TenorQuote(tenor, band, atm, lower, prem, swap))
                elif len(strikes) == 2:
                    s_max = max(strikes)
                    s_min = min(strikes)
                    band  = detect_band(s_max, s_min)
                    atm   = s_max
                    quotes.append(TenorQuote(tenor, band, atm, s_min, prem, atm))
                elif len(strikes) == 1:
                    atm = strikes[0]
                    line_str = " ".join(tokens)
                    band = "-10" if ("-10" in line_str or "10" in line_str and "5" not in line_str) else "-5"
                    lwr = round(atm - (10.0 if band == "-10" else 5.0), 4)
                    quotes.append(TenorQuote(tenor, band, atm, lwr, prem, atm))

        return quotes

    def _parse_line_tokens(self, raw_text: str) -> List[TenorQuote]:
        """
        Tokenizes lines and extracts structures via universal regexes with contextual section memory.
        """
        quotes: List[TenorQuote] = []
        lines = [l.strip() for l in raw_text.splitlines() if l.strip()]

        current_band: Optional[str] = None
        atm_memory: Dict[str, float] = {}

        for line in lines:
            # Check section header
            if self.RE_SECTION_10.search(line):
                current_band = "-10"
                continue
            elif self.RE_SECTION_5.search(line):
                current_band = "-5"
                continue

            # 1. Try Slash strikes (e.g. "Jan27 74/69 @ 2.66" or "Feb27 73.50/68.50 @ 2.62")
            m_slash = self.RE_SLASH_STRIKES.search(line)
            if m_slash:
                t_raw, k1_str, k2_str, prem_str = m_slash.groups()
                tenor = normalize_tenor(t_raw)
                if tenor:
                    k1 = float(k1_str)
                    k2 = float(k2_str)
                    atm = max(k1, k2)
                    lwr = min(k1, k2)
                    prem = float(prem_str)
                    band = detect_band(atm, lwr)
                    atm_memory[tenor] = atm
                    # Look for swap in line
                    m_swap = re.search(r'(?i)swap[:\s]+(\d{2,3}(?:\.\d{1,4})?)', line)
                    swap = float(m_swap.group(1)) if m_swap else atm
                    quotes.append(TenorQuote(tenor, band, atm, lwr, prem, swap))
                    continue

            # 2. Try Labeled format (e.g. "Jan27 ATM: 80.63, LWR: 75.63, PREM: 2.71")
            m_lbl = self.RE_LABELED.search(line)
            if m_lbl:
                t_raw, atm_str, lwr_str, prem_str = m_lbl.groups()
                tenor = normalize_tenor(t_raw)
                if tenor:
                    atm = float(atm_str)
                    lwr = float(lwr_str)
                    prem = float(prem_str)
                    band = detect_band(atm, lwr)
                    atm_memory[tenor] = atm
                    quotes.append(TenorQuote(tenor, band, atm, lwr, prem, atm))
                    continue

            # 3. Try Tenor + Single Price (inherits ATM and band from section/memory e.g. "Jan27 4.50")
            m_single = self.RE_TENOR_SINGLE.search(line)
            if m_single:
                t_raw, prem_str = m_single.groups()
                tenor = normalize_tenor(t_raw)
                if tenor:
                    prem = float(prem_str)
                    band = current_band or "-10"
                    atm = atm_memory.get(tenor, 0.0)
                    width = 5.0 if band == "-5" else 10.0
                    lwr = round(atm - width, 4) if atm > 0 else 0.0
                    quotes.append(TenorQuote(tenor, band, atm, lwr, prem, atm))
                    continue

        return quotes
