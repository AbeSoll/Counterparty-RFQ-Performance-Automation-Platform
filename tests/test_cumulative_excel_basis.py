"""Explicit quote-weighted cumulative Excel mode; default performance unchanged."""
from pathlib import Path
import tempfile
import unittest

from session_manager import SessionManager
from tests.test_manual_price_import import synthetic_row
from tests.test_manual_reconciliation import DATASET, fixture, ready


class CumulativeExcelTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.manager=SessionManager(storage_dir=Path(self.temp.name)/'sessions',db_path=Path(self.temp.name)/'synthetic.db',write_json_backup=False)
        records, initial=fixture(synthetic_row(price='6',benchmark='5'),
            synthetic_row(cp='CITI',kind='Order',price='5'),
            synthetic_row(clip='2',tenor='Q1-31',price='8',benchmark='5'),
            synthetic_row(clip='3',sent='01:20:00',arrived='01:21:00',price='15',benchmark='5'))
        self.sessions=ready(records,initial)
        for payload in self.sessions.values():
            self.manager.repository.save(payload['session'],payload['approved_cps'])
        self.params=dict(scope='custom',month_str='2030-10',date_from='2030-10-01',date_to='2030-10-02',analysis_mode='flexible')

    def test_explicit_mode_uses_all_source_types_and_exact_quote_mean(self):
        result=self.manager.get_cumulative_metrics(**self.params,reconcile_source=DATASET)
        self.assertEqual(result['mode'],'manual_reconciliation')
        self.assertEqual(result['record_count'],4)
        self.assertEqual(result['order_basis_records'],1)
        self.assertEqual(result['method']['weighting'],'equal_per_record')
        self.assertEqual(next(r for r in result['rows'] if r['cp']=='ANZ')['mean_vs_bbg'],'4.666666666666666666666666667')
        self.assertNotIn('rankings',result)
        self.assertEqual(next(r for r in result['records'] if r['quote_type']=='Order')['review_status'],'needs_review')
        self.assertEqual(set(result['revision_selection']),set(self.sessions))

    def test_default_performance_and_selection_unchanged(self):
        before=self.manager.get_cumulative_metrics(**self.params)
        self.manager.get_cumulative_metrics(**self.params,reconcile_source=DATASET)
        after=self.manager.get_cumulative_metrics(**self.params)
        self.assertEqual(before['rankings'],after['rankings'])
        self.assertEqual(len(before['manual_datasets']),1)
        selected=[next(iter(self.sessions))]
        result=self.manager.get_cumulative_metrics(**self.params,reconcile_source=DATASET,selected_session_ids=selected)
        self.assertEqual(result['selected_session_ids'],selected)
        self.assertEqual(result['record_count'],3)
        self.assertEqual(len(result['available_sessions']),2)

    def test_cp_filter_recomputes_best_and_mode_rejects_bad_scope(self):
        result=self.manager.get_cumulative_metrics(**self.params,reconcile_source=DATASET,excluded_cps=['ANZ'])
        self.assertEqual(result['record_count'],1)
        self.assertEqual(result['rows'][0]['mean_vs_best'],'0')
        for kwargs in ({'structure_key':'not-supported'}, {'reconcile_source':'a'*64}):
            args={**self.params,'reconcile_source':DATASET,**kwargs}
            with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                self.manager.get_cumulative_metrics(**args)
        args=dict(self.params,analysis_mode='standard',reconcile_source=DATASET)
        with self.assertRaises(ValueError):self.manager.get_cumulative_metrics(**args)


if __name__=='__main__':
    unittest.main()
