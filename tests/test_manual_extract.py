"""Manual extraction proof using disposable, entirely synthetic workbooks."""
from datetime import date, datetime, time
from pathlib import Path
import shutil
import sqlite3
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch
import zipfile

import openpyxl

from workbook_import.manual_extract import _REASONS, _literal, extract_manual_workbook
from workbook_import.models import CONTRACT_VERSION, ImportFailure, Limits


HEADERS = ['Clip', 'Dealer', 'Date', 'Strike', 'Tenor', 'Volume/Mo', 'Prem',
           'Strike', 'Prem', 'Swap', 'Time', 'CP', 'Prem.Init', 'Prem.Fin',
           'Swap', 'Type', 'RFQ.T', 'RFQ.A']


def synthetic_row(**changes):
    values = ['1', 'SYNTHETIC ONLY', date(2030, 10, 1), None, 'Jan-31', '12k',
              None, '40/30', '6.123456789', '55', time(23, 58), 'ANZ',
              '7.234567891', '7.123456789', 'NA', 'Indic', time(23, 57), time(0, 3)]
    for col, value in changes.items():
        values[openpyxl.utils.column_index_from_string(col) - 1] = value
    return values


class ManualExtractTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.path = self.root / 'synthetic.xlsx'

    def workbook(self, rows=None, *, header_row=17, extra_sheet=False):
        wb = openpyxl.Workbook()
        ws = wb.active
        ws.title = 'SYNTHETIC'
        ws.cell(1, 1, 'SYNTHETIC TEST FIXTURE ONLY')
        for col, value in enumerate(HEADERS, 1):
            ws.cell(header_row, col, value)
        for n, values in enumerate(rows if rows is not None else [synthetic_row()], header_row + 1):
            for col, value in enumerate(values, 1):
                ws.cell(n, col, value)
        if extra_sheet:
            wb.create_sheet('REFERENCE')['A1'] = 'SYNTHETIC REFERENCE'
        return wb

    def extract(self, wb=None, **kwargs):
        wb = wb if wb is not None else self.workbook()
        wb.save(self.path)
        wb.close()
        return extract_manual_workbook(self.path, **kwargs)

    def assert_invalid_row(self, wb, row=18):
        with self.assertRaises(ImportFailure) as caught:
            self.extract(wb)
        self.assertEqual(caught.exception.code, 'INVALID_MANUAL_RECORD')
        # Generic wording, optionally followed by one fixed, value-free cause; never a supplied value.
        allowed = {f'Manual record requires confirmed literal inputs (row {row}).'}
        allowed |= {f'Manual record requires confirmed literal inputs (row {row}): {text}.' for _, text in _REASONS}
        allowed.add(f'Manual record requires confirmed literal inputs (row {row}): Row has Dealer/Date/Tenor details '
                    'but no Clip number (add the Clip number or clear them).')
        self.assertIn(str(caught.exception), allowed)
        self.assertTrue(caught.exception.__suppress_context__)
        return caught.exception

    def test_sole_sheet_original_row_17_header_and_complete_contract(self):
        result = self.extract()
        self.assertEqual(result['contract_version'], CONTRACT_VERSION)
        self.assertEqual(result['adapter_version'], 'manual-quote-log-v1')
        self.assertEqual(result['mode'], 'manual_log')
        self.assertEqual(result['sheets'], [{'name': 'SYNTHETIC', 'type': 'manual_log'}])
        self.assertFalse(result['can_commit'])
        candidate, = result['candidates']
        self.assertRegex(candidate['candidate_id'], r'^[0-9a-f]{64}$')
        self.assertEqual(candidate['status'], 'ready')
        self.assertEqual(candidate['sheet_name'], 'SYNTHETIC')
        self.assertEqual(candidate['records'], 1)
        self.assertEqual(candidate['source_rows'], [18])
        self.assertEqual(candidate['snapshot'], {
            'date': '2030-10-01', 'context': {'commodity': 'Brent (CO1)'},
            'sent_at': {'value': '2030-10-01T23:57:00+08:00'},
            'structures': [], 'responses': [], 'benchmarks': [], 'insights': [],
        })
        self.assertEqual(candidate['findings'], [])
        self.assertEqual(candidate['provenance'], {})
        self.assertEqual(candidate['field_sources'], {})
        record, = candidate['manual_records']
        self.assertEqual((record['source_line'], record['workbook_row']), (18, 18))
        self.assertEqual(record['quantity'], '12000')
        self.assertEqual(record['premium_final'], '7.123456789')
        self.assertEqual(record['premium_initial'], '7.234567891')
        self.assertEqual(record['bbg_premium'], '6.123456789')
        self.assertIsNone(record['swap_ref'])
        self.assertEqual(record['original_record']['premium_final'], '7.123456789')
        self.assertNotIn('response_seconds', record)
        self.assertNotIn('rank', record)

    def test_multi_sheet_requires_explicit_selection(self):
        with self.assertRaises(ImportFailure) as caught:
            self.extract(self.workbook(extra_sheet=True))
        self.assertEqual(caught.exception.code, 'SHEET_SELECTION_REQUIRED')
        result = extract_manual_workbook(self.path, sheet_name='SYNTHETIC')
        self.assertEqual(result['sheets'], [{'name': 'SYNTHETIC', 'type': 'manual_log'},
                                          {'name': 'REFERENCE', 'type': 'reference'}])
        for name, code in [('ABSENT PRIVATE NAME', 'INVALID_SHEET_SELECTION'),
                           ('REFERENCE', 'INVALID_MANUAL_LAYOUT')]:
            with self.subTest(name=name), self.assertRaises(ImportFailure) as caught:
                extract_manual_workbook(self.path, sheet_name=name)
            self.assertEqual(caught.exception.code, code)
            self.assertNotIn(name, str(caught.exception))

    def test_header_is_strict_and_limited_to_first_100_rows(self):
        self.assertEqual(len(self.extract(self.workbook(header_row=100))['candidates']), 1)
        for col in ('A', 'E', 'L', 'Q', 'R'):
            with self.subTest(col=col):
                wb = self.workbook()
                wb.active[f'{col}17'] = 'WRONG SYNTHETIC HEADER'
                with self.assertRaises(ImportFailure) as caught:
                    self.extract(wb)
                self.assertEqual(caught.exception.code, 'INVALID_MANUAL_LAYOUT')
        with self.assertRaises(ImportFailure):
            self.extract(self.workbook(header_row=101))

    def test_inheritance_preserves_complete_physical_row_evidence(self):
        child = [None] * 11 + synthetic_row(L='CITI', Q=time(23, 58), R=time(0, 4))[11:]
        wb = self.workbook([synthetic_row(), [None] * 18, child])
        for col in range(1, 12):
            wb.active.merge_cells(start_row=18, start_column=col, end_row=20, end_column=col)
        candidate, = self.extract(wb)['candidates']
        self.assertEqual(candidate['source_rows'], [18, 20])
        self.assertEqual(candidate['records'], 2)
        child = candidate['manual_records'][1]
        self.assertEqual((child['source_line'], child['workbook_row']), (20, 20))
        self.assertEqual(child['original_record']['strikes'], '40/30')
        self.assertEqual(child['business_date'], '2030-10-01')
        self.assertEqual(child['cp'], 'CITI')

    def test_multiple_clips_join_only_through_exact_shared_cp_request(self):
        rows = [synthetic_row(), synthetic_row(A='2', E='Q1-31'),
                synthetic_row(A='3', Q=time(1, 15), R=time(1, 16)),
                synthetic_row(A='4', L='CITI')]
        candidates = self.extract(self.workbook(rows))['candidates']
        self.assertEqual([c['source_rows'] for c in candidates], [[18, 19], [21], [20]])
        self.assertEqual(len({c['candidate_id'] for c in candidates}), 3)

    def test_clock_only_date_and_year_crossover_and_exclusive_cutoff(self):
        cases = [
            (date(2030, 10, 1), time(23, 57), time(0, 3), '2030-10-01', '2030-10-02'),
            (date(2030, 12, 31), time(1, 10), time(1, 12), '2031-01-01', '2031-01-01'),
            (date(2030, 10, 1), time(5), time(5, 3), '2030-10-01', '2030-10-01'),
        ]
        for day, sent, arrived, sent_day, arrived_day in cases:
            with self.subTest(day=day, sent=sent):
                r = self.extract(self.workbook([synthetic_row(C=day, Q=sent, R=arrived)]))['candidates'][0]['manual_records'][0]
                self.assertEqual(r['business_date'], day.isoformat())
                self.assertEqual(r['requested_at'][:10], sent_day)
                self.assertEqual(r['quoted_at'][:10], arrived_day)

    def test_each_row_confirms_its_own_year_and_accepts_explicit_date_forms(self):
        rows = [synthetic_row(C='2030-12-31'),
                synthetic_row(C='01/01/2031', Q='01:10', R='01:12'),
                synthetic_row(C=datetime(2032, 1, 1), Q='05:00', R='05:03')]
        candidates = self.extract(self.workbook(rows))['candidates']
        self.assertEqual([c['snapshot']['date'] for c in candidates], ['2030-12-31', '2031-01-01', '2032-01-01'])
        self.assertEqual(candidates[1]['manual_records'][0]['requested_at'], '2031-01-02T01:10:00+08:00')

    def test_explicit_timestamp_dates_are_unchanged(self):
        for sent, arrived in [(datetime(2030, 10, 1, 1, 10), datetime(2030, 10, 1, 1, 12)),
                              ('01/10/2030 01:10', '01/10/2030 01:12'),
                              ('2030-10-01T01:10:00+08:00', '2030-10-01T01:12:00+08:00')]:
            with self.subTest(sent=sent):
                row = self.extract(self.workbook([synthetic_row(Q=sent, R=arrived)]))['candidates'][0]['manual_records'][0]
                self.assertEqual(row['requested_at'], '2030-10-01T01:10:00+08:00')
                self.assertEqual(row['quoted_at'], '2030-10-01T01:12:00+08:00')
                self.assertEqual(row['request_time_basis'], 'explicit_source_datetime_MYT')

    def test_formulas_rejected_in_every_consumed_column(self):
        for col in 'ABCDEFGHIJKLMNOPQR':
            with self.subTest(col=col):
                self.assert_invalid_row(self.workbook([synthetic_row(**{col: '=1+1'})]))
        wb = self.workbook([synthetic_row()])
        wb.active['B18'] = '=SYNTHETIC_PRIVATE_FORMULA()'
        wb.active['B18'].data_type = 's'
        self.assert_invalid_row(wb)

    def test_context_only_formula_is_rejected_when_inherited(self):
        context = synthetic_row(B='=SYNTHETIC_PRIVATE_FORMULA()')[:11] + [None] * 7
        child = [None] * 11 + synthetic_row()[11:]
        self.assert_invalid_row(self.workbook([context, child]), row=19)

    def test_invalid_or_missing_raw_fields_are_private_generic_failures(self):
        for change in [dict(L='SYNTHETIC UNKNOWN CP'), dict(C='01-Oct'), dict(C='2030-02-30'),
                       dict(C='10/01/30'), dict(C=46200), dict(C=None), dict(F='-12k'),
                       dict(M='-7.123456789'), dict(N='PRIVATE PREMIUM'), dict(H='30/40'),
                       dict(Q='not a time'), dict(R='not a time'), dict(K='not a time'), dict(N=None), dict(L=None),
                       dict(Q='07:01', R='07:00'), dict(P='UNKNOWN TYPE')]:
            with self.subTest(change=change):
                self.assert_invalid_row(self.workbook([synthetic_row(**change)]))
        self.assert_invalid_row(self.workbook([[None] * 11 + synthetic_row()[11:]]))
        child = [None] * 11 + synthetic_row(L='CITI')[11:]
        child[4] = 'Q1-31'
        self.assert_invalid_row(self.workbook([synthetic_row(), child]), row=19)

    def test_tab_and_line_injection_rejected_before_text_parser(self):
        for sep in ('\t', '\n', '\r', '\x85', '\u2028', '\u2029'):
            with self.subTest(sep=repr(sep)):
                self.assert_invalid_row(self.workbook([synthetic_row(B='SYNTHETIC' + sep + 'PRIVATE')]))

    def test_xml_illegal_line_separators_are_rejected_as_literals(self):
        for sep in ('\v', '\f', '\x1c', '\x1d', '\x1e'):
            with self.subTest(sep=repr(sep)):
                cell = SimpleNamespace(value='SYNTHETIC' + sep + 'PRIVATE', data_type='s')
                with self.assertRaises(ImportFailure) as caught:
                    _literal(cell, 18)
                self.assertEqual(caught.exception.code, 'INVALID_MANUAL_RECORD')
                self.assertEqual(str(caught.exception), 'Manual record requires confirmed literal inputs (row 18).')
                self.assertTrue(caught.exception.__suppress_context__)

    def test_canonical_aliases_are_accepted_and_order_is_not_reinterpreted(self):
        record = self.extract(self.workbook([synthetic_row(L='CITIBANK', P='Order')]))['candidates'][0]['manual_records'][0]
        self.assertEqual(record['cp'], 'CITI')
        self.assertEqual(record['quote_type'], 'Order')
        self.assertEqual(record['premium_final'], '7.123456789')

    def test_cp_records_before_header_or_after_footer_are_not_discarded(self):
        wb = self.workbook()
        for col, value in enumerate(synthetic_row(), 1):
            wb.active.cell(4, col, value)
        self.assert_invalid_row(wb, row=4)
        wb = self.workbook([synthetic_row(), [None] * 18,
                            ['SYNTHETIC FOOTER'] + [None] * 17,
                            [None] * 11 + synthetic_row(L='CITI')[11:]])
        self.assert_invalid_row(wb, row=21)
        result = self.extract(self.workbook([synthetic_row(), [None] * 18, synthetic_row(A='2', E='Q1-31')]))
        self.assertEqual(result['candidates'][0]['source_rows'], [18, 20])

    def test_summary_headers_cp_labels_and_numeric_values_above_header_are_allowed(self):
        child = [None] * 11 + synthetic_row(L='CITI')[11:]
        rows = [synthetic_row(), child, synthetic_row(A='2', E='Q1-31')]
        expected = self.extract(self.workbook(rows))
        wb = self.workbook(rows)
        summary = [
            ['SYNTHETIC SUMMARY', None, 'Business date', None, 'Tenors', None, None,
             'Structures', None, None, None, 'CP', None, None, None, None, 'Requests', 'Replies'],
            ['All clips', None, date(2030, 10, 1), None, 'All tenors', None, None,
             'All structures', None, None, None, 'ANZ', None, None, None, None, 12, 10],
            [None] * 11 + ['CITI', 2, 3, 4, 5, 6, 7],
            [None] * 11 + [7, 1.25, 2.5, 3.75, 4, 5, 6],
            [None] * 11 + ['=SUM(M5:R5)'],
        ]
        for n, values in enumerate(summary, 3):
            for col, value in enumerate(values, 1):
                wb.active.cell(n, col, value)
        result = self.extract(wb)
        self.assertEqual(result, expected)
        self.assertEqual(result['candidates'][0]['source_rows'], [18, 19, 20])

    def test_valid_raw_record_among_summaries_above_header_is_rejected(self):
        for changes in ({}, {'C': '01/10/2030', 'L': 'CITIBANK'},
                        {'C': datetime(2030, 10, 1), 'Q': '23:57', 'R': '00:03'}):
            with self.subTest(changes=changes):
                wb = self.workbook()
                wb.active['L3'] = 'SYNTHETIC SUMMARY CP'
                wb.active['L4'] = 12
                for col, value in enumerate(synthetic_row(**changes), 1):
                    wb.active.cell(16, col, value)
                self.assert_invalid_row(wb, row=16)

    def test_exact_duplicate_rows_are_reported_and_skipped(self):
        result = self.extract(self.workbook([synthetic_row(), synthetic_row()]))
        self.assertEqual(len(result['candidates']), 1)
        self.assertEqual(result['candidates'][0]['records'], 1)
        self.assertEqual(result['duplicate_source_rows'], [dict(workbook_row=19, duplicate_of_row=18)])

    def test_conflicting_duplicate_cp_structure_cannot_become_ready(self):
        with self.assertRaises(ImportFailure) as caught:
            self.extract(self.workbook([synthetic_row(), synthetic_row(A='2', N='9.99')]))
        self.assertEqual(caught.exception.code, 'INVALID_MANUAL_RECORD')
        self.assertIn('Clips 1, 2 (rows 18-19) repeat the same counterparty and structure', str(caught.exception))
        self.assertNotIn('9.99', str(caught.exception))

    def test_stable_ids_ignore_filename_and_reference_sheet_changes(self):
        first = self.extract(self.workbook(extra_sheet=True), sheet_name='SYNTHETIC')
        other = self.root / 'renamed.xlsx'
        shutil.copyfile(self.path, other)
        self.assertEqual(first, extract_manual_workbook(other, sheet_name='SYNTHETIC'))
        wb = self.workbook(extra_sheet=True)
        wb['REFERENCE']['A2'] = 'MORE SYNTHETIC REFERENCE'
        second = self.extract(wb, sheet_name='SYNTHETIC')
        self.assertEqual(first['candidates'], second['candidates'])
        third = self.extract(self.workbook([synthetic_row(N='7.1')]))
        self.assertNotEqual(first['candidates'][0]['candidate_id'], third['candidates'][0]['candidate_id'])

    def test_read_only_without_database_or_external_execution(self):
        wb = self.workbook()
        wb.save(self.path)
        wb.close()
        before = self.path.read_bytes()
        with patch.object(sqlite3, 'connect', side_effect=AssertionError('No storage access')), \
                patch('subprocess.Popen', side_effect=AssertionError('No external execution')), \
                patch('openpyxl.load_workbook', wraps=openpyxl.load_workbook) as load:
            extract_manual_workbook(self.path)
        self.assertFalse(load.call_args.kwargs['data_only'])
        self.assertTrue(load.call_args.kwargs['read_only'])
        self.assertFalse(load.call_args.kwargs['keep_links'])
        self.assertFalse(load.call_args.kwargs['keep_vba'])
        self.assertEqual(before, self.path.read_bytes())
        self.assertEqual(list(self.root.iterdir()), [self.path])

    def test_row_and_package_limits_precede_openpyxl(self):
        wb = self.workbook()
        wb.active['L10001'] = 'CITI'
        wb.save(self.path)
        wb.close()
        with patch('openpyxl.load_workbook', side_effect=AssertionError('Must validate first')):
            with self.assertRaises(ImportFailure) as caught:
                extract_manual_workbook(self.path)
        self.assertEqual(caught.exception.code, 'LIMIT_EXCEEDED')
        for limits in [Limits(upload_bytes=10), Limits(expanded_bytes=10), Limits(members=1),
                       Limits(worksheets=0), Limits(cells=1)]:
            with self.subTest(limits=limits):
                wb = self.workbook(extra_sheet=True)
                wb.save(self.path)
                wb.close()
                with patch('openpyxl.load_workbook', side_effect=AssertionError('Must validate first')):
                    with self.assertRaises(ImportFailure) as caught:
                        extract_manual_workbook(self.path, limits=limits, sheet_name='SYNTHETIC')
                self.assertEqual(caught.exception.code, 'LIMIT_EXCEEDED')

    def test_all_sheets_count_toward_cell_limit(self):
        wb = self.workbook(extra_sheet=True)
        for n in range(2, 40):
            wb['REFERENCE'].cell(n, 1, 'SYNTHETIC')
        wb.save(self.path)
        wb.close()
        with patch('openpyxl.load_workbook', side_effect=AssertionError('Must validate first')):
            with self.assertRaises(ImportFailure) as caught:
                extract_manual_workbook(self.path, limits=Limits(cells=50), sheet_name='SYNTHETIC')
        self.assertEqual(caught.exception.code, 'LIMIT_EXCEEDED')

    def test_zip_security_failures_propagate_before_openpyxl(self):
        for name, data in [('../unsafe.xml', '<x/>'), ('xl/vbaProject.bin', b'SYNTHETIC MACRO'),
                           ('unsafe.xml', '<!DOCTYPE x [<!ENTITY a "PRIVATE">]><x>&a;</x>')]:
            with self.subTest(name=name):
                wb = self.workbook()
                wb.save(self.path)
                wb.close()
                with zipfile.ZipFile(self.path, 'a') as archive:
                    archive.writestr(name, data)
                with patch('openpyxl.load_workbook', side_effect=AssertionError('Must validate first')):
                    with self.assertRaises(ImportFailure) as caught:
                        extract_manual_workbook(self.path)
                self.assertEqual(caught.exception.code, 'INVALID_PACKAGE')
        self.path.write_bytes(b'NOT AN EXCEL FILE')
        with self.assertRaises(ImportFailure) as caught:
            extract_manual_workbook(self.path)
        self.assertEqual(caught.exception.code, 'INVALID_PACKAGE')


if __name__ == '__main__':
    unittest.main()


class ManualHeaderHelpTests(unittest.TestCase):
    def test_header_error_names_the_missing_label_and_row(self):
        from workbook_import.manual_extract import _header_help
        grid = {f'{c}16': {'value': v, 'formula': None}
                for c, v in {'A': 'Clip', 'E': 'Tenor', 'L': 'CP', 'Q': 'RFQ.T', 'R': 'Answer'}.items()}
        message = _header_help(grid, 40)
        self.assertIn('Header row 16', message)
        self.assertIn('RFQ.A (column R)', message)

    def test_header_error_when_no_header_exists(self):
        from workbook_import.manual_extract import _header_help
        message = _header_help({'A1': {'value': 'x', 'formula': None}}, 5)
        self.assertIn('no supported manual header', message)
        self.assertIn('Clip (column A)', message)


class ManualWorksheetFixReportTests(unittest.TestCase):
    """Operator-fixable worksheet gaps are reported together, without echoing business values."""
    # Borrow helpers only; inheriting would collect the whole extraction suite twice.
    setUp = ManualExtractTests.setUp
    workbook = ManualExtractTests.workbook
    extract = ManualExtractTests.extract
    assert_invalid_row = ManualExtractTests.assert_invalid_row

    def month_workbook(self, value, number_format):
        wb = self.workbook([synthetic_row(E='Mar-31')])
        cell = wb.active['E18']
        cell.value, cell.number_format = value, number_format
        return wb

    def test_month_formatted_date_tenor_equals_the_displayed_text(self):
        as_text = self.extract(self.workbook([synthetic_row(E='Mar-31')]))
        as_date = self.extract(self.month_workbook(datetime(2031, 3, 1), 'mmm-yy'))
        self.assertEqual(as_date['candidates'][0]['manual_records'][0]['months'],
                         as_text['candidates'][0]['manual_records'][0]['months'])

    def test_other_date_tenors_are_still_rejected(self):
        for value, fmt in ((datetime(2031, 3, 15), 'mmm-yy'), (datetime(2031, 3, 1), 'dd/mm/yyyy')):
            with self.subTest(value=value, fmt=fmt):
                self.assert_invalid_row(self.month_workbook(value, fmt))

    def test_several_fixable_rows_are_reported_together_by_cause_and_row_range(self):
        rows = [synthetic_row(), synthetic_row(F='abc'), synthetic_row(F='abc', A='2'), synthetic_row(N=None, A='3')]
        with self.assertRaises(ImportFailure) as caught:
            self.extract(self.workbook(rows))
        message = str(caught.exception)
        self.assertEqual(caught.exception.code, 'INVALID_MANUAL_RECORD')
        self.assertIn('3 rows need fixing', message)
        self.assertIn('Volume/Mo is blank or not a positive number: 2 rows (19-20)', message)
        self.assertIn('Prem.Fin is blank or not a number: 1 row (21)', message)
        for private in ('7.234567891', 'SYNTHETIC ONLY', 'ANZ'):
            self.assertNotIn(private, message)

    def test_a_single_fixable_row_names_its_cause_without_echoing_values(self):
        error = self.assert_invalid_row(self.workbook([synthetic_row(F='abc')]))
        self.assertEqual(str(error), 'Manual record requires confirmed literal inputs (row 18): '
                                     'Volume/Mo is blank or not a positive number.')

    def test_continuation_row_with_dealer_but_no_clip_is_reported(self):
        rows = [synthetic_row(), synthetic_row(A=None, L='CITI'), synthetic_row(A=None, L='MSCG')]
        with self.assertRaises(ImportFailure) as caught:
            self.extract(self.workbook(rows))
        self.assertIn('2 rows need fixing', str(caught.exception))
        self.assertIn('no Clip number', str(caught.exception))


class ManualBlankFieldTests(unittest.TestCase):
    """Operator policy: blank Volume/Mo stays empty; blank Prem.Init takes Prem.Fin."""
    setUp = ManualExtractTests.setUp
    workbook = ManualExtractTests.workbook
    extract = ManualExtractTests.extract

    def records(self, *rows):
        result = self.extract(self.workbook(list(rows)))
        return [m for c in result['candidates'] for m in c['manual_records']]

    def test_blank_volume_is_kept_empty_never_invented(self):
        record, = self.records(synthetic_row(F=None))
        self.assertIsNone(record['quantity'])
        self.assertEqual(record['original_record']['volume_per_month'], '')

    def test_stated_volume_is_unchanged(self):
        record, = self.records(synthetic_row())
        self.assertEqual(record['quantity'], '12000')

    def test_blank_initial_premium_uses_final_and_is_flagged(self):
        record, = self.records(synthetic_row(M=None))
        self.assertEqual(record['premium_initial'], record['premium_final'])
        self.assertEqual(record['premium_final'], '7.123456789')
        self.assertEqual(record['initial_premium_basis'], 'final_premium_used')
        self.assertEqual(record['original_record']['premium_initial'], '')

    def test_supplied_initial_premium_is_not_flagged(self):
        record, = self.records(synthetic_row())
        self.assertNotIn('initial_premium_basis', record)
        self.assertNotEqual(record['premium_initial'], record['premium_final'])

    def test_blank_final_premium_is_still_rejected(self):
        with self.assertRaises(ImportFailure):
            self.records(synthetic_row(N=None))


class ManualTimeAndRepeatedRoundTests(unittest.TestCase):
    """Worksheet fixes are named by field and clip so the operator can correct them in one pass."""
    setUp = ManualExtractTests.setUp
    workbook = ManualExtractTests.workbook
    extract = ManualExtractTests.extract

    def message(self, *rows):
        with self.assertRaises(ImportFailure) as caught:
            self.extract(self.workbook(list(rows)))
        self.assertEqual(caught.exception.code, 'INVALID_MANUAL_RECORD')
        return str(caught.exception)

    def test_invalid_times_are_named_by_field(self):
        self.assertIn('(row 18): RFQ.T (request time) is not a valid time', self.message(synthetic_row(Q='not a time')))
        self.assertIn('(row 18): RFQ.A (response time) is not a valid time', self.message(synthetic_row(R='not a time')))
        self.assertIn('RFQ.T and RFQ.A (request and response times) are not valid times',
                      self.message(synthetic_row(Q='x', R='x')))
        self.assertIn('(row 18): BBG Time is not a valid time', self.message(synthetic_row(K='not a time')))

    def records(self, *rows):
        return [m for c in self.extract(self.workbook(list(rows)))['candidates'] for m in c['manual_records']]

    def test_blank_request_and_response_times_are_recorded_as_missing(self):
        for changes, expected in ((dict(Q=None), (None, True)), (dict(R=None), (True, None)),
                                  (dict(Q=None, R=None), (None, None)), (dict(Q='NA', R='-'), (None, None))):
            with self.subTest(changes=changes):
                record, = self.records(synthetic_row(**changes))
                self.assertEqual((record['requested_at'] and True, record['quoted_at'] and True), expected)
                self.assertEqual(record['original_record']['rfq_t'] == '', changes.get('Q', 1) is None)

    def test_blank_bbg_time_keeps_the_bbg_premium_without_a_time(self):
        record, = self.records(synthetic_row(K=None))
        self.assertEqual(record['bbg_premium'], '6.123456789')
        self.assertIsNone(record['valuation_at'])
        self.assertIsNotNone(self.records(synthetic_row())[0]['valuation_at'])

    def test_a_lone_dealer_cell_on_a_continuation_row_is_a_second_dealer_on_the_same_clip(self):
        rows = [synthetic_row(), [None, 'SECOND DEALER'] + [None] * 9 + synthetic_row(L='CITI')[11:]]
        first, second = self.records(*rows)
        self.assertNotIn('second_dealer', first)
        self.assertEqual((second['second_dealer'], second['dealer'], second['clip']), ('SECOND DEALER', 'SYNTHETIC ONLY', '1'))
        self.assertEqual(len(self.extract(self.workbook(rows))['candidates']), 1)

    def test_untimed_clips_are_never_merged_into_one_round(self):
        result = self.extract(self.workbook([synthetic_row(Q=None, R=None), synthetic_row(A='2', B='OTHER DEALER', Q=None, R=None)]))
        self.assertEqual(len(result['candidates']), 2)

    def test_clips_sharing_a_cp_request_time_are_reported_by_clip_and_row(self):
        message = self.message(synthetic_row(), synthetic_row(A='2', B='OTHER DEALER', N='9.99'))
        self.assertEqual(message.count('Clips 1, 2'), 1)
        self.assertIn('Clips 1, 2 (rows 18-19) repeat the same counterparty and structure inside one request round', message)
        self.assertIn('give each RFQ its own RFQ.T', message)
        for private in ('7.234567891', '9.99', 'SYNTHETIC ONLY', 'OTHER DEALER'):
            self.assertNotIn(private, message)

    def test_distinct_request_times_keep_the_clips_as_separate_rfqs(self):
        result = self.extract(self.workbook([synthetic_row(), synthetic_row(A='2', B='OTHER DEALER', Q=time(22, 30), R=time(22, 35))]))
        self.assertEqual(len(result['candidates']), 2)

    def test_repeated_round_is_listed_together_with_other_worksheet_fixes(self):
        message = self.message(synthetic_row(), synthetic_row(A='2', B='OTHER DEALER', N='9.99'), synthetic_row(A='3', Q='not a time'))
        self.assertIn('1 row needs fixing', message)
        self.assertIn('RFQ.T (request time) is not a valid time', message)
        self.assertIn('Also: Clips 1, 2 (rows 18-19) repeat the same counterparty', message)
