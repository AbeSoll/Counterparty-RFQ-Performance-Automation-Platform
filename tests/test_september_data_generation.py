import unittest
import tempfile
import sqlite3
from pathlib import Path
from session_manager import SessionManager
from scripts.generate_september_rfq_data import (
    get_september_schedule,
    select_panel_for_archetype,
    generate_september_dataset,
    TIER_1_BEST,
    TIER_2_MID,
    TIER_3_SECONDARY,
)
from dashboard_metrics import history
import random


class TestSeptemberDataGeneration(unittest.TestCase):
    def test_schedule_weekdays_only(self):
        schedule = get_september_schedule()
        self.assertEqual(len(schedule), 38)
        for s_date, rfq_t, archetype in schedule:
            # Must be Monday (0) to Friday (4)
            self.assertLess(s_date.weekday(), 5)
            self.assertIn(archetype, ["best_vs_best", "secondary_battle", "cross_tier"])

    def test_archetype_panel_selection(self):
        rng = random.Random(42)
        # 1. Best vs Best: must only contain Tier 1 (or occasional JPM/MSCG)
        for _ in range(10):
            panel = select_panel_for_archetype("best_vs_best", rng)
            self.assertGreaterEqual(len(panel), 4)
            for cp in panel:
                self.assertIn(cp, TIER_1_BEST + ["JPM", "MSCG"])

        # 2. Secondary battle: must NOT contain Tier 1 CPs
        for _ in range(10):
            panel = select_panel_for_archetype("secondary_battle", rng)
            self.assertGreaterEqual(len(panel), 4)
            for cp in panel:
                self.assertNotIn(cp, TIER_1_BEST)
                self.assertIn(cp, TIER_2_MID + TIER_3_SECONDARY)

        # 3. Cross-tier: must have representation from Tier 1, 2, and 3
        for _ in range(10):
            panel = select_panel_for_archetype("cross_tier", rng)
            self.assertEqual(len(panel), 6)
            has_t1 = any(cp in TIER_1_BEST for cp in panel)
            has_t2 = any(cp in TIER_2_MID for cp in panel)
            has_t3 = any(cp in TIER_3_SECONDARY for cp in panel)
            self.assertTrue(has_t1 and has_t2 and has_t3)

    def test_synthetic_generation_in_temp_db(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            temp_db = Path(tmpdir) / "test_rfq.db"
            # Initialize schema by instantiating SessionManager
            sm = SessionManager(db_path=temp_db)
            self.assertTrue(temp_db.exists())

            # Run generation in temp db
            generated_ids = generate_september_dataset(db_path=temp_db, seed=12345)
            self.assertEqual(len(generated_ids), 38)

            # Check SQLite table row counts
            con = sqlite3.connect(temp_db)
            cur = con.cursor()
            count_sessions = cur.execute("SELECT count(*) FROM rfq_sessions WHERE deleted_at IS NULL").fetchone()[0]
            self.assertEqual(count_sessions, 38)

            count_rev_quotes = cur.execute("SELECT count(*) FROM revision_quotes").fetchone()[0]
            self.assertGreater(count_rev_quotes, 1000)

            # Test loading a session via SessionManager
            first_id = generated_ids[0]
            loaded = sm.load_session(first_id)
            self.assertIsNotNone(loaded)
            self.assertIn("approved_cps", loaded)
            self.assertIn("session", loaded)
            self.assertEqual(loaded["session"]["session_id"], first_id)

            # Test analytics history engine on September data
            sessions_dict = sm.get_monthly_sessions("2026-09")
            self.assertEqual(len(sessions_dict), 38)

            res = history(sessions_dict, tenor="Jan27", band="-5")
            self.assertEqual(res["rfqs"], 38)
            self.assertGreater(len(res["rows"]), 10)

            # Verify pairwise matrix exists and has entries
            pairwise = res["pairwise"]
            self.assertIn("SCBB/S", pairwise)
            self.assertIn("MACQ", pairwise["SCBB/S"])
            scb_vs_macq = pairwise["SCBB/S"]["MACQ"]
            self.assertGreater(scb_vs_macq["shared_sessions"], 0)

            con.close()
            del sm

    def test_parameterized_fiscal_month_generation(self):
        # Verify that schedules can be generated for arbitrary future fiscal months
        oct_schedule = get_september_schedule(year=2026, month=10)
        self.assertGreater(len(oct_schedule), 20)
        for s_date, rfq_t, archetype in oct_schedule:
            self.assertEqual(s_date.month, 10)
            self.assertEqual(s_date.year, 2026)
            self.assertLess(s_date.weekday(), 5)


if __name__ == "__main__":
    unittest.main()
