"""Counterparty identities and classifications frozen with each RFQ."""
from .rules import CANONICAL_CPS, CP_CLASSIFICATION, canonical_cp_name


def session_directory(session):
    profiles = session.get('counterparty_snapshot')
    if profiles is not None:
        return profiles
    # Legacy sessions predate category history. Never resolve them against today's list.
    return {cp: {'code': cp, 'name': cp, 'classification': CP_CLASSIFICATION[cp],
                 'active': True, 'provenance': 'legacy_baseline'} for cp in CANONICAL_CPS}


def session_cps(session, responses=None):
    return sorted(set(session_directory(session)) | set(responses or {}))


def session_category(session, cp):
    return session_directory(session).get(canonical_cp_name(cp), {}).get('classification', 'Unclassified')


def combined_category(values):
    categories = set(values)
    return next(iter(categories)) if len(categories) == 1 else 'Mixed' if categories else 'Unclassified'
