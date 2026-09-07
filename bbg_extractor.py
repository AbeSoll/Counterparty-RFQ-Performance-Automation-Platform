"""Bloomberg BOP valuation retrieval and lossless structured clipboard ingestion."""
from __future__ import annotations

import csv
import math
import re
from datetime import datetime, time, timezone
from decimal import Decimal, InvalidOperation
from typing import Any, Dict, List, Optional

from bbg_client import BloombergClient, blpapi, json_value, load_bloomberg_config
from rfq_platform.domain.time import normalize_valuation_timestamp, resolve_timezone

BLPAPI_AVAILABLE = blpapi is not None
PRICE_FIELDS = ("premium", "atm_strike", "lower_strike", "swap_ref")
MARKET_SECTORS = {"comdty", "curncy", "equity", "index", "corp", "govt", "mtge", "muni", "pfd", "m-mkt"}


def _number(value):
    if value is None or isinstance(value, bool) or isinstance(value, (list, dict)):
        return ""
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return ""
    return number if math.isfinite(number) else ""


def _valid_timestamp(value):
    """A valuation must contain a clock time; fetch time never substitutes for it."""
    if not isinstance(value, str) or not value.strip():
        return False
    text = value.strip()
    if re.fullmatch(r"\d{2}:\d{2}(?::\d{2}(?:\.\d+)?)?(?:Z|[+-]\d{2}:\d{2})?", text):
        try:
            time.fromisoformat(text.replace("Z", "+00:00"))
            return True
        except ValueError:
            pass
    if "T" in text or " " in text:
        try:
            datetime.fromisoformat(text.replace("Z", "+00:00"))
            return True
        except ValueError:
            pass
        for pattern in ("%d/%m/%Y %H:%M:%S", "%d/%m/%Y %H:%M"):
            try:
                datetime.strptime(text, pattern)
                return True
            except ValueError:
                pass
    return False


def _row_errors(row):
    errors = [f"Missing or invalid {field}." for field in PRICE_FIELDS if row.get(field, "") == ""]
    if not _valid_timestamp(row.get("timestamp", "")):
        errors.append("Missing or invalid source valuation time.")
    if row.get("atm_strike", "") != "" and row.get("lower_strike", "") != "":
        try:
            width = Decimal(str(row["atm_strike"])) - Decimal(str(row["lower_strike"]))
            if abs(width - abs(Decimal(str(row["band"])))) > Decimal("0.001"):
                errors.append("Returned strike difference does not match the requested spread band.")
        except InvalidOperation:
            errors.append("Invalid spread band.")
    return errors


def _identifier_row(key, identifier):
    tenor, band = key.split("|")
    return {"tenor": tenor, "band": band, "bop_id": identifier,
            **{field: "" for field in PRICE_FIELDS}, "timestamp": "",
            "source": "BOP_ID_ASSIGNED", "validation_status": "incomplete",
            "validation_errors": ["Only a BOP identifier was provided; valuation data is still required."],
            "provenance": {"source": "BOP_ID_ASSIGNED", "raw_values": {"bop_id": identifier}}}


class BloombergBOPExtractor:
    def __init__(self, host: str | None = None, port: int | None = None, *, config=None, client=None):
        self.config, self.config_errors = load_bloomberg_config(config)
        if host is not None or port is not None:
            overrides = {key: value for key, value in self.config.items() if key != "config_source"}
            if host is not None:
                overrides["host"] = host
            if port is not None:
                overrides["port"] = port
            config_source = self.config["config_source"]
            original_errors = self.config_errors
            self.config, override_errors = load_bloomberg_config(overrides)
            self.config_errors = list(dict.fromkeys(original_errors + override_errors))
            self.config["config_source"] = config_source
        self.host = self.config["host"]
        self.port = self.config["port"]
        self.client = client or BloombergClient(self.config)

    def _readiness(self):
        config = self.config
        mapping_verified = config["verified"] is True
        issues = []
        if not mapping_verified:
            issues.append("The Bloomberg field mapping has not been marked as verified against a Terminal valuation.")
        field_map = config["field_map"] if isinstance(config["field_map"], dict) else {}
        missing = [field for field in (*PRICE_FIELDS, "valuation_at") if not field_map.get(field)]
        if missing:
            issues.append(f"Unmapped Bloomberg fields: {', '.join(missing)}.")
        if config["premium_unit"] != "USD/bbl":
            issues.append("Confirm premium_unit as USD/bbl; automatic unit conversion is not supported.")
        if not isinstance(config["valuation_timezone"], str) or not config["valuation_timezone"].strip():
            issues.append("Configure the timezone used by source valuations.")
        else:
            try:
                resolve_timezone(config["valuation_timezone"])
            except ValueError as exc:
                issues.append(str(exc))
        if not isinstance(config["verification_note"], str) or not config["verification_note"].strip():
            issues.append("Record the Terminal comparison in verification_note before using API benchmarks.")
        return {
            "configuration_valid": not self.config_errors,
            "configuration_errors": list(self.config_errors),
            "mapping_verified": mapping_verified,
            "mapping_ready": not self.config_errors and not issues,
            "mapping_issues": issues,
            "configuration": {key: json_value(config[key]) for key in (
                "field_map", "security_suffix", "overrides", "premium_unit", "valuation_timezone",
                "verified", "verification_note", "config_source")},
        }

    def check_connection(self) -> Dict[str, Any]:
        readiness = self._readiness()
        if self.config_errors:
            return {"available": self.client.available, "connected": False,
                    "reason": "; ".join(self.config_errors), **readiness}
        return {**self.client.check_connection(), **readiness}

    def extract_from_api(self, bop_map: Dict[str, str], active_tenors: Optional[List[str]] = None,
                         active_bands: Optional[List[str]] = None,
                         expected_keys: Optional[List[str]] = None) -> Dict[str, Any]:
        readiness = self._readiness()
        result = {"success": False, "complete": False, "benchmarks": {}, "errors": [],
                  "warnings": list(readiness["mapping_issues"]), "source": "BLPAPI", **readiness}
        if self.config_errors:
            result["errors"].extend(self.config_errors)
            return result
        if not isinstance(bop_map, dict):
            result["errors"].append("bop_map must map tenor|band keys to Bloomberg identifiers.")
            return result
        expected = list(expected_keys) if expected_keys is not None else list(bop_map)
        if any(not isinstance(key, str) for key in expected):
            result["errors"].append("Structure keys must be strings in tenor|band format.")
            return result
        canonical = {key.casefold(): key for key in expected}
        normalized_tenors = {str(value).casefold() for value in active_tenors or []}
        normalized_bands = {str(value) for value in active_bands or []}
        securities = {}
        bop_ids = {}
        for raw_key, raw_id in bop_map.items():
            key = canonical.get(str(raw_key).casefold())
            if key is None:
                continue
            parts = key.split("|")
            if len(parts) != 2 or not parts[0] or _number(parts[1]) == "" or float(parts[1]) >= 0:
                result["errors"].append(f"Invalid structure key: {key}.")
                continue
            tenor, band = parts
            if (normalized_tenors and tenor.casefold() not in normalized_tenors) or (normalized_bands and band not in normalized_bands):
                result["errors"].append(f"Structure is outside the active session: {key}.")
                continue
            if not isinstance(raw_id, str) or not raw_id.strip():
                result["errors"].append(f"{key}: missing Bloomberg identifier.")
                continue
            identifier = raw_id.strip()
            if len(identifier) > 256 or any(ord(char) < 32 for char in identifier):
                result["errors"].append(f"{key}: invalid Bloomberg identifier.")
                continue
            suffix = self.config["security_suffix"]
            security = identifier if identifier.split()[-1].casefold() in MARKET_SECTORS or not suffix else f"{identifier} {suffix}"
            if security.upper() in securities:
                result["errors"].append(f"Duplicate Bloomberg security assigned to multiple structures: {security}.")
                continue
            securities[security.upper()] = (security, key)
            bop_ids[key] = identifier
        if not securities:
            result["errors"].append("No valid Bloomberg identifiers were supplied for the active structures.")
            return result
        fields = [field for field in self.config["field_map"].values() if field]
        response = self.client.reference_data([value[0] for value in securities.values()], fields, self.config["overrides"])
        result["errors"].extend(response["errors"])
        result["warnings"].extend(response["warnings"])
        for security, data in response["securities"].items():
            matched = securities.get(security.upper())
            if matched is None:
                result["warnings"].append(f"Ignored unmatched Bloomberg response security: {security}.")
                continue
            key = matched[1]
            tenor, band = key.split("|")
            raw = data["fields"]
            row = {"tenor": tenor, "band": band, "bop_id": bop_ids[key], "source": "BLPAPI"}
            for field in PRICE_FIELDS:
                mnemonic = self.config["field_map"][field]
                row[field] = "" if mnemonic in data["field_errors"] or data["security_error"] else _number(raw.get(mnemonic))
            valuation_field = self.config["field_map"]["valuation_at"]
            valuation = raw.get(valuation_field)
            row["timestamp"] = str(valuation) if valuation is not None and not isinstance(valuation, (dict, list, bool)) else ""
            if valuation_field in data["field_errors"] or data["security_error"]:
                row["timestamp"] = ""
            row["validation_errors"] = _row_errors(row)
            date_field = self.config["field_map"].get("valuation_date")
            valuation_date = raw.get(date_field) if date_field else None
            try:
                row["valuation_at"] = normalize_valuation_timestamp(
                    row["timestamp"], self.config["valuation_timezone"], valuation_date)
            except ValueError as exc:
                row["valuation_at"] = None
                row["validation_errors"].append(str(exc))
            if data["security_error"]:
                row["validation_errors"].append(data["security_error"])
            row["validation_errors"].extend(f"{field}: {message}" for field, message in data["field_errors"].items())
            if not response["complete"]:
                row["validation_errors"].append("The Bloomberg request did not complete without errors; fetch again before saving.")
            row["validation_status"] = "incomplete" if row["validation_errors"] else ("ready" if readiness["mapping_ready"] else "unverified")
            row["provenance"] = {
                "source": "BLPAPI", "security": security,
                "field_map": dict(self.config["field_map"]), "overrides": dict(self.config["overrides"]),
                "raw_values": json_value(raw), "field_errors": dict(data["field_errors"]),
                "retrieved_at": response["retrieved_at"], "valuation_at": json_value(valuation),
                "valuation_date": json_value(valuation_date), "normalized_valuation_at": row["valuation_at"],
                "valuation_timezone": self.config["valuation_timezone"], "premium_unit": self.config["premium_unit"],
                "mapping_verified": readiness["mapping_verified"], "mapping_ready": readiness["mapping_ready"],
                "verification_note": self.config["verification_note"], "config_source": self.config["config_source"],
                "request_id": response.get("request_id"), "request_complete": response["complete"],
            }
            result["benchmarks"][key] = row
        missing = [key for key in expected if key not in result["benchmarks"]]
        if missing:
            result["errors"].append(f"No Bloomberg valuation returned for: {', '.join(missing)}.")
        result["success"] = bool(result["benchmarks"])
        result["complete"] = result["success"] and not result["errors"] and all(row["validation_status"] == "ready" for row in result["benchmarks"].values())
        result["count"] = len(result["benchmarks"])
        return result

    def parse_raw_bop_input(self, raw_text: str, active_tenors: Optional[List[str]] = None,
                            active_bands: Optional[List[str]] = None,
                            expected_keys: Optional[List[str]] = None) -> Dict[str, Any]:
        """Read exact tenor/band table columns, or assign a bare ID list in session order.

        Table order: tenor, band, ATM strike, lower strike, premium, swap reference,
        source valuation time, BOP ID. Empty cells retain their positions.
        """
        tenors = active_tenors or ["Jan27", "Feb27", "Mar27", "Q127"]
        bands = active_bands or ["-5", "-10"]
        expected = list(expected_keys) if expected_keys is not None else [f"{tenor}|{band}" for tenor in tenors for band in bands]
        canonical = {key.casefold(): key for key in expected}
        benchmarks = {}
        errors = []
        warnings = []
        saw_table = False
        saw_labels = False
        for line in raw_text.splitlines():
            if not line.strip():
                continue
            label = re.search(r"\b([A-Za-z]{3}\d{2,4}|Q[1-4]\d{2,4})\s*(?:[|,\t]\s*)?(-\d+(?:\.\d+)?)\s*:?\s*(BOP[A-Za-z0-9_]+)\b", line, re.I)
            if label:
                saw_labels = True
                labelled_key = f"{label[1]}|{label[2]}"
                key = canonical.get(labelled_key.casefold())
                if key is None:
                    errors.append(f"Labelled BOP structure is outside the active session: {labelled_key}.")
                elif key in benchmarks:
                    errors.append(f"Duplicate pasted structure: {key}; the first row was retained.")
                else:
                    benchmarks[key] = _identifier_row(key, label[3].upper())
                continue
            delimiter = "\t" if "\t" in line else ("," if "," in line else "|")
            parts = [part.strip() for part in next(csv.reader([line], delimiter=delimiter))]
            if len(parts) < 2:
                continue
            key = canonical.get(f"{parts[0]}|{parts[1]}".casefold())
            # Exact token comparisons prevent band -10 being interpreted as -1.
            if key is None:
                if parts[0].casefold() in {str(t).casefold() for t in tenors} or re.fullmatch(r"(?:[A-Za-z]{3}\d{2,4}|Q[1-4]\d{2,4})", parts[0], re.I):
                    saw_table = True
                    errors.append(f"Pasted structure is outside the active session: {parts[0]}|{parts[1]}.")
                continue
            saw_table = True
            if key in benchmarks:
                errors.append(f"Duplicate pasted structure: {key}; the first row was retained.")
                continue
            parts += [""] * max(0, 8 - len(parts))
            tenor, band = key.split("|")
            row = {"tenor": tenor, "band": band, "atm_strike": _number(parts[2]),
                   "lower_strike": _number(parts[3]), "premium": _number(parts[4]),
                   "swap_ref": _number(parts[5]), "timestamp": parts[6],
                   "bop_id": parts[7], "source": "TABLE_PASTE"}
            row["validation_errors"] = _row_errors(row)
            row["validation_status"] = "ready" if not row["validation_errors"] else "incomplete"
            row["provenance"] = {"source": "TABLE_PASTE", "raw_values": parts[:8],
                                 "retrieved_at": datetime.now(timezone.utc).isoformat(),
                                 "valuation_at": parts[6], "mapping_verified": False}
            benchmarks[key] = row
        if saw_table or saw_labels:
            return {"success": bool(benchmarks), "complete": bool(benchmarks) and not errors and len(benchmarks) == len(expected) and all(row["validation_status"] == "ready" for row in benchmarks.values()),
                    "benchmarks": benchmarks, "source": "TABLE_PASTE" if saw_table else "BOP_ID_LIST", "count": len(benchmarks),
                    "errors": errors, "warnings": warnings}
        tokens = re.findall(r"\b(BOP[A-Za-z0-9_]+)\b", raw_text, re.I)
        unique = list(dict.fromkeys(token.upper() for token in tokens))
        if unique:
            if len(tokens) != len(unique):
                message = "Repeated BOP identifiers make sequential assignment ambiguous. Use one identifier per structure or labelled tenor/band rows."
                return {"success": False, "complete": False, "benchmarks": {}, "source": "BOP_ID_LIST",
                        "errors": [message], "error": message, "warnings": []}
            for key, identifier in zip(expected, unique):
                benchmarks[key] = _identifier_row(key, identifier)
            if len(unique) > len(expected):
                warnings.append(f"{len(unique) - len(expected)} extra BOP identifiers were not assigned.")
            warnings.append("BOP identifiers were assigned in session structure order; verify the mapping before fetching.")
            return {"success": bool(benchmarks), "complete": False, "benchmarks": benchmarks,
                    "bop_ids": unique, "source": "BOP_ID_LIST", "count": len(benchmarks),
                    "errors": errors, "warnings": warnings,
                    "message": f"Assigned {len(benchmarks)} BOP IDs. Valuation data has not been supplied."}
        message = "No recognizable BOP identifiers or structured valuation table found."
        return {"success": False, "complete": False, "benchmarks": {}, "error": message,
                "errors": [message], "warnings": []}
