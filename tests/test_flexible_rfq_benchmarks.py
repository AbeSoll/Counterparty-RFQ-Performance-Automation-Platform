"""Phase 4: real local HTTP/SQLite, fake desktop only; never controls Bloomberg."""
from copy import deepcopy
import http.client
from http.server import ThreadingHTTPServer
import json
from pathlib import Path
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch

if str(Path(__file__).parent) not in sys.path:
    sys.path.insert(0, str(Path(__file__).parent))

import bbg_ovml_bot as bot
import test_bbg_ovml_bot as desktop
from flexible_rfq_helpers import flexible_example
from rfq_platform.application.flexible_benchmarks import (
    create_exact_job, validate_exact_job, validate_exact_result, period_screen_inputs, reviewed_exact_benchmarks)
from rfq_platform.application.structure_composer import preview_configuration
from rfq_platform.application.screen_automation import ScreenAutomationValidationError
from cp_parser.models import SessionConfig
from session_manager import SessionManager
import web_app


def job_for(session, selected=None):
    context = dict(session_id=session['session_id'], expected_revision_id='rev-test', expected_row_version=1)
    job = json.loads(json.dumps(create_exact_job(session, context, selected)))
    job['job_token'] = 'test_token_for_exact_capture_1234'
    return job


def captured_result(job, root, *, controller=None, dry_run=False):
    controller = controller or desktop.FakeController(values={
        (7, 7): '2.100', (8, 8): '88.123', (9, 9): job['context']['rfq_date'] + 'T16:30:00+08:00'})
    return bot.execute_job(job, job_path=Path(root) / 'job.json', coords=desktop.coordinates(),
                           controller=controller, output_root=Path(root), dry_run=dry_run)


class TestExactBenchmarkContracts(unittest.TestCase):
    def setUp(self):
        self.session, _ = flexible_example()
        self.session['benchmarks'] = []

    def test_q_h_cal_schedules_and_same_width_identities(self):
        job = job_for(self.session)
        self.assertEqual(len(job['structures']), 16)
        self.assertEqual([r['strip_period_count'] for r in job['structures']], [3]*4+[6]*8+[12]*4)
        self.assertEqual(len({r['economic_key'] for r in job['structures']}), 16)
        self.assertEqual(len({r['key'] for r in job['structures']}), 16)
        self.assertEqual(job['structures'][0]['upper_strike'], '80')
        self.assertEqual(job['structures'][-1]['date_end'], '123131')
        self.assertEqual(bot.validate_job(job, require_token=True)['schema_version'], 2)

    def test_custom_contiguous_year_crossing_and_leap_month(self):
        p = dict(period_id='p', label='Custom', delivery_months=['2027-12','2028-01','2028-02'])
        self.assertEqual(period_screen_inputs(p), dict(date_start='120127', date_end='022928', strip_period_count=3))

    def test_unsupported_schedules_and_batches_are_not_silently_shortened(self):
        for months, sizes in [(['2031-01','2031-03'], None), (['2031-01','2031-02'], ['1','2']),
                ([f'2031-{m:02}' for m in range(1,13)]+['2032-01'], None)]:
            with self.subTest(months=months), self.assertRaises(ValueError):
                period_screen_inputs(dict(period_id='p',label='Custom',delivery_months=months,monthly_quantities_bbl=sizes))
        for selected in [[], ['unknown'], [self.session['requested_structures'][0]['structure_id']]*101]:
            with self.subTest(selected=selected), self.assertRaises(ValueError): job_for(self.session, selected)
        ids = [s['structure_id'] for s in self.session['requested_structures']][::3]
        self.assertEqual([s['key'] for s in job_for(self.session, ids)['structures']], ids)

    def test_whole_period_payoff_is_not_substituted_with_monthly_strip_capture(self):
        structure = self.session['requested_structures'][0]
        structure.update(quote_basis='WHOLE_PERIOD_APO', settlement_convention='SINGLE_PERIOD')
        with self.assertRaisesRegex(ValueError, 'not one whole-period option'):
            job_for(self.session, [structure['structure_id']])
        structure.update(quote_basis='MONTHLY_STRIP', settlement_convention='INDEPENDENT_MONTHLY')
        job = job_for(self.session, [structure['structure_id']])
        self.assertEqual(job['structures'][0]['strip_period_count'], 3)

    def test_exact_capture_uses_fixed_strikes_no_atm_or_end_date_or_screenshots(self):
        job = job_for(self.session, [self.session['requested_structures'][0]['structure_id']])
        c = desktop.FakeController(values={(7,7):'0.000', (8,8):'88.123', (9,9):'2030-09-24T16:30:00+08:00'})
        with tempfile.TemporaryDirectory() as root:
            result = captured_result(job, root, controller=c)
            self.assertEqual(result['status'], 'completed', result)
            preview = validate_exact_result(job, result)
        q = next(iter(preview['benchmarks'].values()))
        self.assertEqual(q['net_premium'], '0')
        self.assertEqual(q['swap_ref'], '88.123')  # intentionally not ATM 80
        self.assertIn(((3,3), '80'), c.typed)
        self.assertNotIn((2,2), [coord for coord, _ in c.typed])
        self.assertFalse(c.screenshots)
        self.assertFalse((10,10) in c.clicked or (11,11) in c.clicked)
        self.assertTrue(c.hotkey_removed)

    def test_precision_and_job_tampering(self):
        self.session['requested_structures'][0]['buy_put_strike'] = '80.1234567890123456789'
        job = job_for(self.session, [self.session['requested_structures'][0]['structure_id']])
        with tempfile.TemporaryDirectory() as root:
            result = captured_result(job, root)
            self.assertEqual(result['rows'][0]['upper_strike'], '80.1234567890123456789')
            validate_exact_result(job, result)
        for field, value in [('upper_strike','80'), ('strip_period_count',6), ('economic_key','wrong')]:
            altered = deepcopy(job); altered['structures'][0][field] = value
            with self.subTest(field=field), self.assertRaises(ValueError): validate_exact_job(altered)

    def test_stopped_partial_dry_run_and_wrong_evidence_rejected(self):
        job = job_for(self.session, [self.session['requested_structures'][0]['structure_id']])
        with tempfile.TemporaryDirectory() as root:
            good = captured_result(job, root)
            dry = captured_result(job, root, dry_run=True)
        for field, value in [('status','partial'), ('execution_mode','DRY_RUN'), ('job_token','wrong'), ('rows',[])]:
            bad = deepcopy(good); bad[field] = value
            with self.subTest(field=field), self.assertRaises(ScreenAutomationValidationError): validate_exact_result(job, bad)
        with self.assertRaises(ScreenAutomationValidationError): validate_exact_result(job, dry)
        for field, value in [('upper_strike','81'), ('delivery_months',['2031-02']), ('valuation_time','16:30:00')]:
            bad = deepcopy(good); bad['rows'][0][field] = value
            with self.subTest(field=field), self.assertRaises(ScreenAutomationValidationError): validate_exact_result(job, bad)
        bad = deepcopy(good); bad['rows'][0]['raw_values']['avg_price_premium'] = '9'
        with self.assertRaises(ScreenAutomationValidationError): validate_exact_result(job, bad)

    def test_clock_only_or_bad_schedule_readback_is_partial(self):
        job = job_for(self.session, [self.session['requested_structures'][0]['structure_id']])
        for failure in ('clock', 'readback', 'stop'):
            c = desktop.FakeController(values={(7,7):'2.1', (8,8):'88', (9,9):'16:30:00'})
            if failure == 'readback':
                original = c.copy_field
                c.copy_field = lambda coord, **kw: '99' if tuple(coord)==(5,5) else original(coord, **kw)
            if failure == 'stop': c.copy_field = lambda *args: (_ for _ in ()).throw(KeyboardInterrupt())
            with tempfile.TemporaryDirectory() as root: result = captured_result(job, root, controller=c)
            self.assertIn(result['status'], ('partial','stopped'))
            with self.assertRaises(ScreenAutomationValidationError): validate_exact_result(job, result)


class TestExactBenchmarkHTTP(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.manager = SessionManager(storage_dir=Path(self.temp.name)/'sessions', db_path=Path(self.temp.name)/'db.sqlite',write_json_backup=False)
        self.session, self.responses = flexible_example(); self.session['benchmarks'] = []
        self.manager.save_session(self.session, self.responses)
        self.originals = {k:getattr(web_app,k) for k in ('session_manager','current_session','approved_cps','bbg_previews','bbg_screen_jobs','benchmark_workflow')}
        web_app.session_manager = self.manager
        web_app.current_session = SessionConfig.from_dict(self.session); web_app.approved_cps = self.responses
        web_app.bbg_previews = web_app.ParseDraftStore(900); web_app.bbg_screen_jobs = web_app.ParseDraftStore(900)
        web_app.benchmark_workflow = None
        self.server = ThreadingHTTPServer(('127.0.0.1',0),web_app.DashboardHandler)
        self.thread = threading.Thread(target=self.server.serve_forever,kwargs={'poll_interval':.01},daemon=True); self.thread.start()
        self.sync = patch.object(web_app.DashboardHandler,'_auto_sync_master',side_effect=AssertionError('No Excel in Phase 4'))
        self.sync.start()

    def tearDown(self):
        self.server.shutdown(); self.server.server_close(); self.thread.join(3); self.sync.stop()
        for k,v in self.originals.items(): setattr(web_app,k,v)
        self.temp.cleanup()

    def stored(self): return self.manager.load_session(self.session['session_id'])
    def context(self):
        s = self.stored()
        return dict(session_id=self.session['session_id'],expected_revision_id=s['active_revision_id'],expected_row_version=s['row_version'])

    def request(self,path,body,headers=None):
        conn = http.client.HTTPConnection('127.0.0.1',self.server.server_port,timeout=10)
        try:
            conn.request('POST',path,body if headers else json.dumps(body),headers or {'Content-Type':'application/json'})
            r = conn.getresponse(); data=json.loads(r.read())
            self.assertIn('application/json',r.getheader('Content-Type')); self.assertIn('no-store',r.getheader('Cache-Control'))
            return r.status,data
        finally: conn.close()

    def job(self, ids=None):
        status,data = self.request('/api/bbg-screen-job',dict(self.context(),structure_ids=ids))
        self.assertEqual(status,200,data); return data['job']

    def upload(self,result):
        boundary='----exact-test'
        body=(f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="result.json"\r\nContent-Type: application/json\r\n\r\n'+json.dumps(result)+f'\r\n--{boundary}--\r\n').encode()
        return self.request('/api/bbg-screen-result',body,{'Content-Type':f'multipart/form-data; boundary={boundary}'})

    def test_job_preview_review_save_reload_preserves_quotes_and_exact_sql(self):
        before=self.stored(); job=self.job()
        result=captured_result(job,self.temp.name)
        status,preview=self.upload(result); self.assertEqual(status,200,preview)
        self.assertEqual(before,self.stored())  # capture/import is detached review only
        rows=[{k:q.get(k) for k in ('structure_id','net_premium','buy_leg_premium','sell_leg_premium','swap_ref','valuation_at','upper_avg_vol','lower_avg_vol')} for q in preview['benchmarks'].values()]
        body=dict(self.context(),terms_confirmed=True,preview_id=preview['preview_id'],review_note='Synthetic capture reviewed',benchmarks=rows)
        status,saved=self.request('/api/bbg-benchmark',body); self.assertEqual(status,200,saved)
        after=self.stored(); self.assertEqual(before['approved_cps'],after['approved_cps'])
        self.assertEqual(len(after['session']['benchmarks']),16)
        self.assertTrue(all(q['source']=='SCREEN_AUTOMATION' for q in after['session']['benchmarks']))
        self.assertTrue(all(q['upper_avg_vol']=='32.5' and q['lower_avg_vol']=='33.1' for q in after['session']['benchmarks']))
        with self.manager.repository._connection() as db:
            rows=db.execute('SELECT net_premium FROM revision_exact_benchmarks WHERE revision_id=?',(after['active_revision_id'],)).fetchall()
            self.assertEqual([r[0] for r in rows],['2.1']*16)
            self.assertFalse(db.execute('PRAGMA foreign_key_check').fetchall())
            self.assertEqual(db.execute('PRAGMA integrity_check').fetchone()[0],'ok')
        self.assertEqual(self.request('/api/bbg-benchmark',body)[0],409)  # stale double save
        # Phase 6: Excel export is active
        conn = http.client.HTTPConnection('127.0.0.1', self.server.server_port, timeout=10)
        conn.request('POST', '/api/export-excel', json.dumps(self.context()), {'Content-Type': 'application/json'})
        res = conn.getresponse()
        self.assertEqual(res.status, 200)
        self.assertIn('spreadsheetml', res.getheader('Content-Type'))
        raw = res.read()
        self.assertTrue(len(raw) > 1000)
        conn.close()

    def test_local_cursor_start_capture_preview_for_all_exact_structures(self):
        from test_local_capture_http import FakeRunner
        runner = FakeRunner()
        def capture(action, body):
            return self.request('/api/bbg-capture/' + action, json.dumps(body),
                {'Content-Type': 'application/json', 'X-RFQ-Capture': '1'})
        before = self.stored()
        with patch.object(web_app, 'get_local_capture_runner', return_value=runner):
            status, started = capture('start', dict(self.context(), desktop_confirmed=True))
            self.assertEqual(status, 202, started)
            self.assertEqual(len(runner.job['structures']), 16)
            self.assertFalse(runner.job['save_deal'])
            runner.result = captured_result(runner.job, self.temp.name)
            self.assertEqual(runner.result['status'], 'completed')
            status, preview = capture('preview', dict(self.context(), run_id='r1'))
            self.assertEqual(status, 200, preview)
            self.assertTrue(preview['complete'])
            self.assertEqual(preview['structure_schema_version'], 2)
            self.assertEqual(len(preview['benchmarks']), 16)
            self.assertEqual(before, self.stored())
            runner.result['status'] = 'partial'
            self.assertEqual(capture('preview', dict(self.context(), run_id='r1'))[0], 422)
            self.assertEqual(before, self.stored())

    def test_manual_partial_merge_no_inferred_legs_and_invalid_atomic(self):
        rows=[]
        for s in self.session['requested_structures'][:2]:
            q=dict(structure_id=s['structure_id'],net_premium='2.1',valuation_at='24/09/2030 16:30:00')
            body=dict(self.context(),terms_confirmed=True,review_note='Manually checked OVML source',benchmarks=[q])
            status,data=self.request('/api/bbg-benchmark',body); self.assertEqual(status,200,data); rows.append(q)
        stored=self.stored(); self.assertEqual(len(stored['session']['benchmarks']),2)
        self.assertTrue(all(q['buy_leg_premium'] is None and q['source']=='MANUAL' for q in stored['session']['benchmarks']))
        for change in ({'valuation_at':'2030-09-25T16:30:00+08:00'},
                       {'net_premium':None},{'buy_leg_premium':'1.5','sell_leg_premium':'6.5'}):
            body=dict(self.context(),terms_confirmed=True,review_note='Review',benchmarks=[dict(rows[0],**change)])
            self.assertEqual(self.request('/api/bbg-benchmark',body)[0],422)
            self.assertEqual(stored,self.stored())
        # Net differs from buy - sell legs: preserved originally without failing save
        body=dict(self.context(), terms_confirmed=True, review_note='Net mismatch preserved',
                  benchmarks=[dict(rows[0], net_premium='6', buy_leg_premium='6.5', sell_leg_premium='1.5')])
        status, data = self.request('/api/bbg-benchmark', body)
        self.assertEqual(status, 200, data)
        saved_q = [b for b in self.stored()['session']['benchmarks'] if b['structure_id'] == rows[0]['structure_id']][0]
        self.assertEqual(saved_q['net_premium'], '6')
        self.assertEqual(saved_q['buy_leg_premium'], '6.5')
        self.assertEqual(saved_q['sell_leg_premium'], '1.5')
        self.assertEqual(saved_q['arithmetic_status'], 'mismatch')
        body=dict(self.context(), benchmarks=[dict(rows[0], valuation_at='16:30:00')])
        status, data = self.request('/api/bbg-benchmark', body)
        self.assertEqual(status, 200, data)
        self.assertEqual(self.stored()['session']['benchmarks'][0]['valuation_at'], '2030-09-24T16:30:00+08:00')

    def test_save_without_checkbox_or_note_includes_all_supplied_structures(self):
        rows=[dict(structure_id=s['structure_id'],net_premium='2.1',valuation_at='24/09/2030 16:30:00')
              for s in self.session['requested_structures']]
        status,data=self.request('/api/bbg-benchmark',dict(self.context(),benchmarks=rows))
        self.assertEqual(status,200,data)
        self.assertEqual(data['benchmark_count'],len(rows))
        saved=self.stored()['session']['benchmarks']
        self.assertTrue(all(q['review_note']=='' and q['terms_confirmed'] for q in saved))

    def test_stale_and_partial_preview_do_not_change_db(self):
        job=self.job([self.session['requested_structures'][0]['structure_id']]); result=captured_result(job,self.temp.name)
        before=self.stored(); bad=deepcopy(result); bad['status']='partial'
        self.assertEqual(self.upload(bad)[0],422); self.assertEqual(before,self.stored())
        changed=deepcopy(before['session']); changed['rfq_t']='15:00:00'
        self.manager.save_session(changed,before['approved_cps'])
        self.assertEqual(self.upload(result)[0],409)

    def test_viewer_desktop_confirmation_and_unknown_preview_fail_closed(self):
        with patch('web_app.is_viewer_mode',return_value=True):
            for path in ('/api/bbg-screen-job','/api/bbg-benchmark','/api/bbg-capture/start'):
                self.assertEqual(self.request(path,self.context())[0],403)
        self.assertEqual(self.request('/api/bbg-capture/start',self.context())[0],403)
        body=dict(self.context(),preview_id='missing',terms_confirmed=True,review_note='Checked',benchmarks=[])
        self.assertEqual(self.request('/api/bbg-benchmark',body)[0],409)
        self.assertEqual(self.request('/api/bbg-screen-job',dict(self.context(),structure_ids=['unknown']))[0],422)

    def test_delete_benchmark_removes_from_database_and_unblocks_composer(self):
        # 1. Setup s0 as an empty structure without counterparty quotes (like 1H 87/80 in user report)
        s0 = self.session['requested_structures'][0]
        s1 = self.session['requested_structures'][1]
        stored_init = self.stored()
        for resp in stored_init['approved_cps'].values():
            resp['quotes'] = [q for q in resp.get('quotes', []) if q['structure_id'] != s0['structure_id']]
        self.manager.save_session(stored_init['session'], stored_init['approved_cps'], event_type='empty_s0_setup')
        web_app.approved_cps = self.stored()['approved_cps']

        # Save benchmarks for s0 and s1
        rows = [
            dict(structure_id=s0['structure_id'], net_premium='2.1', valuation_at='24/09/2030 16:30:00'),
            dict(structure_id=s1['structure_id'], net_premium='3.4', valuation_at='24/09/2030 16:30:00')
        ]
        status, data = self.request('/api/bbg-benchmark', dict(self.context(), benchmarks=rows))
        self.assertEqual(status, 200, data)
        self.assertEqual(data['benchmark_count'], 2)
        stored = self.stored()
        self.assertEqual(len(stored['session']['benchmarks']), 2)

        # 2. In composer, unchecking s0 is blocked because it has a recorded benchmark!
        new_structures = [s for s in self.session['requested_structures'] if s['structure_id'] != s0['structure_id']]
        config_body = {
            'structure_schema_version': 2,
            'date': self.session['date'],
            'delivery_periods': self.session['delivery_periods'],
            'requested_structures': new_structures,
        }
        preview = preview_configuration(config_body, self.session['session_id'], self.session['exercise_sequence'], previous=stored)
        self.assertFalse(preview['impact']['can_save'])
        self.assertIn(s0['structure_id'], preview['impact']['blocked_structure_ids'])

        # 3. Delete benchmark for s0
        del_body = dict(self.context(), action='delete', delete_structure_id=s0['structure_id'])
        del_status, del_data = self.request('/api/bbg-benchmark', del_body)
        self.assertEqual(del_status, 200, del_data)
        self.assertEqual(del_data['status'], 'deleted')
        self.assertEqual(del_data['deleted_structure_id'], s0['structure_id'])
        self.assertEqual(del_data['benchmark_count'], 1)
        self.assertEqual(len(del_data['benchmarks']), 1)
        self.assertEqual(del_data['benchmarks'][0]['structure_id'], s1['structure_id'])

        # 4. Verify SQLite database persistence: s0 is gone, only s1 remains
        stored_after_del = self.stored()
        self.assertEqual(len(stored_after_del['session']['benchmarks']), 1)
        self.assertEqual(stored_after_del['session']['benchmarks'][0]['structure_id'], s1['structure_id'])

        # 5. Now in composer, unchecking s0 is UNBLOCKED!
        preview_unblocked = preview_configuration(config_body, self.session['session_id'], self.session['exercise_sequence'], previous=stored_after_del)
        self.assertTrue(preview_unblocked['impact']['can_save'])
        self.assertEqual(preview_unblocked['impact']['blocked_structure_ids'], [])
        self.assertIn(s0['structure_id'], preview_unblocked['impact']['removed'])

        # But unchecking s1 is STILL blocked because s1 benchmark remains recorded
        config_remove_s1 = {
            'structure_schema_version': 2,
            'date': self.session['date'],
            'delivery_periods': self.session['delivery_periods'],
            'requested_structures': [s for s in self.session['requested_structures'] if s['structure_id'] != s1['structure_id']],
        }
        preview_s1 = preview_configuration(config_remove_s1, self.session['session_id'], self.session['exercise_sequence'], previous=stored_after_del)
        self.assertFalse(preview_s1['impact']['can_save'])
        self.assertIn(s1['structure_id'], preview_s1['impact']['blocked_structure_ids'])

        # 6. Delete without structure_id fails with 400
        bad_del = dict(self.context(), action='delete')
        self.assertEqual(self.request('/api/bbg-benchmark', bad_del)[0], 400)

