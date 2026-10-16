import unittest
import subprocess
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


class TreasuryDashboardUiTests(unittest.TestCase):
    def test_selected_metric_eligibility_nulls_samples_and_zero_best_colour(self):
        script = r'''
const fs=require('fs'),vm=require('vm'),assert=require('assert');
const source=fs.readFileSync(process.argv[1]+'/web/treasury_dashboard.js','utf8');
const helpers=source.slice(source.indexOf('  function metricValue('),source.indexOf('  const formatValuationTime'));
const ctx={};vm.createContext(ctx);vm.runInContext(helpers,ctx);
const row={delta:null,raw_delta:null,delta_best:0,raw_delta_best:'0',samples:0,best_samples:1};
assert.strictEqual(ctx.metricValue(row,'bbg'),null);
assert.strictEqual(ctx.metricValue(row,'best'),0);
assert.strictEqual(ctx.metricSamples(row,'bbg'),0);
assert.strictEqual(ctx.metricSamples(row,'best'),1);
for(const value of [null,undefined,'',' ',NaN,Infinity]) {
  assert.strictEqual(ctx.metricValue({delta_best:value},'best'),null);
}
assert.strictEqual(ctx.metricValue({premium:0,raw_premium:'0'},'premium'),0);
assert.strictEqual(ctx.metricValue({delta_best:1,raw_delta_best:'1.123456789'},'best'),1.123456789);
assert.strictEqual(ctx.metricValue({mean_premium:1.12,raw_mean_premium:'1.123456789'},'premium',true),1.123456789);
assert.strictEqual(ctx.metricSamples({distribution_best:{n:3}},'best'),3);
assert.strictEqual(ctx.deltaClass(0,'best'),'pbi-delta--tight');
assert.strictEqual(ctx.deltaClass(0,'best',true),'pbi-delta--best-win');
assert.strictEqual(ctx.deltaClass(.01,'best'),'pbi-delta--tight');
assert.strictEqual(ctx.deltaClass(.1,'best'),'pbi-delta--worse');
assert(source.includes("params.set('structure_id', el('tdDailyStructure').value)"));
assert(source.includes("el('tdMetricField').hidden = pairwise"));
assert(source.includes('RFQDates.sessionId(m.sid)'));
assert(!source.includes(': Number(row.delta_best)'));
'''
        result = subprocess.run(['node', '-e', script, str(ROOT)], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_direct_premium_mode_and_stable_cp_indicators_are_present(self):
        script = (ROOT / 'web' / 'treasury_dashboard.js').read_text(encoding='utf-8')
        styles = (ROOT / 'web' / 'styles.css').read_text(encoding='utf-8')

        self.assertIn('data-metric="premium"', script)
        self.assertIn('Mean Direct Quoted Premium (USD/bbl)', script)
        self.assertIn('CP_COLOR_ORDER', script)
        self.assertIn('const barColors = plotted.map(r => cpColor(r.cp));', script)
        self.assertIn('const barColors = sortedMatched.map(r => cpColor(r.cp));', script)
        self.assertNotIn("matched.map(r => r.delta < 0 ? '#10b981'", script)
        self.assertIn('.pbi-cp-indicator', styles)

    def test_import_preview_formats_market_values_but_preserves_raw_evidence(self):
        script = (ROOT / 'web' / 'import.js').read_text(encoding='utf-8')

        self.assertIn('function formatMarketValue(value, digits = 3)', script)
        self.assertIn('Original XML value (audit only)', script)
        self.assertIn('Normalized import value', script)


if __name__ == '__main__':
    unittest.main()
