"""
bbg_ovml_bot.py — Bloomberg OVML BOP Deal Harvester
====================================================
Automates the Bloomberg {OVML <GO>} screen to:
  1. Configure each APO Put Spread structure (tenor × band)
  2. Click Calc, then Save Deal
  3. Copy the generated BOP Deal ID from the Save dialog
  4. Collect all BOP IDs across 8 structures
  5. Output a ready-to-paste string for the RFQ Automation Platform

Usage:
  Step 1 — Calibrate:   python bbg_ovml_bot.py calibrate
  Step 2 — Run:         python bbg_ovml_bot.py run
  Step 3 — Paste BOP IDs into the platform (Tab 2 → Auto-Populate from BOP Deals)

Requirements:
  pip install pyautogui pyperclip keyboard

Safety:
  Press ESC at ANY time to immediately stop all cursor movement.
"""
from __future__ import annotations

import json
import os
import re
import sys
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

try:
    import pyautogui
    import pyperclip
    import keyboard
except ImportError:
    print("\n[ERROR] Missing dependencies. Install them with:")
    print("    pip install pyautogui pyperclip keyboard\n")
    sys.exit(1)


# ---------------------------------------------------------------------------
# Paths & Config
# ---------------------------------------------------------------------------
CONFIG_DIR = Path(__file__).resolve().parent / "config"
CONFIG_DIR.mkdir(exist_ok=True)

COORDS_FILE = CONFIG_DIR / "ovml_coords.json"
STRUCTURES_FILE = CONFIG_DIR / "ovml_structures.json"
BOP_OUTPUT_FILE = CONFIG_DIR / "bop_harvest_latest.json"

# Safety: pyautogui pause between actions
pyautogui.PAUSE = 0.3
pyautogui.FAILSAFE = True  # Move mouse to top-left corner to abort


# ---------------------------------------------------------------------------
# Default coordinate template (user MUST calibrate first)
# ---------------------------------------------------------------------------
DEFAULT_COORDS = {
    "_description": "Screen coordinates (x, y) for Bloomberg OVML fields. Run 'calibrate' to set these.",
    "strip_date_start": [0, 0],
    "strip_date_end": [0, 0],
    "upper_strike": [0, 0],
    "calc_button": [0, 0],
    "avg_price_premium": [0, 0],
    "swap_price_value": [0, 0],
    "save_tab": [0, 0],
    "save_deal_button": [0, 0],
    "bop_id_field": [0, 0],
    "save_confirm": [0, 0],
    "close_save_dialog": [0, 0],
}

COORD_LABELS = {
    "strip_date_start": "📅 Strip Start Date (e.g. 05/01/26)",
    "strip_date_end": "📅 Strip End Date (e.g. 05/31/26)",
    "upper_strike": "💰 Avg Strike / Upper Strike input field (e.g. 51.000)",
    "calc_button": "🔢 Calc button (Tab 1 / '1) Calc')",
    "avg_price_premium": "📊 Avg Price / Premium result (the orange cell, e.g. 0.049 P)",
    "swap_price_value": "📈 Swap Price / Forward curve value (e.g. 96.874)",
    "save_tab": "💾 Save tab (Tab 3 / '3) Save')",
    "save_deal_button": "✅ Save Deal button (inside Save panel)",
    "bop_id_field": "🏷️  BOP ID field (where BOP code appears after save)",
    "save_confirm": "✅ Confirm / OK button on save dialog (if any)",
    "close_save_dialog": "❌ Close / back button after save (to return to pricing)",
}


# ---------------------------------------------------------------------------
# Default structure definitions for 4 tenors × 2 bands
# ---------------------------------------------------------------------------
def build_default_structures(tenors: Optional[List[str]] = None,
                              bands: Optional[List[str]] = None) -> List[Dict[str, Any]]:
    """Build the 8 APO Put Spread structures matching the RFQ session."""
    tenors = tenors or ["Jan27", "Feb27", "Mar27", "Q127"]
    bands = bands or ["-5", "-10"]

    # Month start/end date mappings (MMDDYY format for Bloomberg OVML)
    tenor_dates = {
        "Jan27": ("010127", "013127"),
        "Feb27": ("020127", "022827"),
        "Mar27": ("030127", "033127"),
        "Q127":  ("010127", "033127"),
        "Apr27": ("040127", "043027"),
        "May27": ("050127", "053127"),
        "Jun27": ("060127", "063027"),
        "Q227":  ("040127", "063027"),
    }

    structures = []
    for tenor in tenors:
        dates = tenor_dates.get(tenor)
        if not dates:
            print(f"⚠️  No date mapping for tenor '{tenor}'. Skipping.")
            continue
        for band in bands:
            width = abs(int(band))
            structures.append({
                "key": f"{tenor}|{band}",
                "tenor": tenor,
                "band": band,
                "width": width,
                "date_start": dates[0],
                "date_end": dates[1],
                "description": f"{tenor} ATM{band} Put Spread",
            })

    return structures


# ---------------------------------------------------------------------------
# Kill Switch
# ---------------------------------------------------------------------------
_SHOULD_STOP = False


def _on_esc():
    global _SHOULD_STOP
    _SHOULD_STOP = True
    print("\n" + "=" * 60)
    print("🛑  ESC pressed — stopping bot immediately...")
    print("=" * 60)


def _check_stop() -> bool:
    if _SHOULD_STOP:
        raise KeyboardInterrupt("Bot stopped by user (ESC)")
    return False


# ---------------------------------------------------------------------------
# Coordinate Calibration
# ---------------------------------------------------------------------------
def calibrate():
    """Interactive calibration: user hovers over each field and presses SPACE."""
    print("\n" + "=" * 70)
    print("  🎯  BLOOMBERG OVML COORDINATE CALIBRATION")
    print("=" * 70)
    print("""
  Instructions:
  1. Open Bloomberg Terminal and navigate to {OVML <GO>}
  2. Make sure the OVML window is visible on screen
  3. For each field below, move your mouse cursor to the CENTER
     of the target field, then press SPACE to capture coordinates
  4. Press ESC at any time to skip remaining fields

  💡 TIP: Use your second monitor if Bloomberg is on monitor 2.
          Coordinates are absolute across all monitors.
    """)

    coords = {}
    if COORDS_FILE.exists():
        try:
            coords = json.loads(COORDS_FILE.read_text(encoding="utf-8"))
            print(f"  ℹ️  Loaded existing calibration from {COORDS_FILE.name}")
            print(f"     (Previously calibrated fields will be shown as defaults)\n")
        except Exception:
            pass

    for field_key, label in COORD_LABELS.items():
        existing = coords.get(field_key, [0, 0])
        print(f"\n  → {label}")
        if existing != [0, 0]:
            print(f"    (Current: {existing[0]}, {existing[1]})")
        print(f"    Hover over the target and press SPACE to capture...")

        try:
            keyboard.wait("space")
            x, y = pyautogui.position()
            coords[field_key] = [x, y]
            print(f"    ✅ Captured: ({x}, {y})")
            time.sleep(0.3)
        except KeyboardInterrupt:
            print(f"\n    ⏭️  Skipped remaining fields.")
            break

    # Save
    COORDS_FILE.write_text(json.dumps(coords, indent=2), encoding="utf-8")
    print(f"\n✅  Coordinates saved to: {COORDS_FILE}")
    print(f"    You can edit this JSON file manually if needed.\n")

    # Also create default structures if not existing
    if not STRUCTURES_FILE.exists():
        structures = build_default_structures()
        STRUCTURES_FILE.write_text(json.dumps(structures, indent=2), encoding="utf-8")
        print(f"✅  Default structures (8) saved to: {STRUCTURES_FILE}")
    else:
        print(f"ℹ️  Structures file already exists: {STRUCTURES_FILE}")

    return coords


# ---------------------------------------------------------------------------
# Safe Helpers
# ---------------------------------------------------------------------------
def safe_click(coords: List[int], duration: float = 0.4):
    """Move to coordinates and click."""
    _check_stop()
    pyautogui.moveTo(coords[0], coords[1], duration=duration)
    time.sleep(0.15)
    pyautogui.click()
    time.sleep(0.3)


def safe_click_and_type(coords: List[int], text: str, duration: float = 0.4,
                         select_all: bool = True):
    """Click a field, optionally select-all, then type new text."""
    _check_stop()
    pyautogui.moveTo(coords[0], coords[1], duration=duration)
    time.sleep(0.1)
    pyautogui.click()
    time.sleep(0.2)
    if select_all:
        pyautogui.hotkey("ctrl", "a")
        time.sleep(0.15)
    pyautogui.typewrite(text, interval=0.03)
    time.sleep(0.2)


def safe_copy_field(coords: List[int], double_click: bool = True) -> str:
    """Click (optionally double-click) a field and Ctrl+C, then read clipboard."""
    _check_stop()
    pyautogui.moveTo(coords[0], coords[1], duration=0.4)
    time.sleep(0.15)
    if double_click:
        pyautogui.doubleClick()
    else:
        pyautogui.click()
    time.sleep(0.3)
    pyautogui.hotkey("ctrl", "c")
    time.sleep(0.4)
    return pyperclip.paste().strip()


def extract_number(text: str) -> float:
    """Extract a floating-point number from clipboard text."""
    if not text:
        return 0.0
    cleaned = re.sub(r"[^\d.\-]", "", text)
    match = re.search(r"-?\d+\.?\d*", cleaned)
    return float(match.group(0)) if match else 0.0


def extract_bop_id(text: str) -> str:
    """Extract a BOP deal ID (e.g. BOP1234567) from text."""
    match = re.search(r"\b(BOP[A-Za-z0-9]+)\b", text, re.IGNORECASE)
    return match.group(1).upper() if match else ""


# ---------------------------------------------------------------------------
# Main Harvest Loop
# ---------------------------------------------------------------------------
def run_harvest(dry_run: bool = False):
    """
    Main automation loop:
    For each of the 8 structures, navigate OVML, set strike, calc, save, copy BOP ID.
    """
    global _SHOULD_STOP
    _SHOULD_STOP = False

    # Load coordinates
    if not COORDS_FILE.exists():
        print("❌  No coordinate calibration found.")
        print("   Run:  python bbg_ovml_bot.py calibrate")
        return

    coords = json.loads(COORDS_FILE.read_text(encoding="utf-8"))

    # Validate coordinates are non-zero
    zero_fields = [k for k, v in coords.items() if v == [0, 0] and k != "_description"]
    if zero_fields:
        print(f"⚠️  The following fields have zero coordinates (not calibrated):")
        for f in zero_fields:
            print(f"   - {f}: {COORD_LABELS.get(f, f)}")
        print(f"\n   Run 'calibrate' again to fix, or edit {COORDS_FILE} manually.")

    # Load structures
    if STRUCTURES_FILE.exists():
        structures = json.loads(STRUCTURES_FILE.read_text(encoding="utf-8"))
    else:
        structures = build_default_structures()
        STRUCTURES_FILE.write_text(json.dumps(structures, indent=2), encoding="utf-8")

    print("\n" + "=" * 70)
    print("  ⚡  BLOOMBERG OVML BOP DEAL HARVESTER")
    print("=" * 70)
    print(f"  Structures to process: {len(structures)}")
    print(f"  Coordinates file: {COORDS_FILE}")
    print(f"  Kill switch: Press ESC at any time to abort\n")

    for i, s in enumerate(structures):
        print(f"  [{i+1}] {s['description']}  ({s['key']})")
    print()

    # Register ESC kill switch
    keyboard.add_hotkey("esc", _on_esc)

    if not dry_run:
        print("  ⏳ Starting in 5 seconds... Switch to Bloomberg OVML now!")
        print("     (Press ESC to abort before start)\n")
        for countdown in range(5, 0, -1):
            _check_stop()
            print(f"     {countdown}...")
            time.sleep(1)

    # Results
    results: List[Dict[str, Any]] = []
    bop_ids: List[str] = []

    for idx, structure in enumerate(structures):
        _check_stop()
        tenor = structure["tenor"]
        band = structure["band"]
        key = structure["key"]
        width = structure["width"]
        date_start = structure["date_start"]
        date_end = structure["date_end"]

        print(f"\n{'─' * 60}")
        print(f"  [{idx+1}/{len(structures)}]  Processing: {structure['description']}")
        print(f"  Key: {key} | Date Range: {date_start} → {date_end}")
        print(f"{'─' * 60}")

        if dry_run:
            print(f"  [DRY RUN] Would set dates, strike, calc, save, copy BOP")
            bop_id = f"BOP_DRY_{idx+1:04d}"
            results.append({
                "key": key,
                "tenor": tenor,
                "band": band,
                "bop_id": bop_id,
                "premium": 0.0,
                "swap_ref": 0.0,
                "timestamp": datetime.now().strftime("%H:%M:%S"),
                "status": "dry_run",
            })
            bop_ids.append(bop_id)
            continue

        try:
            # Step 1: Set strip date range
            print("  → Step 1: Setting strip dates...")
            safe_click_and_type(coords["strip_date_start"], date_start)
            time.sleep(0.3)
            pyautogui.press("tab")
            time.sleep(0.2)
            safe_click_and_type(coords["strip_date_end"], date_end)
            time.sleep(0.5)

            # Step 2: Set strike (Upper ATM = swap ref, this is typically auto from fwd)
            # For put spread, the strike is ATM. User can adjust if needed.
            print("  → Step 2: Strike field ready (using current OVML strike)...")
            # Note: In many OVML workflows the strike is already set to ATM by the solver.
            # If you need to type a specific strike, uncomment:
            # safe_click_and_type(coords["upper_strike"], str(strike_value))

            # Step 3: Click Calc
            print("  → Step 3: Calculating...")
            safe_click(coords["calc_button"])
            time.sleep(3)  # Bloomberg needs time to compute

            # Step 4: Copy Premium (Avg Price)
            print("  → Step 4: Copying premium...")
            premium_text = safe_copy_field(coords["avg_price_premium"])
            premium_val = extract_number(premium_text)
            print(f"     Premium: {premium_val} (raw: '{premium_text}')")

            # Step 5: Copy Swap Ref (Forward curve)
            print("  → Step 5: Copying swap reference...")
            swap_text = safe_copy_field(coords["swap_price_value"])
            swap_val = extract_number(swap_text)
            print(f"     Swap Ref: {swap_val} (raw: '{swap_text}')")

            # Step 6: Save Deal to generate BOP ID
            print("  → Step 6: Saving deal...")
            safe_click(coords["save_tab"])
            time.sleep(1.5)
            safe_click(coords["save_deal_button"])
            time.sleep(3)  # Wait for Bloomberg to process save

            # Step 7: Copy BOP ID from the save dialog / confirmation
            print("  → Step 7: Copying BOP Deal ID...")
            bop_text = safe_copy_field(coords["bop_id_field"], double_click=True)
            bop_id = extract_bop_id(bop_text) or bop_text.strip()

            if not bop_id:
                print("  ⚠️  Could not auto-detect BOP ID. Please check the save dialog.")
                bop_id = input("     Type the BOP ID manually (or press Enter to skip): ").strip()

            print(f"     ✅ BOP ID: {bop_id}")

            # Step 8: Close save dialog / return to pricing tab
            print("  → Step 8: Returning to pricing view...")
            if coords.get("close_save_dialog", [0, 0]) != [0, 0]:
                safe_click(coords["close_save_dialog"])
            else:
                safe_click(coords["calc_button"])  # Click Calc tab to go back
            time.sleep(1)

            timestamp = datetime.now().strftime("%H:%M:%S")

            result = {
                "key": key,
                "tenor": tenor,
                "band": band,
                "bop_id": bop_id,
                "premium": premium_val,
                "swap_ref": swap_val,
                "timestamp": timestamp,
                "status": "ok" if bop_id else "missing_bop",
            }
            results.append(result)
            if bop_id:
                bop_ids.append(bop_id)

            print(f"  ✅ Done: {structure['description']} → {bop_id}")

        except KeyboardInterrupt:
            print("\n🛑 Bot stopped by user.")
            break
        except Exception as e:
            print(f"  ❌ Error processing {key}: {e}")
            results.append({
                "key": key,
                "tenor": tenor,
                "band": band,
                "bop_id": "",
                "premium": 0.0,
                "swap_ref": 0.0,
                "timestamp": datetime.now().strftime("%H:%M:%S"),
                "status": f"error: {e}",
            })

    # Unregister ESC
    try:
        keyboard.remove_hotkey("esc")
    except Exception:
        pass

    # ---- Final Output ----
    print("\n" + "=" * 70)
    print("  📋  HARVEST RESULTS")
    print("=" * 70)
    print(f"  Processed: {len(results)} / {len(structures)} structures\n")

    for r in results:
        status_icon = "✅" if r["status"] == "ok" else ("🟡" if r["status"] == "dry_run" else "❌")
        print(f"  {status_icon}  {r['key']:<15} BOP: {r['bop_id']:<15} Premium: {r['premium']:<10} Swap: {r['swap_ref']}")

    # Build paste-ready string
    bop_paste_string = ", ".join(bop_ids)
    print(f"\n{'─' * 70}")
    print(f"  📋  PASTE THIS INTO RFQ PLATFORM (Tab 2 → Auto-Populate from BOP):")
    print(f"{'─' * 70}")
    print(f"\n  {bop_paste_string}\n")

    # Also copy to clipboard automatically
    if bop_ids:
        pyperclip.copy(bop_paste_string)
        print(f"  ✅  Copied to clipboard! Just Ctrl+V into the platform.\n")

    # Save to JSON for audit trail
    harvest_output = {
        "harvested_at": datetime.now().isoformat(),
        "structures_count": len(structures),
        "results": results,
        "bop_ids": bop_ids,
        "bop_paste_string": bop_paste_string,
    }
    BOP_OUTPUT_FILE.write_text(json.dumps(harvest_output, indent=2), encoding="utf-8")
    print(f"  💾  Full results saved to: {BOP_OUTPUT_FILE}\n")


# ---------------------------------------------------------------------------
# Structures Editor
# ---------------------------------------------------------------------------
def edit_structures():
    """Allow user to customize tenors, bands, and dates."""
    print("\n" + "=" * 70)
    print("  ⚙️  STRUCTURE CONFIGURATION")
    print("=" * 70)

    tenors_input = input("\n  Enter tenors (comma-separated, e.g. Jan27,Feb27,Mar27,Q127): ").strip()
    bands_input = input("  Enter bands (comma-separated, e.g. -5,-10): ").strip()

    tenors = [t.strip() for t in tenors_input.split(",") if t.strip()] if tenors_input else None
    bands = [b.strip() for b in bands_input.split(",") if b.strip()] if bands_input else None

    structures = build_default_structures(tenors, bands)

    if not structures:
        print("  ❌ No valid structures generated. Check tenor names.")
        return

    print(f"\n  Generated {len(structures)} structures:")
    for s in structures:
        print(f"    {s['key']}: {s['description']} ({s['date_start']} → {s['date_end']})")

    STRUCTURES_FILE.write_text(json.dumps(structures, indent=2), encoding="utf-8")
    print(f"\n  ✅ Saved to: {STRUCTURES_FILE}\n")


# ---------------------------------------------------------------------------
# CLI Entry Point
# ---------------------------------------------------------------------------
def main():
    print("""
╔══════════════════════════════════════════════════════════════════╗
║          Bloomberg OVML → BOP Deal Harvester v1.0               ║
║          Counterparty RFQ Performance Automation Platform       ║
╚══════════════════════════════════════════════════════════════════╝
    """)

    if len(sys.argv) < 2:
        print("  Usage:")
        print("    python bbg_ovml_bot.py calibrate    — Set screen coordinates")
        print("    python bbg_ovml_bot.py structures   — Edit tenors & bands")
        print("    python bbg_ovml_bot.py run           — Run the BOP harvester")
        print("    python bbg_ovml_bot.py dry-run       — Simulate without clicking")
        print("    python bbg_ovml_bot.py status        — Show current config\n")
        return

    command = sys.argv[1].lower()

    if command == "calibrate":
        calibrate()
    elif command == "structures":
        edit_structures()
    elif command == "run":
        run_harvest(dry_run=False)
    elif command in ("dry-run", "dryrun", "test"):
        run_harvest(dry_run=True)
    elif command == "status":
        print(f"  Coords file:     {COORDS_FILE} {'✅ exists' if COORDS_FILE.exists() else '❌ missing'}")
        print(f"  Structures file: {STRUCTURES_FILE} {'✅ exists' if STRUCTURES_FILE.exists() else '❌ missing'}")
        print(f"  Last harvest:    {BOP_OUTPUT_FILE} {'✅ exists' if BOP_OUTPUT_FILE.exists() else '—'}")
        if STRUCTURES_FILE.exists():
            structures = json.loads(STRUCTURES_FILE.read_text(encoding="utf-8"))
            print(f"\n  Configured structures ({len(structures)}):")
            for s in structures:
                print(f"    {s['key']}: {s['description']}")
        if BOP_OUTPUT_FILE.exists():
            harvest = json.loads(BOP_OUTPUT_FILE.read_text(encoding="utf-8"))
            print(f"\n  Last harvest: {harvest.get('harvested_at', '?')}")
            print(f"  BOP IDs: {harvest.get('bop_paste_string', '—')}")
    else:
        print(f"  ❌ Unknown command: '{command}'")
        print("     Try: calibrate, structures, run, dry-run, status")


if __name__ == "__main__":
    main()
