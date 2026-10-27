import json
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
WEB = ROOT / "web"


class TenorPresetTests(unittest.TestCase):
    def test_flexible_month_presets_replace_free_form_but_preserve_saved_schedules(self):
        html = (WEB / 'index.html').read_text(encoding='utf-8')
        for month in ('Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'):
            self.assertIn(f'data-flex-preset="{month}"', html)
        for preset in ('Q1', 'Q2', 'Q3', 'Q4', '1H', '2H', 'Cal'):
            self.assertIn(f'data-flex-preset="{preset}"', html)
        self.assertNotIn('Add a month or custom tenor', html)
        self.assertNotIn('id="newFlexPeriodMonths"', html)
        app = (WEB / 'app.js').read_text(encoding='utf-8')
        self.assertIn('data-period-quantity', app)
        self.assertIn('p.monthly_quantities_bbl = optionalMonthlyQuantities(p.delivery_months, quantityInput.value)', app)
        self.assertIn('JSON.parse(JSON.stringify(periods))', app)

    def test_optional_volume_stays_unknown_and_presets_do_not_invent_a_quantity(self):
        node = shutil.which('node')
        if not node:
            self.skipTest('Node.js required')
        app = (WEB / 'app.js').read_text(encoding='utf-8')
        functions = app[app.index('function optionalMonthlyQuantities'):app.index('function addFlexPeriod')]
        script = "const assert=require('node:assert/strict');\n" + functions + """
const RFQTenorPresets=require('./web/tenor_presets.js');
let value='';
const $=selector=>({value:selector==='#flexPresetYear'?'2027':value});
assert.equal(optionalMonthlyQuantities(['2027-01'], ''), null);
assert.equal(optionalMonthlyQuantities(['2027-01'], undefined), null);
assert.equal(resolvePresetPeriod('Q1').monthly_quantities_bbl, null);
value='250000.1234567890123456789';
assert.deepEqual(resolvePresetPeriod('Q1').monthly_quantities_bbl, [value,value,value]);
for(const invalid of ['0','-1','NaN','Infinity','1e6']) {
  assert.throws(()=>optionalMonthlyQuantities(['2027-01'], invalid));
}
"""
        result = subprocess.run([node, '-e', script], cwd=ROOT, capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_quarter_controls_are_short_and_complete(self):
        html = (WEB / "index.html").read_text(encoding="utf-8")
        controls = re.findall(
            r'<button class="btn-preset" data-preset="([^"]+)">([^<]+)</button>',
            html,
        )

        self.assertEqual(controls, [])
        self.assertIn('id="atmPresetYear"', html)
        self.assertIn('id="atmTenorPresets"', html)
        self.assertLess(html.index("tenor_presets.js"), html.index("app.js"))

        app = (WEB / "app.js").read_text(encoding="utf-8")
        handler = app[
            app.index("function applyTenorPreset") : app.index("// Band Protection Manager")
        ]
        self.assertIn("quarterTenors", handler)
        self.assertIn("preservePairsForTenors", handler)
        self.assertNotIn("state.session.bands", handler)

    def test_dynamic_tenors_and_pair_preservation(self):
        node = shutil.which("node")
        cscript = shutil.which("cscript")
        if not node and not cscript:
            self.skipTest("Node.js or Windows Script Host is required for frontend unit tests")

        assertions = """
function assertEqual(actual, expected, label) {
  if (JSON.stringify(actual) !== JSON.stringify(expected)) {
    throw new Error(label + ': expected ' + JSON.stringify(expected) + ', got ' + JSON.stringify(actual));
  }
}
var q1 = RFQTenorPresets.quarterTenors('q1', '2026-09-02');
var pairs = [
  { tenor: 'Jan27', band: '-5' },
  { tenor: 'Jan27', band: '-10' },
  { tenor: 'Feb27', band: '-6' },
  { tenor: 'Apr27', band: '-8' }
];
assertEqual(q1, ['Jan27', 'Feb27', 'Mar27', 'Q127'], 'Q1 from Sep 2026');
assertEqual(RFQTenorPresets.quarterTenors('q2', '2027-10-15'), ['Apr28', 'May28', 'Jun28', 'Q228'], 'Q2 from Q4 2027');
assertEqual(RFQTenorPresets.quarterTenors('q3', '2031-01-01'), ['Jul32', 'Aug32', 'Sep32', 'Q332'], 'future Q3');
assertEqual(RFQTenorPresets.quarterTenors('q4', '2031-12-31'), ['Oct32', 'Nov32', 'Dec32', 'Q432'], 'future Q4');
assertEqual(RFQTenorPresets.preservePairsForTenors(pairs, q1), [pairs[0], pairs[1], pairs[2]], 'preserve existing pairs only');
['Jan','Feb','Mar','Apr','May','Jun','Jul','Aug','Sep','Oct','Nov','Dec'].forEach(function(month, index) {
  assertEqual(RFQTenorPresets.exactPeriod(month, 2027).delivery_months,
    ['2027-' + ('0' + (index + 1)).slice(-2)], month);
});
['Q1','Q2','Q3','Q4','1H','2H','Cal'].forEach(function(token) {
  var period = RFQTenorPresets.exactPeriod(token, 2028);
  assertEqual(period.delivery_months.length, token === 'Cal' ? 12 : token.indexOf('H') >= 0 ? 6 : 3, token);
});
"""

        preset_path = WEB / "tenor_presets.js"
        if node:
            javascript = (
                f"const RFQTenorPresets = require({json.dumps(str(preset_path))});\n"
                + assertions
            )
            completed = subprocess.run(
                [node, "-e", javascript],
                cwd=ROOT,
                capture_output=True,
                text=True,
                check=False,
            )
        else:
            escaped_path = str(preset_path).replace("\\", "\\\\")
            javascript = f"""
var fso = new ActiveXObject('Scripting.FileSystemObject');
var source = fso.OpenTextFile('{escaped_path}', 1).ReadAll();
eval(source);
{assertions}
"""
            with tempfile.TemporaryDirectory(dir=ROOT) as temp_dir:
                runner = Path(temp_dir) / "tenor_presets_test.js"
                runner.write_text(javascript, encoding="utf-8")
                completed = subprocess.run(
                    [cscript, "//Nologo", str(runner)],
                    cwd=ROOT,
                    capture_output=True,
                    text=True,
                    check=False,
                )

        self.assertEqual(completed.returncode, 0, completed.stdout + completed.stderr)


if __name__ == "__main__":
    unittest.main()
