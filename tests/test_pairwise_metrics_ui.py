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
 esc:v=>String(v??'—').replaceAll('<','&lt;'),cpLabel:v=>v,signed:v=>(v>0?'+':'')+Number(v).toFixed(2),
 num:v=>Number(v).toFixed(2),formatGapMinSec:v=>v==null?'—':v+'s',
 RFQDates:require(path.join(root,'web/date_format.js')),RFQStructureSorting:require(path.join(root,'web/structure_sorting.js'))};
vm.createContext(context);
const helpers=source.slice(source.indexOf('  function metricValue('),source.indexOf('  const formatValuationTime'));
vm.runInContext(helpers+code+';this.api={pairwiseTableHtml,pairwiseEvidenceHtml,pairMetricValue,pairMetricColour,pairMetricScale,pairMetricText};',context);
const api=context.api,pair={shared_sessions:3,wins:1,losses:1,ties:1,win_rate_pct:33.3,
 matched_quote_count:12,structure_wins:10,structure_losses:1,structure_ties:1,median_advantage:-.001,mean_advantage:-.007,
 price_difference_convention:'A_MINUS_B',quote_time_difference_convention:'A_MINUS_B'};
const pairs={A:{B:pair},B:{A:{...pair,median_advantage:.001,mean_advantage:.007}},C:{}};
for(const [mode,label,text] of [['winrate','Cheaper Win Rate','33.3%'],['count','Matched Quote Count','12'],
 ['median','Median Price Difference','-0.00'],['mean','Mean Price Difference','-0.01']]) {
 context.activePairwiseMode=mode;
 const html=api.pairwiseTableHtml(pairs,['A','B','C']);
 assert(html.includes(label));assert(html.includes('>'+text+'</span>'));
 assert(!html.includes('pbi-matrix-sub'));assert(!html.includes('pbi-sample-warning'));
 assert(html.includes('type="button"'));assert(html.includes('aria-label="'));
 assert(html.includes('Early sample'));assert(html.includes('not simultaneous executable prices'));
 assert(html.includes('pbi-cell--empty'));assert(!html.includes('>0%</span>'));
 assert(html.includes('Not compared: same counterparty'));
 assert(html.includes('Read across: left CP (A) vs top CP (B).'));
 assert(html.includes('<details class="pbi-pairwise-help"><summary>How to read</summary>'));
 assert(!html.includes('<details class="pbi-pairwise-help" open'));
 assert(!html.includes('pbi-win-legend-sub'));
 const guide=html.slice(html.indexOf('pbi-pairwise-guide'),html.indexOf('<details class="pbi-pairwise-help"'));
 assert(!guide.includes('Session wins ÷'));assert(!guide.includes('RFQ mean differences'));
 if(mode==='median' || mode==='mean') {
   assert(guide.includes('Negative / blue = row CP cheaper. Positive / red = more expensive.'));
   assert(html.includes('pbi-price-difference-gradient'));
   assert(html.includes(' · A cheaper'));assert(html.includes(' · A dearer'));
 } else if(mode==='winrate') {
   assert(guide.includes('Higher % / blue = row CP cheaper more often.'));
 } else {
   assert(guide.includes('Darker blue = more matched quotes, not cheaper prices.'));
 }
}
assert(!source.includes('Head-to-Head · ${esc(metric.title)}'));
assert.equal(api.pairMetricValue(null,'count'),null);
assert.equal(api.pairMetricValue(pair,'count'),12);
assert.equal(api.pairMetricColour(0,'count',12),api.pairMetricColour(0,'mean',1));
assert(!api.pairMetricColour(12,'count',12).includes('190,24,24'));
assert.equal(api.pairMetricColour(.0005,'mean',1),api.pairMetricColour(0,'mean',1));
assert.notEqual(api.pairMetricColour(.1,'mean',.1),api.pairMetricColour(-.1,'mean',.1));
for(const theme of ['light','dark']) {
 context.document.documentElement.getAttribute=()=>theme;
 for(const mode of ['median','mean']) {
   assert.equal(api.pairMetricColour(-.1,mode,.1),api.pairMetricColour(100,'winrate',100));
   assert.equal(api.pairMetricColour(.1,mode,.1),api.pairMetricColour(0,'winrate',100));
 }
}
const styles=fs.readFileSync(path.join(root,'web/styles.css'),'utf8');
assert(styles.includes('.pbi-win-gradient.pbi-price-difference-gradient'));
assert(styles.includes('linear-gradient(to right, #1d4ed8 0%, #f1f5f9 50%, #be1818 100%)'));
assert(source.includes('data-pwmode="${key}"'));
assert(!source.includes('data-pwmode="overlap"'));assert(!source.includes('View Both Matrices'));
assert(source.includes('Quote timing'));assert(!source.includes('Matched quote gap: B − A'));
assert(source.includes('Price difference: A − B (USD/bbl)'));
assert(source.includes('Negative = A cheaper; positive = A more expensive.'));
assert(!source.includes('Positive price advantage'));assert(!source.includes('Median Price Advantage'));
assert(source.includes('RFQ.T:'));assert(source.includes('RFQ.A:'));assert(!source.includes('Source &amp; time basis'));
const quote={label:'Jan27 · 72/62',advantage:'-0.1',a:{premium:'1.123456789',date:'2026-08-06',rfq_t:'16:00:00',quoted_at:'2026-08-06T16:05:00+08:00',review_method:'<unsafe>'},
 b:{premium:'1.223456789',quoted_at:'2026-08-06T16:10:00+08:00'}};
const row={session_id:'20260806-01',advantage:-.1,shared_count:1,structure_labels:[quote.label],matched_quotes:[quote],
 quote_time_difference_seconds:-300,time_gap_seconds:300,max_abs_gap_seconds:300,timestamp_coverage:{matched:1,total:1}};
const details=api.pairwiseEvidenceHtml({...pair,evidence:[row]},'A','B');
assert(details.includes('06082026-01'));assert(!details.includes('20260806-01'));
assert(details.includes('1.12 USD/bbl'));assert(details.includes('1.22 USD/bbl'));
assert(details.includes('RFQ.T: 06-08-2026 16:00:00 MYT'));assert(details.includes('RFQ.A: 06-08-2026 16:05:00 MYT'));
assert(details.includes('colspan="5"'));assert(details.includes('pbi-evidence-detail-row'));
assert(!details.includes('Not recorded'));assert(!details.includes('pbi-quote-source'));assert(!details.includes('<unsafe>'));
assert(!details.includes('<th>Largest gap</th>'));assert(!details.includes('<th>Timed / shared</th>'));
assert(details.includes('A quoted 300s earlier on average'));
const noTimes=api.pairwiseEvidenceHtml({...pair,evidence:[{...row,quote_time_difference_seconds:null,time_gap_seconds:null,max_abs_gap_seconds:null,timestamp_coverage:{matched:0,total:1}}]},'A','B');
assert(noTimes.includes('colspan="4"'));assert(!noTimes.includes('data-label="Quote timing"'));
assert(noTimes.includes('No matched arrival gap'));assert(noTimes.includes('1.12 USD/bbl'));
const noPrices=api.pairwiseEvidenceHtml({...pair,evidence:[{...row,matched_quotes:[{...quote,a:null,b:null}]}]},'A','B');
assert(!noPrices.includes('pbi-quote-observations'));assert(noPrices.includes('Underlying prices were not supplied'));
const oldPair={...pair,price_difference_convention:undefined};
assert.equal(api.pairMetricValue(oldPair,'median'),null);assert.equal(api.pairMetricValue(oldPair,'mean'),null);
assert.equal(api.pairMetricValue(oldPair,'winrate'),33.3);
assert(api.pairwiseEvidenceHtml(oldPair,'A','B').includes('Backend update required'));
assert(!api.pairwiseEvidenceHtml(oldPair,'A','B').includes('Median price difference'));
context.activePairwiseMode='median';assert(api.pairwiseTableHtml({A:{B:oldPair}},['A','B']).includes('Backend update required'));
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
assert(panel.innerHTML.includes('value="1.12" data-exact-value="1.123456789"'));
const input={dataset:{price:'net_premium',displayValue:'1.12',exactValue:'1.123456789'},value:'1.12',matches(){return true;}};
panel.onfocusin({target:input});assert.equal(input.value,'1.123456789');
panel.onfocusout({target:{...input,matches:selector=>selector==='[data-price]'}});
// Actual saved markup retains the untouched source, rather than submitting 1.12.
assert.equal(JSON.parse(JSON.stringify(session)).requested_structures[0].sell_put_strike,null);
'''
        result = subprocess.run(['node', '-e', script, str(Path(__file__).resolve().parents[1])],
            capture_output=True, text=True, timeout=30)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
