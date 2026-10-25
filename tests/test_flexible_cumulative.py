"""Comprehensive tests for Flexible Cumulative Analysis and Standard Parity."""
import copy
import http.client
import json
import pathlib
import sys
import tempfile
import threading
import unittest
from decimal import Decimal
from http.server import ThreadingHTTPServer

if str(pathlib.Path(__file__).parent) not in sys.path:
    sys.path.insert(0, str(pathlib.Path(__file__).parent))

from cp_parser.models import SessionConfig
from flexible_rfq_helpers import flexible_example, legacy_example
from rfq_platform.application.flexible_history import calculate_flexible_cumulative, flexible_history
from rfq_platform.application.structure_composer import (
    apply_configuration,
    build_structure_matrix,
    expand_preset_period,
    preview_configuration,
)
from session_manager import SessionManager
import web_app


class TestFlexibleCumulativeParity(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.storage = pathlib.Path(self.temp.name) / "sessions"
        self.db_path = pathlib.Path(self.temp.name) / "rfq.db"
        self.manager = SessionManager(
            self.storage, self.db_path, enable_flexible_structures=True
        )

        # Build two flexible sessions in Sep 2026
        # Session 1: 2026-09-23
        self.session1, self.approved1 = flexible_example()
        self.session1["session_id"] = "20260923-01"
        self.session1["date"] = "2026-09-23"
        self.session1["structure_schema_version"] = 2
        # Add a second active CP (CITI) and third (MSCG) to have active rankings
        citi_quotes = [dict(q, buy_leg_premium=str(Decimal(q["buy_leg_premium"]) + Decimal("0.05")), calculated_net=str(Decimal(q["net_premium"]) + Decimal("0.05")), net_premium=str(Decimal(q["net_premium"]) + Decimal("0.05"))) for q in self.approved1["ANZ"]["quotes"]]
        mscg_quotes = [dict(q, buy_leg_premium=str(Decimal(q["buy_leg_premium"]) + Decimal("0.10")), calculated_net=str(Decimal(q["net_premium"]) + Decimal("0.10")), net_premium=str(Decimal(q["net_premium"]) + Decimal("0.10"))) for q in self.approved1["ANZ"]["quotes"]]
        self.approved1["CITI"] = dict(cp_name="CITI", quotes=citi_quotes, received_at="2030-09-24T16:12:00+08:00")
        self.approved1["MSCG"] = dict(cp_name="MSCG", quotes=mscg_quotes, received_at="2030-09-24T16:13:00+08:00")
        self.manager.save_session(self.session1, self.approved1)

        # Session 2: 2026-09-24
        self.session2, self.approved2 = flexible_example()
        self.session2["session_id"] = "20260924-01"
        self.session2["date"] = "2026-09-24"
        self.session2["structure_schema_version"] = 2
        self.approved2["CITI"] = dict(cp_name="CITI", quotes=citi_quotes, received_at="2030-09-24T16:12:00+08:00")
        self.approved2["MSCG"] = dict(cp_name="MSCG", quotes=mscg_quotes, received_at="2030-09-24T16:13:00+08:00")
        self.manager.save_session(self.session2, self.approved2)

    def tearDown(self):
        self.temp.cleanup()

    def test_flexible_cumulative_metrics_structure(self):
        """Verify that calculate_flexible_cumulative matches the Standard Cumulative contract."""
        cum = self.manager.get_cumulative_metrics(month_str="2026-09")

        # Top level keys
        self.assertEqual(cum["structure_schema_version"], 2)
        self.assertEqual(cum["session_count"], 2)
        self.assertEqual(cum["month"], "2026-09")
        self.assertIn("period_label", cum)
        self.assertIn("rankings", cum)
        self.assertIn("summary", cum)
        self.assertIn("sessions", cum)
        self.assertIn("available_sessions", cum)
        self.assertIn("structure_choices", cum)
        self.assertIn("performance_tier_policy", cum)
        self.assertIn("analysis_scope", cum)

        # Check available_sessions
        self.assertEqual(len(cum["available_sessions"]), 2)
        s0 = cum["available_sessions"][0]
        self.assertEqual(s0["session_id"], "20260923-01")
        self.assertTrue(s0["is_flexible"])
        self.assertGreater(s0["approved_count"], 0)

        # Check summary metrics parity
        sm = cum["summary"]
        self.assertEqual(sm["total_sessions"], 2)
        self.assertGreater(sm["total_structures"], 0)
        self.assertGreater(sm["active_cps_count"], 0)
        self.assertIn("avg_market_delta_bbg", sm)
        self.assertIn("avg_market_speed_mins", sm)
        self.assertIn("market_delta_sum", sm)
        self.assertIn("market_delta_observation_count", sm)
        self.assertIn("market_speed_total_mins", sm)
        self.assertIn("market_speed_observation_count", sm)

        # Check CP rankings rows parity with standard
        rankings = cum["rankings"]
        self.assertGreater(len(rankings), 0)
        top_cp = rankings[0]
        self.assertIn("cp_name", top_cp)
        self.assertIn("isda_category", top_cp)
        self.assertIn("rank", top_cp)
        self.assertIn("weighted_score", top_cp)
        self.assertIn("performance_tier", top_cp)
        self.assertIn("rank_bbg", top_cp)
        self.assertIn("rank_best", top_cp)
        self.assertIn("rank_best_quotes", top_cp)
        self.assertIn("rank_resp", top_cp)
        self.assertIn("rank_insight", top_cp)
        self.assertIn("win_rate_pct", top_cp)
        self.assertIn("coverage_pct", top_cp)
        self.assertIn("avg_delta_bbg", top_cp)
        self.assertIn("avg_delta_best", top_cp)
        self.assertIn("avg_speed_minutes", top_cp)

        # Check sessions matrix rows
        sess_rows = cum["sessions"]
        self.assertEqual(len(sess_rows), 2)
        self.assertIn("cp_metrics", sess_rows[0])
        cp_m = sess_rows[0]["cp_metrics"]
        first_cp = next(iter(cp_m.values()))
        self.assertIn("avg_delta_bbg", first_cp)
        self.assertIn("avg_delta_best", first_cp)
        self.assertIn("raw_avg_delta_bbg", first_cp)
        self.assertIn("raw_avg_delta_best", first_cp)
        self.assertIn("isda_category", first_cp)
        self.assertIn("speed_minutes", first_cp)
        self.assertIn("win_count", first_cp)
        self.assertIn("quote_count", first_cp)
        self.assertIn("requested_structures", sess_rows[0])

    def test_flexible_cumulative_with_specific_structure_filter(self):
        """Selecting an exact economic structure calculates metrics scoped to that structure."""
        cum_all = self.manager.get_cumulative_metrics(month_str="2026-09")
        choices = cum_all["structure_choices"]
        self.assertGreater(len(choices), 0)
        target_choice = choices[0]
        target_key = target_choice["key"]

        cum_struct = self.manager.get_cumulative_metrics(
            month_str="2026-09", structure_key=target_key
        )
        self.assertEqual(cum_struct["selected_structure_key"], target_key)
        self.assertEqual(cum_struct["session_count"], 2)
        self.assertGreater(len(cum_struct["rankings"]), 0)

    def test_flexible_cumulative_counterparty_exclusion(self):
        """Hiding a CP recalculates rankings immediately without the excluded CP."""
        cum_full = self.manager.get_cumulative_metrics(month_str="2026-09")
        full_cps = [r["cp_name"] for r in cum_full["rankings"]]
        excluded_target = full_cps[0]

        cum_filtered = self.manager.get_cumulative_metrics(
            month_str="2026-09", excluded_cps=[excluded_target]
        )
        filtered_cps = [r["cp_name"] for r in cum_filtered["rankings"]]
        self.assertNotIn(excluded_target, filtered_cps)
        self.assertEqual(len(filtered_cps), len(full_cps) - 1)
        # Active CPs must be contiguous starting from 1
        active_ranks = [r["rank"] for r in cum_filtered["rankings"] if r["has_activity"]]
        self.assertEqual(active_ranks, [1, 2])

    def test_flexible_cumulative_selected_session_subset(self):
        """Selecting only one session filters the cumulative analysis to that session."""
        cum = self.manager.get_cumulative_metrics(
            month_str="2026-09", selected_session_ids=["20260924-01"]
        )
        self.assertEqual(cum["session_count"], 1)
        self.assertEqual(cum["selected_session_ids"], ["20260924-01"])
        # All available sessions in month remain in available_sessions
        self.assertEqual(len(cum["available_sessions"]), 2)

    def test_mixed_modes_require_explicit_scope_and_never_silently_drop_standard(self):
        session, cps = legacy_example()
        session.update(session_id='20260922-01', date='2026-09-22')
        self.manager.save_session(session, cps)
        # Mixed month with analysis_mode=None defaults to standard so standard sessions are never dropped
        standard_default = self.manager.get_cumulative_metrics(month_str='2026-09')
        self.assertEqual(standard_default['selected_session_ids'], ['20260922-01'])
        self.assertEqual(len(standard_default['available_sessions']), 3)

        standard = self.manager.get_cumulative_metrics(month_str='2026-09', analysis_mode='standard')
        self.assertEqual(standard['selected_session_ids'], ['20260922-01'])
        self.assertEqual(len(standard['available_sessions']), 3)

        flex = self.manager.get_cumulative_metrics(month_str='2026-09', analysis_mode='flexible')
        self.assertEqual(len(flex['available_sessions']), 3)
        self.assertNotIn('20260922-01', flex['revision_selection'])

        # Selecting a mixed batch without analysis_mode raises error
        with self.assertRaisesRegex(ValueError, 'mixed RFQ modes'):
            self.manager.get_cumulative_metrics(month_str='2026-09',
                                                selected_session_ids=['20260922-01', '20260924-01'])

        with self.assertRaisesRegex(ValueError, 'outside'):
            self.manager.get_cumulative_metrics(month_str='2026-09', analysis_mode='flexible',
                                                selected_session_ids=['20260922-01'])

    def test_empty_flexible_month_keeps_flexible_contract(self):
        data = self.manager.get_cumulative_metrics(month_str='2026-08', analysis_mode='flexible')
        self.assertEqual(data['structure_schema_version'], 2)
        self.assertEqual(data['session_count'], 0)

    def test_insight_average_uses_saved_rfq_scores_even_without_a_quote(self):
        self.manager.save_insight_scores(self.session1['session_id'], {'ANZ': 4})
        self.manager.save_insight_scores(self.session2['session_id'], {'ANZ': 2})
        remaining = {cp: response for cp, response in self.approved2.items() if cp != 'ANZ'}
        self.manager.save_session(self.session2, remaining)
        result = self.manager.get_cumulative_metrics(month_str='2026-09', analysis_mode='flexible')
        row = next(r for r in result['rankings'] if r['cp_name'] == 'ANZ')
        self.assertEqual(row['insight_score'], 3)
        selected = self.manager.get_cumulative_metrics(month_str='2026-09', analysis_mode='flexible',
                                                       selected_session_ids=[self.session1['session_id']])
        self.assertEqual(next(r for r in selected['rankings'] if r['cp_name'] == 'ANZ')['insight_score'], 4)

    def test_pooled_quote_weighting_preserves_official_five_pillars(self):
        first, cps1 = flexible_example(net_only=True)
        second, cps2 = copy.deepcopy(first), copy.deepcopy(cps1)
        first.update(session_id='first', rfq_t='16:00:00')
        second.update(session_id='second', rfq_t='16:00:00')
        # One observation with delta 1 plus sixteen with delta 3: pool all 17.
        first['requested_structures'] = first['requested_structures'][:1]
        cps1['ANZ']['quotes'] = cps1['ANZ']['quotes'][:1]
        for session, cps, delta in [(first, cps1, 1), (second, cps2, 3)]:
            session['benchmarks'] = []
            cps['ANZ']['first_quoted_at'] = '16:10:00'
            for q in cps['ANZ']['quotes']:
                q['net_premium'] = str(Decimal('1') + delta)
                session['benchmarks'].append(dict(q, net_premium='1'))
        sessions = {'first': dict(session=first, approved_cps=cps1, insight_ratings={'ANZ': {'score': 4}}),
                    'second': dict(session=second, approved_cps=cps2, insight_ratings={'ANZ': {'score': 2}})}
        result = calculate_flexible_cumulative(sessions)
        row = next(r for r in result['rankings'] if r['cp_name'] == 'ANZ')
        self.assertAlmostEqual(row['raw_avg_delta_bbg'], 49/17)
        self.assertAlmostEqual(result['summary']['avg_market_delta_bbg'], 49/17)
        self.assertEqual(row['bbg_quote_count'], 17)
        self.assertEqual(result['summary']['market_delta_observation_count'], 17)
        self.assertEqual(row['insight_score'], 3)
        self.assertIsNone(row['avg_delta_best'])  # Sole CP is not competitive evidence.
        self.assertEqual(result['configured_weights'], {'bbg': .2, 'best': .2, 'best_quotes': .2, 'responsiveness': .3, 'insight': .1})
        hidden = calculate_flexible_cumulative(sessions, excluded_cps=['ANZ'])
        self.assertEqual(hidden['summary']['active_cps_count'], 0)
        self.assertIsNone(hidden['summary']['avg_market_delta_bbg'])

    def test_incomplete_terms_share_filter_but_never_pool_raw_premiums(self):
        sessions = {}
        for sid in ['one', 'two']:
            session, cps = flexible_example()
            for s in session['requested_structures']:
                s.pop('settlement_convention')
            sessions[sid] = dict(session=session, approved_cps=cps)
        data = calculate_flexible_cumulative(sessions)
        self.assertEqual(len(data['structure_choices']), 16)
        self.assertTrue(all(not c['cross_session_comparable'] for c in data['structure_choices']))
        for choice in data['structure_choices']:
            self.assertEqual(choice['session_ids'], ['one', 'two'])
            self.assertTrue(choice['label'].endswith(' Put Spread'))
            self.assertNotIn('bbl/month', choice['label'])
            self.assertNotIn('incomplete', choice['label'])
        selected = calculate_flexible_cumulative(sessions, structure_key=data['structure_choices'][0]['key'])
        self.assertEqual(selected['session_count'], 2)
        self.assertEqual(selected['summary']['total_structures'], 2)
        history = flexible_history(sessions, structure_key=data['structure_choices'][0]['key'])
        self.assertFalse(history['premium_comparable'])
        self.assertTrue(all(r['premium'] is None for r in history['observations']))

    def test_complete_terms_deduplicate_by_economic_structure(self):
        session, cps = flexible_example()
        sessions = {sid: dict(session=copy.deepcopy(session), approved_cps=copy.deepcopy(cps))
                    for sid in ['one', 'two']}
        data = calculate_flexible_cumulative(sessions)
        self.assertEqual(len(data['structure_choices']), 16)
        history = flexible_history(sessions, structure_key=data['structure_choices'][0]['key'])
        self.assertTrue(history['premium_comparable'])
        self.assertEqual(history['rfqs'], 2)
        for period in sessions['two']['session']['delivery_periods']:
            period['monthly_quantities_bbl'] = ['1000000'] * len(period['delivery_months'])
        changed = calculate_flexible_cumulative(sessions)
        self.assertEqual(len(changed['structure_choices']), 16)
        self.assertFalse(changed['structure_choices'][0]['cross_session_comparable'])
        history_changed = flexible_history(sessions, structure_key=changed['structure_choices'][0]['key'])
        self.assertFalse(history_changed['premium_comparable'])
        self.assertEqual(history_changed['rfqs'], 2)


class TestFlexibleCumulativeHTTP(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.storage = pathlib.Path(self.temp.name) / "sessions"
        self.db_path = pathlib.Path(self.temp.name) / "rfq.db"
        self.manager = SessionManager(
            self.storage, self.db_path, enable_flexible_structures=True
        )

        self.session, self.approved = flexible_example()
        self.session["session_id"] = "20260924-01"
        self.session["date"] = "2026-09-24"
        self.session["structure_schema_version"] = 2
        self.manager.save_session(self.session, self.approved)

        names = ("session_manager", "current_session", "approved_cps")
        self.originals = {name: getattr(web_app, name) for name in names}
        web_app.session_manager = self.manager
        web_app.current_session = SessionConfig.from_dict(self.session)
        web_app.approved_cps = self.approved

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), web_app.DashboardHandler)
        self.thread = threading.Thread(
            target=self.server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True
        )
        self.thread.start()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(3)
        for name, value in self.originals.items():
            setattr(web_app, name, value)
        self.temp.cleanup()

    def request(self, method: str, path: str) -> tuple[int, dict]:
        conn = http.client.HTTPConnection("127.0.0.1", self.server.server_port, timeout=10)
        conn.request(method, path)
        res = conn.getresponse()
        raw = res.read()
        conn.close()
        return res.status, json.loads(raw.decode("utf-8"))

    def test_get_monthly_summary_http_flexible(self):
        status, data = self.request("GET", "/api/monthly-summary?scope=monthly&month=2026-09")
        self.assertEqual(status, 200)
        self.assertEqual(data["structure_schema_version"], 2)
        self.assertEqual(data["session_count"], 1)
        self.assertIn("rankings", data)
        self.assertIn("summary", data)
        self.assertIn("structure_choices", data)

    def test_dashboard_rejects_missing_daily_structure_without_mutation(self):
        before = self.manager.load_session(self.session['session_id'])
        for query in ['structure_id=missing', 'tenor=Feb31&band=80/70', 'band=80/7']:
            status, data = self.request('GET', '/api/dashboard?scope=daily&' + query)
            self.assertEqual(status, 400)
            self.assertIn('requested structure', data['error'])
        self.assertEqual(self.manager.load_session(self.session['session_id']), before)

    def test_explicit_excel_basis_http_preserves_selected_rfqs_and_defaults(self):
        from tests.test_manual_price_import import synthetic_row
        from tests.test_manual_reconciliation import DATASET, fixture, ready
        records, initial = fixture(synthetic_row(), synthetic_row(cp='CITI',kind='Order',price='8'))
        payload = next(iter(ready(records,initial).values()))
        self.manager.repository.save(payload['session'],payload['approved_cps'])
        sid=payload['session']['session_id']
        path='/api/monthly-summary?scope=monthly&month=2030-10&analysis_mode=flexible&session_ids='+sid
        status, normal=self.request('GET',path)
        self.assertEqual(status,200)
        self.assertIn('rankings',normal)
        status, result=self.request('GET',path+'&reconcile_source='+DATASET)
        self.assertEqual(status,200)
        self.assertEqual(result['mode'],'manual_reconciliation')
        self.assertEqual(result['selected_session_ids'],[sid])
        self.assertEqual(result['record_count'],2)
        self.assertEqual(result['order_basis_records'],1)
        self.assertNotIn('rankings',result)
        for query in ('&reconcile_source='+DATASET+'&structure_key=invalid',
                      '&reconcile_source='+DATASET+'&reconcile_source='+DATASET):
            status, result=self.request('GET',path+query)
            self.assertEqual(status,400)
        status, after=self.request('GET',path)
        self.assertEqual(after['rankings'],normal['rankings'])

    def test_dashboard_mixed_schema_history_is_explicit_and_isolated(self):
        standard, standard_cps = legacy_example()
        standard.update(session_id='20260922-01', date='2026-09-22')
        self.manager.save_session(standard, standard_cps)
        path = '/api/dashboard?scope=history&from=2026-09-01&to=2026-09-30'
        status, data = self.request('GET', path)
        self.assertEqual(status, 200)
        self.assertEqual(data['history_scope'], {'rfq_type': 'flexible', 'excluded_other_type_sessions': 1})
        self.assertEqual({r['session_id'] for r in data['observations']}, {self.session['session_id']})
        web_app.current_session = SessionConfig.from_dict(standard)
        web_app.approved_cps = standard_cps
        status, data = self.request('GET', path + '&tenor=Jan27&band=-10')
        self.assertEqual(status, 200)
        self.assertEqual(data['history_scope'], {'rfq_type': 'standard_atm', 'excluded_other_type_sessions': 1})
        self.assertEqual({r['session_id'] for r in data['observations']}, {standard['session_id']})

    def test_get_monthly_summary_http_with_structure_key(self):
        status, data = self.request("GET", "/api/monthly-summary?scope=monthly&month=2026-09")
        self.assertEqual(status, 200)
        choice_key = data["structure_choices"][0]["key"]

        status2, data2 = self.request(
            "GET", f"/api/monthly-summary?scope=monthly&month=2026-09&structure_key={choice_key}"
        )
        self.assertEqual(status2, 200)
        self.assertEqual(data2["selected_structure_key"], choice_key)

    def test_history_all_scope_and_empty_range_and_bad_dates(self):
        status, data = self.request('GET', '/api/dashboard?scope=history&from=2026-09-01&to=2026-09-30')
        self.assertEqual(status, 200)
        self.assertEqual(data['rfqs'], 1)
        self.assertTrue(data['structure_choices'])
        self.assertFalse(data['premium_comparable'])
        status, data = self.request('GET', '/api/dashboard?scope=history&from=2026-08-01&to=2026-08-31')
        self.assertEqual(status, 200)
        self.assertEqual(data['rfqs'], 0)
        for query in ['from=bad&to=bad', 'from=2026-09-30&to=2026-09-01',
                      'from=2026-09-01&to=2026-09-30&structure_key=unknown']:
            status, data = self.request('GET', '/api/dashboard?scope=history&' + query)
            self.assertEqual(status, 400)
            self.assertTrue(data['error'])

    def test_history_scope_cp_catalogue_includes_noncurrent_rfqs(self):
        session, cps = flexible_example()
        session.update(session_id='20260923-01', date='2026-09-23')
        cps['CITI'] = dict(cps.pop('ANZ'), cp_name='CITI')
        self.manager.save_session(session, cps)
        status, data = self.request('GET', '/api/dashboard?scope=history&from=2026-09-01&to=2026-09-30&exclude_cp=ANZ')
        self.assertEqual(status, 200)
        self.assertEqual(data['rfqs'], 2)
        self.assertNotIn('ANZ', [r['cp'] for r in data['rows']])
        self.assertIn('CITI', [r['cp'] for r in data['rows']])

    def test_regression_bug_a_mixed_mode_month_preserves_standard_sessions(self):
        # Add a standard session into September 2026
        legacy_sess, legacy_cps = legacy_example()
        legacy_sess.update(session_id='20260921-01', date='2026-09-21')
        self.manager.save_session(legacy_sess, legacy_cps)

        # Standard mode should find the standard session and have all available sessions
        std = self.manager.get_cumulative_metrics(month_str='2026-09', analysis_mode='standard')
        self.assertIn('20260921-01', std['selected_session_ids'])
        self.assertGreaterEqual(len(std['available_sessions']), 2)

        # Default mode (None) on mixed month defaults gracefully to standard, never dropping standard results
        default_res = self.manager.get_cumulative_metrics(month_str='2026-09')
        self.assertIn('20260921-01', default_res['selected_session_ids'])
        self.assertGreaterEqual(len(default_res['available_sessions']), 2)

        # Flexible mode computes flex sessions without dropping any sessions from available_sessions
        flex = self.manager.get_cumulative_metrics(month_str='2026-09', analysis_mode='flexible')
        self.assertNotIn('20260921-01', flex['revision_selection'])
        self.assertGreaterEqual(len(flex['available_sessions']), 2)

    def test_regression_bug_b_history_scope_no_structure_key_returns_table_data(self):
        # GET /api/dashboard with scope=history and no structure_key must return non-empty table rows and choices
        status, data = self.request('GET', '/api/dashboard?scope=history&from=2026-09-01&to=2026-09-30')
        self.assertEqual(status, 200)
        self.assertGreater(len(data['rows']), 0, "Historical table rows must not be empty when structure_key is omitted")
        self.assertGreater(len(data['observations']), 0, "Historical observations must not be empty")
        self.assertGreater(len(data['structure_choices']), 0, "Structure choices must be provided for user selection")
        self.assertFalse(data['premium_comparable'], "Cross-structure performance view must not pool raw premiums")


    def test_arithmetic_mismatch_quotes_are_eligible_in_cumulative_summary(self):
        # CP with arithmetic mismatch (e.g. BNP with 1-cent difference) must remain eligible
        session, cps = flexible_example()
        session.update(session_id='20260924-02', date='2026-09-24', exercise_sequence=2)
        bnp_quotes = [dict(q, net_premium='4.11', buy_leg_premium='9.31', sell_leg_premium='5.19',
                           calculated_net='4.12', arithmetic_status='mismatch')
                      for q in cps['ANZ']['quotes']]
        cps['BNP'] = dict(cp_name='BNP', quotes=bnp_quotes, received_at='2030-09-24T16:15:00+08:00')
        self.manager.save_session(session, cps)
        res = self.manager.get_cumulative_metrics(month_str='2026-09', selected_session_ids=['20260924-02'], analysis_mode='flexible')
        bnp_row = next((r for r in res['rankings'] if r['cp_name'] == 'BNP'), None)
        self.assertIsNotNone(bnp_row, "BNP must not be dropped from cumulative rankings due to arithmetic mismatch")
        self.assertEqual(bnp_row['total_quotes'], len(session['requested_structures']))
        self.assertTrue(bnp_row['has_activity'])


if __name__ == "__main__":
    unittest.main()
