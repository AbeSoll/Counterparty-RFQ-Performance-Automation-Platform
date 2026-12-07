"""Hardened XML parsing for workbook (OOXML) parts.

Workbooks may come from outside the desk, so DOCTYPE and entity declarations
(XXE / billion-laughs vectors) are refused. Spreadsheet XML never needs them.
Returns standard-library Elements, so callers that serialise them are unaffected.
"""
from __future__ import annotations

import xml.etree.ElementTree as ET

try:  # preferred when installed
    from defusedxml import ElementTree as _defused
except ImportError:  # pragma: no cover - exercised where defusedxml is absent
    _defused = None

_FORBIDDEN = (b"<!doctype", b"<!entity")


class UnsafeXmlError(ValueError):
    """Raised when an XML part declares a DOCTYPE or entity."""


def fromstring(data):
    raw = data.encode("utf-8") if isinstance(data, str) else bytes(data)
    head = raw.lower()
    if any(token in head for token in _FORBIDDEN):
        raise UnsafeXmlError("XML part contains a DOCTYPE or entity declaration and was rejected.")
    if _defused is not None:
        return _defused.fromstring(raw)
    return ET.fromstring(raw)  # noqa: S314  (DOCTYPE/ENTITY rejected above)
