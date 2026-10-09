"""Real HTTP + disposable SQLite coverage for exact-strike quote review."""
from copy import deepcopy
import http.client
import json
from pathlib import Path
import tempfile
import threading
import unittest
from http.server import ThreadingHTTPServer
from unittest.mock import patch

from flexible_rfq_helpers import flexible_example
from cp_parser.models import SessionConfig
from session_manager import SessionManager
import web_app


class TestExactQuoteHTTP(unittest.TestCase):
    def test_outright_manual_approval_benchmark_and_dashboard_contract(self):
        from test_outright_put import request as outright_request
        self.session = outright_request()
        self.manager.save_session(self.session, {})
        web_app.current_session = SessionConfig.from_dict(self.manager.load_session(self.session['session_id'])['session'])
        status, draft = self.request('/api/parse', dict(self.binding(), cp_name='ANZ', entry_mode='manual', rfq_a='00:10:00'))
        self.assertEqual(status, 200, draft)
        body = self.approval(draft)
        body['selections'] = [dict(structure_id='put', values={'buy_leg_premium':'1.1234567890123456789'},
            quoted_at='00:10:00', change_confirmed=True)]
        status, saved = self.request('/api/approve', body)
        self.assertEqual(status, 200, saved)
        quote = saved['response']['quotes'][0]
        self.assertEqual(quote['net_premium'], '1.1234567890123456789')
        self.assertIsNone(quote['sell_leg_premium'])
        status, benchmark = self.request('/api/bbg-benchmark', dict(self.binding(), benchmarks=[dict(
            structure_id='put', net_premium='1.1', valuation_at='00:10:00')]))
        self.assertEqual(status, 200, benchmark)
        status, daily = self.request('/api/dashboard?scope=daily&structure_id=put', method='GET')
        self.assertEqual(status, 200, daily)
        self.assertEqual(daily['product'], 'BRENT_APO_PUT')
        self.assertEqual(daily['scope']['strike_pair'], '72 Put')
        row = next(r for r in daily['rows'] if r['cp']=='ANZ')
        self.assertEqual(row['quoted_net'], quote['net_premium'])
        self.assertIsNone(row['sell_leg_premium'])
        self.assertEqual(self.manager.load_session(self.session['session_id'])['approved_cps']['ANZ']['quotes'][0]['net_premium'], quote['net_premium'])

    def test_manual_draft_partial_approval_and_time_correction_are_revisioned(self):
        self.session['rfq_t'] = '23:50:00'
        self.manager.save_session(self.session, {})
        web_app.current_session = SessionConfig.from_dict(self.manager.load_session(self.session['session_id'])['session'])
        initial = self.binding()
        status, parsed = self.request('/api/parse', dict(initial, cp_name='ANZ', entry_mode='manual', rfq_a='00:10:00'))
        self.assertEqual(status, 200, parsed)
        self.assertEqual(self.binding(), initial)  # creating a draft is not approval
        self.assertEqual(parsed['candidates'], [])
        self.assertEqual(parsed['entry_mode'], 'manual')
        sid = self.session['requested_structures'][0]['structure_id']
        body = self.approval(parsed)
        body['selections'] = [dict(structure_id=sid, values={'net_premium': '1.123456789012345'},
                                   quoted_at='001000', change_confirmed=True)]
        status, saved = self.request('/api/approve', body)
        self.assertEqual(status, 200, saved)
        q = saved['response']['quotes'][0]
        self.assertEqual(q['net_premium'], '1.123456789012345')
        self.assertIsNone(q['buy_leg_premium'])
        self.assertEqual(q['quoted_at'], '2030-09-25T00:10:00+08:00')
        self.assertEqual(q['review_method'], 'manual_entry')
        self.assertEqual(q['timestamp_basis'], 'user_entered_quote_time_MYT')
        self.assertEqual(saved['response']['response_coverage'], 'partial')
        self.assertEqual(len(self.manager.load_session(self.session['session_id'])['approved_cps']), 1)
        self.assertEqual(self.request('/api/approve', body)[0], 409)
        stored = self.manager.load_session(self.session['session_id'])
        update = dict(self.binding(), cp_name='ANZ', edits=[dict(structure_id=sid, quoted_at='002000')])
        status, changed = self.request('/api/exact-quote-update', update)
        self.assertEqual(status, 200, changed)
        q2 = changed['response']['quotes'][0]
        self.assertEqual(q2['quoted_at'], '2030-09-25T00:20:00+08:00')
        self.assertEqual(q2['edit_history'][-1]['quoted_at'], q['quoted_at'])
        self.assertEqual(q2['net_premium'], q['net_premium'])
        self.assertEqual(changed['response']['source_messages'], stored['approved_cps']['ANZ']['source_messages'])
        after = self.manager.load_session(self.session['session_id'])
        invalid = dict(self.binding(), cp_name='ANZ', edits=[dict(structure_id=sid, quoted_at='25:70:00')])
        self.assertEqual(self.request('/api/exact-quote-update', invalid)[0], 422)
        self.assertEqual(self.manager.load_session(self.session['session_id']), after)
        self.assertEqual(self.request('/api/exact-quote-update', update)[0], 409)

    def test_manual_entry_rejects_missing_time_bad_terms_and_viewer(self):
        body = dict(self.binding(), cp_name='ANZ', entry_mode='manual', rfq_a='16:20:00')
        with patch('web_app.is_viewer_mode', return_value=True):
            self.assertEqual(self.request('/api/parse', body)[0], 403)
        status, parsed = self.request('/api/parse', body)
        self.assertEqual(status, 200, parsed)
        approval = self.approval(parsed)
        selection = dict(structure_id=self.session['requested_structures'][0]['structure_id'],
                         values={'net_premium': '1.2'}, change_confirmed=True)
        approval['selections'] = [selection]
        initial = self.manager.load_session(self.session['session_id'])
        self.assertEqual(self.request('/api/approve', approval)[0], 422)
        selection['quoted_at'] = '16:21:00'
        selection['structure_id'] = 'not_requested'
        self.assertEqual(self.request('/api/approve', approval)[0], 422)
        self.assertEqual(self.manager.load_session(self.session['session_id']), initial)

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.manager = SessionManager(storage_dir=Path(self.temp.name) / 'sessions',
            db_path=Path(self.temp.name) / 'db.sqlite', write_json_backup=False)
        self.session, _ = flexible_example()
        self.session['benchmarks'] = []
        self.manager.save_session(self.session, {})
        self.originals = {name: getattr(web_app, name) for name in ('session_manager', 'current_session', 'approved_cps', 'parse_drafts')}
        web_app.session_manager = self.manager
        web_app.current_session = SessionConfig.from_dict(self.manager.load_session(self.session['session_id'])['session'])
        web_app.approved_cps = {}
        web_app.parse_drafts = web_app.ParseDraftStore(900)
        self.server = ThreadingHTTPServer(('127.0.0.1', 0), web_app.DashboardHandler)
        self.thread = threading.Thread(target=self.server.serve_forever, kwargs={'poll_interval': 0.01}, daemon=True)
        self.thread.start()
        self.text = (Path(__file__).parent / 'fixtures/flexible_rfq/tenor_rows.txt').read_text()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(3)
        for name, value in self.originals.items():
            setattr(web_app, name, value)
        self.temp.cleanup()

    def request(self, path, body=None, method='POST'):
        conn = http.client.HTTPConnection('127.0.0.1', self.server.server_port, timeout=10)
        conn.request(method, path, json.dumps(body) if body is not None else None, {'Content-Type': 'application/json'})
        response = conn.getresponse()
        self.assertIn('application/json', response.getheader('Content-Type'))
        self.assertIn('no-store', response.getheader('Cache-Control'))
        data = json.loads(response.read())
        conn.close()
        return response.status, data

    def binding(self):
        loaded = self.manager.load_session(self.session['session_id'])
        return dict(session_id=self.session['session_id'], expected_revision_id=loaded['active_revision_id'], expected_row_version=loaded['row_version'])

    def test_comparison_get_contract_is_readonly_with_optional_legs(self):
        session, quotes = flexible_example()
        self.manager.save_session(session, quotes)
        stored = self.manager.load_session(session['session_id'])
        web_app.current_session = SessionConfig.from_dict(stored['session'])
        web_app.approved_cps = stored['approved_cps']
        with patch('web_app.is_viewer_mode', return_value=True):
            status, summary = self.request('/api/summary', method='GET')
            self.assertEqual(status, 200)
            self.assertEqual(summary['structure_schema_version'], 2)
            self.assertEqual(len(summary['structures']), 16)
            cp = next(c for c in summary['cp_summaries'] if c['cp_name'] == 'ANZ')
            self.assertEqual(cp['quote_count'], 16)
            self.assertEqual(cp['bbg_observation_count'], 1)
            sid = session['requested_structures'][0]['structure_id']
            status, daily = self.request('/api/dashboard?scope=daily&structure_id=' + sid, method='GET')
            self.assertEqual(status, 200)
            row = next(r for r in daily['rows'] if r['cp'] == 'ANZ')
            self.assertEqual(row['calculated_net'], '2.1')
            self.assertEqual(row['quoted_net'], '2.1')
            self.assertEqual(row['buy_leg_premium'], '3.25')
            self.assertEqual(row['sell_leg_premium'], '1.15')
        self.assertEqual(stored, self.manager.load_session(session['session_id']))

    def parse(self, text=None):
        status, data = self.request('/api/parse', dict(self.binding(), cp_name='ANZ', raw_text=text or self.text, rfq_a='16:20:00'))
        self.assertEqual(status, 200, data)
        return data

    def approval(self, parsed):
        return dict(parsed['revision_tokens'], cp_name='ANZ', parse_id=parsed['parse_id'],
                    rfq_id=parsed['rfq_id'], rfq_revision=parsed['rfq_revision'], terms_confirmed=True,
                    review_note='Reviewed all rows and ignored synthetic disclaimer',
                    selections=[dict(candidate_id=c['candidate_id'], structure_id=c['structure_id']) for c in parsed['candidates']])

    def test_parse_is_readonly_approve_persists_and_reload_has_all_sixteen(self):
        initial = self.binding()
        parsed = self.parse()
        self.assertEqual(self.binding(), initial)
        body = self.approval(parsed)
        with patch.object(web_app.DashboardHandler, '_auto_sync_master', side_effect=AssertionError('Phase 6 only')):
            status, data = self.request('/api/approve', body)
        self.assertEqual(status, 200, data)
        self.assertEqual(data['status'], 'approved')
        self.assertEqual(len(data['response']['quotes']), 16)
        self.assertNotEqual(self.binding(), initial)
        self.assertIsNone(web_app.parse_drafts.get(parsed['parse_id']))
        loaded = self.manager.load_session(self.session['session_id'])
        self.assertEqual(len(loaded['approved_cps']['ANZ']['quotes']), 16)
        self.assertEqual(loaded['approved_cps']['ANZ']['source_messages'][0]['raw_text'], self.text)
        self.assertIsNone(loaded['approved_cps']['ANZ']['quotes'][0]['buy_leg_premium'])
        self.assertIn('reviewed_by', loaded['approved_cps']['ANZ']['quotes'][0])
        with self.manager.repository._connection() as db:
            self.assertFalse(db.execute('PRAGMA foreign_key_check').fetchall())
        status, payload = self.request('/api/session', method='GET')
        self.assertEqual(status, 200)

    def test_partial_then_supplement_preserves_previous_quotes_and_sources(self):
        parsed = self.parse()
        body = self.approval(parsed)
        body['selections'] = body['selections'][:4]
        self.assertEqual(self.request('/api/approve', body)[0], 200)
        first = self.manager.load_session(self.session['session_id'])
        parsed = self.parse()
        body = self.approval(parsed)
        body['selections'] = body['selections'][4:]
        status, data = self.request('/api/approve', body)
        self.assertEqual(status, 200, data)
        response = data['response']
        self.assertEqual(response['response_coverage'], 'complete')
        self.assertEqual(len(response['source_messages']), 2)
        self.assertEqual(response['quotes'][:4], first['approved_cps']['ANZ']['quotes'])

    def test_stale_draft_cannot_be_rebound_to_new_revision(self):
        parsed = self.parse()
        session = deepcopy(self.manager.load_session(self.session['session_id'])['session'])
        session['rfq_t'] = '15:01:00'
        self.manager.save_session(session, {})
        body = self.approval(parsed)
        body.update(self.binding())
        status, data = self.request('/api/approve', body)
        self.assertEqual(status, 409)
        self.assertEqual(data['code'], 'RFQ_CONFLICT')
        self.assertEqual(self.manager.load_session(self.session['session_id'])['approved_cps'], {})

    def test_invalid_approval_does_not_change_db_or_consume_draft(self):
        parsed = self.parse()
        binding = self.binding()
        for alteration in ('wrong_cp', 'no_terms', 'forged_candidate', 'duplicate', 'float', 'expired'):
            with self.subTest(alteration=alteration):
                body = self.approval(parsed)
                if alteration == 'wrong_cp': body['cp_name'] = 'CITI'
                elif alteration == 'no_terms': body['terms_confirmed'] = False
                elif alteration == 'forged_candidate': body['selections'][0]['candidate_id'] = 'fake'
                elif alteration == 'duplicate': body['selections'][1] = body['selections'][0]
                elif alteration == 'float': body['selections'][0]['values'] = {'net_premium': 1.1}
                else: body['parse_id'] = 'expired'
                self.assertIn(self.request('/api/approve', body)[0], (409, 422))
                self.assertEqual(self.binding(), binding)
                self.assertIsNotNone(web_app.parse_drafts.get(parsed['parse_id']))

    def test_manual_mapping_is_audited_and_unrequested_rejected(self):
        parsed = self.parse('Ambiguous quote: 2.10 for Q131 80/70')
        body = self.approval(parsed)
        body['selections'] = [dict(source_line=1, structure_id='wrong', values={'net_premium': '2.10'}, reason='Confirmed with CP')]
        self.assertEqual(self.request('/api/approve', body)[0], 422)
        body['selections'][0]['structure_id'] = self.session['requested_structures'][0]['structure_id']
        status, data = self.request('/api/approve', body)
        self.assertEqual(status, 200, data)
        self.assertEqual(data['response']['quotes'][0]['review_method'], 'manual_mapping')

    def test_viewer_cannot_parse_or_approve(self):
        parsed = self.parse()
        with patch.dict('os.environ', {'RFQ_VIEWER_MODE': '1'}):
            for path, body in [('/api/parse', dict(self.binding(), cp_name='ANZ', raw_text=self.text, rfq_a='16:20:00')),
                               ('/api/approve', self.approval(parsed))]:
                self.assertEqual(self.request(path, body)[0], 403)

    def test_configuration_cannot_forge_panel(self):
        config = {k: deepcopy(self.session[k]) for k in ('structure_schema_version', 'date', 'delivery_periods', 'requested_structures')}
        config.update(creating=True, counterparty_snapshot={'FAKE': {'classification': 'ISDA'}})
        self.assertEqual(self.request('/api/rfq-structures/preview', config)[0], 400)

    def test_derived_net_roundtrips_as_null_supplied_net_and_exact_sql_values(self):
        parsed = self.parse("17:06:16\nQ1'31 x88.01\n80/70 ... 3.25/1.15\n17:06:26\n1H'31 x86.02\n80/70 ... 4.25/1.25")
        self.assertEqual(len(parsed['candidates']), 2)
        self.assertEqual([c['net_basis'] for c in parsed['candidates']], ['derived_from_legs'] * 2)
        self.assertTrue(all(c['values']['net_premium'] is None for c in parsed['candidates']))
        status, data = self.request('/api/approve', self.approval(parsed))
        self.assertEqual(status, 200, data)
        loaded = self.manager.load_session(self.session['session_id'])
        response = loaded['approved_cps']['ANZ']
        self.assertEqual(response['first_quoted_at'][11:19], '17:06:16')
        self.assertEqual([q['quoted_at'][11:19] for q in response['quotes']], ['17:06:16', '17:06:26'])
        self.assertEqual([q['effective_net'] for q in response['quotes']], ['2.1', '3'])
        self.assertTrue(all(q['net_premium'] is None and q['arithmetic_status'] == 'derived_only' for q in response['quotes']))
        with self.manager.repository._connection() as db:
            rows = db.execute('SELECT net_premium,buy_leg_premium,sell_leg_premium,payload_json FROM revision_exact_quotes WHERE revision_id=? ORDER BY structure_id', (loaded['active_revision_id'],)).fetchall()
            self.assertEqual(len(rows), 2)
            self.assertTrue(all(r['net_premium'] is None for r in rows))
            self.assertEqual(rows[0]['buy_leg_premium'], '3.25')
            self.assertEqual(json.loads(rows[0]['payload_json'])['net_basis'], 'derived_from_legs')
            self.assertEqual(db.execute('PRAGMA integrity_check').fetchone()[0], 'ok')
            self.assertFalse(db.execute('PRAGMA foreign_key_check').fetchall())
        # Whole-RFQ reset remains guarded; targeted CP operations have revisioned handlers.
        self.assertEqual(self.request('/api/reset-session', self.binding())[0], 409)
        # Phase 6: Excel export is now active
        conn = http.client.HTTPConnection('127.0.0.1', self.server.server_port, timeout=10)
        conn.request('GET', f"/api/export-excel?session_id={self.session['session_id']}")
        res = conn.getresponse()
        self.assertEqual(res.status, 200)
        self.assertIn('spreadsheetml', res.getheader('Content-Type'))
        raw = res.read()
        self.assertTrue(len(raw) > 1000)
        conn.close()

    def test_saved_quote_in_place_update_and_cp_controls_preserve_history(self):
        parsed = self.parse()
        status, approved = self.request('/api/approve', self.approval(parsed))
        self.assertEqual(status, 200, approved)
        before = self.manager.load_session(self.session['session_id'])
        original = before['approved_cps']['ANZ']
        quote = original['quotes'][0]
        body = dict(self.binding(), cp_name='ANZ', edits=[dict(structure_id=quote['structure_id'],
            values={'net_premium': '2.51'})])
        status, updated = self.request('/api/exact-quote-update', body)
        self.assertEqual(status, 200, updated)
        after = self.manager.load_session(self.session['session_id'])
        self.assertEqual(after['approved_cps']['ANZ']['quotes'][0]['net_premium'], '2.51')
        self.assertEqual(after['approved_cps']['ANZ']['raw_text'], original['raw_text'])
        self.assertEqual(len(after['approved_cps']['ANZ']['quotes'][0]['edit_history']), 1)
        self.assertEqual(self.request('/api/exact-quote-update', body)[0], 409)  # stale revision
        invalid = dict(self.binding(), cp_name='ANZ', edits=[dict(structure_id=quote['structure_id'],
            values={'net_premium': '-1'})])
        self.assertEqual(self.request('/api/exact-quote-update', invalid)[0], 422)
        self.assertEqual(self.manager.load_session(self.session['session_id']), after)
        status, changed_time = self.request('/api/update-cp-time', dict(self.binding(), cp_name='ANZ', rfq_a='17:10:00'))
        self.assertEqual(status, 200, changed_time)
        self.assertEqual(self.manager.load_session(self.session['session_id'])['approved_cps']['ANZ']['rfq_a'], '17:10:00')
        status, removed = self.request('/api/remove-cp', dict(self.binding(), cp_name='ANZ'))
        self.assertEqual(status, 200, removed)
        self.assertNotIn('ANZ', self.manager.load_session(self.session['session_id'])['approved_cps'])


if __name__ == '__main__':
    unittest.main()
