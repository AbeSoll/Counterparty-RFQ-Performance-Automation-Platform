"""Check extraction against hand-checked source values, never feed the oracle to the parser."""
from decimal import Decimal
import json
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).parent))
from test_flexible_rfq_contextual_responses import request
from test_flexible_rfq_23_sept import load_23_sept_session
from rfq_platform.application.response_corpus import read_response_blocks
from rfq_platform.application.flexible_quotes import extract_quotes
from rfq_platform.domain.structures import preset_months
from rfq_platform.application.flexible_comparison import calculate_flexible_summary
from rfq_platform.application.flexible_excel import populate_flexible_sheet
import openpyxl

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / 'data/rfq-data-collection/1-Oct.txt'
ORACLE = ROOT / 'tests/fixtures/flexible_rfq/1-oct-expected.json'


class TextCollectionTests(unittest.TestCase):
    def test_text_headings_and_source_coordinates(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / 'responses.txt'
            path.write_text('Natixis: \n\n16:00:00 Q127 72/62 2\n\nMLI:\nSHAWN CHIN\n', encoding='utf-8')
            blocks = read_response_blocks(path)
            self.assertEqual([b['counterparty_label'] for b in blocks], ['Natixis', 'MLI'])
            self.assertEqual([b['source_line'] for b in blocks], [1, 5])
            self.assertTrue(all(len(b['source_sha256']) == 64 for b in blocks))
            self.assertIn('SHAWN CHIN', blocks[1]['raw_source'])


@unittest.skipUnless(SOURCE.is_file(), 'Optional response corpus absent; use --response-corpus')
class OctoberCorpusTests(unittest.TestCase):
    def test_first_response_and_structure_mean_are_distinct_and_export_matches(self):
        session = request()
        session.update(rfq_t='16:36:00', counterparties=['MSCG', 'SCBB/S'])
        blocks = {b['counterparty_label']: b['text'] for b in read_response_blocks(SOURCE)}
        approved = {}
        for cp, source_cp in (('MSCG', 'MSCG'), ('SCBB/S', 'SCB')):
            candidates = extract_quotes(blocks[source_cp], session)['candidates']
            approved[cp] = {'first_quoted_at': min(c['quoted_at'] for c in candidates),
                            'quotes': [dict(c['values'], structure_id=c['structure_id'],
                                            quoted_at=c['quoted_at']) for c in candidates]}
        summary = calculate_flexible_summary(session, approved)
        summaries = {c['cp_name']: c for c in summary['cp_summaries']}
        wb = openpyxl.Workbook()
        ws = wb.active
        populate_flexible_sheet(ws, session, approved)
        for index, (cp, first, mean) in enumerate((('MSCG', 156, 232.5), ('SCBB/S', 355, 446))):
            rows = [17 + k * 15 + index for k in range(6)]
            gaps = [(ws.cell(r, 18).value - ws.cell(r, 17).value).total_seconds() for r in rows]
            self.assertEqual(min(gaps), first)
            self.assertEqual(sum(gaps) / len(gaps), mean)
            # Retain the full structure mean for ranking; round only its text.
            self.assertEqual(summaries[cp]['responsiveness_sec'], mean)
        wb.close()

    def test_all_seven_cp_blocks_values_and_timestamps(self):
        oracle = json.loads(ORACLE.read_text(encoding='utf-8'))
        blocks = {b['counterparty_label']: b['text'] for b in read_response_blocks(SOURCE)}
        self.assertEqual(len(blocks), 7)
        for size in ('six', 'sixteen'):
            for cp, expected in oracle[size+'_structure_quotes'].items():
                with self.subTest(cp=cp):
                    session = request() if size == 'six' else load_23_sept_session()
                    session.update(date='2026-10-01', rfq_t='16:00:00')
                    result = extract_quotes(blocks[cp], session)
                    self.assertEqual(len(result['candidates']), 6 if size == 'six' else 16)
                    self.assertEqual(result['missing_structure_ids'], [])
                    self.assertEqual(len({q['candidate_id'] for q in result['candidates']}), len(result['candidates']))
                    periods = {p['period_id']: p for p in session['delivery_periods']}
                    for q in result['candidates']:
                        self.assertFalse(q['conflict'])
                        self.assertEqual(q['mapping_status'], 'matched')
                        structure = next(s for s in session['requested_structures'] if s['structure_id'] == q['structure_id'])
                        months = periods[structure['period_id']]['delivery_months']
                        index = next(i for i, label in enumerate(oracle[size+'_structure_periods']) if list(preset_months(label)) == months)
                        pair = q['buy_put_strike']+'/'+q['sell_put_strike']
                        for field in ('net_premium', 'buy_leg_premium', 'sell_leg_premium', 'effective_net', 'unlabelled_price'):
                            actual = q.get(field) if field in ('effective_net', 'unlabelled_price') else q['values'][field]
                            value = expected[field][pair][index] if field in expected else (expected.get('net_premium', {}).get(pair, [None]*len(months))[index] if field == 'effective_net' else None)
                            self.assertEqual(Decimal(actual) if actual is not None else None, Decimal(value) if value is not None else None, (cp, pair, field))
                        swap = expected.get('swap_ref', [None]*4)[index]
                        self.assertEqual(Decimal(q['values']['swap_ref']) if q['values']['swap_ref'] else None, Decimal(swap) if swap else None)
                        clock = expected['quoted_clock_by_pair'][pair][index] if 'quoted_clock_by_pair' in expected else expected['quoted_clock'][index]
                        self.assertEqual(q['quoted_at'][11:19] if q['quoted_at'] else None, clock)
                    self.assertEqual(result['coverage']['direct_count'], len(result['candidates']))
