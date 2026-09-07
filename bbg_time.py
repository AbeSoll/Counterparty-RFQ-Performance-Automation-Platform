"""Normalize valuation instants without guessing a source date or slash-date order."""
from __future__ import annotations

import re
from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

MYT = timezone(timedelta(hours=8))
CLOCK = r"\d{2}:\d{2}(?::\d{2}(?:\.\d+)?)?(?:Z|[+-]\d{2}:\d{2})?"


def resolve_timezone(name):
    if name in ('UTC', 'Etc/UTC', 'Z'):
        return timezone.utc
    if name in ('Asia/Kuala_Lumpur', 'Asia/Singapore', 'MYT'):
        return MYT
    if not isinstance(name, str) or not name.strip():
        raise ValueError('Configure the source valuation timezone.')
    if re.fullmatch(r'[+-]\d{2}:\d{2}', name):
        hours, minutes = map(int, name[1:].split(':'))
        if minutes > 59 or hours > 14 or (hours == 14 and minutes):
            raise ValueError('Invalid valuation timezone offset.')
        return timezone((1 if name[0] == '+' else -1) * timedelta(hours=hours, minutes=minutes))
    try:
        return ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError) as exc:
        raise ValueError(f'Unknown or unavailable source timezone {name!r}; check the name and install tzdata on Windows.') from exc


def _source_date(value):
    text = str(value or '').strip()
    if re.fullmatch(r'\d{4}-\d{2}-\d{2}', text):
        return date.fromisoformat(text)
    if re.fullmatch(r'\d{2}/\d{2}/\d{4}', text):
        return datetime.strptime(text, '%d/%m/%Y').date()
    raise ValueError('A clock-only valuation requires an explicit source valuation date (YYYY-MM-DD or DD/MM/YYYY).')


def normalize_valuation_timestamp(raw, source_timezone, valuation_date=None):
    """Return ISO MYT. API callers may supply only an actual source valuation date.

    Manual entry can explicitly use the selected RFQ date. Ambiguous or nonexistent
    daylight-saving clock times require a source timestamp carrying its UTC offset.
    """
    text = str(raw or '').strip()
    if re.fullmatch(CLOCK, text):
        stamp = datetime.combine(_source_date(valuation_date), time.fromisoformat(text.replace('Z', '+00:00')))
    elif re.fullmatch(r'\d{4}-\d{2}-\d{2}[T ]' + CLOCK, text):
        stamp = datetime.fromisoformat(text.replace('Z', '+00:00'))
    else:
        stamp = None
        for pattern in ('%d/%m/%Y %H:%M:%S', '%d/%m/%Y %H:%M'):
            try:
                stamp = datetime.strptime(text, pattern)
                break
            except ValueError:
                pass
        if stamp is None:
            raise ValueError('Enter a valid valuation time or date and time; slash dates must use DD/MM/YYYY.')
    if valuation_date not in (None, '') and stamp.date() != _source_date(valuation_date):
        raise ValueError('The source valuation date conflicts with its timestamp.')
    if stamp.tzinfo is None:
        zone = resolve_timezone(source_timezone)
        first, second = stamp.replace(tzinfo=zone, fold=0), stamp.replace(tzinfo=zone, fold=1)
        if first.utcoffset() != second.utcoffset() or first.astimezone(timezone.utc).astimezone(zone).replace(tzinfo=None) != stamp:
            raise ValueError('The source clock is ambiguous or invalid at a daylight-saving transition; provide its UTC offset.')
        stamp = first
    return stamp.astimezone(MYT).isoformat()
