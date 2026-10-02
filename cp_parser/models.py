"""
models.py — Core data structures for CP parsed quotes
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Dict, List, Optional

from rfq_platform.domain.rules import normalize_tenor_band_pairs, session_tenor_band_pairs

EXPECTED_TENORS = ["Jan27", "Feb27", "Mar27", "Q127"]
EXPECTED_BANDS  = ["-5", "-10"]
PARSER_VERSION = "2.2.1"


@dataclass
class ParseContext:
    """RFQ configuration used to validate parser output.

    ``CPParserFactory.parse`` still accepts the legacy ``expected`` and
    ``active_tenors`` arguments.  New callers should pass this object so the
    parser does not have to infer the active year, bands, or expected keys.
    """

    active_tenors: List[str] = field(
        default_factory=lambda: list(EXPECTED_TENORS)
    )
    active_bands: List[str] = field(
        default_factory=lambda: list(EXPECTED_BANDS)
    )
    band_widths: Dict[str, float] = field(
        default_factory=lambda: {"-5": 5.0, "-10": 10.0}
    )
    rfq_date: Optional[str] = None
    commodity: Optional[str] = None
    expected_keys: List[str] = field(default_factory=list)

    def __post_init__(self) -> None:
        # Copy caller-owned containers so parsing cannot mutate session state.
        self.active_tenors = list(dict.fromkeys(self.active_tenors))
        self.active_bands = list(dict.fromkeys(str(band) for band in self.active_bands))
        self.band_widths = {
            str(band): float(width) for band, width in self.band_widths.items()
        }
        for band in self.active_bands:
            if band not in self.band_widths:
                try:
                    self.band_widths[band] = abs(float(band))
                except (TypeError, ValueError):
                    continue
        if not self.expected_keys:
            self.expected_keys = [
                f"{tenor}|{band}"
                for tenor in self.active_tenors
                for band in self.active_bands
            ]
        else:
            self.expected_keys = list(dict.fromkeys(self.expected_keys))

    @property
    def expected_count(self) -> int:
        return len(self.expected_keys)

    def to_dict(self) -> dict:
        return {
            "active_tenors": list(self.active_tenors),
            "active_bands": list(self.active_bands),
            "band_widths": dict(self.band_widths),
            "rfq_date": self.rfq_date,
            "commodity": self.commodity,
            "expected_keys": list(self.expected_keys),
        }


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
    is_synthetic: bool = False
    # Governance metadata carried with the quote so approval and analytics do
    # not have to infer provenance again.
    classification: str = "accepted_direct"
    strike_source: str = "explicit"
    structure_source: str = "parsed"
    derived_from: List[str] = field(default_factory=list)

    @property
    def band_width(self) -> float:
        """Actual strike difference (should be ~5 or ~10)."""
        return round(self.atm_strike - self.lower_strike, 2)


@dataclass
class CPQuote:
    """Complete parsed response from one counterparty for one RFQ session."""

    cp_name:        str
    rfq_a:          Optional[datetime]   # timestamp of CP message
    quotes:         List[TenorQuote]
    raw_text:       str                  # original message preserved verbatim
    confidence:     float                # 0.0 = needs full review | 1.0 = fully confident
    parse_errors:   List[str] = field(default_factory=list)
    expected_count: int = 8              # dynamically driven by active session config
    parser_version: str = PARSER_VERSION
    selected_strategy: str = ""
    expected_keys: List[str] = field(default_factory=list)
    provenance: Dict[str, Any] = field(default_factory=dict)
    diagnostics: Dict[str, Any] = field(default_factory=dict)

    # ------------------------------------------------------------------ #
    # Convenience helpers                                                  #
    # ------------------------------------------------------------------ #

    @property
    def is_complete(self) -> bool:
        """True if all expected quotes for the session are present."""
        if self.expected_keys:
            observed = {
                f"{quote.tenor}|{quote.band}".lower() for quote in self.quotes
            }
            expected = {key.lower() for key in self.expected_keys}
            return bool(expected) and expected.issubset(observed)
        return len(self.quotes) >= self.expected_count and self.expected_count > 0

    @property
    def quote_count(self) -> int:
        return len(self.quotes)

    @property
    def coverage(self) -> dict:
        """Separate directly observed coverage from synthesized completion."""
        direct_keys = {
            f"{quote.tenor}|{quote.band}".lower()
            for quote in self.quotes
            if not quote.is_synthetic and quote.strike_source == "explicit"
        }
        synthetic_keys = {
            f"{quote.tenor}|{quote.band}".lower()
            for quote in self.quotes
            if quote.is_synthetic
        }
        derived_keys = {
            f"{quote.tenor}|{quote.band}".lower()
            for quote in self.quotes
            if not quote.is_synthetic and quote.strike_source != "explicit"
        }
        expected_keys = list(self.expected_keys)
        expected_lookup = {key.lower() for key in expected_keys}
        observed = direct_keys | synthetic_keys | derived_keys
        missing = [key for key in expected_keys if key.lower() not in observed]
        denominator = len(expected_lookup) or self.expected_count
        return {
            "direct_count": len(direct_keys),
            "synthetic_count": len(synthetic_keys),
            "derived_count": len(derived_keys),
            "total_count": len(observed),
            "expected_count": denominator,
            "direct_ratio": round(len(direct_keys) / denominator, 4) if denominator else 0.0,
            "total_ratio": round(len(observed) / denominator, 4) if denominator else 0.0,
            "missing_count": max(denominator - len(observed), 0),
            "missing_keys": missing,
        }

    def get_quote(self, tenor: str, band: str) -> Optional[TenorQuote]:
        for q in self.quotes:
            if q.tenor.lower() == tenor.lower() and q.band == band:
                return q
        return None

    def summary(self) -> str:
        lines = [
            f"CP: {self.cp_name}  |  Quotes: {self.quote_count}/{self.expected_count}  "
            f"|  Confidence: {self.confidence:.0%}  "
            f"|  Complete: {self.is_complete}",
        ]
        for q in self.quotes:
            lines.append(
                f"  {q.tenor:6s} {q.band:3s}  ATM={q.atm_strike:6.2f}  "
                f"LwrPut={q.lower_strike:6.2f}  "
                f"Prem={q.premium:5.2f}  Swap={q.swap_ref:6.2f}"
            )
        if self.parse_errors:
            lines.append("  Errors: " + " | ".join(self.parse_errors))
        return "\n".join(lines)

    def to_dict(self) -> dict:
        return {
            "cp_name":        self.cp_name,
            "rfq_a":          self.rfq_a.isoformat() if self.rfq_a else None,
            "confidence":     self.confidence,
            "is_complete":    self.is_complete,
            "expected_count": self.expected_count,
            "parse_errors":   self.parse_errors,
            "parser_version": self.parser_version,
            "selected_strategy": self.selected_strategy,
            "coverage": self.coverage,
            "provenance": self.provenance,
            "diagnostics": self.diagnostics,
            "quotes": [
                {
                    "tenor":        q.tenor,
                    "band":         q.band,
                    "atm_strike":   q.atm_strike,
                    "lower_strike": q.lower_strike,
                    "premium":      q.premium,
                    "swap_ref":     q.swap_ref,
                    "quote_type":   q.quote_type,
                    "band_width":   q.band_width,
                    "is_synthetic": q.is_synthetic,
                    "classification": q.classification,
                    "strike_source": q.strike_source,
                    "structure_source": q.structure_source,
                    "derived_from": list(q.derived_from),
                }
                for q in self.quotes
            ],
        }


# ===========================================================================
# Session Configuration (Dynamic Tenors, Bands & BBG Benchmarks)
# ===========================================================================

@dataclass
class BBGBenchmarkQuote:
    """Benchmark quote from Bloomberg OVML for a specific tenor and band."""
    tenor:        str
    band:         str
    atm_strike:   float
    lower_strike: float
    premium:      float
    swap_ref:     float
    timestamp:    str = ""     # e.g. "16:34:59"

    def to_dict(self) -> dict:
        return {
            "tenor":        self.tenor,
            "band":         self.band,
            "atm_strike":   self.atm_strike,
            "lower_strike": self.lower_strike,
            "premium":      self.premium,
            "swap_ref":     self.swap_ref,
            "timestamp":    self.timestamp,
        }


@dataclass
class SessionConfig:
    """
    Defines the parameters for a specific RFQ pricing exercise.
    Controls how many tenors and bands are expected, and holds BBG benchmarks.
    """
    session_id:     str                  # internal key, e.g. "20260818-01"
    date:           str                  # e.g. "2026-08-18"
    exercise_sequence: int = 1           # distinguishes repeated exercises on one date
    commodity:      str = "Brent (CO1)"
    tenors:         List[str] = field(default_factory=lambda: ["Jan27", "Feb27", "Mar27", "Q127"])
    bands:          List[str] = field(default_factory=lambda: ["-5", "-10"])
    tenor_band_pairs: Optional[List[dict]] = None
    rfq_t:          str = ""             # e.g. "16:40:21"
    bbg_benchmarks: dict = field(default_factory=dict) # key: "Jan27|-5" -> dict
    source_workbook: str = ""             # stable import identity (internal only)
    source_sheet_name: str = ""           # stable import identity (internal only)
    cp_dispositions: Dict[str, str] = field(default_factory=dict) # key: "JPM" -> "declined" | "uninvited" | "no_response"
    counterparty_snapshot: Optional[dict] = None
    _structure_contract: Optional[dict] = field(default=None, repr=False)

    def __post_init__(self) -> None:
        if self._structure_contract is not None:
            self.tenors, self.bands, self.tenor_band_pairs = [], [], []
            return
        source = {"tenors": self.tenors, "bands": self.bands}
        if self.tenor_band_pairs is not None:
            source["tenor_band_pairs"] = self.tenor_band_pairs
        self.tenor_band_pairs = session_tenor_band_pairs(source)
        self.tenors = list(dict.fromkeys(pair["tenor"] for pair in self.tenor_band_pairs))
        self.bands = list(dict.fromkeys(pair["band"] for pair in self.tenor_band_pairs))

    @property
    def expected_quote_count(self) -> int:
        if self._structure_contract is not None:
            return len(self._structure_contract['requested_structures'])
        return len(self.tenor_band_pairs)

    def to_dict(self) -> dict:
        if self._structure_contract is not None:
            from copy import deepcopy
            return {**deepcopy(self._structure_contract), 'expected_quote_count': self.expected_quote_count,
                    'counterparty_snapshot': self.counterparty_snapshot,
                    'tenors': [], 'bands': [], 'tenor_band_pairs': [], 'bbg_benchmarks': {}}
        return {
            "session_id":           self.session_id,
            "date":                 self.date,
            "exercise_sequence":    self.exercise_sequence,
            "commodity":            self.commodity,
            "tenors":               self.tenors,
            "bands":                self.bands,
            "tenor_band_pairs":     list(self.tenor_band_pairs),
            "rfq_t":                self.rfq_t,
            "expected_quote_count": self.expected_quote_count,
            "bbg_benchmarks":       self.bbg_benchmarks,
            "source_workbook":      self.source_workbook,
            "source_sheet_name":    self.source_sheet_name,
            "cp_dispositions":      dict(self.cp_dispositions or {}),
            "counterparty_snapshot": self.counterparty_snapshot,
        }

    @classmethod
    def from_dict(cls, data: dict) -> SessionConfig:
        if data.get('structure_schema_version') == 2:
            from copy import deepcopy
            return cls(session_id=data['session_id'], date=data['date'],
                       exercise_sequence=data['exercise_sequence'], commodity=data.get('commodity', 'Brent (CO1)'),
                       rfq_t=data.get('rfq_t', ''), counterparty_snapshot=data.get('counterparty_snapshot'),
                       _structure_contract=deepcopy(data))
        try:
            exercise_sequence = max(1, int(data.get("exercise_sequence") or 1))
        except (TypeError, ValueError):
            exercise_sequence = 1

        benchmarks = {
            str(key): {k: v for k, v in benchmark.items() if k != "dealer"}
            if isinstance(benchmark, dict) else benchmark
            for key, benchmark in (data.get("bbg_benchmarks", {}) or {}).items()
        }

        return cls(
            session_id=data.get("session_id", datetime.now().strftime("%Y%m%d-01")),
            date=data.get("date", datetime.now().strftime("%Y-%m-%d")),
            exercise_sequence=exercise_sequence,
            commodity=data.get("commodity", "Brent (CO1)"),
            tenors=data.get("tenors", ["Jan27", "Feb27", "Mar27", "Q127"]),
            bands=data.get("bands", ["-5", "-10"]),
            tenor_band_pairs=(
                normalize_tenor_band_pairs(data.get("tenor_band_pairs"))
                if "tenor_band_pairs" in data
                else None
            ),
            rfq_t=data.get("rfq_t", ""),
            bbg_benchmarks=benchmarks,
            source_workbook=str(data.get("source_workbook") or ""),
            source_sheet_name=str(data.get("source_sheet_name") or ""),
            cp_dispositions=dict(data.get("cp_dispositions") or {}),
            counterparty_snapshot=data.get('counterparty_snapshot'),
        )
