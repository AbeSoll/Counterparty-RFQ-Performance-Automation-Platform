"""Inbound and outbound ports for the application layer.

Protocols keep the use cases independent from SQLite, HTTP, Excel, and the
optional Bloomberg native SDK.  Existing adapters satisfy these protocols by
duck typing; no inheritance or framework registration is required.
"""
from __future__ import annotations

from typing import Any, Callable, Mapping, Protocol, Sequence


class BenchmarkProvider(Protocol):
    def check_connection(self) -> dict[str, Any]: ...

    def extract_from_api(
        self, bop_map: Mapping[str, str], *, active_tenors: Sequence[str],
        active_bands: Sequence[str], expected_keys: Sequence[str]
    ) -> dict[str, Any]: ...

    def parse_raw_bop_input(
        self, raw_input: str, *, active_tenors: Sequence[str],
        active_bands: Sequence[str], expected_keys: Sequence[str]
    ) -> dict[str, Any]: ...


class PreviewStore(Protocol):
    ttl_seconds: int

    def put(self, draft: dict[str, Any]) -> str: ...
    def get(self, key: str) -> dict[str, Any] | None: ...
    def discard(self, key: str) -> None: ...


class SessionRepository(Protocol):
    def load_session(self, session_id: str) -> dict[str, Any] | None: ...
    def save_session(self, session: Mapping[str, Any], approved_cps: Mapping[str, Any], **kwargs: Any) -> Any: ...


class WorkbookGateway(Protocol):
    def import_workbook(self, source: Any) -> Any: ...
    def export_workbook(self, session: Mapping[str, Any]) -> Any: ...


Clock = Callable[[], float]
