"""Valuation time policy used by all benchmark sources."""
from __future__ import annotations

import re
from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

MYT = timezone(timedelta(hours=8))
CLOCK = r"\d{2}:\d{2}(?::\d{2}(?:\.\d+)?)?(?:Z|[+-]\d{2}:\d{2})?"


def resolve_timezone(name):
    if name in ("UTC", "Etc/UTC", "Z"):
        return timezone.utc
    if name in ("Asia/Kuala_Lumpur", "Asia/Singapore", "MYT"):
        return MYT
    if not isinstance(name, str) or not name.strip():
        raise ValueError("Configure the source valuation timezone.")
    if re.fullmatch(r"[+-]\d{2}:\d{2}", name):
        hours, minutes = map(int, name[1:].split(":"))
        if minutes > 59 or hours > 14 or (hours == 14 and minutes):
            raise ValueError("Invalid valuation timezone offset.")
        return timezone((1 if name[0] == "+" else -1) * timedelta(hours=hours, minutes=minutes))
    try:
        return ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError) as exc:
        raise ValueError(
            f"Unknown or unavailable source timezone {name!r}; check the name and install tzdata on Windows."
        ) from exc


def _source_date(value):
    text = str(value or "").strip()
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", text):
        return date.fromisoformat(text)
    if re.fullmatch(r"\d{2}/\d{2}/\d{4}", text):
        return datetime.strptime(text, "%d/%m/%Y").date()
    raise ValueError(
        "A clock-only valuation requires an explicit source valuation date (YYYY-MM-DD or DD/MM/YYYY)."
    )


def infer_response_datetime(session_date, blast_time, response_clock):
    """Date an MYT clock-only response; never turn small clock skew into a day."""
    base = _source_date(session_date)
    blast_text = str(blast_time or '').strip()
    blast = time.fromisoformat(blast_text) if blast_text else None
    response = time.fromisoformat(str(response_clock or '').strip())
    if blast is not None and blast >= time(18) and response <= time(8):
        base += timedelta(days=1)
    return datetime.combine(base, response, MYT)


def normalize_valuation_timestamp(raw, source_timezone, valuation_date=None, *, clock_format=None):
    """Return a canonical ISO instant in MYT without guessing a date."""
    text = str(raw if raw is not None else "").strip()
    if clock_format is not None:
        # Saved Bloomberg option time is integer HHMM (300 = 03:00), not
        # seconds or a date. Opt in by field; other sources stay strict.
        if (clock_format != "HHMM" or isinstance(raw, bool)
                or not isinstance(raw, (str, int)) or not re.fullmatch(r"[0-9]{1,4}", text)):
            raise ValueError("Saved option valuation time must be integer HHMM (for example 1521 or 300).")
        text = text.zfill(4)
        text = f"{text[:2]}:{text[2:]}"
    if re.fullmatch(CLOCK, text):
        stamp = datetime.combine(
            _source_date(valuation_date), time.fromisoformat(text.replace("Z", "+00:00"))
        )
    elif re.fullmatch(r"\d{4}-\d{2}-\d{2}[T ]" + CLOCK, text):
        stamp = datetime.fromisoformat(text.replace("Z", "+00:00"))
    else:
        stamp = None
        for pattern in ("%d/%m/%Y %H:%M:%S", "%d/%m/%Y %H:%M"):
            try:
                stamp = datetime.strptime(text, pattern)
                break
            except ValueError:
                pass
        if stamp is None:
            raise ValueError(
                "Enter a valid valuation time or date and time; slash dates must use DD/MM/YYYY."
            )
    if valuation_date not in (None, "") and stamp.date() != _source_date(valuation_date):
        raise ValueError("The source valuation date conflicts with its timestamp.")
    if stamp.tzinfo is None:
        zone = resolve_timezone(source_timezone)
        first, second = stamp.replace(tzinfo=zone, fold=0), stamp.replace(tzinfo=zone, fold=1)
        if (
            first.utcoffset() != second.utcoffset()
            or first.astimezone(timezone.utc).astimezone(zone).replace(tzinfo=None) != stamp
        ):
            raise ValueError(
                "The source clock is ambiguous or invalid at a daylight-saving transition; provide its UTC offset."
            )
        stamp = first
    return stamp.astimezone(MYT).isoformat()
