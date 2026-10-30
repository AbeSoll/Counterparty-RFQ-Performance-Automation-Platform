"""SDK-free regression tests: deadlines, Bloomberg errors and domain mapping."""
import copy
import json
import os
import tempfile
import unittest
from datetime import datetime, time, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from bbg_client import BloombergClient, DEFAULT_CONFIG, load_bloomberg_config
from bbg_extractor import BloombergBOPExtractor


class Clock:
    def __init__(self):
        self.value = 0

    def __call__(self):
        return self.value


class Options:
    DAPI = 1

    def __init__(self):
        self.values = {}

    def __getattr__(self, name):
        return lambda value: self.values.__setitem__(name, value)


class Message:
    def __init__(self, kind, payload=None, correlation=2):
        self.kind = kind
        self.payload = payload or {}
        self.correlation = correlation

    def messageType(self):
        return self.kind

    def correlationIds(self):
        return [] if self.correlation is None else [self.correlation]

    def asElement(self):
        return self

    def toPy(self):
        return self.payload


class Event:
    RESPONSE, PARTIAL_RESPONSE, REQUEST_STATUS, SESSION_STATUS, SERVICE_STATUS, TIMEOUT = range(6)

    def __init__(self, kind, *messages):
        self.kind = kind
        self.messages = messages

    def eventType(self):
        return self.kind

    def __iter__(self):
        return iter(self.messages)


class Request:
    def __init__(self):
        self.values = {}
        self.overrides = []

    def append(self, name, value):
        self.values.setdefault(name, []).append(value)

    def getElement(self, name):
        assert name == "overrides"
        return self

    def appendElement(self):
        row = {}
        self.overrides.append(row)
        return SimpleNamespace(setElement=lambda key, value: row.__setitem__(key, value))


class FakeSDK:
    SessionOptions = Options
    CorrelationId = int
    Event = Event

    def __init__(self, clock, events, *, startup=True, service=True, start_result=True, send_error=None):
        self.clock = clock
        self.events = list(events)
        self.startup = startup
        self.service = service
        self.start_result = start_result
        self.send_error = send_error
        self.sessions = []

    def Session(self, options):
        sdk = self

        class Session:
            def __init__(self):
                self.options = options
                self.request = Request()
                self.closed = False
                self.waits = []

            def startAsync(self):
                if sdk.startup:
                    sdk.events.insert(0, Event(Event.SESSION_STATUS, Message("SessionStarted", correlation=None)))
                return sdk.start_result

            def openServiceAsync(self, name, correlationId):
                self.service_name = name
                if sdk.service:
                    sdk.events.insert(0, Event(Event.SERVICE_STATUS, Message("ServiceOpened", correlation=correlationId)))

            def nextEvent(self, timeout):
                self.waits.append(timeout)
                if sdk.events:
                    sdk.clock.value += 0.001
                    return sdk.events.pop(0)
                sdk.clock.value += timeout / 1000
                return Event(Event.TIMEOUT)

            def getService(self, name):
                return SimpleNamespace(createRequest=lambda request_type: self.request)

            def sendRequest(self, request, correlationId):
                self.correlation = correlationId
                if sdk.send_error:
                    raise RuntimeError(sdk.send_error)

            def stopAsync(self):
                self.closed = True
                return True

        session = Session()
        self.sessions.append(session)
        return session


def response(fields, *, kind=Event.RESPONSE, security="BOP1 Comdty", correlation=2, **extra):
    return Event(kind, Message("ReferenceDataResponse", {"securityData": [
        {"security": security, "fieldData": fields, **extra}
    ]}, correlation=correlation))


def verified_config():
    config = copy.deepcopy(DEFAULT_CONFIG)
    config.update(premium_unit="USD/bbl", valuation_timezone="Asia/Kuala_Lumpur", verified=True,
                  verification_note="Test fixture only; no live Bloomberg validation.")
    config["field_map"] = {"premium": "TEST_PREMIUM", "atm_strike": "TEST_ATM", "lower_strike": "TEST_LOWER",
                           "swap_ref": "TEST_SWAP", "valuation_at": "TEST_VALUATION"}
    return config


class TestBloombergClient(unittest.TestCase):
    def setup_client(self, events, config=None, **kwargs):
        clock = Clock()
        sdk = FakeSDK(clock, events, **kwargs)
        client = BloombergClient(config or copy.deepcopy(DEFAULT_CONFIG), sdk=sdk, clock=clock)
        return client, sdk, clock

    def test_partial_responses_merge_and_ignore_unrelated_correlation(self):
        client, sdk, _ = self.setup_client([
            response({"PREMIUM": 99}, correlation=400),
            response({"PREMIUM": 0}, kind=Event.PARTIAL_RESPONSE),
            response({"VALUATION": time(16, 30)}),
        ])
        result = client.reference_data(["BOP1 Comdty"], ["PREMIUM", "VALUATION"], {"TEST_DATE": "20260907"})
        self.assertTrue(result["complete"])
        self.assertEqual(result["securities"]["BOP1 Comdty"]["fields"], {"PREMIUM": 0, "VALUATION": "16:30:00"})
        self.assertEqual(sdk.sessions[0].request.overrides, [{"fieldId": "TEST_DATE", "value": "20260907"}])
        self.assertEqual(sdk.sessions[0].correlation, 2)
        self.assertTrue(sdk.sessions[0].closed)
        self.assertEqual(sdk.sessions[0].options.values["setClientMode"], Options.DAPI)
        self.assertEqual(sdk.sessions[0].options.values["setNumStartAttempts"], 1)

    def test_request_timeout_preserves_partial_data_and_closes(self):
        config = copy.deepcopy(DEFAULT_CONFIG)
        config["request_timeout_ms"] = 25
        client, sdk, clock = self.setup_client([response({"PREMIUM": 3}, kind=Event.PARTIAL_RESPONSE)], config)
        result = client.reference_data(["BOP1 Comdty"], ["PREMIUM"])
        self.assertFalse(result["complete"])
        self.assertEqual(result["securities"]["BOP1 Comdty"]["fields"]["PREMIUM"], 3)
        self.assertIn("timed out", " ".join(result["errors"]))
        self.assertLess(clock.value, .05)
        self.assertTrue(sdk.sessions[0].closed)

    def test_overall_deadline_bounds_startup_and_service(self):
        for stage in ("startup", "service"):
            with self.subTest(stage=stage):
                config = copy.deepcopy(DEFAULT_CONFIG)
                config["total_timeout_ms"] = 15
                client, sdk, clock = self.setup_client([], config, **{stage: False})
                result = client.check_connection()
                self.assertFalse(result["connected"])
                self.assertIn("timed out", result["reason"])
                self.assertLessEqual(clock.value, .016)
                self.assertTrue(sdk.sessions[0].closed)

    def test_security_and_field_errors_are_visible(self):
        events = [response({}, securityError={"message": "Unknown security"},
                           fieldExceptions=[{"fieldId": "PREMIUM", "errorInfo": {"category": "NOT_ENTITLED", "message": "Access denied"}}])]
        client, sdk, _ = self.setup_client(events)
        result = client.reference_data(["BOP1 Comdty"], ["PREMIUM"])
        self.assertFalse(result["complete"])
        self.assertIn("Unknown security", " ".join(result["errors"]))
        self.assertIn("NOT_ENTITLED", " ".join(result["errors"]))
        self.assertTrue(sdk.sessions[0].closed)

    def test_top_level_error_request_failure_and_disconnect(self):
        failures = [
            Event(Event.RESPONSE, Message("ReferenceDataResponse", {"responseError": {"message": "Bad override"}})),
            Event(Event.REQUEST_STATUS, Message("RequestFailure", {"reason": "Invalid request"})),
            Event(Event.SESSION_STATUS, Message("SessionTerminated", correlation=None)),
        ]
        for event in failures:
            with self.subTest(kind=event.kind):
                client, sdk, _ = self.setup_client([event])
                result = client.reference_data(["BOP1 Comdty"], ["PREMIUM"])
                self.assertFalse(result["complete"])
                self.assertTrue(result["errors"])
                self.assertTrue(sdk.sessions[0].closed)

    def test_send_exception_and_start_failure_cleanup(self):
        for kwargs in ({"send_error": "Request construction failed"}, {"start_result": False}):
            client, sdk, _ = self.setup_client([], **kwargs)
            result = client.reference_data(["BOP1 Comdty"], ["PREMIUM"])
            self.assertFalse(result["complete"])
            self.assertTrue(result["errors"])
            self.assertTrue(sdk.sessions[0].closed)

    def test_absent_sdk_is_actionable(self):
        with patch("bbg_client.blpapi", None):
            result = BloombergClient(copy.deepcopy(DEFAULT_CONFIG)).check_connection()
        self.assertFalse(result["available"])
        self.assertFalse(result["connected"])
        self.assertIn("not installed", result["reason"])


class TestBloombergMapping(unittest.TestCase):
    def fetch(self, fields, config=None, **kwargs):
        settings = config or verified_config()
        clock = Clock()
        sdk = FakeSDK(clock, [response(fields, **kwargs)])
        client = BloombergClient(settings, sdk=sdk, clock=clock)
        extractor = BloombergBOPExtractor(config=settings, client=client)
        return extractor.extract_from_api({"Jan27|-5": "BOP1"}, expected_keys=["Jan27|-5"])

    def valid_fields(self):
        return {"TEST_PREMIUM": 0, "TEST_ATM": 0, "TEST_LOWER": -5, "TEST_SWAP": 0,
                "TEST_VALUATION": datetime(2026, 9, 7, 16, 30, tzinfo=timezone.utc)}

    def test_preserves_zero_source_values_and_provenance(self):
        result = self.fetch(self.valid_fields())
        self.assertTrue(result["complete"])
        row = result["benchmarks"]["Jan27|-5"]
        self.assertEqual((row["premium"], row["atm_strike"], row["swap_ref"]), (0, 0, 0))
        self.assertEqual(row["timestamp"], "2026-09-07T16:30:00+00:00")
        self.assertEqual(row["provenance"]["raw_values"]["TEST_PREMIUM"], 0)
        self.assertEqual(row["provenance"]["premium_unit"], "USD/bbl")

    def test_missing_values_are_never_derived(self):
        fields = self.valid_fields()
        for key in ("TEST_LOWER", "TEST_SWAP", "TEST_VALUATION"):
            fields.pop(key)
        result = self.fetch(fields)
        row = result["benchmarks"]["Jan27|-5"]
        self.assertFalse(result["complete"])
        self.assertEqual((row["lower_strike"], row["swap_ref"], row["timestamp"]), ("", "", ""))

    def test_default_mapping_diagnostic_data_is_unverified(self):
        result = self.fetch({"FXOPT_PREMIUM": 4, "FXOPT_STRIKE": 70, "FXOPT_FORWARD": 70,
                             "FXOPT_VALUATION_TIME": "16:30:00"}, config=copy.deepcopy(DEFAULT_CONFIG))
        self.assertTrue(result["success"])
        self.assertFalse(result["mapping_ready"])
        self.assertFalse(result["complete"])
        self.assertEqual(result["benchmarks"]["Jan27|-5"]["lower_strike"], "")

    def test_verification_requires_units_and_timezone(self):
        for key, value in (("verified", False), ("premium_unit", "percent"), ("valuation_timezone", "")):
            with self.subTest(key=key):
                config = verified_config()
                config[key] = value
                result = self.fetch(self.valid_fields(), config=config)
                self.assertFalse(result["complete"])
                self.assertFalse(result["mapping_ready"])
                self.assertEqual(result["benchmarks"]["Jan27|-5"]["validation_status"], "unverified")

    def test_config_without_descriptive_note_can_fetch_verified_values(self):
        config = verified_config()
        config.pop('verification_note')
        result = self.fetch(self.valid_fields(), config=config)
        self.assertTrue(result['complete'], result)
        self.assertNotIn('verification_note', result['benchmarks']['Jan27|-5']['provenance'])

    def test_nonfinite_values_wrong_width_and_bad_clock_are_incomplete(self):
        for key, value in (("TEST_PREMIUM", float("nan")), ("TEST_SWAP", float("inf")),
                           ("TEST_PREMIUM", True), ("TEST_LOWER", -10),
                           ("TEST_VALUATION", "25:30:00"), ("TEST_VALUATION", "1234")):
            with self.subTest(key=key, value=value):
                fields = self.valid_fields()
                fields[key] = value
                result = self.fetch(fields)
                self.assertFalse(result["complete"])
                self.assertEqual(result["benchmarks"]["Jan27|-5"]["validation_status"], "incomplete")
                json.dumps(result, allow_nan=False)

    def test_invalid_config_blocks_requests_and_does_not_fallback(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "bbg.json"
            path.write_text("broken JSON", encoding="utf-8")
            with patch.dict(os.environ, {"RFQ_BLOOMBERG_CONFIG": str(path)}):
                extractor = BloombergBOPExtractor()
                result = extractor.extract_from_api({"Jan27|-5": "BOP1"})
        self.assertFalse(result["configuration_valid"])
        self.assertFalse(result["success"])
        self.assertIn("Cannot read", " ".join(result["errors"]))

    def test_config_loader_rejects_unsafe_deadlines_and_malformed_mapping(self):
        for config in ({"connect_timeout_ms": 0}, {"total_timeout_ms": True}, {"port": -1},
                       {"field_map": {"premium": "X"}}, {"host": "other-pc"},
                       {"overrides": {"X": float("inf")}}):
            self.assertTrue(load_bloomberg_config(config)[1])

    def test_batch_timeout_settings_load_without_changing_mapping_verification(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / 'bloomberg.json'
            path.write_text(json.dumps({'request_timeout_ms': 60000, 'total_timeout_ms': 90000}), encoding='utf-8')
            with patch.dict(os.environ, {'RFQ_BLOOMBERG_CONFIG': str(path)}):
                config, errors = load_bloomberg_config()
        self.assertEqual(errors, [])
        self.assertEqual(config['request_timeout_ms'], 60000)
        self.assertEqual(config['total_timeout_ms'], 90000)
        self.assertEqual(config['host'], '127.0.0.1')
        self.assertFalse(config['verified'])
        self.assertEqual(config['field_map'], DEFAULT_CONFIG['field_map'])

    def test_batch_defaults_match_release_example_and_preserve_explicit_limits(self):
        example = json.loads((Path(__file__).resolve().parents[1] / 'config/bloomberg.example.json').read_text())
        defaults, errors = load_bloomberg_config({})
        self.assertEqual(errors, [])
        for key in ('request_timeout_ms', 'total_timeout_ms'):
            self.assertEqual(defaults[key], example[key])
        explicit, errors = load_bloomberg_config({'request_timeout_ms': 25000, 'total_timeout_ms': 40000})
        self.assertEqual(errors, [])
        self.assertEqual(explicit['request_timeout_ms'], 25000)
        self.assertEqual(explicit['total_timeout_ms'], 40000)


class TestBloombergPasteRegressions(unittest.TestCase):
    def setUp(self):
        self.extractor = BloombergBOPExtractor(config={})

    def test_single_row_preserves_blanks_and_precision(self):
        result = self.extractor.parse_raw_bop_input("Jan27\t-5\t74.25123\t69.25123\t\t74.25234\t\tBOP1", expected_keys=["Jan27|-5"])
        row = result["benchmarks"]["Jan27|-5"]
        self.assertEqual(result["source"], "TABLE_PASTE")
        self.assertEqual(row["premium"], "")
        self.assertEqual(row["swap_ref"], 74.25234)
        self.assertEqual(row["timestamp"], "")
        self.assertFalse(result["complete"])

    def test_exact_band_matching_and_unknown_structure_no_reassignment(self):
        result = self.extractor.parse_raw_bop_input("Jan27\t-10\t70\t60\t2\t70\t16:30:00\tBOP1", active_tenors=["Jan27"], active_bands=["-1", "-10"])
        self.assertIn("Jan27|-10", result["benchmarks"])
        self.assertNotIn("Jan27|-1", result["benchmarks"])
        wrong = self.extractor.parse_raw_bop_input("Feb27\t-10\t70\t60\t2\t70\t16:30:00\tBOP1", expected_keys=["Jan27|-5"])
        self.assertFalse(wrong["success"])
        self.assertFalse(wrong["benchmarks"])

    def test_bop_ids_never_get_a_fabricated_timestamp(self):
        result = self.extractor.parse_raw_bop_input("BOP1, BOP2", expected_keys=["Jan27|-5", "Jan27|-10"])
        self.assertFalse(result["complete"])
        self.assertEqual(result["benchmarks"]["Jan27|-5"]["timestamp"], "")
        self.assertEqual(result["benchmarks"]["Jan27|-10"]["premium"], "")

    def test_labelled_ids_match_exact_structure_and_duplicates_do_not_shift(self):
        result = self.extractor.parse_raw_bop_input("Jan27 -10: BOP2\nJan27 -1: BOP1", expected_keys=["Jan27|-1", "Jan27|-10"])
        self.assertEqual(result["benchmarks"]["Jan27|-10"]["bop_id"], "BOP2")
        self.assertEqual(result["benchmarks"]["Jan27|-1"]["bop_id"], "BOP1")
        wrong = self.extractor.parse_raw_bop_input("Feb27 -10: BOP2", expected_keys=["Jan27|-5"])
        self.assertFalse(wrong["success"])
        duplicate = self.extractor.parse_raw_bop_input("BOP1,BOP1,BOP2", expected_keys=["Jan27|-5", "Jan27|-10"])
        self.assertFalse(duplicate["success"])
        self.assertIn("ambiguous", duplicate["error"])


if __name__ == "__main__":
    unittest.main()
