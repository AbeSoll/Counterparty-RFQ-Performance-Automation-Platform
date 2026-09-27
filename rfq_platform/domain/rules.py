"""Canonical business rules for RFQ analytics and reporting.

This module is dependency-free by design.  It is the innermost policy layer;
web, persistence, Excel, and Bloomberg adapters depend on it, never the
other way around.
"""

from __future__ import annotations

import re
from decimal import Decimal


CANONICAL_CPS = (
    "ANZ", "BNP", "CITI", "CIMB/I", "JPM", "MACQ", "MLIL", "MSCG",
    "SCBB/S", "TOTSA", "NATIXIS", "ENGIE", "SUMI", "MERC", "ICBC",
)

CP_CLASSIFICATION = {
    "ANZ": "ISDA", "BNP": "ISDA", "CITI": "ISDA", "CIMB/I": "ISDA",
    "JPM": "ISDA", "MACQ": "ISDA", "MLIL": "ISDA", "MSCG": "ISDA",
    "SCBB/S": "ISDA", "TOTSA": "ISDA", "NATIXIS": "Non-ISDA",
    "ENGIE": "Non-ISDA", "SUMI": "Non-ISDA", "MERC": "Non-ISDA",
    "ICBC": "Non-ISDA",
}

CP_ALIASES = {
    "ANZ": "ANZ", "BNP": "BNP", "BNPP": "BNP", "CITI": "CITI",
    "CITIBANK": "CITI", "CIMB": "CIMB/I", "CIMB/I": "CIMB/I",
    "CIMBI": "CIMB/I", "JPM": "JPM", "JP MORGAN": "JPM",
    "JPMORGAN": "JPM", "MACQ": "MACQ", "MACQUARIE": "MACQ",
    "MLIL": "MLIL", "MLI": "MLIL", "BOFA": "MLIL", "BAML": "MLIL", "MERRILL": "MLIL",
    "MSCG": "MSCG", "MS": "MSCG", "MORGAN STANLEY": "MSCG", "PTLCL": "MSCG",
    "SCB": "SCBB/S", "SCBB": "SCBB/S", "SCBB/S": "SCBB/S", "SCBBS": "SCBB/S",
    "SCB/S": "SCBB/S", "STANDARD CHARTERED": "SCBB/S", "TOTSA": "TOTSA",
    "TOTAL": "TOTSA", "TOTALENERGIES": "TOTSA", "NATIXIS": "NATIXIS",
    "ENGIE": "ENGIE", "SUMI": "SUMI", "SUMITOMO": "SUMI", "MERC": "MERC",
    "MERCURIA": "MERC", "ICBC": "ICBC",
}

OFFICIAL_RANKING_WEIGHTS = {
    "bbg": Decimal("0.20"), "best": Decimal("0.20"), "best_quotes": Decimal("0.20"),
    "responsiveness": Decimal("0.30"), "insight": Decimal("0.10"),
}
BEST_QUOTE_PILLAR_BASIS = "total_wins"
FO_INSIGHT_ENABLED = True
RANKING_POLICY_VERSION = "r4-weighted-ranks-v1"
TIER_1_MAX_SCORE = Decimal("3")
TIER_2_MAX_SCORE = Decimal("7")
PRICE_TIE_TOLERANCE = Decimal("0.0001")
EXCLUDE_SYNTHETIC_FROM_OFFICIAL_RANKING = False
SLOW_RESPONSE_SECONDS = 20 * 60
CALCULATION_VERSION = "3.0.1"

_MONTH_INDEX = {
    "jan": 0, "feb": 1, "mar": 2, "apr": 3, "may": 4, "jun": 5,
    "jul": 6, "aug": 7, "sep": 8, "oct": 9, "nov": 10, "dec": 11,
}


def canonical_cp_name(value: object) -> str:
    key = str(value or "").strip().upper()
    return CP_ALIASES.get(key, key)


def get_cp_classification(value: object) -> str:
    return CP_CLASSIFICATION.get(canonical_cp_name(value), "Unclassified")


def tenor_sort_key(tenor: object) -> tuple:
    value = str(tenor or "").strip()
    month = re.match(r"^(Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)(\d{2}|\d{4})$", value, re.IGNORECASE)
    if month:
        yr = int(month.group(2))
        yr = 2000 + yr if yr < 100 else yr
        return (0, yr, 0, _MONTH_INDEX[month.group(1).lower()], value.lower())

    quarter = re.match(r"^Q([1-4])(\d{2}|\d{4})$", value, re.IGNORECASE)
    if quarter:
        yr = int(quarter.group(2))
        yr = 2000 + yr if yr < 100 else yr
        return (0, yr, 1, int(quarter.group(1)), value.lower())

    return (1, 999999, 0, 0, value.lower())


def band_sort_value(band: object) -> float:
    raw = str(band or "").strip()
    try:
        return abs(float(raw))
    except ValueError:
        return 999999.0


def structure_sort_key(item: dict) -> tuple:
    return (tenor_sort_key(item.get("tenor", "")), band_sort_value(item.get("band", "")), str(item.get("band", "")))


def normalize_tenor_band_pairs(values) -> list[dict[str, str]]:
    """Normalize explicit tenor-band pairs into canonical business order."""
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
    return sorted(result, key=structure_sort_key)


def session_tenor_band_pairs(session) -> list[dict[str, str]]:
    """Return canonical pairs; legacy sessions retain their historical grid."""
    if "tenor_band_pairs" in session:
        return normalize_tenor_band_pairs(session.get("tenor_band_pairs"))
    return normalize_tenor_band_pairs(
        {"tenor": tenor, "band": band}
        for tenor in (session.get("tenors") or [])
        for band in (session.get("bands") or [])
    )
