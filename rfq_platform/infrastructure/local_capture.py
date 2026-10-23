"""Attended desktop adapter. Never executes browser-supplied commands."""
from copy import deepcopy
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import threading
import uuid


class CaptureBusy(RuntimeError):
    pass


class LocalCaptureRunner:
    def __init__(self, root, *, bot=None, countdown=5):
        self.root = Path(root)
        self.bot = bot
        self.countdown = countdown
        self.lock = threading.RLock()
        self.stop_event = threading.Event()
        self.worker = None
        self.state = {'state': 'idle'}
        self.result = None

    def _bot(self):
        if self.bot is None:
            import bbg_ovml_bot
            self.bot = bbg_ovml_bot
        return self.bot

    def readiness(self):
        try:
            if os.name != 'nt':
                raise RuntimeError('Run capture on the Windows laptop with Bloomberg installed.')
            bot = self._bot()
            bot.require_gui()
            coords = bot.load_coordinates()
            bot.validate_required_coordinates(coords, save_deal=False)
            return {'ready': True, 'message': 'Calibration found. Confirm Bloomberg is logged in, unlocked and ready before starting.'}
        except Exception as exc:
            return {'ready': False, 'message': str(exc)}

    def snapshot(self):
        with self.lock:
            return deepcopy(self.state)

    def _update(self, **values):
        with self.lock:
            self.state.update(values)

    def start(self, job):
        with self.lock:
            if self.worker and self.worker.is_alive():
                raise CaptureBusy('A capture is already active. Stop it or wait for completion.')
            readiness = self.readiness()
            if not readiness['ready']:
                raise RuntimeError(readiness['message'])
            # Server-created jobs only; creating Bloomberg deals is not supported here.
            if job.get('save_deal'):
                raise ValueError('This capture only reads valuations; saving Bloomberg deals is disabled.')
            self.stop_event = threading.Event()
            self.result = None
            self.state = {'state': 'countdown', 'run_id': uuid.uuid4().hex,
                          'context': deepcopy(job['context']), 'completed': 0,
                          'total': len(job['structures']), 'message': 'Switch to Bloomberg. Do not use the mouse during capture.',
                          'started_at': datetime.now(timezone.utc).isoformat()}
            self.worker = threading.Thread(target=self._run, args=(deepcopy(job),), daemon=True)
            self.worker.start()
            return self.snapshot()

    def stop(self, run_id):
        with self.lock:
            if run_id != self.state.get('run_id'):
                raise ValueError('This capture is no longer the active job.')
            if self.worker and self.worker.is_alive():
                self.stop_event.set()
                self.state.update(state='stopping', message='Stopping safely; no benchmark will be saved.')
            return self.snapshot()

    def completed_result(self, run_id):
        with self.lock:
            if run_id != self.state.get('run_id') or self.state.get('state') != 'completed':
                raise ValueError('Capture is not complete. Partial/stopped results cannot enter review.')
            return deepcopy(self.result)

    def _run(self, job):
        desktop_lock = None
        try:
            # Cross-process lock prevents two web instances on the workstation
            # from driving the same desktop. The OS releases it after a crash.
            self.root.mkdir(parents=True, exist_ok=True)
            desktop_lock = (self.root / 'desktop.lock').open('a+b')
            if os.name == 'nt':
                import msvcrt
                desktop_lock.seek(0)
                if not desktop_lock.read(1):
                    desktop_lock.write(b'0'); desktop_lock.flush()
                desktop_lock.seek(0)
                msvcrt.locking(desktop_lock.fileno(), msvcrt.LK_NBLCK, 1)
            for remaining in range(self.countdown, 0, -1):
                self._update(seconds_remaining=remaining)
                if self.stop_event.wait(1):
                    raise InterruptedError('Capture cancelled before desktop control started.')
            if self.stop_event.is_set():
                raise InterruptedError('Capture stopped.')
            bot = self._bot()
            delegate = bot.DesktopController()
            event = self.stop_event

            class StoppableController:
                def __getattr__(self, name):
                    original = getattr(delegate, name)
                    if not callable(original) or name == 'remove_stop_hotkey':
                        return original
                    def checked(*args, **kwargs):
                        if event.is_set():
                            raise KeyboardInterrupt('Capture stopped from the dashboard.')
                        return original(*args, **kwargs)
                    return checked

            run_dir = self.root / self.state['run_id']
            run_dir.mkdir()
            job_path = run_dir / 'job.json'
            job_path.write_text(json.dumps(job), encoding='utf-8')
            self._update(state='running', message='Capturing valuations. Esc stops desktop control.')
            result = bot.execute_job(job, job_path=job_path, controller=StoppableController(),
                                     output_root=self.root / 'results', progress=lambda p: self._update(**p))
            with self.lock:
                self.result = result
                status = 'stopped' if event.is_set() else result['status']
                self.state.update(state=status, result_path=result.get('result_path'),
                                  message='Capture complete. Review values before saving.' if status == 'completed'
                                  else ('Capture stopped.' if status == 'stopped' else
                                        ' '.join(result.get('errors', [])) or 'Capture incomplete.')
                                  + ' Existing benchmarks are unchanged.',
                                  errors=result.get('errors', []))
        except (KeyboardInterrupt, InterruptedError):
            self._update(state='stopped', message='Capture stopped. Existing benchmarks are unchanged.')
        except Exception as exc:
            self._update(state='error', message=str(exc))
        finally:
            if desktop_lock:
                desktop_lock.close()
