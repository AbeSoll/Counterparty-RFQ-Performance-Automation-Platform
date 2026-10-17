"""Fail-closed, local OOXML clearance for the two runtime templates (Python 3.10+).

This is deliberately a *controlled-template* sanitizer, not a general Excel
redactor. Unknown formulas, ambiguous calculation controls and missing sheet
dependencies require a template-policy review; they never produce clearance.
Only these two files under source_root/templates are read. No application,
configuration, database or workbook engine is imported. No source content is
logged. Originals are immutable; all packages are rebuilt in memory first.

validate_release_templates accepts the templates directory (or its parent).
It independently checks canonical package semantics, without trusting a receipt.
The returned mapping has the same schema as template-clearance.json.
"""
from __future__ import annotations

import argparse
from copy import deepcopy
from decimal import Decimal, InvalidOperation
import hashlib
import io
import json
import os
from pathlib import Path, PurePosixPath
import posixpath
import re
import xml.etree.ElementTree as ET
import zipfile


STANDARD = "export_template_v1.xlsx"
FLEXIBLE = "FY2027 PCHP CP P&R Analysis.xlsx"
PROTOTYPE = "FlexiblePrototype"
MAIN = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
REL = "http://schemas.openxmlformats.org/package/2006/relationships"
DOCREL = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
CONTENT = "http://schemas.openxmlformats.org/package/2006/content-types"
STRICT_MAIN = "http://purl.oclc.org/ooxml/spreadsheetml/main"
STRICT_REL = "http://purl.oclc.org/ooxml/officeDocument/relationships"
ROLES = ("FO_Checklist", "TemplateFOComm", "TemplateByDay", "Live_Summary", "Random", "Order")
ALIASES = {re.sub(r"[^a-z]", "", s.lower()): s for s in ROLES}
ALIASES.update(templatebydaily="TemplateByDay")
PANEL = ("ANZ", "BNP", "CITI", "CIMB/I", "JPM", "MACQ", "MLIL", "MSCG",
         "SCBB/S", "TOTSA", "NATIXIS", "ENGIE", "SUMI", "MERC", "ICBC")
# Public layout vocabulary, never harvested from a source workbook. Anything
# else is removed, or rejected if a retained formula needs it as a control.
LABELS = frozenset(PANEL) | frozenset({
    "CP", "Counterparty", "Counterparties", "Clip", "Session", "Date", "Month",
    "Tenor", "Product", "Strike", "BBG", "Bloomberg", "Premium", "Swap",
    "Time", "Type", "RFQ", "RFQ T", "RFQ A", "Prem.Init", "Prem.Fin",
    "Against BBG", "Against Best", "vs BBG", "vs Best", "Responsiveness",
    "Rank", "RANK", "# of quotes", "# best quote", "Average", "Total",
    "Weight", "Weights", "FO Insight", "FO Checklist", "Live Summary",
    "AM", "PM", "ATM", "OTM", "Indic", "Firm", "Order", "Synthetic",
    "Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep",
    "Oct", "Nov", "Dec", "January", "February", "March", "April", "June",
    "July", "August", "September", "October", "November", "December",
})
FORMULA_STRINGS = frozenset({"", "NA", "N/A", "<>", "=", ">0", "<0", "0", "/",
                            "Mmm", "mmm", "MMM", "mm", "yy", "yyyy", "h:mm:ss", "Indic", "Firm",
                            "Order", "OTM", "ATM"})
FUNCTIONS = frozenset({"IF", "IFERROR", "IFNA", "AND", "OR", "NOT", "ISNUMBER",
                      "ISBLANK", "SUM", "SUMIF", "SUMIFS", "SUMPRODUCT", "MIN",
                      "MAX", "AVERAGE", "AVERAGEIF", "AVERAGEIFS", "COUNT",
                      "COUNTA", "COUNTIF", "COUNTIFS", "RANK", "RANK.EQ", "ABS",
                      "ROUND", "ROUNDDOWN", "ROUNDUP", "TEXT", "MONTH", "YEAR",
                      "DAY", "ROW", "COLUMN", "INDEX", "MATCH", "TRANSPOSE", "TODAY",
                      "_xlfn.RANK.EQ", "_xlfn.VSTACK", "_xlfn.XLOOKUP", "_xlfn.ANCHORARRAY"})
CELL = r"\$?[A-Z]{1,3}\$?[1-9][0-9]*"
TOKEN = re.compile(
    r'(?P<string>"(?:[^"]|"")*")|'
    # Recognize errors for honest diagnostics/shared-formula expansion. The
    # clearance gate below rejects them; recognizing syntax is not usability.
    r"(?P<error>\#REF!(?:" + CELL + r"(?::" + CELL + r")?)?|\#N/A|\#VALUE!|\#DIV/0!|\#NAME\?|\#NUM!|\#NULL!)|"
    r"(?P<function>[A-Za-z_][A-Za-z0-9_.]*)(?=\s*\()|"
    r"(?P<reference>(?:(?:'(?:[^']|'')+'|[A-Za-z_][A-Za-z0-9_.]*)!)?"
    + CELL + r"(?::" + CELL + r")?)|"
    r"(?P<number>(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[Ee][+-]?[0-9]+)?)|"
    r"(?P<boolean>TRUE\b|FALSE\b)|(?P<operator><>|<=|>=|[+*/^&=<>(),%\-])|(?P<space>\s+)"
)
INPUT_COLUMNS = frozenset({"B", "C", "E", "H", "I", "J", "K", "M", "N", "O", "P", "Q", "R"})
LAYOUT_TAGS = frozenset({
    "sheetPr", "tabColor", "outlinePr", "pageSetUpPr", "dimension", "sheetViews",
    "sheetView", "pane", "selection", "sheetFormatPr", "cols", "col", "row",
    "mergeCells", "mergeCell", "pageMargins", "pageSetup", "printOptions",
})
NUMERIC_ATTRS = frozenset({
    "r", "s", "min", "max", "width", "height", "ht", "customHeight", "customFormat",
    "spans", "style", "hidden", "bestFit", "customWidth", "outlineLevel", "collapsed",
    "defaultColWidth", "defaultRowHeight", "baseColWidth", "zeroHeight", "thickTop",
    "thickBot", "dyDescent", "xSplit", "ySplit", "zoomScale", "zoomScaleNormal",
    "zoomScalePageLayoutView", "zoomScaleSheetLayoutView", "workbookViewId",
    "showGridLines", "showRowColHeaders", "showZeros", "tabSelected", "showOutlineSymbols",
    "rightToLeft", "showRuler", "showWhiteSpace", "colorId", "defaultGridColor",
    "left", "right", "top", "bottom", "header", "footer", "count", "paperSize",
    "scale", "firstPageNumber", "fitToWidth", "fitToHeight", "useFirstPageNumber",
    "usePrinterDefaults", "blackAndWhite", "draft", "cellComments", "copies",
    "horizontalDpi", "verticalDpi", "horizontalCentered", "verticalCentered",
    "headings", "gridLines", "gridLinesSet", "summaryBelow", "summaryRight",
    "applyStyles", "showOutlineSymbols", "autoPageBreaks", "fitToPage", "published",
})
ENUM_ATTRS = {
    "activePane": {"bottomRight", "bottomLeft", "topRight", "topLeft"},
    "pane": {"bottomRight", "bottomLeft", "topRight", "topLeft"},
    "state": {"frozen", "frozenSplit", "split"},
    "view": {"normal", "pageBreakPreview", "pageLayout"},
    "orientation": {"portrait", "landscape", "default"},
    "pageOrder": {"downThenOver", "overThenDown"},
    "errors": {"displayed", "blank", "dash", "NA"},
}
FONTS = frozenset({"Arial", "Arial Narrow", "Calibri", "Cambria", "Aptos", "Aptos Narrow",
                   "Verdana", "Tahoma", "Times New Roman", "Courier New", "Segoe UI"})
STYLE_TAGS = frozenset({
    "styleSheet", "numFmts", "numFmt", "fonts", "font", "name", "sz", "b", "i", "u",
    "strike", "outline", "shadow", "condense", "extend", "color", "family", "charset",
    "scheme", "vertAlign", "fills", "fill", "patternFill", "fgColor", "bgColor",
    "gradientFill", "stop", "borders", "border", "left", "right", "top", "bottom",
    "diagonal", "vertical", "horizontal", "start", "end", "cellStyleXfs", "cellXfs",
    "xf", "alignment", "protection", "cellStyles", "cellStyle", "dxfs", "dxf",
    "tableStyles", "colors", "indexedColors", "rgbColor", "mruColors",
})


class TemplateClearanceError(ValueError):
    """Policy failure. Messages contain no source paths, formulas or values."""


def _fail(message="Template is outside the approved release policy"):
    raise TemplateClearanceError(message)


def _local(tag):
    return tag.rsplit("}", 1)[-1]


def _parse(data):
    if b"<!DOCTYPE" in data.upper() or b"<!ENTITY" in data.upper():
        _fail("DTD/entity XML is not accepted")
    try:
        return ET.fromstring(data)
    except ET.ParseError:
        _fail("Invalid OOXML XML")


def _xml(node):
    namespace = node.tag[1:].split("}", 1)[0]
    ET.register_namespace("", namespace)
    ET.register_namespace("r", DOCREL)
    return ET.tostring(node, encoding="utf-8", xml_declaration=True)


def _normalize(node):
    node = deepcopy(node)
    for item in node.iter():
        item.tag = item.tag.replace(STRICT_MAIN, MAIN)
        item.attrib = {k.replace(STRICT_REL, DOCREL): v for k, v in item.attrib.items()}
    return node


def _parts(data):
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            infos = archive.infolist()
            if len(infos) > 256 or sum(i.file_size for i in infos) > 64 * 1024 * 1024:
                _fail("Workbook package exceeds clearance limits")
            names = [i.filename for i in infos]
            if len(names) != len(set(names)):
                _fail("Duplicate package members")
            for i in infos:
                p = PurePosixPath(i.filename)
                if (i.is_dir() or i.file_size > 32 * 1024 * 1024 or i.flag_bits & 1
                        or p.is_absolute() or ".." in p.parts or "\\" in i.filename
                        or ":" in i.filename or str(p) != i.filename):
                    _fail("Unsafe package member")
            return {i.filename: archive.read(i) for i in infos}
    except (zipfile.BadZipFile, RuntimeError, KeyError):
        _fail("Unreadable workbook package")


def _model(parts):
    try:
        workbook = _normalize(_parse(parts["xl/workbook.xml"]))
        relationships = _parse(parts["xl/_rels/workbook.xml.rels"])
        sheets_node = workbook.find(f"{{{MAIN}}}sheets")
        if sheets_node is None:
            _fail("Missing worksheets")
        rels = {}
        for item in relationships:
            if item.get("Id") in rels:
                _fail("Duplicate workbook relationship")
            rels[item.get("Id")] = item
        strings = []
        if "xl/sharedStrings.xml" in parts:
            for item in _parse(parts["xl/sharedStrings.xml"]):
                strings.append("".join(n.text or "" for n in item.iter() if _local(n.tag) == "t"))
        sheets = []
        names = set()
        for sheet in sheets_node:
            name = sheet.get("name", "")
            if not name or name in names:
                _fail("Invalid or duplicate worksheet identity")
            names.add(name)
            item = rels[sheet.get(f"{{{DOCREL}}}id")]
            if item.get("TargetMode") or not item.get("Type", "").endswith("/worksheet"):
                _fail("Invalid worksheet relationship")
            target = item.get("Target", "")
            if "\\" in target or ".." in PurePosixPath(target).parts:
                _fail("Unsafe worksheet target")
            target = target.lstrip("/") if target.startswith("/") else posixpath.normpath("xl/" + target)
            if not target.startswith("xl/worksheets/"):
                _fail("Invalid worksheet target")
            node = _normalize(_parse(parts[target]))
            if node.tag != f"{{{MAIN}}}worksheet":
                _fail("Invalid worksheet XML")
            sheets.append((name, node))
        return workbook, sheets, strings
    except (KeyError, TypeError):
        _fail("Incomplete workbook package")


def _coordinate(ref):
    match = re.fullmatch(r"(\$?)([A-Z]{1,3})(\$?)([1-9][0-9]*)", ref)
    if not match:
        _fail("Unsupported cell reference")
    col = 0
    for char in match[2]:
        col = col * 26 + ord(char) - 64
    row = int(match[4])
    if col > 16384 or row > 1048576:
        _fail("Cell reference outside worksheet bounds")
    return col, row


def _tokens(formula):
    result = []
    offset = 0
    while offset < len(formula):
        match = TOKEN.match(formula, offset)
        if match is None:
            _fail("Unsupported or unsafe formula syntax")
        if match.lastgroup != "space":
            result.append((match.lastgroup, match[0]))
        offset = match.end()
    if not result:
        _fail("Empty formula")
    return result


def _reference(value, current):
    prefix, mark, address = value.rpartition("!")
    sheet = prefix.strip("'").replace("''", "'") if mark else current
    addresses = (address if mark else value).split(":")
    start = _coordinate(addresses[0])
    end = _coordinate(addresses[-1])
    return sheet, start, end


def _check_formula(formula, current, names):
    refs = []
    depth = 0
    role = ALIASES.get(re.sub(r"[^a-z]", "", current.lower()))
    # Reviewed mathematical constants are admitted by expression shape, not by
    # globally allowing arbitrary small numbers (which may be quoted prices).
    calendar_control = role == "Random" and re.fullmatch(
        rf"(?:\(12-{CELL}\)/{CELL}|{CELL}-12)", formula) is not None
    average_two_scores = role == "Live_Summary" and re.fullmatch(
        r"\(IF\([^\"]+\)\+IF\([^\"]+\)\)/2", formula) is not None
    for kind, value in _tokens(formula):
        if kind == "error":
            _fail("Broken-reference/error operands require an approved dependency repair")
        if kind == "function" and value.upper() not in {f.upper() for f in FUNCTIONS}:
            _fail("Unapproved or dynamic formula function")
        if kind == "number" and value not in {"0", "1"} and not (
                value == "12" and calendar_control or value == "2" and average_two_scores):
            _fail("Unapproved hardcoded formula constant")
        if kind == "string":
            literal = value[1:-1].replace('""', '"')
            rank_predicate = (role == "TemplateByDay" and formula.startswith("COUNTIFS(")
                              and re.fullmatch(r"(?:<=|>=|<>|=|<|>)[01]", literal))
            calendar_mask = ("TEXT(" in formula.upper() and re.fullmatch(
                r"(?:d{1,4}|m{1,5}|y{2,4}|h{1,2}|s{1,2}|[- /:])+", literal, re.I))
            if literal not in FORMULA_STRINGS and not rank_predicate and not calendar_mask:
                _fail("Unapproved formula string literal")
        if kind == "reference":
            ref = _reference(value, current)
            if ref[0] not in names:
                _fail("Formula refers to a removed or unapproved worksheet")
            refs.append(ref)
        if kind == "operator":
            depth += (value == "(") - (value == ")")
            if depth < 0:
                _fail("Unbalanced formula")
    if depth:
        _fail("Unbalanced formula")
    return refs


def _translate(formula, origin, target):
    oc, orow = _coordinate(origin)
    tc, trow = _coordinate(target)
    def shifted(address):
        match = re.fullmatch(r"(\$?)([A-Z]+)(\$?)([0-9]+)", address)
        col, row = _coordinate(address)
        col += 0 if match[1] else tc - oc
        row += 0 if match[3] else trow - orow
        if not 1 <= col <= 16384 or not 1 <= row <= 1048576:
            _fail("Shared formula translation would break a reference")
        letters = ""
        while col:
            col, digit = divmod(col - 1, 26)
            letters = chr(65 + digit) + letters
        return match[1] + letters + match[3] + str(row)
    out = []
    for kind, value in _tokens(formula):
        if kind == "reference":
            prefix, mark, address = value.rpartition("!")
            value = (prefix + mark if mark else "") + ":".join(shifted(a) for a in (address if mark else value).split(":"))
        out.append(value)
    return "".join(out)


def _formulas(sheet):
    masters = {}
    result = {}
    cells = sheet.findall(f"{{{MAIN}}}sheetData/{{{MAIN}}}row/{{{MAIN}}}c")
    for cell in cells:
        f = cell.find(f"{{{MAIN}}}f")
        if f is not None and f.get("t") == "shared" and f.text:
            if f.get("si") is None or f.get("si") in masters:
                _fail("Invalid shared formula group")
            masters[f.get("si")] = (cell.get("r"), f.text)
    for cell in cells:
        f = cell.find(f"{{{MAIN}}}f")
        if f is None:
            continue
        form = f.get("t", "normal")
        if set(f.attrib) - {"t", "si", "ref", "ca"} or form not in {"normal", "shared", "array"}:
            _fail("Unsupported array or formula metadata")
        if "ca" in f.attrib and f.get("ca") not in {"0", "1"}:
            _fail("Invalid formula recalculation flag")
        if form == "shared" and (not (f.get("si") or "").isdecimal()):
            _fail("Invalid shared formula index")
        if form != "shared" and "si" in f.attrib:
            _fail("Shared formula metadata on an unrelated formula")
        if form == "array":
            # The reviewed templates use one single-cell legacy array anchor.
            # Multi-cell spill areas need a separate ownership/overlap review;
            # treating them as scalar formulas would silently change Excel.
            if f.get("ref") != cell.get("r"):
                _fail("Unreviewed multi-cell array extent")
            _coordinate(f.get("ref", ""))
            if not f.text or not re.match(r"^TRANSPOSE\(", f.text, re.I):
                _fail("Unreviewed array operation")
        elif form == "normal" and "ref" in f.attrib:
            _fail("Unexpected scalar formula extent")
        formula = f.text
        if f.get("t") == "shared" and not formula:
            if f.get("si") not in masters:
                _fail("Orphan shared formula")
            origin, text = masters[f.get("si")]
            formula = _translate(text, origin, cell.get("r"))
        if not formula:
            _fail("Missing formula expression")
        # Shared formulas are deliberately expanded. Array identity, extent and
        # recalculation metadata must survive; cached <v> never does.
        attributes = {k: v for k, v in f.attrib.items() if k == "ca" or form == "array"}
        result[cell.get("r")] = (formula, attributes)
    return result


def _number(value):
    try:
        return Decimal(value).is_finite()
    except (InvalidOperation, TypeError):
        return False


def _layout(node):
    node = deepcopy(node)
    for item in node.iter():
        if _local(item.tag) not in LAYOUT_TAGS or (item.text or "").strip():
            _fail("Unsupported layout element")
        clean = {}
        for key, value in item.attrib.items():
            attr = _local(key)
            if attr in NUMERIC_ATTRS and (all(_number(v) for v in value.split(":"))):
                clean[attr] = value
            elif attr in {"ref", "sqref", "activeCell", "topLeftCell"}:
                for area in value.split():
                    for address in area.split(":"):
                        _coordinate(address)
                clean[attr] = value
            elif attr in ENUM_ATTRS and value in ENUM_ATTRS[attr]:
                clean[attr] = value
            elif attr in {"rgb", "indexed", "theme", "tint", "auto"} and (
                    re.fullmatch(r"[A-Fa-f0-9]{8}", value) if attr == "rgb" else _number(value)):
                clean[attr] = value
            elif key.startswith("{" + DOCREL + "}"):
                continue  # Printer-setting / drawing relationship, never retained.
            else:
                _fail("Unsupported layout attribute")
        item.attrib = clean
        item.text = None
        item.tail = None
    return node


def _format_code(code):
    for quoted in re.findall(r'"([^"]*)"', code):
        if quoted not in {"", "-", " ", "USD", "$", "%", "NA", "N/A", "(", ")"}:
            _fail("Unapproved custom number-format literal")
    bare = re.sub(r'"[^"]*"', "", code)
    if not re.fullmatch(r"[0-9#?.,%;: /()+\-*_=\\@ymdhHsSaApPeEgG\[\]$]*", bare):
        _fail("Unsupported custom number format")


def _styles(data):
    node = _normalize(_parse(data))
    if _local(node.tag) != "styleSheet":
        _fail("Invalid style part")
    for item in node.iter():
        tag = _local(item.tag)
        if tag not in STYLE_TAGS or (item.text or "").strip():
            _fail("Unsupported style content")
        for key, value in item.attrib.items():
            if key == "formatCode":
                _format_code(value)
            elif tag == "name" and key == "val":
                if value not in FONTS:
                    _fail("Unapproved font identifier")
            elif key == "name" and tag == "cellStyle":
                if value not in {"Normal", "Comma", "Currency", "Percent", "Hyperlink", "Followed Hyperlink"}:
                    _fail("Unapproved named cell style")
            elif key in {"rgb"} and re.fullmatch(r"[A-Fa-f0-9]{8}", value):
                pass
            elif _number(value):
                if key == "theme":
                    _fail("Theme-dependent styles need an explicitly reviewed theme")
            elif key in {"horizontal", "vertical", "style", "patternType", "val"} and value in {
                "general", "left", "right", "center", "centerContinuous", "justify", "fill",
                "distributed", "top", "bottom", "minor", "major", "none", "single", "double",
                "baseline", "superscript", "subscript", "solid", "gray125", "thin", "medium",
                "thick", "dashed", "dotted", "hair", "doubleAccounting", "singleAccounting",
            }:
                pass
            elif key in {"defaultTableStyle", "defaultPivotStyle"} and value in {"TableStyleMedium2", "PivotStyleLight16", ""}:
                pass
            else:
                _fail("Unsupported style attribute")
        item.tail = None
        item.text = None
    xfs = node.find(f"{{{MAIN}}}cellXfs")
    if xfs is None or not len(xfs):
        _fail("Missing cell styles")
    return _xml(node), len(xfs)


def _value(cell, strings):
    value = cell.find(f"{{{MAIN}}}v")
    if cell.get("t") == "s":
        try:
            index = int(value.text)
            if index < 0:
                raise ValueError
            return "s", strings[index]
        except (AttributeError, IndexError, ValueError):
            _fail("Invalid shared string reference")
    if cell.get("t") == "inlineStr":
        return "s", "".join(t.text or "" for t in cell.iter(f"{{{MAIN}}}t"))
    if cell.get("t") == "str":
        return "s", value.text or "" if value is not None else ""
    return cell.get("t", "n"), value.text if value is not None else None


def _is_input(role, ref):
    col, row = _coordinate(ref)
    letters = re.sub(r"[0-9]", "", ref)
    return role in {"TemplateByDay", PROTOTYPE} and row >= 17 and letters in INPUT_COLUMNS


def _constant(role, ref, kind, value):
    col, row = _coordinate(ref)
    daily = role in {"TemplateByDay", PROTOTYPE}
    if daily and row >= 17:
        if col == 1 and (row - 17) % 15 == 0:
            return "n", str(1 + ((row - 17) // 15) % 4)
        if col == 12:
            return "s", PANEL[(row - 17) % 15]
        return None
    if kind == "s" and value in LABELS:
        return "s", value
    return None


def _sanitize(data, kind):
    parts = _parts(data)
    if __package__:
        from .original_template_policy import has_marker as original_marker, canonicalize as original_canonical
    else:
        from original_template_policy import has_marker as original_marker, canonicalize as original_canonical
    if original_marker(parts):
        return original_canonical(data, flexible=kind == 'flexible')
    # A deliberately new release baseline is accepted only against its entire
    # public specification. This never grants clearance to old broken formulas.
    if __package__:
        from .repaired_template_policy import has_marker, canonicalize
    else:
        from repaired_template_policy import has_marker, canonicalize
    if has_marker(parts):
        return canonicalize(data, flexible=kind == 'flexible')
    workbook, sheets, strings = _model(parts)
    selected = {}
    for name, node in sheets:
        role = ALIASES.get(re.sub(r"[^a-z]", "", name.lower()))
        if role:
            if role in selected:
                _fail("Ambiguous structural worksheet")
            if kind == "standard" and name != role:
                _fail("Standard structural sheet names do not match the writer contract")
            selected[role] = (name, node)
    if set(selected) != set(ROLES):
        _fail("Missing approved structural worksheets")
    chosen = [(role, *selected[role]) for role in ROLES]
    if kind == "flexible":
        prototypes = [node for name, node in sheets if name == PROTOTYPE]
        if len(prototypes) > 1:
            _fail("Ambiguous flexible prototype")
        chosen.append((PROTOTYPE, PROTOTYPE, prototypes[0] if prototypes else deepcopy(selected["TemplateByDay"][1])))
    names = {name for _, name, _ in chosen}
    formula_maps = {name: _formulas(node) for _, name, node in chosen}
    references = []
    for role, name, node in chosen:
        for ref, (formula, attributes) in formula_maps[name].items():
            if not _is_input(role, ref):
                references.extend(_check_formula(formula, name, names))
    styles, style_count = _styles(parts.get("xl/styles.xml", b""))
    output = {"xl/styles.xml": styles}
    book = ET.Element(f"{{{MAIN}}}workbook")
    prop = workbook.find(f"{{{MAIN}}}workbookPr")
    if prop is not None and prop.get("date1904") in {"1", "true"}:
        ET.SubElement(book, f"{{{MAIN}}}workbookPr", date1904="1")
    sheet_list = ET.SubElement(book, f"{{{MAIN}}}sheets")
    rels = ET.Element(f"{{{REL}}}Relationships")
    types = ET.Element(f"{{{CONTENT}}}Types")
    ET.SubElement(types, f"{{{CONTENT}}}Default", Extension="rels", ContentType="application/vnd.openxmlformats-package.relationships+xml")
    ET.SubElement(types, f"{{{CONTENT}}}Default", Extension="xml", ContentType="application/xml")
    def override(part, content):
        ET.SubElement(types, f"{{{CONTENT}}}Override", PartName="/" + part, ContentType=content)
    override("xl/workbook.xml", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml")
    override("xl/styles.xml", "application/vnd.openxmlformats-officedocument.spreadsheetml.styles+xml")
    for index, (role, name, source) in enumerate(chosen, 1):
        target = f"xl/worksheets/sheet{index}.xml"
        doc = ET.Element(f"{{{MAIN}}}worksheet")
        seen = set()
        body = None
        for child in source:
            tag = _local(child.tag)
            if tag == "sheetData":
                if body is not None:
                    _fail("Duplicate worksheet body")
                body = ET.SubElement(doc, f"{{{MAIN}}}sheetData")
                for oldrow in child:
                    if _local(oldrow.tag) != "row":
                        _fail("Unsupported worksheet body")
                    row = _layout(ET.Element(f"{{{MAIN}}}row", oldrow.attrib))
                    body.append(row)
                    for oldcell in oldrow:
                        if _local(oldcell.tag) != "c":
                            _fail("Unsupported row content")
                        ref = oldcell.get("r", "")
                        _coordinate(ref)
                        if ref in seen:
                            _fail("Duplicate worksheet cell")
                        seen.add(ref)
                        cell = ET.SubElement(row, f"{{{MAIN}}}c", r=ref)
                        style = oldcell.get("s")
                        if style is not None:
                            if not style.isdecimal() or not 0 <= int(style) < style_count:
                                _fail("Invalid style index")
                            cell.set("s", style)
                        formula = formula_maps[name].get(ref)
                        if formula is not None and not _is_input(role, ref):
                            ET.SubElement(cell, f"{{{MAIN}}}f", formula[1]).text = formula[0]
                            continue
                        val_kind, value = _value(oldcell, strings)
                        constant = _constant(role, ref, val_kind, value) if value is not None else None
                        if constant:
                            if constant[0] == "s":
                                cell.set("t", "inlineStr")
                                inline = ET.SubElement(cell, f"{{{MAIN}}}is")
                                ET.SubElement(inline, f"{{{MAIN}}}t").text = constant[1]
                            else:
                                ET.SubElement(cell, f"{{{MAIN}}}v").text = constant[1]
                        elif value not in (None, "") and not _is_input(role, ref):
                            c, r = _coordinate(ref)
                            if any(s == name and min(a[0], b[0]) <= c <= max(a[0], b[0])
                                   and min(a[1], b[1]) <= r <= max(a[1], b[1]) for s, a, b in references):
                                _fail("Ambiguous literal calculation control needs explicit review")
            elif tag in LAYOUT_TAGS:
                doc.append(_layout(child))
            elif tag == "autoFilter":
                ref = child.get("ref", "")
                for address in ref.split(":"):
                    _coordinate(address)
                ET.SubElement(doc, f"{{{MAIN}}}autoFilter", ref=ref)
            elif tag == "conditionalFormatting":
                # Rules can contain business thresholds, strings and formulas.
                _fail("Conditional formatting needs explicit rule clearance")
            elif tag in {"dataValidations", "drawing", "legacyDrawing", "legacyDrawingHF", "headerFooter",
                         "hyperlinks", "extLst", "AlternateContent", "tableParts", "oleObjects",
                         "controls", "sheetProtection", "protectedRanges", "webPublishItems",
                         "rowBreaks", "colBreaks", "ignoredErrors", "customSheetViews"}:
                continue
            else:
                _fail("Unsupported worksheet feature")
        if body is None:
            _fail("Missing worksheet body")
        if role in {"TemplateByDay", PROTOTYPE}:
            cp_header = next((c for c in body.iter(f"{{{MAIN}}}c") if c.get("r") == "L16"), None)
            if cp_header is None or _value(cp_header, [])[1] not in {"CP", "Counterparty", "Counterparties"}:
                _fail("Prototype does not match the flexible layout contract")
            if not all(any(c.get("r") == f"L{r}" for c in body.iter(f"{{{MAIN}}}c")) for r in range(17, 32)):
                _fail("Prototype lacks its complete first counterparty style block")
        output[target] = _xml(doc)
        ET.SubElement(sheet_list, f"{{{MAIN}}}sheet", name=name, sheetId=str(index), attrib={f"{{{DOCREL}}}id": f"rId{index}"})
        ET.SubElement(rels, f"{{{REL}}}Relationship", Id=f"rId{index}", Type=DOCREL + "/worksheet", Target=f"worksheets/sheet{index}.xml")
        override(target, "application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml")
    ET.SubElement(book, f"{{{MAIN}}}calcPr", calcId="0", fullCalcOnLoad="1", forceFullCalc="1", calcMode="auto")
    ET.SubElement(rels, f"{{{REL}}}Relationship", Id="styles", Type=DOCREL + "/styles", Target="styles.xml")
    rootrels = ET.Element(f"{{{REL}}}Relationships")
    ET.SubElement(rootrels, f"{{{REL}}}Relationship", Id="workbook", Type=DOCREL + "/officeDocument", Target="xl/workbook.xml")
    output.update({"xl/workbook.xml": _xml(book), "xl/_rels/workbook.xml.rels": _xml(rels),
                   "_rels/.rels": _xml(rootrels), "[Content_Types].xml": _xml(types)})
    archive = io.BytesIO()
    with zipfile.ZipFile(archive, "w", compression=zipfile.ZIP_DEFLATED) as package:
        for path, content in sorted(output.items()):
            info = zipfile.ZipInfo(path, date_time=(1980, 1, 1, 0, 0, 0))
            info.compress_type = zipfile.ZIP_DEFLATED
            package.writestr(info, content)
    return archive.getvalue()


def validate_release_templates(template_root: Path) -> dict:
    """Validate both canonical packages, ignoring any caller-supplied receipt.

    No source is copied or modified. Extra ZIP members, hidden historical sheets,
    metadata, names, comments, links, shared strings and formula caches all cause
    rejection even if their workbook hashes have a matching forged receipt.
    """
    root = Path(template_root)
    if (root / "templates").is_dir():
        root = root / "templates"
    if not root.is_dir() or {p.name for p in root.iterdir()} != {STANDARD, FLEXIBLE}:
        _fail("Release template directory must contain exactly two workbooks")
    receipt = {"schema_version": 1, "files": {}}
    for filename, kind in ((STANDARD, "standard"), (FLEXIBLE, "flexible")):
        path = root / filename
        if path.is_symlink() or not path.is_file():
            _fail("Release template must be a regular local file")
        data = path.read_bytes()
        canonical = _sanitize(data, kind)
        # Compare the container too: ZIP comments, member extra fields, duplicate
        # records and appended bytes must not become an unexamined archive.
        if data != canonical:
            _fail("Workbook is not a cleared canonical template")
        receipt["files"]["templates/" + filename] = hashlib.sha256(data).hexdigest()
    return receipt


def prepare_release_templates(source_root: Path, destination: Path) -> dict:
    """Build exactly two cleared templates and a schema-1 hash receipt.

    destination must not exist, including dangling symlinks. Both packages must
    pass in memory before destination is created. A failed write removes only
    the three owned output files and the two newly created directories.
    """
    destination = Path(destination)
    if os.path.lexists(destination):
        raise FileExistsError("Release destination already exists")
    source = Path(source_root).resolve() / "templates"
    target = destination.resolve()
    if target == source or source in target.parents or target in source.parents:
        _fail("Release destination overlaps source templates")
    prepared = {}
    for filename, kind in ((STANDARD, "standard"), (FLEXIBLE, "flexible")):
        path = source / filename
        if path.is_symlink() or not path.is_file():
            _fail("Missing or nonlocal source template")
        prepared[filename] = _sanitize(path.read_bytes(), kind)
    receipt = {"schema_version": 1, "files": {
        "templates/" + name: hashlib.sha256(data).hexdigest() for name, data in prepared.items()}}
    destination.mkdir(exist_ok=False)
    templates = destination / "templates"
    created = []
    try:
        templates.mkdir()
        for filename, data in prepared.items():
            path = templates / filename
            with path.open("xb") as handle:
                created.append(path)
                handle.write(data)
        receipt_path = destination / "template-clearance.json"
        with receipt_path.open("x", encoding="utf-8", newline="\n") as handle:
            created.append(receipt_path)
            json.dump(receipt, handle, indent=2, sort_keys=True)
            handle.write("\n")
        if validate_release_templates(templates) != receipt:
            _fail("Post-write template verification failed")
        return receipt
    except BaseException:
        for path in reversed(created):
            path.unlink()
        if templates.exists():
            templates.rmdir()
        destination.rmdir()
        raise


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source-root", type=Path, required=True)
    parser.add_argument("--destination", type=Path, required=True)
    args = parser.parse_args(argv)
    try:
        receipt = prepare_release_templates(args.source_root, args.destination)
    except (ValueError, OSError):
        print("Template clearance failed; no release is approved.")
        return 2
    print(json.dumps(receipt, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
