"""Public contract fixtures only; never open any source business workbook."""
import io
from copy import deepcopy
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET
import zipfile
from unittest.mock import patch

from scripts.repaired_template_policy import (
    canonicalize, specification, prepare_repaired_templates, FILES, MARKER,
)
from scripts.sanitize_release_templates import (
    _sanitize, _parts, MAIN, REL, DOCREL, TemplateClearanceError,
    validate_release_templates,
)
from tests.test_release_templates import fixture


def public_fixture(flexible=False):
    # Reuse the synthetic style and malicious-carrier fixture, replacing every
    # sheet value/formula with the complete public release specification.
    parts=_parts(fixture())
    styles=ET.fromstring(parts['xl/styles.xml'])
    formats=styles.find('{*}numFmts')
    ET.SubElement(formats,f'{{{MAIN}}}numFmt',numFmtId='165',formatCode='[h]:mm:ss')
    formats.set('count','2')
    xfs=styles.find('{*}cellXfs')
    ET.SubElement(xfs,f'{{{MAIN}}}xf',numFmtId='165',fontId='0',fillId='0',borderId='0',xfId='0')
    xfs.set('count','3')
    parts['xl/styles.xml']=ET.tostring(styles)
    for name in list(parts):
        if name.startswith('xl/worksheets/'):
            del parts[name]
    book=ET.Element(f'{{{MAIN}}}workbook')
    sheets=ET.SubElement(book,f'{{{MAIN}}}sheets')
    names=ET.SubElement(book,f'{{{MAIN}}}definedNames')
    ET.SubElement(names,f'{{{MAIN}}}definedName',name=MARKER).text='1'
    rels=ET.Element(f'{{{REL}}}Relationships')
    for index,(name,cells) in enumerate(specification(flexible).items(),1):
        ET.SubElement(sheets,f'{{{MAIN}}}sheet',name=name,sheetId=str(index),attrib={f'{{{DOCREL}}}id':f'rId{index}'})
        ET.SubElement(rels,f'{{{REL}}}Relationship',Id=f'rId{index}',Type=DOCREL+'/worksheet',Target=f'worksheets/sheet{index}.xml')
        sheet=ET.Element(f'{{{MAIN}}}worksheet')
        ET.SubElement(sheet,f'{{{MAIN}}}dimension',ref='A1:AD136')
        body=ET.SubElement(sheet,f'{{{MAIN}}}sheetData')
        rows={}
        for ref,(kind,value) in cells.items():
            number=int(''.join(c for c in ref if c.isdigit()))
            if number not in rows: rows[number]=ET.SubElement(body,f'{{{MAIN}}}row',r=str(number))
            cell=ET.SubElement(rows[number],f'{{{MAIN}}}c',r=ref,s='1')
            if kind=='f':ET.SubElement(cell,f'{{{MAIN}}}f').text=value
            elif kind=='n':ET.SubElement(cell,f'{{{MAIN}}}v').text=value
            else:
                cell.set('t','inlineStr')
                ET.SubElement(ET.SubElement(cell,f'{{{MAIN}}}is'),f'{{{MAIN}}}t').text=value
        if name in {'Live_Summary','RFQ_Report_Data'}:
            from scripts.repaired_template_policy import letter
            present={c.get('r'):c for c in body.findall('.//{*}c')}
            for number in range(1,24):
                if number not in rows:rows[number]=ET.SubElement(body,f'{{{MAIN}}}row',r=str(number))
                for col in range(1,18):
                    ref=letter(col)+str(number)
                    if ref not in present:
                        present[ref]=ET.SubElement(rows[number],f'{{{MAIN}}}c',r=ref,s='1')
                    if col==5 and number>=9:present[ref].set('s','2')
        parts[f'xl/worksheets/sheet{index}.xml']=ET.tostring(sheet)
    parts['xl/workbook.xml']=ET.tostring(book)
    parts['xl/_rels/workbook.xml.rels']=ET.tostring(rels)
    return pack(parts)


def pack(parts):
    stream=io.BytesIO()
    with zipfile.ZipFile(stream,'w',zipfile.ZIP_DEFLATED) as archive:
        for name,data in parts.items():archive.writestr(name,data)
    return stream.getvalue()


class RepairedTemplatePolicyTests(unittest.TestCase):
    def test_cli_rejects_marked_invalid_content_without_traceback(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);source=root/'source';(source/'templates').mkdir(parents=True)
            for index,name in enumerate(FILES):
                data=public_fixture(index==1)
                if not index:
                    parts=_parts(data);sheet=ET.fromstring(parts['xl/worksheets/sheet4.xml'])
                    sheet.find(".//{*}c[@r='A9']/{*}f").text='SUM(1,2)'
                    parts['xl/worksheets/sheet4.xml']=ET.tostring(sheet);data=pack(parts)
                (source/'templates'/name).write_bytes(data)
            result=subprocess.run(
                [sys.executable,'-B',str(Path(__file__).resolve().parents[1]/'scripts/sanitize_release_templates.py'),
                 '--source-root',str(source),'--destination',str(root/'out')],
                capture_output=True,text=True,timeout=30,
            )
            # Invalid marked formulas must still produce a clean CLI rejection
            # when the script and package import have different module identities.
            self.assertEqual(result.returncode,2)
            self.assertNotIn('Traceback',result.stderr)
            self.assertFalse((root/'out').exists())

    def test_authoring_engine_may_omit_dimensions_but_release_never_does(self):
        parts=_parts(public_fixture())
        for name,data in list(parts.items()):
            if name.startswith('xl/worksheets/') and name.endswith('.xml'):
                root=ET.fromstring(data)
                dimension=root.find('{*}dimension')
                if dimension is not None:root.remove(dimension)
                parts[name]=ET.tostring(root)
        cleared=_parts(canonicalize(pack(parts)))
        self.assertEqual(ET.fromstring(cleared['xl/worksheets/sheet4.xml']).find('{*}dimension').get('ref'),'A1:Q23')
        self.assertEqual(ET.fromstring(cleared['xl/worksheets/sheet7.xml']).find('{*}dimension').get('ref'),'A1:Q23')

    def test_both_contracts_are_canonical_and_remove_all_carriers(self):
        for flexible in (False,True):
            with self.subTest(flexible=flexible):
                data=canonicalize(public_fixture(flexible),flexible)
                self.assertEqual(canonicalize(data,flexible),data)
                self.assertEqual(_sanitize(data,'flexible' if flexible else 'standard'),data)
                parts=_parts(data)
                self.assertFalse(any(name.startswith(('docProps/','customXml/','xl/externalLinks/')) for name in parts))
                self.assertFalse(any(b'BUSINESS_CANARY_NEVER_RELEASE' in part for part in parts.values()))
                self.assertEqual(len(ET.fromstring(parts['xl/workbook.xml']).findall('.//{*}definedName')),1)

    def test_missing_extra_changed_or_broken_content_fails_closed(self):
        for operation in ('extra_price','broken_formula','missing_header'):
            parts=_parts(public_fixture())
            doc=ET.fromstring(parts['xl/worksheets/sheet4.xml'])
            body=doc.find('{*}sheetData')
            if operation=='extra_price':
                row=ET.SubElement(body,f'{{{MAIN}}}row',r='30')
                ET.SubElement(ET.SubElement(row,f'{{{MAIN}}}c',r='A30'),f'{{{MAIN}}}v').text='987654321.123456789'
            else:
                cell=doc.find(".//{*}c[@r='A9']" if operation=='broken_formula' else ".//{*}c[@r='A8']")
                if operation=='broken_formula':cell.find('{*}f').text='#REF!'
                else:cell.clear();cell.set('r','A8')
            parts['xl/worksheets/sheet4.xml']=ET.tostring(doc)
            with self.subTest(operation=operation),self.assertRaises(TemplateClearanceError):
                canonicalize(pack(parts))

    def test_preexisting_legacy_workbook_cannot_forge_the_new_marker(self):
        parts=_parts(fixture())
        book=ET.fromstring(parts['xl/workbook.xml'])
        names=ET.SubElement(book,f'{{{MAIN}}}definedNames')
        ET.SubElement(names,f'{{{MAIN}}}definedName',name=MARKER).text='1'
        parts['xl/workbook.xml']=ET.tostring(book)
        with self.assertRaises(TemplateClearanceError):_sanitize(pack(parts),'standard')

    def test_prepare_never_overwrites_and_receipt_passes_content_validation(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);raw=root/'raw';raw.mkdir()
            for index,name in enumerate(FILES):(raw/name).write_bytes(public_fixture(index==1))
            original={p.name:p.read_bytes() for p in raw.iterdir()}
            output=root/'cleared'
            receipt=prepare_repaired_templates(raw,output)
            verified=validate_release_templates(output)
            self.assertEqual(receipt['files'],verified['files'])
            self.assertEqual({p.name:p.read_bytes() for p in raw.iterdir()},original)
            with self.assertRaises(ValueError):prepare_repaired_templates(raw,output)

    def test_actual_export_adapters_populate_new_feed_without_changing_originals(self):
        from analytics_engine import calculate_monthly_summary
        from excel_writer import RFQExcelWriter
        from rfq_platform.application.flexible_excel import export_flexible_session_to_excel
        from rfq_platform.application.flexible_history import calculate_flexible_cumulative
        from tests.flexible_rfq_helpers import legacy_example, flexible_example
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);raw=root/'raw';raw.mkdir()
            for index,name in enumerate(FILES):(raw/name).write_bytes(public_fixture(index==1))
            cleared=root/'cleared';prepare_repaired_templates(raw,cleared)
            before={name:(cleared/'templates'/name).read_bytes() for name in FILES}
            for index,factory in enumerate((legacy_example,flexible_example)):
                session,responses=factory()
                template=cleared/'templates'/FILES[index]
                output=root/f'synthetic-{index}.xlsx'
                if index:
                    export_flexible_session_to_excel(session,responses,output_path=output,template_path=template)
                    metrics=calculate_flexible_cumulative({session['session_id']:{'session':session,'approved_cps':responses}})
                else:
                    RFQExcelWriter(template_path=template).export_session(session,responses,output_path=output)
                    metrics=calculate_monthly_summary(session['date'][:7],{session['session_id']:{'session':session,'approved_cps':responses}})
                import openpyxl
                workbook=openpyxl.load_workbook(output,data_only=False)
                feed=workbook['RFQ_Report_Data'];live=workbook['Live_Summary']
                expected=metrics['rankings'][0]
                self.assertEqual(feed['A9'].value,expected['cp_name'])
                self.assertEqual(feed['C9'].value,expected['raw_avg_delta_bbg'])
                self.assertEqual(feed['O9'].value,expected['rank'])
                self.assertEqual(live['C9'].value,'=IF(\'RFQ_Report_Data\'!C9="","",\'RFQ_Report_Data\'!C9)')
                self.assertTrue(live.protection.sheet)
                self.assertEqual(live['E9'].number_format,'[hh]:mm:ss')
                workbook.close()
            self.assertEqual({name:(cleared/'templates'/name).read_bytes() for name in FILES},before)

    def test_saved_and_explicit_insights_reach_both_report_engines(self):
        from analytics_engine import calculate_monthly_summary
        from excel_writer import RFQExcelWriter
        from rfq_platform.application.flexible_excel import export_flexible_session_to_excel
        from rfq_platform.application.flexible_history import calculate_flexible_cumulative
        from tests.flexible_rfq_helpers import legacy_example,flexible_example
        from tests.test_release_workbook import _cells,_value,EXPECTED_KEYS
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder)
            for index,factory in enumerate((legacy_example,flexible_example)):
                template=root/f'template-{index}.xlsx'
                template.write_bytes(canonicalize(public_fixture(index==1),index==1))
                session,responses=factory()
                session['insight_ratings']={'ANZ':{'score':1}}
                for explicit in (None,{}, {'ANZ':{'score':5}}):
                    with self.subTest(flexible=bool(index),explicit=explicit is not None):
                        original=deepcopy((session,responses))
                        ratings=explicit if explicit is not None else session['insight_ratings']
                        payload={session['session_id']:{'session':session,'approved_cps':responses,'insight_ratings':ratings}}
                        output=root/f'export-{index}.xlsx'
                        if index:
                            expected=calculate_flexible_cumulative(payload)
                            export_flexible_session_to_excel(session,responses,output,template,insight_scores=explicit)
                        else:
                            expected=calculate_monthly_summary(session['date'][:7],payload,insight_scores=ratings)
                            RFQExcelWriter(template).export_session(session,responses,output,insight_scores=explicit)
                        cells=_cells(output,part='xl/worksheets/sheet7.xml')
                        for row,ranking in enumerate(expected['rankings'],9):
                            for column,key in zip('ABCDEFGHIJKLMNOPQ',EXPECTED_KEYS):
                                value=ranking[key]
                                if column=='E' and value is not None:value/=1440
                                self.assertEqual(_value(cells[f'{column}{row}']),value)
                        self.assertEqual(_value(cells['B3']),expected['ranking_status'])
                        self.assertEqual((session,responses),original)

    def test_flexible_validation_or_save_failure_never_replaces_destination(self):
        from rfq_platform.application.flexible_excel import export_flexible_session_to_excel
        from tests.flexible_rfq_helpers import flexible_example
        from release_workbook import ReleaseWorkbookError
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);template=root/'template.xlsx'
            template.write_bytes(canonicalize(public_fixture(True),True))
            original=template.read_bytes()
            session,responses=flexible_example()
            for existing in (False,True):
                for stage in ('validation','save','replace'):
                    with self.subTest(existing=existing,stage=stage):
                        output=root/f'report-{existing}-{stage}.xlsx'
                        if existing:output.write_bytes(b'Existing report must survive')
                        target={'validation':'release_workbook.attach_release_summary',
                                'save':'openpyxl.workbook.workbook.Workbook.save',
                                'replace':'rfq_platform.application.flexible_excel.os.replace'}[stage]
                        error=ReleaseWorkbookError('Synthetic failure') if stage=='validation' else OSError('Synthetic save failure')
                        with patch(target,side_effect=error),self.assertRaises(type(error)):
                            export_flexible_session_to_excel(session,responses,output,template)
                        self.assertEqual(output.read_bytes(),b'Existing report must survive') if existing else self.assertFalse(output.exists())
            self.assertEqual(template.read_bytes(),original)
            self.assertFalse([p for p in root.iterdir() if p.is_dir()])

    def test_monthly_export_and_sync_preserve_sibling_ratings_and_explicit_scores(self):
        from excel_writer import RFQExcelWriter
        from tests.flexible_rfq_helpers import legacy_example
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);template=root/'template.xlsx'
            template.write_bytes(canonicalize(public_fixture()))
            writer=RFQExcelWriter(template)
            session,responses=legacy_example();ratings={'ANZ':{'score':4}}
            payload={session['session_id']:{'session':session,'approved_cps':responses,'insight_ratings':ratings}}
            before=deepcopy(payload);aggregate={'ANZ':3.25}
            with patch.object(writer,'_export_sessions_to_package',return_value=root/'out.xlsx') as export:
                writer.export_monthly_master(session['date'][:7],payload,root/'out.xlsx',insight_scores=aggregate)
                self.assertEqual(export.call_args.args[0][0][0]['insight_ratings'],ratings)
                self.assertEqual(export.call_args.kwargs['insight_scores'],aggregate)
            with patch.object(writer,'_sync',return_value={'success':True}) as sync:
                writer.sync_month_to_master(session['date'][:7],payload,root/'master.xlsx',insight_scores=aggregate)
                self.assertEqual(sync.call_args.args[0][0][0]['insight_ratings'],ratings)
                self.assertEqual(sync.call_args.kwargs['insight_scores'],aggregate)
            self.assertEqual(payload,before)


if __name__=='__main__':unittest.main()
