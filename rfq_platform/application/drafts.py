"""Bounded, expiring application drafts used by review workflows."""
from __future__ import annotations

import copy
import secrets
import time
from threading import RLock
from typing import Any, Callable


class ParseDraftStore:
    """Thread-safe bounded storage for short-lived parse/benchmark hand-offs."""

    def __init__(self, ttl_seconds: int = 900, *, max_entries: int = 256, clock: Callable[[], float] | None = None):
        self.ttl_seconds = max(1, int(ttl_seconds))
        self.max_entries = max(1, int(max_entries))
        self._clock = clock or time.monotonic
        self._drafts: dict[str, dict[str, Any]] = {}
        self._lock = RLock()

    def _prune_locked(self, now: float) -> None:
        expired = [
            key for key, draft in self._drafts.items()
            if float(draft["expires_at_monotonic"]) <= now
        ]
        for key in expired:
            self._drafts.pop(key, None)
        if len(self._drafts) > self.max_entries:
            oldest = sorted(
                self._drafts,
                key=lambda key: float(self._drafts[key]["created_at_monotonic"]),
            )
            for key in oldest[: len(self._drafts) - self.max_entries]:
                self._drafts.pop(key, None)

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

