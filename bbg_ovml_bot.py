"""Bloomberg OVML screen harvester.

The bot drives a calibrated Bloomberg OVML screen, captures displayed values,
and writes an evidence result for later human review/import. It is not a
pricing engine and never substitutes zero when a screen read fails.

Commands kept for compatibility::

    python bbg_ovml_bot.py calibrate
    python bbg_ovml_bot.py structures
    python bbg_ovml_bot.py run
    python bbg_ovml_bot.py dry-run
    python bbg_ovml_bot.py status

Job-driven execution::

    python bbg_ovml_bot.py run-job path/to/job.json
    python bbg_ovml_bot.py run-job path/to/job.json --dry-run
"""
from __future__ import annotations

import argparse
import calendar
import getpass
import hashlib
import json
import math
import os
import re
import subprocess
import sys
import time
import uuid
from datetime import datetime, timezone, timedelta
from pathlib import Path
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence
from runtime_paths import runtime_default

try:  # These dependencies exist only on the Bloomberg desktop workstation.
    import pyautogui  # type: ignore
except ImportError:  # pragma: no cover - host dependent
    pyautogui = None

try:
    import pyperclip  # type: ignore
except ImportError:  # pragma: no cover - host dependent
    pyperclip = None

try:
    import keyboard  # type: ignore
except ImportError:  # pragma: no cover - host dependent
    keyboard = None

try:
    from PIL import ImageGrab  # type: ignore
except ImportError:  # pragma: no cover - host dependent
    ImageGrab = None


CONFIG_DIR = Path(os.environ['RFQ_OVML_CONFIG_DIR']) if os.environ.get('RFQ_OVML_CONFIG_DIR') else runtime_default('config', Path(__file__).resolve().parent / "config")
CONFIG_DIR.mkdir(parents=True, exist_ok=True)
COORDS_FILE = CONFIG_DIR / "ovml_coords.json"
STRUCTURES_FILE = CONFIG_DIR / "ovml_structures.json"
BOP_OUTPUT_FILE = CONFIG_DIR / "bop_harvest_latest.json"
RESULTS_DIR = CONFIG_DIR / "ovml-results"
PRICE_TOLERANCE = 0.001
COORDINATE_SCHEMA_VERSION = 4

if pyautogui is not None:  # pragma: no branch - depends on workstation
    pyautogui.PAUSE = 0.3
    pyautogui.FAILSAFE = True


DEFAULT_COORDS: Dict[str, Any] = {
    "schema_version": COORDINATE_SCHEMA_VERSION,
    "_description": "Bloomberg OVML screen coordinates. Run 'calibrate' on this laptop.",
    "delivery": [0, 0],
    "strip_date_start": [0, 0],
    "strip_period_count": [0, 0],
    "strip_date_end": [0, 0],
    "upper_strike": [0, 0],
    "upper_avg_vol": [0, 0],
    "lower_strike": [0, 0],
    "lower_avg_vol": [0, 0],
    "calc_button": [0, 0],
    "avg_price_premium": [0, 0],
    "swap_price_value": [0, 0],
    "valuation_time": [0, 0],
    "valuation_date": [0, 0],
    "save_tab": [0, 0],
    "save_deal_button": [0, 0],
    "bop_id_field": [0, 0],
    "save_confirm": [0, 0],
    "close_save_dialog": [0, 0],
}

SETUP_COORD_LABELS = {
    "delivery": "Delivery days (initial setup = 14, optional)",
}

CAPTURE_COORD_LABELS = {
    "strip_date_start": "Strip start date",
    "strip_period_count": "Strip period / number of monthly striplets",
    "upper_strike": "Leg 1 Buy Put - Avg Strike input/result",
    "upper_avg_vol": "Leg 1 Buy Put - Avg Vol (%)",
    "lower_strike": "Leg 2 Sell Put - Avg Strike input/result",
    "lower_avg_vol": "Leg 2 Sell Put - Avg Vol (%)",
    "calc_button": "Calc button",
    "avg_price_premium": "Results - Average Price (put-spread premium)",
    "swap_price_value": "Market Data - Wtd Swap Price",
    "valuation_time": "Source valuation time (or full date and time)",
}

OPTIONAL_CAPTURE_COORD_LABELS = {
    "valuation_date": "Source valuation date (required when the time field contains only a clock)",
}


SAVE_COORD_LABELS = {
    "save_tab": "Save tab",
    "save_deal_button": "Save Deal button",
    "bop_id_field": "BOP ID field",
    "save_confirm": "Confirm / OK button (optional)",
    "close_save_dialog": "Close save dialog / return to pricing",
}

COORD_LABELS = {**SETUP_COORD_LABELS, **CAPTURE_COORD_LABELS, **OPTIONAL_CAPTURE_COORD_LABELS, **SAVE_COORD_LABELS}


_SHOULD_STOP = False
_JOB_ID = re.compile(r"^bbg-screen-[0-9a-f]{32}$")
_STRUCTURE_KEY = re.compile(r"^[A-Za-z0-9_.:|+\-'’]{1,100}$")
_TOKEN = re.compile(r"^[A-Za-z0-9_-]{20,128}$")
_DATE_VALUE = re.compile(r"^(?:\d{6}|\d{8}|\d{2}/\d{2}/(?:\d{2}|\d{4}))$")


class JobValidationError(ValueError):
    """Raised when an unattended job cannot be executed safely."""


class CaptureError(RuntimeError):
    """Raised when the screen or clipboard does not provide fresh evidence."""


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def _on_esc() -> None:
    global _SHOULD_STOP
    _SHOULD_STOP = True
    print("\nESC pressed - stopping after preserving completed results.")


def _check_stop() -> None:
    if _SHOULD_STOP:
        raise KeyboardInterrupt("Bot stopped by user (ESC)")


def require_gui() -> None:
    missing = [
        name
        for name, module in (("pyautogui", pyautogui), ("pyperclip", pyperclip), ("keyboard", keyboard))
        if module is None
    ]
    if missing:
        raise RuntimeError(
            "Missing desktop dependencies: " + ", ".join(missing)
            + ". Install on the Bloomberg laptop with: pip install pyautogui pyperclip keyboard"
        )


def is_coordinate(value: Any) -> bool:
    return (
        isinstance(value, list)
        and len(value) == 2
        and all(isinstance(item, int) and not isinstance(item, bool) for item in value)
        and value != [0, 0]
    )


def get_current_user_tag() -> str:
    """Derive a safe user identifier for per-user coordinate profiles.
    
    Extracts the current Windows user, stripping domain prefixes like 'petronas\\'
    (e.g., 'petronas\\ahmadsolehin.asmadi' -> 'ahmadsolehin.asmadi').
    """
    raw_user = os.environ.get("USERNAME", "").strip()
    if not raw_user:
        try:
            raw_user = getpass.getuser().strip()
        except Exception:
            raw_user = ""
    if not raw_user:
        try:
            raw_user = subprocess.check_output("whoami", shell=True, text=True).strip()
        except Exception:
            raw_user = "default"

    if "\\" in raw_user:
        raw_user = raw_user.split("\\")[-1]
    elif "/" in raw_user:
        raw_user = raw_user.split("/")[-1]

    clean_tag = re.sub(r"[^A-Za-z0-9_.-]+", "_", raw_user).strip("._").lower()
    return clean_tag or "default"


def resolve_coords_file(explicit_path: Optional[Path] = None, *, for_write: bool = False) -> Path:
    """Resolve the coordinate profile path.
    
    If explicit_path is given, use it.
    When writing (e.g. calibrate):
      defaults to 'config/ovml_coords_<user>.json' so each user in OneDrive gets their own profile.
    When reading (e.g. run-job, status):
      checks 'config/ovml_coords_<user>.json' first.
      If it doesn't exist yet, falls back to legacy 'config/ovml_coords.json' if that exists.
      Otherwise returns the per-user profile path.
    """
    if explicit_path is not None:
        return explicit_path
    user_tag = get_current_user_tag()
    user_file = CONFIG_DIR / f"ovml_coords_{user_tag}.json"
    if for_write:
        return user_file
    if user_file.exists():
        return user_file
    if COORDS_FILE.exists():
        return COORDS_FILE
    return user_file


def load_coordinates(path: Optional[Path] = None) -> Dict[str, Any]:
    target_path = resolve_coords_file(path, for_write=False)
    if not target_path.exists():
        raise JobValidationError(
            f"Coordinate calibration not found: {target_path}. "
            "Run 'python bbg_ovml_bot.py calibrate' on this laptop."
        )
    try:
        raw = json.loads(target_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise JobValidationError(f"Cannot read coordinate calibration: {exc}") from exc
    if not isinstance(raw, dict):
        raise JobValidationError("Coordinate calibration must be a JSON object")
    if raw.get("schema_version") != COORDINATE_SCHEMA_VERSION:
        raise JobValidationError(
            "Coordinate calibration is from an older screen layout. "
            "Run 'python bbg_ovml_bot.py calibrate' again."
        )
    coords = dict(DEFAULT_COORDS)
    coords.update(raw)
    # Accept a calibration created by the first prototype.
    if not is_coordinate(coords.get("valuation_time")) and is_coordinate(raw.get("valuation_at")):
        coords["valuation_time"] = raw["valuation_at"]
    invalid = [name for name in COORD_LABELS if name in raw and raw[name] != [0, 0] and not is_coordinate(raw[name])]
    if invalid:
        raise JobValidationError("Invalid coordinate(s): " + ", ".join(invalid))
    return coords


def validate_required_coordinates(coords: Mapping[str, Any], *, save_deal: bool = False) -> None:
    """Fail before moving the cursor when a required screen target is missing."""
    required = list(CAPTURE_COORD_LABELS)
    if save_deal:
        required.extend(("save_tab", "save_deal_button", "bop_id_field"))
    missing = [name for name in required if not is_coordinate(coords.get(name))]
    if missing:
        raise JobValidationError(
            "Uncalibrated required coordinate(s): " + ", ".join(missing)
            + ". Run 'python bbg_ovml_bot.py calibrate' again."
        )
    seen = {}
    configured = required + [name for name in OPTIONAL_CAPTURE_COORD_LABELS if is_coordinate(coords.get(name))]
    for name in configured:
        pt = tuple(coords[name])
        if pt in seen:
            other = seen[pt]
            raise JobValidationError(
                f"Duplicate coordinate {list(pt)} between required fields '{other}' and '{name}'. "
                "Each field must have a distinct screen position. Run 'python bbg_ovml_bot.py calibrate' again."
            )
        seen[pt] = name


def calibrate(
    *,
    coords_path: Optional[Path] = None,
    include_save_deal: bool = False,
    include_setup: bool = True,
) -> Dict[str, Any]:
    """Capture coordinates interactively on the Bloomberg workstation."""
    require_gui()
    target_path = resolve_coords_file(coords_path, for_write=True)
    user_tag = get_current_user_tag()
    print("\nBLOOMBERG OVML COORDINATE CALIBRATION")
    print(f"Profile: {target_path.name} (user: {user_tag})")
    print("Open OVML, hover over each field, then press SPACE (or 's' to skip). Press ESC to stop.")
    coords: Dict[str, Any] = dict(DEFAULT_COORDS)
    if target_path.exists():
        try:
            saved = json.loads(target_path.read_text(encoding="utf-8"))
            if isinstance(saved, dict) and saved.get("schema_version") == COORDINATE_SCHEMA_VERSION:
                coords.update(saved)
        except (OSError, json.JSONDecodeError):
            pass
    elif COORDS_FILE.exists():
        try:
            saved = json.loads(COORDS_FILE.read_text(encoding="utf-8"))
            if isinstance(saved, dict) and saved.get("schema_version") == COORDINATE_SCHEMA_VERSION:
                coords.update(saved)
        except (OSError, json.JSONDecodeError):
            pass
    stopped = False
    labels = {}
    if include_setup:
        labels.update(SETUP_COORD_LABELS)
    labels.update(CAPTURE_COORD_LABELS)
    labels.update(OPTIONAL_CAPTURE_COORD_LABELS)
    if include_save_deal:
        labels.update(SAVE_COORD_LABELS)
    for field_key, label in labels.items():
        existing = coords.get(field_key, [0, 0])
        print(f"\n  {label}; current={existing}. Hover and press SPACE (or 's' to skip)...")
        try:
            skip_field = False
            while True:
                event = keyboard.read_event(suppress=False)
                if getattr(event, "event_type", None) != "down":
                    continue
                if event.name == "esc":
                    stopped = True
                    break
                if event.name == "space":
                    break
                if event.name == "s":
                    skip_field = True
                    break
            if stopped:
                break
            if skip_field:
                print(f"  skipped ({label})")
                continue
            x, y = pyautogui.position()
            duplicate_with = [
                k for k, v in coords.items()
                if k != field_key and is_coordinate(v) and v == [x, y]
            ]
            coords[field_key] = [x, y]
            print(f"  captured ({x}, {y})")
            if duplicate_with:
                print(f"  [!] WARNING: ({x}, {y}) is identical to '{duplicate_with[0]}'. Please ensure you hover directly over '{label}'.")
            while keyboard.is_pressed("space") or keyboard.is_pressed("s"):
                time.sleep(0.05)
            time.sleep(0.15)
        except KeyboardInterrupt:
            break
    _atomic_write_json(target_path, coords)
    print(f"Coordinates saved to {target_path}")
    if not STRUCTURES_FILE.exists():
        _atomic_write_json(STRUCTURES_FILE, build_default_structures())
    return coords



def build_default_structures(
    tenors: Optional[List[str]] = None, bands: Optional[List[str]] = None
) -> List[Dict[str, Any]]:
    """Build the legacy structure list; dates are explicit screen input values."""
    tenors = tenors or ["Jan27", "Feb27", "Mar27", "Q127"]
    bands = bands or ["-5", "-10"]
    tenor_dates = {
        "Jan27": ("010127", "013127"), "Feb27": ("020127", "022827"),
        "Mar27": ("030127", "033127"), "Q127": ("010127", "033127"),
        "Apr27": ("040127", "043027"), "May27": ("050127", "053127"),
        "Jun27": ("060127", "063027"), "Q227": ("040127", "063027"),
    }
    structures: List[Dict[str, Any]] = []
    for tenor in tenors:
        dates = tenor_dates.get(tenor)
        if not dates:
            print(f"No date mapping for tenor '{tenor}'; skipped.")
            continue
        for band in bands:
            try:
                width = abs(float(band))
            except (TypeError, ValueError):
                print(f"Invalid band '{band}'; skipped.")
                continue
            structures.append({
                "key": f"{tenor}|{band}", "tenor": tenor, "band": str(band),
                "width": width, "date_start": dates[0], "date_end": dates[1],
                "description": f"{tenor} ATM{band} Put Spread",
            })
    return structures


def _finite_number(value: Any, name: str, *, positive: bool = False) -> Optional[float]:
    if value is None or value == "":
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise JobValidationError(f"{name} must be a JSON number")
    number = float(value)
    if not math.isfinite(number) or (positive and number <= 0):
        qualifier = "positive and finite" if positive else "finite"
        raise JobValidationError(f"{name} must be {qualifier}")
    return number


def tenor_to_screen_inputs(tenor: str) -> tuple[str, int, str]:
    """Convert standard delivery tenors to monthly strip inputs."""
    compact = re.sub(r"[\s_'’\-]", "", tenor).title()
    month_names = {calendar.month_abbr[number].casefold(): number for number in range(1, 13)}
    month_match = re.fullmatch(r"([A-Za-z]{3})(\d{2}|\d{4})", compact)
    quarter_match = re.fullmatch(r"Q([1-4])(\d{2}|\d{4})", compact, re.IGNORECASE)
    half_match = re.fullmatch(r"(?:H([12])|([12])H)(\d{2}|\d{4})", compact, re.IGNORECASE)
    calendar_match = re.fullmatch(r"Cal(\d{2}|\d{4})", compact, re.IGNORECASE)
    month_match = re.fullmatch(r"([A-Za-z]{3})(\d{2}|\d{4})", compact)
    if quarter_match:
        quarter, year_text = int(quarter_match.group(1)), quarter_match.group(2)
        year = 2000 + int(year_text) if len(year_text) == 2 else int(year_text)
        start_month, end_month = 1 + ((quarter - 1) * 3), quarter * 3
        period_count = 3
    elif half_match:
        half, year_text = int(half_match.group(1) or half_match.group(2)), half_match.group(3)
        year = 2000 + int(year_text) if len(year_text) == 2 else int(year_text)
        start_month, end_month = (1, 6) if half == 1 else (7, 12)
        period_count = 6
    elif calendar_match:
        year_text = calendar_match.group(1)
        year = 2000 + int(year_text) if len(year_text) == 2 else int(year_text)
        start_month, end_month, period_count = 1, 12, 12
    elif month_match:
        month = month_names.get(month_match.group(1).casefold())
        year_text = month_match.group(2)
        if month is None:
            raise JobValidationError(f"Unsupported monthly tenor: {tenor}")
        year = 2000 + int(year_text) if len(year_text) == 2 else int(year_text)
        start_month, end_month = month, month
        period_count = 1
    else:
        raise JobValidationError(
            f"Unsupported tenor '{tenor}'. Use a month, quarter, half-year or Cal, for example Jan27, Q127, H127 or Cal27."
        )
    if not 2000 <= year <= 2099:
        raise JobValidationError(f"Unsupported tenor year in '{tenor}'")
    end_day = calendar.monthrange(year, end_month)[1]
    return (
        f"{start_month:02d}01{year % 100:02d}",
        period_count,
        f"{end_month:02d}{end_day:02d}{year % 100:02d}",
    )


def tenor_to_screen_dates(tenor: str) -> tuple[str, str]:
    """Compatibility helper returning only the two Bloomberg dates."""
    date_start, _, date_end = tenor_to_screen_inputs(tenor)
    return date_start, date_end


def _timestamp(value: Any, name: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise JobValidationError(f"{name} must be an ISO timestamp with a UTC offset")
    try:
        parsed = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    except ValueError:
        parsed = None
    if parsed is None or parsed.tzinfo is None or parsed.utcoffset() is None:
        raise JobValidationError(f"{name} must be an ISO timestamp with a UTC offset")
    return value.strip()


_MONTH_INDEX = {
    "jan": 0, "feb": 1, "mar": 2, "apr": 3, "may": 4, "jun": 5,
    "jul": 6, "aug": 7, "sep": 8, "oct": 9, "nov": 10, "dec": 11,
}


def tenor_sort_key(tenor: object) -> tuple:
    value = str(tenor or "").strip()
    month = re.match(r"^(Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)(\d{2}|\d{4})$", value, re.IGNORECASE)
    if month:
        yr = int(month.group(2))
        yr = 2000 + yr if yr < 100 else yr
        return (0, yr, 0, _MONTH_INDEX[month.group(1).lower()], value.lower())

    quarter = re.match(r"^Q([1-4])(\d{2}|\d{4})$", value, re.IGNORECASE)
    if quarter:
        yr = int(quarter.group(2))
        yr = 2000 + yr if yr < 100 else yr
        return (0, yr, 1, int(quarter.group(1)), value.lower())

    half = re.match(r"^(?:([12])H|H([12]))(?:[\s'’\-]*(\d{2}|\d{4}))?$", value, re.IGNORECASE)
    if half:
        h_num = int(half.group(1) or half.group(2))
        raw_yr = half.group(3)
        yr = int(raw_yr) if raw_yr else 0
        yr = 2000 + yr if (yr and yr < 100) else yr
        return (0, yr, 2, h_num, value.lower())

    cal = re.match(r"^(?:Cal|FY)(?:[\s'’\-]*(\d{2}|\d{4}))?$", value, re.IGNORECASE)
    if cal:
        raw_yr = cal.group(1)
        yr = int(raw_yr) if raw_yr else 0
        yr = 2000 + yr if (yr and yr < 100) else yr
        return (0, yr, 3, 0, value.lower())

    return (1, 999999, 0, 0, value.lower())


def band_sort_value(band: object) -> float:
    raw = str(band or "").strip()
    try:
        return abs(float(raw))
    except ValueError:
        return 999999.0


def structure_sort_key(item: Mapping[str, Any]) -> tuple:
    return (tenor_sort_key(item.get("tenor", "")), band_sort_value(item.get("band", "")), str(item.get("band", "")))


def validate_job(raw: Any, *, require_token: bool = False) -> Dict[str, Any]:
    """Validate and normalize a screen automation job without touching the GUI."""
    if isinstance(raw, dict) and raw.get('schema_version') == 2:
        from rfq_platform.application.flexible_benchmarks import validate_exact_job
        try:
            return validate_exact_job(raw, require_token=require_token)
        except (ValueError, TypeError, KeyError) as exc:
            raise JobValidationError(str(exc)) from exc
    if not isinstance(raw, dict):
        raise JobValidationError("Job must be a JSON object")
    if raw.get("schema_version") != 1:
        raise JobValidationError("schema_version must be 1")
    if raw.get("source") != "SCREEN_AUTOMATION":
        raise JobValidationError("Job source must be SCREEN_AUTOMATION")
    job_id = raw.get("job_id")
    if not isinstance(job_id, str) or not _JOB_ID.fullmatch(job_id):
        raise JobValidationError("job_id is invalid")
    job_token = raw.get("job_token", "")
    if not isinstance(job_token, str) or (job_token and not _TOKEN.fullmatch(job_token)):
        raise JobValidationError("job_token must be 20-128 URL-safe characters")
    if require_token and not job_token:
        raise JobValidationError("job_token is required for run-job imports")
    generated_at = _timestamp(raw.get("generated_at"), "generated_at")
    context = raw.get("context", {})
    revision_tokens = raw.get("revision_tokens", {})
    if not isinstance(context, dict) or not isinstance(revision_tokens, dict):
        raise JobValidationError("context must be a JSON object")
    try:
        json.dumps({"context": context, "revision_tokens": revision_tokens}, allow_nan=False)
    except (TypeError, ValueError) as exc:
        raise JobValidationError(f"Job context must contain JSON-safe values: {exc}") from exc
    structures = raw.get("structures")
    if not isinstance(structures, list) or not 1 <= len(structures) <= 100:
        raise JobValidationError("structures must contain between 1 and 100 rows")
    pairs = raw.get("tenor_band_pairs")
    if not isinstance(pairs, list) or len(pairs) != len(structures):
        raise JobValidationError("tenor_band_pairs must match structures")

    normalized: List[Dict[str, Any]] = []
    seen = set()
    normalized_pairs: List[Dict[str, str]] = []
    for index, (item, pair) in enumerate(zip(structures, pairs)):
        location = f"structures[{index}]"
        if not isinstance(item, dict) or not isinstance(pair, dict):
            raise JobValidationError(f"{location} and its tenor_band_pair must be objects")
        key = item.get("key")
        if not isinstance(key, str) or not _STRUCTURE_KEY.fullmatch(key.strip()):
            raise JobValidationError(f"{location}.key is invalid")
        key = key.strip()
        if key in seen:
            raise JobValidationError(f"Duplicate structure key: {key}")
        seen.add(key)
        tenor, band = item.get("tenor"), item.get("band")
        if not isinstance(tenor, str) or not tenor.strip():
            raise JobValidationError(f"{location}.tenor is required")
        if band is not None and not isinstance(band, (str, int, float)):
            raise JobValidationError(f"{location}.band must be a string or number")
        band_text = "" if band is None else str(band)
        expected_key = f"{tenor.strip()}|{band_text}"
        if key != expected_key or pair.get("tenor") != tenor or str(pair.get("band")) != band_text:
            raise JobValidationError(f"{location} identity does not match tenor_band_pairs")
        try:
            band_width = abs(float(band_text))
        except ValueError:
            raise JobValidationError(f"{location}.band must be numeric") from None
        if not math.isfinite(band_width) or band_width <= 0:
            raise JobValidationError(f"{location}.band must have a positive width")
        date_start, period_count, date_end = tenor_to_screen_inputs(tenor.strip())
        upper = _finite_number(item.get("upper_strike"), f"{location}.upper_strike", positive=True)
        lower = _finite_number(item.get("lower_strike"), f"{location}.lower_strike", positive=True)
        width = _finite_number(item.get("width"), f"{location}.width", positive=True)
        if width is None or abs(width - band_width) > 1e-6:
            raise JobValidationError(f"{location}.width does not match band")
        if upper is not None and lower is not None and upper <= lower:
            raise JobValidationError(f"{location}: upper_strike must exceed lower_strike")
        if upper is not None and lower is not None and width is not None:
            if abs((upper - lower) - width) > PRICE_TOLERANCE:
                raise JobValidationError(f"{location}: strikes and width are inconsistent")
        normalized.append({
            "key": key, "tenor": tenor.strip(), "band": band_text,
            "description": str(item.get("description") or key), "date_start": date_start,
            "strip_period_count": period_count, "date_end": date_end,
            "upper_strike": upper, "lower_strike": lower, "width": width,
        })
        normalized_pairs.append({"tenor": tenor.strip(), "band": band_text})

    normalized.sort(key=structure_sort_key)
    normalized_pairs = [{"tenor": s["tenor"], "band": s["band"]} for s in normalized]
    expected_tenors = list(dict.fromkeys(pair["tenor"] for pair in normalized_pairs))
    expected_bands = list(dict.fromkeys(pair["band"] for pair in normalized_pairs))
    raw_tenors = raw.get("tenors")
    raw_bands = raw.get("bands")
    if (raw_tenors != expected_tenors and sorted(raw_tenors or [], key=tenor_sort_key) != expected_tenors) or \
       (raw_bands != expected_bands and sorted(raw_bands or [], key=band_sort_value) != expected_bands and set(raw_bands or ()) != set(expected_bands)):
        raise JobValidationError("Job tenor/band metadata is inconsistent")

    revision_fields = ("session_id", "expected_revision_id", "expected_row_version")
    if any(context.get(name) != revision_tokens.get(name) for name in revision_fields):
        raise JobValidationError("Job revision context is inconsistent")

    # Server-downloaded jobs set this false. Creating a Bloomberg deal is an
    # external write and therefore must be explicit.
    save_deal = raw.get("save_deal", False)
    if not isinstance(save_deal, bool):
        raise JobValidationError("save_deal must be true or false")
    wait_seconds = raw.get("calc_wait_seconds", 3.0)
    save_wait_seconds = raw.get("save_wait_seconds", 3.0)
    for name, value in (("calc_wait_seconds", wait_seconds), ("save_wait_seconds", save_wait_seconds)):
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not 0 <= float(value) <= 30:
            raise JobValidationError(f"{name} must be a number between 0 and 30")
    return {
        "schema_version": 1, "source": "SCREEN_AUTOMATION", "job_id": job_id,
        "job_token": job_token, "generated_at": generated_at, "context": context,
        "revision_tokens": revision_tokens, "tenor_band_pairs": normalized_pairs,
        "tenors": expected_tenors, "bands": expected_bands,
        "save_deal": save_deal,
        "calc_wait_seconds": float(wait_seconds), "save_wait_seconds": float(save_wait_seconds),
        "structures": normalized,
    }


def load_job(path: Path) -> Dict[str, Any]:
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except OSError as exc:
        raise JobValidationError(f"Cannot read job file {path}: {exc}") from exc
    except json.JSONDecodeError as exc:
        raise JobValidationError(f"Job file is not valid JSON: {exc}") from exc
    return validate_job(raw, require_token=True)


def extract_number(text: str) -> Optional[float]:
    """Return a displayed number, or ``None`` when no number was captured."""
    if not isinstance(text, str) or not text.strip():
        return None
    candidate = text.strip().replace(",", "")
    parenthesized = candidate.startswith("(") and candidate.endswith(")")
    match = re.search(r"[-+]?\d+(?:\.\d+)?", candidate)
    if not match:
        return None
    try:
        value = float(match.group(0))
    except ValueError:
        return None
    if parenthesized and value > 0:
        value = -value
    return value if math.isfinite(value) else None


def extract_bop_id(text: str) -> str:
    if not isinstance(text, str):
        return ""
    match = re.search(r"\b(BOP[A-Za-z0-9]+)\b", text, re.IGNORECASE)
    return match.group(1).upper() if match else ""


def extract_valuation_time(text: str) -> str:
    """Extract clock or ISO date/time from screen text."""
    if not isinstance(text, str):
        return ""
    match = re.search(
        r"(?:\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}(?::\d{2})?(?:\.\d+)?(?:Z|[+-]\d{2}:\d{2})?"
        r"|\d{2}:\d{2}(?::\d{2})?(?:\.\d+)?(?:Z|[+-]\d{2}:\d{2})?)",
        text.strip(),
    )
    if not match:
        return ""
    val = match.group(0)
    if re.fullmatch(r"\d{2}:\d{2}", val):
        return f"{val}:00"
    return val


class DesktopController:
    """Thin adapter around desktop packages, replaceable by tests."""

    def __init__(self, *, sleep: Callable[[float], None] = time.sleep):
        require_gui()
        self.sleep = sleep
        self._hotkey = None

    def install_stop_hotkey(self) -> None:
        self._hotkey = keyboard.add_hotkey("esc", _on_esc)

    def remove_stop_hotkey(self) -> None:
        if self._hotkey is not None:
            try:
                keyboard.remove_hotkey(self._hotkey)
            finally:
                self._hotkey = None

    def click(self, coord: Sequence[int], *, double: bool = False) -> None:
        _check_stop()
        pyautogui.moveTo(coord[0], coord[1], duration=0.2)
        self.sleep(0.05)
        pyautogui.doubleClick() if double else pyautogui.click()
        self.sleep(0.2)

    def type_field(self, coord: Sequence[int], value: str) -> None:
        self.click(coord)
        pyautogui.hotkey("ctrl", "a")
        self.sleep(0.1)
        pyautogui.typewrite(value, interval=0.015)
        self.sleep(0.2)

    def copy_field(self, coord: Sequence[int], *, double: bool = True, select_all: bool = False) -> str:
        """Copy fresh clipboard evidence and reject a stale clipboard."""
        sentinel = f"__RFQ_CAPTURE_{uuid.uuid4().hex}__"
        pyperclip.copy(sentinel)
        self.click(coord, double=double)
        if select_all:
            pyautogui.hotkey("ctrl", "a")
            self.sleep(0.1)
        pyautogui.hotkey("ctrl", "c")
        self.sleep(0.4)
        value = str(pyperclip.paste()).strip()
        if not value or value == sentinel:
            raise CaptureError("Clipboard did not receive a fresh value from Bloomberg")
        return value


    def wait(self, seconds: float) -> None:
        _check_stop()
        self.sleep(seconds)


# Small compatibility wrappers for users of the original module.
def safe_click(coords: List[int], duration: float = 0.4) -> None:
    del duration
    DesktopController().click(coords)


def safe_click_and_type(
    coords: List[int], text: str, duration: float = 0.4, select_all: bool = True
) -> None:
    del duration, select_all
    DesktopController().type_field(coords, text)


def safe_copy_field(coords: List[int], double_click: bool = True) -> str:
    return DesktopController().copy_field(coords, double=double_click)


def _atomic_write_json(path: Path, payload: Mapping[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.{uuid.uuid4().hex}.tmp")
    try:
        temporary.write_text(
            json.dumps(payload, indent=2, ensure_ascii=False, allow_nan=False) + "\n",
            encoding="utf-8",
        )
        # Windows scanners can briefly hold the previous result between rows.
        # Keep atomic replacement and propagate persistent access failures.
        for attempt in range(5):
            try:
                os.replace(temporary, path)
                break
            except PermissionError:
                if os.name != 'nt' or attempt == 4:
                    raise
                time.sleep(0.05 * (attempt + 1))
    finally:
        try:
            temporary.unlink()
        except FileNotFoundError:
            pass


def _safe_name(value: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9_.-]+", "_", value).strip("._")
    return cleaned[:80] or "job"


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def create_output_directory(job_path: Path, job_id: str, output_root: Optional[Path] = None,
                            *, session_id: str = "") -> Path:
    root = output_root or (job_path.resolve().parent / "ovml-job-results")
    root.mkdir(parents=True, exist_ok=True)
    timestamp = datetime.now(timezone(timedelta(hours=8))).strftime("%Y%m%dT%H%M%SMYT")
    match = re.fullmatch(r"(\d{4})(\d{2})(\d{2})-(\d+)", str(session_id))
    if match:
        year, month, day, sequence = match.groups()
        prefix = f"RFQ_{year}-{month}-{day}_{sequence.zfill(2)}"
    else:
        prefix = f"RFQ_{_safe_name(session_id)}" if session_id else f"JOB_{_safe_name(job_id)}"
    base = f"{prefix}_BBG_{timestamp}"
    # Atomic directory creation preserves separate results even for concurrent runs.
    attempt = 1
    while True:
        directory = root / (base if attempt == 1 else f"{base}_{attempt:02d}")
        try:
            directory.mkdir()
            return directory
        except FileExistsError:
            attempt += 1


def _coord(coords: Mapping[str, Any], name: str, *, required: bool = True) -> Optional[List[int]]:
    value = coords.get(name, [0, 0])
    if is_coordinate(value):
        return list(value)
    if required:
        raise CaptureError(f"Coordinate '{name}' is not calibrated")
    return None




def _capture_field(controller, coords, field, row, *, parse=None, progress=None):
    """Bounded fresh reads on the current structure; never recalculate/advance.

    The desktop adapter clears the clipboard with a unique sentinel on each
    attempt. Unavailable or invalid output may settle; ESC/failsafe must escape.
    """
    row['stage'] = 'reading_' + field
    for attempt in range(3):
        _check_stop()
        if progress:
            progress(dict(stage=row['stage'], message=(
                f'Retrying {field} ({attempt + 1}/3). Keep Bloomberg in front.' if attempt
                else f'Reading {field}. Keep Bloomberg in front.')))
        try:
            # A double-click can select only one component of a date or clock.
            # Select the full editable value before copying.
            raw = controller.copy_field(_coord(coords, field),
                                        **({"select_all": True} if field in ("strip_date_start", "valuation_date", "valuation_time") else {}))
            if not isinstance(raw, str) or not raw.strip():
                raise CaptureError('Clipboard did not receive a fresh value from Bloomberg')
            row['raw_values'][field] = raw
            return parse(raw) if parse else raw
        except (CaptureError, ValueError) as exc:
            if attempt == 2:
                raise CaptureError(f'{field}: read failed after 3 attempts ({exc})') from exc
            controller.wait(1.0)


def _calculate(controller, coords, job, row, progress):
    row['stage'] = 'calculating'
    if progress:
        progress(dict(stage=row['stage'], message='Calculating current structure. Waiting before copying results.'))
    controller.click(_coord(coords, 'calc_button'))
    controller.wait(job['calc_wait_seconds'])


def _read_numeric(
    controller: Any, coords: Mapping[str, Any], field: str, row: Dict[str, Any], *, progress=None,
) -> Optional[float]:
    def parse(raw):
        value = extract_number(raw)
        if value is None:
            raise ValueError('clipboard value was not numeric')
        return value
    try:
        return _capture_field(controller, coords, field, row, parse=parse, progress=progress)
    except Exception as exc:
        if exc.__class__.__name__ == 'FailSafeException':
            raise
        row["errors"].append(f"{field}: {exc}")
        return None


def _format_input(value: float) -> str:
    return format(value, ".12g")


def _empty_row(structure: Mapping[str, Any], *, dry_run: bool = False) -> Dict[str, Any]:
    return {
        "key": structure["key"], "tenor": structure["tenor"], "band": structure["band"],
        "width": structure["width"],
        "input": {
            "date_start": structure["date_start"],
            "strip_period_count": structure["strip_period_count"],
            "date_end": structure["date_end"],
            "upper_strike": structure["upper_strike"], "lower_strike": structure["lower_strike"],
            "width": structure["width"],
        },
        "source": "SCREEN_AUTOMATION",
        "upper_strike": None, "upper_avg_vol": None, "lower_strike": None, "lower_avg_vol": None,
        "premium": None, "swap_ref": None,
        "bop_id": "", "valuation_time": "", "captured_at": None, "raw_values": {},
        "screenshot": "", "screenshots": {}, "evidence_errors": [],
        "errors": ["Dry run: no Bloomberg screen was read"] if dry_run else [],
        "status": "dry_run" if dry_run else "pending",
    }


def _process_structure(
    structure: Mapping[str, Any], index: int, job: Mapping[str, Any],
    coords: Mapping[str, Any], controller: Any, output_dir: Path,
    previous_tenor: Optional[str] = None, progress=None,
) -> Dict[str, Any]:
    if job.get('schema_version') == 2:
        return _process_exact_structure(structure, job, coords, controller, progress=progress)
    row = _empty_row(structure)
    same_tenor = bool(previous_tenor and structure.get("tenor") == previous_tenor)
    try:
        row['stage'] = 'entering_terms'
        if not same_tenor:
            controller.type_field(_coord(coords, "strip_date_start"), structure["date_start"])
            controller.type_field(
                _coord(coords, "strip_period_count"), str(structure["strip_period_count"])
            )
            # Bloomberg derives the end date from start date and strip count.
            # Retain date_end in job metadata, but never overwrite the UI value.
        upper_input, lower_input, width_input = (
            structure.get("upper_strike"), structure.get("lower_strike"), structure.get("width")
        )

        # OVML's Put Spread layout has no separate width field. For the normal
        # RFQ job, calculate the dated strip once to obtain Wtd Swap Price,
        # use it as the ATM upper strike, and derive the sold OTM leg as
        # upper strike minus the requested USD/bbl width.
        if upper_input is None:
            if same_tenor:
                try:
                    initial_swap_raw = _capture_field(controller, coords, "swap_price_value", row, progress=progress)
                    row["raw_values"]["initial_swap_price_value"] = initial_swap_raw
                    upper_input = extract_number(initial_swap_raw)
                except Exception as exc:
                    if exc.__class__.__name__ == 'FailSafeException':
                        raise
                    upper_input = None
            if upper_input is None or upper_input <= 0:
                _calculate(controller, coords, job, row, progress)
                def initial_swap(raw):
                    value = extract_number(raw)
                    if value is None or value <= 0:
                        raise ValueError('Wtd Swap Price is not a positive number')
                    return value
                upper_input = _capture_field(controller, coords, "swap_price_value", row,
                                             parse=initial_swap, progress=progress)
                row["raw_values"]["initial_swap_price_value"] = row["raw_values"]["swap_price_value"]
            if upper_input is None or upper_input <= 0:
                swap_coord = _coord(coords, "swap_price_value")
                raise CaptureError(
                    f"Wtd Swap Price was missing from clipboard at {swap_coord}; ATM strike could not be derived. "
                    "Verify screen calibration for 'Market Data - Wtd Swap Price'."
                )
        if lower_input is None:
            lower_input = upper_input - width_input
        if lower_input <= 0 or upper_input <= lower_input:
            raise CaptureError("Derived put-spread strikes are not positive and ordered")
        if abs((upper_input - lower_input) - width_input) > PRICE_TOLERANCE:
            raise CaptureError("Configured strikes do not match the requested spread width")

        row["input"]["upper_strike"] = upper_input
        row["input"]["lower_strike"] = lower_input
        controller.type_field(_coord(coords, "upper_strike"), _format_input(upper_input))
        controller.type_field(_coord(coords, "lower_strike"), _format_input(lower_input))
        _calculate(controller, coords, job, row, progress)

        for field, target in (("upper_strike", "upper_strike"), ("upper_avg_vol", "upper_avg_vol"),
                              ("lower_strike", "lower_strike"), ("lower_avg_vol", "lower_avg_vol"),
                              ("avg_price_premium", "premium"), ("swap_price_value", "swap_ref")):
            row[target] = _read_numeric(controller, coords, field, row, progress=progress)
            if row[target] is None:
                raise CaptureError(f'{field}: capture incomplete; remaining structures were not started')
        valuation_coord = _coord(coords, "valuation_time", required=False)
        if valuation_coord is not None:
            try:
                def parse_time(raw):
                    value = extract_valuation_time(raw)
                    if not value:
                        raise ValueError('screen value was not a supported time')
                    return value
                row["valuation_time"] = _capture_field(controller, coords, "valuation_time", row,
                                                      parse=parse_time, progress=progress)
            except Exception as exc:
                if exc.__class__.__name__ == 'FailSafeException':
                    raise
                row["errors"].append(f"valuation_time: {exc}")

        numeric_fields = (
            "upper_strike", "upper_avg_vol", "lower_strike", "lower_avg_vol", "premium", "swap_ref"
        )
        capture_ready = all(row[name] is not None and row[name] > 0 for name in numeric_fields)
        if capture_ready:
            observed_width = row["upper_strike"] - row["lower_strike"]
            if observed_width <= 0 or abs(observed_width - structure["width"]) > PRICE_TOLERANCE:
                capture_ready = False
                row["errors"].append(
                    f"strike width mismatch: expected {structure['width']}, captured {observed_width:g}"
                )
            if (
                abs(row["upper_strike"] - upper_input) > PRICE_TOLERANCE
                or abs(row["lower_strike"] - lower_input) > PRICE_TOLERANCE
            ):
                capture_ready = False
                row["errors"].append("strike readback does not match the values entered")
            if abs(row["upper_strike"] - row["swap_ref"]) > PRICE_TOLERANCE:
                capture_ready = False
                row["errors"].append(
                    "ATM mismatch: Leg 1 strike does not match the final Wtd Swap Price"
                )
        if not row["valuation_time"]:
            capture_ready = False
            if valuation_coord is None:
                row["errors"].append("valuation_time: coordinate is not calibrated")

        if job["save_deal"] and capture_ready:
            controller.click(_coord(coords, "save_tab"))
            controller.wait(1.0)
            controller.click(_coord(coords, "save_deal_button"))
            controller.wait(job["save_wait_seconds"])
            try:
                bop_raw = controller.copy_field(_coord(coords, "bop_id_field"))
                row["raw_values"]["bop_id"] = bop_raw
                row["bop_id"] = extract_bop_id(bop_raw)
                if not row["bop_id"]:
                    row["errors"].append("bop_id: clipboard value did not contain a BOP identifier")
            except Exception as exc:
                row["errors"].append(f"bop_id: {exc}")
            close_coord = _coord(coords, "close_save_dialog", required=False)
            if close_coord is not None:
                controller.click(close_coord)
        elif job["save_deal"]:
            row["errors"].append("save_deal skipped because captured evidence was incomplete or inconsistent")

        row["captured_at"] = utc_now()
        complete = capture_ready
        if job["save_deal"]:
            complete = complete and bool(row["bop_id"])
        row["status"] = "ok" if complete and not row["errors"] else "partial"
    except KeyboardInterrupt:
        row["captured_at"] = utc_now()
        row["status"] = "stopped"
        row["errors"].append("Stopped by user")
    except Exception as exc:
        row["captured_at"] = utc_now()
        row["status"] = "stopped" if exc.__class__.__name__ == "FailSafeException" else "partial" if any(
            row.get(field) is not None for field in ("upper_strike", "premium", "swap_ref")
        ) else "error"
        row["errors"].append(str(exc))
        if job["save_deal"]:
            row["errors"].append("save_deal skipped because captured evidence was incomplete or inconsistent")
    return row


def _process_exact_structure(structure, job, coords, controller, *, progress=None):
    """Exact strikes are never replaced by ATM. Read back schedule and prices."""
    from rfq_platform.application.flexible_benchmarks import clipboard_decimal, screen_valuation_timestamp, validate_strip_readback
    from rfq_platform.domain.structures import decimal_text, decimal_value
    row = _empty_row(structure)
    row.update(structure_id=structure['structure_id'], economic_key=structure['economic_key'],
               delivery_months=structure['period']['delivery_months'])
    try:
        row['stage'] = 'entering_terms'
        for field, value in (('strip_date_start', structure['date_start']),
                             ('strip_period_count', str(structure['strip_period_count'])),
                             ('upper_strike', structure['upper_strike']), ('lower_strike', structure['lower_strike'])):
            controller.type_field(_coord(coords, field), value)
        _calculate(controller, coords, job, row, progress)
        for field in ('strip_date_start', 'strip_period_count'):
            _capture_field(controller, coords, field, row, progress=progress)
        validate_strip_readback(row['raw_values'], structure)
        for field, target in (('upper_strike', 'upper_strike'), ('lower_strike', 'lower_strike'),
                              ('upper_avg_vol', 'upper_avg_vol'), ('lower_avg_vol', 'lower_avg_vol'),
                              ('avg_price_premium', 'premium'), ('swap_price_value', 'swap_ref')):
            def parse(raw):
                value = clipboard_decimal(raw, field)
                if target != 'swap_ref' and value < 0:
                    raise ValueError(f'{target}: negative value')
                if target in ('upper_avg_vol', 'lower_avg_vol') and value <= 0:
                    raise ValueError(f'{target}: volatility must be positive')
                return value
            value = _capture_field(controller, coords, field, row, parse=parse, progress=progress)
            row[target] = decimal_text(value)
        for field in ('upper_strike', 'lower_strike'):
            if decimal_value(row[field], field) != decimal_value(structure[field], field):
                raise CaptureError(f'{field}: exact strike readback differs from requested strike')
        def parse_valuation(raw):
            source_date = None
            if re.fullmatch(r'\d{1,2}:\d{2}(?::\d{2})?', raw.strip()):
                if not is_coordinate(coords.get('valuation_date')):
                    raise CaptureError('Calibrate the OVML valuation date, then retry capture.')
                source_date = _capture_field(controller, coords, 'valuation_date', row, progress=progress)
            return screen_valuation_timestamp(raw, job['context']['rfq_date'], source_date)
        row['valuation_time'] = _capture_field(controller, coords, 'valuation_time', row,
            parse=parse_valuation, progress=progress)
        row['status'] = 'ok'
    except KeyboardInterrupt:
        row['status'] = 'stopped'; row['errors'].append('Stopped by user')
    except Exception as exc:
        row['status'] = 'stopped' if exc.__class__.__name__ == 'FailSafeException' else 'partial'
        row['errors'].append(str(exc))
    row['captured_at'] = utc_now()
    return row


def execute_job(
    job: Mapping[str, Any], *, job_path: Path, coords: Optional[Mapping[str, Any]] = None,
    controller: Optional[Any] = None, dry_run: bool = False, output_root: Optional[Path] = None,
    progress: Optional[Callable[[dict], None]] = None,
) -> Dict[str, Any]:
    """Execute one validated job and preserve a result after every row."""
    global _SHOULD_STOP
    _SHOULD_STOP = False
    normalized = validate_job(dict(job))
    if not dry_run:
        coords = load_coordinates() if coords is None else coords
        validate_required_coordinates(coords, save_deal=normalized["save_deal"])
    output_dir = create_output_directory(job_path, normalized["job_id"], output_root,
                                         session_id=normalized["context"].get("session_id", ""))
    result_path = output_dir / "result.json"
    result: Dict[str, Any] = {
        "schema_version": normalized['schema_version'], "source": "SCREEN_AUTOMATION",
        "job_id": normalized["job_id"], "job_token": normalized["job_token"],
        "context": normalized["context"], "revision_tokens": normalized["revision_tokens"],
        "execution_mode": "DRY_RUN" if dry_run else "LIVE_SCREEN", "market_data_captured": False,
        "job_generated_at": normalized["generated_at"], "save_deal": normalized["save_deal"],
        "started_at": utc_now(), "completed_at": None,
        "status": "dry_run" if dry_run else "running", "rows": [], "errors": [],
        "result_path": str(result_path.resolve()),
    }
    _atomic_write_json(result_path, result)

    if dry_run:
        result["rows"] = [_empty_row(structure, dry_run=True) for structure in normalized["structures"]]
        result["completed_at"] = utc_now()
        _atomic_write_json(result_path, result)
        return result

    controller = controller or DesktopController()
    try:
        controller.install_stop_hotkey()
    except Exception as exc:
        result["status"] = "error"
        result["errors"].append(f"ESC kill switch could not be installed: {exc}")
        result["completed_at"] = utc_now()
        _atomic_write_json(result_path, result)
        return result
    try:
        delivery_coord = _coord(coords, "delivery", required=False)
        if delivery_coord is not None:
            controller.type_field(delivery_coord, "14")
            controller.wait(0.5)

        previous_tenor: Optional[str] = None
        for index, structure in enumerate(normalized["structures"]):
            if progress:
                progress({'completed': index, 'total': len(normalized['structures']),
                          'structure': structure['key']})
            row = _process_structure(
                structure, index, normalized, coords, controller, output_dir,
                previous_tenor=previous_tenor, progress=progress,
            )
            result["rows"].append(row)
            _atomic_write_json(result_path, result)
            if row['status'] not in ('ok', 'stopped'):
                result['errors'].append(
                    f"Capture halted at {structure['key']}: {'; '.join(row['errors'])}. "
                    "Remaining structures were not started. Check Bloomberg and calibration, then retry.")
            if progress:
                progress({'completed': index + (row['status'] == 'ok'), 'total': len(normalized['structures']),
                          'structure': structure['key'], 'row_status': row['status'],
                          'message': result['errors'][-1] if result['errors'] else
                          'Capture stopped.' if row['status'] == 'stopped' else 'Structure captured.'})
            if row["status"] != "ok":
                break
            previous_tenor = structure.get("tenor") if row["status"] in ("ok", "partial") else None
    finally:
        try:
            controller.remove_stop_hotkey()
        except Exception as exc:
            result["errors"].append(f"ESC kill switch cleanup failed: {exc}")

    result["completed_at"] = utc_now()
    statuses = [row["status"] for row in result["rows"]]
    result["market_data_captured"] = any(
        any(row.get(field) is not None for field in (
            "upper_strike", "upper_avg_vol", "lower_strike", "lower_avg_vol", "premium", "swap_ref"
        ))
        for row in result["rows"]
    )
    if "stopped" in statuses:
        result["status"] = "stopped"
    elif len(statuses) == len(normalized['structures']) and all(status == "ok" for status in statuses) and not result["errors"]:
        result["status"] = "completed"
    else:
        result["status"] = "partial"
    _atomic_write_json(result_path, result)
    return result


def _legacy_job(structures: Sequence[Mapping[str, Any]]) -> Dict[str, Any]:
    pairs = [{"tenor": str(item["tenor"]), "band": str(item["band"])} for item in structures]
    return {
        "schema_version": 1, "source": "SCREEN_AUTOMATION",
        "job_id": "bbg-screen-00000000000000000000000000000000", "job_token": "",
        "generated_at": utc_now(), "context": {"workflow": "legacy-cli"},
        "revision_tokens": {}, "tenor_band_pairs": pairs,
        "tenors": list(dict.fromkeys(pair["tenor"] for pair in pairs)),
        "bands": list(dict.fromkeys(pair["band"] for pair in pairs)), "save_deal": True,
        "structures": [dict(item) for item in structures],
    }


def _print_results(result: Mapping[str, Any]) -> None:
    print("\nHARVEST RESULTS")
    print(f"Status: {result['status']} | mode: {result['execution_mode']}")
    for row in result["rows"]:
        print(
            f"  {row['key']}: {row['status']} | BOP={row.get('bop_id') or '-'} "
            f"| premium={row.get('premium')} | swap={row.get('swap_ref')} "
            f"| upper_vol={row.get('upper_avg_vol')} | lower_vol={row.get('lower_avg_vol')}"
        )
        for issue in [*(row.get("errors") or []), *(row.get("evidence_errors") or [])]:
            print(f"    - {issue}")
    print(f"Result: {result['result_path']}")


def run_job_file(
    path: Path,
    *,
    dry_run: bool = False,
    output_root: Optional[Path] = None,
    coords_path: Optional[Path] = None,
) -> Dict[str, Any]:
    job = load_job(path)
    coords = None if dry_run else load_coordinates(coords_path)
    def _cli_progress(p: dict) -> None:
        if 'completed' in p and 'total' in p:
            current = p.get('structure', '')
            status = f" -> {p['row_status']}" if 'row_status' in p else "..."
            print(f"  [{p['completed']}/{p['total']}] {current}{status}", flush=True)
        if p.get('message'):
            print(f"    {p['message']}", flush=True)

    result = execute_job(
        job, job_path=path, coords=coords, dry_run=dry_run, output_root=output_root,
        progress=_cli_progress if not dry_run else None,
    )
    _print_results(result)
    return result


def run_harvest(dry_run: bool = False, coords_path: Optional[Path] = None) -> Dict[str, Any]:
    """Run the original configured structures through the safer job executor."""
    if STRUCTURES_FILE.exists():
        structures = json.loads(STRUCTURES_FILE.read_text(encoding="utf-8"))
    else:
        structures = build_default_structures()
        _atomic_write_json(STRUCTURES_FILE, structures)
    result = execute_job(
        _legacy_job(structures), job_path=STRUCTURES_FILE,
        coords=None if dry_run else load_coordinates(coords_path), dry_run=dry_run, output_root=RESULTS_DIR,
    )
    _print_results(result)
    bop_ids = [row["bop_id"] for row in result["rows"] if row.get("bop_id")]
    result["bop_ids"] = bop_ids
    result["bop_paste_string"] = ", ".join(bop_ids)
    if bop_ids and not dry_run:
        require_gui()
        pyperclip.copy(result["bop_paste_string"])
        print("BOP IDs copied to clipboard for review/import.")
    _atomic_write_json(BOP_OUTPUT_FILE, result)
    return result


def edit_structures() -> None:
    tenors_input = input("Enter tenors (e.g. Jan27,Feb27,Mar27,Q127): ").strip()
    bands_input = input("Enter widths/bands (e.g. -5,-10): ").strip()
    tenors = [value.strip() for value in tenors_input.split(",") if value.strip()] or None
    bands = [value.strip() for value in bands_input.split(",") if value.strip()] or None
    structures = build_default_structures(tenors, bands)
    if not structures:
        print("No valid structures generated.")
        return
    _atomic_write_json(STRUCTURES_FILE, structures)
    print(f"Saved {len(structures)} structures to {STRUCTURES_FILE}")


def _status(coords_path: Optional[Path] = None) -> None:
    target_coords = resolve_coords_file(coords_path, for_write=False)
    user_tag = get_current_user_tag()
    print(f"Active user:     {user_tag}")
    print(f"Coords file:     {target_coords} {'(exists)' if target_coords.exists() else '(missing)'}")
    print(f"Structures file: {STRUCTURES_FILE} {'(exists)' if STRUCTURES_FILE.exists() else '(missing)'}")
    print(f"Last harvest:    {BOP_OUTPUT_FILE} {'(exists)' if BOP_OUTPUT_FILE.exists() else '(missing)'}")
    if target_coords.exists():
        try:
            coords = load_coordinates(target_coords)
            capture_missing = [name for name in CAPTURE_COORD_LABELS if not is_coordinate(coords.get(name))]
            save_missing = [name for name in SAVE_COORD_LABELS if not is_coordinate(coords.get(name))]
            delivery_status = "calibrated (initial setup = 14)" if is_coordinate(coords.get("delivery")) else "not calibrated (optional)"
            print("Uncalibrated capture fields: " + (", ".join(capture_missing) if capture_missing else "none"))
            print("Uncalibrated optional Save Deal fields: " + (", ".join(save_missing) if save_missing else "none"))
            print(f"Delivery field: {delivery_status}")
            seen = {}
            duplicates = []
            for name in CAPTURE_COORD_LABELS:
                val = coords.get(name)
                if is_coordinate(val):
                    pt = tuple(val)
                    if pt in seen:
                        duplicates.append((seen[pt], name, list(pt)))
                    else:
                        seen[pt] = name
            if duplicates:
                print("\n[!] WARNING: Duplicate coordinates detected in calibration:")
                for first, second, pt in duplicates:
                    print(f"    - '{first}' and '{second}' share {pt}")
                print("    Re-run 'python bbg_ovml_bot.py calibrate' to fix.")
        except JobValidationError as exc:
            print(f"Coordinate error: {exc}")


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Bloomberg OVML screen evidence harvester")
    subparsers = parser.add_subparsers(dest="command")
    calibrate_parser = subparsers.add_parser("calibrate", help="Capture screen coordinates")
    calibrate_parser.add_argument(
        "--include-save-deal", action="store_true",
        help="Also calibrate optional controls that create a Bloomberg BOP deal",
    )
    calibrate_parser.add_argument(
        "--coords", type=Path, default=None,
        help="Custom coordinate file path (defaults to config/ovml_coords_<user>.json)",
    )
    subparsers.add_parser("structures", help="Edit the legacy structure list")
    run_parser = subparsers.add_parser("run", help="Run the legacy configured structures")
    run_parser.add_argument("--coords", type=Path, default=None, help="Custom coordinate file path")
    dry_run_parser = subparsers.add_parser("dry-run", aliases=["dryrun", "test"], help="Validate legacy job without GUI")
    dry_run_parser.add_argument("--coords", type=Path, default=None, help="Custom coordinate file path")
    status_parser = subparsers.add_parser("status", help="Show calibration and result status")
    status_parser.add_argument("--coords", type=Path, default=None, help="Custom coordinate file path")
    job_parser = subparsers.add_parser("run-job", help="Run a validated JSON job")
    job_parser.add_argument("job", type=Path)
    job_parser.add_argument("--dry-run", action="store_true", help="Validate and write placeholders only")
    job_parser.add_argument("--output-root", type=Path, help="Parent directory for unique results")
    job_parser.add_argument("--coords", type=Path, default=None, help="Custom coordinate file path")
    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = _parser()
    args = parser.parse_args(argv)
    if args.command is None:
        parser.print_help()
        return 0
    try:
        if args.command == "calibrate":
            calibrate(coords_path=args.coords, include_save_deal=args.include_save_deal)
        elif args.command == "structures":
            edit_structures()
        elif args.command == "run":
            run_harvest(False, coords_path=args.coords)
        elif args.command in ("dry-run", "dryrun", "test"):
            run_harvest(True, coords_path=args.coords)
        elif args.command == "status":
            _status(coords_path=args.coords)
        elif args.command == "run-job":
            result = run_job_file(args.job, dry_run=args.dry_run, output_root=args.output_root, coords_path=args.coords)
            return 0 if result["status"] in ("completed", "dry_run") else 2
    except (JobValidationError, RuntimeError, OSError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
