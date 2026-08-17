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

    # 6. Half-year: H1-27, H227, h1'28 -----------------------------------------------
    m = re.match(r"h\s*([12])\s*[-'\s]?\s*(\d{2})\b", s)
    if m:
        return f"H{m.group(1)}{m.group(2)}"

    return None


# ---------------------------------------------------------------------------
# Band detection
# ---------------------------------------------------------------------------

def detect_band(atm: float, lower: float) -> str:
    """
    Infer the protection band from the two strikes.
    Tolerance: ±1.5 bbl to handle CP rounding.
    """
    diff = round(atm - lower, 2)
    if abs(diff - 5.0) <= 1.5:
        return "-5"
    if abs(diff - 10.0) <= 1.5:
        return "-10"
    # For non-standard bands, return the actual width
    return f"other({diff:.1f})"


# ---------------------------------------------------------------------------
# Numeric cleaning
# ---------------------------------------------------------------------------

def clean_price(val: str) -> float:
    """Strip $, spaces, commas and convert to float. Raises ValueError on failure."""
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
    """Split a table row into cells — tabs first, then multi-space collapse."""
    if "\t" in line:
        return [c.strip() for c in line.split("\t")]
    return [c.strip() for c in re.split(r"  +", line.strip()) if c.strip()]


def is_header_line(line: str) -> bool:
    """Heuristic: a line is a header if it has mostly non-numeric tokens."""
    cells = split_table_line(line)
    if not cells:
        return True
    numeric = sum(1 for c in cells if re.match(r"^\$?[\d.]+$", c))
    return numeric < len(cells) / 2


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



# ---------------------------------------------------------------------------
# Band detection
# ---------------------------------------------------------------------------

def detect_band(atm: float, lower: float) -> str:
    """
    Infer the protection band from the two strikes.

    Band tolerance: ±1.5 bbl to handle rounding (e.g. 80.80 − 75.80 = 5.00
    but some CPs round strikes to nearest 0.5).
    """
    diff = round(atm - lower, 2)
    if abs(diff - 5.0) <= 1.5:
        return "-5"
    if abs(diff - 10.0) <= 1.5:
        return "-10"
    return f"unknown({diff:.1f})"


# ---------------------------------------------------------------------------
# Numeric cleaning
# ---------------------------------------------------------------------------

def clean_price(val: str) -> float:
    """
    Strip currency symbols, spaces, commas and convert to float.
    Raises ValueError if value cannot be parsed.
    """
    cleaned = re.sub(r"[^\d.]", "", val.strip())
    if not cleaned:
        raise ValueError(f"Cannot extract number from: '{val}'")
    return float(cleaned)


def safe_float(val: str, default: float = 0.0) -> float:
    """Like clean_price but returns default on failure instead of raising."""
    try:
        return clean_price(val)
    except (ValueError, AttributeError):
        return default


# ---------------------------------------------------------------------------
# Table text splitting (handles both TSV and space-aligned tables)
# ---------------------------------------------------------------------------

def split_table_line(line: str) -> list[str]:
    """
    Split a table row into cells.
    Tries tab-split first; falls back to collapsing multiple spaces.
    """
    if "\t" in line:
        return [c.strip() for c in line.split("\t")]
    # Collapse 2+ spaces into a single delimiter and split
    return [c.strip() for c in re.split(r"  +", line.strip()) if c.strip()]


def is_header_line(line: str) -> bool:
    """
    Heuristic: a line is a header if it contains mostly non-numeric tokens.
    """
    cells = split_table_line(line)
    if not cells:
        return True
    numeric = sum(1 for c in cells if re.match(r"^\$?[\d.]+$", c))
    return numeric < len(cells) / 2


def extract_table_rows(raw: str, skip_header: bool = True) -> list[list[str]]:
    """
    Parse a raw (possibly tab-separated or space-aligned) table string
    into a list of cell lists, skipping blank lines and optional header.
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
