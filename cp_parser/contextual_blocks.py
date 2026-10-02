"""Context-aware parsing for tenor/reference headers followed by spread quotes."""
from __future__ import annotations

import re

from cp_parser.models import TenorQuote
from cp_parser.normalizers import detect_band, normalize_tenor, normalize_tenor_fuzzy


_TENOR = (
    r"(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|jun(?:e)?|"
    r"jul(?:y)?|aug(?:ust)?|sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|"
    r"dec(?:ember)?)\s*[-/' ]?\s*\d{2,4}"
    r"|q\s*[1-4]\s*[-/' ]?\s*\d{2,4}"
    r"|[1-4]\s*q\s*[-/' ]?\s*\d{2,4}"
)
_PRICE = r"\d{1,3}(?:[.,]\d{1,6})?"
_YEAR = r"(?:20\d{2}|[2-3]\d)"
_LOOSE_TENOR = (
    rf"(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|jun(?:e)?|"
    rf"jul(?:y)?|aug(?:ust)?|sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|"
    rf"dec(?:ember)?)(?:\s*[-/']?\s*{_YEAR})?"
    rf"|q\s*[1-4](?:\s*[-/']?\s*{_YEAR})?"
    rf"|[1-4]\s*q(?:\s*[-/']?\s*{_YEAR})?"
)

_REFERENCE_HEADER_RE = re.compile(
    rf"(?P<tenor>{_TENOR})\s*(?:[:|\-]\s*)?"
    rf"(?:(?:swap\s*)?(?:ref(?:erence)?|atm))\s*(?:[:=@\-]\s*)?"
    rf"\$?(?P<reference>{_PRICE})",
    re.IGNORECASE,
)

_REFERENCE_PREFIX_RE = re.compile(
    rf"(?:(?:swap\s*)?(?:ref(?:erence)?|atm))\s*(?:[:|=@\-]\s*)?"
    rf"(?P<tenor>{_TENOR})\s*(?:[:|=@\-]\s*)?\$?(?P<reference>{_PRICE})",
    re.IGNORECASE,
)

_SPREAD_QUOTE_RE = re.compile(
    rf"\$?(?P<upper>{_PRICE})\s*(?:/|\\|\bx\b)\s*\$?(?P<lower>{_PRICE})"
    rf"\s*(?:(?:put\s*spread|p/?s)\s*(?:offer(?:ed)?|bid|indic(?:ative)?)?"
    rf"\s*(?:=|:|@|\bis\b)?|(?:=|:|@))\s*\$?(?P<premium>{_PRICE})"
    rf"(?:\s*(?:offer(?:ed)?|bid|indic(?:ative)?))?",
    re.IGNORECASE,
)

_INLINE_REFERENCE_RE = re.compile(
    rf"(?<![a-z0-9])(?P<tenor>{_LOOSE_TENOR})\s*[:=@]?\s*"
    rf"\$?(?P<reference>{_PRICE})",
    re.IGNORECASE,
)

_TENOR_ROW_RE = re.compile(
    rf"^\s*(?P<tenor>{_LOOSE_TENOR})(?=\s|[:|\-])(?P<body>.*)$",
    re.IGNORECASE,
)

_INLINE_QUOTE_RE = re.compile(
    rf"\$?(?P<upper>{_PRICE})\s*(?:/|\\|\bx\b)\s*\$?(?P<lower>{_PRICE})"
    rf"[\s,]*(?:(?:put\s*spread|p/?s)\s*)?(?:=|:|@)?\s*"
    rf"\$?(?P<premium>{_PRICE})\s*(?P<quote_type>offer(?:ed)?|bid|indic(?:ative)?)\b",
    re.IGNORECASE,
)

_MATRIX_TENOR_RE = re.compile(
    rf"(?<![a-z0-9])(?P<tenor>{_LOOSE_TENOR})(?![a-z0-9])",
    re.IGNORECASE,
)
_MATRIX_SWAP_ROW_RE = re.compile(
    r"^\s*(?:swap\s*ref(?:erence)?|swap|ref(?:erence)?)\b",
    re.IGNORECASE,
)
_MATRIX_BAND_5_ROW_RE = re.compile(
    r"^\s*(?:atm\s*[-_/]?\s*5|\$?\s*5\s*(?:ps|wide|put\s*spread))\b",
    re.IGNORECASE,
)
_MATRIX_BAND_10_ROW_RE = re.compile(
    r"^\s*(?:atm\s*[-_/]?\s*10|\$?\s*10\s*(?:ps|wide|put\s*spread))\b",
    re.IGNORECASE,
)


def _decimal(value: str) -> float:
    """Convert Bloomberg-style decimal text without accepting arbitrary symbols."""
    return float(value.replace(",", "."))


def _normalize_pasted_text(raw_text: str) -> str:
    """Normalize harmless clipboard punctuation without changing numeric meaning."""
    return raw_text.translate(
        str.maketrans(
            {
                "\u00a0": " ",
                "×": "x",
                "／": "/",
                "＝": "=",
                "：": ":",
                "’": "'",
                "–": "-",
                "—": "-",
            }
        )
    )


def _default_year(active_tenors: list[str] | None, raw_text: str) -> str:
    for tenor in active_tenors or []:
        match = re.search(r"(\d{2})$", tenor)
        if match:
            return match.group(1)
    match = re.search(rf"(?:q\s*[1-4]|[1-4]\s*q)\s*[-/']?\s*({_YEAR})", raw_text, re.I)
    return match.group(1)[-2:] if match else "27"


def parse_contextual_spread_blocks(raw_text: str) -> list[TenorQuote]:
    """Parse ``tenor ref`` blocks while retaining the active tenor/reference.

    Supported quote ordering includes both ``spread = premium offer`` and
    ``spread offer = premium``. Only financially coherent -5/-10 structures
    are returned; header/reference lines cannot become premiums by themselves.
    """
    quotes: list[TenorQuote] = []
    current_tenor: str | None = None
    current_reference: float | None = None

    normalized = _normalize_pasted_text(raw_text)
    for raw_line in re.split(r"[;\r\n]+", normalized):
        line = raw_line.strip()
        if not line:
            continue

        header = _REFERENCE_HEADER_RE.search(line) or _REFERENCE_PREFIX_RE.search(line)
        if header:
            current_tenor = normalize_tenor(header.group("tenor"))
            current_reference = _decimal(header.group("reference"))

        match = _SPREAD_QUOTE_RE.search(line)
        if not match or not current_tenor or current_reference is None:
            continue

        shown_upper = _decimal(match.group("upper"))
        shown_lower = _decimal(match.group("lower"))
        premium = _decimal(match.group("premium"))
        band = detect_band(shown_upper, shown_lower)

        if band not in {"-5", "-10"}:
            continue
        if not (30.0 <= current_reference <= 250.0):
            continue
        if not (30.0 <= shown_lower < shown_upper <= 250.0):
            continue
        if abs(shown_upper - current_reference) > 1.5:
            continue
        if not (0.0 < premium < 25.0):
            continue

        width = 5.0 if band == "-5" else 10.0
        quote_type = "Offer" if re.search(r"\boffer(?:ed)?\b", line, re.I) else "Indic"
        # Preserve repeats for factory-level conflict reconciliation. Keeping
        # only the last value here would hide contradictory CP quotes.
        quotes.append(TenorQuote(
            tenor=current_tenor,
            band=band,
            atm_strike=current_reference,
            lower_strike=round(current_reference - width, 4),
            premium=premium,
            swap_ref=current_reference,
            quote_type=quote_type,
        ))

    return quotes


def parse_inline_reference_quotes(
    raw_text: str, active_tenors: list[str] | None = None
) -> list[TenorQuote]:
    """Parse a compact reference matrix followed by two inline quotes per tenor.

    Example::

        refs
        jan 80.65, feb 79.73, mar 78.94, 1q27 79.78
        jan 80.5/70.5 4.69 offer, 80.5/75.5 2.66 offer

    Reference values remain swap references; explicitly displayed strikes are
    preserved as the quote legs.
    """
    normalized = _normalize_pasted_text(raw_text)
    year = _default_year(active_tenors, normalized)
    allowed = {tenor.lower() for tenor in active_tenors or []}
    references: dict[str, float] = {}

    for line in normalized.splitlines():
        if "/" in line or "\\" in line:
            continue
        matches = list(_INLINE_REFERENCE_RE.finditer(line))
        if len(matches) < 2:
            continue
        for match in matches:
            tenor = normalize_tenor(match.group("tenor"))
            if tenor is None:
                tenor = normalize_tenor_fuzzy(match.group("tenor"), default_year=year)
            if not tenor or (allowed and tenor.lower() not in allowed):
                continue
            reference = _decimal(match.group("reference"))
            if 0.0 < reference < 500.0:
                references[tenor.lower()] = reference

    if not references:
        return []

    quotes: list[TenorQuote] = []
    # Each comma-separated tenor starts a new quote row. Otherwise all
    # spreads on an MS prose line would inherit its first tenor.
    quote_lines = re.split(rf",\s*(?=(?:{_LOOSE_TENOR})(?=\s|[:|\-]))", normalized,
                           flags=re.IGNORECASE)
    for line in "\n".join(quote_lines).splitlines():
        row = _TENOR_ROW_RE.match(line)
        if not row or not _INLINE_QUOTE_RE.search(row.group("body")):
            continue

        tenor = normalize_tenor(row.group("tenor"))
        if tenor is None:
            tenor = normalize_tenor_fuzzy(row.group("tenor"), default_year=year)
        if not tenor or (allowed and tenor.lower() not in allowed):
            continue
        reference = references.get(tenor.lower())
        if reference is None:
            continue

        for match in _INLINE_QUOTE_RE.finditer(row.group("body")):
            upper = _decimal(match.group("upper"))
            lower = _decimal(match.group("lower"))
            premium = _decimal(match.group("premium"))
            band = detect_band(upper, lower)
            if band not in {"-5", "-10"}:
                continue
            if not (0.0 < lower < upper < 500.0 and 0.0 < premium < 25.0):
                continue
            if abs(upper - reference) > 2.0:
                continue

            raw_type = match.group("quote_type").lower()
            quote_type = "Offer" if raw_type.startswith("offer") else (
                "Bid" if raw_type == "bid" else "Indic"
            )
            # Preserve repeats so the factory can distinguish identical
            # duplicates from economically conflicting values.
            quotes.append(TenorQuote(
                tenor=tenor,
                band=band,
                atm_strike=upper,
                lower_strike=lower,
                premium=premium,
                swap_ref=reference,
                quote_type=quote_type,
            ))

    return quotes


def parse_transposed_premium_matrix(
    raw_text: str, active_tenors: list[str] | None = None
) -> list[TenorQuote]:
    """Parse matrices with tenors in columns and swap/-5/-10 values in rows."""
    normalized = _normalize_pasted_text(raw_text)
    year = _default_year(active_tenors, normalized)
    allowed = {tenor.lower() for tenor in active_tenors or []}

    header_tenors: list[str] = []
    for line in normalized.splitlines():
        found: list[str] = []
        for match in _MATRIX_TENOR_RE.finditer(line):
            tenor = normalize_tenor(match.group("tenor"))
            if tenor is None:
                tenor = normalize_tenor_fuzzy(match.group("tenor"), default_year=year)
            if tenor and (not allowed or tenor.lower() in allowed) and tenor not in found:
                found.append(tenor)
        if len(found) > len(header_tenors):
            header_tenors = found

    if len(header_tenors) < 2:
        return []

    def row_values(pattern: re.Pattern[str]) -> list[float]:
        for line in normalized.splitlines():
            label = pattern.search(line)
            if not label:
                continue
            values = [_decimal(value) for value in re.findall(_PRICE, line[label.end():])]
            if len(values) >= len(header_tenors):
                return values[: len(header_tenors)]
        return []

    swap_values = row_values(_MATRIX_SWAP_ROW_RE)
    premium_5_values = row_values(_MATRIX_BAND_5_ROW_RE)
    premium_10_values = row_values(_MATRIX_BAND_10_ROW_RE)
    if not swap_values or (not premium_5_values and not premium_10_values):
        return []

    quotes: list[TenorQuote] = []
    for index, tenor in enumerate(header_tenors):
        swap_ref = swap_values[index]
        if not 0.0 < swap_ref < 500.0:
            continue
        atm = round(swap_ref, 2)

        for band, premiums, width in (
            ("-5", premium_5_values, 5.0),
            ("-10", premium_10_values, 10.0),
        ):
            if not premiums:
                continue
            premium = premiums[index]
            if not 0.0 < premium < 25.0:
                continue
            quotes.append(
                TenorQuote(
                    tenor=tenor,
                    band=band,
                    atm_strike=atm,
                    lower_strike=round(atm - width, 2),
                    premium=premium,
                    swap_ref=swap_ref,
                )
            )

    return quotes
