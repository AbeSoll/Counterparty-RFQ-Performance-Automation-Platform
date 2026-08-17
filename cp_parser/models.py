"""
models.py — Core data structures for CP parsed quotes
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import List, Optional

EXPECTED_TENORS = ["Jan27", "Feb27", "Mar27", "Q127"]
EXPECTED_BANDS  = ["-5", "-10"]


@dataclass
class TenorQuote:
    """A single parsed quote for one tenor and one protection band."""

    tenor:        str    # Normalised: "Jan27" | "Feb27" | "Mar27" | "Q127"
    band:         str    # "-5" or "-10"
    atm_strike:   float  # upper put strike (ATM)
    lower_strike: float  # lower put strike (sold leg)
    premium:      float  # net put-spread premium USD/bbl
    swap_ref:     float  # ATM swap / forward reference price
    quote_type:   str = "Indic"

    @property
    def band_width(self) -> float:
        """Actual strike difference (should be ~5 or ~10)."""
        return round(self.atm_strike - self.lower_strike, 2)


@dataclass
class CPQuote:
    """Complete parsed response from one counterparty for one RFQ session."""

    cp_name:      str
    rfq_a:        Optional[datetime]   # timestamp of CP message
    quotes:       List[TenorQuote]
    raw_text:     str                  # original message preserved verbatim
    confidence:   float                # 0.0 = needs full review | 1.0 = fully confident
    parse_errors: List[str] = field(default_factory=list)

    # ------------------------------------------------------------------ #
    # Convenience helpers                                                  #
    # ------------------------------------------------------------------ #

    @property
    def is_complete(self) -> bool:
        """True if all 8 expected quotes (4 tenors × 2 bands) are present."""
        return len(self.quotes) == 8

    @property
    def quote_count(self) -> int:
        return len(self.quotes)

    def get_quote(self, tenor: str, band: str) -> Optional[TenorQuote]:
        for q in self.quotes:
            if q.tenor == tenor and q.band == band:
                return q
        return None

    def summary(self) -> str:
        lines = [
            f"CP: {self.cp_name}  |  Quotes: {self.quote_count}/8  "
            f"|  Confidence: {self.confidence:.0%}  "
            f"|  Complete: {self.is_complete}",
        ]
        for tenor in EXPECTED_TENORS:
            for band in EXPECTED_BANDS:
                q = self.get_quote(tenor, band)
                if q:
                    lines.append(
                        f"  {tenor:6s} {band:3s}  ATM={q.atm_strike:6.2f}  "
                        f"LwrPut={q.lower_strike:6.2f}  "
                        f"Prem={q.premium:5.2f}  Swap={q.swap_ref:6.2f}"
                    )
                else:
                    lines.append(f"  {tenor:6s} {band:3s}  *** MISSING ***")
        if self.parse_errors:
            lines.append("  Errors: " + " | ".join(self.parse_errors))
        return "\n".join(lines)

    def to_dict(self) -> dict:
        return {
            "cp_name":     self.cp_name,
            "rfq_a":       self.rfq_a.isoformat() if self.rfq_a else None,
            "confidence":  self.confidence,
            "is_complete": self.is_complete,
            "parse_errors": self.parse_errors,
            "quotes": [
                {
                    "tenor":        q.tenor,
                    "band":         q.band,
                    "atm_strike":   q.atm_strike,
                    "lower_strike": q.lower_strike,
                    "premium":      q.premium,
                    "swap_ref":     q.swap_ref,
                    "quote_type":   q.quote_type,
                }
                for q in self.quotes
            ],
        }
