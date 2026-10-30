"""Regression contract against the user-supplied original, never a live master."""
import hashlib
import io
import re
import shutil
import tempfile
import unittest
import zipfile
from copy import deepcopy
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch
from xml.etree import ElementTree as ET

from excel_writer import RFQExcelWriter, reference_workbook, find_export_template
from revision_store import imported_payload
from workbook_import.extractor import Package, extract_workbook, SheetReader
from workbook_values import excel_time, numeric, patch_cells
from test_workbook_import import known_cells, workbook_bytes


def digest(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def sheet_parts(path):
    p=Package(path)
    result={}
    for s in p.sheets:
        rid=next(v for k,v in s.attrib.items() if k.endswith('}id'))
        target=p.relationships[rid].get('Target')
        result[s.get('name')]=p.parts['xl/'+target]
    return result


class TestOriginalWorkbookRoundtrip(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.reference=reference_workbook()
        if not cls.reference.is_file():
            raise unittest.SkipTest('Private original workbook is unavailable; original-data roundtrip checks require that exact fixture.')
        cls.original_hash=digest(cls.reference)
        cls.candidates=extract_workbook(cls.reference)['candidates']
        cls.payloads={}
        for c in cls.candidates:
            day=c['snapshot']['date']
            sid=day.replace('-','')+'-01'
            cls.payloads[sid]=imported_payload(c['snapshot'],sid,1,'original',c['sheet_name'])

    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name)
        # This suite explicitly verifies the original-layout compatibility
        # contract, not the clean data-free template used for new downloads.
        self.writer=RFQExcelWriter(use_clean_template=False)

    def tearDown(self):
        self.assertEqual(digest(self.reference),self.original_hash)

    def test_original_import_values_strikes_and_synthetic_evidence(self):
        self.assertEqual([c['status'] for c in self.candidates],['review']*3)
        q=self.payloads['20260806-01']['approved_cps']['ANZ']['quotes']
        self.assertEqual((q[0]['premium'],q[0]['atm_strike'],q[0]['lower_strike']),('2.66','74','69'))
        self.assertTrue(q[3]['is_synthetic'])
        self.assertEqual(self.candidates[0]['provenance']['O17']['strike_derivation']['header'],'O15')

    def test_generic_swap_without_atm_header_does_not_invent_strikes(self):
        path=self.root/'generic.xlsx'; path.write_bytes(workbook_bytes())
        q=extract_workbook(path)['candidates'][0]['snapshot']['responses'][0]['quotes'][0]
        self.assertIsNone(q['atm_strike']); self.assertIsNone(q['lower_strike'])

    def test_full_original_roundtrip_preserves_styles_formulas_and_values(self):
        out=self.root/'roundtrip.xlsx'
        self.writer.export_monthly_master('2026-08',deepcopy(self.payloads),out)
        with zipfile.ZipFile(self.reference) as a, zipfile.ZipFile(out) as b:
            for part in ('xl/styles.xml','xl/sharedStrings.xml','xl/theme/theme1.xml'):
                self.assertEqual(a.read(part),b.read(part),part)
            for i in range(1,7):
                self.assertEqual(a.read(f'xl/worksheets/sheet{i}.xml'),b.read(f'xl/worksheets/sheet{i}.xml'))
        before,after=sheet_parts(self.reference),sheet_parts(out)
        self.assertEqual(set(before),set(after))
        for name in ('6 Aug 26','11 Aug 26','24 Aug 26','Aug 26'):
            old,new=before[name].decode(),after[name].decode()
            self.assertEqual(re.findall(r'<f\b[^>]*?(?:/>|>.*?</f>)',old),re.findall(r'<f\b[^>]*?(?:/>|>.*?</f>)',new),name)
            for tag in ('cols','mergeCells','sheetViews','dataValidations','pageMargins','pageSetup'):
                pattern=rf'<{tag}\b[^>]*?(?:/>|>.*?</{tag}>)'
                self.assertEqual(re.findall(pattern,old),re.findall(pattern,new),(name,tag))
        output_candidates=extract_workbook(out)['candidates']
        self.assertEqual(len(output_candidates),3)
        for old,new in zip(self.candidates,output_candidates):
            self.assertEqual(new['status'],'review',[f for f in new['findings'] if f['severity']=='blocked'])
            self.assertEqual(old['snapshot'],new['snapshot'])

    def test_sync_updates_numeric_time_and_preserves_other_dates_with_backup(self):
        master=self.root/'working.xlsx'; shutil.copyfile(self.reference,master)
        before=sheet_parts(master)
        p=deepcopy(self.payloads['20260806-01'])
        p['session']['rfq_t']='2026-08-06T16:45:00+08:00'
        # Some original responses precede 16:45, so update one quote instead.
        p['session']['rfq_t']='2026-08-06T16:40:00+08:00'
        p['approved_cps']['BNP']['quotes'][0]['premium']='2.7654321'
        result=self.writer.sync_to_master(p['session'],p['approved_cps'],master)
        self.assertTrue(result['success'],result)
        self.assertEqual(digest(result['backup']),self.original_hash)
        after=sheet_parts(master)
        self.assertEqual(before['11 Aug 26'],after['11 Aug 26'])
        self.assertEqual(before['24 Aug 26'],after['24 Aug 26'])
        pkg=Package(master); grid=pkg.grid(next(s for s in pkg.sheets if s.get('name')=='6 Aug 26'))
        self.assertEqual(grid['N18']['value'],'2.7654321')
        self.assertEqual(grid['Q17']['type'],'n')
        self.assertAlmostEqual(float(grid['Q17']['value'])*86400,60000,places=6)
        self.assertEqual(grid['C17']['type'],'n')
        self.assertEqual(grid['S18']['formula'],'IF(OR(N18="",I17=""),"",N18-I17)')
        self.assertIsNone(grid['S18']['value'])  # No stale result cache.
        month=pkg.grid(next(s for s in pkg.sheets if s.get('name')=='Aug 26'))
        self.assertEqual(month['N18']['value'],'2.7654321')
        self.assertEqual(month['N137']['value'],'2.77')

    def test_deleted_counterparty_and_benchmark_are_cleared_not_zeroed(self):
        p=deepcopy(self.payloads['20260806-01']); p['approved_cps'].pop('BNP')
        p['session']['bbg_benchmarks'].pop('Jan27|-10')
        out=self.root/'clear.xlsx'; self.writer.export_session(p['session'],p['approved_cps'],out)
        pkg=Package(out); grid=pkg.grid(next(s for s in pkg.sheets if s.get('name')=='6 Aug 26'))
        for ref in ('M18','N18','O18','P18','Q18','R18','H77','I77','J77','K77'):
            self.assertIsNone(grid[ref]['value'],ref)

    def test_failure_does_not_publish_or_overwrite_master(self):
        master=self.root/'working.xlsx'; shutil.copyfile(self.reference,master)
        p=deepcopy(self.payloads['20260806-01']); p['approved_cps']['ANZ']['quotes'][0]['premium']='NaN'
        result=self.writer.sync_to_master(p['session'],p['approved_cps'],master)
        self.assertFalse(result['success']); self.assertEqual(digest(master),self.original_hash)
        out=self.root/'existing-report.xlsx'; out.write_bytes(b'old download')
        with self.assertRaises(ValueError): self.writer.export_session(p['session'],p['approved_cps'],out)
        self.assertEqual(out.read_bytes(),b'old download')

    def test_reference_and_template_are_never_sync_destinations(self):
        p=self.payloads['20260806-01']
        for target in (self.reference,self.reference.parent/'templates'/self.reference.name):
            before=digest(target)
            result=self.writer.sync_to_master(p['session'],p['approved_cps'],target)
            self.assertFalse(result['success']); self.assertEqual(before,digest(target))

    def test_month_growth_preserves_formulas_merges_and_original_slots(self):
        master=self.root/'working.xlsx'; shutil.copyfile(self.reference,master)
        p=deepcopy(self.payloads['20260806-01']); p['session']['date']='2026-08-25'
        p['session']['session_id']='20260825-01'
        for response in p['approved_cps'].values(): response['rfq_a']=response['rfq_a'].replace('2026-08-06','2026-08-25')
        p['session']['rfq_t']=p['session']['rfq_t'].replace('2026-08-06','2026-08-25')
        result=self.writer.sync_to_master(p['session'],p['approved_cps'],master)
        self.assertTrue(result['success'],result)
        pkg=Package(master); grid=pkg.grid(next(s for s in pkg.sheets if s.get('name')=='Aug 26'))
        self.assertEqual(grid['N377']['value'],'2.66')
        self.assertEqual(grid['V377']['formula'],'IF(M377="","",IF(N377="","",N377-M377))')
        self.assertEqual(grid['N422']['formula'],'AVERAGE(N377,N392,N407)')
        self.assertIn('$496',grid['D4']['formula'])
        self.assertEqual(grid['N137']['value'],'2.77')
        self.assertEqual(len({s.get('sheetId') for s in pkg.sheets}),len(pkg.sheets))

    def test_midnight_and_full_serial_timestamps(self):
        sent=excel_time('23:59:30','2026-08-06')
        value=excel_time('2026-08-07T00:00:30+08:00','2026-08-06',arrival=True,sent=sent)
        r=SheetReader('test',{'R17':{'value':value,'type':'n'}})
        result=r.timestamp('R17','2026-08-06',{'value':'2026-08-06T23:59:30+08:00'})
        self.assertEqual(result['value'],'2026-08-07T00:00:30+08:00')
        self.assertEqual(excel_time('2026-08-06T00:00:30+08:00','2026-08-06',arrival=True,sent=sent),
                         '0.0003472222222222')
        self.assertIsNone(excel_time(None,'2026-08-06'))

    def test_formula_inputs_not_silently_replaced(self):
        with self.assertRaises(ValueError): patch_cells('<row r="17"><c r="N17"><f>1+2</f><v>3</v></c></row>',{'N17':('n','4')})
        self.assertEqual(numeric(0),'0')
        self.assertIsNone(numeric(None))
        for value in ('nan','inf','abc'):
            with self.assertRaises(ValueError): numeric(value)


if __name__=='__main__': unittest.main()
