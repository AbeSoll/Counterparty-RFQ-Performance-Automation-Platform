"""
factory.py — CPParserFactory
Routes a raw Bloomberg Chat message to the correct CP-specific parser.
"""
from __future__ import annotations

from dataclasses import replace
from datetime import datetime
from decimal import Decimal, ROUND_HALF_UP
import math
from typing import Any, Dict, List, Optional, Type

from cp_parser.base_parser import BaseCPParser
from cp_parser.contextual_blocks import (
    parse_inline_reference_quotes,
    parse_transposed_premium_matrix,
)
from cp_parser.models import CPQuote, PARSER_VERSION, ParseContext, TenorQuote
from cp_parser.normalizers import normalize_tenor, normalize_tenor_fuzzy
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


def _configured_band(
    quote: TenorQuote,
    active_bands: list[str],
    band_widths: dict[str, float],
) -> Optional[str]:
    """Resolve a parser's band label against the RFQ configuration."""
    if quote.band in active_bands:
        return quote.band
    actual_width = float(quote.atm_strike) - float(quote.lower_strike)
    candidates = [
        band
        for band in active_bands
        if band in band_widths and abs(actual_width - band_widths[band]) <= 1.5
    ]
    if candidates:
        return min(candidates, key=lambda b: abs(actual_width - band_widths[b]))
    return None


def _canonical_band_label(value: object) -> Optional[str]:
    """Return a stable numeric band label, or None for an unrecognised label."""
    match = re.fullmatch(r"-?\s*(\d+(?:\.\d+)?)", str(value or "").strip())
    if not match:
        return None
    return f"-{float(match.group(1)):g}"


def _is_semantically_valid_quote(
    quote: TenorQuote,
    active_tenors: list[str],
    active_bands: Optional[list[str]] = None,
    band_widths: Optional[dict[str, float]] = None,
) -> bool:
    """Validate basic presence and finite numeric values for tenor/band quote."""
    active_bands = list(active_bands or ["-5", "-10"])
    if not band_widths:
        band_widths = {
            str(b): abs(float(b))
            for b in active_bands
            if b.lstrip("-").replace(".", "", 1).isdigit()
        }
    if quote.tenor.lower() not in {tenor.lower() for tenor in active_tenors}:
        return False

    values = (quote.atm_strike, quote.lower_strike, quote.premium, quote.swap_ref)
    if not all(math.isfinite(float(value)) for value in values):
        return False
    if quote.atm_strike <= 0 or quote.lower_strike <= 0 or quote.swap_ref <= 0:
        return False
    if quote.premium <= 0:
        return False

    return _configured_band(quote, active_bands, band_widths) is not None


def _quote_snapshot(quote: TenorQuote) -> dict:
    return {
        "tenor": quote.tenor,
        "band": quote.band,
        "atm_strike": quote.atm_strike,
        "lower_strike": quote.lower_strike,
        "premium": quote.premium,
        "swap_ref": quote.swap_ref,
        "quote_type": quote.quote_type,
        "classification": quote.classification,
        "strike_source": quote.strike_source,
        "structure_source": quote.structure_source,
        "derived_from": list(quote.derived_from),
    }


def _quotes_equivalent(left: TenorQuote, right: TenorQuote, *, compare_source: bool = True) -> bool:
    """Return True only for repeated copies of the same economic quote."""
    if str(left.quote_type or "Indic").strip().lower() != str(right.quote_type or "Indic").strip().lower():
        return False
    if compare_source and str(left.strike_source or "explicit") != str(right.strike_source or "explicit"):
        return False
    return all(
        math.isclose(float(a), float(b), abs_tol=tolerance)
        for a, b, tolerance in (
            (left.atm_strike, right.atm_strike, 0.01),
            (left.lower_strike, right.lower_strike, 0.01),
            (left.premium, right.premium, 0.0005),
            (left.swap_ref, right.swap_ref, 0.01),
        )
    )


def _audit_quotes(quotes: list[TenorQuote], context: ParseContext) -> dict[str, Any]:
    """Validate, canonicalize, and reconcile one strategy's quote set.

    Identical repeats are de-duplicated. Conflicting values for the same RFQ
    key are removed from the usable set and retained as structured evidence.
    """
    groups: dict[tuple[str, str], list[TenorQuote]] = {}
    invalid: list[dict] = []
    out_of_scope: list[dict] = []
    ambiguous: list[dict] = []
    active_tenors = {str(tenor).strip().lower() for tenor in context.active_tenors}
    active_band_labels = {
        _canonical_band_label(band) or str(band).strip().lower(): str(band).strip()
        for band in context.active_bands
    }
    expected_pairs = {
        (
            str(key).partition("|")[0].strip().lower(),
            _canonical_band_label(str(key).partition("|")[2].strip())
            or str(key).partition("|")[2].strip().lower(),
        )
        for key in context.expected_keys
        if "|" in str(key)
    }

    def width_candidates(width: float) -> list[str]:
        return [
            str(band)
            for band in context.active_bands
            if band in context.band_widths
            and abs(width - float(context.band_widths[band])) <= 1.5
        ]

    for quote in quotes:
        values = (quote.atm_strike, quote.lower_strike, quote.premium, quote.swap_ref)
        numeric_valid = all(math.isfinite(float(value)) for value in values)
        positive_valid = numeric_valid and all(float(value) > 0 for value in values)
        width = float(quote.atm_strike) - float(quote.lower_strike) if numeric_valid else 0.0
        if not positive_valid or width <= 0 or quote.premium >= 25 or any(
            float(value) >= 500 for value in (quote.atm_strike, quote.lower_strike, quote.swap_ref)
        ):
            invalid.append(_quote_snapshot(quote))
            continue

        explicit_band = _canonical_band_label(quote.band)
        if explicit_band is None:
            candidates = width_candidates(width)
            if len(candidates) > 1:
                snapshot = _quote_snapshot(quote)
                snapshot.update({
                    "classification": "ambiguous",
                    "reason": "strike_width_matches_multiple_active_bands",
                    "candidate_bands": candidates,
                })
                ambiguous.append(snapshot)
                continue
            if len(candidates) == 1:
                explicit_band = _canonical_band_label(candidates[0])
            else:
                invalid.append(_quote_snapshot(quote))
                continue

        tenor_key = str(quote.tenor).strip().lower()
        if tenor_key not in active_tenors or explicit_band not in active_band_labels:
            snapshot = _quote_snapshot(quote)
            snapshot.update({"classification": "out_of_scope", "reason": "tenor_or_band_not_active"})
            out_of_scope.append(snapshot)
            continue

        configured_band = _configured_band(quote, context.active_bands, context.band_widths)
        if configured_band is None:
            invalid.append(_quote_snapshot(quote))
            continue
        configured_label = _canonical_band_label(configured_band) or str(configured_band).strip().lower()
        expected_width = context.band_widths.get(configured_band)
        if expected_width is None:
            try:
                expected_width = abs(float(configured_band))
            except (TypeError, ValueError):
                invalid.append(_quote_snapshot(quote))
                continue
        if abs(width - float(expected_width)) > 1.5:
            invalid.append(_quote_snapshot(quote))
            continue

        if (tenor_key, configured_label) not in expected_pairs:
            snapshot = _quote_snapshot(quote)
            snapshot.update({"classification": "out_of_scope", "reason": "structure_not_selected"})
            out_of_scope.append(snapshot)
            continue

        canonical = replace(
            quote,
            band=active_band_labels.get(configured_label, str(configured_band)),
            classification=("accepted_derived" if quote.strike_source != "explicit" else "accepted_direct"),
        )
        groups.setdefault((canonical.tenor.lower(), canonical.band), []).append(canonical)

    reconciled: list[TenorQuote] = []
    conflicts: list[dict] = []
    duplicate_count = 0
    for (_, _), group in groups.items():
        first = group[0]
        if all(_quotes_equivalent(first, item) for item in group[1:]):
            reconciled.append(first)
            duplicate_count += max(len(group) - 1, 0)
            continue
        conflicts.append(
            {
                "key": f"{first.tenor}|{first.band}",
                "reason": "different values were parsed for the same active tenor/band",
                "quotes": [_quote_snapshot(item) for item in group],
            }
        )

    return {
        "quotes": reconciled,
        "invalid_quotes": invalid,
        "invalid_count": len(invalid),
        "out_of_scope_quotes": out_of_scope,
        "out_of_scope_count": len(out_of_scope),
        "ambiguous_quotes": ambiguous,
        "ambiguous_count": len(ambiguous),
        "duplicate_count": duplicate_count,
        "conflicts": conflicts,
        "conflict_count": len(conflicts),
    }


def _valid_unique_quotes(
    quotes: list[TenorQuote],
    active_tenors: list[str],
    active_bands: Optional[list[str]] = None,
    band_widths: Optional[dict[str, float]] = None,
) -> list[TenorQuote]:
    """Backward-compatible semantic filter used by existing callers/tests."""
    context = ParseContext(
        active_tenors=active_tenors,
        active_bands=list(active_bands or ["-5", "-10"]),
        band_widths=dict(band_widths or {"-5": 5.0, "-10": 10.0}),
    )
    return _audit_quotes(quotes, context)["quotes"]


def _round_half_up(value: object, digits: int) -> float:
    """Apply predictable financial rounding instead of Python's bankers rounding."""
    quantum = Decimal(1).scaleb(-digits)
    return float(Decimal(str(value)).quantize(quantum, rounding=ROUND_HALF_UP))


def _mean_half_up(values: list[float], digits: int) -> float:
    total = sum((Decimal(str(value)) for value in values), Decimal("0"))
    return _round_half_up(total / Decimal(len(values)), digits)


def _mean_unrounded(values: list[float]) -> float:
    total = sum((Decimal(str(value)) for value in values), Decimal("0"))
    return float(total / Decimal(len(values)))


def _cp_stated_average_tenors(
    raw_text: str,
    active_tenors: list[str],
) -> set[str]:
    """Find quarter/strip rows explicitly described as averages by the CP."""
    active = {str(tenor).lower(): str(tenor) for tenor in active_tenors}
    default_year = "27"
    for tenor in active_tenors:
        match = re.search(r"(\d{2})$", str(tenor))
        if match:
            default_year = match.group(1)
            break

    average_tenors: set[str] = set()
    average_words = re.compile(r"\b(avg|average|averaged|implied|synthetic|derived|calculated)\b", re.I)
    tenor_tokens = re.compile(r"(?i)\b(?:q\s*[1-4]|[1-4]\s*q)(?:\s*[-/' ]?\s*\d{2,4})?\b")
    for line in raw_text.splitlines():
        if not average_words.search(line):
            continue
        for token in tenor_tokens.findall(line):
            tenor = normalize_tenor(token) or normalize_tenor_fuzzy(token, default_year=default_year)
            if tenor and tenor.lower() in active:
                average_tenors.add(active[tenor.lower()])
    return average_tenors


def _mark_cp_stated_averages(
    quotes: list[TenorQuote],
    raw_text: str,
    active_tenors: list[str],
) -> list[TenorQuote]:
    average_tenors = {tenor.lower() for tenor in _cp_stated_average_tenors(raw_text, active_tenors)}
    if not average_tenors:
        return quotes

    marked: list[TenorQuote] = []
    for quote in quotes:
        if quote.tenor.lower() not in average_tenors or quote.is_synthetic:
            marked.append(quote)
            continue
        constituents = get_constituent_tenors(quote.tenor)
        marked.append(replace(
            quote,
            quote_type=(quote.quote_type if str(quote.quote_type).lower().startswith("avg") else "Avg (CP stated)"),
            is_synthetic=True,
            classification="accepted_synthetic",
            strike_source="cp_stated_average",
            structure_source="cp_stated_average",
            derived_from=[f"{tenor}|{quote.band}" for tenor in constituents],
        ))
    return marked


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


def auto_synthesize_strip_quotes(
    quotes: list[TenorQuote],
    active_tenors: list[str],
    active_bands: Optional[list[str]] = None,
    band_widths: Optional[dict[str, float]] = None,
    expected_keys: Optional[list[str]] = None,
) -> list[TenorQuote]:
    """
    If an active session tenor is a quarterly strip (e.g. Q127) and the CP did not quote it directly,
    synthesizes it as the arithmetic average of its constituent months (e.g. Jan27, Feb27, Mar27).
    """
    quotes_by_key = {f"{q.tenor.lower()}|{q.band}": q for q in quotes}
    synthesized = list(quotes)
    bands = list(active_bands or sorted(set(q.band for q in quotes)) or ["-5", "-10"])
    if not band_widths:
        configured_widths = {
            str(b): abs(float(b))
            for b in bands
            if b.lstrip("-").replace(".", "", 1).isdigit()
        }
    else:
        configured_widths = dict(band_widths)
    requested = {str(key).lower() for key in (expected_keys or [])}

    for t in active_tenors:
        constituents = get_constituent_tenors(t)
        if not constituents:
            continue

        for band in bands:
            key = f"{t.lower()}|{band}"
            if requested and key not in requested:
                continue
            if key in quotes_by_key:
                continue  # Already explicitly quoted by CP

            # Check if all constituent monthly quotes exist
            c_quotes = [quotes_by_key.get(f"{c.lower()}|{band}") for c in constituents]
            if all(cq is not None for cq in c_quotes):
                avg_atm = _mean_half_up([cq.atm_strike for cq in c_quotes], 2)
                avg_swap = _mean_half_up([cq.swap_ref for cq in c_quotes], 2)
                avg_prem = _mean_unrounded([cq.premium for cq in c_quotes])

                width = configured_widths.get(
                    band,
                    abs(c_quotes[0].atm_strike - c_quotes[0].lower_strike),
                )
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
                    classification="accepted_synthetic",
                    strike_source="derived_from_monthly_average",
                    structure_source="monthly_constituent_synthesis",
                    derived_from=[f"{c}|{band}" for c in constituents],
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
        "BNPP": "BNP",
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
        "BNPP":      BNPParser,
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
        active_bands: Optional[List[str]] = None,
        band_widths: Optional[Dict[str, float]] = None,
        rfq_date: Optional[str] = None,
        commodity: Optional[str] = None,
        context: Optional[ParseContext] = None,
    ) -> CPQuote:
        """
        Parse raw Bloomberg Chat message with adaptive multi-strategy fallback.
        If a CP switches from table to free-text (or vice-versa), the system
        automatically detects the pattern and extracts all quotes accurately.
        """
        if context is None:
            tenor_list = active_tenors or ["Jan27", "Feb27", "Mar27", "Q127"]
            band_list = active_bands or ["-5", "-10"]
            widths = dict(band_widths or {"-5": 5.0, "-10": 10.0})
            context = ParseContext(
                active_tenors=tenor_list,
                active_bands=band_list,
                band_widths=widths,
                rfq_date=rfq_date,
                commodity=commodity,
            )
            effective_expected = expected
        else:
            # A first-class context owns its expected key-space. Legacy
            # arguments remain accepted when no context object is supplied.
            effective_expected = context.expected_count
        tenor_list = context.active_tenors

        # 1. Run primary designated parser for this CP
        primary_parser = self._get_parser(cp_name)
        primary_quote = primary_parser.parse(
            raw_text, rfq_a, expected=effective_expected
        )

        # 2. Multi-Strategy Candidate Search
        candidates: list[tuple[str, CPQuote]] = [
            (f"cp_specific.{type(primary_parser).__name__}", primary_quote)
        ]

        # Run Universal Adaptive Parser
        univ_parser = self._get_instance(UniversalAdaptiveParser)
        univ_quote = univ_parser.parse(
            raw_text, rfq_a, expected=effective_expected
        )
        if len(univ_quote.quotes) > 0:
            candidates.append((univ_quote.selected_strategy, univ_quote))

        # Generic compact format: one inline reference matrix followed by one
        # row per tenor containing multiple strike/premium quotes. This runs for
        # every CP and uses the active tenors to resolve bare labels such as Jan.
        inline_quotes = parse_inline_reference_quotes(raw_text, tenor_list)
        if inline_quotes:
            candidates.append(
                ("universal.inline_reference", CPQuote(
                    cp_name="UNIVERSAL_INLINE",
                    rfq_a=rfq_a,
                    quotes=inline_quotes,
                    raw_text=raw_text,
                    confidence=round(
                        min((len(inline_quotes) / effective_expected) * 0.95, 1.0), 2
                    ) if effective_expected else 0.0,
                    expected_count=effective_expected,
                    selected_strategy="universal.inline_reference",
                ))
            )

        matrix_quotes = parse_transposed_premium_matrix(raw_text, tenor_list)
        if matrix_quotes:
            candidates.append(
                ("universal.transposed_matrix", CPQuote(
                    cp_name="UNIVERSAL_MATRIX",
                    rfq_a=rfq_a,
                    quotes=matrix_quotes,
                    raw_text=raw_text,
                    confidence=round(
                        min((len(matrix_quotes) / effective_expected) * 0.95, 1.0), 2
                    ) if effective_expected else 0.0,
                    expected_count=effective_expected,
                    selected_strategy="universal.transposed_matrix",
                ))
            )

        # If still incomplete, evaluate across all other parser families
        if max(
            len(_audit_quotes(candidate.quotes, context)["quotes"])
            for _, candidate in candidates
        ) < effective_expected:
            # Dict insertion order is stable; explicitly remove repeated alias
            # classes without using an unordered set.
            parser_classes: list[Type[BaseCPParser]] = []
            for registered_class in self._REGISTRY.values():
                if registered_class not in parser_classes:
                    parser_classes.append(registered_class)
            for p_cls in parser_classes:
                if p_cls == type(primary_parser):
                    continue
                p_inst = self._get_instance(p_cls)
                c_quote = p_inst.parse(
                    raw_text, rfq_a, expected=effective_expected
                )
                if len(c_quote.quotes) > 0:
                    candidates.append((f"cross_cp.{p_cls.__name__}", c_quote))

        # 3. Score and select best candidate
        audited_candidates: list[tuple[str, CPQuote, dict[str, Any]]] = [
            (strategy, candidate, _audit_quotes(candidate.quotes, context))
            for strategy, candidate in candidates
        ]

        # Keep fallback conflicts in candidate evaluations for auditability
        candidate_conflicts = [
            {"strategy": strategy, **conflict}
            for strategy, _, audit in audited_candidates
            for conflict in audit["conflicts"]
        ]

        # Do not merge strategies: the same numeric token may have a different
        # meaning in another layout. Surface disagreement between complete
        # interpretations so a caller can require review.
        complete_candidates = [
            (strategy, audit["quotes"])
            for strategy, _, audit in audited_candidates
            if len(audit["quotes"]) == effective_expected
        ]
        values_by_key: dict[str, list[tuple[str, TenorQuote]]] = {}
        for strategy, quotes in complete_candidates:
            for quote in quotes:
                values_by_key.setdefault(
                    f"{quote.tenor}|{quote.band}", []
                ).append((strategy, quote))
        candidate_disagreements: list[dict] = []
        provenance_disagreements: list[dict] = []
        for key, values in values_by_key.items():
            if len(values) < 2:
                continue
            first = values[0][1]
            if all(_quotes_equivalent(first, quote) for _, quote in values[1:]):
                continue
            differences = (provenance_disagreements
                           if all(_quotes_equivalent(first, quote, compare_source=False)
                                  for _, quote in values[1:])
                           else candidate_disagreements)
            differences.append(
                {
                    "key": key,
                    "interpretations": [
                        {"strategy": strategy, "quote": _quote_snapshot(quote)}
                        for strategy, quote in values
                    ],
                }
            )

        def score(item: tuple[str, CPQuote, dict[str, Any]]) -> float:
            _, q, audit = item
            valid_quotes = audit["quotes"]
            count = len(valid_quotes)
            if count == effective_expected:
                count_score = 1000.0
            elif count < effective_expected:
                count_score = count * 100.0
            else:
                # Penalize over-parsing
                count_score = max(
                    0.0,
                    (effective_expected * 100.0)
                    - ((count - effective_expected) * 200.0),
                )

            conf = q.confidence or 0.0
            err_penalty = len(q.parse_errors) * 20.0
            semantic_penalty = audit["invalid_count"] * 250.0
            conflict_penalty = audit["conflict_count"] * 500.0
            return (
                count_score
                + (conf * 50.0)
                - err_penalty
                - semantic_penalty
                - conflict_penalty
            )

        best_strategy, best_candidate, best_audit = max(
            audited_candidates, key=score
        )

        # 4. Keep only coherent, unique structures before optional strip synthesis.
        valid_quotes = best_audit["quotes"]
        final_quotes = auto_synthesize_strip_quotes(
            valid_quotes,
            tenor_list,
            context.active_bands,
            context.band_widths,
            context.expected_keys,
        )
        final_quotes = _mark_cp_stated_averages(
            final_quotes,
            raw_text,
            tenor_list,
        )

        parse_errors = list(best_candidate.parse_errors)
        if best_audit["invalid_count"]:
            parse_errors.append(
                f"Discarded {best_audit['invalid_count']} semantically invalid quote(s)"
            )
        if best_audit["ambiguous_count"]:
            parse_errors.append(
                f"Ambiguous tenor/band interpretation(s) require review: {best_audit['ambiguous_count']}"
            )
        if best_audit["conflict_count"]:
            conflict_keys = ", ".join(
                conflict["key"] for conflict in best_audit["conflicts"]
            )
            parse_errors.append(
                f"Conflicting duplicate quote(s) require review: {conflict_keys}"
            )
        if candidate_conflicts or candidate_disagreements:
            parse_errors.append(
                "Conflicting parser interpretations require review"
            )
        if raw_text.strip() and not final_quotes:
            parse_errors.append(
                "No financially coherent quotes for the active tenor/band configuration were detected"
            )

        direct_count = sum(
            not quote.is_synthetic and quote.strike_source == "explicit"
            for quote in final_quotes
        )
        synthetic_count = sum(quote.is_synthetic for quote in final_quotes)
        derived_count = sum(
            not quote.is_synthetic and quote.strike_source != "explicit"
            for quote in final_quotes
        )
        if effective_expected > 0:
            # Synthetic completion carries materially less evidence than a CP
            # quote observed directly in the pasted message. Derived strikes
            # sit between direct and synthetic evidence.
            conf = (
                (direct_count / effective_expected) * 0.95
                + (derived_count / effective_expected) * 0.65
                + (synthetic_count / effective_expected) * 0.35
            )
        else:
            conf = 0.0
        if parse_errors:
            conf *= 0.75
        conf = round(min(conf, 1.0), 2)

        candidate_evaluations = [
            {
                "strategy": strategy,
                "raw_quote_count": len(candidate.quotes),
                "valid_quote_count": len(audit["quotes"]),
                "invalid_quote_count": audit["invalid_count"],
                "out_of_scope_quote_count": audit["out_of_scope_count"],
                "duplicate_quote_count": audit["duplicate_count"],
                "conflict_count": audit["conflict_count"],
            }
            for strategy, candidate, audit in audited_candidates
        ]
        quote_sources = {
            f"{quote.tenor}|{quote.band}": {
                "strategy": best_strategy,
                "origin": (
                    "synthetic" if quote.is_synthetic
                    else "derived" if quote.strike_source != "explicit"
                    else "direct"
                ),
                "strike_source": quote.strike_source,
                "derived_from": list(quote.derived_from),
            }
            for quote in final_quotes
        }

        canonical_cp = self.normalize_cp_name(cp_name)
        return CPQuote(
            cp_name=canonical_cp,
            rfq_a=best_candidate.rfq_a,
            quotes=final_quotes,
            raw_text=raw_text,
            confidence=conf,
            parse_errors=parse_errors,
            expected_count=effective_expected,
            parser_version=PARSER_VERSION,
            selected_strategy=best_strategy,
            expected_keys=list(context.expected_keys),
            provenance={
                "parser_version": PARSER_VERSION,
                "selected_strategy": best_strategy,
                "parse_context": context.to_dict(),
                "quote_sources": quote_sources,
            },
            diagnostics={
                "candidate_evaluations": candidate_evaluations,
                "invalid_quotes": best_audit["invalid_quotes"],
                "out_of_scope_quotes": best_audit["out_of_scope_quotes"],
                "out_of_scope_count": best_audit["out_of_scope_count"],
                "ambiguous_quotes": best_audit["ambiguous_quotes"],
                "duplicate_quote_count": best_audit["duplicate_count"],
                "duplicate_notice": (
                    f"Collapsed {best_audit['duplicate_count']} identical duplicate quote(s)"
                    if best_audit["duplicate_count"] else None
                ),
                "conflicts": best_audit["conflicts"],
                "candidate_conflicts": candidate_conflicts,
                "candidate_disagreements": candidate_disagreements,
                "provenance_disagreements": provenance_disagreements,
            },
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
