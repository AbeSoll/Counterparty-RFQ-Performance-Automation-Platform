"""Exact-strike RFQ primitives. Pure domain code; no storage or desktop access.

The v2 path is deliberately separate from legacy tenor/band parsing. A period
label is presentation, a structure ID is linkage, and economic terms determine
comparability. No volume, timestamp or missing-price inference happens here.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal, InvalidOperation, localcontext
import hashlib
import json
import re


STRUCTURE_SCHEMA_VERSION = 2
PRODUCT = "BRENT_APO_PUT_SPREAD"
OUTRIGHT_PUT = "BRENT_APO_PUT"
QUOTE_UNIT = "USD/bbl"
MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun",
          "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")


def identifier(value, field="id"):
    if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.:/-]{0,127}", value):
        raise ValueError(f"{field} must be a stable, non-empty identifier (maximum 128 characters)")
    return value


def decimal_value(value, field, *, optional=False, positive=False):
    if value is None and optional:
        return None
    # JSON floats have already lost the original decimal spelling. New callers
    # must submit decimal strings (integers remain exact). Legacy reads adapt
    # their recorded numbers separately, without rewriting source evidence.
    if isinstance(value, bool) or not isinstance(value, (str, int, Decimal)):
        raise ValueError(f"{field} must be an exact decimal string")
    try:
        number = Decimal(value)
    except (InvalidOperation, ValueError):
        raise ValueError(f"{field} must be a finite decimal") from None
    if (not number.is_finite() or len(number.as_tuple().digits) > 28
            or abs(number.as_tuple().exponent) > 28 or number.adjusted() > 27):
        raise ValueError(f"{field} must be finite with at most 28 digits/decimal places")
    if positive and number <= 0:
        raise ValueError(f"{field} must be positive")
    return number


def decimal_text(value):
    if value is None:
        return None
    if value == 0:
        return "0"
    text = format(value, "f")
    return text.rstrip("0").rstrip(".") if "." in text else text


def exact_difference(left, right):
    # Do not let the process-wide Decimal context round stored financial terms.
    with localcontext() as context:
        context.prec = 100
        return left - right


def exact_sum(left, right):
    with localcontext() as context:
        context.prec = 100
        return left + right


def canonical_json(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def fingerprint(value, version):
    return hashlib.sha256((version + "\n" + canonical_json(value)).encode("utf-8")).hexdigest()


def month_range(start, end):
    """Expand explicit YYYY-MM endpoints inclusively, without year inference."""
    for value in (start, end):
        if not isinstance(value, str) or not re.fullmatch(r"20\d{2}-\d{2}", value):
            raise ValueError("Choose a start and end month between 2000 and 2099")
        date.fromisoformat(value + "-01")
    first = int(start[:4]) * 12 + int(start[5:]) - 1
    last = int(end[:4]) * 12 + int(end[5:]) - 1
    if first > last:
        raise ValueError("End month must be on or after start month")
    return tuple(f"{index // 12:04d}-{index % 12 + 1:02d}" for index in range(first, last + 1))


def preset_months(label, *, allow_ranges=True):
    """Expand a year-bearing month/Q/H/Cal/range label; never infer a year.

    Two-digit years explicitly follow the existing application's 2000–2099
    convention. Custom or yearless labels require supplied delivery_months.
    """
    if not isinstance(label, str):
        raise ValueError("A period label is required")
    text = re.sub(r"[\s'’\-–—]", "", label).upper()
    names = [name.upper() for name in MONTHS]
    span = re.fullmatch(r"([A-Z]{3})(\d{2}|\d{4})?([A-Z]{3})(\d{2}|\d{4})", text) if allow_ranges else None
    if span and span[1] in names and span[3] in names:
        first_year, last_year = span[2] or span[4], span[4]
        year1 = int(first_year) + (2000 if len(first_year) == 2 else 0)
        year2 = int(last_year) + (2000 if len(last_year) == 2 else 0)
        return month_range(f"{year1:04d}-{names.index(span[1])+1:02d}",
                           f"{year2:04d}-{names.index(span[3])+1:02d}")
    match = re.fullmatch(r"([A-Z]{3}|Q[1-4]|[12]H|H[12]|CAL)(\d{2}|\d{4})", text)
    if not match:
        raise ValueError("Period needs explicit months or a supported label with a year")
    token, raw_year = match.groups()
    year = int(raw_year) + (2000 if len(raw_year) == 2 else 0)
    if not 1 <= year <= 9999:
        raise ValueError("Invalid delivery year")
    if token in names:
        start, count = names.index(token) + 1, 1
    elif token.startswith("Q"):
        start, count = (int(token[1]) - 1) * 3 + 1, 3
    elif token in ("1H", "H1", "2H", "H2"):
        start, count = (1, 6) if "1" in token else (7, 6)
    elif token == "CAL":
        start, count = 1, 12
    else:
        raise ValueError("Unsupported period preset; supply explicit months")
    return tuple(f"{year:04d}-{month:02d}" for month in range(start, start + count))


def canonical_period_label(delivery_months):
    """One spelling per delivery window, derived only from its months.

    Mar'27, Q1'27, 1H'27, Cal'27, Mar-May'27, Nov'26-Feb'27 (the spelling the
    period composer already uses), so Mar-27, Mar27 and Mar'27 read the same.
    """
    months = tuple(delivery_months)
    index = [int(m[:4]) * 12 + int(m[5:7]) - 1 for m in months]
    short = lambda m: f"{MONTHS[int(m[5:7]) - 1]}'{m[2:4]}"
    if not months or index != list(range(index[0], index[0] + len(index))):
        return " + ".join(short(m) for m in months)
    first, last, count = months[0], months[-1], len(months)
    year, start = first[2:4], int(first[5:7])
    if count == 1:
        return short(first)
    if first[:4] == last[:4]:
        if count == 3 and start in (1, 4, 7, 10):
            return f"Q{(start - 1) // 3 + 1}'{year}"
        if count == 6 and start in (1, 7):
            return f"{1 if start == 1 else 2}H'{year}"
        if count == 12:
            return f"Cal'{year}"
        return f"{MONTHS[start - 1]}-{MONTHS[int(last[5:7]) - 1]}'{year}"
    return f"{short(first)}-{short(last)}"


def display_period_label(label, delivery_months):
    """Canonical spelling for a recognised tenor label; a custom name is kept as typed."""
    try:
        recognised = preset_months(label) == tuple(delivery_months)
    except ValueError:
        recognised = False
    return canonical_period_label(delivery_months) if recognised else label


@dataclass(frozen=True)
class DeliveryPeriod:
    period_id: str
    label: str
    delivery_months: tuple[str, ...]
    monthly_quantities_bbl: tuple[Decimal, ...] | None = None

    def __post_init__(self):
        identifier(self.period_id, "period_id")
        if not isinstance(self.label, str) or not self.label.strip() or len(self.label) > 128:
            raise ValueError("A delivery label of 1–128 characters is required")
        if not isinstance(self.delivery_months, (tuple, list)) or not self.delivery_months:
            raise ValueError("An explicit delivery month schedule is required")
        months = tuple(self.delivery_months)
        for month in months:
            if not isinstance(month, str) or not re.fullmatch(r"\d{4}-\d{2}", month):
                raise ValueError("Delivery months must use YYYY-MM")
            date.fromisoformat(month + "-01")
        if months != tuple(sorted(set(months))):
            raise ValueError("Delivery months must be unique and chronological")
        object.__setattr__(self, "delivery_months", months)
        # Standard presets cannot contradict saved months. Existing custom
        # labels retain their explicit schedules rather than being reinterpreted.
        try:
            preset = preset_months(self.label, allow_ranges=False)
        except ValueError:
            preset = None
        if preset is not None and preset != months:
            raise ValueError("Period label conflicts with its explicit delivery months")
        if self.monthly_quantities_bbl is not None:
            if not isinstance(self.monthly_quantities_bbl, (tuple, list)) or len(self.monthly_quantities_bbl) != len(months):
                raise ValueError("Quantity schedule must have one value for every delivery month")
            quantities = tuple(decimal_value(v, "monthly_quantity_bbl", positive=True)
                               for v in self.monthly_quantities_bbl)
            object.__setattr__(self, "monthly_quantities_bbl", quantities)

    @classmethod
    def from_dict(cls, row):
        if not isinstance(row, dict) or set(row) - cls.__dataclass_fields__.keys():
            raise ValueError("Unsupported delivery-period fields; do not silently discard terms")
        if not {"period_id", "label", "delivery_months"} <= row.keys():
            raise ValueError("period_id, label and delivery_months are required")
        return cls(row["period_id"], row["label"], row["delivery_months"], row.get("monthly_quantities_bbl"))

    def to_dict(self):
        return dict(period_id=self.period_id, label=self.label, delivery_months=list(self.delivery_months),
                    monthly_quantities_bbl=None if self.monthly_quantities_bbl is None else
                    [decimal_text(v) for v in self.monthly_quantities_bbl])


@dataclass(frozen=True)
class PutSpreadStructure:
    structure_id: str
    period_id: str
    buy_put_strike: Decimal
    sell_put_strike: Decimal
    quote_basis: str | None = None
    settlement_convention: str | None = None
    product: str = PRODUCT
    quote_unit: str = QUOTE_UNIT
    strike_mode: str = "EXPLICIT_STRIKES"

    def __post_init__(self):
        identifier(self.structure_id, "structure_id")
        identifier(self.period_id, "period_id")
        for field in ("buy_put_strike", "sell_put_strike"):
            object.__setattr__(self, field, decimal_value(getattr(self, field), field, positive=True))
        if self.buy_put_strike <= self.sell_put_strike:
            raise ValueError("Bought put strike must exceed sold put strike")
        if self.product != PRODUCT or self.quote_unit != QUOTE_UNIT or self.strike_mode != "EXPLICIT_STRIKES":
            raise ValueError("The new path currently supports explicit-strike Brent APO put spreads in USD/bbl only")
        for field in ("quote_basis", "settlement_convention"):
            value = getattr(self, field)
            if value is not None and (not isinstance(value, str) or not value.strip() or len(value) > 256):
                raise ValueError(f"{field} must be supplied text or null when unknown")

    @property
    def width(self):
        return exact_difference(self.buy_put_strike, self.sell_put_strike)

    @classmethod
    def from_dict(cls, row):
        if not isinstance(row, dict) or set(row) - cls.__dataclass_fields__.keys():
            raise ValueError("Unsupported put-spread fields; other payoff types need a separate contract")
        if not {"structure_id", "period_id", "buy_put_strike", "sell_put_strike"} <= row.keys():
            raise ValueError("Structure ID, period ID and both requested strikes are required")
        return cls(**row)

    def to_dict(self):
        return {field: decimal_text(getattr(self, field)) if field in ("buy_put_strike", "sell_put_strike")
                else getattr(self, field) for field in self.__dataclass_fields__}

    def economic_terms(self, period):
        if self.period_id != period.period_id:
            raise ValueError("Structure refers to a different delivery period")
        terms = self.to_dict()
        for field in ("structure_id", "period_id"):
            terms.pop(field)
        terms.update(delivery_months=list(period.delivery_months),
                     monthly_quantities_bbl=period.to_dict()["monthly_quantities_bbl"])
        return terms

    def economic_key(self, period):
        return fingerprint(self.economic_terms(period), "rfq-economic-structure-v2")

    @property
    def strike_label(self):
        return f"{decimal_text(self.buy_put_strike)}/{decimal_text(self.sell_put_strike)}"


@dataclass(frozen=True)
class OutrightPutStructure(PutSpreadStructure):
    """A bought Brent APO put; no sold strike, sold premium or spread width."""
    sell_put_strike: None = None
    product: str = OUTRIGHT_PUT

    def __post_init__(self):
        identifier(self.structure_id, "structure_id")
        identifier(self.period_id, "period_id")
        object.__setattr__(self, 'buy_put_strike', decimal_value(self.buy_put_strike, 'buy_put_strike', positive=True))
        if self.sell_put_strike is not None:
            raise ValueError('Outright buy puts cannot have a sold strike')
        if self.product != OUTRIGHT_PUT or self.quote_unit != QUOTE_UNIT or self.strike_mode != 'EXPLICIT_STRIKES':
            raise ValueError('Outright contract requires a Brent APO buy put in USD/bbl')
        for field in ('quote_basis', 'settlement_convention'):
            value = getattr(self, field)
            if value is not None and (not isinstance(value, str) or not value.strip() or len(value) > 256):
                raise ValueError(f'{field} must be supplied text or null when unknown')

    @property
    def width(self):
        return None

    @property
    def strike_label(self):
        return f'{decimal_text(self.buy_put_strike)} Put'

    @classmethod
    def from_dict(cls, row):
        if not isinstance(row, dict) or set(row) - cls.__dataclass_fields__.keys():
            raise ValueError('Unsupported outright-put fields')
        if not {'structure_id', 'period_id', 'buy_put_strike'} <= row.keys():
            raise ValueError('Outright put requires structure ID, period ID and bought strike')
        return cls(**row)


def requested_structure(row):
    """Explicit product dispatch; missing product retains the existing spread contract."""
    return (OutrightPutStructure if isinstance(row, dict) and row.get('product') == OUTRIGHT_PUT
            else PutSpreadStructure).from_dict(row)


def structure_quote_values(row, structure, *, derive=False):
    """Normalise product-specific values without ever deriving a fake sold leg."""
    if structure.product != OUTRIGHT_PUT:
        data = QuoteValues.derive_missing(row, derive_net=False) if derive else row
        return QuoteValues.from_dict(data)
    values = QuoteValues.from_dict(row)
    if values.sell_leg_premium is not None or values.lower_volume_pct is not None:
        raise ValueError('Outright buy puts cannot have sold-leg values or lower-leg volume')
    if values.net_premium is not None and values.buy_leg_premium is not None and values.net_premium != values.buy_leg_premium:
        raise ValueError('Outright premium and buy premium disagree; review the source')
    data = values.to_dict()
    if values.net_premium is None:
        data['net_premium'] = decimal_text(values.buy_leg_premium)
    return QuoteValues.from_dict(data)


def calculate_leg_barrels(
    monthly_quantity_bbl: Decimal | int | str | None,
    volume_pct: Decimal | int | str | None,
) -> Decimal | None:
    """Calculate leg barrels: (Monthly Quantity * Leg Volume %).

    volume_pct is expressed as percentage (e.g. 50 or 50.0 for 50%).
    Result = monthly_quantity_bbl * (volume_pct / 100).
    """
    if monthly_quantity_bbl is None or volume_pct is None:
        return None
    try:
        qty = Decimal(str(monthly_quantity_bbl))
        pct = Decimal(str(volume_pct).rstrip("%"))
        with localcontext() as ctx:
            ctx.prec = 50
            return (qty * pct) / Decimal(100)
    except Exception:
        return None


@dataclass(frozen=True)
class QuoteValues:
    """Supplied financial values only. Calculated net never replaces quoted net."""
    net_premium: Decimal | None = None
    buy_leg_premium: Decimal | None = None
    sell_leg_premium: Decimal | None = None
    swap_ref: Decimal | None = None
    upper_volume_pct: Decimal | None = None
    lower_volume_pct: Decimal | None = None

    def __init__(
        self,
        net_premium: Decimal | str | None = None,
        buy_leg_premium: Decimal | str | None = None,
        sell_leg_premium: Decimal | str | None = None,
        swap_ref: Decimal | str | None = None,
        upper_volume_pct: Decimal | str | None = None,
        lower_volume_pct: Decimal | str | None = None,
        *,
        upper_volume_allocation_pct: Decimal | str | None = None,
        lower_volume_allocation_pct: Decimal | str | None = None,
        upper_put_volume_pct: Decimal | str | None = None,
        lower_put_volume_pct: Decimal | str | None = None,
        auto_derive: bool = False,
        derive_net: bool = True,
    ):
        upper_vol = upper_volume_pct if upper_volume_pct is not None else (
            upper_volume_allocation_pct if upper_volume_allocation_pct is not None else upper_put_volume_pct
        )
        lower_vol = lower_volume_pct if lower_volume_pct is not None else (
            lower_volume_allocation_pct if lower_volume_allocation_pct is not None else lower_put_volume_pct
        )

        if auto_derive:
            derived = self.derive_missing(
                dict(net_premium=net_premium, buy_leg_premium=buy_leg_premium, sell_leg_premium=sell_leg_premium),
                derive_net=derive_net,
            )
            net_premium = derived["net_premium"]
            buy_leg_premium = derived["buy_leg_premium"]
            sell_leg_premium = derived["sell_leg_premium"]

        for field, raw_val in (
            ("net_premium", net_premium),
            ("buy_leg_premium", buy_leg_premium),
            ("sell_leg_premium", sell_leg_premium),
            ("swap_ref", swap_ref),
            ("upper_volume_pct", upper_vol),
            ("lower_volume_pct", lower_vol),
        ):
            val = raw_val
            if isinstance(val, str):
                val = val.strip().rstrip('%')
                if not val:
                    val = None
            number = decimal_value(val, field, optional=True)
            if field != "swap_ref" and number is not None and number < 0:
                raise ValueError(f"{field} cannot be negative for this bought put-spread quote")
            object.__setattr__(self, field, number)

    @property
    def upper_volume_allocation_pct(self):
        return self.upper_volume_pct

    @property
    def lower_volume_allocation_pct(self):
        return self.lower_volume_pct

    @property
    def calculated_net(self):
        if self.buy_leg_premium is None or self.sell_leg_premium is None:
            return None
        return exact_difference(self.buy_leg_premium, self.sell_leg_premium)

    @property
    def effective_net(self):
        """Review/display value; its availability alone does not imply eligibility."""
        return self.net_premium if self.net_premium is not None else self.calculated_net

    def upper_leg_barrels(self, monthly_quantity_bbl: Decimal | int | str | None) -> Decimal | None:
        return calculate_leg_barrels(monthly_quantity_bbl, self.upper_volume_pct)

    def lower_leg_barrels(self, monthly_quantity_bbl: Decimal | int | str | None) -> Decimal | None:
        return calculate_leg_barrels(monthly_quantity_bbl, self.lower_volume_pct)

    def price_summary(self, monthly_quantity_bbl=None):
        res = dict(
            calculated_net=decimal_text(self.calculated_net),
            effective_net=decimal_text(self.effective_net),
            net_basis=('supplied' if self.net_premium is not None else
                       'derived_from_legs' if self.calculated_net is not None else 'unavailable'),
            arithmetic_status=self.arithmetic_status,
        )
        upper_bbl = self.upper_leg_barrels(monthly_quantity_bbl) if monthly_quantity_bbl else None
        lower_bbl = self.lower_leg_barrels(monthly_quantity_bbl) if monthly_quantity_bbl else None
        if upper_bbl is not None:
            res['upper_leg_barrels'] = decimal_text(upper_bbl)
        if lower_bbl is not None:
            res['lower_leg_barrels'] = decimal_text(lower_bbl)
        return res

    @property
    def arithmetic_status(self):
        if self.calculated_net is None:
            return "not_checkable"
        if self.calculated_net < 0:
            return "invalid_leg_order_or_values"
        if self.net_premium is None:
            return "derived_only"
        return "consistent" if self.net_premium == self.calculated_net else "mismatch"

    @classmethod
    def derive_missing(cls, data: dict, *, derive_net: bool = True) -> dict:
        """Derive a missing value; never replace a net premium supplied by the CP.

        Callers preserving the distinction between a supplied and calculated net
        may opt out of filling net_premium and use effective_net instead.
        """
        if not isinstance(data, dict):
            return data
        res = dict(data)
        net_d = decimal_value(res.get("net_premium"), "net_premium", optional=True)
        buy_d = decimal_value(res.get("buy_leg_premium"), "buy_leg_premium", optional=True)
        sell_d = decimal_value(res.get("sell_leg_premium"), "sell_leg_premium", optional=True)

        if net_d is not None and buy_d is not None and sell_d is None:
            if buy_d >= net_d:
                res["sell_leg_premium"] = decimal_text(exact_difference(buy_d, net_d))
        elif net_d is not None and sell_d is not None and buy_d is None:
            res["buy_leg_premium"] = decimal_text(exact_sum(net_d, sell_d))
        elif derive_net and buy_d is not None and sell_d is not None and net_d is None:
            if buy_d >= sell_d:
                res["net_premium"] = decimal_text(exact_difference(buy_d, sell_d))
        return res

    @classmethod
    def from_dict(cls, row, *, auto_derive: bool = False, derive_net: bool = True):
        if not isinstance(row, dict):
            return cls()
        data = {field: row.get(field) for field in cls.__dataclass_fields__}
        if data.get("upper_volume_pct") is None:
            data["upper_volume_pct"] = (
                row.get("upper_volume_pct") or
                row.get("upper_volume_allocation_pct") or
                row.get("upper_put_volume_pct")
            )
        if data.get("lower_volume_pct") is None:
            data["lower_volume_pct"] = (
                row.get("lower_volume_pct") or
                row.get("lower_volume_allocation_pct") or
                row.get("lower_put_volume_pct")
            )
        if auto_derive:
            data = cls.derive_missing(data, derive_net=derive_net)
        return cls(**data)

    def to_dict(self):
        return {field: decimal_text(getattr(self, field)) for field in self.__dataclass_fields__}


def validate_request(period_rows, structure_rows):
    if not isinstance(period_rows, list) or not isinstance(structure_rows, list) or not period_rows or not structure_rows:
        raise ValueError("At least one explicit delivery period and requested structure are required")
    periods = [DeliveryPeriod.from_dict(row) for row in period_rows]
    structures = [requested_structure(row) for row in structure_rows]
    by_id = {p.period_id: p for p in periods}
    if len(by_id) != len(periods) or len({s.structure_id for s in structures}) != len(structures):
        raise ValueError("Duplicate period or structure ID")
    terms_seen = set()
    for structure in structures:
        if structure.period_id not in by_id:
            raise ValueError("Structure references an unknown delivery period")
        key = structure.economic_key(by_id[structure.period_id])
        if key in terms_seen:
            raise ValueError("Duplicate economic structure, even if its label or ID differs")
        terms_seen.add(key)
    return periods, structures
