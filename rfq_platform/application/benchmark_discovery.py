"""Inspect catalogue candidates on supplied securities; never approve a mapping.

Search relevance and nonempty values establish candidates only. No response is
converted to a strike, assigned to a leg, or substituted for a valuation time.
"""
from __future__ import annotations

import re
import time
from collections import deque
from typing import Protocol


class DiscoveryProvider(Protocol):
    def field_search(self, query, *, max_results=50, timeout_ms=None) -> dict: ...
    def field_info(self, fields, *, timeout_ms=None) -> dict: ...
    def reference_data(self, securities, fields, overrides=None, *, timeout_ms=None) -> dict: ...


DEFAULT_SEARCHES = (
    "option strike", "option valuation time", "option valuation date",
    "option leg", "option premium", "option forward", "option averaging",
)
# These are diagnostic seeds from the existing configuration and supplied test
# transcript, not a declaration that they represent the commodity deal's terms.
SEED_FIELDS = ("NAME", "SECURITY_DES", "PX_LAST", "FXOPT_PREMIUM", "FXOPT_FORWARD")
SECTORS = {"comdty", "curncy", "equity", "index", "corp", "govt", "mtge", "muni", "pfd", "m-mkt"}


def qualify_security(identifier, suffix):
    if not isinstance(identifier, str) or not identifier.strip() or len(identifier) > 256:
        raise ValueError("Supply a security identifier of 1–256 characters.")
    if any(ord(char) < 32 for char in identifier):
        raise ValueError("Security identifiers cannot contain control characters.")
    identifier = identifier.strip()
    return identifier if not suffix or identifier.split()[-1].casefold() in SECTORS else f"{identifier} {suffix}"


def _candidates(search):
    fields = {}
    for row in search.get("fields", []):
        info = row.get("fieldInfo") or {}
        mnemonic = info.get("mnemonic", "")
        if row.get("fieldError") or not re.fullmatch(r"[A-Za-z0-9_]+", mnemonic):
            continue
        fields.setdefault(mnemonic, row)
    # Explicit option-related metadata comes before generic matches. The score
    # only orders probes; it never sets a business field mapping.
    def score(mnemonic):
        info = fields[mnemonic]["fieldInfo"]
        description = (mnemonic + " " + str(info.get("description", ""))).lower()
        return -sum(weight for token, weight in (("fxopt", 6), ("bop", 6), ("commodity", 4), ("option", 2)) if token in description)
    return sorted(fields, key=score)


class BenchmarkDiscovery:
    def __init__(self, provider: DiscoveryProvider, *, clock=None):
        self.provider = provider
        self.clock = clock or time.monotonic

    def inspect(self, parent, *, legs=(), suffix="Comdty", searches=None,
                configured_fields=(), extra_fields=(), overrides=None,
                max_fields=60, budget_seconds=120, progress=None):
        if type(max_fields) is not int or not 5 <= max_fields <= 100:
            raise ValueError("max_fields must be between 5 and 100.")
        if type(budget_seconds) is not int or not 1 <= budget_seconds <= 300:
            raise ValueError("budget_seconds must be between 1 and 300.")
        if len(legs) > 4:
            raise ValueError("Inspect at most four supplied leg identifiers per run.")
        searches = list(DEFAULT_SEARCHES if searches is None else searches)
        if not 1 <= len(searches) <= 10 or any(not isinstance(q, str) or not q.strip() or len(q) > 128 for q in searches):
            raise ValueError("Supply 1–10 search strings of 1–128 characters.")
        securities = list(dict.fromkeys(qualify_security(s, suffix) for s in [parent, *legs]))
        seeds = list(dict.fromkeys([*SEED_FIELDS, *configured_fields, *extra_fields]))
        seeds = [f for f in seeds if f]
        if len(seeds) > max_fields or any(not isinstance(f, str) or not re.fullmatch(r"[A-Za-z0-9_]+", f) for f in seeds):
            raise ValueError("Supplied fields must be mnemonics and fit within max_fields.")
        deadline = self.clock() + budget_seconds
        report = {
            "report_version": 1, "purpose": "diagnostic_field_discovery",
            "parent_security": securities[0], "supplied_securities": securities,
            "leg_relationship": "operator_supplied_unverified" if legs else "not_discovered",
            "mapping_verified": False, "ready_to_save": False,
            "scan_finished": False, "catalogue_searches": [], "probe_fields": [],
            "observations": {}, "errors": [],
            "limits": {"max_fields": max_fields, "max_results_per_search": 50, "budget_seconds": budget_seconds},
            "interpretation": [
                "Returned data is evidence for investigation, not an approved benchmark.",
                "Supplied leg IDs have not been confirmed as constituents of the parent.",
                "A missing or failed reference field may require overrides or another Bloomberg service.",
                "Reference requests can revalue a deal; separate requests need not describe the same valuation state.",
                "Retrieval time is not source valuation time. Premium basis, dates, strikes and averaging terms still require comparison.",
            ],
        }

        def invoke(label, fn, *args, **kwargs):
            remaining = int((deadline - self.clock()) * 1000)
            if remaining <= 0:
                raise TimeoutError("Discovery time budget expired; partial evidence has been retained.")
            if progress:
                progress(label)
            return fn(*args, timeout_ms=remaining, **kwargs)

        try:
            # Probe known fields first so catalogue service failure does not hide
            # the values already obtainable from this account.
            report["baseline"] = invoke("Checking supplied BOP securities", self.provider.reference_data,
                                         securities, seeds, overrides)
            if not report["baseline"].get("response_received"):
                report["errors"].extend(report["baseline"].get("errors") or ["No final reference-data response."])
                return report
            queues = []
            for query in searches:
                result = invoke(f"Searching fields: {query}", self.provider.field_search, query, max_results=50)
                report["catalogue_searches"].append({"query": query, **result})
                queues.append(deque(_candidates(result)))
            selected = list(seeds)
            # Give each search an opportunity under the cap, rather than allowing
            # a broad strike search to consume the valuation/leg probe budget.
            while any(queues) and len(selected) < max_fields:
                for queue in queues:
                    while queue:
                        field = queue.popleft()
                        if field not in selected:
                            selected.append(field)
                            break
                    if len(selected) >= max_fields:
                        break
            report["probe_fields"] = selected
            report["unprobed_candidates"] = sorted({field for queue in queues for field in queue} - set(selected))
            report["field_metadata"] = invoke("Reading field definitions and overrides", self.provider.field_info, selected)
            report["probe"] = invoke("Testing candidate fields on parent and supplied legs", self.provider.reference_data,
                                      securities, selected, overrides)
            response = report["probe"]
            rows = {key.upper(): row for key, row in response.get("securities", {}).items()}
            for security in securities:
                row = rows.get(security.upper())
                findings = {}
                for field in selected:
                    value = (row or {}).get("fields", {}).get(field)
                    if row is None:
                        status, error = "no_security_response", "Bloomberg returned no row for the requested security."
                    elif row.get("security_error"):
                        status, error = "security_error", row["security_error"]
                    elif field in row.get("field_errors", {}):
                        status, error = "field_error", row["field_errors"][field]
                    elif field not in row.get("fields", {}):
                        status, error = "not_returned", None
                    elif value is None or value == "" or value == [] or value == {}:
                        status, error = "empty", None
                    else:
                        status, error = "returned_unverified", None
                    findings[field] = {"status": status, "value": value, "error": error}
                report["observations"][security] = findings
            completed = [report["baseline"], *report["catalogue_searches"], report["field_metadata"], response]
            report["scan_finished"] = all(r.get("response_received") for r in completed)
            report["catalogue_complete"] = all(r.get("complete") and not r.get("truncated") for r in report["catalogue_searches"])
            if not report["scan_finished"]:
                report["errors"].append("One or more diagnostic requests did not receive a final response; inspect partial results.")
        except TimeoutError as exc:
            report["errors"].append(str(exc))
        return report
