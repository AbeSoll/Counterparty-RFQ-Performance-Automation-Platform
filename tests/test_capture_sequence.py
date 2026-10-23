"""Synthetic cursor sequencing; never operates a Bloomberg desktop."""
from copy import deepcopy
import json
from pathlib import Path
import sys
import tempfile
import unittest

if str(Path(__file__).parent) not in sys.path:
    sys.path.insert(0, str(Path(__file__).parent))

import bbg_ovml_bot as bot
from flexible_rfq_helpers import flexible_example
from test_bbg_ovml_bot import FakeController, coordinates, job_payload
from test_flexible_rfq_benchmarks import job_for
from rfq_platform.application.flexible_benchmarks import validate_exact_result
from rfq_platform.application.screen_automation import ScreenAutomationValidationError


class CaptureSequenceTests(unittest.TestCase):
    def exact_job(self):
        session, _ = flexible_example()
        return job_for(session, [s['structure_id'] for s in session['requested_structures'][:2]])

    def controller(self, job, **kwargs):
        return FakeController(values={(7, 7): '2.1', (8, 8): '88.123',
            (9, 9): job['context']['rfq_date'] + 'T16:30:00+08:00'}, **kwargs)

    def run_capture(self, job, controller):
        progress = []
        with tempfile.TemporaryDirectory() as root:
            result = bot.execute_job(job, job_path=Path(root)/'job.json', coords=coordinates(),
                controller=controller, output_root=Path(root), progress=progress.append)
            self.assertEqual(json.loads(Path(result['result_path']).read_text(encoding='utf-8')), result)
        self.assertTrue(controller.hotkey_removed)
        return result, progress

    def test_display_formatted_schedule_still_copies_all_results_before_next_structure(self):
        job = self.exact_job()
        c = self.controller(job)
        original = c.copy_field
        def formatted(coord, **kwargs):
            raw = original(coord, **kwargs)
            if tuple(coord) == (1, 1):
                return f'{raw[:2]}/{raw[2:4]}/20{raw[4:]}'
            if tuple(coord) == (5, 5):
                return raw + '.0'
            return raw
        c.copy_field = formatted
        result, _ = self.run_capture(job, c)
        self.assertEqual(result['status'], 'completed')
        validate_exact_result(job, result)
        second_start = [i for i, a in enumerate(c.actions) if a[:2] == ('type', (1, 1))][1]
        first_copies = [a[1] for a in c.actions[:second_start] if a[0] == 'copy']
        self.assertEqual(first_copies, [(1,1), (5,5), (3,3), (4,4), (14,14), (15,15), (7,7), (8,8), (9,9)])

    def test_failed_copy_stops_in_place_and_reports_field_not_next_structure(self):
        for mode in ('exact', 'atm'):
            with self.subTest(mode=mode):
                job = self.exact_job() if mode == 'exact' else job_payload()
                if mode == 'atm':
                    job['tenor_band_pairs'].append({'tenor': 'Feb27', 'band': '-10'})
                    job['structures'].append(dict(key='Feb27|-10', tenor='Feb27', band='-10', width=10.0))
                    job['tenors'].append('Feb27')
                c = self.controller(job, failures={(1,1)} if mode == 'exact' else {(8,8)})
                result, progress = self.run_capture(job, c)
                self.assertEqual(result['status'], 'partial')
                self.assertEqual(len(result['rows']), 1)
                self.assertEqual(len([a for a in c.actions if a[:2] == ('type',(1,1))]), 1)
                self.assertTrue(result['errors'])
                self.assertIn('strip_date_start' if mode == 'exact' else 'swap_price_value', result['errors'][0])
                self.assertEqual(progress[-1]['completed'], 0)
                self.assertIn('not started', progress[-1]['message'])

    def test_delayed_clipboard_and_numeric_result_retry_same_structure(self):
        job = self.exact_job()
        c = self.controller(job)
        original = c.copy_field
        attempts = {}
        def delayed(coord, **kwargs):
            key = tuple(coord)
            attempts[key] = attempts.get(key, 0) + 1
            if key == (1,1) and attempts[key] == 1:
                raise bot.CaptureError('Clipboard did not receive a fresh value from Bloomberg')
            if key == (7,7) and attempts[key] < 3:
                c.actions.append(('copy', key))
                return 'N/A'
            return original(coord, **kwargs)
        c.copy_field = delayed
        result, progress = self.run_capture(job, c)
        self.assertEqual(result['status'], 'completed')
        validate_exact_result(job, result)
        self.assertEqual(result['rows'][0]['raw_values']['avg_price_premium'], '2.1')
        self.assertTrue(any('Retrying' in p.get('message', '') for p in progress))

    def test_permanent_non_numeric_result_is_bounded_and_never_importable(self):
        job = self.exact_job()
        c = self.controller(job)
        c.values[(7,7)] = 'Calculating...'
        result, _ = self.run_capture(job, c)
        self.assertEqual(len(result['rows']), 1)
        self.assertEqual(len([a for a in c.actions if a == ('copy',(7,7))]), 3)
        self.assertIsNone(result['rows'][0]['premium'])
        with self.assertRaises(ScreenAutomationValidationError):
            validate_exact_result(job, result)

    def test_wrong_delivery_date_or_count_is_not_normalized_into_a_match(self):
        job = self.exact_job()
        for coord, wrong in [((1,1), '02/01/31'), ((1,1), '01/02/31'),
                             ((1,1), '01/01/30'), ((5,5), '3.1')]:
            with self.subTest(wrong=wrong):
                c = self.controller(job)
                original = c.copy_field
                c.copy_field = lambda key, **kw: wrong if tuple(key) == coord else original(key, **kw)
                result, _ = self.run_capture(job, c)
                self.assertEqual(result['status'], 'partial')
                self.assertEqual(len(result['rows']), 1)

    def test_escape_during_retry_stops_without_advancing(self):
        job = self.exact_job()
        c = self.controller(job, failures={(1,1)})
        def stop_wait(seconds):
            c.waited.append(seconds)
            if seconds == 1.0:
                raise KeyboardInterrupt()
        c.wait = stop_wait
        result, _ = self.run_capture(job, c)
        self.assertEqual(result['status'], 'stopped')
        self.assertEqual(len(result['rows']), 1)

    def test_atm_delayed_results_retry_and_failsafe_never_advances(self):
        job = job_payload()
        for stop in (False, True):
            with self.subTest(stop=stop):
                c = self.controller(job)
                original = c.copy_field
                calls = []
                class FailSafeException(Exception):
                    pass
                def copy(coord, **kwargs):
                    if tuple(coord) == (7,7):
                        calls.append(coord)
                        if stop:
                            raise FailSafeException('Synthetic mouse failsafe')
                        if len(calls) < 3:
                            return 'N/A'
                    return original(coord, **kwargs)
                c.copy_field = copy
                result, _ = self.run_capture(job, c)
                self.assertEqual(result['status'], 'stopped' if stop else 'completed')
                self.assertEqual(len(calls), 1 if stop else 3)

    def test_second_structure_failure_preserves_first_and_success_count(self):
        job = self.exact_job()
        c = self.controller(job)
        original = c.copy_field
        attempts = []
        def copy(coord, **kwargs):
            if tuple(coord) == (7,7):
                attempts.append(coord)
                if len(attempts) > 1:
                    raise bot.CaptureError('Synthetic unavailable result')
            return original(coord, **kwargs)
        c.copy_field = copy
        result, progress = self.run_capture(job, c)
        self.assertEqual([row['status'] for row in result['rows']], ['ok', 'partial'])
        self.assertEqual(progress[-1]['completed'], 1)
        self.assertEqual(result['status'], 'partial')
        self.assertIn('avg_price_premium', result['errors'][0])
        self.assertEqual(result['rows'][0]['premium'], '2.1')

    def test_equivalent_schedule_evidence_is_rechecked_on_result_import(self):
        job = self.exact_job()
        result, _ = self.run_capture(job, self.controller(job))
        altered = deepcopy(result)
        for row in altered['rows']:
            raw = row['raw_values']['strip_date_start']
            row['raw_values']['strip_date_start'] = f'20{raw[4:]}-{raw[:2]}-{raw[2:4]}'
            row['raw_values']['strip_period_count'] += '.00'
        validate_exact_result(job, altered)
        altered['rows'][0]['raw_values']['strip_period_count'] = '12'
        with self.assertRaises(ScreenAutomationValidationError):
            validate_exact_result(job, altered)

    def test_schedule_formats_preserve_month_day_and_century(self):
        from rfq_platform.application.flexible_benchmarks import validate_strip_readback
        for year in ('27', '69', '99'):
            for text in (f'0201{year}', f'02/01/{year}', f'2/1/20{year}', f'20{year}-02-01'):
                with self.subTest(text=text):
                    validate_strip_readback(dict(strip_date_start=text, strip_period_count='3.00'),
                                            dict(date_start=f'0201{year}', strip_period_count=3))
        for text in ('01/02/2027', '02/30/27', '2001-02-27', '02/01/1927', 'Feb 1 27', ''):
            with self.subTest(text=text), self.assertRaises(ValueError):
                validate_strip_readback(dict(strip_date_start=text, strip_period_count='3'),
                                        dict(date_start='020127', strip_period_count=3))
        with self.assertRaises(ValueError):
            validate_strip_readback(dict(strip_date_start='020127', strip_period_count=3),
                                    dict(date_start='020127', strip_period_count=3))
