"""Pool original eligible observations, never the averages of unequal RFQs."""
from copy import deepcopy
from decimal import Decimal
from pathlib import Path
import tempfile
import unittest

from rfq_platform.application.flexible_history import calculate_flexible_cumulative,flexible_history
from session_manager import SessionManager
from tests.test_manual_price_import import synthetic_row
from tests.test_manual_reconciliation import fixture,ready


def unequal_sessions():
    rows=[]
    for cp,offset in [('ANZ',Decimal('0')),('CITI',Decimal('.01'))]:
        for clip,tenor,sent,price in [('1','Jan-31','01:10:00','5.10'),
                ('2','Jan-31','01:20:00','5.02'),('3','Feb-31','01:20:00','5.02'),
                ('4','Mar-31','01:20:00','5.02')]:
            rows.append(synthetic_row(cp=cp,clip=clip,tenor=tenor,sent=sent,
                arrived='01:11:00' if clip=='1' else '01:22:00',
                price=str(Decimal(price)+offset),benchmark='5'))
    records,initial=fixture(*rows)
    return ready(records,initial)


class FlexibleCumulativePoolingTests(unittest.TestCase):
    def test_unequal_rfq_sizes_pool_quotes_and_keep_inputs_unchanged(self):
        sessions=unequal_sessions();before=deepcopy(sessions)
        result=calculate_flexible_cumulative(sessions)
        rows={r['cp_name']:r for r in result['rankings']}
        self.assertEqual(rows['ANZ']['avg_delta_bbg'],.04)
        self.assertEqual(rows['CITI']['avg_delta_bbg'],.05)
        self.assertEqual(rows['ANZ']['avg_speed_minutes'],1.75)
        self.assertEqual(rows['ANZ']['response_observation_count'],4)
        self.assertEqual(rows['CITI']['avg_delta_best'],.01)
        self.assertEqual(rows['ANZ']['avg_delta_best'],0)
        self.assertEqual(result['summary']['avg_market_delta_bbg'],.045)
        self.assertEqual(result['summary']['market_delta_observation_count'],8)
        self.assertEqual(result['summary']['market_speed_observation_count'],8)
        self.assertEqual(result['method']['weighting'],'equal_per_eligible_quote')
        self.assertEqual(sessions,before)
        # Executive history/pairwise remains a separate, unchanged analysis.
        history=flexible_history(sessions)
        self.assertEqual(next(r for r in history['rows'] if r['cp']=='ANZ')['raw_delta'],'0.04')

    def test_each_metric_has_its_own_denominator(self):
        sessions=unequal_sessions()
        first,second=sorted(sessions)
        sessions[second]['session']['benchmarks']=sessions[second]['session']['benchmarks'][:1]
        sessions[first]['approved_cps'].pop('CITI')
        result=calculate_flexible_cumulative(sessions)
        rows={r['cp_name']:r for r in result['rankings']}
        self.assertEqual(rows['ANZ']['avg_delta_bbg'],.06) # .10 + .02, only two BBGs.
        self.assertEqual(rows['ANZ']['bbg_quote_count'],2)
        self.assertEqual(rows['ANZ']['competitive_quotes'],3) # Sole first RFQ excluded.
        self.assertEqual(rows['ANZ']['response_observation_count'],4)
        self.assertEqual(rows['CITI']['bbg_quote_count'],1)
        self.assertEqual(result['summary']['market_delta_observation_count'],3)
        self.assertEqual(result['summary']['avg_market_delta_bbg'],.05)

    def test_selected_sessions_structure_and_cp_filters_apply_before_pooling(self):
        sessions=unequal_sessions();first=sorted(sessions)[0]
        result=calculate_flexible_cumulative({first:sessions[first]})
        self.assertEqual(next(r for r in result['rankings'] if r['cp_name']=='ANZ')['avg_delta_bbg'],.10)
        all_data=calculate_flexible_cumulative(sessions)
        jan=next(c['key'] for c in all_data['structure_choices'] if c['delivery_months']==['2031-01'])
        scoped=calculate_flexible_cumulative(sessions,structure_key=jan)
        self.assertEqual(next(r for r in scoped['rankings'] if r['cp_name']=='ANZ')['avg_delta_bbg'],.06)
        hidden=calculate_flexible_cumulative(sessions,excluded_cps=['ANZ'])
        citi=next(r for r in hidden['rankings'] if r['cp_name']=='CITI')
        self.assertIsNone(citi['avg_delta_best']) # No remaining peer; never use hidden CP.
        self.assertEqual(citi['avg_delta_bbg'],.05)

    def test_per_quote_request_times_and_midnight_use_original_seconds(self):
        sessions=unequal_sessions()
        for payload in sessions.values():
            for response in payload['approved_cps'].values():
                response.pop('first_quoted_at',None)
                for index,q in enumerate(response['quotes']):
                    q.update(requested_at='2030-10-01T23:59:59.900000+08:00',
                        quoted_at=f'2030-10-02T00:01:0{index+1}.100000+08:00')
        result=calculate_flexible_cumulative(sessions)
        row=next(r for r in result['rankings'] if r['cp_name']=='ANZ')
        self.assertAlmostEqual(row['avg_speed_minutes']*60,61.95,places=12)
        # The wrong RFQ mean-of-means would be 61.7 seconds.
        self.assertEqual(row['response_observation_count'],4)
        totals=[s['cp_metrics']['ANZ'] for s in result['sessions']]
        self.assertEqual(sum(Decimal(m['raw_response_seconds_sum']) for m in totals),Decimal('247.8'))

    def test_missing_and_invalid_times_do_not_dilute_pooled_response(self):
        sessions=unequal_sessions();first,second=sorted(sessions)
        response=sessions[second]['approved_cps']['ANZ']
        response.pop('first_quoted_at',None);response.pop('rfq_a',None)
        response['quotes'][0]['quoted_at']=None
        response['quotes'][1]['quoted_at']='2030-10-02T01:19:00+08:00' # Before its request.
        result=calculate_flexible_cumulative(sessions)
        row=next(r for r in result['rankings'] if r['cp_name']=='ANZ')
        self.assertEqual(row['total_quotes'],4)
        self.assertEqual(row['response_observation_count'],2)
        self.assertEqual(row['avg_speed_minutes'],1.5)

    def test_custom_date_range_and_selection_use_the_same_default(self):
        sessions=unequal_sessions();first,second=sorted(sessions)
        sessions[second]['session']['date']='2030-10-03'
        with tempfile.TemporaryDirectory() as temp:
            manager=SessionManager(storage_dir=Path(temp)/'sessions',db_path=Path(temp)/'test.db',write_json_backup=False)
            for payload in sessions.values():
                manager.repository.save(payload['session'],payload['approved_cps'])
            args=dict(scope='custom',month_str='2030-10',date_from='2030-10-01',date_to='2030-10-03',analysis_mode='flexible')
            combined=manager.get_cumulative_metrics(**args)
            self.assertEqual(next(r for r in combined['rankings'] if r['cp_name']=='ANZ')['avg_delta_bbg'],.04)
            selected=manager.get_cumulative_metrics(**args,selected_session_ids=[first])
            self.assertEqual(next(r for r in selected['rankings'] if r['cp_name']=='ANZ')['avg_delta_bbg'],.10)
            narrow=manager.get_cumulative_metrics(**dict(args,date_from='2030-10-03'))
            self.assertEqual(next(r for r in narrow['rankings'] if r['cp_name']=='ANZ')['avg_delta_bbg'],.02)


if __name__=='__main__':unittest.main()
