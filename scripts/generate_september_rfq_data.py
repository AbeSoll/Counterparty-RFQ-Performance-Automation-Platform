"""Generate realistic synthetic RFQ sessions for September 2026.

Simulates Front-Office desk reality for Brent APO Put Spread Hedging:
- 22 weekdays in September 2026 (Mon-Fri only).
- 1, 2, or 3 sessions per day (total 38 sessions).
- 3 Session Archetypes:
  1. "The Best with The Best" (Tier-1 Market Maker battles)
  2. "Yang Teruk dengan Yang Teruk" (Secondary panel testing / price discovery)
  3. "Cross-Tier / Broad Panel" (Mixed linking sessions for network connectedness)
- 100% strike-matched against Bloomberg benchmarks for valid pairwise comparisons.
- Persisted via SessionManager into SQLite rfq_platform.db with backups.
"""

import math
import random
import shutil
import sys
from datetime import date, datetime, timedelta
from pathlib import Path
from decimal import Decimal

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from session_manager import SessionManager, DEFAULT_DB_PATH
from rfq_platform.domain.rules import CANONICAL_CPS, CP_CLASSIFICATION

# Counterparty Tiering for FO Desk Reality
TIER_1_BEST = ["SCBB/S", "MACQ", "MERC", "NATIXIS", "ICBC"]
TIER_2_MID = ["JPM", "MSCG", "SUMI", "CITI"]
TIER_3_SECONDARY = ["ANZ", "BNP", "CIMB/I", "MLIL", "ENGIE", "TOTSA"]

# CP delta profiles (mean, std_dev) in USD/bbl relative to BBG Mid
CP_SPREAD_PROFILES = {
    # Tier 1: Aggressive market makers (tightest, often beat BBG)
    "SCBB/S":  (-0.024, 0.012),
    "MACQ":    (-0.018, 0.014),
    "MERC":    (-0.012, 0.014),
    "NATIXIS": (-0.006, 0.016),
    "ICBC":    (+0.004, 0.015),
    # Tier 2: Consistent mid-tier competitors
    "JPM":     (+0.016, 0.015),
    "MSCG":    (+0.026, 0.018),
    "SUMI":    (+0.032, 0.018),
    "CITI":    (+0.038, 0.020),
    # Tier 3: Secondary panel (wider spreads, occasional price improvement)
    "ANZ":     (+0.052, 0.020),
    "BNP":     (+0.058, 0.022),
    "CIMB/I":  (+0.062, 0.022),
    "MLIL":    (+0.068, 0.024),
    "ENGIE":   (+0.074, 0.025),
    "TOTSA":   (+0.080, 0.028),
}

STRUCTURE_TENORS = ["Jan27", "Feb27", "Mar27", "Q127"]
STRUCTURE_BANDS = ["-5", "-10"]


def get_september_schedule(year: int = 2026, month: int = 9):
    """Return list of (session_date, rfq_t, archetype). Defaults to September 2026."""
    import calendar
    num_days = calendar.monthrange(year, month)[1]
    weekdays = [date(year, month, d) for d in range(1, num_days + 1) if date(year, month, d).weekday() < 5]
    schedule = []

    if year == 2026 and month == 9:
        # Map each weekday to session count and archetypes
        # 10 days with 1 session, 9 days with 2 sessions, 3 days with 3 sessions = 38 sessions total
        day_archetypes = {
            # Week 1
            1: [("10:30:00", "best_vs_best"), ("16:30:00", "cross_tier")],
            2: [("16:30:00", "secondary_battle")],
            3: [("10:30:00", "cross_tier"), ("16:30:00", "best_vs_best")],
            4: [("16:00:00", "secondary_battle")],
            # Week 2
            7: [("10:30:00", "cross_tier"), ("16:30:00", "best_vs_best")],
            8: [("16:30:00", "secondary_battle")],
            9: [("10:30:00", "best_vs_best"), ("16:30:00", "cross_tier"), ("20:30:00", "secondary_battle")],
            10: [("10:30:00", "secondary_battle"), ("16:30:00", "best_vs_best")],
            11: [("16:00:00", "cross_tier")],
            # Week 3
            14: [("10:30:00", "best_vs_best"), ("16:30:00", "secondary_battle")],
            15: [("16:30:00", "cross_tier")],
            16: [("10:30:00", "cross_tier"), ("16:30:00", "best_vs_best")],
            17: [("10:30:00", "secondary_battle"), ("16:30:00", "best_vs_best"), ("20:30:00", "cross_tier")],
            18: [("16:00:00", "secondary_battle")],
            # Week 4
            21: [("10:30:00", "cross_tier"), ("16:30:00", "best_vs_best")],
            22: [("16:30:00", "secondary_battle")],
            23: [("10:30:00", "best_vs_best"), ("16:30:00", "cross_tier")],
            24: [("10:30:00", "secondary_battle"), ("16:30:00", "best_vs_best"), ("20:30:00", "secondary_battle")],
            25: [("16:00:00", "cross_tier")],
            # Week 5
            28: [("10:30:00", "best_vs_best"), ("16:30:00", "cross_tier")],
            29: [("16:30:00", "secondary_battle")],
            30: [("10:30:00", "cross_tier"), ("16:30:00", "best_vs_best")],
        }

        for current_date in weekdays:
            day_num = current_date.day
            sessions_for_day = day_archetypes.get(day_num, [("16:30:00", "cross_tier")])
            for t_str, archetype in sessions_for_day:
                schedule.append((current_date, t_str, archetype))
    else:
        # Generalized dynamic archetype distribution for parameterized test/fiscal months
        archetype_cycle = ["best_vs_best", "cross_tier", "secondary_battle"]
        for idx, current_date in enumerate(weekdays):
            arch1 = archetype_cycle[idx % len(archetype_cycle)]
            schedule.append((current_date, "10:30:00", arch1))
            if idx % 2 == 0:
                arch2 = archetype_cycle[(idx + 1) % len(archetype_cycle)]
                schedule.append((current_date, "16:30:00", arch2))

    return schedule


def select_panel_for_archetype(archetype, rng):
    """Pick invited CPs according to FO manager's clustering strategy."""
    if archetype == "best_vs_best":
        # The Best with The Best: 4 to 5 Tier-1 CPs fighting directly
        k = rng.choice([4, 5])
        invited = set(rng.sample(TIER_1_BEST, min(k, len(TIER_1_BEST))))
        # Occasionally add 1 competitive Tier-2 CP (e.g. JPM) to test boundary
        if rng.random() < 0.35:
            invited.add(rng.choice(["JPM", "MSCG"]))
        return sorted(invited)

    elif archetype == "secondary_battle":
        # Yang Teruk dengan Yang Teruk: 4 to 6 Tier-2 and Tier-3 CPs
        # No Tier-1 CPs in the room!
        pool = TIER_2_MID + TIER_3_SECONDARY
        k = rng.choice([5, 6])
        return sorted(set(rng.sample(pool, min(k, len(pool)))))

    else:  # cross_tier / broad panel
        # Mixed: 2 Tier-1 + 2 Tier-2 + 2 Tier-3
        t1 = rng.sample(TIER_1_BEST, 2)
        t2 = rng.sample(TIER_2_MID, 2)
        t3 = rng.sample(TIER_3_SECONDARY, 2)
        return sorted(set(t1 + t2 + t3))


def generate_september_dataset(db_path=None, seed=202609, year: int = 2026, month: int = 9):
    """Generate and commit RFQ sessions for the specified fiscal month (defaults to September 2026)."""
    rng = random.Random(seed)
    sm = SessionManager(db_path=db_path)

    # Backup database first
    actual_db = sm.db_path
    backup_path = actual_db.parent / f"{actual_db.name}.bak_before_{year}_{month:02d}"
    if actual_db.exists() and not backup_path.exists():
        shutil.copy2(actual_db, backup_path)
        print(f"[Backup] Database backed up to {backup_path}")

    schedule = get_september_schedule(year=year, month=month)
    print(f"[Plan] Generating {len(schedule)} sessions across {year}-{month:02d}...")

    generated_session_ids = []

    for idx, (curr_date, rfq_t, archetype) in enumerate(schedule, start=1):
        date_str = curr_date.strftime("%Y-%m-%d")
        seq = sm.next_exercise_sequence(date_str)
        session_id = sm.build_session_id(date_str, seq)

        # Base Brent swap curve evolution
        # Starts around $81.50, oscillates between $77.80 and $83.60
        brent_base = 80.50 + 2.4 * math.sin(idx * 0.38) + 0.9 * math.cos(idx * 0.85)

        # Structure curves
        tenor_offsets = {
            "Jan27": +0.48,
            "Feb27": -0.36,
            "Mar27": -1.15,
            "Q127":  -0.34,
        }

        # Build Bloomberg benchmarks
        bbg_benchmarks = {}
        tenor_band_pairs = []
        for tenor in STRUCTURE_TENORS:
            t_swap = round(brent_base + tenor_offsets[tenor], 3)
            for band in STRUCTURE_BANDS:
                key = f"{tenor}|{band}"
                band_width = abs(float(band))
                atm_strike = t_swap
                lower_strike = round(atm_strike - band_width, 3)

                # Realistic Brent put spread premium (~2.35 - 2.65 for -5; ~4.30 - 4.65 for -10)
                if band == "-5":
                    bbg_prem = round(2.38 + (t_swap - 78.0) * 0.032 + rng.uniform(-0.03, 0.03), 3)
                else:
                    bbg_prem = round(4.35 + (t_swap - 78.0) * 0.045 + rng.uniform(-0.04, 0.04), 3)

                bbg_benchmarks[key] = {
                    "atm_strike": str(atm_strike),
                    "lower_strike": str(lower_strike),
                    "swap_ref": str(atm_strike),
                    "premium": str(bbg_prem),
                    "band": band,
                    "tenor": tenor,
                    "timestamp": rfq_t,
                }
                tenor_band_pairs.append({"band": band, "tenor": tenor})

        # Select Counterparty Panel
        invited_cps = select_panel_for_archetype(archetype, rng)

        # Build cp_dispositions
        cp_dispositions = {}
        for cp in CANONICAL_CPS:
            if cp not in invited_cps:
                cp_dispositions[cp] = "uninvited"

        # Construct CP Responses & Quotes
        approved_cps = {}
        base_time = datetime.strptime(rfq_t, "%H:%M:%S")

        for cp in invited_cps:
            # 3% chance of decline, 2% chance of no-response
            p_action = rng.random()
            if p_action < 0.03:
                cp_dispositions[cp] = "declined"
                continue
            elif p_action < 0.05:
                cp_dispositions[cp] = "no_response"
                continue

            # Active Quoted response
            cp_dispositions[cp] = "quoted"
            mins_later = rng.randint(4, 22)
            arrival_dt = base_time + timedelta(minutes=mins_later)
            rfq_a_str = arrival_dt.strftime("%H:%M:%S")

            mean_delta, std_delta = CP_SPREAD_PROFILES.get(cp, (0.04, 0.02))
            # Session-level sentiment for this CP
            session_cp_bias = rng.gauss(mean_delta, std_delta)

            quotes = []
            for pair in tenor_band_pairs:
                key = f"{pair['tenor']}|{pair['band']}"
                bbg_item = bbg_benchmarks[key]
                bbg_atm = float(bbg_item["atm_strike"])
                bbg_lower = float(bbg_item["lower_strike"])
                bbg_p = float(bbg_item["premium"])

                # Structure-level slight variation (+/- 0.004)
                quote_delta = session_cp_bias + rng.uniform(-0.005, 0.005)
                cp_premium = round(max(0.10, bbg_p + quote_delta), 3)

                quotes.append({
                    "tenor": pair["tenor"],
                    "band": pair["band"],
                    "atm_strike": bbg_atm,       # Strict strike-matching!
                    "lower_strike": bbg_lower,   # Strict strike-matching!
                    "swap_ref": round(bbg_atm + rng.uniform(-0.08, 0.08), 2),
                    "premium": cp_premium,
                    "quote_type": "Indic",
                    "is_synthetic": False,
                })

            approved_cps[cp] = {
                "cp_name": cp,
                "rfq_a": rfq_a_str,
                "approved_at": f"{date_str}T{rfq_a_str}",
                "confidence": 1.0,
                "quotes": quotes,
            }

        session_dict = {
            "session_id": session_id,
            "date": date_str,
            "exercise_sequence": seq,
            "rfq_t": rfq_t,
            "commodity": "Brent Crude Oil",
            "tenors": STRUCTURE_TENORS,
            "bands": STRUCTURE_BANDS,
            "tenor_band_pairs": tenor_band_pairs,
            "expected_quote_count": len(tenor_band_pairs),
            "bbg_benchmarks": bbg_benchmarks,
            "cp_dispositions": cp_dispositions,
            "source_workbook": "Synthetic_GCEM_Sep2026.xlsx",
            "source_sheet_name": f"RFQ_{curr_date.strftime('%d%b')}_{seq}",
        }
        # This generator is a historical fixture, so retain the full panel
        # snapshot even when the live directory has since retired a CP.
        session_dict['counterparty_snapshot'] = {
            cp: {'code': cp, 'name': cp, 'classification': CP_CLASSIFICATION[cp],
                 'active': True, 'provenance': 'synthetic_fixture'}
            for cp in CANONICAL_CPS
        }

        # Save session transactionally
        sm.save_session(session_dict, approved_cps, event_type="synthetic_sep2026_generated")
        generated_session_ids.append(session_id)
        if idx % 5 == 0 or idx == len(schedule):
            print(f"  [Saved] {idx}/{len(schedule)}: {session_id} ({archetype}) -> {len(approved_cps)} quoted CPs")

    print(f"\n[Success] Successfully generated {len(generated_session_ids)} sessions for September 2026!")
    return generated_session_ids


if __name__ == "__main__":
    generate_september_dataset()
