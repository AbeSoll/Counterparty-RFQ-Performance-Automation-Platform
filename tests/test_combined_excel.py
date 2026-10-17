"""Synthetic-only consolidated-sheet, precision and publication boundaries."""
from copy import deepcopy
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from unittest import TestCase
from unittest.mock import patch
from zipfile import ZipFile
import xml.etree.ElementTree as ET

import openpyxl

import tests.test_cumulative_excel_export as fixture
from rfq_platform.infrastructure.cumulative_excel import export_cumulative_report, project_report
from rfq_platform.infrastructure.combined_excel import attach_combined_sheet


class CombinedExcelTests(TestCase):
    def setUp(self):
        fixture.CumulativeExcelExportTests.setUp(self)

    report = fixture.CumulativeExcelExportTests.report

    def test_combined_view_is_not_imported_as_duplicate_rfqs(self):
        from workbook_import.classification import is_reference_sheet
        self.assertEqual(is_reference_sheet('All RFQs')[:2], (True, 'reference'))
        self.assertFalse(is_reference_sheet('17_Oct_26_RFQ1')[0])

    def export(self, flexible, **kwargs):
        metrics = self.report(flexible, **kwargs)
        path = export_cumulative_report(self.manager.repository, metrics['report_id'], output_dir=self.root)
        return metrics, path

    def test_consolidation_is_chronological_scoped_exact_and_overnight(self):
        for flexible in (False, True):
            with self.subTest(flexible=flexible):
                suffix = '-02' if flexible else '-01'
                ids = ['20260915'+suffix, '20260901'+suffix]
                metrics, path = self.export(flexible, selected_session_ids=ids, excluded_cps=['CP_C'])
                payloads, _ = project_report(self.manager.repository.load_report_snapshot(metrics['report_id']))
                book = openpyxl.load_workbook(path)
                self.addCleanup(book.close)
                sheet = book['All RFQs']
                expected = []
                for sid, payload in payloads.items():
                    session = payload['session']
                    blocks = len(session['requested_structures'] if flexible else session['tenor_band_pairs'])
                    for _ in range(blocks): expected.extend([(sid, 'CP_A'), (sid, 'CP_B')])
                actual = [(sheet.cell(r, 31).value, sheet.cell(r, 12).value) for r in range(17, sheet.max_row+1)]
                self.assertEqual(actual, expected)
                self.assertEqual(sheet['AE16'].value, 'RFQ ID')
                self.assertEqual(sheet.freeze_panes, 'A17')
                self.assertEqual(sheet.auto_filter.ref, f'A16:AE{sheet.max_row}')
                self.assertEqual(sheet['N17'].value, 5.00496)
                self.assertEqual(sheet['N18'].value, 5.0049600001)
                for row in range(17, sheet.max_row+1):
                    sid = sheet.cell(row, 31).value
                    day = datetime.strptime(sid[:8], '%Y%m%d')
                    self.assertEqual(sheet.cell(row, 3).value, day)
                    self.assertTrue(sheet.cell(row, 5).value)
                    self.assertEqual(sheet.cell(row, 17).value.date(), day.date())
                    self.assertGreater(sheet.cell(row, 18).value.date(), day.date())
                    self.assertEqual(sheet.cell(row, 14).number_format, '0.00')
                    start = row if row % 2 else row-1
                    self.assertEqual(sheet.cell(row, 20).value,
                                     f'=IF(N{row}="","",N{row}-MIN(N${start}:N${start+1}))')
                    self.assertNotIn('ROUND', sheet.cell(row, 20).value)
                fixture.CumulativeExcelExportTests.assert_feed(self, book, metrics)

    def test_original_parts_and_style_definitions_are_preserved(self):
        from excel_writer import RFQExcelWriter
        from rfq_platform.application.flexible_excel import export_flexible_cumulative_to_excel
        ns = {'s': 'http://schemas.openxmlformats.org/spreadsheetml/2006/main'}
        for flexible in (False, True):
            metrics = self.report(flexible, excluded_cps=['CP_C'])
            payloads, _ = project_report(self.manager.repository.load_report_snapshot(metrics['report_id']))
            path = self.root / ('flex.xlsx' if flexible else 'atm.xlsx')
            if flexible: export_flexible_cumulative_to_excel(payloads, report_metrics=metrics, output_path=path)
            else: RFQExcelWriter().export_cumulative_master(payloads, metrics, path)
            with ZipFile(path) as archive: before = {n: archive.read(n) for n in archive.namelist()}
            attach_combined_sheet(path, payloads, metrics)
            with ZipFile(path) as archive: after = {n: archive.read(n) for n in archive.namelist()}
            self.assertNotIn(b':Override', after['[Content_Types].xml'])
            self.assertNotIn(b':Relationship', after['xl/_rels/workbook.xml.rels'])
            mutable = {'xl/workbook.xml', 'xl/_rels/workbook.xml.rels', '[Content_Types].xml', 'xl/styles.xml'}
            for name in before:
                if name not in mutable: self.assertEqual(before[name], after[name], name)
            for local in ('numFmts', 'cellXfs'):
                old = ET.fromstring(before['xl/styles.xml']).find('s:'+local, ns)
                new = ET.fromstring(after['xl/styles.xml']).find('s:'+local, ns)
                self.assertGreaterEqual(len(new), len(old))
                for i, child in enumerate(old): self.assertEqual(ET.tostring(child), ET.tostring(new[i]))
            unchanged = path.read_bytes()
            with self.assertRaises(ValueError): attach_combined_sheet(path, payloads, metrics)
            self.assertEqual(path.read_bytes(), unchanged)

    def test_structure_filter_and_saved_revision_are_not_broadened(self):
        initial = self.report(True)
        metrics = self.report(True, selected_session_ids=['20260901-02'],
                              structure_key=initial['structure_choices'][0]['key'], excluded_cps=['CP_C'])
        session, responses = deepcopy(self.saved['20260901-02'])
        for q in responses['CP_A']['quotes']: q['net_premium'] = '999.123456'
        self.manager.save_session(session, responses)
        path = export_cumulative_report(self.manager.repository, metrics['report_id'], output_dir=self.root)
        book = openpyxl.load_workbook(path)
        self.addCleanup(book.close)
        self.assertEqual(book['All RFQs'].max_row, 18)
        self.assertEqual(book['All RFQs']['N17'].value, 5.00496)

    def test_failed_attachment_never_publishes_a_partial_workbook(self):
        metrics = self.report(True)
        output = self.root / 'publication'
        with patch('rfq_platform.infrastructure.combined_excel.attach_combined_sheet', side_effect=ValueError('Synthetic failure')):
            with self.assertRaises(ValueError):
                export_cumulative_report(self.manager.repository, metrics['report_id'], output_dir=output)
        self.assertEqual(list(output.iterdir()), [])

    def test_row_limit_and_selection_validation_precede_writes(self):
        metrics = self.report(True)
        payloads, _ = project_report(self.manager.repository.load_report_snapshot(metrics['report_id']))
        missing = self.root/'not-created.xlsx'
        with patch('rfq_platform.infrastructure.combined_excel._MAX_ROWS', 17):
            with self.assertRaisesRegex(ValueError, 'row limit'): attach_combined_sheet(missing, payloads, metrics)
        self.assertFalse(missing.exists())
        bad = deepcopy(metrics)
        bad['selected_session_ids'] = []
        with self.assertRaises(ValueError): attach_combined_sheet(missing, payloads, bad)
