"""
normalizers.py — Tenor/band normalisation and numeric cleaning utilities
=========================================================================
Fully dynamic: supports ANY month, ANY year (2025–2039), ANY quarter (Q1–Q4).
No hardcoded lists — regex-driven so future tenors work automatically.
"""
from __future__ import annotations

import re
from typing import Optional

# ---------------------------------------------------------------------------
# Month abbreviation tables
# ---------------------------------------------------------------------------

_MONTH_ABBR = {
    "jan": "Jan", "january": "Jan",
    "feb": "Feb", "february": "Feb",
    "mar": "Mar", "march": "Mar",
    "apr": "Apr", "april": "Apr",
    "may": "May",
    "jun": "Jun", "june": "Jun",
    "jul": "Jul", "july": "Jul",
    "aug": "Aug", "august": "Aug",
    "sep": "Sep", "sept": "Sep", "september": "Sep",
    "oct": "Oct", "october": "Oct",
    "nov": "Nov", "november": "Nov",
    "dec": "Dec", "december": "Dec",
}

# Month name → month number (for quarter detection)
_MONTH_NUM = {
    "Jan": 1, "Feb": 2, "Mar": 3, "Apr": 4,
    "May": 5, "Jun": 6, "Jul": 7, "Aug": 8,
    "Sep": 9, "Oct": 10, "Nov": 11, "Dec": 12,
}


def _month_to_quarter(abbr: str) -> int:
    """Convert a month abbreviation to its Q number (1–4)."""
    n = _MONTH_NUM.get(abbr, 1)
    return (n - 1) // 3 + 1


# ---------------------------------------------------------------------------
# Core: normalize_tenor
# ---------------------------------------------------------------------------

def normalize_tenor(raw: str) -> Optional[str]:
    """
    Convert any raw tenor string into canonical form.

    Canonical forms:
        Monthly  →  "Jan27", "Apr28", "Dec30", etc.
        Quarterly →  "Q127", "Q230", "Q428", etc.
        Half-year → "H127", "H229" (if used)

    Supports:
        • Any 2-digit year suffix (25–39)
        • All 12 months (full name, abbreviation, reversed order)
        • Q1–Q4 with any year
        • nQYY form (e.g. "1Q27", "2Q28")
        • Date-range shorthand (e.g. "Jan27-Mar27" → Q127)
        • Case-insensitive

    Returns None if tenor cannot be parsed.
    """
    if not raw:
        return None

    s = raw.strip().lower()

    # 1. Quarterly: Q1-27, Q127, Q1'27, q1 27 -----------------------------------------
    m = re.match(
        r"q\s*([1-4])\s*[-'\s]?\s*(\d{2})\b",
        s
    )
    if m:
        return f"Q{m.group(1)}{m.group(2)}"

    # 2. nQYY form: 1Q27, 2Q28 ----------------------------------------------------------
    m = re.match(r"([1-4])\s*q\s*(\d{2})\b", s)
    if m:
        return f"Q{m.group(1)}{m.group(2)}"

    # Build month pattern for reuse below
    month_pattern = "|".join(sorted(_MONTH_ABBR.keys(), key=len, reverse=True))

    # 3. Date-range shorthand: "Jan27-Mar27" → Q (from start month) --------------------
    # Must check BEFORE plain monthly pattern to avoid Jan27-Mar27 → Jan27
    m = re.match(
        rf"({month_pattern})\s*(\d{{2}})\s*[-–]\s*(?:{month_pattern})\s*\d{{2}}",
        s
    )
    if m:
        abbr   = _MONTH_ABBR[m.group(1).lower()]
        year   = m.group(2)
        q_num  = _month_to_quarter(abbr)
        return f"Q{q_num}{year}"

    # 4. Monthly — Month then Year: Jan27, Jan-27, January 27, jan 2027 -----------------
    m = re.match(
        rf"({month_pattern})\s*[-/'\s]?\s*(\d{{2,4}})\b",
        s
    )
    if m:
        abbr = _MONTH_ABBR[m.group(1).lower()]
        year = m.group(2)[-2:]   # take last 2 digits (handles "2027" → "27")
        return f"{abbr}{year}"

    # 5. Monthly — Year then Month: 27-Jan, 27Jan -----------------------------------
    m = re.match(
        rf"(\d{{2}})\s*[-/]?\s*({month_pattern})\b",
        s
    )
    if m:
        year  = m.group(1)
        abbr  = _MONTH_ABBR[m.group(2).lower()]
        return f"{abbr}{year}"

    # Preserve the legacy H1/H2 canonical form for both half-year spellings.
    m = re.fullmatch(r"([12])h\s*[-'\s]?\s*(\d{2}|\d{4})", s)
    if m:
        return f"H{m.group(1)}{m.group(2)[-2:]}"
    m = re.fullmatch(r"cal\s*[-'\s]?\s*(\d{2}|\d{4})", s)
    if m:
        return f"Cal{m.group(1)[-2:]}"

    # 6. Half-year: H1-27, H227, h1'28 -----------------------------------------------
    m = re.match(r"h\s*([12])\s*[-'\s]?\s*(\d{2})\b", s)
    if m:
        return f"H{m.group(1)}{m.group(2)}"

    return None


def normalize_tenor_fuzzy(raw: str, default_year: str = "27") -> Optional[str]:
    """
    Like normalize_tenor but handles bare month names without a year
    (e.g. "Jan", "Feb", "Q1") by appending default_year as fallback.

    Try order:
      1. Exact normalize_tenor(raw)
      2. normalize_tenor(raw + default_year)  — handles "Jan" → "Jan27"
      3. normalize_tenor(raw + "'" + default_year)  — handles "Q1" → "Q1'27"
    """
    # First: try as-is
    result = normalize_tenor(raw)
    if result:
        return result

    if not raw:
        return None

    s = raw.strip()

    # If the raw string already contains a year (2+ consecutive digits), don't add more
    # Note: "Q1" has a single digit which is NOT a year — allow fallback for it
    if re.search(r"\d{2}", s):
        return None

    # Append default year and try again
    result = normalize_tenor(s + default_year)
    if result:
        return result

    # Try with separator (e.g. "Q1" → "Q1-27")
    result = normalize_tenor(s + "-" + default_year)
    return result


# ---------------------------------------------------------------------------
# Band detection
# ---------------------------------------------------------------------------

def detect_band(
    atm: float,
    lower: float,
    configured_widths: dict[str, float] | None = None,
) -> str:
    """
    Infer the protection band from the two strikes.

    When *configured_widths* is supplied (e.g. ``{"-6": 6.0, "-8": 8.0}``), it is
    checked **first** so configured bands for the active RFQ take priority.

    Tolerance: ±1.5 bbl to handle CP rounding.
    """
    diff = round(atm - lower, 2)
    # Check configured bands first so they take priority
    if configured_widths:
        best_label = None
        best_delta = 1.51
        for label, width in configured_widths.items():
            delta = abs(diff - width)
            if delta <= 1.5 and delta < best_delta:
                best_delta = delta
                best_label = label
        if best_label is not None:
            return best_label

    # Direct integer rounding fallback for protection bands (e.g. -5, -6, -7, -8, -9, -10, etc.)
    rounded = round(diff)
    if 1 <= rounded <= 30 and abs(diff - rounded) <= 1.5:
        return f"-{rounded}"

    # For non-standard bands, return the actual width
    return f"other({diff:.1f})"


# ---------------------------------------------------------------------------
# Numeric cleaning
# ---------------------------------------------------------------------------

def clean_price(val: str) -> float:
    """Strip $, spaces, commas and convert to float. Raises ValueError on failure."""
    if "/" in val or "\\" in val:
        raise ValueError(f"Slash-delimited string is not a single price: '{val}'")
    cleaned = re.sub(r"[^\d.]", "", val.strip())
    if not cleaned:
        raise ValueError(f"Cannot extract number from: '{val}'")
    return float(cleaned)


def safe_float(val: str, default: float = 0.0) -> float:
    """Like clean_price but returns default instead of raising."""
    try:
        return clean_price(val)
    except (ValueError, AttributeError):
        return default


# ---------------------------------------------------------------------------
# Table text splitting (handles TSV and space-aligned tables)
# ---------------------------------------------------------------------------

def split_table_line(line: str) -> list[str]:
    """Split a table row into cells — tabs first, then whitespace."""
    if "\t" in line:
        return [c.strip() for c in line.split("\t") if c.strip()]
    return line.split()


def is_header_line(line: str) -> bool:
    """Heuristic: a line is a header if it has mostly non-numeric tokens and no valid tenor data."""
    cells = line.split("\t") if "\t" in line else line.split()
    if not cells:
        return True
    numeric = sum(1 for c in cells if re.match(r"^\$?[\d.]+$", c))
    return numeric < 2


def extract_table_rows(raw: str, skip_header: bool = True) -> list[list[str]]:
    """
    Parse a raw table string (TSV or space-aligned) into a list of cell lists.
    Skips blank lines and optional header rows.
    """
    rows: list[list[str]] = []
    header_skipped = not skip_header

    for line in raw.splitlines():
        line = line.strip()
        if not line:
            continue
        cells = split_table_line(line)
        if not cells:
            continue
        if not header_skipped and is_header_line(line):
            header_skipped = True
            continue
        rows.append(cells)
    return rows


