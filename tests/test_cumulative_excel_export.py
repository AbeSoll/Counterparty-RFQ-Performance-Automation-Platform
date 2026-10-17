"""Synthetic-only proof of displayed-report scope, precision and revision exports."""
from copy import deepcopy
from datetime import date, timedelta
import http.client
import io
import json
from pathlib import Path
import tempfile
import threading
import unittest
from decimal import Decimal
from unittest.mock import patch
from http.server import ThreadingHTTPServer

import openpyxl

from tests.flexible_rfq_helpers import flexible_example, legacy_example
from rfq_platform.infrastructure.cumulative_excel import export_cumulative_report, project_report
from session_manager import SessionManager


def synthetic(day, *, flexible=False, sequence=1):
    session, responses = flexible_example(net_only=True) if flexible else legacy_example()
    session.update(session_id=day.replace('-', '') + f'-{sequence:02d}', date=day,
                   exercise_sequence=sequence, rfq_t=day+'T23:59:00+08:00')
    session['counterparty_snapshot'] = {cp: dict(code=cp, name='SYNTHETIC '+cp,
        classification='ISDA', active=True) for cp in ('CP_A', 'CP_B', 'CP_C')}
    template = next(iter(responses.values()))
    responses = {}
    arrival = (date.fromisoformat(day)+timedelta(days=1)).isoformat()+'T00:00:01.450000+08:00'
    for cp, premium in [('CP_A', '5.00496'), ('CP_B', '5.0049600001'), ('CP_C', '5.1')]:
        row = deepcopy(template)
        row.update(cp_name=cp, rfq_a=arrival, received_at=arrival, first_quoted_at=arrival,
                   raw_text='SYNTHETIC TEST ONLY, NOT A MARKET QUOTE')
        for quote in row['quotes']:
            quote.update(quoted_at=arrival, requested_at=session['rfq_t'])
            quote['net_premium' if flexible else 'premium'] = premium
            quote.pop('calculated_net', None)
        responses[cp] = row
    return session, responses


class CumulativeExcelExportTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.manager = SessionManager(storage_dir=self.root/'sessions', db_path=self.root/'test.db',
                                      write_json_backup=False)
        from counterparty_store import save_change
        for cp in ('CP_A', 'CP_B', 'CP_C'):
            save_change(self.manager.repository, dict(code=cp, name='SYNTHETIC '+cp,
                classification='ISDA', active=True, reason='Synthetic-only disposable test'), 'test')
        self.saved = {}
        for flexible in (False, True):
            for day in ('2026-08-31', '2026-09-01', '2026-09-15', '2026-09-30', '2026-10-01'):
                session, cps = synthetic(day, flexible=flexible, sequence=2 if flexible else 1)
                self.manager.save_session(session, cps)
                self.saved[session['session_id']] = (deepcopy(session), deepcopy(cps))

    def report(self, flexible=False, **kwargs):
        return self.manager.get_cumulative_metrics(month_str='2026-09',
            analysis_mode='flexible' if flexible else 'standard', **kwargs)

    def assert_feed(self, book, metrics):
        feed = book['RFQ_Report_Data']
        self.assertEqual(feed['B5'].value, metrics['session_count'])
        self.assertEqual(set(feed['B7'].value.split(', ')), set(metrics['selected_session_ids']))
        rows = {feed.cell(row, 1).value: row for row in range(9, feed.max_row+1) if feed.cell(row, 1).value}
        self.assertEqual(set(rows), {r['cp_name'] for r in metrics['rankings']})
        for ranking in metrics['rankings']:
            row = rows[ranking['cp_name']]
            for col, key in ((3, 'raw_avg_delta_bbg'), (4, 'raw_avg_delta_best'), (6, 'total_quotes'),
                             (7, 'best_quote_count'), (15, 'rank')):
                expected = ranking[key]
                if expected == '-': expected = None
                if expected is None: self.assertIsNone(feed.cell(row, col).value)
                else: self.assertAlmostEqual(float(feed.cell(row, col).value), float(expected), places=13)
            duration = feed.cell(row, 5).value
            minutes = duration.total_seconds() / 60 if isinstance(duration, timedelta) else duration * 1440
            self.assertAlmostEqual(minutes,
                                   ranking['raw_avg_speed_minutes'], places=12)
            column = next(c for c in range(3, book['Live_Summary'].max_column+1)
                          if book['Live_Summary'].cell(13, c).value == ranking['cp_name'])
            self.assertEqual(book['Live_Summary'].cell(14, column).number_format, '0.00')

    def test_scopes_inclusive_and_mode_separated(self):
        for flexible in (False, True):
            for scope, extra, expected in (
                ('monthly', {}, ['0901', '0915', '0930']),
                ('mtd', {'date_to': '2026-09-15'}, ['0901', '0915']),
                ('ytd', {'date_to': '2026-09-01'}, ['0831', '0901']),
                ('custom', {'date_from': '2026-08-31', 'date_to': '2026-09-01'}, ['0831', '0901']),
            ):
                with self.subTest(flexible=flexible, scope=scope):
                    report = self.report(flexible, scope=scope, **extra)
                    suffix = '-02' if flexible else '-01'
                    self.assertEqual(set(report['selected_session_ids']), {'2026'+d+suffix for d in expected})
                    snapshot = self.manager.repository.load_report_snapshot(report['report_id'])
                    scoped, metrics = project_report(snapshot)
                    self.assertEqual(set(scoped), set(report['selected_session_ids']))
                    self.assertEqual(metrics['rankings'], report['rankings'])

    def test_real_workbooks_cross_month_both_modes_and_cp_filter(self):
        for flexible in (False, True):
            with self.subTest(flexible=flexible):
                metrics = self.report(flexible, scope='custom', date_from='2026-08-31',
                                      date_to='2026-09-15', excluded_cps=['CP_C'])
                before = self.manager.repository.load_report_snapshot(metrics['report_id'])
                path = export_cumulative_report(self.manager.repository, metrics['report_id'], output_dir=self.root)
                book = openpyxl.load_workbook(path)
                try:
                    self.assert_feed(book, metrics)
                    self.assertIn('Live_Summary', book.sheetnames)
                    # Excluded quotes must not leak through any day/month/evidence tab.
                    self.assertFalse(any(c.value == 'CP_C' for s in book if s.sheet_state == 'visible'
                                         for row in s for c in row))
                    self.assertTrue(all(s.protection.sheet for s in [book['Live_Summary']]))
                finally: book.close()
                self.assertEqual(self.manager.repository.load_report_snapshot(metrics['report_id']), before)

    def test_export_uses_displayed_revision_after_subsequent_edit(self):
        metrics = self.report(True, selected_session_ids=['20260901-02'])
        session, cps = deepcopy(self.saved['20260901-02'])
        cps['CP_A']['quotes'][0]['net_premium'] = '777.123456'
        self.manager.save_session(session, cps)
        snapshot = self.manager.repository.load_report_snapshot(metrics['report_id'])
        scoped, _ = project_report(snapshot)
        self.assertNotEqual(scoped[session['session_id']]['approved_cps']['CP_A']['quotes'][0]['net_premium'], '777.123456')
        output = export_cumulative_report(self.manager.repository, metrics['report_id'], output_dir=self.root)
        book = openpyxl.load_workbook(output)
        try:
            self.assert_feed(book, metrics)
            self.assertFalse(any(c.value == 777.123456 for s in book for row in s for c in row))
        finally: book.close()

    def test_partially_empty_historical_panels_and_numeric_zero_are_preserved(self):
        ids = []
        for day, cp in (('2026-09-20', 'CP_A'), ('2026-09-21', 'CP_B')):
            session, responses = synthetic(day, flexible=True)
            session['counterparty_snapshot'] = {cp: session['counterparty_snapshot'][cp]}
            responses = {cp: responses[cp]}
            for q in responses[cp]['quotes']: q['net_premium'] = 0
            self.manager.save_session(session, responses)
            ids.append(session['session_id'])
        metrics = self.report(True, selected_session_ids=ids, excluded_cps=['CP_A'])
        path = export_cumulative_report(self.manager.repository, metrics['report_id'], output_dir=self.root)
        from rfq_platform.application.flexible_excel import flexible_sheet_name
        book = openpyxl.load_workbook(path)
        try:
            self.assert_feed(book, metrics)
            first = book[flexible_sheet_name(self.manager.load_session(ids[0])['session'])]
            second = book[flexible_sheet_name(self.manager.load_session(ids[1])['session'])]
            self.assertTrue(all(first.cell(r, 12).value is None for r in range(17, first.max_row+1)))
            self.assertEqual(second['L17'].value, 'CP_B')
            self.assertEqual(second['N17'].value, 0)
        finally: book.close()

    def test_structure_projection_matches_the_same_catalogue_as_screen(self):
        all_metrics = self.report(True)
        key = all_metrics['structure_choices'][0]['key']
        metrics = self.report(True, structure_key=key, selected_session_ids=['20260901-02', '20260915-02'],
                              excluded_cps=['CP_C'])
        snapshot = self.manager.repository.load_report_snapshot(metrics['report_id'])
        before = deepcopy(snapshot)
        payloads, _ = project_report(snapshot)
        self.assertEqual(snapshot, before)
        for p in payloads.values():
            self.assertEqual(len(p['session']['requested_structures']), 1)
            ids = {s['structure_id'] for s in p['session']['requested_structures']}
            self.assertTrue(all(q['structure_id'] in ids for r in p['approved_cps'].values() for q in r['quotes']))
            self.assertNotIn('CP_C', p['approved_cps'])
        path = export_cumulative_report(self.manager.repository, metrics['report_id'], output_dir=self.root)
        book = openpyxl.load_workbook(path)
        try: self.assert_feed(book, metrics)
        finally: book.close()

    def test_invalid_or_empty_scope_never_falls_back_to_everything(self):
        for kwargs in ({'selected_session_ids': []}, {'selected_session_ids': ['20260831-01']},
                       {'selected_session_ids': ['20260901-01', '20260901-01']},
                       {'scope': 'mtd', 'date_to': '2026-10-01'},
                       {'scope': 'mtd'}, {'scope': 'mtd', 'date_to': ''},
                       {'scope': 'ytd', 'date_to': 'not-a-date'}):
            with self.subTest(kwargs=kwargs), self.assertRaises(ValueError): self.report(**kwargs)
        for report_id, error in (('', ValueError), ('not-a-report', ValueError), ('f'*32, LookupError)):
            with self.assertRaises(error): export_cumulative_report(self.manager.repository, report_id, output_dir=self.root)
        metrics = self.report(True, excluded_cps=['CP_A', 'CP_B', 'CP_C'])
        with self.assertRaises(ValueError):
            export_cumulative_report(self.manager.repository, metrics['report_id'], output_dir=self.root)

    def test_atm_inputs_keep_quote_specific_refresh_and_midnight_arrival(self):
        from workbook_values import session_inputs
        from excel_writer import DEFAULT_STRUCTURE_BLOCKS, CANONICAL_15_CPS, CP_ROW_OFFSETS
        session, responses = legacy_example()
        session.update(rfq_t='2026-08-24T23:59:00+08:00')
        response = responses['ANZ']
        response['rfq_a'] = '2026-08-25T00:00:00+08:00'
        for quote in response['quotes']:
            quote.update(requested_at='2026-08-24T23:59:30+08:00', quoted_at='2026-08-25T00:01:01.450000+08:00')
        values = session_inputs(session, responses, DEFAULT_STRUCTURE_BLOCKS, CANONICAL_15_CPS, CP_ROW_OFFSETS)
        difference = Decimal(values['R17'][1]) - Decimal(values['Q17'][1])
        self.assertAlmostEqual(float(difference*86400), 91.45, places=9)
        self.assertGreater(Decimal(values['R17'][1]), 1)

    def test_http_download_and_bad_parameters(self):
        import web_app
        metrics = self.report(True, scope='ytd', date_to='2026-09-15')
        original = web_app.session_manager
        web_app.session_manager = self.manager
        self.addCleanup(setattr, web_app, 'session_manager', original)
        server = ThreadingHTTPServer(('127.0.0.1', 0), web_app.DashboardHandler)
        thread = threading.Thread(target=server.serve_forever, kwargs={'poll_interval': 0.01}, daemon=True)
        thread.start()
        try:
            with patch('excel_writer.get_export_dir', return_value=self.root):
                for suffix, expected in (('report_id='+metrics['report_id'], 200),
                                         ('report_id='+'f'*32, 404), ('report_id=', 400),
                                         ('report_id='+metrics['report_id']+'&report_id='+metrics['report_id'], 400),
                                         ('report_id='+metrics['report_id']+'&month=2026-10', 400)):
                    client = http.client.HTTPConnection('127.0.0.1', server.server_port, timeout=60)
                    client.request('GET', '/api/export-cumulative-excel?'+suffix)
                    response = client.getresponse()
                    body = response.read()
                    self.assertEqual(response.status, expected)
                    if expected == 200:
                        self.assertIn('no-store', response.getheader('Cache-Control'))
                        book = openpyxl.load_workbook(io.BytesIO(body))
                        try: self.assert_feed(book, metrics)
                        finally: book.close()
                    client.close()
                for suffix in ('session_ids=', 'session_id=', 'session_ids=,'):
                    client = http.client.HTTPConnection('127.0.0.1', server.server_port, timeout=30)
                    client.request('GET', '/api/monthly-summary?month=2026-09&analysis_mode=flexible&'+suffix)
                    response = client.getresponse(); response.read()
                    self.assertEqual(response.status, 400)
                    client.close()
        finally:
            server.shutdown(); server.server_close(); thread.join(3)
