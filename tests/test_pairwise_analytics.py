import unittest
from decimal import Decimal
from dashboard_metrics import _quantile, _distribution_stats, _compute_pairwise_matrix, history, history_combined


class TestPairwiseAnalytics(unittest.TestCase):
    def test_standard_evidence_carries_prices_recorded_arrivals_and_source(self):
        from test_dashboard_metrics import fixture
        from copy import deepcopy
        payload = fixture()
        payload['approved_cps']['ANZ']['quotes'][0]['premium'] = '2.5000000000123'
        payload['approved_cps']['ANZ']['quotes'][0]['source_evidence'] = {'source_lines': [3, 4]}
        payload['approved_cps']['ANZ']['quotes'][0]['review_method'] = 'parsed_chat'
        payload['approved_cps']['MERC'] = deepcopy(payload['approved_cps']['ANZ'])
        payload['approved_cps']['MERC']['rfq_a'] = '00:05:00'
        payload['approved_cps']['MERC']['quotes'][0]['premium'] = '2.6000000000123'
        pair = history({'20260824-01': payload}, 'Jan27', '-5')['pairwise']['ANZ']['MERC']
        evidence = pair['evidence'][0]
        quote = evidence['matched_quotes'][0]
        self.assertEqual(quote['a']['premium'], '2.5000000000123')
        self.assertEqual(quote['a']['quoted_at'], '2026-08-25T00:03:00+08:00')
        self.assertEqual(quote['a']['timestamp_basis'], 'recorded_response_arrival_MYT')
        self.assertEqual(quote['a']['rfq_t'], '23:58:00')
        self.assertEqual(quote['a']['source_lines'], [3, 4])
        self.assertEqual(quote['a']['review_method'], 'parsed_chat')
        self.assertEqual(evidence['structure_labels'], ['Jan27 · 80/75'])
        self.assertEqual(evidence['time_gap_seconds'], 120)
        self.assertEqual(pair['quote_time_difference_convention'], 'A_MINUS_B')
        self.assertEqual(evidence['quote_time_difference_seconds'], -120)
        self.assertEqual(evidence['timestamp_coverage'], {'matched': 1, 'total': 1})
        self.assertEqual(pair['wins'], 1)
        self.assertEqual(Decimal(evidence['raw_advantage']), Decimal('-0.1'))

    def test_standard_combined_evidence_uses_common_structure_times_not_response_mean(self):
        from test_dashboard_metrics import fixture
        from copy import deepcopy
        payload = fixture()
        payload['approved_cps']['MERC'] = deepcopy(payload['approved_cps']['ANZ'])
        for cp, clock in [('ANZ', '00:03:00'), ('MERC', '00:08:00')]:
            payload['approved_cps'][cp]['quotes'][0]['quoted_at'] = clock
            payload['approved_cps'][cp]['rfq_a'] = '00:45:00'
        payload['session']['tenor_band_pairs'].append({'tenor': 'Feb27', 'band': '-5'})
        payload['session']['bbg_benchmarks']['Feb27|-5'] = dict(premium=2.6, atm_strike=80, lower_strike=75)
        extra = dict(payload['approved_cps']['ANZ']['quotes'][0], tenor='Feb27', quoted_at='01:00:00')
        payload['approved_cps']['ANZ']['quotes'].append(extra)
        evidence = history_combined({'rfq': payload}, 'monthly', '-5')['pairwise']['ANZ']['MERC']['evidence'][0]
        self.assertEqual(evidence['shared_count'], 1)
        self.assertEqual(evidence['time_gap_seconds'], 300)
        self.assertEqual(evidence['quote_time_difference_seconds'], -300)
        self.assertEqual(evidence['matched_quotes'][0]['a']['timestamp_basis'], 'recorded_quote_time_MYT')
        payload['approved_cps']['MERC']['quotes'][0].pop('quoted_at')
        payload['approved_cps']['MERC'].pop('rfq_a')
        missing = history_combined({'rfq': payload}, 'monthly', '-5')['pairwise']['ANZ']['MERC']['evidence'][0]
        self.assertIsNone(missing['time_gap_seconds'])
        self.assertIsNone(missing['quote_time_difference_seconds'])
        self.assertEqual(missing['timestamp_coverage'], {'matched': 0, 'total': 1})
        self.assertIsNone(missing['matched_quotes'][0]['b']['quoted_at'])
        self.assertEqual(missing['matched_quotes'][0]['b']['premium'], 2.5)

    def test_standard_invalid_quote_clock_is_not_replaced_with_response_arrival(self):
        from test_dashboard_metrics import fixture
        from copy import deepcopy
        payload = fixture()
        payload['approved_cps']['ANZ']['quotes'][0]['quoted_at'] = 'not a timestamp'
        payload['approved_cps']['MERC'] = deepcopy(payload['approved_cps']['ANZ'])
        original = deepcopy(payload)
        pair = history({'rfq': payload}, 'Jan27', '-5')['pairwise']['ANZ']['MERC']
        self.assertIsNone(pair['evidence'][0]['matched_quotes'][0]['a']['quoted_at'])
        self.assertIsNone(pair['evidence'][0]['time_gap_seconds'])
        self.assertEqual(payload, original)

    def test_negative_price_difference_means_cheaper_without_changing_wins_or_timing(self):
        for price_b, results in [('1.60', (1, 0, 0)), ('1.40', (0, 1, 0)),
                                 ('1.501', (0, 0, 1)), ('1.499', (0, 0, 1)), ('1.50', (0, 0, 1))]:
            with self.subTest(price_b=price_b):
                records = [dict(session_id='rfq', cp=cp, comparable=True, delta=0,
                    structure_deltas={'same': price}, structure_seconds={'same': seconds},
                    structure_arrival_seconds={'same': str(seconds)},
                    structure_quote_details={'same': {'premium': price}})
                    for cp, price, seconds in [('A', '1.50', 600), ('B', price_b, 900)]]
                matrix = _compute_pairwise_matrix(records, ['A', 'B'])['matrix']
                pair, reverse = matrix['A']['B'], matrix['B']['A']
                difference = Decimal('1.50') - Decimal(price_b)
                self.assertEqual(pair['price_difference_convention'], 'A_MINUS_B')
                self.assertEqual(Decimal(pair['raw_mean_advantage']), difference)
                self.assertEqual(Decimal(pair['raw_median_advantage']), difference)
                self.assertEqual((pair['wins'], pair['losses'], pair['ties']), results)
                self.assertEqual((pair['structure_wins'], pair['structure_losses'], pair['structure_ties']), results)
                self.assertEqual(pair['win_rate_pct'], 100.0 if results[0] else 0.0)
                self.assertEqual(pair['matched_quote_count'], 1)
                evidence = pair['evidence'][0]
                self.assertEqual(Decimal(evidence['raw_advantage']), difference)
                self.assertEqual(Decimal(evidence['matched_quotes'][0]['advantage']), difference)
                self.assertEqual(evidence['matched_quotes'][0]['a']['premium'], '1.50')
                self.assertEqual(evidence['matched_quotes'][0]['b']['premium'], price_b)
                self.assertEqual(Decimal(reverse['raw_mean_advantage']), -difference)
                self.assertEqual((reverse['wins'], reverse['losses'], reverse['ties']), (results[1], results[0], results[2]))
                self.assertEqual(evidence['time_gap_seconds'], 300)
                self.assertEqual(reverse['evidence'][0]['time_gap_seconds'], -300)

    def test_raw_pairwise_advantage_retains_decimal_guard_precision(self):
        values = ['1000000000000000000000000000', '0.1234567890123456789012345678']
        records = [dict(session_id='precision', cp=cp, comparable=True, delta=0,
            structure_deltas={'same': value}) for cp, value in zip(['A', 'B'], values)]
        pair = _compute_pairwise_matrix(records, ['A', 'B'])['matrix']['A']['B']
        from decimal import localcontext
        with localcontext() as context:
            context.prec = 100
            expected = Decimal(values[0]) - Decimal(values[1])
        self.assertEqual(Decimal(pair['raw_mean_advantage']), expected)
        self.assertEqual(Decimal(pair['raw_median_advantage']), expected)
        self.assertEqual(Decimal(pair['evidence'][0]['matched_quotes'][0]['advantage']), expected)

    def test_four_metrics_equal_per_rfq_and_tie_denominator(self):
        records = []
        # Larger basket does not outweigh either of the two smaller RFQs.
        for sid, differences in [('large', ['0.03'] * 10), ('small', ['-0.01']), ('tie', ['0.001'])]:
            for cp in ['A', 'B']:
                records.append(dict(session_id=sid, cp=cp, comparable=True, delta=0,
                    structure_deltas={str(i): str(Decimal('1') + (Decimal(d) if cp == 'B' else 0))
                        for i, d in enumerate(differences)}))
        records.append(dict(session_id='solo', cp='C', comparable=True, delta=0, structure_deltas={'unmatched': '1'}))
        matrix = _compute_pairwise_matrix(records, ['A', 'B', 'C'])['matrix']
        pair, reverse = matrix['A']['B'], matrix['B']['A']
        self.assertEqual((pair['wins'], pair['losses'], pair['ties']), (1, 1, 1))
        self.assertAlmostEqual(pair['win_rate_pct'], 33.3)
        self.assertEqual(pair['matched_quote_count'], 12)
        self.assertEqual(pair['median_advantage'], -.001)
        self.assertAlmostEqual(pair['mean_advantage'], -.007)
        self.assertEqual(reverse['mean_advantage'], -pair['mean_advantage'])
        self.assertEqual(reverse['median_advantage'], -pair['median_advantage'])
        self.assertIsNone(matrix['A']['C']['win_rate_pct'])
        self.assertEqual(matrix['A']['C']['matched_quote_count'], 0)

    def test_cal_quantity_variants_have_readable_terms_without_fake_custom_schedule(self):
        from rfq_platform.application.flexible_history import flexible_history
        from rfq_platform.domain.structures import preset_months
        session = dict(session_id='rfq', date='2026-09-30', rfq_t='16:00:00',
                       structure_schema_version=2, delivery_periods=[], requested_structures=[])
        for i, qty in enumerate(['25000', '500000'], 1):
            session['delivery_periods'].append(dict(period_id=f'p{i}', label="CAL'27",
                delivery_months=preset_months("CAL'27"), monthly_quantities_bbl=[qty] * 12))
            session['requested_structures'].append(dict(structure_id=f's{i}', period_id=f'p{i}',
                buy_put_strike='72', sell_put_strike='62', quote_basis='MONTHLY_AVERAGE', settlement_convention='ICE_INDEX'))
        def response(cp):
            return dict(cp_name=cp, quotes=[dict(structure_id=f's{i}', net_premium='1.5',
                quoted_at='16:10:00', review_status='approved', terms_confirmed=True) for i in (1, 2)])
        data = flexible_history({'rfq': dict(session=session, approved_cps={cp: response(cp) for cp in ('CITI', 'JPM')})})
        evidence = data['pairwise']['CITI']['JPM']['evidence'][0]
        self.assertEqual(evidence['shared_count'], 2)
        self.assertEqual(len(set(evidence['structure_keys'])), 2)
        self.assertEqual(set(evidence['structure_labels']), {"CAL'27 · 72/62 · 25000 bbl/month", "CAL'27 · 72/62 · 500000 bbl/month"})
        self.assertTrue(all(not d['show_schedule'] for d in evidence['structure_details']))
        self.assertEqual({d['quantity_label'] for d in evidence['structure_details']}, {'25000 bbl/month', '500000 bbl/month'})
        # Different quantities are never shared if the two CPs quote different baskets.
        approved = {'CITI': response('CITI'), 'JPM': response('JPM')}
        approved['CITI']['quotes'] = approved['CITI']['quotes'][:1]
        approved['JPM']['quotes'] = approved['JPM']['quotes'][1:]
        pair = flexible_history({'rfq': dict(session=session, approved_cps=approved)})['pairwise']['CITI']['JPM']
        self.assertEqual(pair['shared_sessions'], 0)

    def _timed_pair(self, times_a, times_b):
        observations = [dict(session_id='rfq', cp=cp, comparable=True, delta=0,
                             seconds=999, structure_deltas=prices, structure_seconds=times)
                        for cp, prices, times in [
                            ('A', {'q1': '1', 'h2': '1'}, times_a),
                            ('B', {'q1': '1.04', 'h2': '0.97', 'extra': '2'}, times_b)]]
        return _compute_pairwise_matrix(observations, ['A', 'B'])['matrix']

    def test_matched_timestamp_gap_excludes_unmatched_and_missing(self):
        matrix = self._timed_pair({'q1': 600}, {'q1': 1200, 'h2': 0, 'extra': 9999})
        evidence = matrix['A']['B']['evidence'][0]
        self.assertEqual(evidence['time_gap_seconds'], 600)
        self.assertEqual(evidence['max_abs_gap_seconds'], 600)
        self.assertEqual(evidence['timestamp_coverage'], {'matched': 1, 'total': 2})
        self.assertEqual(matrix['B']['A']['evidence'][0]['time_gap_seconds'], -600)

    def test_quote_time_difference_uses_a_minus_b_and_preserves_legacy_readers(self):
        from copy import deepcopy
        cases = [
            ({'q1': 3609}, {'q1': 600, 'extra': 9999}, 3009, 3009, 1),
            ({'q1': 600}, {'q1': 3609}, -3009, 3009, 1),
            ({'q1': 600, 'h2': 1200}, {'q1': 1200, 'h2': 600}, 0, 600, 2),
            ({'q1': 600, 'h2': 1800}, {'q1': 900, 'h2': 1200}, 150, 600, 2),
            ({'q1': 600.2}, {'q1': 600}, 0.2, 0.2, 1),
            ({'q1': 600}, {'h2': 600}, None, None, 0),
        ]
        for times_a, times_b, expected, maximum, timed in cases:
            with self.subTest(times_a=times_a, times_b=times_b):
                original = deepcopy((times_a, times_b))
                matrix = self._timed_pair(times_a, times_b)
                pair, reverse = matrix['A']['B'], matrix['B']['A']
                self.assertEqual(pair['quote_time_difference_convention'], 'A_MINUS_B')
                self.assertEqual(reverse['quote_time_difference_convention'], 'A_MINUS_B')
                self.assertEqual(matrix['A']['A']['quote_time_difference_convention'], 'A_MINUS_B')
                evidence = pair['evidence'][0]
                self.assertEqual(evidence['quote_time_difference_seconds'], expected)
                opposite = -expected if expected is not None else None
                self.assertEqual(reverse['evidence'][0]['quote_time_difference_seconds'], opposite)
                # Old browser releases still consume B - A. Do not silently
                # change the meaning of their existing payload field.
                self.assertEqual(evidence['time_gap_seconds'], opposite)
                self.assertEqual(reverse['evidence'][0]['time_gap_seconds'], expected)
                if maximum is None:
                    self.assertIsNone(evidence['max_abs_gap_seconds'])
                else:
                    self.assertAlmostEqual(evidence['max_abs_gap_seconds'], maximum)
                self.assertEqual(evidence['timestamp_coverage'], {'matched': timed, 'total': 2})
                self.assertEqual((times_a, times_b), original)
                self.assertEqual((pair['wins'], pair['losses'], pair['ties']), (1, 0, 0))
                self.assertEqual(pair['matched_quote_count'], 2)

    def test_opposite_gaps_preserve_maximum_and_missing_is_unknown(self):
        evidence = self._timed_pair({'q1': 600, 'h2': 1200}, {'q1': 1200, 'h2': 600})['A']['B']['evidence'][0]
        self.assertEqual(evidence['time_gap_seconds'], 0)
        self.assertEqual(evidence['max_abs_gap_seconds'], 600)
        self.assertEqual(evidence['timestamp_coverage']['matched'], 2)
        evidence = self._timed_pair({}, {})['A']['B']['evidence'][0]
        self.assertIsNone(evidence['time_gap_seconds'])
        self.assertIsNone(evidence['max_abs_gap_seconds'])
        self.assertEqual(evidence['timestamp_coverage']['matched'], 0)

    def test_offsetting_structure_advantages_keep_session_win(self):
        pair = self._timed_pair({}, {})['A']['B']
        self.assertEqual((pair['wins'], pair['losses'], pair['ties']), (1, 0, 0))
        self.assertEqual((pair['structure_wins'], pair['structure_losses'], pair['structure_ties']), (1, 1, 0))
        self.assertAlmostEqual(pair['mean_advantage'], -.005)

    def test_flexible_matched_timing_and_single_month_labels(self):
        from rfq_platform.application.flexible_history import flexible_history
        session = dict(session_id='rfq', date='2026-09-30', rfq_t='16:00:00',
                       structure_schema_version=2, delivery_periods=[], requested_structures=[])
        for i, month in enumerate(['2027-01', '2027-02'], 1):
            session['delivery_periods'].append(dict(period_id=f'p{i}', label='Custom27',
                delivery_months=[month], monthly_quantities_bbl=[500000]))
            session['requested_structures'].append(dict(structure_id=f's{i}', period_id=f'p{i}',
                product='BRENT_APO_PUT_SPREAD', quote_unit='USD/bbl', strike_mode='EXPLICIT_STRIKES',
                buy_put_strike='72', sell_put_strike='62', quote_basis='MONTHLY_AVERAGE', settlement_convention='ICE_INDEX'))
        def quote(i, time):
            return dict(structure_id=f's{i}', net_premium='1.5', quoted_at=time,
                        review_status='approved', terms_confirmed=True)
        approved = {'CITI': dict(cp_name='CITI', quotes=[quote(1, '16:10:00')]),
                    'JPM': dict(cp_name='JPM', quotes=[quote(1, '16:20:00'), quote(2, '16:00:00')])}
        def evidence():
            return flexible_history({'rfq': dict(session=session, approved_cps=approved)})['pairwise']['CITI']['JPM']['evidence'][0]
        self.assertEqual(evidence()['time_gap_seconds'], 600)
        self.assertEqual(evidence()['quote_time_difference_seconds'], -600)
        approved['CITI']['quotes'].append(quote(2, '16:10:00'))
        labels = evidence()['structure_labels']
        self.assertEqual(set(labels), {'Custom27 · 72/62 (2027-01)', 'Custom27 · 72/62 (2027-02)'})
        for period, label in zip(session['delivery_periods'], ['Jan27', 'Feb27']):
            period['label'] = label
        self.assertEqual(set(evidence()['structure_labels']), {'Jan27 · 72/62', 'Feb27 · 72/62'})
        approved['CITI']['first_quoted_at'] = '16:10:00'
        for q in approved['CITI']['quotes']:
            q.pop('quoted_at')
        self.assertIsNone(evidence()['time_gap_seconds'])
        self.assertIsNone(evidence()['quote_time_difference_seconds'])
        self.assertEqual(evidence()['timestamp_coverage'], {'matched': 0, 'total': 2})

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
        self.assertEqual(pair['median_advantage'], 0.01)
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

    def test_pairwise_exact_economic_key_prevents_custom_period_collision(self):
        from rfq_platform.application.flexible_history import flexible_history
        session = {
            'session_id': '20260930-01',
            'date': '2026-09-30',
            'structure_schema_version': 2,
            'rfq_t': '16:00:00',
            'delivery_periods': [
                {'period_id': 'p1', 'label': 'Custom27', 'delivery_months': ['2027-01', '2027-02'], 'monthly_quantities_bbl': [500000, 500000]},
                {'period_id': 'p2', 'label': 'Custom27', 'delivery_months': ['2027-03', '2027-04'], 'monthly_quantities_bbl': [500000, 500000]},
            ],
            'requested_structures': [
                {'structure_id': 's1', 'period_id': 'p1', 'product': 'BRENT_APO_PUT_SPREAD', 'quote_unit': 'USD/bbl', 'strike_mode': 'EXPLICIT_STRIKES', 'buy_put_strike': '72', 'sell_put_strike': '62', 'quote_basis': 'MONTHLY_AVERAGE', 'settlement_convention': 'ICE_INDEX'},
                {'structure_id': 's2', 'period_id': 'p2', 'product': 'BRENT_APO_PUT_SPREAD', 'quote_unit': 'USD/bbl', 'strike_mode': 'EXPLICIT_STRIKES', 'buy_put_strike': '72', 'sell_put_strike': '62', 'quote_basis': 'MONTHLY_AVERAGE', 'settlement_convention': 'ICE_INDEX'},
            ],
            'benchmarks': [
                {'structure_id': 's1', 'net_premium': '1.50', 'calculated_net': '1.50', 'effective_net': '1.50', 'review_status': 'approved', 'terms_confirmed': True},
                {'structure_id': 's2', 'net_premium': '1.80', 'calculated_net': '1.80', 'effective_net': '1.80', 'review_status': 'approved', 'terms_confirmed': True},
            ],
        }
        approved = {
            'CITI': {
                'cp_name': 'CITI',
                'first_quoted_at': '16:05:00',
                'quotes': [
                    {'structure_id': 's1', 'net_premium': '1.45', 'calculated_net': '1.45', 'effective_net': '1.45', 'quoted_at': '16:05:00', 'review_status': 'approved', 'terms_confirmed': True},
                    {'structure_id': 's2', 'net_premium': '1.75', 'calculated_net': '1.75', 'effective_net': '1.75', 'quoted_at': '16:05:00', 'review_status': 'approved', 'terms_confirmed': True},
                ],
            },
            'JPM': {
                'cp_name': 'JPM',
                'first_quoted_at': '16:10:00',
                'quotes': [
                    {'structure_id': 's1', 'net_premium': '1.50', 'calculated_net': '1.50', 'effective_net': '1.50', 'quoted_at': '16:10:00', 'review_status': 'approved', 'terms_confirmed': True},
                    {'structure_id': 's2', 'net_premium': '1.85', 'calculated_net': '1.85', 'effective_net': '1.85', 'quoted_at': '16:10:00', 'review_status': 'approved', 'terms_confirmed': True},
                ],
            },
        }
        res = flexible_history({'20260930-01': {'session': session, 'approved_cps': approved}})
        pair = res['pairwise']['CITI']['JPM']
        self.assertEqual(pair['shared_sessions'], 1)
        self.assertEqual(pair['wins'], 1)
        self.assertEqual(pair['structure_wins'], 2)
        evidence = pair['evidence'][0]
        self.assertEqual(evidence['shared_count'], 2)
        self.assertEqual(len(evidence['structure_keys']), 2)
        self.assertEqual(evidence['time_gap_seconds'], 300)


if __name__ == "__main__":
    unittest.main()
