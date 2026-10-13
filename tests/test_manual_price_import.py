"""Synthetic-only manual import and overnight regression proof."""
from copy import deepcopy
from contextlib import closing
from datetime import datetime
from pathlib import Path
import json
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from analytics_engine import response_seconds
from database import SQLiteSessionRepository
from rfq_platform.application.manual_price_import import (
    FIELDS, parse_manual_records, group_records, plan_import,
)
from rfq_platform.infrastructure.manual_price_import import import_manual_file
from rfq_platform.application.flexible_comparison import calculate_flexible_summary
from rfq_platform.application.structure_composer import normalize_configuration
from rfq_platform.application.analysis_scope import historical_session_selection
from rfq_platform.domain.time import infer_response_datetime, normalize_request_time


def synthetic_row(*, clip='1', day='01-Oct', tenor='Jan-31', cp='ANZ', sent='23:57:00',
                  arrived='00:03:00', kind='Indic', strike='40/30', price='7.123456789', benchmark=''):
    return '\t'.join([clip, 'SYNTHETIC', day, '', tenor, '12k', '', strike, benchmark,
                      '55' if benchmark else '', '23:58:00' if benchmark else '', cp,
                      price, price, 'NA', kind, sent, arrived])


def synthetic_text(*rows):
    return 'Clip\t' + '\t'.join(FIELDS[1:]) + '\n' + '\n'.join(rows)


class ManualRecordTests(unittest.TestCase):
    def test_night_request_response_keeps_both_actual_dates(self):
        r = parse_manual_records(synthetic_text(synthetic_row()), year=2030)[0]
        self.assertEqual(r['business_date'], '2030-10-01')
        self.assertEqual(r['requested_at'], '2030-10-01T23:57:00+08:00')
        self.assertEqual(r['quoted_at'], '2030-10-02T00:03:00+08:00')
        self.assertEqual(response_seconds(r['requested_at'], r['quoted_at'], r['business_date']), 360)
        self.assertIsNone(r['swap_ref'])
        self.assertEqual(r['premium_final'], '7.123456789')

    def test_both_early_times_are_actual_next_day_not_shift_day(self):
        r = parse_manual_records(synthetic_text(synthetic_row(sent='01:10:00', arrived='01:12:00')), year=2030)[0]
        self.assertEqual(r['requested_at'], '2030-10-02T01:10:00+08:00')
        self.assertEqual(r['quoted_at'], '2030-10-02T01:12:00+08:00')

    def test_explicit_dates_override_cutoff_and_preserve_minute_precision(self):
        r = parse_manual_records(synthetic_text(synthetic_row(sent='01/10/2030 01:10', arrived='01/10/2030 01:12')), year=2030)[0]
        self.assertEqual(r['requested_at'], '2030-10-01T01:10:00+08:00')
        self.assertEqual(r['request_time_basis'], 'explicit_source_datetime_MYT')

    def test_cutoff_is_exclusive_and_not_global_session_reassignment(self):
        r = parse_manual_records(synthetic_text(synthetic_row(sent='05:00:00', arrived='05:03:00')), year=2030)[0]
        self.assertEqual(r['requested_at'][:10], '2030-10-01')
        self.assertEqual(r['business_date'], '2030-10-01')

    def test_negative_skew_is_not_turned_into_24_hours(self):
        with self.assertRaisesRegex(ValueError, 'precedes'):
            parse_manual_records(synthetic_text(synthetic_row(sent='07:01:00', arrived='07:00:00')), year=2030)

    def test_inherited_rows_and_common_requests_join_basket_not_refresh(self):
        child = '\t'.join([''] * 11 + ['CITI', '8', '8', 'NA', 'Indic', '23:58:00', '00:04:00'])
        rows = parse_manual_records(synthetic_text(synthetic_row(), child,
            synthetic_row(clip='2', tenor='Q1-31'),
            synthetic_row(clip='3', sent='01:15:00', arrived='01:16:00')), year=2030)
        self.assertEqual([len(g) for g in group_records(rows)], [3, 1])
        self.assertEqual(rows[1]['original_record']['strikes'], '40/30')

    def test_outright_has_no_fabricated_sold_strike(self):
        rows = parse_manual_records(synthetic_text(synthetic_row(strike='40')), year=2030)
        plan = plan_import(rows, {}, source_sha256='synthetic', reviewed_at='2030-10-03T10:00:00+08:00')[0]
        s = plan['payload']['session']['requested_structures'][0]
        self.assertIsNone(s['sell_put_strike'])
        self.assertEqual(s['product'], 'BRENT_APO_PUT')

    def test_order_is_retained_but_excluded_from_live_and_history_prices(self):
        rows = parse_manual_records(synthetic_text(synthetic_row(kind='Order')), year=2030)
        p = plan_import(rows, {}, source_sha256='synthetic', reviewed_at='2030-10-03T10:00:00+08:00')[0]['payload']
        q = p['approved_cps']['ANZ']['quotes'][0]
        self.assertEqual(q['review_status'], 'needs_review')
        self.assertEqual(q['quote_type'], 'Order')
        summary = calculate_flexible_summary(p['session'], p['approved_cps'])
        self.assertTrue(all(r['quote_count'] == 0 for r in summary['cp_summaries']))

    def test_full_request_datetime_round_trip_and_response_inference(self):
        raw = '2030-10-02T01:10:00+08:00'
        self.assertEqual(normalize_request_time(raw, '2030-10-01'), raw)
        self.assertEqual(infer_response_datetime('2030-10-01', raw, '01:12:00').isoformat(), '2030-10-02T01:12:00+08:00')
        self.assertEqual(response_seconds(raw, '01:12:00', '2030-10-01'), 120)
        self.assertEqual(normalize_request_time('16:00:00', '2030-10-01'), '16:00:00')

    def test_composer_accepts_dated_request_without_changing_session_date(self):
        rows = parse_manual_records(synthetic_text(synthetic_row()), year=2030)
        s = plan_import(rows, {}, source_sha256='synthetic', reviewed_at='2030-10-03T10:00:00+08:00')[0]['payload']['session']
        body = {k: s[k] for k in ('structure_schema_version', 'date', 'rfq_t', 'delivery_periods', 'requested_structures')}
        actual = normalize_configuration(body, s['session_id'], 1)
        self.assertEqual(actual['rfq_t'], s['rfq_t'])
        self.assertEqual(actual['date'], '2030-10-01')

    def test_unknown_settlement_not_invented_and_duplicate_rows_rejected(self):
        rows = parse_manual_records(synthetic_text(synthetic_row()), year=2030)
        p = plan_import(rows, {}, source_sha256='synthetic', reviewed_at='2030-10-03T10:00:00+08:00')[0]['payload']
        self.assertIsNone(p['session']['requested_structures'][0]['settlement_convention'])
        with self.assertRaisesRegex(ValueError, 'duplicate'):
            group_records([*rows, deepcopy(rows[0])])

    def test_historical_round_selection_uses_shift_date_and_exposes_actual_date(self):
        rows = parse_manual_records(synthetic_text(synthetic_row(sent='01:10:00', arrived='01:12:00')), year=2030)
        p = plan_import(rows, {}, source_sha256='synthetic', reviewed_at='2030-10-03T10:00:00+08:00')[0]['payload']
        sid = p['session']['session_id']
        sessions = {sid: p, 'legacy': {'session': {'date': '2030-10-01'}}}
        selected, available, excluded = historical_session_selection(sessions, {'session_ids': [sid]}, flexible=True)
        self.assertEqual(list(selected), [sid])
        self.assertEqual(available[0]['date'], '2030-10-01')
        self.assertEqual(available[0]['activity_date_to'], '2030-10-02')
        self.assertEqual(excluded, 1)
        for wrong in ('missing', 'legacy', sid + ',' + sid):
            with self.subTest(wrong=wrong), self.assertRaises(ValueError):
                historical_session_selection(sessions, {'session_ids': [wrong]}, flexible=True)


class ImportTransactionTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.db = self.root / 'synthetic.db'
        self.repo = SQLiteSessionRepository(self.db, enable_flexible_structures=True)
        self.source = self.root / 'synthetic.tsv'

    def _write(self, text):
        self.source.write_text(text, encoding='utf-8')

    def _import(self, apply=False):
        return import_manual_file(self.source, self.db, self.root / 'backups', year=2030, apply=apply)

    def test_dry_run_then_atomic_import_then_idempotent_retry(self):
        self._write(synthetic_text(synthetic_row(benchmark='6.1234')))
        dry = self._import()
        self.assertFalse(dry['applied'])
        self.assertEqual(self.repo.list(), [])
        actual = self._import(True)
        self.assertTrue(actual['applied'])
        self.assertTrue(Path(actual['backup']).is_file())
        saved = self.repo.load(actual['sessions'][0]['session_id'])
        self.assertEqual(saved['session']['date'], '2030-10-01')
        self.assertEqual(saved['approved_cps']['ANZ']['quotes'][0]['net_premium'], '7.123456789')
        head = saved['active_revision_id']
        retry = self._import(True)
        self.assertEqual(retry['actions']['no_change'], 1)
        self.assertEqual(self.repo.load(actual['sessions'][0]['session_id'])['active_revision_id'], head)
        with closing(sqlite3.connect(actual['backup'])) as db:
            self.assertEqual(db.execute('SELECT count(*) FROM rfq_sessions').fetchone()[0], 0)

    def test_late_failure_rolls_back_all_rounds(self):
        self._write(synthetic_text(synthetic_row(), synthetic_row(clip='2', sent='01:20:00', arrived='01:21:00')))
        original = self.repo._append_revision
        calls = []
        def failing(repo, *args, **kwargs):
            calls.append(1)
            if len(calls) == 2:
                raise ValueError('SYNTHETIC injected failure')
            return original(*args, **kwargs)
        with patch.object(SQLiteSessionRepository, '_append_revision', failing):
            with self.assertRaisesRegex(ValueError, 'injected'):
                self._import(True)
        self.assertEqual(self.repo.list(), [])

    def test_existing_basket_is_revised_and_unrelated_evidence_preserved(self):
        text = synthetic_text(synthetic_row())
        rows = parse_manual_records(text, year=2030)
        payload = plan_import(rows, {}, source_sha256='synthetic', reviewed_at='2030-10-03T10:00:00+08:00')[0]['payload']
        payload['session'].pop('manual_price_import')
        payload['approved_cps']['CITI'] = deepcopy(payload['approved_cps']['ANZ'])
        payload['approved_cps']['CITI']['cp_name'] = 'CITI'
        self.repo.save(payload['session'], payload['approved_cps'])
        before = self.repo.load(payload['session']['session_id'])
        self._write(text)
        report = self._import(True)
        after = self.repo.load(payload['session']['session_id'])
        self.assertEqual(report['actions']['revision'], 1)
        self.assertEqual(after['approved_cps']['CITI'], before['approved_cps']['CITI'])
        self.assertEqual(len(self.repo.list()), 1)
        self.assertNotEqual(before['active_revision_id'], after['active_revision_id'])


if __name__ == '__main__':
    unittest.main()
