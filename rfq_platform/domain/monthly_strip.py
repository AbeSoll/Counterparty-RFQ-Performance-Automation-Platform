"""Independently settled monthly strips, with no implicit decimal rounding."""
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
        raise ValueError(f'{label}: weighted mean is recurring ({ratio.numerator}/{ratio.denominator}); '
                         'automatic backend rounding is disabled. Use reviewed manual entry.')
    places = max(twos, fives)
    coefficient = abs(ratio.numerator) * 2 ** (places - twos) * 5 ** (places - fives)
    # Tuple construction avoids the ambient Decimal context, including scaleb.
    while coefficient and coefficient % 10 == 0:
        coefficient //= 10
        places -= 1
    return Decimal((int(ratio < 0), tuple(map(int, str(coefficient))), -places))


def aggregate_monthly_strip(period, rows):
    """All months once; same requested quantity weights for both legs and swap.

    This prices a strip of monthly options, NOT one option on a period average.
    Quantities and individual source prices remain exact; recurring/oversized
    means cannot enter the existing finite-decimal benchmark contract.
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
    averages = {field: decimal_value(_finite_decimal(value / total, field), field)
                for field, value in totals.items()}
    evidence = dict(
        method='quantity_weighted_monthly_strip',
        formula='sum(quantity_bbl * monthly_value) / sum(quantity_bbl)',
        rounding='none', total_quantity_bbl=decimal_text(_finite_decimal(total, 'total quantity')),
        weighted_totals_usd={f: decimal_text(_finite_decimal(v, f)) for f, v in totals.items()},
        exact_ratios={f: dict(numerator=str((v / total).numerator), denominator=str((v / total).denominator))
                      for f, v in totals.items()},
    )
    return QuoteValues(**averages), evidence
