"""Bounded, expiring application drafts used by review workflows."""
from __future__ import annotations

import copy
import logging
import secrets
import time
from threading import RLock
from typing import Any, Callable

logger = logging.getLogger(__name__)


class ParseDraftStore:
    """Thread-safe bounded storage for short-lived parse/benchmark hand-offs."""

    def __init__(self, ttl_seconds: int = 900, *, max_entries: int = 256, clock: Callable[[], float] | None = None):
        self.ttl_seconds = max(1, int(ttl_seconds))
        self.max_entries = max(1, int(max_entries))
        self._clock = clock or time.monotonic
        self._drafts: dict[str, dict[str, Any]] = {}
        self._lock = RLock()
        self._expired_count = 0
        self._evicted_count = 0

    def _prune_locked(self, now: float) -> None:
        expired = [
            key for key, draft in self._drafts.items()
            if float(draft["expires_at_monotonic"]) <= now
        ]
        for key in expired:
            draft = self._drafts.pop(key, None)
            self._expired_count += 1
            if draft is not None:
                age = now - float(draft.get("created_at_monotonic", now))
                logger.debug("Pruned expired draft parse_id=%s (age=%.1fs)", key, age)

        if len(self._drafts) > self.max_entries:
            oldest = sorted(
                self._drafts,
                key=lambda key: float(self._drafts[key]["created_at_monotonic"]),
            )
            for key in oldest[: len(self._drafts) - self.max_entries]:
                self._drafts.pop(key, None)
                self._evicted_count += 1
                logger.info("Evicted LRU draft parse_id=%s exceeding capacity max_entries=%d", key, self.max_entries)

    def stats(self) -> dict[str, int]:
        """Return operational metrics for store observability."""
        with self._lock:
            return {
                "active_entries": len(self._drafts),
                "max_entries": self.max_entries,
                "ttl_seconds": self.ttl_seconds,
                "total_expired": self._expired_count,
                "total_evicted": self._evicted_count,
            }

    def put(self, draft: dict[str, Any]) -> str:
        now = float(self._clock())
        key = secrets.token_urlsafe(24)
        stored = copy.deepcopy(draft)
        stored["parse_id"] = key
        stored["created_at_monotonic"] = now
        stored["expires_at_monotonic"] = now + self.ttl_seconds
        with self._lock:
            self._prune_locked(now)
            self._drafts[key] = stored
            self._prune_locked(now)
        return key

    def get(self, key: str) -> dict[str, Any] | None:
        now = float(self._clock())
        with self._lock:
            self._prune_locked(now)
            draft = self._drafts.get(str(key or ""))
            return copy.deepcopy(draft) if draft is not None else None

    def discard(self, key: str) -> None:
        with self._lock:
            self._drafts.pop(str(key or ""), None)

    def clear(self) -> None:
        with self._lock:
            self._drafts.clear()

