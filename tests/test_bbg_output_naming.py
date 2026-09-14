import tempfile
import unittest
from pathlib import Path
from datetime import datetime, timezone
from unittest.mock import patch
import bbg_ovml_bot as bot


class OutputNamingTests(unittest.TestCase):
    def test_session_myt_and_collision(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(bot, 'datetime') as clock:
            clock.now.side_effect = lambda tz: datetime(2026, 9, 14, 2, 30, 45, tzinfo=timezone.utc).astimezone(tz)
            first = bot.create_output_directory(Path(tmp)/'job.json', 'job', session_id='20260901-02')
            second = bot.create_output_directory(Path(tmp)/'job.json', 'job', session_id='20260901-02')
            self.assertEqual(first.name, 'RFQ_2026-09-01_02_BBG_20260914T103045MYT')
            self.assertEqual(second.name, first.name + '_02')
            self.assertTrue(first.is_dir())

    def test_legacy_job_does_not_invent_rfq_date(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = bot.create_output_directory(Path(tmp)/'job.json', 'legacy-job')
            self.assertTrue(folder.name.startswith('JOB_legacy-job_BBG_'))
