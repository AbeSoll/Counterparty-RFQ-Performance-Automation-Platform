"""SDK-free discovery checks: evidence stays diagnostic and writes are explicit."""
import copy
import io
import json
import os
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

import bbg_diagnostics
from rfq_platform.application.benchmark_discovery import BenchmarkDiscovery, SEED_FIELDS


def catalogue(*mnemonics, **extra):
    return {
        "response_received": True,
        "complete": True,
        "truncated": False,
        "fields": [
            {"id": f"ID_{name}", "fieldInfo": {"mnemonic": name, "description": name}}
            for name in mnemonics
        ],
        "errors": [],
        **extra,
    }


class Clock:
    def __init__(self):
        self.now = 0

    def __call__(self):
        return self.now


class Provider:
    """Capture requests while returning raw catalogue/reference evidence."""

    def __init__(self, *, searches=None, references=None, metadata=None, clock=None, durations=()):
        self.searches = searches or {}
        self.references = list(references or [])
        self.metadata = metadata if metadata is not None else catalogue()
        self.clock = clock
        self.durations = iter(durations)
        self.calls = []

    def record(self, method, timeout_ms, **request):
        self.calls.append({"method": method, "timeout_ms": timeout_ms, **copy.deepcopy(request)})
        if self.clock is not None:
            self.clock.now += next(self.durations, 0)

    def field_search(self, query, *, max_results=50, timeout_ms=None):
        self.record("search", timeout_ms, query=query, max_results=max_results)
        return copy.deepcopy(self.searches.get(query, catalogue()))

    def field_info(self, fields, *, timeout_ms=None):
        self.record("info", timeout_ms, fields=fields)
        return copy.deepcopy(self.metadata)

    def reference_data(self, securities, fields, overrides=None, *, timeout_ms=None):
        self.record("reference", timeout_ms, securities=securities, fields=fields, overrides=overrides)
        if self.references:
            return copy.deepcopy(self.references.pop(0))
        return {
            "response_received": True,
            "complete": True,
            "securities": {security: {"fields": {"NAME": "Diagnostic saved deal"}} for security in securities},
            "errors": [],
        }


class DiscoveryWorkflowTests(unittest.TestCase):
    def test_parent_and_supplied_legs_are_qualified_once_and_deduplicated(self):
        provider = Provider()
        report = BenchmarkDiscovery(provider).inspect(
            "BOP_PARENT Comdty",
            legs=["BOP_LEG", "BOP_LEG Comdty", "ALTERNATE Curncy"],
            searches=["option strike"],
        )
        expected = ["BOP_PARENT Comdty", "BOP_LEG Comdty", "ALTERNATE Curncy"]
        self.assertEqual(report["parent_security"], expected[0])
        self.assertEqual(report["supplied_securities"], expected)
        self.assertEqual(report["leg_relationship"], "operator_supplied_unverified")
        for call in provider.calls:
            if call["method"] == "reference":
                self.assertEqual(call["securities"], expected)
        self.assertFalse(report["mapping_verified"])
        self.assertFalse(report["ready_to_save"])

    def test_catalogue_failure_preserves_baseline_and_still_probes_seeds(self):
        baseline = {
            "response_received": True, "complete": True, "errors": [],
            "securities": {"BOP_PARENT Comdty": {"fields": {"FXOPT_PREMIUM": 0, "FXOPT_FORWARD": 72.25}}},
        }
        failed_search = catalogue(response_received=False, complete=False, errors=["Catalogue service unavailable"])
        provider = Provider(references=[baseline], searches={"option strike": failed_search})
        report = BenchmarkDiscovery(provider).inspect("BOP_PARENT", searches=["option strike"])
        self.assertEqual(report["baseline"], baseline)
        self.assertEqual(report["catalogue_searches"][0]["errors"], failed_search["errors"])
        self.assertEqual(report["probe_fields"], list(SEED_FIELDS))
        self.assertEqual([call["method"] for call in provider.calls], ["reference", "search", "info", "reference"])
        self.assertFalse(report["scan_finished"])
        self.assertFalse(report["mapping_verified"])
        self.assertTrue(report["errors"])

    def test_cap_gives_each_search_a_candidate_and_prioritizes_option_metadata(self):
        searches = {
            "strike": catalogue("GENERIC_STRIKE", "FXOPT_STRIKE_TEST", "OPTION_STRIKE_OTHER"),
            "time": catalogue("FXOPT_TIME_TEST", "FXOPT_TIME_OTHER"),
            "legs": catalogue("BOP_LEG_TEST", "BOP_LEG_OTHER"),
        }
        provider = Provider(searches=searches)
        report = BenchmarkDiscovery(provider).inspect(
            "BOP_PARENT", searches=list(searches), max_fields=len(SEED_FIELDS) + 3,
        )
        self.assertEqual(report["probe_fields"], [*SEED_FIELDS, "FXOPT_STRIKE_TEST", "FXOPT_TIME_TEST", "BOP_LEG_TEST"])
        self.assertEqual(set(report["unprobed_candidates"]), {
            "GENERIC_STRIKE", "OPTION_STRIKE_OTHER", "FXOPT_TIME_OTHER", "BOP_LEG_OTHER",
        })
        for call in provider.calls:
            if call["method"] == "search":
                self.assertEqual(call["max_results"], 50)
        self.assertTrue(report["scan_finished"])

    def test_duplicates_invalid_mnemonics_and_error_candidates_are_not_probed(self):
        search = catalogue("FXOPT_PREMIUM", "VALID_CANDIDATE", "VALID_CANDIDATE", "bad mnemonic")
        search["fields"].append({"fieldInfo": {"mnemonic": "ERRORED_FIELD"}, "fieldError": {"message": "invalid"}})
        provider = Provider(searches={"options": search})
        report = BenchmarkDiscovery(provider).inspect("BOP_PARENT", searches=["options"])
        self.assertEqual(report["probe_fields"], [*SEED_FIELDS, "VALID_CANDIDATE"])
        self.assertEqual(report["catalogue_searches"][0]["fields"], search["fields"])

    def test_raw_metadata_bulk_values_zero_missing_and_errors_remain_distinct(self):
        bulk = [{"Security": "BOP_LEG Comdty", "Weight": 0, "Nested": {"values": [1, 2]}}]
        field_error = {"category": "NOT_APPLICABLE_TO_REF_DATA", "message": "Requires another request"}
        metadata = catalogue("BULK_LEGS")
        metadata["fields"][0]["fieldInfo"].update({
            "datatype": "BulkFormat", "documentation": "Candidate definition", "overrides": ["VALUATION_DATE"],
        })
        response = {
            "response_received": True, "complete": True, "errors": [],
            "securities": {
                "bop_parent comdty": {
                    "fields": {"FXOPT_PREMIUM": 0, "BULK_LEGS": bulk, "NULL_VALUE": None, "EMPTY_LIST": [], "EMPTY_TEXT": ""},
                    "field_errors": {"FAILED_FIELD": field_error},
                },
                "BOP_BAD Comdty": {"fields": {}, "security_error": {"message": "Unknown security"}},
            },
        }
        provider = Provider(references=[response, response], metadata=metadata)
        report = BenchmarkDiscovery(provider).inspect(
            "BOP_PARENT", legs=["BOP_BAD", "BOP_ABSENT"], searches=["options"],
            extra_fields=["BULK_LEGS", "NULL_VALUE", "EMPTY_LIST", "EMPTY_TEXT", "FAILED_FIELD", "MISSING_FIELD"],
        )
        self.assertEqual(report["field_metadata"], metadata)
        self.assertEqual(report["probe"], response)
        parent = report["observations"]["BOP_PARENT Comdty"]
        self.assertEqual(parent["FXOPT_PREMIUM"], {"status": "returned_unverified", "value": 0, "error": None})
        self.assertEqual(parent["BULK_LEGS"], {"status": "returned_unverified", "value": bulk, "error": None})
        for field in ("NULL_VALUE", "EMPTY_LIST", "EMPTY_TEXT"):
            self.assertEqual(parent[field]["status"], "empty")
        self.assertEqual(parent["MISSING_FIELD"]["status"], "not_returned")
        self.assertEqual(parent["FAILED_FIELD"], {"status": "field_error", "value": None, "error": field_error})
        self.assertEqual(report["observations"]["BOP_BAD Comdty"]["NAME"]["status"], "security_error")
        self.assertEqual(report["observations"]["BOP_ABSENT Comdty"]["NAME"]["status"], "no_security_response")

    def test_all_requests_share_one_deadline(self):
        clock = Clock()
        provider = Provider(clock=clock, durations=[2, 2, 2, 2])
        report = BenchmarkDiscovery(provider, clock=clock).inspect("BOP_PARENT", searches=["options"], budget_seconds=10)
        self.assertEqual([call["timeout_ms"] for call in provider.calls], [10000, 8000, 6000, 4000])
        self.assertTrue(report["scan_finished"])

    def test_expired_budget_stops_new_requests_and_keeps_partial_evidence(self):
        clock = Clock()
        provider = Provider(clock=clock, durations=[1, 2])
        report = BenchmarkDiscovery(provider, clock=clock).inspect("BOP_PARENT", searches=["options"], budget_seconds=3)
        self.assertEqual([call["method"] for call in provider.calls], ["reference", "search"])
        self.assertEqual([call["timeout_ms"] for call in provider.calls], [3000, 2000])
        self.assertIn("baseline", report)
        self.assertEqual(len(report["catalogue_searches"]), 1)
        self.assertNotIn("field_metadata", report)
        self.assertFalse(report["scan_finished"])
        self.assertIn("time budget expired", report["errors"][0])

    def test_diagnostic_success_does_not_verify_persist_or_change_inputs(self):
        fields = ["TEST_CANDIDATE"]
        overrides = {"VALUATION_DATE": "20260908"}
        original_fields, original_overrides = copy.deepcopy(fields), copy.deepcopy(overrides)
        provider = Provider()
        with patch("builtins.open", side_effect=AssertionError("Discovery must not persist data")), \
                patch.object(Path, "open", side_effect=AssertionError("Discovery must not persist data")):
            report = BenchmarkDiscovery(provider).inspect(
                "BOP_PARENT", searches=["options"], configured_fields=fields, overrides=overrides,
            )
        self.assertTrue(report["scan_finished"])
        self.assertFalse(report["mapping_verified"])
        self.assertFalse(report["ready_to_save"])
        self.assertEqual(report["leg_relationship"], "not_discovered")
        self.assertEqual(fields, original_fields)
        self.assertEqual(overrides, original_overrides)
        for call in provider.calls:
            if call["method"] == "reference":
                self.assertEqual(call["overrides"], original_overrides)

    def test_invalid_limits_or_identifiers_fail_before_any_request(self):
        for parent, options in (
            ("BOP_PARENT", {"max_fields": 4}),
            ("BOP_PARENT", {"max_fields": 101}),
            ("BOP_PARENT", {"budget_seconds": 0}),
            ("BOP_PARENT", {"legs": ["ONE"] * 5}),
            ("BOP_PARENT", {"searches": []}),
            ("BOP_PARENT", {"extra_fields": ["invalid field"]}),
            ("BOP\nPARENT", {}),
        ):
            with self.subTest(parent=parent, options=options):
                provider = Provider()
                with self.assertRaises(ValueError):
                    BenchmarkDiscovery(provider).inspect(parent, **options)
                self.assertEqual(provider.calls, [])


class DiscoveryDiagnosticsTests(unittest.TestCase):
    def config(self):
        return {
            "security_suffix": "Comdty", "field_map": {"premium": "FXOPT_PREMIUM", "lower_strike": ""},
            "overrides": {}, "verified": False, "config_source": "test-config.json",
        }

    def run_cli(self, argv, provider, config=None):
        config = self.config() if config is None else config
        out, err = io.StringIO(), io.StringIO()
        with patch.object(bbg_diagnostics, "load_bloomberg_config", return_value=(config, [])), \
                patch.object(bbg_diagnostics, "BloombergClient", return_value=provider), \
                patch.object(bbg_diagnostics, "BloombergBOPExtractor", side_effect=AssertionError("No operational extractor")), \
                patch.dict(os.environ), redirect_stdout(out), redirect_stderr(err):
            code = bbg_diagnostics.main(argv)
        return code, json.loads(out.getvalue()), err.getvalue()

    def test_save_report_roundtrips_evidence_and_refuses_to_replace_existing_file(self):
        evidence = {"mapping_verified": False, "value": 0, "bulk": [{"leg": "BOP_LEG"}]}
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "evidence" / "report.json"
            self.assertEqual(bbg_diagnostics.save_report(evidence, path), path.resolve())
            before = path.read_bytes()
            self.assertEqual(json.loads(before), evidence)
            with self.assertRaises(FileExistsError):
                bbg_diagnostics.save_report({"replacement": True}, path)
            self.assertEqual(path.read_bytes(), before)

    def test_discover_success_writes_diagnostics_without_changing_config(self):
        config = self.config()
        before = copy.deepcopy(config)
        provider = Provider()
        with tempfile.TemporaryDirectory() as folder:
            destination = Path(folder) / "report.json"
            code, output, progress = self.run_cli([
                "--discover", "BOP_PARENT", "--leg", "BOP_LEG", "--search", "options",
                "--field", "TEST_FIELD", "--override", "TEST_OVERRIDE=VALUE", "--output", str(destination),
            ], provider, config)
            report = json.loads(destination.read_text(encoding="utf-8"))
            self.assertEqual(list(Path(folder).iterdir()), [destination])
        self.assertEqual(code, 0)
        self.assertTrue(output["scan_finished"])
        self.assertFalse(output["mapping_verified"])
        self.assertFalse(output["ready_to_save"])
        self.assertEqual(report["configured_fields"], before["field_map"])
        self.assertEqual(report["requested_overrides"], {"TEST_OVERRIDE": "VALUE"})
        self.assertEqual(report["supplied_securities"], ["BOP_PARENT Comdty", "BOP_LEG Comdty"])
        self.assertIn("generated_at", report)
        self.assertIn("python_executable", report)
        self.assertIn("Checking supplied BOP securities", progress)
        self.assertEqual(config, before)

    def test_failed_discovery_returns_two_and_writes_partial_report(self):
        failure = {"response_received": False, "complete": False, "errors": ["Connection failed"], "securities": {}}
        provider = Provider(references=[failure])
        with tempfile.TemporaryDirectory() as folder:
            destination = Path(folder) / "failed.json"
            code, output, _ = self.run_cli(["--discover", "BOP_PARENT", "--output", str(destination)], provider)
            report = json.loads(destination.read_text(encoding="utf-8"))
        self.assertEqual(code, 2)
        self.assertFalse(output["scan_finished"])
        self.assertEqual(report["baseline"], failure)
        self.assertEqual(output["errors"], ["Connection failed"])
        self.assertEqual(len(provider.calls), 1)

    def test_existing_destination_remains_intact_and_cli_prints_full_evidence(self):
        with tempfile.TemporaryDirectory() as folder:
            destination = Path(folder) / "config.json"
            bbg_diagnostics.save_report({"verified": False, "purpose": "existing config"}, destination)
            before = destination.read_bytes()
            code, output, error = self.run_cli([
                "--discover", "BOP_PARENT", "--search", "options", "--output", str(destination),
            ], Provider())
            self.assertEqual(destination.read_bytes(), before)
        self.assertEqual(code, 2)
        self.assertIn("Could not save report", error)
        self.assertIn("baseline", output)
        self.assertIn("observations", output)
        self.assertFalse(output["mapping_verified"])

    def test_search_fields_and_field_info_use_catalogue_only_with_correct_exit_codes(self):
        for action in ("--search-fields", "--field-info"):
            for complete in (True, False):
                with self.subTest(action=action, complete=complete):
                    result = catalogue("CANDIDATE", complete=complete)
                    provider = Provider(searches={"option strike": result}, metadata=result)
                    argv = [action, "option strike"] if action == "--search-fields" else [action, "FIELD_ONE", action, "FIELD_TWO"]
                    with patch.object(bbg_diagnostics, "save_report", side_effect=AssertionError("Catalogue commands must not persist reports")):
                        code, output, _ = self.run_cli(argv, provider)
                    self.assertEqual(code, 0 if complete else 2)
                    self.assertEqual(output, result)
                    self.assertEqual(len(provider.calls), 1)
                    self.assertEqual(provider.calls[0]["method"], "search" if action == "--search-fields" else "info")
                    if action == "--field-info":
                        self.assertEqual(provider.calls[0]["fields"], ["FIELD_ONE", "FIELD_TWO"])

    def test_empty_discovery_or_search_action_exits_cleanly_with_two(self):
        for action in ("--discover", "--search-fields"):
            with self.subTest(action=action):
                provider = Provider(searches={"": catalogue(complete=False, errors=["Search text is required"])})
                out, err = io.StringIO(), io.StringIO()
                with patch.object(bbg_diagnostics, "load_bloomberg_config", return_value=(self.config(), [])), \
                        patch.object(bbg_diagnostics, "BloombergClient", return_value=provider), \
                        patch.object(bbg_diagnostics, "BloombergBOPExtractor", side_effect=AssertionError("Empty action must not fall through to BOP extraction")), \
                        patch.object(bbg_diagnostics, "save_report", side_effect=AssertionError("Empty action must not write a report")), \
                        redirect_stdout(out), redirect_stderr(err):
                    try:
                        code = bbg_diagnostics.main([action, ""])
                    except SystemExit as exc:
                        code = exc.code
                self.assertEqual(code, 2)
                self.assertNotIn("Traceback", out.getvalue() + err.getvalue())

    def test_completed_error_responses_remain_visible_in_discovery_summary(self):
        baseline = {
            "response_received": True, "complete": False,
            "securities": {"BOP_PARENT Comdty": {"fields": {"PX_LAST": 72.5}}},
            "errors": ["Baseline diagnostic issue"], "warnings": ["Baseline warning"],
        }
        search = catalogue(complete=False, errors=["Catalogue rejected search"], warnings=["Catalogue warning"])
        metadata = catalogue(complete=False, errors=["Metadata diagnostic issue"], warnings=["Metadata warning"])
        probe = {
            "response_received": True, "complete": False,
            "securities": {"BOP_PARENT Comdty": {
                "fields": {"NAME": "Saved deal", "FXOPT_PREMIUM": 0},
                "field_errors": {"FXOPT_FORWARD": {"message": "Not applicable"}},
            }},
            "errors": ["Probe diagnostic issue"], "warnings": ["Probe warning"],
        }
        provider = Provider(references=[baseline, probe], searches={"options": search}, metadata=metadata)
        with tempfile.TemporaryDirectory() as folder:
            destination = Path(folder) / "report.json"
            _, output, _ = self.run_cli([
                "--discover", "BOP_PARENT", "--search", "options", "--output", str(destination),
            ], provider)
            report = json.loads(destination.read_text(encoding="utf-8"))
        self.assertTrue(report["scan_finished"])
        self.assertFalse(report["catalogue_complete"])
        self.assertTrue(output["scan_finished"])
        self.assertFalse(output["catalogue_complete"])
        self.assertEqual(output["returned_value_count"], 2)
        self.assertEqual(output["field_error_count"], 1)
        self.assertEqual(output["requests_with_errors"], 4)
        self.assertEqual(output["warning_count"], 4)
        self.assertFalse(output["mapping_verified"])
        self.assertFalse(output["ready_to_save"])


if __name__ == "__main__":
    unittest.main()
