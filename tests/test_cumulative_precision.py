"""No intermediate price/time rounding in cumulative comparisons or ranks."""
from decimal import Decimal
import shutil
import subprocess
from pathlib import Path
import unittest

from analytics_engine import exact_response_seconds, calculate_monthly_summary, format_seconds
from rfq_platform.application.flexible_history import calculate_flexible_cumulative
from tests.test_manual_price_import import synthetic_row
from tests.test_manual_reconciliation import fixture, ready
from tests.flexible_rfq_helpers import legacy_example


class CumulativePrecisionTests(unittest.TestCase):
    def test_price_below_half_cent_is_not_double_rounded(self):
        records,initial=fixture(synthetic_row(price='5.00496',benchmark='5'),
            synthetic_row(cp='CITI',price='5.0049600001',benchmark='5'))
        result=calculate_flexible_cumulative(ready(records,initial))
        a=next(r for r in result['rankings'] if r['cp_name']=='ANZ')
        b=next(r for r in result['rankings'] if r['cp_name']=='CITI')
        self.assertEqual(a['avg_delta_bbg'],0.00496)
        self.assertEqual(b['raw_avg_delta_bbg'],0.0049600001)
        self.assertLess(a['rank_bbg'],b['rank_bbg'])
        self.assertEqual(result['summary']['avg_market_delta_bbg'],0.00496000005)

    def test_original_seconds_are_pooled_without_intermediate_rounding(self):
        records,initial=fixture(
            synthetic_row(sent='01:10:00',arrived='01:11:01'),
            synthetic_row(clip='2',tenor='Q1-31',sent='01:10:00',arrived='01:11:02'),
            synthetic_row(clip='3',sent='01:20:00',arrived='01:21:01'))
        result=calculate_flexible_cumulative(ready(records,initial))
        row=next(r for r in result['rankings'] if r['cp_name']=='ANZ')
        self.assertAlmostEqual(row['avg_speed_minutes']*60,184/3,places=12)
        self.assertAlmostEqual(result['summary']['avg_market_speed_mins']*60,184/3,places=12)
        self.assertAlmostEqual(result['sessions'][0]['cp_metrics']['ANZ']['speed_minutes']*60,61.5,places=12)

    def test_subsecond_source_times_are_retained_for_comparison(self):
        self.assertEqual(exact_response_seconds('2030-10-01T23:59:59.900000+08:00',
            '2030-10-02T00:01:01.123456+08:00'),Decimal('61.223456'))
        records,initial=fixture(synthetic_row(sent='01:10:00',arrived='01:11:01'),
            synthetic_row(cp='CITI',sent='01:10:00',arrived='01:11:01'))
        sessions=ready(records,initial)
        p=next(iter(sessions.values()))
        p['approved_cps']['ANZ']['quotes'][0]['quoted_at']='2030-10-02T01:11:01.490000+08:00'
        p['approved_cps']['CITI']['quotes'][0]['quoted_at']='2030-10-02T01:11:01.450000+08:00'
        result=calculate_flexible_cumulative(sessions)
        rows={r['cp_name']:r for r in result['rankings']}
        self.assertLess(rows['CITI']['rank_resp'],rows['ANZ']['rank_resp'])
        self.assertEqual(format_seconds(Decimal('61.49')),'00:01:01')
        self.assertEqual(format_seconds(Decimal('61.5')),'00:01:02')

    def test_standard_cumulative_time_does_not_truncate_fractional_seconds(self):
        session,cps=legacy_example()
        session.update(rfq_t='2030-09-24T16:00:00+08:00',date='2030-09-24')
        cps['ANZ']['rfq_a']='2030-09-24T16:01:01.450000+08:00'
        result=calculate_monthly_summary('2030-09',{'synthetic':dict(session=session,approved_cps=cps)})
        row=next(r for r in result['rankings'] if r['cp_name']=='ANZ')
        self.assertAlmostEqual(row['avg_speed_minutes']*60,61.45,places=12)

    def test_ui_comparison_uses_backend_unrounded_ranks(self):
        if not shutil.which('node'):self.skipTest('Node unavailable')
        script=r'''
const assert=require('assert'),ranking=require('./web/ranking.js');
const rows=[{cp_name:'A',has_activity:true,avg_speed_minutes:1.02,raw_avg_speed_minutes:1.0249,rank_resp:2},
 {cp_name:'B',has_activity:true,avg_speed_minutes:1.02,raw_avg_speed_minutes:1.0248,rank_resp:1}];
assert.deepEqual(ranking.sortByMetric(rows,'responsiveness',true).map(r=>r.cp_name),['B','A']);
const close=[{cp_name:'A',has_activity:true,raw_avg_delta_bbg:1,rank_bbg:2},
 {cp_name:'B',has_activity:true,raw_avg_delta_bbg:1,rank_bbg:1}];
assert.deepEqual(ranking.sortByMetric(close,'bbg',true).map(r=>r.cp_name),['B','A']);
'''
        result=subprocess.run(['node','-e',script],cwd=Path(__file__).resolve().parents[1],capture_output=True,text=True)
        self.assertEqual(result.returncode,0,result.stdout+result.stderr)

    def test_ui_formats_only_at_the_display_boundary(self):
        if not shutil.which('node'):self.skipTest('Node unavailable')
        script=r'''
const assert=require('assert'),fs=require('fs'),vm=require('vm');
const source=fs.readFileSync('./web/app.js','utf8'),context={};vm.createContext(context);
for(const name of ['formatMinutesAsTime','roundHalfUp','formatCumulativeDelta','cumulativePerformanceRankings']){
 const definition=source.match(new RegExp('^function '+name+'\\([^]*?^}', 'm'));
 assert(definition, name);vm.runInContext(definition[0],context);
}
assert.equal(context.formatCumulativeDelta(0.00496),'0.00');
assert.equal(context.formatCumulativeDelta(0.005),'+0.01');
assert.equal(context.formatMinutesAsTime(61.25/60),'00:01:01');
assert.equal(context.formatMinutesAsTime(61.75/60),'00:01:02');
const raw={avg_delta_bbg:0.005,raw_avg_delta_bbg:0.00496,avg_speed_minutes:1.02,raw_avg_speed_minutes:61.25/60};
const normalized=context.cumulativePerformanceRankings([raw])[0];
assert.equal(normalized.avg_delta_bbg,0.00496);
assert.equal(normalized.avg_speed_minutes,61.25/60);
assert.equal(raw.avg_delta_bbg,0.005);
'''
        result=subprocess.run(['node','-e',script],cwd=Path(__file__).resolve().parents[1],capture_output=True,text=True)
        self.assertEqual(result.returncode,0,result.stdout+result.stderr)

    def test_audit_sources_are_not_product_controls(self):
        root=Path(__file__).resolve().parents[1]
        html=(root/'web/index.html').read_text(encoding='utf-8')
        app=(root/'web/app.js').read_text(encoding='utf-8')
        dashboard=(root/'web/treasury_dashboard.js').read_text(encoding='utf-8')
        for token in ('cumulativeBasis','monthlyExcelSummary','monthlyBasisStatus'):
            self.assertNotIn(token,html+app)
        self.assertNotIn('reconcile_source',app)
        self.assertNotIn('reconcile_source',dashboard)


if __name__=='__main__':unittest.main()
