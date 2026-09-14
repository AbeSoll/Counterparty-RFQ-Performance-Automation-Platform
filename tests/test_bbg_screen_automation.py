"""Pure contract tests for Bloomberg screen-automation job/result files."""
from __future__ import annotations

import ast
import copy
import json
import unittest
from pathlib import Path

from rfq_platform.application.screen_automation import (
    SOURCE,
    ScreenAutomationValidationError,
    create_screen_automation_job,
    screen_result_to_benchmark_result,
    table_paste_text,
    validate_screen_automation_result,
)


PAIRS = [
    {"tenor": "Jan27", "band": "-5"},
    {"tenor": "Feb27", "band": "-10"},
]
TOKEN = "abcdefghijklmnopqrstuvwxyz_123456"


def make_job(**changes):
    values = {
        "session_id": "20260910-01",
        "rfq_date": "2026-09-10",
        "expected_revision_id": "revision-7",
        "expected_row_version": 3,
        "tenor_band_pairs": PAIRS,
        "job_token": TOKEN,
        "generated_at": "2026-09-10T08:00:00Z",
    }
    values.update(changes)
    return create_screen_automation_job(**values)


def make_row(tenor, band, **changes):
    width = abs(float(band))
    upper = 75.0 if tenor == "Jan27" else 74.0
    values = {
        "tenor": tenor,
        "band": band,
        "status": "ok",
        "source": SOURCE,
        "upper_strike": f"{upper:.3f}",
        "upper_avg_vol": "32.50",
        "lower_strike": f"{upper - width:.3f}",
        "lower_avg_vol": "33.10",
        "premium": "2.5400" if tenor == "Jan27" else "3.9100",
        "swap_ref": f"{upper:.3f}",
        "valuation_time": "16:30:00",
        "captured_at": "2026-09-10T08:30:01Z",
        "bop_id": "BOP9901" if tenor == "Jan27" else "BOP9902",
        "screenshot": f"screenshots/{tenor}_{band}.png",
        "raw_values": {
            "upper": f"USD {upper:.3f}",
            "premium": "2.5400 USD/bbl" if tenor == "Jan27" else "3.9100 USD/bbl",
            "clipboard": ["unchanged", 0],
        },
    }
    values.update(changes)
    return values


def make_payload(job, rows=None, **changes):
    values = {
        "schema_version": 1,
        "job_id": job["job_id"],
        "job_token": job["job_token"],
        "source": SOURCE,
        "completed_at": "2026-09-10T08:31:00Z",
        "context": dict(job["context"]),
        "revision_tokens": dict(job["revision_tokens"]),
        "rows": rows if rows is not None else [make_row("Jan27", "-5"), make_row("Feb27", "-10")],
    }
    values.update(changes)
    return values


class ScreenAutomationJobTests(unittest.TestCase):
    def test_job_is_unique_json_serializable_immutable_and_keeps_sparse_pairs(self):
        first = make_job()
        second = make_job()

        self.assertNotEqual(first["job_id"], second["job_id"])
        self.assertRegex(first["job_id"], r"^bbg-screen-[0-9a-f]{32}$")
        self.assertEqual(first["generated_at"], "2026-09-10T08:00:00Z")
        self.assertEqual(first["source"], SOURCE)
        self.assertFalse(first["save_deal"])
        self.assertEqual(first["tenors"], ("Jan27", "Feb27"))
        self.assertEqual(first["bands"], ("-5", "-10"))
        self.assertEqual(
            [(row["key"], row["width"]) for row in first["structures"]],
            [("Jan27|-5", 5.0), ("Feb27|-10", 10.0)],
        )
        self.assertNotIn("Jan27|-10", [row["key"] for row in first["structures"]])
        self.assertEqual(json.loads(json.dumps(first))["context"]["expected_row_version"], 3)

        with self.assertRaises(TypeError):
            first["source"] = "OTHER"
        with self.assertRaises(TypeError):
            first["context"]["session_id"] = "other"
        with self.assertRaises(TypeError):
            first["structures"][0]["width"] = 99
        with self.assertRaises(AttributeError):
            first["tenors"].append("Mar27")

    def test_job_accepts_new_session_revision_and_no_transport_token(self):
        job = make_job(expected_revision_id=None, expected_row_version=0, job_token=None)
        self.assertIsNone(job["revision_tokens"]["expected_revision_id"])
        self.assertIsNone(job["job_token"])

    def test_invalid_job_inputs_fail_before_a_job_is_created(self):
        invalid = [
            {"session_id": ""},
            {"rfq_date": "10/09/2026"},
            {"expected_revision_id": ""},
            {"expected_row_version": -1},
            {"expected_row_version": True},
            {"tenor_band_pairs": []},
            {"tenor_band_pairs": [{"tenor": "Jan27", "band": "0"}]},
            {"tenor_band_pairs": [{"tenor": "Jan27", "band": "NaN"}]},
            {"tenor_band_pairs": [PAIRS[0], dict(PAIRS[0])]},
            {"tenor_band_pairs": [{"tenor": "Jan\t27", "band": "-5"}]},
            {"job_token": "too-short"},
            {"job_token": "x" * 19 + "+"},
            {"generated_at": "2026-09-10T08:00:00"},
        ]
        for changes in invalid:
            with self.subTest(changes=changes), self.assertRaises(ScreenAutomationValidationError):
                make_job(**changes)


class ScreenAutomationResultTests(unittest.TestCase):
    def setUp(self):
        self.job = make_job()

    def test_valid_result_preserves_raw_capture_evidence_and_uses_job_order(self):
        rows = [make_row("Feb27", "-10"), make_row("Jan27", "-5")]
        original = copy.deepcopy(rows)
        validated = validate_screen_automation_result(self.job, make_payload(self.job, rows))

        self.assertEqual(rows, original)
        self.assertEqual([row["tenor"] for row in validated["rows"]], ["Jan27", "Feb27"])
        jan = validated["rows"][0]
        self.assertEqual(jan["upper_strike"], "75.000")
        self.assertEqual(jan["raw_values"], original[1]["raw_values"])
        self.assertIsNot(jan["raw_values"], rows[1]["raw_values"])
        self.assertEqual(jan["captured_at"], "2026-09-10T08:30:01Z")
        self.assertEqual(jan["valuation_time"], "16:30:00")
        self.assertEqual(jan["screenshot"], "screenshots/Jan27_-5.png")
        self.assertEqual(validated["validation_status"], "validated_for_preview")

        self.assertEqual(
            table_paste_text(validated),
            "Jan27\t-5\t75.000\t70.000\t2.5400\t75.000\t16:30:00\tBOP9901\n"
            "Feb27\t-10\t74.000\t64.000\t3.9100\t74.000\t16:30:00\tBOP9902",
        )

    def test_json_roundtripped_job_and_payload_validate(self):
        job = json.loads(json.dumps(self.job))
        payload = json.loads(json.dumps(make_payload(self.job)))
        validated = validate_screen_automation_result(job, payload)
        self.assertEqual(len(validated["rows"]), 2)

    def test_result_must_match_job_source_token_and_revision_context(self):
        mutations = {
            "schema": lambda p: p.update(schema_version=2),
            "source": lambda p: p.update(source="TABLE_PASTE"),
            "job_id": lambda p: p.update(job_id="bbg-screen-" + "0" * 32),
            "job_token": lambda p: p.update(job_token="z" * 24),
            "context": lambda p: p["context"].update(expected_row_version=4),
            "revision_tokens": lambda p: p["revision_tokens"].update(expected_revision_id="revision-8"),
        }
        for label, mutate in mutations.items():
            payload = make_payload(self.job)
            mutate(payload)
            with self.subTest(label=label), self.assertRaises(ScreenAutomationValidationError):
                validate_screen_automation_result(self.job, payload)

    def test_duplicate_unexpected_missing_or_non_ok_rows_are_rejected(self):
        cases = {
            "duplicate": [make_row("Jan27", "-5"), make_row("Jan27", "-5"), make_row("Feb27", "-10")],
            "unexpected": [make_row("Jan27", "-5"), make_row("Mar27", "-10")],
            "missing": [make_row("Jan27", "-5")],
            "failed": [make_row("Jan27", "-5", status="error"), make_row("Feb27", "-10")],
        }
        for label, rows in cases.items():
            with self.subTest(label=label), self.assertRaises(ScreenAutomationValidationError):
                validate_screen_automation_result(self.job, make_payload(self.job, rows))

    def test_missing_invalid_nonfinite_and_nonpositive_values_never_become_zero(self):
        bad_values = (
            None, "", 0, -1, "NaN", "Infinity", float("nan"), float("inf"),
            True, "not-a-number", "1e10000", "1e-10000",
        )
        for field in ("upper_strike", "lower_strike", "premium", "swap_ref"):
            for value in bad_values:
                rows = [make_row("Jan27", "-5", **{field: value}), make_row("Feb27", "-10")]
                with self.subTest(field=field, value=repr(value)), self.assertRaises(ScreenAutomationValidationError):
                    validate_screen_automation_result(self.job, make_payload(self.job, rows))

    def test_width_tolerance_is_exactly_one_thousandth(self):
        accepted = [make_row("Jan27", "-5", lower_strike="69.999"), make_row("Feb27", "-10")]
        self.assertEqual(
            validate_screen_automation_result(self.job, make_payload(self.job, accepted))["rows"][0]["lower_strike"],
            "69.999",
        )
        rejected = [make_row("Jan27", "-5", lower_strike="69.9989"), make_row("Feb27", "-10")]
        with self.assertRaisesRegex(ScreenAutomationValidationError, "within 0.001"):
            validate_screen_automation_result(self.job, make_payload(self.job, rejected))

    def test_upper_strike_must_match_final_swap_for_atm_structure(self):
        rows = [make_row("Jan27", "-5", swap_ref="75.010"), make_row("Feb27", "-10")]
        with self.assertRaisesRegex(ScreenAutomationValidationError, "upper strike must match"):
            validate_screen_automation_result(self.job, make_payload(self.job, rows))

    def test_unsafe_screenshot_references_are_rejected(self):
        invalid = (
            "../Jan27.png",
            "screenshots/../Jan27.png",
            "/screenshots/Jan27.png",
            r"C:\screenshots\Jan27.png",
            r"\\server\share\Jan27.png",
            "https://example.test/Jan27.png",
        )
        for screenshot in invalid:
            rows = [make_row("Jan27", "-5", screenshot=screenshot), make_row("Feb27", "-10")]
            with self.subTest(screenshot=screenshot), self.assertRaises(ScreenAutomationValidationError):
                validate_screen_automation_result(self.job, make_payload(self.job, rows))

    def test_invalid_evidence_fields_are_rejected(self):
        changes = (
            {"captured_at": "2026-09-10T08:30:01"},
            {"valuation_time": "25:61:00"},
            {"valuation_time": "2026-09-10"},
            {"bop_id": "NOT-A-BOP"},
            {"raw_values": []},
            {"source": "BLPAPI"},
            {"width": 10},
        )
        for change in changes:
            rows = [make_row("Jan27", "-5", **change), make_row("Feb27", "-10")]
            with self.subTest(change=change), self.assertRaises(ScreenAutomationValidationError):
                validate_screen_automation_result(self.job, make_payload(self.job, rows))

    def test_capture_only_result_may_leave_bop_id_blank(self):
        rows = [make_row("Jan27", "-5", bop_id=""), make_row("Feb27", "-10", bop_id=None)]
        validated = validate_screen_automation_result(self.job, make_payload(self.job, rows))
        self.assertEqual([row["bop_id"] for row in validated["rows"]], ["", ""])
        self.assertTrue(table_paste_text(validated).splitlines()[0].endswith("\t"))

    def test_table_paste_requires_a_validated_result(self):
        with self.assertRaises(ScreenAutomationValidationError):
            table_paste_text(make_payload(self.job))


class ScreenAutomationBenchmarkResultTests(unittest.TestCase):
    def test_preview_conversion_retains_evidence_and_normalizes_clock_with_rfq_date(self):
        job = make_job()
        validated = validate_screen_automation_result(job, make_payload(job))
        result = screen_result_to_benchmark_result(validated)

        self.assertTrue(result["success"])
        self.assertTrue(result["complete"])
        self.assertEqual(result["source"], SOURCE)
        self.assertEqual(result["revision_tokens"], dict(job["revision_tokens"]))
        row = result["benchmarks"]["Jan27|-5"]
        self.assertEqual(row["atm_strike"], 75.0)
        self.assertEqual(row["upper_avg_vol"], 32.5)
        self.assertEqual(row["lower_strike"], 70.0)
        self.assertEqual(row["lower_avg_vol"], 33.1)
        self.assertEqual(row["premium"], 2.54)
        self.assertEqual(row["swap_ref"], 75.0)
        self.assertEqual(row["timestamp"], "16:30:00")
        self.assertEqual(row["valuation_at"], "2026-09-10T16:30:00+08:00")
        self.assertEqual(row["source"], SOURCE)
        self.assertEqual(row["validation_status"], "ready")
        self.assertEqual(row["validation_errors"], [])
        self.assertEqual(row["provenance"]["job_id"], job["job_id"])
        self.assertEqual(row["provenance"]["captured_at"], "2026-09-10T08:30:01Z")
        self.assertEqual(row["provenance"]["valuation_at"], "16:30:00")
        self.assertEqual(row["provenance"]["normalized_valuation_at"], row["valuation_at"])
        self.assertFalse(row["provenance"]["mapping_verified"])
        self.assertEqual(row["provenance"]["capture_method"], "clipboard_and_screen")
        self.assertIn("operator review", " ".join(result["warnings"]))

    def test_full_timestamp_is_normalized_and_must_land_on_job_rfq_date_in_myt(self):
        job = make_job()
        rows = [
            make_row("Jan27", "-5", valuation_time="2026-09-10T08:30:00Z"),
            make_row("Feb27", "-10", valuation_time="2026-09-10T08:30:00Z"),
        ]
        validated = validate_screen_automation_result(job, make_payload(job, rows))
        row = screen_result_to_benchmark_result(validated)["benchmarks"]["Jan27|-5"]
        self.assertEqual(row["valuation_at"], "2026-09-10T16:30:00+08:00")

        stale_rows = [
            make_row("Jan27", "-5", valuation_time="2026-09-09T08:30:00Z"),
            make_row("Feb27", "-10", valuation_time="2026-09-09T08:30:00Z"),
        ]
        stale = validate_screen_automation_result(job, make_payload(job, stale_rows))
        with self.assertRaisesRegex(ScreenAutomationValidationError, "RFQ date"):
            screen_result_to_benchmark_result(stale)

    def test_hh_mm_valuation_time_is_normalized_to_hh_mm_ss(self):
        job = make_job()
        rows = [
            make_row("Jan27", "-5", valuation_time="09:37"),
            make_row("Feb27", "-10", valuation_time="17:31"),
        ]
        validated = validate_screen_automation_result(job, make_payload(job, rows))
        self.assertEqual(validated["rows"][0]["valuation_time"], "09:37:00")
        self.assertEqual(validated["rows"][1]["valuation_time"], "17:31:00")
        benchmarks = screen_result_to_benchmark_result(validated)["benchmarks"]
        self.assertEqual(benchmarks["Jan27|-5"]["timestamp"], "09:37:00")
        self.assertEqual(benchmarks["Jan27|-5"]["valuation_at"], "2026-09-10T09:37:00+08:00")

    def test_application_contract_has_no_filesystem_or_web_adapter_imports(self):
        path = Path(__file__).resolve().parents[1] / "rfq_platform" / "application" / "screen_automation.py"
        tree = ast.parse(path.read_text(encoding="utf-8"))
        imported = {
            (node.module or "").split(".", 1)[0]
            if isinstance(node, ast.ImportFrom) else node.names[0].name.split(".", 1)[0]
            for node in ast.walk(tree)
            if isinstance(node, (ast.Import, ast.ImportFrom))
        }
        self.assertTrue({"os", "pathlib", "shutil", "sqlite3", "web_app", "bbg_ovml_bot"}.isdisjoint(imported))


if __name__ == "__main__":
    unittest.main()
