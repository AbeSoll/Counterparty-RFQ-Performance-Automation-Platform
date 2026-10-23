import copy
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

from rfq_platform.infrastructure.local_capture import LocalCaptureRunner, CaptureBusy


class Bot:
    def __init__(self, status='completed', hold=None):
        self.status = status
        self.hold = hold
        self.calls = 0
    class DesktopController:
        def wait(self, seconds): pass
    def execute_job(self, job, **kwargs):
        self.calls += 1
        kwargs['progress']({'completed': 1, 'total': 1, 'structure': 'Jan27|-5'})
        if self.hold: self.hold.wait(2)
        kwargs['controller'].wait(0)
        return {'status': self.status, 'result_path': 'result.json', 'errors': [], **job}


class LocalCaptureTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.job = {'context': {'session_id': 's1'}, 'save_deal': False, 'structures': [{'key': 'Jan27|-5'}]}
    def tearDown(self): self.temp.cleanup()
    def runner(self, bot=None, countdown=0):
        runner = LocalCaptureRunner(Path(self.temp.name), bot=bot or Bot(), countdown=countdown)
        runner.readiness = lambda: {'ready': True}
        return runner
    def test_completed_job_and_copy_isolation(self):
        runner = self.runner()
        state = runner.start(self.job)
        runner.worker.join(3)
        self.assertEqual(runner.snapshot()['state'], 'completed')
        result = runner.completed_result(state['run_id'])
        result['context']['session_id'] = 'mutated'
        self.assertEqual(runner.completed_result(state['run_id'])['context']['session_id'], 's1')
        self.assertEqual(self.job['context']['session_id'], 's1')
    def test_busy_and_cancel_countdown(self):
        runner = self.runner(countdown=5)
        state = runner.start(self.job)
        with self.assertRaises(CaptureBusy): runner.start(self.job)
        runner.stop(state['run_id'])
        runner.worker.join(3)
        self.assertEqual(runner.snapshot()['state'], 'stopped')
        self.assertEqual(runner.bot.calls, 0)
        with self.assertRaises(ValueError): runner.completed_result(state['run_id'])
    def test_partial_result_not_importable(self):
        runner = self.runner(Bot('partial'))
        state = runner.start(self.job)
        runner.worker.join(3)
        with self.assertRaises(ValueError): runner.completed_result(state['run_id'])

    def test_failure_detail_is_visible_in_status_and_cannot_be_reviewed(self):
        class FailedReadBot(Bot):
            def execute_job(self, job, **kwargs):
                kwargs['progress'](dict(completed=0, total=2, stage='reading_strip_date_start',
                                       message='Retrying strip_date_start (2/3).'))
                return dict(status='partial', result_path='result.json',
                            errors=['strip_date_start: read failed after 3 attempts. Remaining structures were not started.'])
        runner = self.runner(FailedReadBot())
        state = runner.start(self.job)
        runner.worker.join(3)
        status = runner.snapshot()
        self.assertEqual(status['state'], 'partial')
        self.assertEqual(status['completed'], 0)
        self.assertIn('strip_date_start', status['message'])
        self.assertIn('not started', status['message'])
        self.assertIn('unchanged', status['message'])
        with self.assertRaises(ValueError): runner.completed_result(state['run_id'])
    def test_stop_active_controller(self):
        event = threading.Event()
        runner = self.runner(Bot(hold=event))
        state = runner.start(self.job)
        runner.stop(state['run_id'])
        event.set(); runner.worker.join(3)
        self.assertEqual(runner.snapshot()['state'], 'stopped')
    def test_missing_configuration_and_save_deal_rejected(self):
        runner = self.runner()
        with self.assertRaises(ValueError): runner.start({**self.job, 'save_deal': True})
        runner.readiness = lambda: {'ready': False, 'message': 'Calibration missing'}
        with self.assertRaisesRegex(RuntimeError, 'Calibration missing'): runner.start(self.job)
