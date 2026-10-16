"""Synthetic package-level clearance tests; never read operational workbooks."""
from __future__ import annotations

import hashlib
import importlib.util
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import xml.etree.ElementTree as ET
import zipfile

from scripts.sanitize_release_templates import (
    CONTENT, DOCREL, FLEXIBLE, MAIN, PANEL, PROTOTYPE, REL, ROLES, STANDARD,
    TemplateClearanceError, prepare_release_templates, validate_release_templates,
)

NS = {"s": MAIN}
PRIVATE = "BUSINESS_CANARY_NEVER_RELEASE"
PRICE = "987654321.123456789"


def xml(node):
    return ET.tostring(node, encoding="utf-8", xml_declaration=True)


def package(parts, comment=b""):
    result = io.BytesIO()
    with zipfile.ZipFile(result, "w", zipfile.ZIP_DEFLATED) as z:
        for name, data in sorted(parts.items()):
            z.writestr(name, data)
        z.comment = comment
    return result.getvalue()


def unpack(data):
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        return {name: z.read(name) for name in z.namelist()}


def cell(row, ref, text=None, number=None, formula=None, shared=None):
    c = ET.SubElement(row, f"{{{MAIN}}}c", r=ref, s="1")
    if formula is not None or shared is not None:
        ET.SubElement(c, f"{{{MAIN}}}f", shared or {}).text = formula
        ET.SubElement(c, f"{{{MAIN}}}v").text = PRICE
    elif text is not None:
        c.set("t", "inlineStr")
        ET.SubElement(ET.SubElement(c, f"{{{MAIN}}}is"), f"{{{MAIN}}}t").text = text
    elif number is not None:
        ET.SubElement(c, f"{{{MAIN}}}v").text = number
    return c


def fixture(*, bad_formula=None, shared=False):
    book = ET.Element(f"{{{MAIN}}}workbook")
    names = ET.SubElement(book, f"{{{MAIN}}}definedNames")
    ET.SubElement(names, f"{{{MAIN}}}definedName", name="private_history").text = '"' + PRIVATE + '"'
    sheets = ET.SubElement(book, f"{{{MAIN}}}sheets")
    rels = ET.Element(f"{{{REL}}}Relationships")
    parts = {}
    for i, name in enumerate((*ROLES, "3 Jan 24"), 1):
        ET.SubElement(sheets, f"{{{MAIN}}}sheet", name=name, sheetId=str(i),
                      attrib={f"{{{DOCREL}}}id": f"rId{i}"})
        ET.SubElement(rels, f"{{{REL}}}Relationship", Id=f"rId{i}",
                      Type=DOCREL + "/worksheet", Target=f"worksheets/sheet{i}.xml")
        sheet = ET.Element(f"{{{MAIN}}}worksheet")
        ET.SubElement(sheet, f"{{{MAIN}}}dimension", ref="A1:W136")
        cols = ET.SubElement(sheet, f"{{{MAIN}}}cols")
        ET.SubElement(cols, f"{{{MAIN}}}col", min="1", max="23", width="14", customWidth="1")
        data = ET.SubElement(sheet, f"{{{MAIN}}}sheetData")
        first = ET.SubElement(data, f"{{{MAIN}}}row", r="1")
        cell(first, "A1", text=PRIVATE)
        cell(first, "B1", number=PRICE)
        if name == "TemplateByDay":
            row = ET.SubElement(data, f"{{{MAIN}}}row", r="3")
            cell(row, "D3", text="ANZ")
            row = ET.SubElement(data, f"{{{MAIN}}}row", r="4")
            cell(row, "D4", formula='IFERROR(AVERAGEIF($L$17:$L$31,D3,$S$17:$S$31),"")')
            row = ET.SubElement(data, f"{{{MAIN}}}row", r="16", ht="22", customHeight="1")
            cell(row, "L16", text="CP")
            cell(row, "N16", text="Prem.Fin")
            for r in range(17, 137):
                row = ET.SubElement(data, f"{{{MAIN}}}row", r=str(r), ht="19", customHeight="1")
                for col in ("A", "C", "I", "J", "K", "L", "N", "O", "Q", "R"):
                    cell(row, f"{col}{r}", text=PRIVATE if col == "L" else None,
                         number=PRICE if col != "L" else None)
                if shared and r in (17, 18):
                    cell(row, f"S{r}", formula="N17-I$17" if r == 17 else None,
                         shared={"t": "shared", "si": "0", **({"ref": "S17:S18"} if r == 17 else {})})
                else:
                    cell(row, f"S{r}", formula=f'IF(OR(N{r}="",I$17=""),"",N{r}-I$17)')
            merges = ET.SubElement(sheet, f"{{{MAIN}}}mergeCells", count="1")
            ET.SubElement(merges, f"{{{MAIN}}}mergeCell", ref="A12:C12")
        elif name == "Live_Summary":
            row = ET.SubElement(data, f"{{{MAIN}}}row", r="3")
            cell(row, "A3", text="ANZ")
            cell(row, "B3", formula=bad_formula or "'TemplateByDay'!S17")
        else:
            row = ET.SubElement(data, f"{{{MAIN}}}row", r="3")
            cell(row, "A3", text="Rank")
        links = ET.SubElement(sheet, f"{{{MAIN}}}hyperlinks")
        ET.SubElement(links, f"{{{MAIN}}}hyperlink", ref="A1", location=PRIVATE)
        ET.SubElement(sheet, f"{{{MAIN}}}headerFooter").text = PRIVATE
        parts[f"xl/worksheets/sheet{i}.xml"] = xml(sheet)
    styles = ET.Element(f"{{{MAIN}}}styleSheet")
    formats = ET.SubElement(styles, f"{{{MAIN}}}numFmts", count="1")
    ET.SubElement(formats, f"{{{MAIN}}}numFmt", numFmtId="164", formatCode="0.0000")
    fonts = ET.SubElement(styles, f"{{{MAIN}}}fonts", count="1")
    font = ET.SubElement(fonts, f"{{{MAIN}}}font")
    ET.SubElement(font, f"{{{MAIN}}}name", val="Arial")
    ET.SubElement(font, f"{{{MAIN}}}sz", val="11")
    fills = ET.SubElement(styles, f"{{{MAIN}}}fills", count="2")
    for pattern in ("none", "gray125"):
        ET.SubElement(ET.SubElement(fills, f"{{{MAIN}}}fill"), f"{{{MAIN}}}patternFill", patternType=pattern)
    borders = ET.SubElement(styles, f"{{{MAIN}}}borders", count="1")
    ET.SubElement(borders, f"{{{MAIN}}}border")
    xfs = ET.SubElement(styles, f"{{{MAIN}}}cellStyleXfs", count="1")
    ET.SubElement(xfs, f"{{{MAIN}}}xf", numFmtId="0", fontId="0", fillId="0", borderId="0")
    xfs = ET.SubElement(styles, f"{{{MAIN}}}cellXfs", count="2")
    for number in ("0", "164"):
        ET.SubElement(xfs, f"{{{MAIN}}}xf", numFmtId=number, fontId="0", fillId="0", borderId="0", xfId="0")
    named = ET.SubElement(styles, f"{{{MAIN}}}cellStyles", count="1")
    ET.SubElement(named, f"{{{MAIN}}}cellStyle", name="Normal", xfId="0", builtinId="0")
    parts.update({
        "xl/workbook.xml": xml(book), "xl/_rels/workbook.xml.rels": xml(rels),
        "xl/styles.xml": xml(styles), "[Content_Types].xml": xml(ET.Element(f"{{{CONTENT}}}Types")),
        "docProps/core.xml": PRIVATE.encode(), "docProps/custom.xml": PRIVATE.encode(),
        "customXml/item1.xml": PRIVATE.encode(), "xl/comments1.xml": PRIVATE.encode(),
        "xl/externalLinks/externalLink1.xml": PRIVATE.encode(),
        "xl/printerSettings/printerSettings1.bin": PRIVATE.encode(),
        "xl/calcChain.xml": PRIVATE.encode(), "xl/metadata.xml": PRIVATE.encode(),
        "xl/worksheets/_rels/sheet1.xml.rels": PRIVATE.encode(),
        "xl/sharedStrings.xml": ('<sst xmlns="' + MAIN + '"><si><t>' + PRIVATE + '</t></si></sst>').encode(),
    })
    return package(parts, PRIVATE.encode())


class ReleaseTemplateTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="rfq-template-clearance-test-")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.source = self.root / "source"
        (self.source / "templates").mkdir(parents=True)
        for name in (STANDARD, FLEXIBLE):
            (self.source / "templates" / name).write_bytes(fixture())
        self.destination = self.root / "release"

    def fingerprint(self):
        return {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in (self.source / "templates").iterdir()}

    def set_summary_formula(self, expression, attributes=None, *, both=True):
        for filename in ((STANDARD, FLEXIBLE) if both else (FLEXIBLE,)):
            path = self.source / "templates" / filename
            parts = unpack(path.read_bytes())
            summary = ET.fromstring(parts["xl/worksheets/sheet4.xml"])
            formula = summary.find(".//s:c[@r='B3']/s:f", NS)
            formula.text = expression
            formula.attrib = attributes or {}
            parts["xl/worksheets/sheet4.xml"] = xml(summary)
            path.write_bytes(package(parts))

    def test_receipt_exact_outputs_determinism_and_originals_unchanged(self):
        before = self.fingerprint()
        receipt = prepare_release_templates(self.source, self.destination)
        self.assertEqual(self.fingerprint(), before)
        self.assertEqual({p.relative_to(self.destination).as_posix() for p in self.destination.rglob("*") if p.is_file()},
                         {"templates/" + STANDARD, "templates/" + FLEXIBLE, "template-clearance.json"})
        self.assertEqual(set(receipt), {"schema_version", "files"})
        self.assertEqual(receipt["schema_version"], 1)
        self.assertEqual(json.loads((self.destination / "template-clearance.json").read_text()), receipt)
        self.assertEqual(validate_release_templates(self.destination / "templates"), receipt)
        self.assertEqual(validate_release_templates(self.destination), receipt)
        self.assertNotIn(str(self.source), json.dumps(receipt))
        self.assertEqual(prepare_release_templates(self.source, self.root / "again"), receipt)
        for name, digest in receipt["files"].items():
            self.assertEqual(hashlib.sha256((self.destination / name).read_bytes()).hexdigest(), digest)

    def test_removes_all_canary_carriers_and_caches_keeps_formulas_and_layout(self):
        prepare_release_templates(self.source, self.destination)
        for filename, expected in ((STANDARD, list(ROLES)), (FLEXIBLE, [*ROLES, PROTOTYPE])):
            parts = unpack((self.destination / "templates" / filename).read_bytes())
            for content in parts.values():
                self.assertNotIn(PRIVATE.encode(), content)
                self.assertNotIn(PRICE.encode(), content)
            self.assertEqual(len(parts), 11 if filename == STANDARD else 12)
            book = ET.fromstring(parts["xl/workbook.xml"])
            self.assertEqual([s.get("name") for s in book.find("s:sheets", NS)], expected)
            self.assertIsNone(book.find("s:definedNames", NS))
            for path, content in parts.items():
                if path.startswith("xl/worksheets/"):
                    doc = ET.fromstring(content)
                    for c in doc.findall(".//s:c", NS):
                        if c.find("s:f", NS) is not None:
                            self.assertIsNone(c.find("s:v", NS))
                    self.assertIsNone(doc.find("s:hyperlinks", NS))
            daily = ET.fromstring(parts["xl/worksheets/sheet3.xml"])
            self.assertEqual(daily.find(".//s:c[@r='S17']/s:f", NS).text,
                             'IF(OR(N17="",I$17=""),"",N17-I$17)')
            self.assertEqual(daily.find(".//s:c[@r='A17']/s:v", NS).text, "1")
            self.assertEqual(daily.find(".//s:c[@r='L17']/s:is/s:t", NS).text, PANEL[0])
            for ref in ("C17", "N17", "Q17"):
                self.assertEqual(len(daily.find(f".//s:c[@r='{ref}']", NS)), 0)
            self.assertEqual(daily.find(".//s:c[@r='N17']", NS).get("s"), "1")
            self.assertEqual(daily.find("s:cols/s:col", NS).get("width"), "14")
            self.assertEqual(daily.find("s:mergeCells/s:mergeCell", NS).get("ref"), "A12:C12")
            self.assertEqual(daily.find(".//s:row[@r='17']", NS).get("ht"), "19")
            summary = ET.fromstring(parts["xl/worksheets/sheet4.xml"])
            self.assertEqual(summary.find(".//s:c[@r='B3']/s:f", NS).text, "'TemplateByDay'!S17")
            styles = ET.fromstring(parts["xl/styles.xml"])
            self.assertEqual(styles.find("s:numFmts/s:numFmt", NS).get("formatCode"), "0.0000")

    def test_shared_formulas_expand_with_correct_absolute_references(self):
        for name in (STANDARD, FLEXIBLE):
            (self.source / "templates" / name).write_bytes(fixture(shared=True))
        prepare_release_templates(self.source, self.destination)
        doc = ET.fromstring(unpack((self.destination / "templates" / STANDARD).read_bytes())["xl/worksheets/sheet3.xml"])
        self.assertEqual(doc.find(".//s:c[@r='S17']/s:f", NS).text, "N17-I$17")
        self.assertEqual(doc.find(".//s:c[@r='S18']/s:f", NS).text, "N18-I$17")
        self.assertEqual(doc.find(".//s:c[@r='S18']/s:f", NS).attrib, {})

    def test_single_cell_array_keeps_formula_extent_and_recalculation_metadata(self):
        expression = "TRANSPOSE('TemplateByDay'!N17:N31)"
        attrs = {"t": "array", "ref": "B3", "ca": "1"}
        self.set_summary_formula(expression, attrs)
        before = self.fingerprint()
        receipt = prepare_release_templates(self.source, self.destination)
        self.assertEqual(self.fingerprint(), before)
        self.assertEqual(validate_release_templates(self.destination), receipt)
        for filename in (STANDARD, FLEXIBLE):
            parts = unpack((self.destination / "templates" / filename).read_bytes())
            summary = ET.fromstring(parts["xl/worksheets/sheet4.xml"])
            c = summary.find(".//s:c[@r='B3']", NS)
            self.assertEqual(c.find("s:f", NS).text, expression)
            self.assertEqual(c.find("s:f", NS).attrib, attrs)
            self.assertEqual(c.get("s"), "1")
            self.assertIsNone(c.find("s:v", NS))

    def test_preexisting_error_operand_is_recognized_but_never_cleared(self):
        from scripts.sanitize_release_templates import _formulas
        # Expansion/inspection preserves the expression honestly. Clearance
        # still requires an approved repair, rather than exporting the error.
        self.set_summary_formula("TRANSPOSE(#REF!)", {"t": "array", "ref": "B3"})
        parts = unpack((self.source / "templates" / STANDARD).read_bytes())
        node = ET.fromstring(parts["xl/worksheets/sheet4.xml"])
        self.assertEqual(_formulas(node)["B3"], ("TRANSPOSE(#REF!)", {"t": "array", "ref": "B3"}))
        before = self.fingerprint()
        with self.assertRaisesRegex(TemplateClearanceError, "approved dependency repair"):
            prepare_release_templates(self.source, self.destination)
        self.assertEqual(self.fingerprint(), before)
        self.assertFalse(self.destination.exists())

    def test_array_forms_never_bypass_unsafe_expression_checks(self):
        for expression in ('TRANSPOSE(INDIRECT("A1"))', 'TRANSPOSE(WEBSERVICE("private"))',
                           'TRANSPOSE(HYPERLINK("private"))', "TRANSPOSE(private_history)",
                           "TRANSPOSE('3 Jan 24'!N17)", "TRANSPOSE(987654321)"):
            with self.subTest(form=expression.split("(")[0]):
                self.set_summary_formula(expression, {"t": "array", "ref": "B3"})
                with self.assertRaises(TemplateClearanceError):
                    prepare_release_templates(self.source, self.destination)
                self.assertFalse(self.destination.exists())

    def test_unreviewed_array_extents_flags_and_data_tables_fail_closed(self):
        for attrs in ({"t": "array", "ref": "B3:C3"}, {"t": "array", "ref": "C3"},
                      {"t": "array"}, {"t": "array", "ref": "B3", "ca": PRIVATE},
                      {"t": "array", "ref": "B3", "aca": "1"}, {"t": "dataTable", "ref": "B3"},
                      {"t": "normal", "ref": "B3"}, {"t": "array", "ref": "B3", "si": "0"}):
            with self.subTest(attribute_names=sorted(attrs)):
                self.set_summary_formula("TRANSPOSE('TemplateByDay'!N17:N31)", attrs)
                with self.assertRaises(TemplateClearanceError):
                    prepare_release_templates(self.source, self.destination)
                self.assertFalse(self.destination.exists())

    def test_bounded_versioned_excel_functions_do_not_admit_runtime_lookup(self):
        from scripts.sanitize_release_templates import _check_formula
        allowed = {"Live_Summary", "TemplateByDay"}
        for expression in ("_xlfn.RANK.EQ(A1,A1:A15,1)", "_xlfn.VSTACK(A1:A15,B1:B15)",
                           "_xlfn.XLOOKUP(A1,A1:A15,B1:B15)", "_xlfn.ANCHORARRAY(A1)"):
            _check_formula(expression, "Live_Summary", allowed)
        for expression in ('_xlfn.WEBSERVICE("private")', '_xlfn.VSTACK(INDIRECT("A1"))',
                           '_xlfn.XLOOKUP(A1,private_history,B1:B15)', "_xlfn.ANCHORARRAY('3 Jan 24'!A1)"):
            with self.assertRaises(TemplateClearanceError):
                _check_formula(expression, "Live_Summary", allowed)

    def test_reviewed_math_controls_are_bound_to_expression_context(self):
        from scripts.sanitize_release_templates import _check_formula
        names = {"Random", "Live_Summary", "TemplateByDay"}
        _check_formula("(12-A1)/B1", "Random", names)
        _check_formula("A1-12", "Random", names)
        _check_formula('(IF(A1>=B1,C1,IF(A1>=D1,E1,F1))+IF(A1>B1,C1,IF(A1>=D1,E1,F1)))/2',
                       "Live_Summary", names)
        _check_formula('COUNTIFS(L17:L31,D3,T17:T31,"<1")', "TemplateByDay", names)
        _check_formula('TEXT(A1,"mmm-yy")', "Random", names)
        for expression, role in (("12+A1", "Random"), ("12", "Live_Summary"),
                                 ("987654321+A1", "Random"), ("A1/2", "Live_Summary"),
                                 ('COUNTIFS(A1:A15,A1,B1:B15,"<123")', "TemplateByDay")):
            with self.assertRaises(TemplateClearanceError):
                _check_formula(expression, role, names)

    def test_forged_array_metadata_on_cleared_output_is_rejected(self):
        self.set_summary_formula("TRANSPOSE('TemplateByDay'!N17:N31)", {"t": "array", "ref": "B3"})
        prepare_release_templates(self.source, self.destination)
        path = self.destination / "templates" / STANDARD
        parts = unpack(path.read_bytes())
        node = ET.fromstring(parts["xl/worksheets/sheet4.xml"])
        node.find(".//s:c[@r='B3']/s:f", NS).set("ref", "B3:B31")
        parts["xl/worksheets/sheet4.xml"] = xml(node)
        path.write_bytes(package(parts))
        with self.assertRaises(TemplateClearanceError):
            validate_release_templates(self.destination)

    def test_matching_hash_does_not_clear_new_broken_reference_formula(self):
        prepare_release_templates(self.source, self.destination)
        path = self.destination / "templates" / STANDARD
        parts = unpack(path.read_bytes())
        node = ET.fromstring(parts["xl/worksheets/sheet4.xml"])
        node.find(".//s:c[@r='B3']/s:f", NS).text = "TRANSPOSE(#REF!)"
        parts["xl/worksheets/sheet4.xml"] = xml(node)
        path.write_bytes(package(parts))
        receipt_path = self.destination / "template-clearance.json"
        receipt = json.loads(receipt_path.read_text())
        receipt["files"]["templates/" + STANDARD] = hashlib.sha256(path.read_bytes()).hexdigest()
        receipt_path.write_text(json.dumps(receipt))
        with self.assertRaisesRegex(TemplateClearanceError, "approved dependency repair"):
            validate_release_templates(self.destination)

    def test_existing_destination_is_never_modified(self):
        self.destination.mkdir()
        sentinel = self.destination / "sentinel"
        sentinel.write_text("keep")
        with self.assertRaises(FileExistsError):
            prepare_release_templates(self.source, self.destination)
        self.assertEqual(sentinel.read_text(), "keep")

    def test_fail_closed_before_creating_destination_on_unsafe_formula(self):
        formulas = ("'3 Jan 24'!N17", "private_history", 'INDIRECT("A1")',
                    'WEBSERVICE("https://example.invalid")', "[1]Sheet1!A1", "1.23+A1")
        before = self.fingerprint()
        for formula in formulas:
            with self.subTest(reason=formula.split("(")[0]):
                (self.source / "templates" / FLEXIBLE).write_bytes(fixture(bad_formula=formula))
                current = self.fingerprint()
                with self.assertRaises(TemplateClearanceError) as caught:
                    prepare_release_templates(self.source, self.destination)
                self.assertNotIn(formula, str(caught.exception))
                self.assertFalse(self.destination.exists())
                self.assertEqual(self.fingerprint(), current)
        self.assertEqual(self.fingerprint()[STANDARD], before[STANDARD])

    def test_ambiguous_numeric_control_is_not_blindly_cleared(self):
        parts = unpack(fixture(bad_formula="B99"))
        doc = ET.fromstring(parts["xl/worksheets/sheet4.xml"])
        row = ET.SubElement(doc.find("s:sheetData", NS), f"{{{MAIN}}}row", r="99")
        cell(row, "B99", number="0.2")
        parts["xl/worksheets/sheet4.xml"] = xml(doc)
        (self.source / "templates" / FLEXIBLE).write_bytes(package(parts))
        with self.assertRaisesRegex(TemplateClearanceError, "Ambiguous literal"):
            prepare_release_templates(self.source, self.destination)
        self.assertFalse(self.destination.exists())

    def test_semantic_validator_rejects_raw_workbooks_even_with_forged_hash_receipt(self):
        forged = {"schema_version": 1, "files": {"templates/" + name: digest
                  for name, digest in self.fingerprint().items()}}
        (self.source / "template-clearance.json").write_text(json.dumps(forged))
        with self.assertRaises(TemplateClearanceError):
            validate_release_templates(self.source / "templates")

    def test_validator_rejects_cached_values_archived_parts_names_and_container_notes(self):
        prepare_release_templates(self.source, self.destination)
        path = self.destination / "templates" / STANDARD
        clean = path.read_bytes()
        for carrier in ("cache", "part", "name", "input", "zip_comment", "trailing"):
            with self.subTest(carrier=carrier):
                parts = unpack(clean)
                if carrier in {"cache", "input"}:
                    doc = ET.fromstring(parts["xl/worksheets/sheet3.xml"])
                    ref = "S17" if carrier == "cache" else "N17"
                    ET.SubElement(doc.find(f".//s:c[@r='{ref}']", NS), f"{{{MAIN}}}v").text = PRICE
                    parts["xl/worksheets/sheet3.xml"] = xml(doc)
                elif carrier == "part":
                    parts["xl/archived-history.xml"] = PRIVATE.encode()
                elif carrier == "name":
                    doc = ET.fromstring(parts["xl/workbook.xml"])
                    ET.SubElement(ET.SubElement(doc, f"{{{MAIN}}}definedNames"), f"{{{MAIN}}}definedName",
                                  name="private_history").text = PRIVATE
                    parts["xl/workbook.xml"] = xml(doc)
                data = package(parts, PRIVATE.encode() if carrier == "zip_comment" else b"")
                if carrier == "trailing":
                    data += PRIVATE.encode()
                path.write_bytes(data)
                with self.assertRaises(TemplateClearanceError):
                    validate_release_templates(self.destination / "templates")
        path.write_bytes(clean)
        validate_release_templates(self.destination / "templates")

    def test_write_failure_cleans_only_its_new_destination(self):
        original_open = Path.open
        def fail_receipt(path, *args, **kwargs):
            if path.name == "template-clearance.json":
                raise OSError("synthetic write failure")
            return original_open(path, *args, **kwargs)
        before = self.fingerprint()
        with patch.object(Path, "open", fail_receipt):
            with self.assertRaises(OSError):
                prepare_release_templates(self.source, self.destination)
        self.assertFalse(self.destination.exists())
        self.assertEqual(self.fingerprint(), before)

    @unittest.skipUnless(importlib.util.find_spec("openpyxl"), "Optional installed workbook reader unavailable")
    def test_cleared_flexible_prototype_exports_without_changing_live_summary(self):
        import openpyxl
        from rfq_platform.application.flexible_excel import export_flexible_session_to_excel
        prepare_release_templates(self.source, self.destination)
        template = self.destination / "templates" / FLEXIBLE
        wb = openpyxl.load_workbook(template)
        self.assertEqual(wb.sheetnames[-1], PROTOTYPE)
        self.assertEqual(wb[PROTOTYPE]["L16"].value, "CP")
        summary = {(c.coordinate, c.value, c.style_id) for row in wb["Live_Summary"] for c in row if c.value is not None}
        wb.close()
        session = {"date": "2026-10-01", "exercise_sequence": 1, "rfq_t": "12:00:00",
                   "delivery_periods": [{"period_id": "p1", "label": "Jan27", "delivery_months": ["2027-01"]}],
                   "requested_structures": [{"structure_id": "s1", "period_id": "p1",
                                              "buy_put_strike": "80", "sell_put_strike": "75"}],
                   "counterparties": list(PANEL), "benchmarks": []}
        output = self.root / "synthetic-flex.xlsx"
        export_flexible_session_to_excel(session, {}, output_path=output, template_path=template)
        wb = openpyxl.load_workbook(output)
        self.assertEqual({(c.coordinate, c.value, c.style_id) for row in wb["Live_Summary"] for c in row
                          if c.value is not None}, summary)
        target = wb["1 Oct 26"]
        self.assertEqual(target["H17"].value, "80/75")
        self.assertEqual(target["L17"].value, "ANZ")
        self.assertEqual(target["N17"].value, None)
        self.assertEqual(target["N17"].number_format, "0.0000")
        self.assertEqual(target["S17"].value, '=IF(OR(N17="",I$17=""),"",N17-I$17)')
        wb.close()

    def test_cleared_atm_template_exports_and_preserves_live_summary_xml(self):
        from excel_writer import RFQExcelWriter
        prepare_release_templates(self.source, self.destination)
        template = self.destination / "templates" / STANDARD
        before = unpack(template.read_bytes())["xl/worksheets/sheet4.xml"]
        session = {"date": "2026-10-01", "exercise_sequence": 1, "rfq_t": "12:00:00",
                   "tenor_band_pairs": [{"tenor": "Jan27", "band": "-5"}], "bbg_benchmarks": {}}
        output = self.root / "synthetic-atm.xlsx"
        RFQExcelWriter(template_path=template).export_session(session, {}, output_path=output)
        parts = unpack(output.read_bytes())
        self.assertEqual(parts["xl/worksheets/sheet4.xml"], before)
        book = ET.fromstring(parts["xl/workbook.xml"])
        self.assertIn("1_Oct_26_RFQ1", [s.get("name") for s in book.find("s:sheets", NS)])
        for data in parts.values():
            self.assertNotIn(PRIVATE.encode(), data)


if __name__ == "__main__":
    unittest.main()
