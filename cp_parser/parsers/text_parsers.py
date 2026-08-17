"""
text_parsers.py
===============
Parsers for counterparties that respond via free-form plain text
(not Bloomberg structured tables).

Supported CPs:
  MLIL    (BofA/Merrill Lynch)  — "jan x80.85 / 81/76 ... 2.81"
  MS/MSCG (Morgan Stanley)      — comma-separated inline
  TOTSA                          — two labelled blocks (OTM-5 / OTM-10)
  ENGIE                          — "buy X put, sell Y put: Z"
  ICBC                           — "ref X / ATM/Lower put spread = Z"
"""
from __future__ import annotations

import re
from datetime import datetime
from typing import Dict, List, Optional, Tuple

from cp_parser.base_parser import BaseCPParser
from cp_parser.models import CPQuote, TenorQuote
from cp_parser.normalizers import detect_band, normalize_tenor, safe_float


# ===========================================================================
# MLIL (BofA / Merrill Lynch International)
# ---------------------------------------------------------------------------
# Format — grouped blocks, one tenor per block:
#
#   jan x80.85
#   81/76 ... 2.81     ← ATM/Lower ... premium  (diff≈5 → -5 band)
#   81/71 ... 4.91     ← ATM/Lower ... premium  (diff≈10 → -10 band)
#
#   feb x79.85
#   80/75 ... 2.78
#   80/70 ... 4.85
#   ...
# ===========================================================================
class MLILParser(BaseCPParser):
    CP_NAME = "MLIL"
    FORMAT_DESCRIPTION = "Free text — 'jan x80.85 / 81/76 ... 2.81'"

    # Matches: "jan x80.85"  or  "jan27 x80.85"  or  "q1 x79.95"
    _TENOR_LINE = re.compile(
        r"^(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec|q[1-4])[-\s]?(\d{2})?\b.*?x\s*([\d.]+)",
        re.IGNORECASE
    )
    # Matches: "81/76 ... 2.81"  or  "81/76...2.81"
    _QUOTE_LINE = re.compile(
        r"([\d.]+)\s*/\s*([\d.]+)\s*\.+\s*([\d.]+)"
    )

    def _parse(self, raw_text: str, rfq_a: Optional[datetime]) -> CPQuote:
        quotes: List[TenorQuote] = []
        errors: List[str] = []

        current_tenor: Optional[str] = None
        current_swap:  float = 0.0

        for line in raw_text.splitlines():
            line = line.strip()
            if not line:
                continue

            m_tenor = self._TENOR_LINE.match(line)
            if m_tenor:
                raw_tenor = m_tenor.group(1)
                yr_suffix = m_tenor.group(2)  # may be None
                # If year captured use it, else default to current hedging year
                tenor_str = raw_tenor + (yr_suffix if yr_suffix else "27")
                current_tenor = normalize_tenor(tenor_str)
                current_swap  = safe_float(m_tenor.group(3))
                continue

            m_quote = self._QUOTE_LINE.search(line)
            if m_quote and current_tenor:
                atm   = safe_float(m_quote.group(1))
                lower = safe_float(m_quote.group(2))
                prem  = safe_float(m_quote.group(3))
                band  = detect_band(atm, lower)
                swap  = current_swap if current_swap else atm
                quotes.append(TenorQuote(current_tenor, band, atm, lower, prem, swap))

        if not quotes:
            errors.append("MLIL: no quotes extracted — check format")

        return self._make_quote(self.CP_NAME, rfq_a, quotes, raw_text, errors)


# ===========================================================================
# MS / MSCG (Morgan Stanley)
# ---------------------------------------------------------------------------
# Format — two quote lines + one refs line:
#
#   jan27 74/64 4.5 offer, feb27 74/64 4.56 offer, ...   ← line A (band auto-detected)
#   jan27 74/69 2.61 offer, feb27 74/69 2.62 offer, ...  ← line B
#   refs jan27 74.27, feb27 73.81, mar27 73.4, q127 73.83
# ===========================================================================
class MSParser(BaseCPParser):
    CP_NAME = "MSCG"
    FORMAT_DESCRIPTION = "Free text — 'jan27 74/64 4.5 offer, ...'  +  'refs ...'"

    # Matches: "jan27 74/64 4.5 offer"
    _QUOTE_RE = re.compile(
        r"(\w+27|q1[-\s]?27)\s+([\d.]+)\s*/\s*([\d.]+)\s+([\d.]+)\s*offer",
        re.IGNORECASE,
    )
    # Matches: "jan27 74.27" in refs line
    _REF_RE = re.compile(
        r"(\w+27|q1[-\s]?27)\s+([\d.]+)", re.IGNORECASE
    )

    def _parse(self, raw_text: str, rfq_a: Optional[datetime]) -> CPQuote:
        quotes: List[TenorQuote] = []
        errors: List[str] = []
        swap_refs: Dict[str, float] = {}

        # Parse refs line first
        for line in raw_text.splitlines():
            if line.strip().lower().startswith("ref"):
                for m in self._REF_RE.finditer(line):
                    t = normalize_tenor(m.group(1))
                    if t:
                        swap_refs[t] = safe_float(m.group(2))

        # Parse quote lines
        for line in raw_text.splitlines():
            if line.strip().lower().startswith("ref"):
                continue
            for m in self._QUOTE_RE.finditer(line):
                tenor = normalize_tenor(m.group(1))
                if not tenor:
                    continue
                atm   = safe_float(m.group(2))
                lower = safe_float(m.group(3))
                prem  = safe_float(m.group(4))
                band  = detect_band(atm, lower)
                swap  = swap_refs.get(tenor, atm)
                quotes.append(TenorQuote(tenor, band, atm, lower, prem, swap))

        if not quotes:
            errors.append("MS/MSCG: no quotes extracted — check format")

        return self._make_quote(self.CP_NAME, rfq_a, quotes, raw_text, errors)


# ===========================================================================
# TOTSA
# ---------------------------------------------------------------------------
# Format — two labelled blocks:
#
#   Petronas buy ATM put and sell Put OTM-5
#   jan-27 80.80/75.80    2.59
#   feb-27 79.85/74.85    2.54
#   ...
#
#   Petronas buy ATM put and sell Put OTM-10
#   jan-27 80.80/70.80    4.52
#   ...
#   Ref is ATM strike
# ===========================================================================
class TOTSAParser(BaseCPParser):
    CP_NAME = "TOTSA"
    FORMAT_DESCRIPTION = "Free text — two OTM-5 / OTM-10 blocks"

    _BLOCK5_RE  = re.compile(r"OTM-?5", re.IGNORECASE)
    _BLOCK10_RE = re.compile(r"OTM-?10", re.IGNORECASE)
    # Matches: "jan-27 80.80/75.80  2.59"  or  "q1-27 79.85/74.85  2.53"  or  "mar-27 79/74  2.60"
    # Captures: group1=month/qtr, group2=year(optional), group3=atm, group4=lower, group5=prem
    _ROW_RE = re.compile(
        r"(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec|q[1-4])[-\s]?(\d{2})?\s+([\d.]+)\s*/\s*([\d.]+)\s+([\d.]+)",
        re.IGNORECASE,
    )

    def _parse(self, raw_text: str, rfq_a: Optional[datetime]) -> CPQuote:
        quotes: List[TenorQuote] = []
        errors: List[str] = []
        current_band: Optional[str] = None

        for line in raw_text.splitlines():
            line_s = line.strip()
            if not line_s:
                continue

            if self._BLOCK5_RE.search(line_s):
                current_band = "-5"
                continue
            if self._BLOCK10_RE.search(line_s):
                current_band = "-10"
                continue

            m = self._ROW_RE.search(line_s)
            if m and current_band:
                raw_month = m.group(1)
                yr_suffix = m.group(2)
                tenor_str = raw_month + (yr_suffix if yr_suffix else "27")
                tenor = normalize_tenor(tenor_str)
                if not tenor:
                    continue
                atm   = safe_float(m.group(3))
                lower = safe_float(m.group(4))
                prem  = safe_float(m.group(5))
                # TOTSA states "Ref is ATM strike"
                quotes.append(TenorQuote(tenor, current_band, atm, lower, prem, atm))

        if not quotes:
            errors.append("TOTSA: no quotes extracted — check OTM-5/OTM-10 block headers")

        return self._make_quote(self.CP_NAME, rfq_a, quotes, raw_text, errors)


# ===========================================================================
# ENGIE
# ---------------------------------------------------------------------------
# Format — one line per structure:
#
#   Jan27 buy 74.25 put, sell 69.25 put: 2.75
#   Jan27 buy 74.25 put, sell 64.25 put: 4.63
#   ...
# ===========================================================================
class ENGIEParser(BaseCPParser):
    CP_NAME = "ENGIE"
    FORMAT_DESCRIPTION = "Free text — 'Jan27 buy X put, sell Y put: Z'"

    _LINE_RE = re.compile(
        r"(\w+27|q127|q1[-\s]27)\s+buy\s+([\d.]+)\s+put[,\s]+sell\s+([\d.]+)\s+put\s*:\s*([\d.]+)",
        re.IGNORECASE,
    )

    def _parse(self, raw_text: str, rfq_a: Optional[datetime]) -> CPQuote:
        quotes: List[TenorQuote] = []
        errors: List[str] = []

        for line in raw_text.splitlines():
            m = self._LINE_RE.search(line.strip())
            if not m:
                continue
            tenor = normalize_tenor(m.group(1))
            if not tenor:
                continue
            atm   = safe_float(m.group(2))
            lower = safe_float(m.group(3))
            prem  = safe_float(m.group(4))
            band  = detect_band(atm, lower)
            quotes.append(TenorQuote(tenor, band, atm, lower, prem, atm))

        if not quotes:
            errors.append("ENGIE: no quotes extracted — check 'buy X put, sell Y put: Z' format")

        return self._make_quote(self.CP_NAME, rfq_a, quotes, raw_text, errors)


# ===========================================================================
# ICBC
# ---------------------------------------------------------------------------
# Format — grouped blocks:
#
#   Jan27 ref 74.35
#   74.35/69.35 put spread = 2.60 offer
#   74.35/64.35 put spread = 4.49 offer
#
#   Feb27 ref 73.85
#   ...
# ===========================================================================
class ICBCParser(BaseCPParser):
    CP_NAME = "ICBC"
    FORMAT_DESCRIPTION = "Free text — 'TenorYY ref X / ATM/Lower put spread = Z offer'"

    _TENOR_RE = re.compile(
        r"(\w+27|q1[-\s]?27)\s+ref\s+([\d.]+)", re.IGNORECASE
    )
    _QUOTE_RE = re.compile(
        r"([\d.]+)\s*/\s*([\d.]+)\s+put\s+spread\s*=\s*([\d.]+)\s*offer",
        re.IGNORECASE,
    )

    def _parse(self, raw_text: str, rfq_a: Optional[datetime]) -> CPQuote:
        quotes: List[TenorQuote] = []
        errors: List[str] = []
        current_tenor: Optional[str] = None
        current_swap:  float = 0.0

        for line in raw_text.splitlines():
            line_s = line.strip()
            if not line_s:
                continue

            m_tenor = self._TENOR_RE.search(line_s)
            if m_tenor:
                current_tenor = normalize_tenor(m_tenor.group(1))
                current_swap  = safe_float(m_tenor.group(2))
                continue

            m_quote = self._QUOTE_RE.search(line_s)
            if m_quote and current_tenor:
                atm   = safe_float(m_quote.group(1))
                lower = safe_float(m_quote.group(2))
                prem  = safe_float(m_quote.group(3))
                band  = detect_band(atm, lower)
                swap  = current_swap if current_swap else atm
                quotes.append(TenorQuote(current_tenor, band, atm, lower, prem, swap))

        if not quotes:
            errors.append("ICBC: no quotes extracted — check 'ref X / ATM/Lower put spread = Z' format")

        return self._make_quote(self.CP_NAME, rfq_a, quotes, raw_text, errors)
