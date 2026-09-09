"""SDK-free field-catalogue contract, failure and deadline regressions."""
import copy
import unittest
from datetime import datetime
from types import SimpleNamespace

from bbg_client import BloombergClient, DEFAULT_CONFIG
from tests import test_bbg_api as fixtures


class FieldRequest(fixtures.Request):
    def set(self, name, value):
        self.values[name] = value


class FieldSDK(fixtures.FakeSDK):
    def Session(self, options):
        session = super().Session(options)
        session.request = FieldRequest()
        session.service_lookups = []

        def get_service(name):
            session.service_lookups.append(name)

            def create_request(operation):
                session.operation = operation
                return session.request

            return SimpleNamespace(createRequest=create_request)

        session.getService = get_service
        return session


def catalogue_row(identifier="TEST_STRIKE", **metadata):
    return {"id": identifier, "fieldInfo": {
        "mnemonic": identifier, "description": "Synthetic strike field",
        "datatype": "Float64", "documentation": "Synthetic fixture only.",
        **metadata,
    }}


def field_response(*rows, kind=fixtures.Event.RESPONSE, correlation=2, **payload):
    return fixtures.Event(kind, fixtures.Message(
        "FieldResponse", {"fieldData": list(rows), **payload}, correlation=correlation,
    ))


class TestBloombergFieldDiscovery(unittest.TestCase):
    def client(self, events=(), config=None, **sdk_options):
        clock = fixtures.Clock()
        sdk = FieldSDK(clock, events, **sdk_options)
        return BloombergClient(config or copy.deepcopy(DEFAULT_CONFIG), sdk=sdk, clock=clock), sdk, clock

    def test_search_opens_field_service_and_requests_documentation(self):
        client, sdk, _ = self.client([field_response(catalogue_row())])
        result = client.field_search("  commodity option strike  ")
        session = sdk.sessions[0]
        self.assertEqual(session.service_name, "//blp/apiflds")
        self.assertEqual(session.service_lookups, ["//blp/apiflds"])
        self.assertEqual(session.operation, "FieldSearchRequest")
        self.assertEqual(session.request.values, {
            "searchSpec": "commodity option strike", "returnFieldDocumentation": True,
        })
        self.assertEqual(session.correlation, 2)
        self.assertEqual(result["service"], "//blp/apiflds")
        self.assertEqual(result["operation"], "FieldSearchRequest")
        self.assertTrue(result["complete"])
        self.assertTrue(result["response_received"])
        self.assertTrue(session.closed)
        self.assertIsNotNone(datetime.fromisoformat(result["retrieved_at"]).tzinfo)

    def test_info_deduplicates_ids_and_preserves_complete_metadata(self):
        row = catalogue_row("TEST_PREMIUM", overrides=[{"id": "TEST_DATE"}],
                            property=[{"id": "fieldoverridable", "value": True}],
                            categoryName=["Analysis"], ftype="Price")
        client, sdk, _ = self.client([field_response(row)])
        result = client.field_info(["TEST_PREMIUM", "AA123", "TEST_PREMIUM"])
        self.assertEqual(sdk.sessions[0].operation, "FieldInfoRequest")
        self.assertEqual(sdk.sessions[0].request.values, {
            "id": ["TEST_PREMIUM", "AA123"], "returnFieldDocumentation": True,
        })
        self.assertEqual(result["operation"], "FieldInfoRequest")
        self.assertEqual(result["fields"], [row])
        self.assertTrue(result["complete"])
        self.assertTrue(sdk.sessions[0].closed)

    def test_partial_and_final_rows_merge_ignoring_unrelated_final_and_failure(self):
        rows = [catalogue_row("TEST_FIRST"), catalogue_row("TEST_SECOND")]
        events = [
            field_response(catalogue_row("UNRELATED"), correlation=900),
            fixtures.Event(fixtures.Event.REQUEST_STATUS,
                           fixtures.Message("RequestFailure", {"message": "Other request"}, correlation=900)),
            field_response(rows[0], kind=fixtures.Event.PARTIAL_RESPONSE),
            field_response(rows[1]),
        ]
        client, sdk, _ = self.client(events)
        result = client.field_search("strike")
        self.assertEqual(result["fields"], rows)
        self.assertEqual(result["received_count"], 2)
        self.assertTrue(result["complete"])
        self.assertFalse(result["errors"])
        self.assertTrue(sdk.sessions[0].closed)

    def test_field_error_retains_source_details_and_fails_completion(self):
        error = {"source": "synthetic", "code": 12, "category": "BAD_FLD",
                 "subcategory": "INVALID_FIELD", "message": "Unknown field"}
        row = {"id": "TEST_INVALID", "fieldError": error}
        client, sdk, _ = self.client([field_response(catalogue_row(), row)])
        result = client.field_info(["TEST_STRIKE", "TEST_INVALID"])
        self.assertFalse(result["complete"])
        self.assertTrue(result["response_received"])
        self.assertEqual(result["fields"][1], row)
        self.assertEqual(result["error_details"], [{"kind": "fieldError", "response": row}])
        self.assertIn("TEST_INVALID: BAD_FLD: INVALID_FIELD: Unknown field", result["errors"])
        self.assertTrue(sdk.sessions[0].closed)

    def test_field_search_error_and_request_failure_are_reported(self):
        cases = [
            (field_response(fieldSearchError={"category": "BAD_ARGS", "message": "Bad search"}), "Bad search"),
            (fixtures.Event(fixtures.Event.REQUEST_STATUS, fixtures.Message(
                "RequestFailure", {"category": "NOT_ENTITLED", "message": "Access denied"})), "Access denied"),
        ]
        for event, expected in cases:
            with self.subTest(expected=expected):
                client, sdk, _ = self.client([event])
                result = client.field_search("strike")
                self.assertFalse(result["complete"])
                self.assertIn(expected, " ".join(result["errors"]))
                self.assertTrue(sdk.sessions[0].closed)

    def test_catalogue_request_errors_preserve_raw_source_and_code(self):
        error = {"source": "synthetic-catalogue", "code": 731, "category": "BAD_ARGS",
                 "subcategory": "INVALID_SEARCH", "message": "Invalid search fixture"}
        cases = [
            (field_response(fieldSearchError=error), "fieldSearchError", error, True),
            (field_response(responseError=error), "responseError", error, True),
            (fixtures.Event(fixtures.Event.REQUEST_STATUS, fixtures.Message(
                "RequestFailure", {"reason": error})), "RequestFailure", {"reason": error}, False),
        ]
        for event, kind, expected, response_received in cases:
            with self.subTest(kind=kind):
                client, sdk, _ = self.client([event])
                result = client.field_search("strike")
                self.assertEqual(result["error_details"], [{"kind": kind, "response": expected}])
                self.assertFalse(result["complete"])
                self.assertEqual(result["response_received"], response_received)
                self.assertTrue(sdk.sessions[0].closed)

    def test_reference_security_and_field_errors_preserve_raw_evidence(self):
        security_error = {"source": "synthetic-security", "code": 811, "category": "BAD_SEC",
                          "subcategory": "INVALID_SECURITY", "message": "Unknown security fixture"}
        exception = {"fieldId": "TEST_STRIKE", "errorInfo": {
            "source": "synthetic-field", "code": 922, "category": "BAD_FLD",
            "subcategory": "NOT_APPLICABLE_TO_REF_DATA", "message": "Inapplicable field fixture",
        }}
        events = [fixtures.response({}, securityError=security_error, fieldExceptions=[exception])]
        client, sdk, _ = self.client(events)
        result = client.reference_data(["BOP1 Comdty"], ["TEST_STRIKE"])
        self.assertEqual(result["error_details"], [
            {"kind": "securityError", "security": "BOP1 Comdty", "response": security_error},
            {"kind": "fieldException", "security": "BOP1 Comdty", "response": exception},
        ])
        self.assertFalse(result["complete"])
        self.assertTrue(result["response_received"])
        self.assertIn("NOT_APPLICABLE_TO_REF_DATA", result["securities"]["BOP1 Comdty"]["field_errors"]["TEST_STRIKE"])
        self.assertTrue(sdk.sessions[0].closed)

    def test_reference_request_errors_preserve_raw_evidence(self):
        error = {"source": "synthetic-refdata", "code": 633, "category": "BAD_ARGS",
                 "subcategory": "INVALID_OVERRIDE", "message": "Invalid override fixture"}
        cases = [
            (fixtures.Event(fixtures.Event.RESPONSE, fixtures.Message(
                "ReferenceDataResponse", {"responseError": error})), "responseError", error, True),
            (fixtures.Event(fixtures.Event.REQUEST_STATUS, fixtures.Message(
                "RequestFailure", {"reason": error})), "RequestFailure", {"reason": error}, False),
        ]
        for event, kind, expected, response_received in cases:
            with self.subTest(kind=kind):
                client, sdk, _ = self.client([event])
                result = client.reference_data(["BOP1 Comdty"], ["TEST_STRIKE"])
                self.assertEqual(result["error_details"], [{"kind": kind, "response": expected}])
                self.assertFalse(result["complete"])
                self.assertEqual(result["response_received"], response_received)
                self.assertTrue(sdk.sessions[0].closed)

    def test_result_cap_counts_every_row_and_signals_truncation(self):
        client, sdk, _ = self.client([
            field_response(catalogue_row("TEST_FIRST"), kind=fixtures.Event.PARTIAL_RESPONSE),
            field_response(catalogue_row("TEST_SECOND"), catalogue_row("TEST_THIRD")),
        ])
        result = client.field_search("strike", max_results=2)
        self.assertEqual([row["id"] for row in result["fields"]], ["TEST_FIRST", "TEST_SECOND"])
        self.assertEqual(result["received_count"], 3)
        self.assertTrue(result["truncated"])
        self.assertIn("capped", " ".join(result["warnings"]))
        self.assertTrue(sdk.sessions[0].closed)

    def test_exact_cap_does_not_signal_truncation(self):
        client, _, _ = self.client([field_response(catalogue_row())])
        result = client.field_search("strike", max_results=1)
        self.assertEqual(result["received_count"], 1)
        self.assertFalse(result["truncated"])
        self.assertFalse(result["warnings"])

    def test_empty_final_response_is_distinguishable_from_no_response(self):
        client, sdk, _ = self.client([field_response()])
        result = client.field_search("no matching synthetic fields")
        self.assertTrue(result["response_received"])
        self.assertTrue(result["complete"])
        self.assertEqual(result["fields"], [])
        self.assertEqual(result["received_count"], 0)
        self.assertTrue(sdk.sessions[0].closed)

    def test_capped_field_error_still_prevents_success(self):
        error_row = {"id": "TEST_INVALID", "fieldError": {"message": "Unknown field"}}
        client, _, _ = self.client([field_response(catalogue_row(), error_row)])
        result = client.field_search("strike", max_results=1)
        self.assertTrue(result["truncated"])
        self.assertEqual(result["received_count"], 2)
        self.assertFalse(result["complete"])
        self.assertIn("TEST_INVALID: Unknown field", result["errors"])
        self.assertEqual(result["error_details"], [{"kind": "fieldError", "response": error_row}])

    def test_capped_field_error_evidence_is_bounded_to_100_rows(self):
        rows = [{"id": f"TEST_INVALID_{index}", "fieldError": {
            "source": "synthetic", "code": index, "message": "Unknown field fixture",
        }} for index in range(105)]
        client, _, _ = self.client([field_response(*rows)])
        result = client.field_search("strike", max_results=1)
        self.assertEqual(result["received_count"], 105)
        self.assertTrue(result["truncated"])
        self.assertEqual(len(result["errors"]), 100)
        self.assertEqual(result["error_details"], [
            {"kind": "fieldError", "response": row} for row in rows[:100]
        ])
        self.assertFalse(result["complete"])

    def test_timeout_retains_partial_results_and_closes(self):
        config = copy.deepcopy(DEFAULT_CONFIG)
        config["request_timeout_ms"] = 25
        row = catalogue_row()
        client, sdk, clock = self.client([
            field_response(row, kind=fixtures.Event.PARTIAL_RESPONSE),
        ], config)
        result = client.field_search("strike")
        self.assertFalse(result["complete"])
        self.assertEqual(result["fields"], [row])
        self.assertFalse(result["response_received"])
        self.assertIn("timed out", " ".join(result["errors"]))
        self.assertLess(clock.value, .030)
        self.assertTrue(sdk.sessions[0].closed)

    def test_disconnect_retains_partial_results_and_closes(self):
        for kind in ("SessionTerminated", "SessionConnectionDown"):
            with self.subTest(kind=kind):
                row = catalogue_row()
                client, sdk, _ = self.client([
                    field_response(row, kind=fixtures.Event.PARTIAL_RESPONSE),
                    fixtures.Event(fixtures.Event.SESSION_STATUS,
                                   fixtures.Message(kind, {"message": "Disconnected"}, correlation=None)),
                ])
                result = client.field_info(["TEST_STRIKE"])
                self.assertFalse(result["complete"])
                self.assertEqual(result["fields"], [row])
                self.assertIn(kind, " ".join(result["errors"]))
                self.assertTrue(sdk.sessions[0].closed)

    def test_invalid_inputs_do_not_create_sessions(self):
        calls = [
            ("field_search", (query,), {}) for query in (None, 1, "", "   ", "x" * 129)
        ] + [
            ("field_search", ("strike",), {"max_results": maximum})
            for maximum in (True, 0, -1, 101, 2.5, "2")
        ] + [
            ("field_info", (fields,), {})
            for fields in (None, "PX_LAST", [], [""], [None], ["FIELD WITH SPACE"], ["X"] * 101)
        ] + [
            (method, ("strike" if method == "field_search" else ["TEST_STRIKE"],), {"timeout_ms": timeout})
            for method in ("field_search", "field_info") for timeout in (True, 0, -1, 1.5, "5")
        ]
        for method, args, kwargs in calls:
            with self.subTest(method=method, args=args, kwargs=kwargs):
                client, sdk, _ = self.client()
                result = getattr(client, method)(*args, **kwargs)
                self.assertFalse(result["complete"])
                self.assertTrue(result["errors"])
                self.assertEqual(sdk.sessions, [])

    def test_timeout_override_bounds_startup_service_and_request(self):
        for method in ("field_search", "field_info"):
            for stage in ("startup", "service", "request"):
                with self.subTest(method=method, stage=stage):
                    options = {stage: False} if stage != "request" else {}
                    client, sdk, clock = self.client(**options)
                    argument = "strike" if method == "field_search" else ["TEST_STRIKE"]
                    result = getattr(client, method)(argument, timeout_ms=15)
                    self.assertFalse(result["complete"])
                    self.assertIn("timed out", " ".join(result["errors"]))
                    self.assertLessEqual(clock.value, .016)
                    self.assertTrue(sdk.sessions[0].closed)

    def test_timeout_override_cannot_extend_configured_budget(self):
        config = copy.deepcopy(DEFAULT_CONFIG)
        config["total_timeout_ms"] = 12
        client, sdk, clock = self.client(config=config, startup=False)
        result = client.field_search("strike", timeout_ms=500)
        self.assertFalse(result["complete"])
        self.assertLessEqual(clock.value, .013)
        self.assertTrue(sdk.sessions[0].closed)

    def test_send_failure_still_closes_session(self):
        client, sdk, _ = self.client(send_error="Synthetic send failure")
        result = client.field_info(["TEST_STRIKE"])
        self.assertFalse(result["complete"])
        self.assertIn("Synthetic send failure", result["errors"])
        self.assertTrue(sdk.sessions[0].closed)


if __name__ == "__main__":
    unittest.main()
