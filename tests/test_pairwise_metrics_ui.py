"""Execute the actual matrix renderer: values, scales, empty cells and labels."""
from pathlib import Path
import subprocess
import unittest


class PairwiseMetricUiTests(unittest.TestCase):
    def test_four_metric_renderer_and_outright_display(self):
        script = r'''
const fs=require('fs'),vm=require('vm'),assert=require('assert'),path=require('path');
const root=process.argv[1], source=fs.readFileSync(path.join(root,'web/treasury_dashboard.js'),'utf8');
const code=source.slice(source.indexOf('  function winRateColour('),source.indexOf('  function historical(data)'));
const context={document:{documentElement:{getAttribute(){return 'light';}}},activePairwiseMode:'winrate',
 esc:v=>String(v).replaceAll('<','&lt;'),cpLabel:v=>v,signed:v=>(v>0?'+':'')+Number(v).toFixed(2)};
vm.createContext(context);
vm.runInContext(code+';this.api={pairwiseTableHtml,pairMetricValue,pairMetricColour,pairMetricScale,pairMetricText};',context);
const api=context.api,pair={shared_sessions:3,wins:1,losses:1,ties:1,win_rate_pct:33.3,
 matched_quote_count:12,structure_wins:10,structure_losses:1,structure_ties:1,median_advantage:.001,mean_advantage:.007};
const pairs={A:{B:pair},B:{A:{...pair,median_advantage:-.001,mean_advantage:-.007}},C:{}};
for(const [mode,label,text] of [['winrate','Cheaper Win Rate','33.3%'],['count','Matched Quote Count','12'],
 ['median','Median Price Advantage','+0.00'],['mean','Mean Price Advantage','+0.01']]) {
 context.activePairwiseMode=mode;
 const html=api.pairwiseTableHtml(pairs,['A','B','C']);
 assert(html.includes(label));assert(html.includes('>'+text+'</span>'));
 assert(!html.includes('pbi-matrix-sub'));assert(!html.includes('pbi-sample-warning'));
 assert(html.includes('type="button"'));assert(html.includes('aria-label="'));
 assert(html.includes('Early sample'));assert(html.includes('not simultaneous executable prices'));
 assert(html.includes('pbi-cell--empty'));assert(!html.includes('>0%</span>'));
 assert(html.includes('Not compared: same counterparty'));
}
assert.equal(api.pairMetricValue(null,'count'),null);
assert.equal(api.pairMetricValue(pair,'count'),12);
assert.equal(api.pairMetricColour(0,'count',12),api.pairMetricColour(0,'mean',1));
assert(!api.pairMetricColour(12,'count',12).includes('190,24,24'));
assert.equal(api.pairMetricColour(.0005,'mean',1),api.pairMetricColour(0,'mean',1));
assert.notEqual(api.pairMetricColour(.1,'mean',.1),api.pairMetricColour(-.1,'mean',.1));
assert(source.includes('data-pwmode="${key}"'));
assert(!source.includes('data-pwmode="overlap"'));assert(!source.includes('View Both Matrices'));
assert(source.includes('Matched quote gap: B − A'));
assert(source.includes('RFQ.T:'));assert(source.includes('RFQ.A:'));assert(source.includes('source_lines.join'));
const panel={innerHTML:'',replaceChildren(){this.innerHTML='';},appendChild(){}},ctx={window:{},document:{getElementById(){return panel;},createElement(){return {style:{},addEventListener(){}};}}};
vm.runInNewContext(fs.readFileSync(path.join(root,'web/date_format.js'),'utf8'),ctx);
vm.runInNewContext(fs.readFileSync(path.join(root,'web/flexible_quotes.js'),'utf8'),ctx);
const product='BRENT_APO_PUT',summary=ctx.window.RFQFlexibleQuotes.priceSummary;
assert.equal(summary({net_premium:'1.123456789',buy_leg_premium:'1.123456789'},product).derived,null);
assert.equal(summary({buy_leg_premium:'1.123456789'},product).derived.field,'net_premium');
assert.equal(summary({net_premium:'1',sell_leg_premium:'0'},product).blocked,true);
const session={date:'2030-10-10',requested_structures:[{structure_id:'put',period_id:'jan',buy_put_strike:'72',sell_put_strike:null,product}],delivery_periods:[{period_id:'jan',label:'Jan31'}]};
ctx.window.RFQFlexibleQuotes.saved({cp_name:'ANZ',quotes:[{structure_id:'put',net_premium:'1.123456789',quoted_at:'2030-10-10T16:00:00+08:00'}]},session,{update(){}});
assert(panel.innerHTML.includes('72 Put'));assert(!panel.innerHTML.includes('72/null'));
assert(panel.innerHTML.includes('<th>Premium</th>'));assert(panel.innerHTML.includes('placeholder="N/A" disabled'));
'''
        result = subprocess.run(['node', '-e', script, str(Path(__file__).resolve().parents[1])],
            capture_output=True, text=True, timeout=30)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
