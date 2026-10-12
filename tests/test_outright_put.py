"""Synthetic outright contracts; never operational quotes or Bloomberg mappings."""
from copy import deepcopy
from contextlib import closing
from decimal import Decimal
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

import openpyxl
from database import SQLiteSessionRepository
from flexible_rfq_helpers import flexible_example
from rfq_platform.domain.structures import OUTRIGHT_PUT, requested_structure, validate_request, structure_quote_values
from rfq_platform.application.structure_composer import build_structure_matrix, normalize_configuration
from rfq_platform.application.flexible_quotes import extract_quotes, manual_quote_draft, approve_quotes
from rfq_platform.application.flexible_benchmarks import reviewed_exact_benchmarks, create_exact_job
from rfq_platform.application.flexible_comparison import compare_structure
from rfq_platform.application.flexible_history import flexible_history
from rfq_platform.application.flexible_excel import populate_flexible_sheet
from rfq_platform.infrastructure import structure_storage


def request():
    return dict(session_id='20301010-01', date='2030-10-10', exercise_sequence=1,
        structure_schema_version=2, rfq_t='23:50:00', commodity='Brent (CO1)', benchmarks=[],
        delivery_periods=[dict(period_id='jan', label='Jan31', delivery_months=['2031-01'], monthly_quantities_bbl=['25000'])],
        requested_structures=[dict(structure_id='put', period_id='jan', product=OUTRIGHT_PUT,
            buy_put_strike='72', sell_put_strike=None, quote_basis='WHOLE_PERIOD_APO', settlement_convention='SINGLE_PERIOD'),
            dict(structure_id='spread', period_id='jan', buy_put_strike='72', sell_put_strike='62',
            quote_basis='WHOLE_PERIOD_APO', settlement_convention='SINGLE_PERIOD')])


class OutrightPutTests(unittest.TestCase):
    def test_configuration_has_no_fake_strike_or_width_and_exact_keys_differ(self):
        session = request()
        rows = build_structure_matrix(session['delivery_periods'], [dict(product=OUTRIGHT_PUT, buy_put_strike='72')])
        self.assertIsNone(rows[0]['sell_put_strike'])
        body = {k: v for k, v in session.items() if k not in ('session_id', 'exercise_sequence', 'benchmarks')}
        configured = normalize_configuration(body, session['session_id'], 1)
        periods, structures = validate_request(configured['delivery_periods'], configured['requested_structures'])
        put = next(s for s in structures if s.product == OUTRIGHT_PUT)
        spread = next(s for s in structures if s.product != OUTRIGHT_PUT)
        self.assertIsNone(put.width)
        self.assertEqual(put.strike_label, '72 Put')
        self.assertNotEqual(put.economic_key(periods[0]), spread.economic_key(periods[0]))
        for invalid in ('0', '62'):
            with self.assertRaises(ValueError):
                requested_structure(dict(session['requested_structures'][0], sell_put_strike=invalid))

    def test_explicit_parser_and_review_do_not_derive_sold_leg(self):
        session = request()
        parsed = extract_quotes('00:10:00\nJan31 72 put 1.234567890123456789', session)
        put = next(c for c in parsed['candidates'] if c['structure_id'] == 'put')
        self.assertEqual(put['effective_net'], '1.234567890123456789')
        self.assertIsNone(put['values']['sell_leg_premium'])
        self.assertEqual(put['quoted_at'], '2030-10-11T00:10:00+08:00')
        # Individual puts may also be evidence for a spread; an incomplete spread
        # never becomes an approved direct quote or matches the outright.
        self.assertTrue(all(c['effective_net'] is None for c in parsed['candidates'] if c['structure_id'] == 'spread'))

    def approval(self):
        session = request()
        draft = dict(result=manual_quote_draft(session), entry_mode='manual', raw_text='', parsed_at='2030-10-11T00:20:00+08:00',
            received_at='2030-10-11T00:10:00+08:00', cp_name='ANZ', rfq_a='00:10:00', base_revision_id='fixture')
        response = approve_quotes(draft, dict(terms_confirmed=True, selections=[dict(structure_id='put',
            values=dict(net_premium='1.234567890123456789'), quoted_at='00:10:00', change_confirmed=True)]),
            session, None, reviewer='fixture', reviewed_at=draft['parsed_at'])
        return session, response

    def test_manual_approval_sqlite_round_trip_and_exact_precision(self):
        session, response = self.approval()
        with tempfile.TemporaryDirectory() as folder:
            repo = SQLiteSessionRepository(Path(folder) / 'fixture.db', enable_flexible_structures=True)
            repo.save(session, {'ANZ': response})
            loaded = repo.load(session['session_id'])
            quote = loaded['approved_cps']['ANZ']['quotes'][0]
            self.assertEqual(quote['net_premium'], '1.234567890123456789')
            self.assertIsNone(quote['sell_leg_premium'])
            with repo._connection() as db:
                row = db.execute("SELECT sell_put_strike,width FROM revision_exact_structures WHERE structure_id='put'").fetchone()
                self.assertEqual(tuple(row), (None, None))
                self.assertEqual(db.execute('PRAGMA foreign_key_check').fetchall(), [])
                self.assertEqual(db.execute('PRAGMA integrity_check').fetchone()[0], 'ok')

    def test_manual_benchmark_live_history_pairwise_and_excel(self):
        session, response = self.approval()
        session['benchmarks'] = reviewed_exact_benchmarks(session, dict(benchmarks=[dict(structure_id='put',
            net_premium='1.1', valuation_at='00:10:00')]), None, reviewer='fixture', reviewed_at='2030-10-11T00:20:00+08:00')
        peer = deepcopy(response)
        peer['cp_name'] = 'JPM'
        peer['quotes'][0]['net_premium'] = '1.334567890123456789'
        peer['quotes'][0]['quoted_at'] = '2030-10-11T00:15:00+08:00'
        periods, structures = validate_request(session['delivery_periods'], session['requested_structures'])
        put = next(s for s in structures if s.structure_id == 'put')
        result = compare_structure(put, periods[0], {'ANZ': response, 'JPM': peer}, session['benchmarks'][0])
        self.assertEqual(result['best_net'], '1.234567890123456789')
        data = flexible_history({'rfq': dict(session=session, approved_cps={'ANZ': response, 'JPM': peer})})
        pair = data['pairwise']['ANZ']['JPM']
        self.assertEqual(pair['matched_quote_count'], 1)
        self.assertAlmostEqual(pair['mean_advantage'], -.1)
        evidence = pair['evidence'][0]
        self.assertEqual(evidence['time_gap_seconds'], 300)
        self.assertEqual(pair['quote_time_difference_convention'], 'A_MINUS_B')
        self.assertEqual(evidence['quote_time_difference_seconds'], -300)
        self.assertEqual(evidence['structure_labels'], ['Jan31 · 72 Put'])
        self.assertEqual(evidence['matched_quotes'][0]['a']['premium'], '1.234567890123456789')
        peer['quotes'] = [dict(response['quotes'][0], structure_id='spread')]
        no_overlap = flexible_history({'rfq': dict(session=session, approved_cps={'ANZ': response, 'JPM': peer})})
        self.assertEqual(no_overlap['pairwise']['ANZ']['JPM']['shared_sessions'], 0)
        ws = openpyxl.Workbook().active
        populate_flexible_sheet(ws, session, {'ANZ': response})
        self.assertEqual(ws['H17'].value, '72 Put')
        self.assertIn('N17', ws['T17'].value)
        with self.assertRaisesRegex(ValueError, 'not calibrated'):
            create_exact_job(session, dict(session_id=session['session_id'], expected_revision_id='fixture', expected_row_version=1), ['put'])

    def test_outright_disallows_sell_leg_and_disagreeing_premiums(self):
        put = requested_structure(request()['requested_structures'][0])
        for row in [dict(net_premium='1', sell_leg_premium='0'), dict(net_premium='1', lower_volume_pct='50'),
                    dict(net_premium='1', buy_leg_premium='1.01')]:
            with self.assertRaises(ValueError):
                structure_quote_values(row, put, derive=True)

    def test_schema9_migration_preserves_spreads_hashes_and_backup(self):
        def old_table(db, name='revision_exact_structures'):
            db.execute(f'''CREATE TABLE {name} (
                revision_id TEXT NOT NULL, structure_id TEXT NOT NULL, period_id TEXT NOT NULL,
                economic_key TEXT NOT NULL, buy_put_strike TEXT NOT NULL, sell_put_strike TEXT NOT NULL,
                width TEXT NOT NULL, payload_json TEXT NOT NULL,
                PRIMARY KEY(revision_id,structure_id), UNIQUE(revision_id,economic_key),
                FOREIGN KEY(revision_id,period_id) REFERENCES revision_delivery_periods(revision_id,period_id))''')
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'fixture.db'
            with patch.object(structure_storage, '_create_structure_table', old_table), patch.object(structure_storage, 'SCHEMA_VERSION', 9), patch('revision_store.SCHEMA_VERSION', 9):
                repo = SQLiteSessionRepository(path, enable_flexible_structures=True)
                session, responses = flexible_example()
                repo.save(session, responses)
                before = repo.load(session['session_id'])
                with repo._connection() as db:
                    rows = [tuple(r) for r in db.execute('SELECT * FROM revision_exact_structures')]
            # Failure after DDL/copy must roll back atomically to schema 9.
            with patch.object(structure_storage, '_freeze_table', side_effect=RuntimeError('fixture failure')):
                with self.assertRaisesRegex(RuntimeError, 'fixture failure'):
                    SQLiteSessionRepository(path, enable_flexible_structures=True)
            with closing(sqlite3.connect(path)) as db:
                self.assertEqual(db.execute("SELECT value FROM schema_metadata WHERE key='schema_version'").fetchone()[0], '9')
                self.assertEqual([tuple(r) for r in db.execute('SELECT * FROM revision_exact_structures')], rows)
                self.assertEqual(db.execute("SELECT name FROM sqlite_master WHERE name='revision_exact_structures_v10'").fetchall(), [])
            migrated = SQLiteSessionRepository(path, enable_flexible_structures=True)
            self.assertEqual(migrated.load(session['session_id']), before)
            with migrated._connection() as db:
                self.assertEqual([tuple(r) for r in db.execute('SELECT * FROM revision_exact_structures')], rows)
                self.assertEqual(db.execute('PRAGMA foreign_key_check').fetchall(), [])
                self.assertEqual(db.execute('PRAGMA integrity_check').fetchone()[0], 'ok')
            backup = next((Path(folder) / 'migration-backups').glob('schema-9-flexible-*.db'))
            with closing(sqlite3.connect(backup)) as db:
                self.assertEqual(db.execute("SELECT value FROM schema_metadata WHERE key='schema_version'").fetchone()[0], '9')
            with patch('rfq_platform.infrastructure.schema.SCHEMA_VERSION', 9), self.assertRaisesRegex(ValueError, 'newer'):
                SQLiteSessionRepository(path)
