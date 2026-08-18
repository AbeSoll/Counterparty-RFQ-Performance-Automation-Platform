"""
factory.py — CPParserFactory
Routes a raw Bloomberg Chat message to the correct CP-specific parser.
"""
from __future__ import annotations

from datetime import datetime
from typing import Dict, Optional, Type

from cp_parser.base_parser import BaseCPParser
from cp_parser.models import CPQuote
from cp_parser.universal_parser import UniversalAdaptiveParser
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
    Routes raw CP chat text to the correct format-specific parser,
    with adaptive fallback to handle format changes (e.g. table vs free-text).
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
        Parse raw Bloomberg Chat message with adaptive multi-strategy fallback.
        If a CP switches from table to free-text (or vice-versa), the system
        automatically detects the pattern and extracts all quotes accurately.
        """
        # 1. Run primary designated parser for this CP
        primary_parser = self._get_parser(cp_name)
        primary_quote  = primary_parser.parse(raw_text, rfq_a, expected=expected)

        # If primary parser achieved full coverage with high confidence, return immediately
        if len(primary_quote.quotes) >= expected and primary_quote.confidence >= 0.85:
            return primary_quote

        # 2. Multi-Strategy Candidate Search
        candidates: List[CPQuote] = [primary_quote]

        # Run Universal Adaptive Parser
        univ_parser = self._get_instance(UniversalAdaptiveParser)
        univ_quote  = univ_parser.parse(raw_text, rfq_a, expected=expected)
        if len(univ_quote.quotes) > 0:
            candidates.append(univ_quote)

        # If still incomplete, evaluate across all other parser families
        if max(len(c.quotes) for c in candidates) < expected:
            for p_cls in set(self._REGISTRY.values()):
                if p_cls == type(primary_parser):
                    continue
                p_inst = self._get_instance(p_cls)
                c_quote = p_inst.parse(raw_text, rfq_a, expected=expected)
                if len(c_quote.quotes) > 0:
                    candidates.append(c_quote)

        # 3. Score and select best candidate
        def score(q: CPQuote) -> float:
            count = len(q.quotes)
            if count == expected:
                count_score = 1000.0
            elif count < expected:
                count_score = count * 100.0
            else:
                # Penalize over-parsing (e.g. parsing 16 quotes when only 8 expected)
                count_score = max(0.0, (expected * 100.0) - ((count - expected) * 200.0))

            conf = q.confidence or 0.0
            err_penalty = len(q.parse_errors) * 20.0
            return count_score + (conf * 50.0) - err_penalty

        best_candidate = max(candidates, key=score)

        # Ensure returned object preserves the user's selected CP name
        canonical_cp = cp_name.upper().strip()
        if best_candidate.cp_name != canonical_cp:
            return CPQuote(
                cp_name=canonical_cp,
                rfq_a=best_candidate.rfq_a,
                quotes=best_candidate.quotes,
                raw_text=best_candidate.raw_text,
                confidence=best_candidate.confidence,
                parse_errors=best_candidate.parse_errors,
                expected_count=expected,
            )

        return best_candidate

    def _get_instance(self, cls: Type[BaseCPParser]) -> BaseCPParser:
        if cls not in self._instances:
            self._instances[cls] = cls()
        return self._instances[cls]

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
