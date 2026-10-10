"""GUI-free regression tests for the Bloomberg OVML screen adapter."""
from __future__ import annotations

import json
import hashlib
import io
import os
import tempfile
import unittest
from pathlib import Path
from contextlib import redirect_stdout
from types import SimpleNamespace
from unittest import mock
from unittest.mock import patch

import bbg_ovml_bot as bot
from rfq_platform.application.screen_automation import validate_screen_automation_result


def job_payload(*, tenor="Jan27", band="-10", width=10.0):
    return {
        "schema_version": 1,
        "job_id": "bbg-screen-" + ("a" * 32),
        "job_token": "safe_job_token_1234567890",
        "source": "SCREEN_AUTOMATION",
        "generated_at": "2026-09-10T01:00:00Z",
        "context": {
            "session_id": "20260910-01",
            "rfq_date": "2026-09-10",
            "expected_revision_id": "rev-1",
            "expected_row_version": 4,
        },
        "revision_tokens": {
            "session_id": "20260910-01",
            "expected_revision_id": "rev-1",
            "expected_row_version": 4,
        },
        "tenor_band_pairs": [{"tenor": tenor, "band": band}],
        "tenors": [tenor],
        "bands": [band],
        "structures": [{"key": f"{tenor}|{band}", "tenor": tenor, "band": band, "width": width}],
    }


def coordinates():
    return {
        "strip_date_start": [1, 1],
        "strip_period_count": [5, 5],
        "strip_date_end": [2, 2],
        "upper_strike": [3, 3],
        "upper_avg_vol": [14, 14],
        "lower_strike": [4, 4],
        "lower_avg_vol": [15, 15],
        "calc_button": [6, 6],
        "avg_price_premium": [7, 7],
        "swap_price_value": [8, 8],
        "valuation_time": [9, 9],
        "save_tab": [10, 10],
        "save_deal_button": [11, 11],
        "bop_id_field": [12, 12],
        "close_save_dialog": [13, 13],
    }


class FakeController:
    def __init__(self, values=None, failures=None, screenshot_bytes=b"\x89PNG\r\n\x1a\nfake"):
        self.values = {
            (14, 14): "32.5%",
            (15, 15): "33.1%",
            **(values or {}),
        }
        self.failures = set(failures or ())
        self.typed = []
        self.clicked = []
        self.waited = []
        self.screenshots = []
        self.screenshot_bytes = screenshot_bytes
        self.hotkey_installed = False
        self.hotkey_removed = False
        self.actions = []

    def install_stop_hotkey(self):
        self.hotkey_installed = True

    def remove_stop_hotkey(self):
        self.hotkey_removed = True

    def type_field(self, coord, value):
        self.typed.append((tuple(coord), value))
        self.actions.append(("type", tuple(coord), value))
        self.values[tuple(coord)] = value


    def click(self, coord, **_kwargs):
        self.clicked.append(tuple(coord))
        self.actions.append(("click", tuple(coord)))

    def wait(self, seconds):
        self.waited.append(seconds)
        self.actions.append(("wait", seconds))

    def copy_field(self, coord, **_kwargs):
        key = tuple(coord)
        self.actions.append(("copy", key))
        if key in self.failures:
            raise bot.CaptureError("stale clipboard")
        return self.values[key]

    def screenshot(self, path):
        path = Path(path)
        self.screenshots.append(path)
        self.actions.append(("screenshot", path.name))
        if self.screenshot_bytes is not None:
            path.write_bytes(self.screenshot_bytes)


class JobValidationTests(unittest.TestCase):
    def test_standard_tenors_become_explicit_screen_dates(self):
        self.assertEqual(bot.tenor_to_screen_dates("Jan27"), ("010127", "013127"))
        self.assertEqual(bot.tenor_to_screen_dates("Feb28"), ("020128", "022928"))
        self.assertEqual(bot.tenor_to_screen_dates("Q227"), ("040127", "063027"))
        self.assertEqual(bot.tenor_to_screen_inputs("Jan27"), ("010127", 1, "013127"))
        self.assertEqual(bot.tenor_to_screen_inputs("Q127"), ("010127", 3, "033127"))

    def test_half_year_and_calendar_aliases_use_complete_monthly_strips(self):
        cases = {
            "H127": ("010127", 6, "063027"),
            "1H'27": ("010127", 6, "063027"),
            "H22028": ("070128", 6, "123128"),
            "2H-28": ("070128", 6, "123128"),
            "CAL'27": ("010127", 12, "123127"),
        }
        for tenor, expected in cases.items():
            with self.subTest(tenor=tenor):
                self.assertEqual(bot.tenor_to_screen_inputs(tenor), expected)
                self.assertEqual(bot.validate_job(job_payload(tenor=tenor))["structures"][0]["strip_period_count"], expected[1])

    def test_unknown_tenor_and_inconsistent_width_are_rejected(self):
        with self.assertRaisesRegex(bot.JobValidationError, "Unsupported tenor"):
            bot.validate_job(job_payload(tenor="Summer27"))
        with self.assertRaisesRegex(bot.JobValidationError, "width does not match"):
            bot.validate_job(job_payload(width=5.0))

    def test_structures_are_sorted_in_canonical_business_order(self):
        raw_pairs = [
            {"tenor": "Jan27", "band": "-5"},
            {"tenor": "Jan27", "band": "-8"},
            {"tenor": "Feb27", "band": "-5"},
            {"tenor": "Mar27", "band": "-5"},
            {"tenor": "Feb27", "band": "-8"},
            {"tenor": "Q127", "band": "-8"},
            {"tenor": "Mar27", "band": "-8"},
            {"tenor": "Q127", "band": "-5"},
        ]
        structures = [
            {"key": f"{p['tenor']}|{p['band']}", "tenor": p["tenor"], "band": p["band"], "width": abs(float(p["band"]))}
            for p in raw_pairs
        ]
        payload = job_payload()
        payload["tenor_band_pairs"] = raw_pairs
        payload["structures"] = structures
        payload["tenors"] = list(dict.fromkeys(p["tenor"] for p in raw_pairs))
        payload["bands"] = list(dict.fromkeys(p["band"] for p in raw_pairs))

        validated = bot.validate_job(payload)
        expected_keys = [
            "Jan27|-5", "Jan27|-8", "Feb27|-5", "Feb27|-8",
            "Mar27|-5", "Mar27|-8", "Q127|-5", "Q127|-8",
        ]
        self.assertEqual([s["key"] for s in validated["structures"]], expected_keys)
        self.assertEqual([f"{p['tenor']}|{p['band']}" for p in validated["tenor_band_pairs"]], expected_keys)


    def test_downloaded_job_requires_server_token(self):
        payload = job_payload()
        payload["job_token"] = ""
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "job.json"
            path.write_text(json.dumps(payload), encoding="utf-8")
            with self.assertRaisesRegex(bot.JobValidationError, "job_token is required"):
                bot.load_job(path)

    def test_failed_numeric_parse_is_missing_while_real_zero_is_retained(self):
        self.assertIsNone(bot.extract_number(""))
        self.assertIsNone(bot.extract_number("N/A"))
        self.assertEqual(bot.extract_number("0.000 P"), 0.0)
        self.assertEqual(bot.extract_number("(1,234.50)"), -1234.5)

    def test_extract_valuation_time_supports_hh_mm(self):
        self.assertEqual(bot.extract_valuation_time("09:37"), "09:37:00")
        self.assertEqual(bot.extract_valuation_time("17:31"), "17:31:00")
        self.assertEqual(bot.extract_valuation_time("17:31:45"), "17:31:45")
        self.assertEqual(bot.extract_valuation_time("Valuation Date: 08/11/26 17:31"), "17:31:00")
        self.assertEqual(bot.extract_valuation_time("2026-08-11T17:31:00Z"), "2026-08-11T17:31:00Z")
        self.assertEqual(bot.extract_valuation_time("invalid"), "")

    def test_old_coordinate_schema_requires_recalibration(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "coords.json"
            path.write_text(json.dumps({"upper_strike": [10, 10]}), encoding="utf-8")
            with self.assertRaisesRegex(bot.JobValidationError, "older screen layout"):
                bot.load_coordinates(path)

    def test_get_current_user_tag_strips_domain_and_sanitizes(self):
        with mock.patch.dict(os.environ, {"USERNAME": "petronas\\ahmadsolehin.asmadi"}):
            self.assertEqual(bot.get_current_user_tag(), "ahmadsolehin.asmadi")
        with mock.patch.dict(os.environ, {"USERNAME": "DOMAIN/john.doe"}):
            self.assertEqual(bot.get_current_user_tag(), "john.doe")
        with mock.patch.dict(os.environ, {"USERNAME": "Special User (Test)!"}):
            self.assertEqual(bot.get_current_user_tag(), "special_user_test")

    def test_resolve_coords_file_per_user_and_fallback(self):
        with tempfile.TemporaryDirectory() as temporary:
            temp_config = Path(temporary)
            original_config = bot.CONFIG_DIR
            original_coords = bot.COORDS_FILE
            try:
                bot.CONFIG_DIR = temp_config
                bot.COORDS_FILE = temp_config / "ovml_coords.json"

                with mock.patch.dict(os.environ, {"USERNAME": "petronas\\ahmadsolehin.asmadi"}):
                    # When writing (calibrate), defaults to per-user file
                    write_path = bot.resolve_coords_file(for_write=True)
                    self.assertEqual(write_path.name, "ovml_coords_ahmadsolehin.asmadi.json")

                    # When reading and neither user file nor legacy exists, defaults to user file
                    read_path = bot.resolve_coords_file(for_write=False)
                    self.assertEqual(read_path.name, "ovml_coords_ahmadsolehin.asmadi.json")

                    # If legacy ovml_coords.json exists, falls back to it
                    bot.COORDS_FILE.write_text("{}", encoding="utf-8")
                    self.assertEqual(bot.resolve_coords_file(for_write=False), bot.COORDS_FILE)

                    # Once user-specific file exists, prioritzes user-specific file
                    user_file = temp_config / "ovml_coords_ahmadsolehin.asmadi.json"
                    user_file.write_text("{}", encoding="utf-8")
                    self.assertEqual(bot.resolve_coords_file(for_write=False), user_file)

                    # Explicit path always overrides
                    custom = temp_config / "custom.json"
                    self.assertEqual(bot.resolve_coords_file(custom), custom)
            finally:
                bot.CONFIG_DIR = original_config
                bot.COORDS_FILE = original_coords


class JobExecutionTests(unittest.TestCase):
    def test_half_year_and_cal_capture_set_count_before_deriving_atm(self):
        for tenor, date_start, count in [("H127", "010127", "6"), ("H227", "070127", "6"), ("Cal27", "010127", "12")]:
            with self.subTest(tenor=tenor), tempfile.TemporaryDirectory() as temporary:
                root = Path(temporary)
                controller = FakeController({(7, 7): "2.123456", (8, 8): "87.036", (9, 9): "17:30:00"})
                result = bot.execute_job(job_payload(tenor=tenor), job_path=root / "job.json",
                                         coords=coordinates(), controller=controller, output_root=root / "out")
                self.assertEqual(result["status"], "completed", result)
                self.assertEqual(controller.actions[:2], [("type", (1, 1), date_start), ("type", (5, 5), count)])
                self.assertEqual(result["rows"][0]["upper_strike"], 87.036)
                self.assertAlmostEqual(result["rows"][0]["lower_strike"], 77.036)
                self.assertNotIn((11, 11), controller.clicked)

    def test_live_run_preflights_coordinates_before_installing_hotkey(self):
        payload = job_payload()
        coords = coordinates()
        coords["lower_strike"] = [0, 0]
        controller = FakeController()
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            with self.assertRaisesRegex(bot.JobValidationError, "lower_strike"):
                bot.execute_job(
                    payload, job_path=root / "job.json", coords=coords,
                    controller=controller, output_root=root / "out",
                )
        self.assertFalse(controller.hotkey_installed)
        self.assertEqual(controller.typed, [])
        self.assertEqual(controller.clicked, [])

    def test_run_job_dry_run_cli_needs_no_gui(self):
        payload = job_payload()
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            job_path = root / "job.json"
            job_path.write_text(json.dumps(payload), encoding="utf-8")
            with redirect_stdout(io.StringIO()):
                code = bot.main([
                    "run-job", str(job_path), "--dry-run", "--output-root", str(root / "out")
                ])
            results = list((root / "out").glob("*/result.json"))
        self.assertEqual(code, 0)
        self.assertEqual(len(results), 1)

    def test_execute_job_dry_run_rows_are_sorted_canonically(self):
        raw_pairs = [
            {"tenor": "Mar27", "band": "-5"},
            {"tenor": "Jan27", "band": "-8"},
            {"tenor": "Feb27", "band": "-5"},
            {"tenor": "Jan27", "band": "-5"},
        ]
        structures = [
            {"key": f"{p['tenor']}|{p['band']}", "tenor": p["tenor"], "band": p["band"], "width": abs(float(p["band"]))}
            for p in raw_pairs
        ]
        payload = job_payload()
        payload["tenor_band_pairs"] = raw_pairs
        payload["structures"] = structures
        payload["tenors"] = list(dict.fromkeys(p["tenor"] for p in raw_pairs))
        payload["bands"] = list(dict.fromkeys(p["band"] for p in raw_pairs))

        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            result = bot.execute_job(payload, job_path=root / "job.json", dry_run=True, output_root=root / "out")
            self.assertEqual(
                [r["key"] for r in result["rows"]],
                ["Jan27|-5", "Jan27|-8", "Feb27|-5", "Mar27|-5"],
            )


    def test_dry_run_writes_unique_non_market_results_without_gui(self):
        payload = job_payload()
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            job_path = root / "job.json"
            job_path.write_text(json.dumps(payload), encoding="utf-8")
            first = bot.execute_job(payload, job_path=job_path, dry_run=True, output_root=root / "out")
            second = bot.execute_job(payload, job_path=job_path, dry_run=True, output_root=root / "out")

            self.assertNotEqual(first["result_path"], second["result_path"])
            self.assertEqual(first["source"], "SCREEN_AUTOMATION")
            self.assertEqual(first["execution_mode"], "DRY_RUN")
            self.assertFalse(first["market_data_captured"])
            self.assertEqual(first["job_token"], payload["job_token"])
            row = first["rows"][0]
            self.assertEqual(row["status"], "dry_run")
            self.assertIsNone(row["premium"])
            self.assertEqual(row["bop_id"], "")
            self.assertEqual(row["screenshots"], {})
            saved = json.loads(Path(first["result_path"]).read_text(encoding="utf-8"))
            self.assertEqual(saved, first)
            self.assertEqual(list((root / "out").rglob("*.tmp")), [])

    def test_live_fake_produces_contract_compatible_evidence(self):
        payload = job_payload()
        payload["save_deal"] = True
        coords = coordinates()
        screenshot_bytes = b"synthetic screenshot evidence"
        controller = FakeController(
            {
                (3, 3): "87.036",
                (4, 4): "77.036",
                (7, 7): "3.430837 P",
                (8, 8): "87.036",
                (9, 9): "Valuation 09:30:00",
                (12, 12): "Saved as BOP002GNQJH",
            },
            screenshot_bytes=screenshot_bytes,
        )
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            result = bot.execute_job(
                payload,
                job_path=root / "job.json",
                coords=coords,
                controller=controller,
                output_root=root / "out",
            )

        self.assertEqual(result["status"], "completed")
        self.assertTrue(result["market_data_captured"])
        self.assertEqual(result["job_id"], payload["job_id"])
        self.assertEqual(result["revision_tokens"], payload["revision_tokens"])
        row = result["rows"][0]
        self.assertEqual(row["status"], "ok")
        self.assertEqual(row["upper_avg_vol"], 32.5)
        self.assertEqual(row["lower_avg_vol"], 33.1)
        self.assertEqual(row["valuation_time"], "09:30:00")
        self.assertEqual(row["bop_id"], "BOP002GNQJH")
        self.assertEqual(row["screenshot"], "")
        self.assertEqual(controller.screenshots, [])
        self.assertNotIn("screenshot_sha256", row["raw_values"])
        self.assertIn(((1, 1), "010127"), controller.typed)
        self.assertIn(((5, 5), "1"), controller.typed)
        self.assertFalse(any(coord == (2, 2) for coord, _ in controller.typed))
        self.assertIn(((3, 3), "87.036"), controller.typed)
        self.assertIn(((4, 4), "77.036"), controller.typed)
        self.assertEqual(controller.clicked.count((6, 6)), 2)
        self.assertTrue(controller.hotkey_installed)
        self.assertTrue(controller.hotkey_removed)
        validated = validate_screen_automation_result(payload, result)
        self.assertEqual(validated["validation_status"], "validated_for_preview")

    def test_downloaded_job_defaults_to_capture_only(self):
        payload = job_payload()
        coords = coordinates()
        controller = FakeController(
            {
                (3, 3): "87.036", (4, 4): "77.036", (7, 7): "3.430837 P",
                (8, 8): "87.036", (9, 9): "09:30:00",
            }
        )
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            result = bot.execute_job(
                payload, job_path=root / "job.json", coords=coords,
                controller=controller, output_root=root / "out",
            )
        row = result["rows"][0]
        self.assertEqual(row["status"], "ok")
        self.assertEqual(row["bop_id"], "")
        self.assertFalse(result["save_deal"])
        self.assertIn(((3, 3), "87.036"), controller.typed)
        self.assertIn(((4, 4), "77.036"), controller.typed)
        self.assertNotIn((10, 10), controller.clicked)
        self.assertNotIn((11, 11), controller.clicked)

    def test_quarter_sets_three_striplets_before_first_calculation(self):
        payload = job_payload(tenor="Q127")
        coords = coordinates()
        coords.pop("strip_date_end")
        controller = FakeController({
            (3, 3): "87.036", (4, 4): "77.036", (7, 7): "3.430837 P",
            (8, 8): "87.036", (9, 9): "09:30:00",
        })
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            result = bot.execute_job(
                payload, job_path=root / "job.json", coords=coords,
                controller=controller, output_root=root / "out",
            )
        self.assertEqual(result["rows"][0]["status"], "ok")
        expected_prefix = [
            ("type", (1, 1), "010127"),
            ("type", (5, 5), "3"),
            ("click", (6, 6)),
            ("wait", 3.0),
            ("copy", (8, 8)),
        ]
        non_screenshot_actions = [action for action in controller.actions if action[0] != "screenshot"]
        self.assertEqual(non_screenshot_actions[:5], expected_prefix)
        self.assertFalse(any(coord == (2, 2) for coord, _ in controller.typed))

    def test_same_tenor_skips_retyping_dates(self):
        raw_pairs = [
            {"tenor": "Jan27", "band": "-5"},
            {"tenor": "Jan27", "band": "-8"},
            {"tenor": "Feb27", "band": "-5"},
        ]
        structures = [
            {"key": f"{p['tenor']}|{p['band']}", "tenor": p["tenor"], "band": p["band"], "width": abs(float(p["band"]))}
            for p in raw_pairs
        ]
        payload = job_payload()
        payload["tenor_band_pairs"] = raw_pairs
        payload["structures"] = structures
        payload["tenors"] = ["Jan27", "Feb27"]
        payload["bands"] = ["-5", "-8"]

        coords = coordinates()
        controller = FakeController({
            (3, 3): "87.036", (4, 4): "82.036", (7, 7): "2.50 P",
            (8, 8): "87.036", (9, 9): "09:30:00",
        })
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            result = bot.execute_job(
                payload, job_path=root / "job.json", coords=coords,
                controller=controller, output_root=root / "out",
            )
        self.assertEqual(len(result["rows"]), 3)
        self.assertTrue(all(r["status"] == "ok" for r in result["rows"]))

        # Check typed dates: strip_date_start is coord (1, 1)
        # Jan27 typed once, Feb27 typed once. Total typed for (1, 1) should be exactly 2, not 3!
        date_start_types = [val for coord, val in controller.typed if coord == (1, 1)]
        self.assertEqual(date_start_types, ["010127", "020127"])

    def test_delivery_is_typed_once_at_start_and_not_in_structures(self):
        raw_pairs = [
            {"tenor": "Jan27", "band": "-5"},
            {"tenor": "Jan27", "band": "-8"},
            {"tenor": "Feb27", "band": "-5"},
        ]
        structures = [
            {"key": f"{p['tenor']}|{p['band']}", "tenor": p["tenor"], "band": p["band"], "width": abs(float(p["band"]))}
            for p in raw_pairs
        ]
        payload = job_payload()
        payload["tenor_band_pairs"] = raw_pairs
        payload["structures"] = structures
        payload["tenors"] = ["Jan27", "Feb27"]
        payload["bands"] = ["-5", "-8"]

        coords = coordinates()
        coords["delivery"] = [99, 99]
        controller = FakeController({
            (3, 3): "87.036", (4, 4): "82.036", (7, 7): "2.50 P",
            (8, 8): "87.036", (9, 9): "09:30:00",
        })
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            result = bot.execute_job(
                payload, job_path=root / "job.json", coords=coords,
                controller=controller, output_root=root / "out",
            )
        self.assertEqual(len(result["rows"]), 3)
        delivery_types = [val for coord, val in controller.typed if coord == (99, 99)]
        self.assertEqual(delivery_types, ["14"], "delivery should be typed exactly once at the beginning")



    def test_failed_clipboard_read_stays_missing_and_prevents_save(self):
        payload = job_payload()
        payload["save_deal"] = True
        coords = coordinates()
        controller = FakeController(
            {
                (3, 3): "87.036",
                (4, 4): "77.036",
                (8, 8): "87.036",
                (9, 9): "09:30:00",
            },
            failures={(7, 7)},
        )
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            result = bot.execute_job(
                payload,
                job_path=root / "job.json",
                coords=coords,
                controller=controller,
                output_root=root / "out",
            )
        row = result["rows"][0]
        self.assertEqual(row["status"], "partial")
        self.assertIsNone(row["premium"])
        self.assertEqual(row["bop_id"], "")
        self.assertIn("save_deal skipped", " ".join(row["errors"]))
        self.assertNotIn((10, 10), controller.clicked)
        self.assertNotIn((11, 11), controller.clicked)

    def test_final_swap_move_cannot_be_imported_as_atm(self):
        payload = job_payload()
        coords = coordinates()

        class MovingSwapController(FakeController):
            def __init__(self):
                super().__init__({
                    (3, 3): "87.036", (4, 4): "77.036", (7, 7): "3.430837 P",
                    (9, 9): "09:30:00",
                })
                self.swap_reads = iter(("87.036", "87.050"))

            def copy_field(self, coord, **kwargs):
                if tuple(coord) == (8, 8):
                    return next(self.swap_reads)
                return super().copy_field(coord, **kwargs)

        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            result = bot.execute_job(
                payload, job_path=root / "job.json", coords=coords,
                controller=MovingSwapController(), output_root=root / "out",
            )
        row = result["rows"][0]
        self.assertEqual(row["status"], "partial")
        self.assertIn("ATM mismatch", " ".join(row["errors"]))
        with self.assertRaisesRegex(Exception, "status must be ok"):
            validate_screen_automation_result(payload, result)

    def test_error_captures_error_screenshot_and_preserves_result(self):
        payload = job_payload()
        coords = coordinates()
        controller = FakeController(failures={(8, 8)})
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            result = bot.execute_job(
                payload,
                job_path=root / "job.json",
                coords=coords,
                controller=controller,
                output_root=root / "out",
            )
            self.assertTrue(Path(result["result_path"]).exists())
        row = result["rows"][0]
        self.assertEqual(row["status"], "error")
        self.assertEqual(controller.screenshots, [])
        self.assertIsNone(row["premium"])


class AtomicResultWriteTests(unittest.TestCase):
    def test_transient_windows_lock_retries_atomic_replace(self):
        real_replace = os.replace
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "result.json"
            path.write_text('{"status":"running"}', encoding="utf-8")
            attempts = []
            def replace(source, target):
                attempts.append(target)
                if len(attempts) < 3:
                    raise PermissionError("Transient scanner lock")
                real_replace(source, target)
            with patch.object(bot.os, 'name', 'nt'), patch.object(bot.os, 'replace', side_effect=replace), patch.object(bot.time, 'sleep') as sleep:
                bot._atomic_write_json(path, {"status": "completed"})
                self.assertEqual(sleep.call_count, 2)
            self.assertEqual(len(attempts), 3)
            self.assertEqual(json.loads(path.read_text(encoding="utf-8"))["status"], "completed")
            self.assertFalse(list(path.parent.glob("*.tmp")))

    def test_persistent_lock_preserves_previous_result_and_reports_failure(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "result.json"
            previous = '{"status":"running"}'
            path.write_text(previous, encoding="utf-8")
            with patch.object(bot.os, 'name', 'nt'), patch.object(bot.os, 'replace', side_effect=PermissionError("Persistent lock")) as replace, patch.object(bot.time, 'sleep'):
                with self.assertRaisesRegex(PermissionError, "Persistent lock"):
                    bot._atomic_write_json(path, {"status": "completed"})
                self.assertEqual(replace.call_count, 5)
            self.assertEqual(path.read_text(encoding="utf-8"), previous)
            self.assertFalse(list(path.parent.glob("*.tmp")))


class ClipboardFreshnessTests(unittest.TestCase):
    def test_desktop_controller_rejects_unchanged_sentinel(self):
        clipboard = SimpleNamespace(value="")
        fake_clipboard = SimpleNamespace(
            copy=lambda value: setattr(clipboard, "value", value),
            paste=lambda: clipboard.value,
        )
        fake_gui = SimpleNamespace(
            moveTo=lambda *_args, **_kwargs: None,
            doubleClick=lambda: None,
            click=lambda: None,
            hotkey=lambda *_args: None,
        )
        fake_keyboard = SimpleNamespace(add_hotkey=lambda *_args: 1, remove_hotkey=lambda *_args: None)
        with (
            patch.object(bot, "pyperclip", fake_clipboard),
            patch.object(bot, "pyautogui", fake_gui),
            patch.object(bot, "keyboard", fake_keyboard),
        ):
            controller = bot.DesktopController(sleep=lambda _seconds: None)
            with self.assertRaisesRegex(bot.CaptureError, "fresh value"):
                controller.copy_field([10, 20])




class DuplicateCoordinateTests(unittest.TestCase):
    def test_validate_required_coordinates_rejects_duplicates(self):
        coords = coordinates()
        coords["swap_price_value"] = coords["avg_price_premium"]
        with self.assertRaisesRegex(bot.JobValidationError, "Duplicate coordinate.*between required fields"):
            bot.validate_required_coordinates(coords)

    def test_status_reports_duplicate_coordinates(self):
        coords = coordinates()
        coords["strip_period_count"] = coords["strip_date_start"]
        with tempfile.TemporaryDirectory() as temporary:
            coords_file = Path(temporary) / "ovml_coords.json"
            coords_file.write_text(json.dumps(dict(schema_version=4, **coords)), encoding="utf-8")
            buf = io.StringIO()
            with redirect_stdout(buf):
                bot._status(coords_path=coords_file)
            output = buf.getvalue()
            self.assertIn("Duplicate coordinates detected", output)
            self.assertIn("'strip_date_start' and 'strip_period_count'", output)

if __name__ == "__main__":
    unittest.main()
