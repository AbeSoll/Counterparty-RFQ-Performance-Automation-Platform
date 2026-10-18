"""Shared eligibility for reviewed counterparty prices, independent of labels."""


def performance_quote_eligible(row):
    """Legacy prices remain readable; Order prices require explicit confirmation."""
    if (not isinstance(row, dict) or row.get('review_status') not in (None, 'approved')
            or row.get('terms_confirmed', True) is not True or row.get('is_synthetic')):
        return False
    if row.get('pricing_basis') in ('unverified_order_basis', 'front_office_target', 'executed_trade'):
        return False
    if str(row.get('quote_type') or '').strip().lower() == 'order':
        return row.get('review_status') == 'approved' and row.get('terms_confirmed') is True
    return True
