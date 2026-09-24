"""Display-only setup cleanup: schedules and revision-bound identities stay intact."""
from pathlib import Path
import subprocess
import unittest

WEB = Path(__file__).resolve().parents[1] / 'web'


class TestRFQSetupUI(unittest.TestCase):
    def test_accessible_setup_and_shared_disclosures(self):
        html = (WEB / 'index.html').read_text(encoding='utf-8')
        app = (WEB / 'app.js').read_text(encoding='utf-8')
        css = (WEB / 'styles.css').read_text(encoding='utf-8')
        self.assertIn('<details class="composer-custom">', html)
        self.assertIn('for="newFlexBuyStrike"', html)
        self.assertIn('for="newFlexSellStrike"', html)
        self.assertIn('aria-label="Remove ${escHtml(p.label)}"', app)
        self.assertIn('aria-label="Request ${escHtml(p.label)}', app)
        self.assertNotIn('Legacy 8-structure format', html)
        self.assertNotIn('Requested Structures Matrix &amp; Sparsity Selection', html)
        self.assertIn('dialog.cp-dialog {\n  margin: auto;', css)
        self.assertIn('max-height: none; overflow-x: auto;', css)
        self.assertEqual(html.count('<details class="comparison-disclosure"'), 2)

    def test_benchmark_short_labels_keep_custom_schedule_and_valuation(self):
        script = r'''
const fs=require('fs'),path=require('path'),vm=require('vm'),assert=require('assert');
const sorting=require(path.join(process.argv[1],'structure_sorting.js'));
const context={window:{},RFQStructureSorting:sorting};
vm.runInNewContext(fs.readFileSync(path.join(process.argv[1],'flexible_benchmarks.js'),'utf8'),context);
const api=context.window.RFQFlexibleBenchmarks;
const nodes={};
const root={innerHTML:'',querySelector(s){return nodes[s]||(nodes[s]={checked:false});},querySelectorAll(){return [];}};
const months=(start,count)=>Array.from({length:count},(_,i)=>`2027-${String(start+i).padStart(2,'0')}`);
const periods=[{period_id:'cal',label:"Cal'27",delivery_months:months(1,12)},
 {period_id:'h2',label:'2H27',delivery_months:months(7,6)},
 {period_id:'q1',label:'Q127',delivery_months:months(1,3)},
 {period_id:'h1',label:'1H27',delivery_months:months(1,6)},
 {period_id:'custom',label:'Winter <test>',delivery_months:['2027-01','2027-12']}];
const structures=periods.map(p=>({structure_id:p.period_id,period_id:p.period_id,buy_put_strike:'72',sell_put_strike:'62'}));
const session={delivery_periods:periods,requested_structures:structures,benchmarks:[]};
const original=JSON.stringify(session);
api.mount(root,{context:{session_id:'test',revision:1},session,readOnly:false});
const output=root.innerHTML;
const order=[...output.matchAll(/<tr data-id="([^"]+)"/g)].map(x=>x[1]);
assert.deepEqual(order,['q1','h1','h2','custom','cal']);
const row=id=>output.split(`<tr data-id="${id}">`)[1].split('</tr>')[0];
assert(!row('cal').includes('2027-01'));
assert(!row('h2').includes('2027-07'));
assert(row('custom').includes('<summary>Custom schedule</summary>'));
assert(row('custom').includes('2027-01, 2027-12'));
assert(row('custom').includes('Winter &lt;test&gt;'));
assert(output.includes('DD/MM/YYYY HH:MM:SS'));
assert.equal((output.match(/data-field="valuation_at"/g)||[]).length,5);
assert.equal(JSON.stringify(session),original);
'''
        result = subprocess.run(['node', '-e', script, str(WEB)], capture_output=True, text=True, timeout=20)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)


if __name__ == '__main__':
    unittest.main()
