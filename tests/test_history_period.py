"""Synthetic-only period/session parity between cumulative and executive history."""
from copy import deepcopy
import http.client
from http.server import ThreadingHTTPServer
import json
import threading
import unittest
from urllib.parse import urlencode

from cp_parser.models import SessionConfig
from rfq_platform.application.report_period import history_period, resolve_period
import tests.test_cumulative_excel_export as fixture


class PeriodBoundaryTests(unittest.TestCase):
    def test_presets_and_custom_boundaries(self):
        for scope, month, extra, start, end in (
            ('monthly', '2024-02', {}, '2024-02-01', '2024-02-29'),
            ('mtd', '2026-10', {'date_to': '2026-10-02'}, '2026-10-01', '2026-10-02'),
            ('ytd', '2026-10', {'date_to': '2026-10-02'}, '2026-01-01', '2026-10-02'),
            ('custom', '2026-10', {'date_from': '2025-12-31', 'date_to': '2026-01-01'}, '2025-12-31', '2026-01-01'),
        ):
            with self.subTest(scope=scope):
                period = resolve_period(scope, month, **extra)
                self.assertEqual((period['date_from'], period['date_to']), (start, end))

    def test_legacy_ytd_keeps_month_end_but_new_history_requires_cutoff(self):
        self.assertEqual(resolve_period('ytd', '2026-09')['date_to'], '2026-09-30')
        with self.assertRaises(ValueError):
            history_period({'period': ['ytd'], 'month': ['2026-09']}, '2026-09')
        period = history_period({'from': ['2026-08-31'], 'to': ['2026-09-01']}, '2026-09')
        self.assertEqual(period['scope'], 'custom')
        self.assertEqual(period['date_from'], '2026-08-31')

    def test_invalid_boundaries_and_repeated_parameters(self):
        for kwargs in (dict(scope='mtd', month_str='2026-10'),
                       dict(scope='ytd', month_str='2026-10', date_to='2026-09-30'),
                       dict(scope='monthly', month_str='2026-13'),
                       dict(scope='custom', month_str='2026-10', date_from='2026-10-03', date_to='2026-10-01'),
                       dict(scope='custom', month_str='2026-10', date_from='20261001', date_to='2026-10-02')):
            with self.subTest(kwargs=kwargs), self.assertRaises(ValueError): resolve_period(**kwargs)
        for query in ({'period': ['monthly', 'ytd']}, {'period': ['monthly'], 'month': ['2026-09', '2026-10']},
                      {'period': ['custom'], 'from': ['2026-09-01', '2026-09-02'], 'to': ['2026-09-30']}):
            with self.assertRaises(ValueError): history_period(query, '2026-09')


class ExecutivePeriodHTTPTests(unittest.TestCase):
    def setUp(self):
        fixture.CumulativeExcelExportTests.setUp(self)
        import web_app
        self.app = web_app
        original = (web_app.session_manager, web_app.current_session, web_app.approved_cps)
        self.addCleanup(self.restore, original)
        web_app.session_manager = self.manager
        class QuietHandler(web_app.DashboardHandler):
            def log_message(self, *args): pass
        self.server = ThreadingHTTPServer(('127.0.0.1', 0), QuietHandler)
        self.thread = threading.Thread(target=self.server.serve_forever, kwargs={'poll_interval': 0.01}, daemon=True)
        self.thread.start()
        self.addCleanup(self.stop)

    def restore(self, original):
        self.app.session_manager, self.app.current_session, self.app.approved_cps = original

    def stop(self):
        self.server.shutdown(); self.server.server_close(); self.thread.join(3)

    def activate(self, flexible):
        session, cps = deepcopy(self.saved['20260915-02' if flexible else '20260915-01'])
        self.app.current_session = SessionConfig.from_dict(session)
        self.app.approved_cps = cps

    def get(self, params, status=200):
        client = http.client.HTTPConnection('127.0.0.1', self.server.server_port, timeout=30)
        try:
            client.request('GET', '/api/dashboard?'+urlencode(params, doseq=True))
            response = client.getresponse()
            data = json.loads(response.read())
            self.assertEqual(response.status, status)
            return data
        finally: client.close()

    def test_all_presets_match_cumulative_selected_revisions_and_legacy_results(self):
        for flexible in (False, True):
            self.activate(flexible)
            for scope, extra in (('monthly', {}), ('mtd', {'date_to': '2026-09-15'}),
                                 ('ytd', {'date_to': '2026-09-01'}),
                                 ('custom', {'from': '2026-08-31', 'to': '2026-09-15'})):
                with self.subTest(flexible=flexible, scope=scope):
                    params = dict(scope='history', period=scope, month='2026-09', tenor='Jan27', band='-5',
                                  exclude_cp='CP_C', **extra)
                    result = self.get(params)
                    cumulative = self.manager.get_cumulative_metrics(scope=scope, month_str='2026-09',
                        date_from=extra.get('from'), date_to=extra.get('to', extra.get('date_to')),
                        analysis_mode='flexible' if flexible else 'standard', excluded_cps=['CP_C'])
                    self.assertEqual(set(result['selected_session_ids']), set(cumulative['selected_session_ids']))
                    period = result['report_period']
                    self.assertEqual((period['date_from'], period['date_to']),
                                     (cumulative['date_from'], cumulative['date_to']))
                    legacy = self.get(dict(scope='history', tenor='Jan27', band='-5', exclude_cp='CP_C',
                        **{'from': period['date_from'], 'to': period['date_to']}))
                    # Presets change record selection only, not any chart's metric definition.
                    result.pop('report_period'); legacy.pop('report_period')
                    self.assertEqual(result, legacy)

    def test_multi_selection_and_cp_filters_apply_to_every_history_result(self):
        for flexible in (False, True):
            with self.subTest(flexible=flexible):
                self.activate(flexible)
                suffix = '-02' if flexible else '-01'
                selected = ['20260901'+suffix, '20260915'+suffix]
                args = dict(scope='history', period='monthly', month='2026-09', tenor='Jan27', band='-5',
                            session_ids=','.join(selected), exclude_cp='CP_C')
                result = self.get(args)
                self.assertEqual(set(result['selected_session_ids']), set(selected))
                self.assertEqual(result['analysis_scope']['visible_cps'], ['CP_A', 'CP_B'])
                self.assertEqual(len(result['available_sessions']), 3)
                self.assertTrue(all(row['session_id'].endswith(suffix) for row in result['available_sessions']))
                expected = self.get({**args, 'period': 'custom', 'from': '2026-09-01', 'to': '2026-09-30'})
                result.pop('report_period'); expected.pop('report_period')
                self.assertEqual(result, expected)

    def test_empty_wrong_mode_outside_range_and_ambiguous_selection_rejected(self):
        for flexible in (False, True):
            self.activate(flexible)
            suffix = '-02' if flexible else '-01'
            wrong = '20260901-01' if flexible else '20260901-02'
            for selected in ('', ',', '20260831'+suffix, wrong, '20260901'+suffix+',20260901'+suffix):
                with self.subTest(flexible=flexible, selected=selected):
                    self.get(dict(scope='history', period='monthly', month='2026-09', tenor='Jan27', band='-5',
                                  session_ids=selected), 400)
            self.get(dict(scope='history', period='mtd', month='2026-09'), 400)
            self.get(dict(scope='history', period='ytd', month='2026-09'), 400)

    def test_overnight_arrivals_do_not_move_business_date_scope(self):
        for flexible in (False, True):
            self.activate(flexible)
            response = self.get(dict(scope='history', period='custom', **{'from': '2026-08-31', 'to': '2026-08-31'},
                                     tenor='Jan27', band='-5'))
            self.assertEqual(len(response['selected_session_ids']), 1)
            self.assertEqual(response['available_sessions'][0]['date'], '2026-08-31')
            self.assertEqual(response['available_sessions'][0]['activity_date_to'], '2026-09-01')
