"""Bloomberg benchmark use case, independent from HTTP and persistence.

The use case owns request validation, source selection, bounded SDK access,
timestamp normalization, and revision-bound preview creation.  An HTTP
controller supplies a provider and a preview store through the domain ports;
the optional Bloomberg SDK never crosses this boundary.
"""
from __future__ import annotations

import copy
import re
from threading import Semaphore
from typing import Any, Callable, Mapping, Sequence

from rfq_platform.domain.ports import BenchmarkProvider, PreviewStore
from rfq_platform.domain.time import CLOCK, normalize_valuation_timestamp


class BenchmarkRequestError(ValueError):
    """Input error that the presentation layer can map to an HTTP response."""

    def __init__(self, message: str, *, status: int = 400, code: str = "INVALID_REQUEST"):
        super().__init__(message)
        self.status = status
        self.code = code


class BenchmarkWorkflow:
    """Execute fetch -> normalize -> preview without mutating an RFQ."""

    def __init__(
        self,
        provider_factory: Callable[[], BenchmarkProvider],
        preview_store: PreviewStore,
        request_slot: Semaphore,
        *,
        source_timezone: str = "Asia/Kuala_Lumpur",
    ):
        self._provider_factory = provider_factory
        self._preview_store = preview_store
        self._request_slot = request_slot
        self._source_timezone = source_timezone

    def check_connection(self) -> dict[str, Any]:
        """Return connection diagnostics while enforcing one SDK call at a time."""
        if not self._request_slot.acquire(blocking=False):
            return {
                "available": True,
                "connected": False,
                "busy": True,
                "reason": "A Bloomberg request is already running. Retry shortly.",
            }
        try:
            return self._provider_factory().check_connection()
        finally:
            self._request_slot.release()

    def fetch(
        self,
        *,
        mode: str,
        raw_input: str,
        bop_map: Mapping[str, str],
        active_tenors: Sequence[str],
        active_bands: Sequence[str],
        expected_keys: Sequence[str],
        rfq_date: str | None = None,
    ) -> dict[str, Any]:
        """Fetch or parse readings and return a detached, unsaved result."""
        if mode not in ("api", "paste"):
            raise BenchmarkRequestError("Select mode 'api' or 'paste'.")
        if not isinstance(bop_map, dict) or any(
            not isinstance(key, str) or not isinstance(value, str)
            for key, value in bop_map.items()
        ):
            raise BenchmarkRequestError("bop_map must map structure keys to security identifiers.")
        expected = set(expected_keys)
        if set(bop_map) - expected:
            raise BenchmarkRequestError(
                "BOP map includes structures outside the selected RFQ.", status=422
            )
        raw_input = str(raw_input or "").strip()
        provider = self._provider_factory()
        if mode == "paste":
            if not raw_input:
                raise BenchmarkRequestError("Paste BOP IDs or an OVML table first.")
            result = provider.parse_raw_bop_input(
                raw_input,
                active_tenors=active_tenors,
                active_bands=active_bands,
                expected_keys=expected_keys,
            )
        else:
            if not bop_map or not any(value.strip() for value in bop_map.values()):
                raise BenchmarkRequestError(
                    "Enter BOP securities in the table, or parse and apply pasted IDs first."
                )
            if not self._request_slot.acquire(blocking=False):
                return {
                    "success": False,
                    "code": "BBG_BUSY",
                    "error": "A Bloomberg request is already running. Retry shortly.",
                    "benchmarks": {},
                    "source": "BLPAPI",
                }
            try:
                try:
                    result = provider.extract_from_api(
                        bop_map,
                        active_tenors=active_tenors,
                        active_bands=active_bands,
                        expected_keys=expected_keys,
                    )
                except Exception as exc:  # SDK/native errors become visible diagnostics.
                    result = {
                        "success": False,
                        "complete": False,
                        "benchmarks": {},
                        "source": "BLPAPI",
                        "error": f"Bloomberg retrieval failed: {exc}",
                        "errors": [str(exc)],
                        "warnings": [],
                    }
            finally:
                self._request_slot.release()
        return self._normalize_result(result, rfq_date=rfq_date)

    def bind_preview(self, result: Mapping[str, Any], context: Mapping[str, Any]) -> dict[str, Any]:
        """Attach a short-lived revision-bound preview after the controller rechecks context."""
        output = copy.deepcopy(dict(result))
        benchmarks = output.get("benchmarks") or {}
        if benchmarks:
            output["preview_id"] = self._preview_store.put({
                "context": copy.deepcopy(dict(context)),
                "benchmarks": copy.deepcopy(benchmarks),
                "source": output.get("source"),
                "complete": output.get("complete", False),
                "structure_schema_version": output.get("structure_schema_version"),
            })
            output["preview_expires_in_seconds"] = self._preview_store.ttl_seconds
        output.update(dict(context))
        output["revision_tokens"] = dict(context)
        return output

    def _normalize_result(
        self, result: Mapping[str, Any] | None, *, rfq_date: str | None = None
    ) -> dict[str, Any]:
        output = copy.deepcopy(dict(result or {}))
        benchmarks = output.get("benchmarks")
        if not isinstance(benchmarks, dict):
            output["benchmarks"] = {}
            return output
        for row in benchmarks.values():
            if not isinstance(row, dict):
                continue
            if row.get("source") == "TABLE_PASTE":
                stamp = row.get("timestamp", "")
                try:
                    clock_only = isinstance(stamp, str) and re.fullmatch(CLOCK, stamp)
                    row["valuation_at"] = normalize_valuation_timestamp(
                        stamp,
                        self._source_timezone,
                        rfq_date if clock_only else None,
                    )
                    row.setdefault("provenance", {}).update(
                        valuation_timezone=self._source_timezone,
                        normalized_valuation_at=row["valuation_at"],
                        valuation_date_context=(
                            "Selected RFQ date for clock-only manual paste"
                            if clock_only else "Source timestamp supplied by the benchmark source"
                        ),
                    )
                except ValueError as exc:
                    row.setdefault("validation_errors", []).append(str(exc))
                    row["validation_status"] = "incomplete"
                    output["complete"] = False
            if rfq_date and row.get("valuation_at") and row["valuation_at"][:10] != rfq_date:
                row.setdefault("validation_errors", []).append(
                    f"Valuation date in MYT does not match the selected RFQ date ({rfq_date})."
                )
                row["validation_status"] = "incomplete"
                output["complete"] = False
        return output
