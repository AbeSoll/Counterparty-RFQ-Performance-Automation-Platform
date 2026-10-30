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
    requested = request_datetime(session_date, blast_text) if blast_text else None
    if requested is not None:
        base = requested.date()
    blast = requested.time() if requested is not None else None
    response = time.fromisoformat(str(response_clock or '').strip())
    if blast is not None and blast >= time(18) and response <= time(8):
        base += timedelta(days=1)
    return datetime.combine(base, response, MYT)


def request_datetime(session_date, raw):
    """Actual request instant; session_date is only a legacy clock's date basis."""
    text = str(raw or '').strip()
    if not text:
        return None
    if re.fullmatch(CLOCK, text):
        clock = time.fromisoformat(text.replace('Z', '+00:00'))
        return datetime.combine(_source_date(session_date), clock, clock.tzinfo or MYT).astimezone(MYT)
    return datetime.fromisoformat(normalize_valuation_timestamp(text, 'MYT'))


def normalize_request_time(raw, session_date):
    """Keep legacy clocks compatible; accept explicit local/offset ISO datetimes."""
    if not isinstance(raw, str):
        raise ValueError('RFQ.T must be HH:MM:SS or a full ISO date/time in MYT')
    text = raw.strip()
    if not text:
        return ''
    try:
        stamp = request_datetime(session_date, text)
    except (ValueError, TypeError):
        raise ValueError('RFQ.T must be HH:MM:SS or a full ISO date/time in MYT') from None
    return stamp.time().isoformat() if re.fullmatch(r'\d{2}:\d{2}:\d{2}', text) else stamp.isoformat()


def quote_request_time(quote, session):
    """A CP-specific request/refresh takes precedence over the basket blast."""
    return quote.get('requested_at') or session.get('rfq_t')


def recorded_arrival_seconds(session_date, requested_at, quoted_at):
    """Exact absolute arrival instant for matched quote comparisons, not latency.

    Date a legacy clock from its actual request (including midnight rollover).
    Missing/invalid quote evidence never inherits another quote's arrival.
    """
    from decimal import Decimal
    if not quoted_at:
        return None
    try:
        text = str(quoted_at).strip()
        if re.fullmatch(CLOCK, text):
            arrival = infer_response_datetime(session_date, requested_at, text)
            explicit_zone = time.fromisoformat(text.replace('Z', '+00:00')).tzinfo
            if explicit_zone is not None:
                arrival = arrival.replace(tzinfo=explicit_zone)
        else:
            arrival = datetime.fromisoformat(normalize_valuation_timestamp(text, 'MYT'))
        elapsed = arrival.astimezone(timezone.utc) - datetime(1970, 1, 1, tzinfo=timezone.utc)
        return (Decimal(elapsed.days * 86400 + elapsed.seconds)
                + Decimal(elapsed.microseconds) / Decimal(1000000))
    except (TypeError, ValueError, OverflowError):
        return None


def session_activity_dates(session, responses):
    """Known activity dates for selector labels; never reassign the session date."""
    days = set()
    try:
        sent = request_datetime(session.get('date'), session.get('rfq_t'))
        if sent:
            days.add(sent.date().isoformat())
    except (ValueError, TypeError):
        pass
    for response in responses.values():
        values = [response.get('received_at'), response.get('rfq_a')]
        values.extend(q.get(field) for q in response.get('quotes', []) for field in ('requested_at', 'quoted_at'))
        for raw in values:
            text = str(raw or '')
            if not re.match(r'^\d{4}-\d{2}-\d{2}[T ]', text):
                continue
            try:
                days.add(datetime.fromisoformat(normalize_valuation_timestamp(text, 'MYT')).date().isoformat())
            except (ValueError, TypeError):
                pass
    return dict(activity_date_from=min(days), activity_date_to=max(days)) if days else {}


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
        if int(text[:2]) > 23 or int(text[2:]) > 59:
            raise ValueError("Saved option valuation time must be a valid 00:00 to 23:59 clock.")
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
