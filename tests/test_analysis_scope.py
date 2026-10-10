"""Analysis exclusions recalculate results, never erase quotes or frozen panels."""
from copy import deepcopy
from urllib.parse import urlencode
import unittest
from unittest.mock import patch

from analytics_engine import calculate_session_summary, calculate_monthly_summary
from dashboard_metrics import comparison, history, history_combined, package_summary
from flexible_rfq_helpers import flexible_example, legacy_example
from rfq_platform.application.analysis_scope import project_payload, scope_metadata, excluded_from_query
from rfq_platform.application.flexible_comparison import calculate_flexible_summary
from cp_parser.models import SessionConfig
import test_flexible_rfq_quote_http as http_fixture
import web_app


def example(flexible=False):
    session, cps = flexible_example(net_only=True) if flexible else legacy_example()
    session['counterparty_snapshot'] = {cp: {'code': cp, 'classification': 'ISDA', 'active': True}
                                        for cp in ('ANZ', 'CITI', 'JPM')}
    session['rfq_t'] = '16:00:00'
    for cp, premium in [('ANZ', '2.5'), ('CITI', '2.7'), ('JPM', '2.7')]:
        cps[cp] = deepcopy(cps['ANZ'])
        cps[cp].update(cp_name=cp, rfq_a='16:10:00', first_quoted_at='2030-09-24T16:10:00+08:00')
        for q in cps[cp]['quotes']:
            q['net_premium' if flexible else 'premium'] = premium
            if flexible:
                for field in ('calculated_net', 'effective_net'):
                    q.pop(field, None)
    return {'session': session, 'approved_cps': cps}


class TestAnalysisProjection(unittest.TestCase):
    def test_daily_both_schemas_recalculate_ties_best_delta_and_weighted_rank(self):
        for flexible in (False, True):
            with self.subTest(flexible=flexible):
                payload = example(flexible)
                original = deepcopy(payload)
                calculate = calculate_flexible_summary if flexible else calculate_session_summary
                all_result = calculate(**payload)
                visible = calculate(**project_payload(payload, ['ANZ']))
                before = {r['cp_name']: r for r in all_result['cp_summaries']}
                after = {r['cp_name']: r for r in visible['cp_summaries']}
                self.assertEqual(set(after), {'CITI', 'JPM'})
                self.assertAlmostEqual(before['CITI']['raw_avg_delta_best'], .2)
                self.assertEqual(after['CITI']['raw_avg_delta_best'], 0)
                self.assertEqual(after['CITI']['rank'], 1)
                self.assertEqual(after['JPM']['rank'], 1)
                self.assertEqual(after['CITI']['win_count'], len(visible['structures']))
                # Removing a competitor cannot change the Bloomberg baseline.
                self.assertEqual(before['CITI']['raw_avg_delta_bbg'], after['CITI']['raw_avg_delta_bbg'])
                empty = calculate(**project_payload(payload, ['ANZ', 'CITI', 'JPM']))
                self.assertEqual(empty['cp_summaries'], [])
                self.assertEqual(payload, original)
                self.assertEqual(calculate(**payload), all_result)

    def test_cumulative_recalculates_per_session_then_aggregate(self):
        payload = example()
        sessions = {'one': payload, 'two': deepcopy(payload)}
        result = calculate_monthly_summary('2026-08', sessions, excluded_cps=['ANZ'])
        self.assertEqual({r['cp_name'] for r in result['rankings']}, {'CITI', 'JPM'})
        for r in result['rankings']:
            self.assertEqual(r['rank'], 1)
            self.assertEqual(r['raw_avg_delta_best'], 0)
            self.assertEqual(r['best_quote_count'], 16)
        self.assertEqual(result['analysis_scope']['available_cps'], ['ANZ', 'CITI', 'JPM'])
        self.assertEqual(result['summary']['active_cps_count'], 2)
        self.assertIn('ANZ', payload['approved_cps'])

    def test_analytics_history_pairwise_keeps_same_pair_evidence(self):
        payload = example()
        projected = project_payload(payload, ['ANZ'])
        daily = comparison(projected, 'Jan27', '-5')
        self.assertEqual(daily['best_cps'], ['CITI', 'JPM'])
        self.assertTrue(all(r['delta_best'] == 0 for r in daily['rows']))
        all_history = history({'one': payload}, 'Jan27', '-5')
        filtered = history({'one': projected}, 'Jan27', '-5')
        self.assertEqual({r['cp'] for r in filtered['rows']}, {'CITI', 'JPM'})
        self.assertNotIn('ANZ', filtered['active_pairwise_cps'])
        self.assertEqual(filtered['pairwise']['CITI']['JPM'], all_history['pairwise']['CITI']['JPM'])
        combined = history_combined({'one': projected}, 'monthly', '-5')
        self.assertEqual({r['cp'] for r in combined['rows']}, {'CITI', 'JPM'})
        empty = history({'one': project_payload(payload, ['ANZ', 'CITI', 'JPM'])}, 'Jan27', '-5')
        self.assertEqual(empty['rows'], [])
        combined_empty = history_combined({'one': project_payload(payload, ['ANZ', 'CITI', 'JPM'])}, 'monthly', '-5')
        self.assertEqual(combined_empty['rows'], [])
        self.assertEqual(combined_empty['rfqs'], 1)  # CP selection is not RFQ selection.

    def test_unknown_codes_aliases_and_empty_snapshot_do_not_reintroduce_panel(self):
        self.assertIn('SCBB/S', excluded_from_query({'exclude_cp': ['SCBB', 'ANZ']}))
        payload = example()
        self.assertEqual(project_payload(payload, ['UNKNOWN']), payload)
        self.assertEqual(scope_metadata([payload], ['ANZ'])['visible_cps'], ['CITI', 'JPM'])


class TestAnalysisScopeHTTP(unittest.TestCase):
    setUp = http_fixture.TestExactQuoteHTTP.setUp
    tearDown = http_fixture.TestExactQuoteHTTP.tearDown
    request = http_fixture.TestExactQuoteHTTP.request

    def load(self, flexible):
        payload = example(flexible)
        self.manager.save_session(payload['session'], payload['approved_cps'])
        stored = self.manager.load_session(payload['session']['session_id'])
        web_app.current_session = SessionConfig.from_dict(stored['session'])
        web_app.approved_cps = stored['approved_cps']
        return stored

    def test_viewer_get_endpoints_share_scope_without_changing_revision(self):
        for flexible in (False, True):
            with self.subTest(flexible=flexible):
                stored = self.load(flexible)
                daily_query = urlencode({'structure_id': stored['session']['requested_structures'][0]['structure_id']}) if flexible else 'tenor=Jan27&band=-5'
                urls = ['/api/summary', '/api/dashboard?scope=daily&' + daily_query,
                        '/api/dashboard?scope=package']
                if not flexible:
                    urls += ['/api/monthly-summary?month=2026-08',
                             '/api/dashboard?scope=history&from=2026-08-01&to=2026-08-31&tenor=Jan27&band=-5',
                             '/api/dashboard?scope=history&from=2026-08-01&to=2026-08-31&tenor=monthly&band=-5']
                with patch('web_app.is_viewer_mode', return_value=True):
                    for path in urls:
                        filtered_url = path + ('&' if '?' in path else '?') + urlencode({'exclude_cp': 'ANZ'})
                        status, data = self.request(filtered_url, method='GET')
                        self.assertEqual(status, 200, data)
                        self.assertNotIn('ANZ', data['analysis_scope']['visible_cps'])
                        self.assertIn('ANZ', data['analysis_scope']['available_cps'])
                        for row in data.get('cp_summaries', data.get('rows', data.get('rankings', []))):
                            self.assertNotEqual(row.get('cp_name', row.get('cp')), 'ANZ')
                        empty_query = urlencode([('exclude_cp', cp) for cp in data['analysis_scope']['available_cps']])
                        status, empty = self.request(path + ('&' if '?' in path else '?') + empty_query, method='GET')
                        self.assertEqual(status, 200, empty)
                        self.assertEqual(empty['analysis_scope']['visible_cps'], [])
                        self.assertEqual(empty.get('cp_summaries', empty.get('rows', empty.get('rankings', []))), [])
                    status, restored = self.request('/api/summary', method='GET')
                    self.assertEqual(status, 200)
                    self.assertIn('ANZ', [r['cp_name'] for r in restored['cp_summaries']])
                self.assertEqual(stored, self.manager.load_session(stored['session']['session_id']))


if __name__ == '__main__':
    unittest.main()
