"""Shared comparison renderer: filter scope, missing legs, zero, precision and escaping."""
from pathlib import Path
import subprocess
import unittest


class TestComparisonUI(unittest.TestCase):
    def test_matrix_interactions_preserve_summary_and_show_both_net_bases(self):
        script = r'''
const fs = require('fs'), vm = require('vm'), assert = require('assert');
const ctx = {window:{}, RFQStructureSorting:require(require('path').join(require('path').dirname(process.argv[1]),'structure_sorting.js'))};
vm.runInNewContext(fs.readFileSync(process.argv[1], 'utf8'),ctx);
const api = ctx.window.RFQFlexibleComparison;
const nodes = Object.fromEntries(['#liveExactTenor','#liveExactPair','[data-count]'].map(x=>[x,{}]));
for (const id of ['#btnModeNetOnly','#btnModeShowLegs']) nodes[id] = {classList:{toggle(){}},setAttribute(){}};
const options = {head:{}, body:{}, table:{classList:{add(){},toggle(){}}},
 controls:{querySelector:s=>nodes[s]}, grouped:false, summaries:[{cp_name:'A<script>',isda_category:'ISDA'}],
 data:{session_id:'test', periods:[{period_id:'q1',label:'Q1'},{period_id:'h1',label:'1H'}], structures:[]}};
for (const [id,period,buy,sell] of [['s1','q1','72','62'],['s2','q1','79','69'],['s3','h1','72','62']])
 options.data.structures.push({structure_id:id,period_id:period,period_label:period,delivery_months:['2030-01'],
 buy_put_strike:buy,sell_put_strike:sell,bbg_benchmark:{available:true,net_premium:'0'},
 leaderboard:[{cp_name:'A<script>',effective_net:'2.1',quoted_net:'2.1',calculated_net:'2.1',buy_leg_premium:'3.25',sell_leg_premium:'1.15'}]});
const original = JSON.stringify(options.data);
api.mount(options);
assert(!options.head.innerHTML.includes('<script>'));
assert.equal((options.body.innerHTML.match(/data-structure-id/g)||[]).length,3);
assert(options.body.innerHTML.includes('0.000')); // zero benchmark
assert(!options.body.innerHTML.includes('Buy / Upper'));
nodes['#liveExactTenor'].onchange({target:{value:'q1'}});
nodes['#liveExactPair'].onchange({target:{value:'72/62'}});
assert.equal((options.body.innerHTML.match(/data-structure-id/g)||[]).length,1);
nodes['#btnModeShowLegs'].onclick();
assert(options.body.innerHTML.includes('3.250'));
assert(options.body.innerHTML.includes('1.150'));
assert(options.body.innerHTML.includes('Buy − Sell'));
assert(!options.body.innerHTML.includes('Quoted net:'));
assert(!options.body.innerHTML.includes('Buy − Sell:'));
assert(api.priceCell({effective_net:'0',quoted_net:'0'}).includes('Buy — · Sell —'));
assert(api.priceCell({effective_net:'2.1',calculated_net:'2.1'}).includes('Net calculated from leg prices'));
const mismatch = api.priceCell({effective_net:'2.2',quoted_net:'2.2',calculated_net:'2.1',buy_leg_premium:'3.25',sell_leg_premium:'1.15',arithmetic_status:'mismatch'});
assert(mismatch.includes('Net differs'));
assert(mismatch.includes('Calculated 2.100'));
assert(mismatch.includes('Quoted 2.200'));
assert(api.priceCell({effective_net:'2.1',quoted_net:'2.1',buy_leg_premium:'3.25'}).includes('Buy 3.250 · Sell —'));
assert.equal(JSON.stringify(options.data),original); // filters never recalculate summary
api.mount(options); // refresh preserves selection
assert.equal((options.body.innerHTML.match(/data-structure-id/g)||[]).length,1);
options.data.session_id = 'new-session'; api.mount(options);
assert.equal((options.body.innerHTML.match(/data-structure-id/g)||[]).length,3);
assert(!options.body.innerHTML.includes('Buy / Upper'));
'''
        result = subprocess.run(['node', '-e', script, str(Path(__file__).resolve().parents[1] / 'web/flexible_comparison.js')],
                                capture_output=True, text=True, timeout=20)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)


if __name__ == '__main__':
    unittest.main()
