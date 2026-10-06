"""Imported RFQ recovery without touching the operator's database or workbook."""
import ast
import io
import subprocess
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

ROOT = Path(__file__).resolve().parents[1]


class ImportRecoveryTests(unittest.TestCase):
    def test_fresh_import_can_remove_cp_and_keeps_missing_strikes_explicit(self):
        from database import SQLiteSessionRepository
        from test_workbook_import import workbook_bytes
        from workbook_import.service import WorkbookImportService
        from workbook_import.commit import commit_preview
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            service = WorkbookImportService(root / 'business.db', root / 'sources')
            repo = SQLiteSessionRepository(service.store.db_path)
            source = service.upload(io.BytesIO(workbook_bytes()), 'fresh.xlsx')
            preview = service.create_preview(source['source_id'])
            decisions = [{'candidate_id': c['candidate_id'], 'action': 'create',
                          'acknowledged_findings': c['acknowledgements_required']} for c in preview['candidates']]
            preview = service.save_decisions(preview['preview_id'], {'expected_version': preview['version'], 'decisions': decisions})
            batch = commit_preview(service, preview['preview_id'], preview['version'], 'fresh-recovery-test')
            sid = batch['items'][0]['session_id']
            saved = repo.load(sid)
            self.assertTrue(saved['approved_cps'])
            cp = next(iter(saved['approved_cps']))
            quote = saved['approved_cps'][cp]['quotes'][0]
            self.assertIsNotNone(quote['premium'])
            self.assertIsNone(quote['atm_strike'])
            self.assertIsNone(quote['lower_strike'])
            remaining = {k: v for k, v in saved['approved_cps'].items() if k != cp}
            repo.save(saved['session'], remaining)
            self.assertNotIn(cp, repo.load(sid)['approved_cps'])

    def test_failed_removal_preserves_memory_and_does_not_sync(self):
        tree = ast.parse((ROOT / 'web_app.py').read_text(encoding='utf-8'))
        method = next(n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef) and n.name == '_handle_remove_cp')
        responses = {'ANZ': {'quotes': []}, 'BNP': {'quotes': []}}
        manager = Mock()
        manager.save_session.side_effect = ValueError('stale revision')
        scope = dict(approved_cps=responses, session_manager=manager,
                     current_session=SimpleNamespace(to_dict=lambda: {}),
                     factory=SimpleNamespace(normalize_cp_name=lambda x: x.upper()))
        exec(compile(ast.Module(body=[method], type_ignores=[]), '<removal>', 'exec'), scope)
        handler = Mock()
        handler._read_body.return_value = {'cp_name': 'ANZ'}
        with self.assertRaisesRegex(ValueError, 'stale revision'):
            scope['_handle_remove_cp'](handler)
        self.assertIn('ANZ', responses)
        handler._auto_sync_master.assert_not_called()
        manager.save_session.assert_called_once_with({}, {'BNP': {'quotes': []}})
        manager.save_session.side_effect = None
        scope['_handle_remove_cp'](handler)
        self.assertNotIn('ANZ', responses)
        handler._auto_sync_master.assert_called_once()

    def test_frontend_synthetic_review_and_imported_times(self):
        script = r"""
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const dates = require('./web/date_format.js');
assert.equal(dates.time('2026-08-06T16:40:22+08:00'), '16:40:22');
assert.equal(dates.time('2026-08-06T08:40:22Z'), '16:40:22');
assert.equal(dates.time(null, ''), '');
assert.equal(dates.dateTime('2026-08-06T16:35:00+08:00'), '06-08-2026 16:35:00 MYT');
const source = fs.readFileSync('./web/app.js', 'utf8');
const quotes = [{tenor:'Jan27',band:'-5',atm_strike:74,lower_strike:69,premium:2.66,swap_ref:74,is_synthetic:true}];
const context = {state:{currentParseResult:{quotes,expected_count:1,confidence:1},session:{},modifiedFields:new Set()}, getSessionPairs:()=>[{tenor:'Jan27',band:'-5'}]};
vm.createContext(context);
vm.runInContext(source.slice(source.indexOf('function quoteIsSynthetic('),source.indexOf('function updateApprovalGate(')),context);
assert.equal(context.assessApprovalReadiness().status,'review');
assert.match(context.assessApprovalReadiness().reviewReasons.join(' '),/synthetic/);
quotes[0].is_synthetic=false;
assert.equal(context.assessApprovalReadiness().status,'ready');
quotes[0].atm_strike=null;
assert.equal(context.assessApprovalReadiness().status,'blocked');
assert.match(context.assessApprovalReadiness().blockedReasons.join(' '),/CP upper\/lower strikes/);
"""
        result = subprocess.run(['node', '-e', script], cwd=ROOT, capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_imported_benchmark_display_does_not_change_saved_instant(self):
        script = r"""
const assert = require('node:assert/strict'), vm = require('node:vm'), fs = require('node:fs');
const source = fs.readFileSync('./web/app.js','utf8');
const instant = '2026-08-06T16:35:00+08:00';
const timestamp = {value:'06/08/2026 16:35:00',dataset:{}};
const context = {BloombergReview:require('./web/bloomberg.js'),
  bbgDraft:{context:{session_id:'test'},baseline:{},rows:{'Jan27|-5':{timestamp:instant}}},
  bbgCurrentContext:()=>({session_id:'test'}),
  bbgTableBody:{querySelectorAll:()=>[{dataset:{key:'Jan27|-5'},querySelector:s=>s.includes('timestamp')?timestamp:null}]},
  bbgTableVersion:0,bbgPreview:null,$:()=>null};
vm.createContext(context);
vm.runInContext(source.slice(source.indexOf('function captureBbgDraft('),source.indexOf('function bbgRowStatus(')),context);
context.captureBbgDraft();
assert.equal(context.bbgDraft.rows['Jan27|-5'].timestamp,instant);
timestamp.dataset.userEdited='true'; timestamp.value='06/08/2026 16:36:00';
context.captureBbgDraft();
assert.equal(context.bbgDraft.rows['Jan27|-5'].timestamp,timestamp.value);
"""
        result = subprocess.run(['node', '-e', script], cwd=ROOT, capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
