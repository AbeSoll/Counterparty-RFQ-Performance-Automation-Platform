"""Small serializable contracts shared by extraction, storage and HTTP adapters."""
from dataclasses import dataclass
import os

CONTRACT_VERSION = "rfq-import-v1"
ADAPTER_VERSION = "gcem-known-layout-v2-atm-time"


@dataclass(frozen=True)
class Limits:
    upload_bytes: int = 25 * 1024 * 1024
    expanded_bytes: int = 250 * 1024 * 1024
    members: int = 10_000
    worksheets: int = 200
    cells: int = 1_000_000

    @classmethod
    def from_environment(cls):
        defaults = cls()
        values = {}
        for field in ("upload_bytes", "expanded_bytes", "members", "worksheets", "cells"):
            raw = os.environ.get("RFQ_IMPORT_MAX_" + field.upper(), str(getattr(defaults, field)))
            try:
                value = int(raw)
                if value <= 0: raise ValueError()
            except ValueError as exc:
                raise ImportFailure("INVALID_LIMIT_CONFIG", "Workbook import limits must be positive integers.", 500) from exc
            values[field] = value
        return cls(**values)


class ImportFailure(ValueError):
    def __init__(self, code, message, status=422):
        super().__init__(message)
        self.code, self.message, self.status = code, message, status


def finding(code, message, *, severity="blocked", sheet=None, cell=None,
            field=None, raw=None, normalized=None):
    return {"code": code, "message": message, "severity": severity,
            "sheet": sheet, "range": cell, "field": field,
            "raw_value": raw, "normalized_value": normalized,
            "requires_acknowledgement": severity == "review"}
