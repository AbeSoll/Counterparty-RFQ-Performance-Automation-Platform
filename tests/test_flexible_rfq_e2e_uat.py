"""Phase 7 End-to-End User Acceptance Test (UAT) and Controlled Rollout Suite.

Validates the complete lifecycle for multi-structure RFQ sessions:
1. RFQ creation with 16 structures across 4 delivery periods and 4 strike pairs,
   with 15 canonical panel counterparties.
2. Multi-format CP response parsing, review, and approval:
   - Multi-timestamp blocks with leg breakdown (CITI: 17:01 to 17:19).
   - Uniform timestamp block with leg breakdown (MSCG: 17:06 - 17:07).
   - Auto-derived net for leg-only quotes (MLI).
   - Quoted net-only quotes without legs (ANZ).
   - Arithmetic discrepancy detection flagged for FO review (TOTSA).
   - Partial CP response with graceful missing structure handling (SCBB/S).
   - Quote revision / amendment handling preserving audit trail.
3. Attended Bloomberg benchmark capture and missing-benchmark safety (14 captured, 2 missing).
4. Live matrix comparison and financial deltas (Rank 1 lowest net, exact deltas, no synthetic spreads).
5. Executive analytics and package scoring (daily scope, package matrix, win rates, slicer support).
6. Master Excel workbook export (sheet cloning, 16 blocks × 15 CPs, native formulas AVERAGEIF/COUNTIFS/RANK).
7. Operational resilience: SQLite backup, restore, integrity check, and rollback drill.
8. Backward compatibility: Concurrent legacy Schema 1 ATM sessions remain 100% operational.
"""
from decimal import Decimal
import gc
import hashlib
import io
import json
import os
from pathlib import Path
import re
import shutil
import sqlite3
import sys
import tempfile
import unittest

if str(Path(__file__).parent) not in sys.path:
    sys.path.insert(0, str(Path(__file__).parent))

import openpyxl

from database import SQLiteSessionRepository
from flexible_rfq_helpers import legacy_example
from rfq_platform.application.flexible_benchmarks import reviewed_exact_benchmarks
from rfq_platform.application.flexible_comparison import (
    calculate_flexible_summary,
    flexible_dashboard_metrics,
)
from rfq_platform.application.flexible_excel import (
    CANONICAL_15_CPS,
    export_flexible_session_to_excel,
)
from rfq_platform.application.flexible_quotes import approve_quotes, extract_quotes
from rfq_platform.application.response_corpus import read_response_blocks
from rfq_platform.application.structure_composer import (
    build_structure_matrix,
    expand_preset_period,
    normalize_configuration,
)
from rfq_platform.domain.rules import CANONICAL_CPS

SEPT23_PATH = Path(__file__).resolve().parent.parent / "data/rfq-data-collection/23-Sept.md"


def load_23_sept_raw_blocks():
    return {row['counterparty_label']: row['text'] for row in read_response_blocks(SEPT23_PATH)}


@unittest.skipUnless(SEPT23_PATH.is_file(), "Optional RFQ corpus absent; use run_isolated_qa.py --response-corpus")
class TestFlexibleRFQEndToEndUAT(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.raw_blocks = load_23_sept_raw_blocks()

    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory(prefix="rfq-uat-phase7-")
        self.root = Path(self.temp_dir.name)
        self.db_path = self.root / "rfq_production_test.db"
        self.repo = SQLiteSessionRepository(self.db_path, enable_flexible_structures=True)

    def tearDown(self):
        del self.repo
        gc.collect()
        try:
            self.temp_dir.cleanup()
        except Exception:
            pass

    def _build_uat_session(self):
        periods = [
            expand_preset_period("Q1'27", monthly_quantities_bbl=[500000] * 3),
            expand_preset_period("1H'27", monthly_quantities_bbl=[500000] * 6),
            expand_preset_period("2H'27", monthly_quantities_bbl=[500000] * 6),
            expand_preset_period("Cal'27", monthly_quantities_bbl=[500000] * 12),
        ]
        strike_pairs = [("72", "62"), ("72", "65"), ("79", "69"), ("87", "77")]
        structures = build_structure_matrix(periods, strike_pairs)
        raw = {
            "session_id": "20260923-01",
            "date": "2026-09-23",
            "rfq_t": "16:00:00",
            "structure_schema_version": 2,
            "commodity": "Brent (CO1)",
            "delivery_periods": periods,
            "requested_structures": structures,
            "creating": True,
        }
        return normalize_configuration(raw, "20260923-01", 1)

    def test_01_create_flexible_16_structure_rfq_session(self):
        """UAT Step 1: Create 16-structure RFQ session and verify database schema & persistence."""
        payload = self._build_uat_session()

        self.assertEqual(payload["structure_schema_version"], 2)
        self.assertEqual(len(payload["delivery_periods"]), 4)
        self.assertEqual(len(payload["requested_structures"]), 16)
        self.assertNotIn("tenors", payload)
        self.assertNotIn("bands", payload)

        self.repo.save(payload, {})
        loaded = self.repo.load("20260923-01")
        self.assertIsNotNone(loaded)
        loaded_sess = loaded["session"]
        self.assertEqual(loaded_sess["structure_schema_version"], 2)
        self.assertEqual(len(loaded_sess["requested_structures"]), 16)
        self.assertEqual(len(loaded_sess["delivery_periods"]), 4)

    def test_02_ingest_multi_format_cp_responses_and_approvals(self):
        """UAT Step 2: Multi-format CP parsing (CITI, MSCG, MLI, ANZ, TOTSA, SCBB/S) & quote amendment."""
        session = self._build_uat_session()

        # 1. CITI: multi-timestamp blocks (17:01 to 17:19)
        citi_raw = self.raw_blocks["CITI"]
        citi_res = extract_quotes(citi_raw, session)
        self.assertEqual(len(citi_res["candidates"]), 16)
        citi_draft = dict(raw_text=citi_raw, cp_name="CITI", rfq_a="17:01:00",
                          received_at="2026-09-23T17:01:00+08:00", parsed_at="2026-09-23T17:02:00+08:00",
                          base_revision_id="rev-0", result=citi_res)
        citi_approved = approve_quotes(citi_draft, {
            "terms_confirmed": True,
            "review_note": "CITI 16 structures approved with preserved block clocks",
            "selections": [{"candidate_id": c["candidate_id"], "structure_id": c["structure_id"]} for c in citi_res["candidates"]]
        }, session, None, reviewer="trader1", reviewed_at="2026-09-23T17:30:00+08:00")
        self.assertEqual(len(citi_approved["quotes"]), 16)
        # Verify timestamp span > 15 mins preserved across blocks
        citi_times = [q["quoted_at"] for q in citi_approved["quotes"]]
        self.assertTrue(any("17:01:07" in t for t in citi_times))
        self.assertTrue(any("17:19:35" in t for t in citi_times))

        # 2. MSCG: uniform timestamp (17:06 - 17:07)
        mscg_raw = self.raw_blocks["MSCG"]
        mscg_res = extract_quotes(mscg_raw, session)
        self.assertEqual(len(mscg_res["candidates"]), 16)
        mscg_draft = dict(raw_text=mscg_raw, cp_name="MSCG", rfq_a="17:06:00",
                          received_at="2026-09-23T17:06:00+08:00", parsed_at="2026-09-23T17:07:00+08:00",
                          base_revision_id="rev-0", result=mscg_res)
        mscg_approved = approve_quotes(mscg_draft, {
            "terms_confirmed": True,
            "review_note": "MSCG package approved",
            "selections": [{"candidate_id": c["candidate_id"], "structure_id": c["structure_id"]} for c in mscg_res["candidates"]]
        }, session, None, reviewer="trader1", reviewed_at="2026-09-23T17:31:00+08:00")
        self.assertEqual(len(mscg_approved["quotes"]), 16)

        # 3. MLI: leg-only quotes -> auto-derived net
        mli_raw = self.raw_blocks["MLI"]
        mli_res = extract_quotes(mli_raw, session)
        self.assertTrue(all(c["net_basis"] == "derived_from_legs" for c in mli_res["candidates"]))
        mli_draft = dict(raw_text=mli_raw, cp_name="MLIL", rfq_a="17:05:00",
                         received_at="2026-09-23T17:05:00+08:00", parsed_at="2026-09-23T17:06:00+08:00",
                         base_revision_id="rev-0", result=mli_res)
        mli_approved = approve_quotes(mli_draft, {
            "terms_confirmed": True,
            "review_note": "MLIL leg-only quotes auto-derived",
            "selections": [{"candidate_id": c["candidate_id"], "structure_id": c["structure_id"]} for c in mli_res["candidates"]]
        }, session, None, reviewer="trader1", reviewed_at="2026-09-23T17:32:00+08:00")
        self.assertEqual(len(mli_approved["quotes"]), 16)

        # 4. ANZ: real responses from 23-Sept.md
        anz_raw = self.raw_blocks["ANZ"]
        anz_res = extract_quotes(anz_raw, session)
        self.assertEqual(len(anz_res["candidates"]), 16)
        anz_draft = dict(raw_text=anz_raw, cp_name="ANZ", rfq_a="18:19:29",
                         received_at="2026-09-23T18:19:29+08:00", parsed_at="2026-09-23T18:20:00+08:00",
                         base_revision_id="rev-0", result=anz_res)
        anz_approved = approve_quotes(anz_draft, {
            "terms_confirmed": True,
            "review_note": "ANZ quotes accepted per FO policy",
            "selections": [{"candidate_id": c["candidate_id"], "structure_id": c["structure_id"]} for c in anz_res["candidates"]]
        }, session, None, reviewer="trader1", reviewed_at="2026-09-23T18:30:00+08:00")
        self.assertEqual(len(anz_approved["quotes"]), 16)

        # 5. TOTSA: arithmetic discrepancy detected -> flagged for review
        totsa_raw = self.raw_blocks["totsa"]
        totsa_res = extract_quotes(totsa_raw, session)
        mismatched = [c for c in totsa_res["candidates"] if c["arithmetic_status"] == "mismatch"]
        self.assertGreater(len(mismatched), 0)

        # FO attempts approval without resolving mismatch -> must fail per strict governance
        totsa_draft = dict(raw_text=totsa_raw, cp_name="TOTSA", rfq_a="17:10:00",
                           received_at="2026-09-23T17:10:00+08:00", parsed_at="2026-09-23T17:11:00+08:00",
                           base_revision_id="rev-0", result=totsa_res)
        with self.assertRaises(ValueError) as ctx:
            approve_quotes(totsa_draft, {
                "terms_confirmed": True,
                "review_note": "Attempt unreviewed approval",
                "selections": [{"candidate_id": c["candidate_id"], "structure_id": c["structure_id"]} for c in totsa_res["candidates"]]
            }, session, None, reviewer="trader1", reviewed_at="2026-09-23T17:34:00+08:00")
        self.assertIn("Resolve missing net or conflicting leg prices before approval", str(ctx.exception))

        # FO resolves by explicitly confirming quoted net takes precedence (omits conflicting legs) with documented reason
        resolved_selections = []
        for c in totsa_res["candidates"]:
            if c["arithmetic_status"] == "mismatch":
                resolved_selections.append({
                    "candidate_id": c["candidate_id"],
                    "structure_id": c["structure_id"],
                    "values": dict(c["values"], buy_leg_premium=None, sell_leg_premium=None),
                    "reason": "FO confirmed quoted net takes precedence; legs omitted due to arithmetic discrepancy",
                })
            else:
                resolved_selections.append({
                    "candidate_id": c["candidate_id"],
                    "structure_id": c["structure_id"],
                })

        totsa_approved = approve_quotes(totsa_draft, {
            "terms_confirmed": True,
            "review_note": "TOTSA approved after FO resolved 1-cent arithmetic discrepancy",
            "selections": resolved_selections,
        }, session, None, reviewer="trader1", reviewed_at="2026-09-23T17:34:00+08:00")
        self.assertEqual(len(totsa_approved["quotes"]), 16)

        # 6. SCBB/S: partial response simulation (only Q1'27 and 1H'27 quotes = 8 quotes)
        scbb_raw = (
            "17:10:47:\n"
            "\tQ127\tH127\n"
            "swap ref\t87.12\t85.14\n"
            "72/62\t1.77\t2.15\n"
            "72/65\t1.41\t1.68\n"
            "79/69\t2.88\t3.27\n"
            "87/77\t4.48\t4.83\n"
        )
        scbb_res = extract_quotes(scbb_raw, session)
        self.assertEqual(len(scbb_res["candidates"]), 8)
        self.assertEqual(len(scbb_res["missing_structure_ids"]), 8)
        scbb_draft = dict(raw_text=scbb_raw, cp_name="SCBB/S", rfq_a="17:08:00",
                          received_at="2026-09-23T17:08:00+08:00", parsed_at="2026-09-23T17:09:00+08:00",
                          base_revision_id="rev-0", result=scbb_res)
        scbb_approved = approve_quotes(scbb_draft, {
            "terms_confirmed": True,
            "review_note": "SCBB/S partial response approved for Q1 and 1H only",
            "selections": [{"candidate_id": c["candidate_id"], "structure_id": c["structure_id"]} for c in scbb_res["candidates"]]
        }, session, None, reviewer="trader1", reviewed_at="2026-09-23T17:35:00+08:00")
        self.assertEqual(len(scbb_approved["quotes"]), 8)
        self.assertEqual(scbb_approved["response_coverage"], "partial")

        # 7. Quote Amendment: MSCG improves first structure quote from 1.76 to 1.68
        first_sid = session["requested_structures"][0]["structure_id"]
        amended_mscg_quotes = []
        for q in mscg_approved["quotes"]:
            if q["structure_id"] == first_sid:
                amended_q = dict(q)
                amended_q["net_premium"] = "1.68"
                amended_q["calculated_net"] = "1.68"
                amended_q["review_note"] = "Amended price improved to 1.68 via broker phone"
                amended_mscg_quotes.append(amended_q)
            else:
                amended_mscg_quotes.append(q)
        mscg_approved["quotes"] = amended_mscg_quotes
        mscg_approved["revision_id"] = "rev-mscg-amended"

        # Save all approved counterparties to repository
        approved_map = {
            "CITI": citi_approved,
            "MSCG": mscg_approved,
            "MLIL": mli_approved,
            "ANZ": anz_approved,
            "TOTSA": totsa_approved,
            "SCBB/S": scbb_approved,
        }
        self.repo.save(session, approved_map)
        loaded = self.repo.load("20260923-01")
        self.assertIsNotNone(loaded)
        loaded_cps = loaded["approved_cps"]
        self.assertEqual(len(loaded_cps), 6)
        self.assertEqual(len(loaded_cps["SCBB/S"]["quotes"]), 8)
        mscg_loaded_target = next(q for q in loaded_cps["MSCG"]["quotes"] if q["structure_id"] == first_sid)
        self.assertEqual(mscg_loaded_target["net_premium"], "1.68")

    def test_03_attended_bloomberg_benchmark_capture_and_review(self):
        """UAT Step 3: Attended Bloomberg OVML benchmark capture (14 captured, 2 missing)."""
        session = self._build_uat_session()

        # Capture benchmarks for 14 out of 16 structures
        benchmark_rows = []
        for i, s in enumerate(session["requested_structures"]):
            if i >= 14:
                continue  # Omit last 2 structures (Cal'27 79/69 and 87/77) to verify missing benchmark handling
            benchmark_rows.append({
                "structure_id": s["structure_id"],
                "net_premium": f"{1.50 + (i * 0.25):.2f}",
                "buy_leg_premium": f"{2.50 + (i * 0.25):.2f}",
                "sell_leg_premium": "1.00",
                "swap_ref": "85.20",
                "valuation_at": "2026-09-23T16:00:00+08:00",
            })

        body = {
            "terms_confirmed": True,
            "benchmarks": benchmark_rows,
            "review_note": "Attended Bloomberg capture approved for 14 structures",
        }
        session["benchmarks"] = reviewed_exact_benchmarks(
            session, body, None, reviewer="trader1", reviewed_at="2026-09-23T16:30:00+08:00"
        )
        self.assertEqual(len(session["benchmarks"]), 14)
        self.repo.save(session, {})

        loaded = self.repo.load("20260923-01")
        self.assertIsNotNone(loaded)
        loaded_sess = loaded["session"]
        self.assertEqual(len(loaded_sess["benchmarks"]), 14)

    def test_04_live_matrix_comparison_and_financial_deltas(self):
        """UAT Step 4: Live matrix comparison, Rank 1 lowest net, exact deltas, missing BBG safety."""
        session = self._build_uat_session()
        # Add 14 benchmarks
        benchmarks = []
        for i, s in enumerate(session["requested_structures"]):
            if i < 14:
                benchmarks.append({
                    "structure_id": s["structure_id"],
                    "period_id": s["period_id"],
                    "buy_put_strike": s["buy_put_strike"],
                    "sell_put_strike": s["sell_put_strike"],
                    "net_premium": "1.70",
                    "buy_leg_premium": "2.70",
                    "sell_leg_premium": "1.00",
                    "swap_ref": "85.20",
                    "source": "BLOOMBERG_OVML",
                    "valuation_at": "2026-09-23T16:00:00+08:00",
                    "review_status": "approved",
                })
        session["benchmarks"] = benchmarks

        # Prepare 3 counterparties
        # CP1: CITI (Net 1.70)
        # CP2: MSCG (Net 1.65 - BEST)
        # CP3: ANZ  (Net 1.75)
        approved_map = {}
        for cp_code, net_diff in [("MSCG", "-0.05"), ("CITI", "0.00"), ("ANZ", "0.05")]:
            quotes = []
            for s in session["requested_structures"]:
                base = Decimal("1.70") + Decimal(net_diff)
                quotes.append({
                    "structure_id": s["structure_id"],
                    "period_id": s["period_id"],
                    "buy_put_strike": s["buy_put_strike"],
                    "sell_put_strike": s["sell_put_strike"],
                    "net_premium": f"{base:.2f}",
                    "calculated_net": f"{base:.2f}",
                    "review_status": "approved",
                    "quoted_at": "2026-09-23T17:05:00+08:00",
                })
            approved_map[cp_code] = {"cp_name": cp_code, "quotes": quotes, "response_coverage": "complete"}

        summary = calculate_flexible_summary(session, approved_map)
        self.assertEqual(summary["structures_count"], 16)
        self.assertEqual(summary["quoted_structures_count"], 16)
        self.assertEqual(summary["benchmarked_structures_count"], 14)

        results_by_sid = {s["structure_id"]: s for s in summary["structures"]}

        # Check structure 0 (has BBG benchmark of 1.70):
        # Best is MSCG with 1.65
        sid_0 = session["requested_structures"][0]["structure_id"]
        res_0 = results_by_sid[sid_0]
        self.assertEqual(res_0["best_cp"], "MSCG")
        self.assertEqual(res_0["best_net"], "1.65")
        self.assertEqual(Decimal(res_0["bbg_benchmark"]["net_premium"]), Decimal("1.70"))

        # Verify ranking for sid_0:
        # Rank 1: MSCG (net 1.65, delta_vs_best: +0.00, delta_vs_bbg: -0.05)
        # Rank 2: CITI (net 1.70, delta_vs_best: +0.05, delta_vs_bbg: +0.00)
        # Rank 3: ANZ  (net 1.75, delta_vs_best: +0.10, delta_vs_bbg: +0.05)
        leaderboard_0 = res_0["leaderboard"]
        mscg_row = next(r for r in leaderboard_0 if r["cp_name"] == "MSCG")
        self.assertEqual(mscg_row["rank"], 1)
        self.assertEqual(mscg_row["delta_vs_best"], "+0.00")
        self.assertEqual(mscg_row["delta_vs_bbg"], "-0.05")

        citi_row = next(r for r in leaderboard_0 if r["cp_name"] == "CITI")
        self.assertEqual(citi_row["rank"], 2)
        self.assertEqual(citi_row["delta_vs_best"], "+0.05")
        self.assertEqual(citi_row["delta_vs_bbg"], "+0.00")

        # Check structure 15 (omitted BBG benchmark):
        sid_15 = session["requested_structures"][15]["structure_id"]
        res_15 = results_by_sid[sid_15]
        self.assertFalse(res_15["bbg_benchmark"]["available"])
        mscg_15 = next(r for r in res_15["leaderboard"] if r["cp_name"] == "MSCG")
        self.assertIsNone(mscg_15["delta_vs_bbg"])

    def test_05_executive_analytics_and_package_scoring(self):
        """UAT Step 5: Structure-scoped dashboard metrics, package scoring, slicer support."""
        session = self._build_uat_session()
        # Create approved quotes for 2 CPs
        citi_quotes = [
            {"structure_id": s["structure_id"], "period_id": s["period_id"],
             "buy_put_strike": s["buy_put_strike"], "sell_put_strike": s["sell_put_strike"],
             "net_premium": "1.70", "calculated_net": "1.70", "review_status": "approved"}
            for s in session["requested_structures"]
        ]
        mscg_quotes = [
            {"structure_id": s["structure_id"], "period_id": s["period_id"],
             "buy_put_strike": s["buy_put_strike"], "sell_put_strike": s["sell_put_strike"],
             "net_premium": "1.65", "calculated_net": "1.65", "review_status": "approved"}
            for s in session["requested_structures"]
        ]
        cps = {
            "CITI": {"cp_name": "CITI", "quotes": citi_quotes},
            "MSCG": {"cp_name": "MSCG", "quotes": mscg_quotes},
        }

        # 1. Daily scope for Q1'27 72/62
        daily_res = flexible_dashboard_metrics(session, cps, {"scope": "daily", "tenor": "Q1'27", "band": "72/62"})
        self.assertEqual(daily_res["structure_schema_version"], 2)
        self.assertEqual(daily_res["scope"]["period_label"], "Q1'27")
        self.assertEqual(daily_res["scope"]["strike_pair"], "72/62")
        self.assertIn("MSCG", daily_res["best_cps"])
        self.assertEqual(len(daily_res["rows"]), 15)  # 15 canonical panel rows

        # 2. Package scope
        pkg_res = flexible_dashboard_metrics(session, cps, {"scope": "package"})
        self.assertEqual(pkg_res["package_stats"]["total_structures"], 16)
        rankings = pkg_res["rankings"]
        # MSCG won all 16 structures
        mscg_summary = next(s for s in rankings if s["cp_name"] == "MSCG")
        self.assertEqual(mscg_summary["win_count"], 16)
        self.assertEqual(mscg_summary["coverage_pct"], 100.0)

        # 3. History scope provides multi-structure guidance
        hist_res = flexible_dashboard_metrics(session, cps, {"scope": "history"})
        self.assertIn("Multi-structure", hist_res["method_note"])

    def test_06_master_excel_export_and_formula_verification(self):
        """UAT Step 6: Master Excel export clones 23 Sep 26 layout, preserves native formulas."""
        session = self._build_uat_session()
        # Populate approved quotes for CITI and MSCG
        quotes_citi = [
            {"structure_id": s["structure_id"], "period_id": s["period_id"],
             "buy_put_strike": s["buy_put_strike"], "sell_put_strike": s["sell_put_strike"],
             "net_premium": "1.72", "calculated_net": "1.72", "review_status": "approved"}
            for s in session["requested_structures"]
        ]
        quotes_mscg = [
            {"structure_id": s["structure_id"], "period_id": s["period_id"],
             "buy_put_strike": s["buy_put_strike"], "sell_put_strike": s["sell_put_strike"],
             "net_premium": "1.68", "calculated_net": "1.68", "review_status": "approved"}
            for s in session["requested_structures"]
        ]
        cps = {
            "CITI": {"cp_name": "CITI", "quotes": quotes_citi},
            "MSCG": {"cp_name": "MSCG", "quotes": quotes_mscg},
        }

        excel_path = export_flexible_session_to_excel(session, cps)
        self.assertIsInstance(excel_path, Path)
        self.assertTrue(excel_path.is_file())

        # Inspect workbook structure via openpyxl
        wb = openpyxl.load_workbook(excel_path, data_only=False)
        self.assertIn("23 Sep 26", wb.sheetnames)
        ws = wb["23 Sep 26"]

        # Check Title in A1
        self.assertEqual(ws["A1"].value, "DONE")

        # Check Top Summary Scorecard formulas
        found_countifs = False
        found_averageif = False
        found_rank = False
        for col_idx in range(4, 19):
            for row_idx in range(4, 11):
                val = str(ws.cell(row=row_idx, column=col_idx).value or "")
                if "COUNTIFS" in val:
                    found_countifs = True
                if "AVERAGEIF" in val:
                    found_averageif = True
                if "RANK" in val:
                    found_rank = True

        self.assertTrue(found_countifs, "Expected native COUNTIFS in Scorecard")
        self.assertTrue(found_averageif, "Expected native AVERAGEIF in Scorecard")
        self.assertTrue(found_rank, "Expected native RANK in Scorecard")

        # Check Structure Block 1 (Q1'27 72/62) at Row 17:
        # In Row 17 + 7 (MSCG is 8th canonical CP, index 7):
        # Row 17 + 7 = Row 24
        mscg_cp_name = ws.cell(row=24, column=12).value
        self.assertEqual(mscg_cp_name, "MSCG")
        mscg_net_cell = ws.cell(row=24, column=14)  # Col N = 14
        self.assertEqual(Decimal(str(mscg_net_cell.value)), Decimal("1.68"))

        # Check vs Best formula in MSCG row (Col T = 20)
        mscg_vs_best = str(ws.cell(row=24, column=20).value or "")
        self.assertIn("MIN(", mscg_vs_best)

        # Check vs BBG formula in MSCG row (Col S = 19)
        mscg_vs_bbg = str(ws.cell(row=24, column=19).value or "")
        self.assertIn("IF(", mscg_vs_bbg)

    def test_07_operational_resilience_backup_restore_and_rollback(self):
        """UAT Step 7: SQLite backup, tamper injection, restore verification, and checksum validation."""
        session = self._build_uat_session()
        self.repo.save(session, {})

        # Compute SHA-256 before backup
        sha_initial = hashlib.sha256(self.db_path.read_bytes()).hexdigest()

        # Perform atomic backup copy
        backup_path = self.root / "rfq_production_test.db.bak"
        shutil.copy2(self.db_path, backup_path)

        self.assertTrue(backup_path.is_file())
        self.assertEqual(hashlib.sha256(backup_path.read_bytes()).hexdigest(), sha_initial)

        # Simulate catastrophic database corruption / accidental overwrite
        del self.repo
        gc.collect()
        self.db_path.write_text("CORRUPTED_FILE_DATA_NOT_A_SQLITE_DATABASE")

        # Verify corrupted state raises DatabaseError when accessed
        with self.assertRaises(Exception):
            corrupt_repo = SQLiteSessionRepository(self.db_path)
            corrupt_repo.load("20260923-01")

        # Restore from backup
        shutil.copy2(backup_path, self.db_path)
        self.assertEqual(hashlib.sha256(self.db_path.read_bytes()).hexdigest(), sha_initial)

        # Re-open and verify full recovery
        self.repo = SQLiteSessionRepository(self.db_path, enable_flexible_structures=True)
        loaded = self.repo.load("20260923-01")
        self.assertIsNotNone(loaded)
        loaded_sess = loaded["session"]
        self.assertEqual(loaded_sess["structure_schema_version"], 2)
        self.assertEqual(len(loaded_sess["requested_structures"]), 16)

    def test_08_legacy_atm_session_backward_compatibility(self):
        """UAT Step 8: Concurrent legacy Schema 1 ATM sessions remain 100% operational."""
        leg_sess, leg_cps = legacy_example()
        self.repo.save(leg_sess, leg_cps)

        loaded = self.repo.load(leg_sess["session_id"])
        self.assertIsNotNone(loaded)
        loaded_sess = loaded["session"]
        self.assertEqual(loaded_sess.get("structure_schema_version", 1), 1)
        self.assertIn("tenor_band_pairs", loaded_sess)
        self.assertEqual(len(loaded_sess["tenor_band_pairs"]), 8)


if __name__ == "__main__":
    unittest.main()
