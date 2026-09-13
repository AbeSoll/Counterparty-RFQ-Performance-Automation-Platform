import unittest
from decimal import Decimal
from dashboard_metrics import _quantile, _distribution_stats, _compute_pairwise_matrix, history_combined


class TestPairwiseAnalytics(unittest.TestCase):
    def test_quantile_calculation(self):
        vals = [1.0, 2.0, 3.0, 4.0, 5.0]
        self.assertEqual(_quantile(vals, 0.0), 1.0)
        self.assertEqual(_quantile(vals, 0.5), 3.0)
        self.assertEqual(_quantile(vals, 1.0), 5.0)
        self.assertEqual(_quantile(vals, 0.25), 2.0)
        self.assertEqual(_quantile(vals, 0.75), 4.0)

    def test_distribution_small_sample_guard(self):
        # Sample with n = 3 should NOT be box-eligible (strip plot fallback)
        vals = [Decimal("-0.02"), Decimal("-0.01"), Decimal("0.01")]
        stats = _distribution_stats(vals, min_box_samples=5)
        self.assertIsNotNone(stats)
        self.assertEqual(stats["n"], 3)
        self.assertFalse(stats["is_box_eligible"])
        self.assertEqual(len(stats["points"]), 3)
        self.assertEqual(stats["min"], -0.02)
        self.assertEqual(stats["median"], -0.01)
        self.assertEqual(stats["max"], 0.01)

    def test_distribution_large_sample_with_outlier(self):
        # Sample with n = 7, with one obvious outlier (+0.25)
        vals = [-0.03, -0.025, -0.02, -0.018, -0.015, -0.010, 0.25]
        stats = _distribution_stats(vals, min_box_samples=5)
        self.assertIsNotNone(stats)
        self.assertEqual(stats["n"], 7)
        self.assertTrue(stats["is_box_eligible"])
        self.assertEqual(stats["median"], -0.018)
        self.assertIn(0.25, stats["outliers"])
        self.assertLess(stats["upper_whisker"], 0.25)
        self.assertEqual(stats["upper_whisker"], -0.01)
        self.assertIn(stats["lower_whisker"], vals)

    def test_pairwise_matrix_rotating_panel(self):
        # Simulate 3 sessions with rotating CPs:
        # Session 1: CITI (-0.02) vs JPM (0.00) vs SCB (-0.01) -> CITI wins over JPM & SCB
        # Session 2: CITI (-0.01) vs JPM (-0.03) -> JPM wins over CITI (SCB not invited)
        # Session 3: JPM (0.01) vs SCB (-0.02) -> SCB wins over JPM (CITI not invited)
        observations = [
            # Session 1
            {"session_id": "s1", "cp": "CITI", "comparable": True, "delta": -0.02},
            {"session_id": "s1", "cp": "JPM", "comparable": True, "delta": 0.00},
            {"session_id": "s1", "cp": "SCB", "comparable": True, "delta": -0.01},
            # Session 2
            {"session_id": "s2", "cp": "CITI", "comparable": True, "delta": -0.01},
            {"session_id": "s2", "cp": "JPM", "comparable": True, "delta": -0.03},
            # Session 3
            {"session_id": "s3", "cp": "JPM", "comparable": True, "delta": 0.01},
            {"session_id": "s3", "cp": "SCB", "comparable": True, "delta": -0.02},
        ]
        all_cps = ["CITI", "JPM", "SCB", "ANZ"]
        res = _compute_pairwise_matrix(observations, all_cps)

        matrix = res["matrix"]
        overlap = res["overlap_matrix"]

        # CITI vs JPM: met in 2 sessions (s1 and s2)
        self.assertEqual(overlap["CITI"]["JPM"], 2)
        self.assertEqual(overlap["JPM"]["CITI"], 2)
        citi_vs_jpm = matrix["CITI"]["JPM"]
        self.assertEqual(citi_vs_jpm["shared_sessions"], 2)
        self.assertEqual(citi_vs_jpm["wins"], 1)  # won in s1
        self.assertEqual(citi_vs_jpm["losses"], 1)  # lost in s2
        self.assertEqual(citi_vs_jpm["win_rate_pct"], 50.0)

        # CITI vs SCB: met only in 1 session (s1)
        self.assertEqual(overlap["CITI"]["SCB"], 1)
        citi_vs_scb = matrix["CITI"]["SCB"]
        self.assertEqual(citi_vs_scb["shared_sessions"], 1)
        self.assertEqual(citi_vs_scb["wins"], 1)
        self.assertEqual(citi_vs_scb["win_rate_pct"], 100.0)

        # CITI vs ANZ: never met (0 shared sessions)
        self.assertEqual(overlap["CITI"]["ANZ"], 0)
        citi_vs_anz = matrix["CITI"]["ANZ"]
        self.assertEqual(citi_vs_anz["shared_sessions"], 0)
        self.assertIsNone(citi_vs_anz["win_rate_pct"])

        # Active CPs
        self.assertEqual(set(res["active_cps"]), {"CITI", "JPM", "SCB"})

    def test_combined_disjoint_tenors_do_not_create_a_win(self):
        def quote(tenor, premium):
            return dict(tenor=tenor, band='-5', atm_strike=80, lower_strike=75, premium=premium)
        payload = dict(session=dict(session_id='s1', date='2026-09-01',
            tenor_band_pairs=[dict(tenor=t, band='-5') for t in ['Jan27', 'Feb27']],
            bbg_benchmarks={'Jan27|-5': quote('Jan27', 2), 'Feb27|-5': quote('Feb27', 3)}),
            approved_cps={'CITI': dict(quotes=[quote('Jan27', 2.01)]),
                          'JPM': dict(quotes=[quote('Feb27', 3.02)])})
        result = history_combined({'s1': payload}, 'monthly', '-5')
        self.assertEqual(result['pairwise']['CITI']['JPM']['shared_sessions'], 0)
        self.assertIsNone(result['pairwise']['CITI']['JPM']['win_rate_pct'])
        self.assertIn('CITI', result['active_pairwise_cps'])
        payload['approved_cps']['JPM']['quotes'].append(quote('Jan27', 2.00))
        result = history_combined({'s1': payload}, 'monthly', '-5')
        pair = result['pairwise']['CITI']['JPM']
        self.assertEqual(pair['losses'], 1)
        self.assertEqual(pair['median_advantage'], -0.01)
        self.assertEqual(pair['evidence'][0]['structure_keys'], ['Jan27|-5'])

    def test_ties_and_isolated_counterparty(self):
        observations = [dict(session_id='s1', cp=c, comparable=True, delta=d)
                        for c, d in [('CITI', 0.02), ('JPM', 0.021)]]
        observations.append(dict(session_id='s2', cp='ANZ', comparable=True, delta=0))
        result = _compute_pairwise_matrix(observations, ['CITI', 'JPM', 'ANZ'])
        pair = result['matrix']['CITI']['JPM']
        self.assertEqual((pair['wins'], pair['losses'], pair['ties']), (0, 0, 1))
        self.assertEqual(pair['win_rate_pct'], 0)
        self.assertIn('ANZ', result['active_cps'])

    def test_distribution_excludes_nonfinite_and_handles_constant_values(self):
        result = _distribution_stats([0.01] * 5 + [float('nan'), float('inf')])
        self.assertEqual(result['n'], 5)
        self.assertEqual(result['outliers'], [])
        self.assertEqual(result['upper_whisker'], 0.01)


if __name__ == "__main__":
    unittest.main()
