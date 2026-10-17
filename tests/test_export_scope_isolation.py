"""Export-only scope proof using public blank templates and synthetic RFQs."""
from copy import deepcopy
import os
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest.mock import patch
import zipfile

import openpyxl
import excel_writer
import export_templates
from rfq_platform.application import flexible_excel
from scripts.original_template_policy import FILES, specification
from tests.flexible_rfq_helpers import flexible_example, legacy_example


class ExportScopeIsolationTests(unittest.TestCase):
    def setUp(self):
        self.temporary=tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root=Path(self.temporary.name)
        self.clean=self.root/'templates/clean_v2'
        self.clean.mkdir(parents=True)
        source=Path(__file__).resolve().parents[1]/'templates/clean_v2'
        for name in FILES:shutil.copyfile(source/name,self.clean/name)
        # Attractive historical fallbacks must never be selected or read.
        self.canary=b'SYNTHETIC_OLD_HISTORY_MUST_NOT_EXPORT'
        for relative in (
            'FY2027 PCHP CP P&R Analysis.xlsx','FY2027 PCHP CP P&R Analysis 2.xlsx',
            'data/workbooks/FY2027 PCHP CP P&R Analysis.xlsx',
            'data/workbooks/FY2027 PCHP CP P&R Analysis 2.xlsx',
            'templates/export_template_v1.xlsx','templates/FY2027 PCHP CP P&R Analysis.xlsx',
        ):
            target=self.root/relative;target.parent.mkdir(parents=True,exist_ok=True)
            target.write_bytes(self.canary)
        self.addCleanup(patch.stopall)
        patch.object(excel_writer,'ROOT',self.root).start()
        patch.object(flexible_excel,'ROOT',self.root).start()
        patch.dict(os.environ,{'RFQ_EXPORT_TEMPLATE':'','RFQ_FLEXIBLE_EXPORT_TEMPLATE':''}).start()

    def assert_scope(self,path,session,*,flexible=False):
        with zipfile.ZipFile(path) as archive:
            self.assertIsNone(archive.testzip())
            self.assertFalse(any(self.canary in archive.read(name) for name in archive.namelist()))
        book=openpyxl.load_workbook(path,data_only=False)
        try:
            selected=(flexible_excel.flexible_sheet_name(session) if flexible else excel_writer.rfq_sheet_name(session))
            allowed=set(specification(flexible))|{selected}
            if not flexible:allowed.add('Sep_30' if session['date'].startswith('2030-09') else 'Aug_26')
            self.assertEqual(set(book.sheetnames),allowed)
            self.assertEqual(book['RFQ_Report_Data']['B7'].value,session['session_id'])
            self.assertEqual(book['RFQ_Report_Data']['B5'].value,1)
        finally:book.close()

    def test_standard_default_ignores_every_populated_historical_fallback(self):
        session,responses=legacy_example();original=deepcopy((session,responses))
        source=self.clean/FILES[0];before=source.read_bytes()
        writer=excel_writer.RFQExcelWriter()
        self.assertEqual(writer.template_path,source.resolve())
        output=writer.export_session(session,responses,self.root/'selected.xlsx')
        self.assert_scope(output,session)
        self.assertEqual(source.read_bytes(),before)
        self.assertEqual((session,responses),original)

    def test_flexible_default_ignores_every_populated_historical_fallback(self):
        session,responses=flexible_example();original=deepcopy((session,responses))
        source=self.clean/FILES[1];before=source.read_bytes()
        self.assertEqual(flexible_excel.find_flexible_template(),source.resolve())
        output=flexible_excel.export_flexible_session_to_excel(session,responses,self.root/'selected.xlsx')
        self.assert_scope(output,session,flexible=True)
        self.assertEqual(source.read_bytes(),before)
        self.assertEqual((session,responses),original)

    def test_monthly_download_contains_only_the_supplied_rfqs(self):
        first,responses=legacy_example()
        second=deepcopy(first);second.update(session_id='20260825-02',date='2026-08-25',exercise_sequence=2)
        sessions={s['session_id']:{'session':s,'approved_cps':deepcopy(responses)} for s in (first,second)}
        before=deepcopy(sessions)
        output=excel_writer.RFQExcelWriter().export_monthly_master('2026-08',sessions,self.root/'selected-month.xlsx')
        book=openpyxl.load_workbook(output,data_only=False)
        try:
            allowed=set(specification())|{excel_writer.rfq_sheet_name(s) for s in (first,second)}|{'Aug_26'}
            self.assertEqual(set(book.sheetnames),allowed)
            self.assertEqual(set(book['RFQ_Report_Data']['B7'].value.split(', ')),set(sessions))
            self.assertEqual(book['RFQ_Report_Data']['B5'].value,2)
        finally:book.close()
        self.assertEqual(sessions,before)

    def test_missing_or_changed_clean_asset_fails_instead_of_using_history(self):
        for flexible in (False,True):
            name=FILES[int(flexible)];source=self.clean/name
            good=source.read_bytes()
            for missing in (False,True):
                with self.subTest(flexible=flexible,missing=missing):
                    if missing:source.unlink()
                    else:source.write_bytes(self.canary)
                    with self.assertRaises((ValueError,FileNotFoundError)):
                        export_templates.find_clean_export_template(self.root,flexible=flexible)
                    source.write_bytes(good)

    def test_explicit_override_must_be_clean_and_preserves_existing_report_on_failure(self):
        for flexible in (False,True):
            variable='RFQ_FLEXIBLE_EXPORT_TEMPLATE' if flexible else 'RFQ_EXPORT_TEMPLATE'
            good=self.clean/FILES[int(flexible)]
            with patch.dict(os.environ,{variable:str(good)}):
                self.assertEqual(export_templates.find_clean_export_template(self.root,flexible=flexible),good.resolve())
            output=self.root/f'existing-{flexible}.xlsx';output.write_bytes(b'Keep existing report')
            bad=self.root/'history.xlsx';bad.write_bytes(self.canary)
            with patch.dict(os.environ,{variable:str(bad)}),self.assertRaises(ValueError):
                if flexible:
                    session,responses=flexible_example()
                    flexible_excel.export_flexible_session_to_excel(session,responses,output)
                else:
                    excel_writer.RFQExcelWriter().export_session(*legacy_example(),output)
            self.assertEqual(output.read_bytes(),b'Keep existing report')

    def test_installed_flat_layout_resolves_same_clean_bytes(self):
        installed=self.root/'installed';(installed/'templates').mkdir(parents=True)
        for flexible,name in enumerate(FILES):
            target=installed/'templates'/name;shutil.copyfile(self.clean/name,target)
            self.assertEqual(export_templates.find_clean_export_template(installed,flexible=bool(flexible)),target.resolve())

    def test_old_root_master_is_only_available_by_explicit_legacy_choice(self):
        legacy=excel_writer.RFQExcelWriter(use_clean_template=False)
        self.assertEqual(legacy.template_path,self.root/'FY2027 PCHP CP P&R Analysis.xlsx')

    def test_legacy_selection_destination_checks_and_import_do_not_need_clean_assets(self):
        import importlib.util
        for name in FILES:(self.clean/name).write_bytes(self.canary)
        # No workbook cells need to be opened to select an explicit legacy
        # source or validate its separate output destination.
        with patch.object(excel_writer,'find_export_template',side_effect=AssertionError('Do not resolve a download')):
            self.assertEqual(excel_writer.RFQExcelWriter(use_clean_template=False).template_path,
                             self.root/'FY2027 PCHP CP P&R Analysis.xlsx')
            explicit=self.root/'explicit-legacy.xlsx';explicit.write_bytes(self.canary)
            self.assertEqual(excel_writer.RFQExcelWriter(explicit).template_path,explicit)
            excel_writer._check_writable_destination(self.root/'working-master.xlsx')
        # Importing the module must not open/validate any configured workbook.
        spec=importlib.util.spec_from_file_location('_export_import_probe',Path(excel_writer.__file__))
        module=importlib.util.module_from_spec(spec)
        with patch.dict(os.environ,{'RFQ_EXPORT_TEMPLATE':str(self.root/'not-present.xlsx')}):
            spec.loader.exec_module(module)

    def test_packager_rejects_canonical_but_unsupported_legacy_baseline(self):
        from scripts import build_runtime as builder
        from scripts.sanitize_release_templates import _sanitize,validate_release_templates
        from tests.test_release_templates import fixture
        old=self.root/'cleared-legacy';(old/'templates').mkdir(parents=True)
        for flexible,name in enumerate(FILES):
            (old/'templates'/name).write_bytes(_sanitize(fixture(),'flexible' if flexible else 'standard'))
        validate_release_templates(old)
        with self.assertRaises(builder.ReleaseError):builder._validate_template_content(old)
        builder._validate_template_content(self.root/'templates/clean_v2')


if __name__=='__main__':unittest.main()
