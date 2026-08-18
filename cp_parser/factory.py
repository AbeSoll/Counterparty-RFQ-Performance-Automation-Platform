"""
factory.py — CPParserFactory
Routes a raw Bloomberg Chat message to the correct CP-specific parser.
"""
from __future__ import annotations

from datetime import datetime
from typing import Dict, Optional, Type

from cp_parser.base_parser import BaseCPParser
from cp_parser.models import CPQuote
from cp_parser.parsers.table_parsers import (
    ANZParser,
    BNPParser,
    CITIParser,
    CIMBParser,
    JPMParser,
    MACQParser,
    MERCURIAParser,
    NATIXISParser,
    SCBParser,
    SUMITOMOParser,
)
from cp_parser.parsers.text_parsers import (
    ENGIEParser,
    ICBCParser,
    MLILParser,
    MSParser,
    TOTSAParser,
)


class CPParserFactory:
    """
    Routes raw CP chat text to the correct format-specific parser.

    Usage:
        factory = CPParserFactory()
        result  = factory.parse("CITI", raw_text, rfq_a_timestamp)
    """

    # Primary 15 canonical counterparties for UI selection & reporting
    CANONICAL_CPS = [
        "ANZ",
        "BNP",
        "CIMB",
        "CITI",
        "ENGIE",
        "ICBC",
        "JPM",
        "MACQ",
        "MERC",
        "MLIL",
        "MSCG",
        "NATIXIS",
        "SCB",
        "SUMI",
        "TOTSA",
    ]

    # Primary name & alias → parser class mapping
    _REGISTRY: Dict[str, Type[BaseCPParser]] = {
        "ANZ":       ANZParser,
        "BNP":       BNPParser,
        "CITI":      CITIParser,
        "CIMB":      CIMBParser,
        "CIMB/I":    CIMBParser,
        "JPM":       JPMParser,
        "MACQ":      MACQParser,
        "MLIL":      MLILParser,
        "BOFA":      MLILParser,
        "MSCG":      MSParser,
        "MS":        MSParser,
        "MORGAN STANLEY": MSParser,
        "NATIXIS":   NATIXISParser,
        "SCB":       SCBParser,
        "SCBB":      SCBParser,
        "SCBB/S":    SCBParser,
        "SUMI":      SUMITOMOParser,
        "SUMITOMO":  SUMITOMOParser,
        "TOTSA":     TOTSAParser,
        "ENGIE":     ENGIEParser,
        "MERC":      MERCURIAParser,
        "MERCURIA":  MERCURIAParser,
        "ICBC":      ICBCParser,
    }

    # Cache one instance per parser class for efficiency
    _instances: Dict[Type[BaseCPParser], BaseCPParser] = {}

    # ------------------------------------------------------------------ #

    def parse(
        self,
        cp_name: str,
        raw_text: str,
        rfq_a: Optional[datetime] = None,
        expected: int = 8,
    ) -> CPQuote:
        """
        Parse a raw Bloomberg Chat message for the given counterparty.

        Args:
            cp_name   : Counterparty identifier (e.g. "CITI", "MSCG", "SCB").
                        Case-insensitive. Handles aliases automatically.
            raw_text  : Raw text pasted from Bloomberg Chat
                        (either table text or free-form message).
            rfq_a     : Timestamp of the CP's response message.
                        If None, RFQ.A will be null in the output.
            expected  : Expected number of quotes for the active session.

        Returns:
            CPQuote with parsed TenorQuotes, confidence score,
            and any parse errors. Never raises.
        """
        parser = self._get_parser(cp_name)
        return parser.parse(raw_text, rfq_a, expected=expected)

    def supported_cps(self) -> list[str]:
        """Return list of the 15 canonical CP names."""
        return sorted(self.CANONICAL_CPS)

    def is_supported(self, cp_name: str) -> bool:
        return cp_name.upper().strip() in self._REGISTRY

    # ------------------------------------------------------------------ #
    # Internal                                                             #
    # ------------------------------------------------------------------ #

    def _get_parser(self, cp_name: str) -> BaseCPParser:
        key = cp_name.upper().strip()
        parser_cls = self._REGISTRY.get(key)

        if parser_cls is None:
            # Unknown CP — return a no-op parser that signals failure clearly
            return _UnknownCPParser(cp_name)

        if parser_cls not in self._instances:
            self._instances[parser_cls] = parser_cls()
        return self._instances[parser_cls]


# ---------------------------------------------------------------------------
# Fallback parser for unregistered CPs
# ---------------------------------------------------------------------------
class _UnknownCPParser(BaseCPParser):
    """Returned when the CP name is not in the registry."""

    def __init__(self, cp_name: str):
        self.CP_NAME = cp_name.upper()

    def _parse(self, raw_text: str, rfq_a: Optional[datetime]) -> CPQuote:
        return self._make_quote(
            self.CP_NAME, rfq_a, [], raw_text,
            [f"No parser registered for CP '{self.CP_NAME}'. "
             f"Add it to CPParserFactory._REGISTRY."],
            expected=8,
        )
