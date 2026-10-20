"""Exact monthly-strip arithmetic with an explicit finite-decimal projection."""
from decimal import Decimal
from fractions import Fraction

from rfq_platform.domain.structures import (
    DeliveryPeriod, QuoteValues, decimal_text, decimal_value,
)

MONTHLY_STRIP = 'MONTHLY_STRIP'
MONTHLY_SETTLEMENT = 'INDEPENDENT_MONTHLY'


def _finite_decimal(ratio, label):
    """Represent a rational exactly, or refuse to invent a rounding policy."""
    denominator, twos, fives = ratio.denominator, 0, 0
    while denominator % 2 == 0:
        denominator //= 2
        twos += 1
    while denominator % 5 == 0:
        denominator //= 5
        fives += 1
    if denominator != 1:
        raise ValueError(f'{label}: recurring mean requires the explicit decimal projection policy.')
    places = max(twos, fives)
    coefficient = abs(ratio.numerator) * 2 ** (places - twos) * 5 ** (places - fives)
    # Tuple construction avoids the ambient Decimal context, including scaleb.
    while coefficient and coefficient % 10 == 0:
        coefficient //= 10
        places -= 1
    return Decimal((int(ratio < 0), tuple(map(int, str(coefficient))), -places))


def _project_average(ratio, label):
    """Preserve finite values when possible; project only the final exact ratio.

    User-approved compatibility policy: up to 28 significant digits and the
    existing 28-decimal-place storage bound. Never round monthly inputs or
    weighted totals, or silently turn a nonzero value into a stored zero.
    """
    try:
        exact = _finite_decimal(ratio, label)
        return decimal_value(exact, label), False
    except ValueError:
        pass
    numerator, denominator = abs(ratio.numerator), ratio.denominator
    adjusted = len(str(numerator)) - len(str(denominator))
    if (numerator < denominator * 10**adjusted if adjusted >= 0
            else numerator * 10**(-adjusted) < denominator):
        adjusted -= 1
    places = min(28, 27 - adjusted)
    scaled = abs(ratio) * Fraction(10)**places
    coefficient, remainder = divmod(scaled.numerator, scaled.denominator)
    if remainder * 2 > scaled.denominator or (remainder * 2 == scaled.denominator and coefficient % 2):
        coefficient += 1
    # One rounding from the exact ratio. A Decimal division followed by a scale
    # quantize could double-round a value immediately next to a half-way point.
    projected = Decimal((int(ratio < 0), tuple(map(int, str(coefficient))), -places))
    projected = decimal_value(decimal_text(projected), label)
    if projected == 0 and ratio != 0:
        raise ValueError(f'{label}: nonzero monthly mean is below the supported decimal storage precision.')
    return projected, Fraction(projected) != ratio


def aggregate_monthly_strip(period, rows):
    """All months once; same requested quantity weights for both legs and swap.

    This prices a strip of monthly options, NOT one option on a period average.
    Quantities, source prices and weighted arithmetic remain exact. Only final
    means that cannot fit the existing decimal contract use the approved
    projection; the exact fractions remain in immutable source evidence.
    """
    if not isinstance(period, DeliveryPeriod):
        period = DeliveryPeriod.from_dict(period)
    if not period.monthly_quantities_bbl:
        raise ValueError('Monthly strip requires an explicit quantity for every requested month.')
    if (not isinstance(rows, list) or any(not isinstance(r, dict) for r in rows)
            or [r.get('month') for r in rows] != list(period.delivery_months)):
        raise ValueError('Monthly strip must contain every requested month exactly once, in order.')
    quantities = [Fraction(q) for q in period.monthly_quantities_bbl]
    total = sum(quantities, Fraction(0))
    totals = {field: Fraction(0) for field in ('buy_leg_premium', 'sell_leg_premium', 'swap_ref')}
    for quantity, row in zip(quantities, rows):
        values = QuoteValues.from_dict(row)
        if any(getattr(values, f) is None for f in totals) or values.swap_ref <= 0:
            raise ValueError('Every monthly strip row needs both leg premiums and a positive swap reference.')
        if values.calculated_net < 0:
            raise ValueError('Monthly bought premium cannot be below the sold premium.')
        for field in totals:
            totals[field] += quantity * Fraction(getattr(values, field))
    totals['net_premium'] = totals['buy_leg_premium'] - totals['sell_leg_premium']
    averages, projected_fields = {}, []
    for field, value in totals.items():
        averages[field], projected = _project_average(value / total, field)
        if projected:
            projected_fields.append(field)
    evidence = dict(
        method='quantity_weighted_monthly_strip',
        formula='sum(quantity_bbl * monthly_value) / sum(quantity_bbl)',
        rounding='final_decimal_projection' if projected_fields else 'none',
        total_quantity_bbl=decimal_text(_finite_decimal(total, 'total quantity')),
        weighted_totals_usd={f: decimal_text(_finite_decimal(v, f)) for f, v in totals.items()},
        exact_ratios={f: dict(numerator=str((v / total).numerator), denominator=str((v / total).denominator))
                      for f, v in totals.items()},
    )
    if projected_fields:
        evidence['decimal_projection'] = dict(significant_digits=28, max_decimal_places=28,
            rounding='ROUND_HALF_EVEN', fields=projected_fields,
            policy='final_mean_only; original_months_and_exact_ratios_retained')
    return QuoteValues(**averages), evidence
