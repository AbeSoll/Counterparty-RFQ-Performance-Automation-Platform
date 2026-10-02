"""Regressions and generated invariants from the 2 October corpus audit."""
from contextlib import redirect_stdout
from decimal import Decimal
from io import StringIO
from itertools import permutations
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from cp_parser import CPParserFactory, ParseContext
from cp_parser.contextual_blocks import parse_inline_reference_quotes
from cp_parser.universal_parser import UniversalAdaptiveParser
from rfq_platform.application.flexible_quotes import extract_quotes
from rfq_platform.application.response_corpus import read_response_blocks
from rfq_platform.domain.structures import preset_months
from scripts.audit_rfq_corpus import main
from test_flexible_rfq_23_sept import load_23_sept_session

ROOT = Path(__file__).resolve().parents[1]


class ParserAuditRegressions(unittest.TestCase):
    def test_cli_discovers_txt_and_markdown_and_explicit_txt(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / 'sample.md').write_text('|CP_A: 17:00:00|', encoding='utf-8')
            (root / 'sample.TXT').write_text('MLI:\n87/80 p/s\ncal27 .../3.78', encoding='utf-8')
            (root / 'ignore.json').write_text('{}', encoding='utf-8')
            for extra, expected in [([], {'sample.md', 'sample.TXT'}),
                                    (['--files', 'sample.TXT'], {'sample.TXT'})]:
                output = StringIO()
                with patch('sys.argv', ['audit', '--folder', directory, *extra]), redirect_stdout(output):
                    main()
                self.assertEqual({f['file'] for f in json.loads(output.getvalue())['files']}, expected)

    def test_explicit_slash_strikes_preserve_both_bands(self):
        quotes = UniversalAdaptiveParser()._parse_dynamic_table('Jan27 82.50/77.50 & 72.50 2.63 & 4.52')
        self.assertEqual([(q.band, q.atm_strike, q.lower_strike, q.premium) for q in quotes],
                         [('-5', 82.5, 77.5, 2.63), ('-10', 82.5, 72.5, 4.52)])

    def test_reversed_strike_columns_and_slash_rows(self):
        for raw in ['Jan27 80.6 75.6 80.6 2.65\nJan27 80.6 70.6 80.6 4.72',
                    'Jan27 80.6 80.6/75.6 2.65\nJan27 80.6 80.6/70.6 4.72']:
            quotes = UniversalAdaptiveParser()._parse_dynamic_table(raw)
            self.assertEqual([(q.band, q.premium) for q in quotes], [('-5', 2.65), ('-10', 4.72)])

    def test_multi_tenor_prose_uses_each_own_reference(self):
        raw = ('jan27 74/64 4.5 offer, feb27 74/64 4.56 offer, mar27 73/63 4.39 offer\n'
               'refs jan27 74.27, feb27 73.81, mar27 73.4')
        self.assertEqual(UniversalAdaptiveParser()._parse_dynamic_table(raw), [])
        quotes = parse_inline_reference_quotes(raw, ['Jan27', 'Feb27', 'Mar27'])
        self.assertEqual([(q.tenor, q.premium, q.swap_ref) for q in quotes],
                         [('Jan27', 4.5, 74.27), ('Feb27', 4.56, 73.81), ('Mar27', 4.39, 73.4)])

    def test_provenance_only_difference_is_visible_without_price_conflict(self):
        result = CPParserFactory().parse('CIMB', 'Swap Ref +5 OTM +10 OTM\nJan27 80 2 4',
                                        context=ParseContext(active_tenors=['Jan27'], active_bands=['-5', '-10']))
        self.assertTrue(result.diagnostics['provenance_disagreements'])
        self.assertFalse(result.diagnostics['candidate_disagreements'])
        self.assertNotIn('Conflicting parser interpretations require review', result.parse_errors)

    def test_different_actual_prices_still_require_review(self):
        result = CPParserFactory().parse('CIMB', 'Jan27 80 2 4\nJan27 80 3 4',
                                        context=ParseContext(active_tenors=['Jan27'], active_bands=['-5', '-10']))
        self.assertTrue(result.diagnostics['conflicts'] or result.diagnostics['candidate_conflicts'])
        self.assertTrue(any('review' in e.lower() for e in result.parse_errors))

    @unittest.skipUnless((ROOT / 'data/rfq-data-collection/6-Aug.md').exists(), 'Optional real corpus')
    def test_all_august_known_senders_keep_eight_candidates_without_false_conflicts(self):
        count = 0
        for file, date in [('6-Aug.md', '2026-08-06'), ('11-Aug.md', '2026-08-11'), ('24-Aug.md', '2026-08-24')]:
            for block in read_response_blocks(ROOT / 'data/rfq-data-collection' / file):
                if block['counterparty_label'] is None:
                    continue
                with self.subTest(file=file, cp=block['counterparty_label']):
                    result = CPParserFactory().parse(block['counterparty_label'], block['text'], context=ParseContext(rfq_date=date))
                    self.assertEqual(len(result.quotes), 8)
                    self.assertFalse(result.parse_errors)
                    count += 1
        self.assertEqual(count, 42)


class GeneratedFormatInvariants(unittest.TestCase):
    def test_mixed_tenors_columns_whitespace_and_case_preserve_exact_values(self):
        labels = [f'{m}27' for m in ('Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec')]
        labels += ["Q1'27", "Q2'27", "Q3'27", "Q4'27", "1H'27", "2H'27", "Cal'27"]
        pairs = [('72', '62'), ('72', '65'), ('87', '80')]
        session = load_23_sept_session()
        session['delivery_periods'] = [dict(period_id=f'p{i}', label=label, delivery_months=list(preset_months(label))) for i, label in enumerate(labels)]
        session['requested_structures'] = [dict(structure_id=f's{i}_{j}', period_id=f'p{i}', buy_put_strike=b, sell_put_strike=s)
                                          for i in range(len(labels)) for j, (b, s) in enumerate(pairs)]
        expected = {f's{i}_{j}': Decimal('1.2345') + Decimal(i)/100 + Decimal(j)/10
                    for i in range(len(labels)) for j in range(len(pairs))}
        for order in permutations(range(3)):
            for sep in (' ', '   ', '\t'):
                for reverse in (False, True):
                    indices = list(range(len(labels)))[::(-1 if reverse else 1)]
                    raw = sep.join(['Tenor', 'Swap', 'Ref', *[('/'.join(pairs[j])) for j in order]]) + '\n'
                    raw += '\n'.join(sep.join([labels[i].lower() if reverse else labels[i], '90',
                                                *[str(expected[f's{i}_{j}']) for j in order]]) for i in indices)
                    with self.subTest(order=order, sep=repr(sep), reverse=reverse):
                        result = extract_quotes(raw, session)
                        self.assertEqual({q['structure_id']: Decimal(q['effective_net']) for q in result['candidates']}, expected)
                        self.assertFalse(any(q['conflict'] for q in result['candidates']))

    def test_shorthand_does_not_guess_two_sided_prices_or_unrequested_strikes(self):
        session = load_23_sept_session()
        for raw in ["72/62 p/s\nQ1'27 1.2/1.3", "72/62 p/s\nQ1'27 .../1.3/1.4",
                    "72/62 p/s\nQ1'27 .../1.3 bid", "Q1'27 .../1.3"]:
            with self.subTest(raw=raw):
                result = extract_quotes(raw, session)
                self.assertEqual(result['coverage']['direct_count'], 0)
        result = extract_quotes("91/81 p/s\nQ1'27 .../1.3", session)
        self.assertFalse(any(q['mapping_status'] == 'matched' for q in result['candidates']))
