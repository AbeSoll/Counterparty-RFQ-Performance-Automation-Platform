"""
table_parsers.py
================
Parsers for counterparties that respond via Bloomberg Chat structured tables.

Supported CPs:
  Single-row-per-tenor  : ANZ, CIMB, NATIXIS, SUMITOMO, MERCURIA, SCB
  Dual-row-per-tenor    : CITI, BNP, JPM, MACQUARIE

Input format accepted:
  • Tab-separated text from Bloomberg "Copy Formatted Table" button
  • Space-aligned plain text (fallback)
"""
from __future__ import annotations

import re
from datetime import datetime
from typing import List, Optional, Tuple

from cp_parser.base_parser import BaseCPParser
from cp_parser.models import CPQuote, TenorQuote
from cp_parser.normalizers import (
    clean_price,
    detect_band,
    extract_table_rows,
    normalize_tenor,
    normalize_tenor_fuzzy,
    safe_float,
    split_table_line,
)


# ===========================================================================
# ANZ
# ---------------------------------------------------------------------------
# Format (both bands in ONE row per tenor):
#   Tenor | Swap Ref | ATM Buy | $5 Sell | [unused] | $5 Net Prem |
#          $10 Sell | [unused] | $10 Net Prem
# Observed column indices (0-based): 0=tenor, 1=swap, 2=atm, 3=sell5,
#   5=prem5, 6=sell10, 8=prem10
# ===========================================================================
class ANZParser(BaseCPParser):
    CP_NAME = "ANZ"
    FORMAT_DESCRIPTION = "BBG table — Tenor|Swap|ATM|$5Sell|_|$5Prem|$10Sell|_|$10Prem"

    # Expected column positions — tolerant ±1 if a column is missing
    _COL_TENOR  = 0
    _COL_SWAP   = 1
    _COL_ATM    = 2
    _COL_SELL5  = 3
    _COL_PREM5  = 5   # index 4 is sometimes blank/put-strike col
    _COL_SELL10 = 6
    _COL_PREM10 = 8
    _COMPACT_ROW = re.compile(
        r"^(?P<tenor>\S+)\s+(?P<spread>[\d.]+\s*/\s*[\d.]+)\s*&\s*(?P<lower10>[\d.]+)\s+(?P<prem5>[\d.]+)\s*&\s*(?P<prem10>[\d.]+)$"
    )

    def _parse(self, raw_text: str, rfq_a: Optional[datetime]) -> CPQuote:
        quotes: List[TenorQuote] = []
        errors: List[str] = []
        for line in raw_text.splitlines():
            compact = self._COMPACT_ROW.match(line.strip())
            if not compact:
                continue
            try:
                tenor = normalize_tenor(compact.group("tenor"))
                atm, lower5 = (clean_price(value) for value in compact.group("spread").split("/"))
                lower10 = clean_price(compact.group("lower10"))
                prem5 = clean_price(compact.group("prem5"))
                prem10 = clean_price(compact.group("prem10"))
                quotes.append(TenorQuote(tenor, "-5", atm, lower5, prem5, atm))
                quotes.append(TenorQuote(tenor, "-10", atm, lower10, prem10, atm))
            except (ValueError, IndexError) as exc:
                errors.append(f"ANZ compact row parse error: {exc}")
        if quotes:
            return self._make_quote(self.CP_NAME, rfq_a, quotes, raw_text, errors)
        rows = extract_table_rows(raw_text, skip_header=True)

        for row in rows:
            tenor_raw = row[self._COL_TENOR] if len(row) > self._COL_TENOR else ""
            tenor = normalize_tenor(tenor_raw)
            if not tenor:
                continue

            try:
                swap = clean_price(row[self._COL_SWAP])
                atm  = clean_price(row[self._COL_ATM])

                if len(row) >= 9:
                    sell5  = clean_price(row[3])
                    prem5  = clean_price(row[5])
                    sell10 = clean_price(row[6])
                    prem10 = clean_price(row[8])
                else:
                    # 7 columns (empty spacing columns stripped)
                    sell5  = clean_price(row[3])
                    prem5  = clean_price(row[4])
                    sell10 = clean_price(row[5])
                    prem10 = clean_price(row[6])

                quotes.append(TenorQuote(tenor, "-5",  atm, sell5,  prem5,  swap))
                quotes.append(TenorQuote(tenor, "-10", atm, sell10, prem10, swap))
            except (IndexError, ValueError) as e:
                errors.append(f"ANZ row parse error ({tenor}): {e}")

        return self._make_quote(self.CP_NAME, rfq_a, quotes, raw_text, errors)


# ===========================================================================
# BNP
# ---------------------------------------------------------------------------
# Format (DUAL-row per tenor, first 4 rows = -5 band, next 4 = -10):
#   tenor | swap ref | put spread (ATM/Lower) | offer
# Q1 labelled as "Jan27-Mar27"
# ===========================================================================
class BNPParser(BaseCPParser):
    CP_NAME = "BNP"
    FORMAT_DESCRIPTION = "BBG table — tenor|swap|ATM/Lower|offer  (8 rows: first4=-5, last4=-10)"

    def _parse(self, raw_text: str, rfq_a: Optional[datetime]) -> CPQuote:
        quotes: List[TenorQuote] = []
        errors: List[str] = []
        rows = extract_table_rows(raw_text, skip_header=True)

        data_rows: List[Tuple[str, float, float, float, float]] = []
        for row in rows:
            if len(row) < 3:
                continue
            tenor = normalize_tenor(row[0])
            if not tenor:
                continue
            try:
                swap = safe_float(row[1])
                spread_str = row[2]   # e.g. "80.65/75.65"
                offer = clean_price(row[3] if len(row) > 3 else row[-1])

                if "/" in spread_str:
                    parts = spread_str.split("/")
                    atm   = safe_float(parts[0])
                    lower = safe_float(parts[1])
                else:
                    atm   = swap
                    lower = safe_float(spread_str)

                data_rows.append((tenor, swap, atm, lower, offer))
            except (IndexError, ValueError) as e:
                errors.append(f"BNP row parse error: {e}")

        # Determine band per row by strike difference
        for tenor, swap, atm, lower, prem in data_rows:
            band = detect_band(atm, lower)
            quotes.append(TenorQuote(tenor, band, atm, lower, prem, swap))

        return self._make_quote(self.CP_NAME, rfq_a, quotes, raw_text, errors)


# ===========================================================================
# CITI
# ---------------------------------------------------------------------------
# Format (DUAL-row per tenor):
#   Month | ATM Strike | Lower Put | Premium
# Band detected from (ATM − Lower) ≈ 5 or 10
# Swap ref = ATM Strike (no separate swap column)
# ===========================================================================
class CITIParser(BaseCPParser):
    CP_NAME = "CITI"
    FORMAT_DESCRIPTION = "BBG table — Month|ATM Strike|Lower Put|Premium  (2 rows/tenor)"

    def _parse(self, raw_text: str, rfq_a: Optional[datetime]) -> CPQuote:
        quotes: List[TenorQuote] = []
        errors: List[str] = []
        rows = extract_table_rows(raw_text, skip_header=True)

        for row in rows:
            if len(row) < 4:
                continue
            tenor = normalize_tenor_fuzzy(row[0])
            if not tenor:
                continue
            try:
                atm   = clean_price(row[1])
                lower = clean_price(row[2])
                prem  = clean_price(row[3])
                band  = detect_band(atm, lower)
                quotes.append(TenorQuote(tenor, band, atm, lower, prem, atm))
            except (ValueError, IndexError) as e:
                errors.append(f"CITI row error ({tenor}): {e}")

        return self._make_quote(self.CP_NAME, rfq_a, quotes, raw_text, errors)


# ===========================================================================
# CIMB
# ---------------------------------------------------------------------------
# Format (both bands in ONE row per tenor):
#   [Tenor] | Swap Ref | +5 OTM | +10 OTM
# Strikes not provided — derived from swap_ref ± band
# ===========================================================================
class CIMBParser(BaseCPParser):
    CP_NAME = "CIMB/I"
    FORMAT_DESCRIPTION = "BBG table — Tenor|Swap|+5OTM|+10OTM  (1 row/tenor, no strikes)"

    def _parse(self, raw_text: str, rfq_a: Optional[datetime]) -> CPQuote:
        quotes: List[TenorQuote] = []
        errors: List[str] = []
        rows = extract_table_rows(raw_text, skip_header=True)

        for row in rows:
            if len(row) < 3:
                continue
            tenor = normalize_tenor(row[0])
            if not tenor:
                continue
            try:
                swap  = clean_price(row[1])
                prem5 = clean_price(row[2])
                prem10 = clean_price(row[3]) if len(row) > 3 else 0.0

                # Strikes derived (CIMB does not provide them explicitly)
                atm  = round(swap, 2)
                quotes.append(TenorQuote(tenor, "-5",  atm, round(atm - 5,  2), prem5,  swap))
                quotes.append(TenorQuote(tenor, "-10", atm, round(atm - 10, 2), prem10, swap))
            except (ValueError, IndexError) as e:
                errors.append(f"CIMB row error ({tenor}): {e}")

        return self._make_quote(self.CP_NAME, rfq_a, quotes, raw_text, errors)


# ===========================================================================
# JPM
# ---------------------------------------------------------------------------
# Format (DUAL-row per tenor):
#   Tenor | Ref | Put1 (ATM) | Put2 (lower) | Premium
# Tenor format: "27-Jan", "1Q27" — reversed, needs normaliser
# ===========================================================================
class JPMParser(BaseCPParser):
    CP_NAME = "JPM"
    FORMAT_DESCRIPTION = "BBG table — Tenor(reversed)|Ref|Put1|Put2|Premium  (2 rows/tenor)"

    def _parse(self, raw_text: str, rfq_a: Optional[datetime]) -> CPQuote:
        quotes: List[TenorQuote] = []
        errors: List[str] = []
        rows = extract_table_rows(raw_text, skip_header=True)

        for row in rows:
            if len(row) < 5:
                continue
            tenor = normalize_tenor(row[0])
            if not tenor:
                continue
            try:
                swap = clean_price(row[1])
                put1 = clean_price(row[2])
                put2 = clean_price(row[3])
                prem = clean_price(row[4])

                # Detect protection band from quoted strikes difference
                band = detect_band(put1, put2)

                # Derive exact unrounded strikes directly from unrounded Swap Ref
                atm   = swap
                width = 5.0 if band == "-5" else 10.0
                lower = round(swap - width, 4)

                quotes.append(TenorQuote(tenor, band, atm, lower, prem, swap))
            except (ValueError, IndexError) as e:
                errors.append(f"JPM row error ({tenor}): {e}")

        return self._make_quote(self.CP_NAME, rfq_a, quotes, raw_text, errors)


# ===========================================================================
# MACQUARIE
# ---------------------------------------------------------------------------
# Formats:
#   Format A (7 cols, single row per tenor):
#     Tenor | Swap Ref | Bought Put Strike | 5 USD Sold Put | Offer | 10 USD Sold Put | Offer
#   Format B (5 cols, dual row per tenor):
#     Tenor | Swap Ref | Sell Put Strike | Buy Put Strike | Premium
# ===========================================================================
class MACQParser(BaseCPParser):
    CP_NAME = "MACQ"
    FORMAT_DESCRIPTION = "BBG table — Supports 7-col single-row or 5-col dual-row"

    def _parse(self, raw_text: str, rfq_a: Optional[datetime]) -> CPQuote:
        quotes: List[TenorQuote] = []
        errors: List[str] = []
        rows = extract_table_rows(raw_text, skip_header=True)

        for row in rows:
            if len(row) < 4:
                continue
            tenor = normalize_tenor(row[0])
            if not tenor:
                continue
            try:
                if len(row) >= 7:
                    # Format A: Single row per tenor with both -5 and -10 bands
                    swap   = clean_price(row[1])
                    atm    = clean_price(row[2])
                    sell5  = clean_price(row[3])
                    prem5  = clean_price(row[4])
                    sell10 = clean_price(row[5])
                    prem10 = clean_price(row[6])
                    quotes.append(TenorQuote(tenor, "-5",  atm, sell5,  prem5,  swap))
                    quotes.append(TenorQuote(tenor, "-10", atm, sell10, prem10, swap))
                elif len(row) >= 5:
                    # Format B: Dual row per tenor
                    swap  = clean_price(row[1])
                    lower = clean_price(row[2])
                    atm   = clean_price(row[3])
                    prem  = clean_price(row[4])
                    band  = detect_band(atm, lower)
                    quotes.append(TenorQuote(tenor, band, atm, lower, prem, swap))
            except (ValueError, IndexError) as e:
                errors.append(f"MACQ row error ({tenor}): {e}")

        return self._make_quote(self.CP_NAME, rfq_a, quotes, raw_text, errors)


# ===========================================================================
# NATIXIS
# ---------------------------------------------------------------------------
# Format (both bands in ONE row, NO strikes):
#   [Tenor] | Swap | ATM-5 PS | ATM-10 PS
# ===========================================================================
class NATIXISParser(BaseCPParser):
    CP_NAME = "NATIXIS"
    FORMAT_DESCRIPTION = "BBG table — Tenor|Swap|ATM-5PS|ATM-10PS  (1 row/tenor, no strikes)"

    def _parse(self, raw_text: str, rfq_a: Optional[datetime]) -> CPQuote:
        quotes: List[TenorQuote] = []
        errors: List[str] = []
        rows = extract_table_rows(raw_text, skip_header=True)

        for row in rows:
            if len(row) < 3:
                continue
            tenor = normalize_tenor(row[0])
            if not tenor:
                continue
            try:
                swap   = clean_price(row[1])
                prem5  = clean_price(row[2])
                prem10 = clean_price(row[3]) if len(row) > 3 else 0.0
                atm    = round(swap, 2)
                quotes.append(TenorQuote(tenor, "-5",  atm, round(atm - 5,  2), prem5,  swap))
                quotes.append(TenorQuote(tenor, "-10", atm, round(atm - 10, 2), prem10, swap))
            except (ValueError, IndexError) as e:
                errors.append(f"NATIXIS row error ({tenor}): {e}")

        return self._make_quote(self.CP_NAME, rfq_a, quotes, raw_text, errors)


# ===========================================================================
# SUMITOMO
# ---------------------------------------------------------------------------
# Format identical to NATIXIS (both bands in ONE row):
#   Tenor | Swap | ATM-5 PS | ATM-10 PS
# ===========================================================================
class SUMITOMOParser(BaseCPParser):
    CP_NAME = "SUMI"
    FORMAT_DESCRIPTION = "BBG table — Tenor|Swap|ATM-5PS|ATM-10PS  (1 row/tenor, no strikes)"

    def _parse(self, raw_text: str, rfq_a: Optional[datetime]) -> CPQuote:
        quotes: List[TenorQuote] = []
        errors: List[str] = []
        rows = extract_table_rows(raw_text, skip_header=True)

        for row in rows:
            if len(row) < 3:
                continue
            tenor = normalize_tenor(row[0])
            if not tenor:
                continue
            try:
                swap   = clean_price(row[1])
                prem5  = clean_price(row[2])
                prem10 = clean_price(row[3]) if len(row) > 3 else 0.0
                atm    = round(swap, 2)
                quotes.append(TenorQuote(tenor, "-5",  atm, round(atm - 5,  2), prem5,  swap))
                quotes.append(TenorQuote(tenor, "-10", atm, round(atm - 10, 2), prem10, swap))
            except (ValueError, IndexError) as e:
                errors.append(f"SUMI row error ({tenor}): {e}")

        return self._make_quote(self.CP_NAME, rfq_a, quotes, raw_text, errors)


# ===========================================================================
# MERCURIA
# ---------------------------------------------------------------------------
# Format (both bands in ONE row):
#   [Tenor] | ATM | $5PS | $10PS
# Swap ref = ATM column
# ===========================================================================
class MERCURIAParser(BaseCPParser):
    CP_NAME = "MERC"
    FORMAT_DESCRIPTION = "BBG table — Tenor|ATM|$5PS|$10PS  (1 row/tenor)"

    def _parse(self, raw_text: str, rfq_a: Optional[datetime]) -> CPQuote:
        quotes: List[TenorQuote] = []
        errors: List[str] = []
        rows = extract_table_rows(raw_text, skip_header=True)

        for row in rows:
            if len(row) < 3:
                continue
            tenor = normalize_tenor_fuzzy(row[0])
            if not tenor:
                continue
            try:
                atm    = clean_price(row[1])
                prem5  = clean_price(row[2])
                prem10 = clean_price(row[3]) if len(row) > 3 else 0.0
                quotes.append(TenorQuote(tenor, "-5",  atm, round(atm - 5,  2), prem5,  atm))
                quotes.append(TenorQuote(tenor, "-10", atm, round(atm - 10, 2), prem10, atm))
            except (ValueError, IndexError) as e:
                errors.append(f"MERC row error ({tenor}): {e}")

        return self._make_quote(self.CP_NAME, rfq_a, quotes, raw_text, errors)


# ===========================================================================
# SCB (Standard Chartered)
# ---------------------------------------------------------------------------
# TWO formats observed:
#
# Aug 11 compact (auto-detected if cols < 5):
#   [Tenor] | $5 ps | $10ps | Swap
#
# Aug 6 date-range (auto-detected if first col is a date):
#   StartDate | EndDate | ATM | Lower | Premium   (two separate tables)
# ===========================================================================
class SCBParser(BaseCPParser):
    CP_NAME = "SCBB/S"
    FORMAT_DESCRIPTION = "BBG table — auto-detects compact or date-range format"

    # Regex to detect a date like "01-Jan-27" or "01/01/27"
    _DATE_RE = re.compile(r"\d{2}[-/]\w{3}[-/]\d{2}", re.IGNORECASE)

    def _parse(self, raw_text: str, rfq_a: Optional[datetime]) -> CPQuote:
        rows = extract_table_rows(raw_text, skip_header=True)
        if not rows:
            return self._make_quote(self.CP_NAME, rfq_a, [], raw_text,
                                    ["No rows found"])

        # Detect format by first data cell
        if self._DATE_RE.match(rows[0][0]):
            return self._parse_date_range(rows, raw_text, rfq_a)
        else:
            return self._parse_compact(rows, raw_text, rfq_a)

    # ------------------------------------------------------------------
    # Compact format (Aug 11):  Tenor | $5ps | $10ps | Swap
    # ------------------------------------------------------------------
    def _parse_compact(self, rows, raw_text, rfq_a):
        quotes: List[TenorQuote] = []
        errors: List[str] = []

        for row in rows:
            if len(row) < 3:
                continue
            tenor = normalize_tenor(row[0])
            if not tenor:
                continue
            try:
                prem5  = clean_price(row[1])
                prem10 = clean_price(row[2])
                swap   = clean_price(row[3]) if len(row) > 3 else 0.0
                atm    = round(swap, 2)
                quotes.append(TenorQuote(tenor, "-5",  atm, round(atm - 5,  2), prem5,  swap))
                quotes.append(TenorQuote(tenor, "-10", atm, round(atm - 10, 2), prem10, swap))
            except (ValueError, IndexError) as e:
                errors.append(f"SCB compact row error ({tenor}): {e}")

        return self._make_quote(self.CP_NAME, rfq_a, quotes, raw_text, errors)

    # ------------------------------------------------------------------
    # Date-range format (Aug 6):
    #   StartDate | EndDate | ATM | Lower | Premium  (5 cols per row)
    #   First table  = -5 band, Second table = -10 band
    #   Tenor inferred from start/end dates
    # ------------------------------------------------------------------
    def _parse_date_range(self, rows, raw_text, rfq_a):
        quotes: List[TenorQuote] = []
        errors: List[str] = []

        # Split rows into two tables by detecting a gap (empty-ish or separator)
        # In practice, the two tables are sent as consecutive rows; we detect
        # the band from the strike difference (col2 - col3 ≈ 5 or 10)
        for row in rows:
            if len(row) < 5:
                continue
            try:
                tenor = self._date_range_to_tenor(row[0], row[1])
                atm   = clean_price(row[2])
                lower = clean_price(row[3])
                prem  = clean_price(row[4])
                band  = detect_band(atm, lower)
                quotes.append(TenorQuote(tenor, band, atm, lower, prem, atm))
            except (ValueError, IndexError) as e:
                errors.append(f"SCB date-range row error: {e}")

        return self._make_quote(self.CP_NAME, rfq_a, quotes, raw_text, errors)

    @staticmethod
    def _date_range_to_tenor(start: str, end: str) -> str:
        """
        Map date ranges to tenor:
          01-Jan-27 → 31-Jan-27  =  Jan27
          01-Feb-27 → 28-Feb-27  =  Feb27
          01-Mar-27 → 31-Mar-27  =  Mar27
          01-Jan-27 → 31-Mar-27  =  Q127
        """
        start_l = start.lower()
        end_l   = end.lower()

        if "jan" in start_l and "mar" in end_l:
            return "Q127"
        if "jan" in start_l:
            return "Jan27"
        if "feb" in start_l:
            return "Feb27"
        if "mar" in start_l:
            return "Mar27"
        raise ValueError(f"Cannot infer tenor from dates: {start} / {end}")
