"""Date display must not depend on browser locale or change financial dates."""
import io
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from test_workbook_import import known_cells, workbook_bytes
from workbook_import.models import ImportFailure
from workbook_import.service import WorkbookImportService

ROOT = Path(__file__).resolve().parents[1]


class TestImportDateDisplay(unittest.TestCase):
    @unittest.skipUnless(shutil.which('node'), 'Node.js is required for frontend date tests')
    def test_numeric_date_labels_are_consistent_across_views(self):
        script = r"""
const assert=require('assert/strict'),fs=require('fs'),vm=require('vm');
const app=fs.readFileSync('./web/app.js','utf8');
for(const source of app.matchAll(/function formatDateDDMMYYYY\(dateStr\) \{[\s\S]*?\n\}/g)) {
 const format=vm.runInNewContext(source[0]+'; formatDateDDMMYYYY');
 assert.equal(format('2026-10-01'),'01-10-2026');
 assert.equal(format('20261001-02'),'01-10-2026');
 assert.equal(format('2026-10-02T00:10:00+08:00'),'02-10-2026');
}
for(const file of ['treasury_dashboard','counterparties']) {
 const source=fs.readFileSync('./web/'+file+'.js','utf8').match(/const formatDate = (?:v|value) => \{[\s\S]*?\n  \};/)[0];
 const format=vm.runInNewContext(source+'; formatDate');
 assert.equal(format('2026-10-01'),'01-10-2026');
}
assert(fs.readFileSync('./web/treasury_dashboard.js','utf8').includes('RFQ Session Date (DD-MM-YYYY)'));
"""
        result = subprocess.run([shutil.which('node'), '-e', script], cwd=ROOT, capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)

    @unittest.skipUnless(shutil.which('node'), 'Node.js is required for frontend date tests')
    def test_explicit_day_first_and_malaysia_time_across_host_locales(self):
        script = r"""
const assert = require('assert/strict');
const dates = require('./web/date_format.js');
assert.equal(dates.date('2026-09-06'), '06-09-2026');
assert.equal(dates.date('2028-02-29'), '29-02-2028');
assert.equal(dates.sessionId('20260806-01'), '06082026-01');
assert.equal(dates.sessionId('20280229-12'), '29022028-12');
assert.equal(dates.sessionId('20260229-01'), '20260229-01'); // Invalid date: do not guess.
assert.equal(dates.sessionId('s1'), 's1');
assert.equal(dates.sessionId(null), '—');
assert.equal(dates.comparison('/session_id', '20260806-01'), '06082026-01');
assert.equal(dates.comparison('/insights/ANZ/source_session_id', '20260806-01'), '06082026-01');
const session = {session_id:'20260806-01'};
assert.equal(dates.sessionId(session.session_id), '06082026-01');
assert.equal(session.session_id, '20260806-01');
// Execute the import target renderer: visible label changes, selected API ID does not.
const fs=require('fs'),vm=require('vm'),targets=[];
const statement=fs.readFileSync('./web/import.js','utf8').split('\n').find(line=>line.includes('candidate.target_options.forEach'));
vm.runInNewContext(statement, {candidate:{target_options:[{session_id:session.session_id,date:'2026-08-06',exercise_sequence:1}]},target:{},RFQDates:dates,
 option:(target,value,label)=>targets.push({value,label})});
assert.equal(targets[0].value, '20260806-01');
assert(targets[0].label.includes('06082026-01'));assert(!targets[0].label.includes('20260806-01'));
assert.equal(dates.dateTime('2026-09-06T16:05:09Z'), '07-09-2026 00:05:09 MYT');
assert.equal(dates.dateTime('2026-09-06T10:02:03+08:00'), '06-09-2026 10:02:03 MYT');
assert.equal(dates.dateTime('2026-09-06T02:02:03.123456+00:00'), '06-09-2026 10:02:03 MYT');
assert.equal(dates.dateTime('2026-12-31T16:00:00Z'), '01-01-2027 00:00:00 MYT');
assert.equal(dates.date(null, 'Unresolved'), 'Unresolved');
assert.equal(dates.dateTime(null), 'Missing');
assert.equal(dates.dateTime('06/09/2026'), '06/09/2026'); // Never guess a slash date.
assert.equal(dates.dateTime('invalid'), 'invalid');
assert.equal(dates.comparison('/date', '2026-09-06'), '06-09-2026');
assert.equal(dates.comparison('/sent_at/value', '2026-09-06T10:02:03+08:00'), '06-09-2026 10:02:03 MYT');
assert.equal(dates.comparison('/responses/ANZ/arrival_at/value', '2026-09-06T10:02:03+08:00'), '06-09-2026 10:02:03 MYT');
assert.equal(dates.comparison('/benchmarks/Apr28|-6/valuation_at', '2026-09-06T10:02:03+08:00'), '06-09-2026 10:02:03 MYT');
assert.equal(dates.comparison('/insights/ANZ/rationale', '2026-09-06'), '2026-09-06');
assert.equal(dates.comparison('/date', null), null);
"""
        for locale, timezone in [('en_US.UTF-8', 'America/Los_Angeles'), ('fr_FR.UTF-8', 'Europe/Paris'), ('en_GB.UTF-8', 'Asia/Kuala_Lumpur')]:
            with self.subTest(locale=locale, timezone=timezone):
                result = subprocess.run([shutil.which('node'), '-e', script], cwd=ROOT,
                                        env={**os.environ, 'LANG': locale, 'TZ': timezone}, capture_output=True, text=True)
                self.assertEqual(result.returncode, 0, result.stderr)


class TestImportDateCorrections(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        root = Path(temporary.name)
        self.service = WorkbookImportService(root / 'test.db', root / 'sources')
        cells = known_cells()
        cells['C17'] = '06/09/2026'
        self.original = workbook_bytes(cells, sheet_name='RFQ_Exercise')
        source = self.service.upload(io.BytesIO(self.original), 'day-first.xlsx')
        self.source_id = source['source_id']
        self.preview = self.service.create_preview(self.source_id)

    def correct(self, value):
        return self.service.save_decisions(self.preview['preview_id'], {
            'expected_version': self.preview['version'],
            'corrections': [{'sheet_name': 'RFQ_Exercise', 'cell': '@rfq_date', 'value': value,
                             'reason': 'Confirmed day/month/year from source'}],
        })

    def test_day_first_confirmation_normalizes_to_iso_without_changing_source(self):
        self.assertIn('AMBIGUOUS_DATE', [f['code'] for f in self.preview['candidates'][0]['findings']])
        updated = self.correct('06/09/2026')
        saved = self.service.get_preview(updated['preview_id'])
        self.assertEqual(saved['candidates'][0]['snapshot']['date'], '2026-09-06')
        self.assertEqual(saved['corrections'][0]['value'], '2026-09-06')
        self.assertNotIn('AMBIGUOUS_DATE', [f['code'] for f in saved['candidates'][0]['findings']])
        self.assertEqual(self.service.store.ready_path(self.source_id).read_bytes(), self.original)
        self.assertFalse(saved['ready_for_import'])

    def test_leap_day_is_valid(self):
        self.assertEqual(self.correct('29/02/2028')['candidates'][0]['snapshot']['date'], '2028-02-29')

    def test_invalid_calendar_dates_and_month_first_only_values_are_rejected(self):
        for value in ('29/02/2026', '31/04/2026', '09/13/2026', '00/09/2026'):
            with self.subTest(value=value), self.assertRaises(ImportFailure) as failure:
                self.correct(value)
            self.assertEqual(failure.exception.code, 'INVALID_CORRECTION')
            self.assertIn('DD/MM/YYYY', failure.exception.message)

    def test_existing_iso_corrections_remain_compatible(self):
        self.assertEqual(self.correct('2026-09-06')['candidates'][0]['snapshot']['date'], '2026-09-06')
