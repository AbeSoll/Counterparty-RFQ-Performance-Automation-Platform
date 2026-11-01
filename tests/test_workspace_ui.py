"""Presentation-only contracts: theme bootstrap and cross-route navigation."""
from pathlib import Path
import ast
import re
import subprocess
import unittest

WEB = Path(__file__).resolve().parents[1] / 'web'


class WorkspaceUI(unittest.TestCase):
    def test_frontend_and_backend_deployment_versions_match(self):
        # A stale frontend label blocks normal use even after a valid restart.
        source = (WEB / 'app.js').read_text(encoding='utf-8')
        frontend = re.search(r"^const FRONTEND_VERSION = '([^']+)';", source, re.MULTILINE)
        self.assertIsNotNone(frontend)
        tree = ast.parse((WEB.parent / 'web_app.py').read_text(encoding='utf-8'))
        backend = next(ast.literal_eval(node.value) for node in tree.body
                       if isinstance(node, ast.Assign) and any(
                           isinstance(target, ast.Name) and target.id == 'DEPLOYMENT_VERSION'
                           for target in node.targets))
        self.assertEqual(frontend.group(1), backend, 'Frontend label must match the running backend build.')

    def test_theme_is_resolved_before_styles_on_every_route(self):
        for name in ('index.html', 'manual_import.html', 'import.html'):
            html = (WEB / name).read_text(encoding='utf-8')
            self.assertLess(html.index('src="theme.js'), html.index('rel="stylesheet"'))
            self.assertNotIn('fonts.googleapis.com', html)

    def test_theme_fallback_toggle_and_storage_failure(self):
        script = r'''
const fs=require('fs'),vm=require('vm'),assert=require('assert/strict');
const source=fs.readFileSync(process.argv[1],'utf8');
for(const stored of [null,'invalid','light','dark','blocked']) {
  let value=stored; const listeners={}, docListeners={};
  const button={setAttribute(){},addEventListener(type,fn){this[type]=fn;}};
  const classes = new Set();
  const document={documentElement:{dataset:{},style:{},classList:{add:c=>classes.add(c),remove:c=>classes.delete(c)}},
    querySelectorAll(){return [button];},addEventListener(t,f){docListeners[t]=f;}};
  const window={localStorage:{getItem(){if(stored==='blocked')throw Error('blocked');return value;},
    setItem(k,v){if(stored==='blocked')throw Error('blocked');value=v;}},
    addEventListener(t,f){listeners[t]=f;},dispatchEvent(){},requestAnimationFrame:f=>f()};
  vm.runInNewContext(source,{window,document,CustomEvent:class{}});
  const expected=stored==='dark'?'dark':'light';
  assert.equal(document.documentElement.dataset.theme,expected);
  assert.equal(document.documentElement.style.colorScheme,expected);
  docListeners.DOMContentLoaded(); button.click();
  assert.equal(window.RFQTheme.current(),expected==='dark'?'light':'dark');
  window.RFQTheme.set('invalid');
  assert.notEqual(window.RFQTheme.current(),'invalid');
  listeners.storage({key:'rfq_theme',newValue:'dark'});
  assert.equal(document.documentElement.dataset.theme,'dark');
}
'''
        result = subprocess.run(['node', '-e', script, str(WEB / 'theme.js')], capture_output=True, text=True, timeout=20)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_cp_drawer_is_collapsed_by_default_and_import_is_navigation(self):
        html = (WEB / 'index.html').read_text(encoding='utf-8')
        start = html.index('id="parserTab"')
        parser = html[start:html.index('id="bbgTab"', start)]
        self.assertGreater(parser.index('id="historyPanel"'), parser.index('class="main-grid"'))
        self.assertIn('id="historyPanel" aria-labelledby="counterpartyBrowserTitle" hidden', parser)
        self.assertIn('id="toggleCounterpartyPanel" aria-expanded="false" aria-controls="historyPanel"', parser)
        self.assertIn('<a class="nav-tab" id="manualImportEntry"', html)
        self.assertIn('href="/manual-import"', html)
        self.assertNotIn('fonts.googleapis.com', (WEB / 'styles.css').read_text(encoding='utf-8'))

    def test_financial_font_stack_is_preserved_separately_from_ui_type(self):
        css = (WEB / 'styles.css').read_text(encoding='utf-8')
        self.assertIn('--font-mono: "Museo Sans 300", "MuseoSans-300", "Segoe UI Variable", "Segoe UI", sans-serif;', css)
        self.assertIn('font-family: var(--font-mono);', css)

    def test_value_weights_are_not_heavy_and_parser_rows_cannot_flex_to_zero(self):
        css = (WEB / 'styles.css').read_text(encoding='utf-8')
        self.assertIn('--font-body: "Segoe UI Variable Text", "Segoe UI Variable", Aptos, "Segoe UI", sans-serif;', css)
        self.assertNotIn('background: rgba(255, 255, 255, 0.72);', css)
        html = (WEB / 'index.html').read_text(encoding='utf-8')
        monthly_values = html[html.index('id="monthlyStatsRow"'):html.index('id="monthlyScoringContainer"')]
        self.assertNotIn('font-size:22px', monthly_values)
        self.assertNotIn('font-weight:', monthly_values)
        for name in ('styles.css', 'workspace.css', 'app.js', 'flexible_quotes.js', 'treasury_dashboard.js',
                     'flexible_benchmarks.js', 'flexible_comparison.js'):
            self.assertNotRegex((WEB / name).read_text(encoding='utf-8'), r'font-weight:\s*(?:[6-9]\d{2}|bold\b|bolder\b)')
        start = css.index('body.rfq-app #parserTab .parser-table-scroll {')
        rule = css[start:css.index('}', start)]
        self.assertIn('flex: 0 0 auto;', rule)
        self.assertIn('height: auto;', rule)

    def test_cp_directory_starts_list_first_with_explicit_detail_controls(self):
        script = (WEB / 'counterparties.js').read_text(encoding='utf-8')
        self.assertIn('class="cp-panel--detail" aria-labelledby="cpDetailTitle" hidden', script)
        self.assertIn('data-clear-search', script)
        self.assertIn('novalidate', script)
        self.assertIn('aria-pressed', script)
        self.assertIn('discardChanges()', script)


    def test_shared_error_messages_keep_validation_and_hide_internal_details(self):
        script = r'''
const vm=require('vm'),fs=require('fs'),assert=require('assert/strict');
const window={};
vm.runInNewContext(fs.readFileSync(process.argv[1],'utf8'),{window});
const format=window.RFQUI.errorMessage;
assert.equal(format('Enter a valid quote time.'),'Enter a valid quote time.');
assert.equal(format({message:'Choose a worksheet.'}),'Choose a worksheet.');
assert.match(format({code:'internal_error',message:'SYNTHETIC_PRIVATE'}),/Check saved changes/);
assert(!format({code:'internal_error',message:'SYNTHETIC_PRIVATE'}).includes('SYNTHETIC_PRIVATE'));
assert.match(format('Failed to fetch'),/Connection lost/);
assert.match(format('Cannot read properties of null'),/Contact support/);
assert.match(format('Bloomberg SessionStarted timed out'),/Sign in to Terminal/);
assert.equal(format('Failed to save: Enter HH:MM:SS.'),'Enter HH:MM:SS.');
'''
        result = subprocess.run(['node', '-e', script, str(WEB / 'ui.js')], capture_output=True, text=True, timeout=20)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

if __name__ == '__main__':
    unittest.main()
