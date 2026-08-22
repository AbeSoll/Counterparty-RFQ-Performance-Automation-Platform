"""
base_parser.py — Abstract base class for all CP parsers
"""
from __future__ import annotations

import abc
from datetime import datetime
from typing import List, Optional

from cp_parser.models import CPQuote, TenorQuote


class BaseCPParser(abc.ABC):
    """
    Every CP parser must implement `parse()`.
    Subclasses should set `CP_NAME` and `FORMAT_DESCRIPTION` as class attributes.
    """

    CP_NAME: str = "UNKNOWN"
    FORMAT_DESCRIPTION: str = ""

    def parse(
        self,
        raw_text: str,
        rfq_a: Optional[datetime] = None,
        expected: int = 8,
    ) -> CPQuote:
        """
        Entry point. Wraps _parse() with top-level error handling so a
        catastrophic parse failure never crashes the caller — it returns a
        CPQuote with confidence=0.0 and a populated parse_errors list.
        """
        try:
            # Parsers may normalize a working copy, but the audit payload must
            # retain the clipboard input byte-for-byte (including whitespace).
            quote = self._parse(raw_text, rfq_a)
            quote.raw_text = raw_text
            if not quote.selected_strategy:
                quote.selected_strategy = self.__class__.__name__
            if not quote.provenance:
                quote.provenance = {
                    "selected_strategy": quote.selected_strategy,
                    "quote_origin": "direct",
                }
            if expected != 8 and quote.expected_count != expected:
                # Recalculate confidence for custom expected counts
                n = len(quote.quotes)
                confidence = (n / expected) * (0.95 if not quote.parse_errors else 0.75)
                quote.confidence = round(min(confidence, 1.0), 2)
                quote.expected_count = expected
            return quote
        except Exception as exc:  # noqa: BLE001
            return CPQuote(
                cp_name=self.CP_NAME,
                rfq_a=rfq_a,
                quotes=[],
                raw_text=raw_text,
                confidence=0.0,
                expected_count=expected,
                parse_errors=[f"Fatal parse error: {exc}"],
                selected_strategy=self.__class__.__name__,
                provenance={
                    "selected_strategy": self.__class__.__name__,
                    "quote_origin": "direct",
                },
                diagnostics={"fatal_error": str(exc)},
            )

    @abc.abstractmethod
    def _parse(
        self,
        raw_text: str,
        rfq_a: Optional[datetime],
    ) -> CPQuote:
        """Subclasses implement actual parsing logic here."""

    # ------------------------------------------------------------------ #
    # Shared helpers                                                       #
    # ------------------------------------------------------------------ #

    def _make_quote(
        self,
        cp_name: str,
        rfq_a: Optional[datetime],
        quotes: List[TenorQuote],
        raw_text: str,
        errors: List[str],
        expected: int = 8,
    ) -> CPQuote:
        """
        Construct a CPQuote and calculate a confidence score automatically.
        """
        n = len(quotes)
        confidence = (n / expected) * (0.95 if not errors else 0.75)
        confidence = min(confidence, 1.0)
        return CPQuote(
            cp_name=cp_name,
            rfq_a=rfq_a,
            quotes=quotes,
            raw_text=raw_text,
            confidence=round(confidence, 2),
            expected_count=expected,
            parse_errors=errors,
            selected_strategy=self.__class__.__name__,
            provenance={
                "selected_strategy": self.__class__.__name__,
                "quote_origin": "direct",
            },
        )
