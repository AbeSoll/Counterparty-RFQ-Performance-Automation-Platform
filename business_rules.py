"""Canonical business rules for RFQ analytics and reporting.

This module is intentionally dependency-free.  The web API, persistence layer,
analytics engine, and Excel exporter must import these definitions instead of
maintaining their own counterparty lists or ranking weights.
"""

from __future__ import annotations

from decimal import Decimal


CANONICAL_CPS = (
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
)

# This classification matches the current workbook layout and approved UI
# design (10 ISDA, 5 Non-ISDA).  Changes must be made here and business-approved.
CP_CLASSIFICATION = {
    "ANZ": "ISDA",
    "BNP": "ISDA",
    "CITI": "ISDA",
    "CIMB/I": "ISDA",
    "JPM": "ISDA",
    "MACQ": "ISDA",
    "MLIL": "ISDA",
    "MSCG": "ISDA",
    "SCBB/S": "ISDA",
    "TOTSA": "ISDA",
    "NATIXIS": "Non-ISDA",
    "ENGIE": "Non-ISDA",
    "SUMI": "Non-ISDA",
    "MERC": "Non-ISDA",
    "ICBC": "Non-ISDA",
}

CP_ALIASES = {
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
    "PTLCL": "MSCG",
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

OFFICIAL_RANKING_WEIGHTS = {
    "bbg": Decimal("0.20"),
    "best": Decimal("0.20"),
    "best_quotes": Decimal("0.20"),
    "responsiveness": Decimal("0.30"),
    "insight": Decimal("0.10"),
}

# R4 uses ordinal pillar ranks. "Best #Quote" is the approved total-wins
# measure, including shared wins, rather than win rate.
BEST_QUOTE_PILLAR_BASIS = "total_wins"
FO_INSIGHT_ENABLED = True
RANKING_POLICY_VERSION = "r4-weighted-ranks-v1"
TIER_1_MAX_SCORE = Decimal("3")
TIER_2_MAX_SCORE = Decimal("7")
PRICE_TIE_TOLERANCE = Decimal("0.0001")
EXCLUDE_SYNTHETIC_FROM_OFFICIAL_RANKING = False
SLOW_RESPONSE_SECONDS = 20 * 60
CALCULATION_VERSION = "3.0.0"


def canonical_cp_name(value: object) -> str:
    key = str(value or "").strip().upper()
    return CP_ALIASES.get(key, key)


def get_cp_classification(value: object) -> str:
    return CP_CLASSIFICATION.get(canonical_cp_name(value), "Unclassified")


def normalize_tenor_band_pairs(values) -> list[dict[str, str]]:
    """Normalize explicit tenor-band pairs while preserving selection order."""
    result: list[dict[str, str]] = []
    seen: set[tuple[str, str]] = set()
    for value in values or []:
        if isinstance(value, str):
            tenor, separator, band = value.partition("|")
            if not separator:
                continue
        elif isinstance(value, dict):
            tenor, band = value.get("tenor"), value.get("band")
        else:
            continue
        tenor = str(tenor or "").strip()
        band = str(band or "").strip()
        if not tenor or not band or (tenor.lower(), band) in seen:
            continue
        seen.add((tenor.lower(), band))
        result.append({"tenor": tenor, "band": band})
    return result


def session_tenor_band_pairs(session) -> list[dict[str, str]]:
    """Return canonical pairs; legacy sessions retain their historical grid."""
    if "tenor_band_pairs" in session:
        return normalize_tenor_band_pairs(session.get("tenor_band_pairs"))
    return normalize_tenor_band_pairs(
        {"tenor": tenor, "band": band}
        for tenor in (session.get("tenors") or [])
        for band in (session.get("bands") or [])
    )
