"""Clean-architecture boundary for the RFQ platform.

The package is intentionally small at first.  ``domain`` contains business
policy and value normalization, ``application`` contains use cases, and
adapters remain in the existing top-level modules until each workflow is
migrated.  The old module names are compatibility facades for callers that
still import them directly.
"""

__all__ = ["domain", "application"]
