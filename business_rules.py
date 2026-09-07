"""Backward-compatible import facade for canonical domain policy.

New code should import :mod:`rfq_platform.domain.rules`.  This module remains
so existing scripts and saved integrations continue to work while the
application is migrated incrementally.
"""

from rfq_platform.domain.rules import *  # noqa: F401,F403
