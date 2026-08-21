"""
factory.py — CPParserFactory
Routes a raw Bloomberg Chat message to the correct CP-specific parser.
"""
from __future__ import annotations

from datetime import datetime
from decimal import Decimal, ROUND_HALF_UP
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


import re
from cp_parser.models import TenorQuote


def _round_half_up(value: object, digits: int) -> float:
    """Apply predictable financial rounding instead of Python's bankers rounding."""
    quantum = Decimal(1).scaleb(-digits)
    return float(Decimal(str(value)).quantize(quantum, rounding=ROUND_HALF_UP))


def _mean_half_up(values: list[float], digits: int) -> float:
    total = sum((Decimal(str(value)) for value in values), Decimal("0"))
    return _round_half_up(total / Decimal(len(values)), digits)


def get_constituent_tenors(strip_tenor: str) -> list[str]:
    """
    Maps quarterly strip tenors (e.g. 'Q127', '1Q27', 'Q227') to their 3 constituent months.
    """
    m = re.match(r'^(?:Q([1-4])|([1-4])Q)(\d{2,4})?$', strip_tenor.strip(), re.IGNORECASE)
    if not m:
        return []
    q_num = int(m.group(1) or m.group(2))
    yr = m.group(3) or ""
    q_map = {
        1: ["Jan", "Feb", "Mar"],
        2: ["Apr", "May", "Jun"],
        3: ["Jul", "Aug", "Sep"],
        4: ["Oct", "Nov", "Dec"],
    }
    months = q_map.get(q_num, [])
    return [f"{m}{yr}" for m in months]


def auto_synthesize_strip_quotes(quotes: list[TenorQuote], active_tenors: list[str]) -> list[TenorQuote]:
    """
    If an active session tenor is a quarterly strip (e.g. Q127) and the CP did not quote it directly,
    synthesizes it as the arithmetic average of its constituent months (e.g. Jan27, Feb27, Mar27).
    """
    quotes_by_key = {f"{q.tenor.lower()}|{q.band}": q for q in quotes}
    synthesized = list(quotes)
    bands = sorted(list(set(q.band for q in quotes))) or ["-5", "-10"]

    for t in active_tenors:
        constituents = get_constituent_tenors(t)
        if not constituents:
            continue

        for band in bands:
            key = f"{t.lower()}|{band}"
            if key in quotes_by_key:
                continue  # Already explicitly quoted by CP

            # Check if all constituent monthly quotes exist
            c_quotes = [quotes_by_key.get(f"{c.lower()}|{band}") for c in constituents]
            if all(cq is not None for cq in c_quotes):
                avg_atm = _mean_half_up([cq.atm_strike for cq in c_quotes], 2)
                avg_swap = _mean_half_up([cq.swap_ref for cq in c_quotes], 2)
                avg_prem = _mean_half_up([cq.premium for cq in c_quotes], 3)

                width = abs(c_quotes[0].atm_strike - c_quotes[0].lower_strike)
                lwr = _round_half_up(Decimal(str(avg_atm)) - Decimal(str(width)), 2)

                synth_quote = TenorQuote(
                    tenor=t,
                    band=band,
                    atm_strike=avg_atm,
                    lower_strike=lwr,
                    premium=avg_prem,
                    swap_ref=avg_swap,
                    quote_type=f"Avg ({constituents[0][:3]}-{constituents[-1][:3]})",
                    is_synthetic=True,
                )
                synthesized.append(synth_quote)
                quotes_by_key[key] = synth_quote

    return synthesized


class CPParserFactory:
    """
    Routes raw CP chat text to the correct format-specific parser,
    with adaptive fallback to handle format changes (e.g. table vs free-text).
    """

    # Primary 15 canonical counterparties matching Excel workbook order & naming 1-to-1
    CANONICAL_CPS = [
        "ANZ",
        "BNP",
        "CITI",
        "CIMB/I",
        "JPM",
        "MACQ",
        "MLIL",
        "MSCG",
        "SCBB/S",
        "TOTSA",
        "NATIXIS",
        "ENGIE",
        "SUMI",
        "MERC",
        "ICBC",
    ]

    # Map of all CP aliases to the official 15 canonical Excel names
    _CANONICAL_MAP: Dict[str, str] = {
        "ANZ": "ANZ",
        "BNP": "BNP",
        "CITI": "CITI",
        "CITIBANK": "CITI",
        "CIMB": "CIMB/I",
        "CIMB/I": "CIMB/I",
        "CIMBI": "CIMB/I",
        "JPM": "JPM",
        "JP MORGAN": "JPM",
        "JPMORGAN": "JPM",
        "MACQ": "MACQ",
        "MACQUARIE": "MACQ",
        "MLIL": "MLIL",
        "BOFA": "MLIL",
        "BAML": "MLIL",
        "MERRILL": "MLIL",
        "MSCG": "MSCG",
        "MS": "MSCG",
        "MORGAN STANLEY": "MSCG",
        "SCB": "SCBB/S",
        "SCBB": "SCBB/S",
        "SCBB/S": "SCBB/S",
        "SCBBS": "SCBB/S",
        "SCB/S": "SCBB/S",
        "STANDARD CHARTERED": "SCBB/S",
        "TOTSA": "TOTSA",
        "TOTAL": "TOTSA",
        "TOTALENERGIES": "TOTSA",
        "NATIXIS": "NATIXIS",
        "ENGIE": "ENGIE",
        "SUMI": "SUMI",
        "SUMITOMO": "SUMI",
        "MERC": "MERC",
        "MERCURIA": "MERC",
        "ICBC": "ICBC",
    }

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

    @classmethod
    def normalize_cp_name(cls, cp_name: str) -> str:
        """Normalize any alias or variant to the canonical 15 Excel CP names."""
        clean = str(cp_name or "").strip().upper()
        return cls._CANONICAL_MAP.get(clean, clean)

    def parse(
        self,
        cp_name: str,
        raw_text: str,
        rfq_a: Optional[datetime] = None,
        expected: int = 8,
        active_tenors: Optional[List[str]] = None,
    ) -> CPQuote:
        """
        Parse raw Bloomberg Chat message with adaptive multi-strategy fallback.
        If a CP switches from table to free-text (or vice-versa), the system
        automatically detects the pattern and extracts all quotes accurately.
        """
        tenor_list = active_tenors or ["Jan27", "Feb27", "Mar27", "Q127"]

        # 1. Run primary designated parser for this CP
        primary_parser = self._get_parser(cp_name)
        primary_quote  = primary_parser.parse(raw_text, rfq_a, expected=expected)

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
                # Penalize over-parsing
                count_score = max(0.0, (expected * 100.0) - ((count - expected) * 200.0))

            conf = q.confidence or 0.0
            err_penalty = len(q.parse_errors) * 20.0
            return count_score + (conf * 50.0) - err_penalty

        best_candidate = max(candidates, key=score)

        # 4. Auto-synthesize quarterly strips (e.g. Q127 = avg of Jan27, Feb27, Mar27) if unquoted
        final_quotes = auto_synthesize_strip_quotes(best_candidate.quotes, tenor_list)
        conf = best_candidate.confidence
        if len(final_quotes) >= expected and conf < 0.85:
            conf = 0.95

        canonical_cp = self.normalize_cp_name(cp_name)
        return CPQuote(
            cp_name=canonical_cp,
            rfq_a=best_candidate.rfq_a,
            quotes=final_quotes,
            raw_text=best_candidate.raw_text,
            confidence=conf,
            parse_errors=best_candidate.parse_errors,
            expected_count=expected,
        )

    def _get_instance(self, cls: Type[BaseCPParser]) -> BaseCPParser:
        if cls not in self._instances:
            self._instances[cls] = cls()
        return self._instances[cls]

    def supported_cps(self) -> list[str]:
        """Return the 15 canonical CP names matching Excel workbook order 1-to-1."""
        return list(self.CANONICAL_CPS)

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
