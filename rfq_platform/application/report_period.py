"""Inclusive RFQ business-date periods shared by reports and analytics."""
from calendar import monthrange
from datetime import date, datetime
import re


def _day(value, name):
    text = str(value or '').strip()
    try:
        parsed = date.fromisoformat(text)
        if parsed.isoformat() != text:
            raise ValueError
        return parsed
    except ValueError as exc:
        raise ValueError(f'{name} must be a valid YYYY-MM-DD date') from exc


def resolve_period(scope, month_str, *, date_from=None, date_to=None, require_cutoff=False):
    """Resolve dates only; never infer quote dates or change calculation weights."""
    scope = str(scope or 'monthly').strip().lower()
    if scope not in {'monthly', 'mtd', 'ytd', 'custom'}:
        raise ValueError('scope must be monthly, mtd, ytd, or custom')
    month = str(month_str or '').strip().replace('_', '-')
    try:
        if not re.fullmatch(r'\d{4}-\d{2}', month):
            raise ValueError
        anchor = datetime.strptime(month, '%Y-%m')
    except ValueError as exc:
        raise ValueError('month must be a valid YYYY-MM value') from exc
    month_end = date(anchor.year, anchor.month, monthrange(anchor.year, anchor.month)[1])
    if scope == 'monthly':
        start, end = date(anchor.year, anchor.month, 1), month_end
        label = anchor.strftime('%b %Y')
    elif scope in ('mtd', 'ytd'):
        if (scope == 'mtd' or require_cutoff) and not str(date_to or '').strip():
            raise ValueError(f'{scope.upper()} scope requires an explicit date_to cutoff')
        end = _day(date_to or month_end.isoformat(), 'date_to')
        if end.strftime('%Y-%m') != month:
            raise ValueError('date_to must be within the selected month')
        start = date(anchor.year, anchor.month if scope == 'mtd' else 1, 1)
        label = f"{scope.upper()} through {end.strftime('%d %b %Y')}"
    else:
        start, end = _day(date_from, 'date_from'), _day(date_to, 'date_to')
        if start > end:
            raise ValueError('date_from must be on or before date_to')
        label = f"{start.strftime('%d %b %Y')} - {end.strftime('%d %b %Y')}"
    return dict(scope=scope, month=month, date_from=start.isoformat(), date_to=end.isoformat(), period_label=label)


def _one(query, name, default=None):
    values = query.get(name, [default])
    if not isinstance(values, list) or len(values) != 1:
        raise ValueError(f'Supply one {name} parameter')
    return values[0]


def history_period(query, default_month):
    """Old From/To URLs remain custom ranges; new presets require explicit cutoffs."""
    return resolve_period(_one(query, 'period', 'custom'), _one(query, 'month', default_month),
                          date_from=_one(query, 'from'),
                          date_to=_one(query, 'to') if _one(query, 'period', 'custom') == 'custom'
                          else _one(query, 'date_to'), require_cutoff=True)
