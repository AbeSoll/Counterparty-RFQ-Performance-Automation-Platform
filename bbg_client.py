"""Bounded Bloomberg Desktop API requests; no trading or Terminal GUI actions."""
from __future__ import annotations

import copy
import json
import logging
import math
import os
import re
import time
from datetime import date, datetime, time as datetime_time, timezone
from pathlib import Path
from typing import Any
from runtime_paths import runtime_default

try:
    import blpapi
except (ImportError, OSError):
    blpapi = None

logger = logging.getLogger(__name__)
DEFAULT_CONFIG = {
    "host": "127.0.0.1", "port": 8194,
    "connect_timeout_ms": 3000, "service_timeout_ms": 5000,
    "request_timeout_ms": 10000, "total_timeout_ms": 20000,
    "security_suffix": "Comdty",
    "field_map": {
        "premium": "FXOPT_PREMIUM", "atm_strike": "FXOPT_STRIKE",
        "lower_strike": "", "swap_ref": "FXOPT_FORWARD",
        "valuation_at": "FXOPT_VALUATION_TIME",
    },
    "overrides": {}, "premium_unit": "", "valuation_timezone": "",
    "verified": False, "verification_note": "",
}


def load_bloomberg_config(config: dict | None = None) -> tuple[dict, list[str]]:
    """Load local configuration without silently falling back from a broken file."""
    result = copy.deepcopy(DEFAULT_CONFIG)
    errors: list[str] = []
    source = "built-in diagnostic defaults"
    supplied = config
    if supplied is None:
        configured_path = os.environ.get("RFQ_BLOOMBERG_CONFIG")
        path = Path(configured_path) if configured_path else runtime_default('config/bloomberg.json', Path(__file__).parent / "config" / "bloomberg.json")
        if path.exists() or configured_path:
            source = str(path)
            try:
                supplied = json.loads(path.read_text(encoding="utf-8-sig"))
            except (OSError, ValueError) as exc:
                errors.append(f"Cannot read Bloomberg configuration: {exc}")
    else:
        source = "provided configuration"
    if supplied is not None:
        if not isinstance(supplied, dict):
            errors.append("Bloomberg configuration must be a JSON object.")
        else:
            unknown = set(supplied) - set(DEFAULT_CONFIG)
            if unknown:
                errors.append(f"Unknown Bloomberg configuration options: {', '.join(sorted(unknown))}.")
            for key in DEFAULT_CONFIG:
                if key in supplied:
                    result[key] = copy.deepcopy(supplied[key])
    if result["host"] not in ("127.0.0.1", "localhost", "::1"):
        errors.append("This connector supports the local Bloomberg Desktop API only (localhost).")
    for key, maximum in (("port", 65535), ("connect_timeout_ms", 120000),
                         ("service_timeout_ms", 120000), ("request_timeout_ms", 120000),
                         ("total_timeout_ms", 120000)):
        value = result[key]
        if isinstance(value, bool) or not isinstance(value, int) or not 1 <= value <= maximum:
            errors.append(f"{key} must be an integer between 1 and {maximum}.")
    fields = result["field_map"]
    if (not isinstance(fields, dict) or not set(DEFAULT_CONFIG["field_map"]).issubset(fields)
            or set(fields) - set(DEFAULT_CONFIG["field_map"]) - {"valuation_date"}):
        errors.append("field_map must contain premium, atm_strike, lower_strike, swap_ref and valuation_at; valuation_date is optional.")
    elif any(not isinstance(value, str) or (value and not re.fullmatch(r"[A-Za-z0-9_]+", value)) for value in fields.values()):
        errors.append("Each field_map value must be a Bloomberg field mnemonic or an empty string.")
    if not isinstance(result["overrides"], dict) or any(
        not isinstance(key, str) or not re.fullmatch(r"[A-Za-z0-9_]+", key)
        or not isinstance(value, (str, int, float)) or isinstance(value, bool)
        or (isinstance(value, float) and not math.isfinite(value))
        for key, value in (result["overrides"].items() if isinstance(result["overrides"], dict) else [])
    ):
        errors.append("overrides must map Bloomberg field mnemonics to finite numbers or strings.")
    for key in ("security_suffix", "premium_unit", "valuation_timezone", "verification_note"):
        if not isinstance(result[key], str):
            errors.append(f"{key} must be a string.")
    if isinstance(result["security_suffix"], str) and not re.fullmatch(r"[A-Za-z]*", result["security_suffix"]):
        errors.append("security_suffix must be a market-sector name, or empty when IDs are fully qualified.")
    if not isinstance(result["verified"], bool):
        errors.append("verified must be true or false.")
    result["config_source"] = source
    return result, errors


def json_value(value: Any) -> Any:
    """Retain source values in JSON without non-finite JSON numbers."""
    if isinstance(value, (datetime, date, datetime_time)):
        return value.isoformat()
    if isinstance(value, float) and not math.isfinite(value):
        return str(value)
    if isinstance(value, dict):
        return {str(key): json_value(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [json_value(item) for item in value]
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    return str(value)


def _error_text(value: Any) -> str:
    if isinstance(value, dict):
        return ": ".join(str(value[key]) for key in ("category", "subcategory", "message") if value.get(key)) or str(value)
    return str(value)


class BloombergClient:
    """One synchronous event queue per call with asynchronous bounded startup.

    SDK contracts: Session.startAsync/openServiceAsync/stopAsync and
    SessionOptions.setConnectTimeout/setServiceCheckTimeout/setServiceDownloadTimeout.
    https://bloomberg.github.io/blpapi-docs/python/3.24.6/_autosummary/blpapi.Session.html
    """
    def __init__(self, config: dict, sdk=None, clock=None):
        self.config = config
        self.sdk = blpapi if sdk is None else sdk
        self.clock = clock or time.monotonic

    @property
    def available(self) -> bool:
        return self.sdk is not None

    def _session(self):
        if not self.available:
            raise RuntimeError("blpapi is not installed or its native library cannot be loaded.")
        options = self.sdk.SessionOptions()
        options.setServerHost(self.config["host"])
        options.setServerPort(self.config["port"])
        options.setClientMode(self.sdk.SessionOptions.DAPI)
        options.setConnectTimeout(self.config["connect_timeout_ms"])
        options.setServiceCheckTimeout(self.config["service_timeout_ms"])
        options.setServiceDownloadTimeout(self.config["service_timeout_ms"])
        options.setNumStartAttempts(1)
        options.setAutoRestartOnDisconnection(False)
        return self.sdk.Session(options)

    def _next_event(self, session, deadline, stage):
        remaining = deadline - self.clock()
        if remaining <= 0:
            raise TimeoutError(f"Bloomberg {stage} timed out.")
        return session.nextEvent(max(1, min(1000, math.ceil(remaining * 1000))))

    @staticmethod
    def _payload(message):
        return message.asElement().toPy()

    def _wait_status(self, session, deadline, success, failures, correlation=None):
        while True:
            event = self._next_event(session, deadline, success)
            for message in event:
                kind = str(message.messageType())
                if kind in ("SessionStartupFailure", "SessionTerminated", "SessionConnectionDown"):
                    raise ConnectionError(f"{kind}: {_error_text(self._payload(message))}")
                if correlation is not None and correlation not in message.correlationIds():
                    continue
                if kind == success:
                    return
                if kind in failures:
                    raise ConnectionError(f"{kind}: {_error_text(self._payload(message))}")

    def _connect(self, session, deadline, service="//blp/refdata"):
        stage_deadline = min(deadline, self.clock() + self.config["connect_timeout_ms"] / 1000)
        if not session.startAsync():
            raise ConnectionError("Bloomberg session could not start. Ensure Terminal is logged in.")
        self._wait_status(session, stage_deadline, "SessionStarted", {"SessionStartupFailure"})
        stage_deadline = min(deadline, self.clock() + self.config["service_timeout_ms"] / 1000)
        service_id = self.sdk.CorrelationId(1)
        session.openServiceAsync(service, correlationId=service_id)
        self._wait_status(session, stage_deadline, "ServiceOpened", {"ServiceOpenFailure"}, service_id)

    @staticmethod
    def _close(session, warnings):
        if session is not None:
            try:
                # A blocking stop() must not turn an expired request into another wait.
                if not session.stopAsync():
                    warnings.append("Bloomberg did not confirm that session shutdown started.")
            except Exception as exc:
                logger.warning("Bloomberg session cleanup failed: %s", exc)
                warnings.append(f"Bloomberg session cleanup failed: {exc}")

    def check_connection(self):
        session = None
        result = {"available": self.available, "connected": False, "reason": "", "warnings": []}
        try:
            deadline = self.clock() + self.config["total_timeout_ms"] / 1000
            session = self._session()
            self._connect(session, deadline)
            result.update(connected=True, reason="Connected to Bloomberg Desktop API reference-data service; field entitlements are checked when fetching.")
        except Exception as exc:
            result["reason"] = str(exc)
        finally:
            self._close(session, result["warnings"])
        return result

    def reference_data(self, securities, fields, overrides=None, *, timeout_ms=None):
        result = {"securities": {}, "errors": [], "error_details": [], "warnings": [], "complete": False, "response_received": False,
                  "retrieved_at": "", "request_id": 2}
        session = None
        try:
            if not securities or not fields:
                raise ValueError("At least one security and one field are required.")
            deadline = self._deadline(timeout_ms)
            session = self._session()
            self._connect(session, deadline)
            request = session.getService("//blp/refdata").createRequest("ReferenceDataRequest")
            for security in securities:
                request.append("securities", security)
            for field in dict.fromkeys(fields):
                request.append("fields", field)
            for field, value in (overrides or {}).items():
                override = request.getElement("overrides").appendElement()
                override.setElement("fieldId", field)
                override.setElement("value", str(value))
            correlation = self.sdk.CorrelationId(2)
            session.sendRequest(request, correlationId=correlation)
            deadline = min(deadline, self.clock() + self.config["request_timeout_ms"] / 1000)
            while True:
                event = self._next_event(session, deadline, "reference-data request")
                final_response = False
                for message in event:
                    kind = str(message.messageType())
                    if kind in ("SessionStartupFailure", "SessionTerminated", "SessionConnectionDown"):
                        raise ConnectionError(f"{kind}: {_error_text(self._payload(message))}")
                    if correlation not in message.correlationIds():
                        continue
                    payload = self._payload(message)
                    if event.eventType() == self.sdk.Event.REQUEST_STATUS:
                        result["error_details"].append({"kind": kind, "response": json_value(payload)})
                        raise RuntimeError(f"Bloomberg {kind}: {_error_text(payload)}")
                    if event.eventType() not in (self.sdk.Event.RESPONSE, self.sdk.Event.PARTIAL_RESPONSE):
                        continue
                    final_response |= event.eventType() == self.sdk.Event.RESPONSE
                    if payload.get("responseError"):
                        result["error_details"].append({"kind": "responseError", "response": json_value(payload["responseError"])})
                        result["errors"].append(f"Bloomberg response error: {_error_text(payload['responseError'])}")
                    for security in payload.get("securityData", []):
                        name = str(security.get("security", ""))
                        row = result["securities"].setdefault(name, {"fields": {}, "field_errors": {}, "security_error": ""})
                        if security.get("securityError"):
                            result["error_details"].append({"security": name, "kind": "securityError",
                                                            "response": json_value(security["securityError"])})
                            row["security_error"] = _error_text(security["securityError"])
                            result["errors"].append(f"{name}: {row['security_error']}")
                        row["fields"].update(json_value(security.get("fieldData") or {}))
                        for exception in security.get("fieldExceptions", []):
                            field = str(exception.get("fieldId", "unknown field"))
                            reason = _error_text(exception.get("errorInfo", exception))
                            result["error_details"].append({"security": name, "kind": "fieldException",
                                                            "response": json_value(exception)})
                            row["field_errors"][field] = reason
                            result["errors"].append(f"{name} / {field}: {reason}")
                if final_response:
                    result["response_received"] = True
                    result["complete"] = not result["errors"]
                    break
        except Exception as exc:
            result["errors"].append(str(exc))
        finally:
            result["retrieved_at"] = datetime.now(timezone.utc).isoformat()
            self._close(session, result["warnings"])
        return result

    def _deadline(self, timeout_ms=None):
        budget = self.config["total_timeout_ms"]
        if timeout_ms is not None:
            if type(timeout_ms) is not int or timeout_ms <= 0:
                raise ValueError("timeout_ms must be a positive integer.")
            budget = min(budget, timeout_ms)
        return self.clock() + budget / 1000

    def field_search(self, query, *, max_results=50, timeout_ms=None):
        """Search Bloomberg's catalogue; a match does not establish BOP applicability."""
        return self._field_request("FieldSearchRequest", query, max_results, timeout_ms)

    def field_info(self, fields, *, timeout_ms=None):
        """Read Bloomberg field definitions, types, documentation and overrides."""
        return self._field_request("FieldInfoRequest", fields, 100, timeout_ms)

    def _field_request(self, operation, values, max_results, timeout_ms):
        result = {"service": "//blp/apiflds", "operation": operation,
                  "fields": [], "errors": [], "error_details": [], "warnings": [], "complete": False,
                  "truncated": False, "received_count": 0, "retrieved_at": "", "response_received": False}
        session = None
        try:
            if type(max_results) is not int or not 1 <= max_results <= 100:
                raise ValueError("max_results must be between 1 and 100.")
            if operation == "FieldSearchRequest":
                if not isinstance(values, str) or not values.strip() or len(values) > 128:
                    raise ValueError("Search text must contain 1–128 characters.")
            elif (not isinstance(values, (list, tuple)) or not 1 <= len(values) <= 100
                  or any(not isinstance(v, str) or not re.fullmatch(r"[A-Za-z0-9_]+", v) for v in values)):
                raise ValueError("Supply 1–100 field IDs or mnemonics.")
            deadline = self._deadline(timeout_ms)
            session = self._session()
            self._connect(session, deadline, "//blp/apiflds")
            request = session.getService("//blp/apiflds").createRequest(operation)
            request.set("returnFieldDocumentation", True)
            if operation == "FieldSearchRequest":
                request.set("searchSpec", values.strip())
            else:
                for field in dict.fromkeys(values):
                    request.append("id", field)
            correlation = self.sdk.CorrelationId(2)
            session.sendRequest(request, correlationId=correlation)
            deadline = min(deadline, self.clock() + self.config["request_timeout_ms"] / 1000)
            while True:
                event = self._next_event(session, deadline, "field discovery request")
                final = False
                for message in event:
                    kind = str(message.messageType())
                    if kind in ("SessionStartupFailure", "SessionTerminated", "SessionConnectionDown"):
                        raise ConnectionError(f"{kind}: {_error_text(self._payload(message))}")
                    if correlation not in message.correlationIds():
                        continue
                    payload = self._payload(message)
                    if event.eventType() == self.sdk.Event.REQUEST_STATUS:
                        result["error_details"].append({"kind": kind, "response": json_value(payload)})
                        raise RuntimeError(f"Bloomberg {kind}: {_error_text(payload)}")
                    if event.eventType() not in (self.sdk.Event.RESPONSE, self.sdk.Event.PARTIAL_RESPONSE):
                        continue
                    final |= event.eventType() == self.sdk.Event.RESPONSE
                    for error_key in ("responseError", "error", "fieldSearchError"):
                        if payload.get(error_key):
                            result["error_details"].append({"kind": error_key, "response": json_value(payload[error_key])})
                            result["errors"].append(_error_text(payload[error_key]))
                    for row in payload.get("fieldData", []):
                        result["received_count"] += 1
                        if row.get("fieldError") and len(result["errors"]) < 100:
                            result["error_details"].append({"kind": "fieldError", "response": json_value(row)})
                            result["errors"].append(f"{row.get('id')}: {_error_text(row['fieldError'])}")
                        if len(result["fields"]) < max_results:
                            result["fields"].append(json_value(row))
                        else:
                            result["truncated"] = True
                if final:
                    result["response_received"] = True
                    result["complete"] = not result["errors"]
                    break
        except Exception as exc:
            result["errors"].append(str(exc))
        finally:
            if result["truncated"]:
                result["warnings"].append("Catalogue results were capped; narrow the search to inspect other matches.")
            result["retrieved_at"] = datetime.now(timezone.utc).isoformat()
            self._close(session, result["warnings"])
        return result
