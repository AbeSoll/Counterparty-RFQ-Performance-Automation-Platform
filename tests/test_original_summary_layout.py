"""Synthetic OOXML and read-only public clean_v2 export integration tests."""
from copy import deepcopy
from decimal import Decimal
from pathlib import Path
import re
import tempfile
import unittest
from unittest.mock import patch
import xml.etree.ElementTree as ET
from zipfile import ZipFile, ZipInfo

import release_workbook as report


NS = report.NS
S = "{" + report.MAIN + "}"
LIVE = "xl/worksheets/sheet1.xml"
FEED = "xl/worksheets/sheet2.xml"
CP_COLUMNS = dict(zip("CDEFGHIJLMNOPQR", (
    "ANZ", "BNP", "CITI", "CIMB/I", "JPM", "MACQ", "MLIL", "MSCG",
    "SCBB/S", "TOTSA", "NATIXIS", "ENGIE", "SUMI", "MERC", "ICBC",
)))
METRICS = {
    14: ("Against BBG", "raw_avg_delta_bbg", "C"),
    15: ("Against Best", "raw_avg_delta_best", "D"),
    16: ("Responsiveness", "raw_avg_speed_minutes", "E"),
    17: ("# of quotes", "total_quotes", "F"),
    18: ("# best quote", "best_quote_count", "G"),
    19: ("BBG rank", "rank_bbg", "H"),
    20: ("Best rank", "rank_best", "I"),
    21: ("Weighted score", "weighted_score", "N"),
    22: ("RANK", "rank", "O"),
}
NOTE = "System export snapshot. Update RFQs in the application and export again."


def cell(row, ref, value=None, style="1"):
    result = ET.SubElement(row, S + "c", r=ref, s=style)
    if isinstance(value, str):
        result.set("t", "inlineStr")
        ET.SubElement(ET.SubElement(result, S + "is"), S + "t").text = value
    elif value is not None:
        ET.SubElement(result, S + "v").text = str(value)
    return result


def cells(xml):
    return {c.get("r"): c for c in ET.fromstring(xml).findall("s:sheetData/s:row/s:c", NS)}


def value(c):
    if c.get("t") == "inlineStr":
        return "".join(t.text or "" for t in c.findall("s:is//s:t", NS))
    number = c.findtext("s:v", namespaces=NS)
    return Decimal(number) if number is not None else None


def synthetic_metrics(names=None):
    rankings = []
    for i, cp in enumerate(names or reversed(tuple(CP_COLUMNS.values())), 1):
        ranking = {key: Decimal(i) for key in report._KEYS}
        ranking.update(cp_name=cp, isda_category=report.CP_CLASSIFICATION.get(cp, "Unclassified"),
                       raw_avg_delta_bbg=Decimal("-0.1234567890123456789012345") * i,
                       raw_avg_delta_best=Decimal("0.00001234567890123456789") * i,
                       raw_avg_speed_minutes=Decimal("1500.1234567890123456789") + i,
                       weighted_score=Decimal("1.234567890123456789"), rank=i)
        rankings.append(ranking)
    return dict(rankings=rankings, effective_weights={"bbg": Decimal("0.2")},
                ranking_status="synthetic ranking status", calculation_version="synthetic-v2",
                session_count=1, selected_session_ids=["synthetic-rfq"])


def package_parts():
    book = ET.Element(S + "workbook")
    sheets = ET.SubElement(book, S + "sheets")
    ET.SubElement(sheets, S + "sheet", name="Live_Summary", sheetId="1",
                  **{"{" + report.DOCREL + "}id": "rId1"})
    ET.SubElement(sheets, S + "sheet", name=report.FEED_SHEET, sheetId="2", state="hidden",
                  **{"{" + report.DOCREL + "}id": "rId2"})
    names = ET.SubElement(book, S + "definedNames")
    ET.SubElement(names, S + "definedName", name="RFQ_ORIGINAL_LAYOUT_V2").text = "1"
    rels = ET.Element("{" + report.REL + "}Relationships")
    for n in (1, 2):
        ET.SubElement(rels, "{" + report.REL + "}Relationship", Id=f"rId{n}",
                      Type=report.DOCREL + "/worksheet", Target=f"worksheets/sheet{n}.xml")
    styles = ET.Element(S + "styleSheet")
    formats = ET.SubElement(styles, S + "numFmts", count="1")
    ET.SubElement(formats, S + "numFmt", numFmtId="164", formatCode="[hh]:mm:ss")
    xfs = ET.SubElement(styles, S + "cellXfs", count="5")
    for fmt in ("0", "0", "164", "0", "21"):
        ET.SubElement(xfs, S + "xf", numFmtId=fmt)
    ET.SubElement(xfs[3], S + "protection", locked="0")
    live = ET.Element(S + "worksheet", {"customAttribute": "preserve-me"})
    ET.SubElement(live, S + "dimension", ref="A1:R30")
    views = ET.SubElement(live, S + "sheetViews")
    ET.SubElement(views, S + "sheetView", workbookViewId="0", showGridLines="0")
    columns = ET.SubElement(live, S + "cols")
    ET.SubElement(columns, S + "col", min="1", max="17", width="12", customWidth="1")
    ET.SubElement(columns, S + "col", min="18", max="18", width="19.25", customWidth="1", style="1")
    data = ET.SubElement(live, S + "sheetData")
    for n in (1, 2, 3, 4, 9, 12, 13, *range(14, 23), 30):
        row = ET.SubElement(data, S + "row", r=str(n), ht="24", customHeight="1")
        if n in (1, 9, 30):
            cell(row, f"A{n}", "preserve synthetic decoration")
        elif n in (2, 3):
            cell(row, f"B{n}", "Selected RFQs" if n == 2 else "Ranking status")
            cell(row, f"C{n}")
        elif n == 4:
            cell(row, "B4", NOTE)
        elif n == 12:
            for col in "CDEFGHIJKLMNOPQR":
                cell(row, f"{col}12", {"C": "ISDA", "N": "Non-ISDA"}.get(col))
        elif n == 13:
            cell(row, "A13", "preserve synthetic side note")
            cell(row, "B13", "CP")
            for col in "CDEFGHIJKLMNOPQR":
                cell(row, f"{col}13", CP_COLUMNS.get(col))
        else:
            cell(row, f"B{n}", METRICS[n][0])
            for col in "CDEFGHIJKLMNOPQR":
                cell(row, f"{col}{n}", style="2" if n == 16 else "1")
    ET.SubElement(live, S + "sheetProtection", sheet="1", objects="1", scenarios="1")
    merges = ET.SubElement(live, S + "mergeCells", count="3")
    for ref in ("B4:R4", "C12:M12", "N12:R12"):
        ET.SubElement(merges, S + "mergeCell", ref=ref)
    ET.SubElement(live, S + "pageMargins", left="0.4", right="0.4", top="0.5", bottom="0.5")
    feed = ET.Element(S + "worksheet")
    ET.SubElement(feed, S + "dimension", ref="A1:Q23")
    data = ET.SubElement(feed, S + "sheetData")
    for n in range(8, 24):
        row = ET.SubElement(data, S + "row", r=str(n), ht="18")
        for col, header in zip(report._COLS, report.HEADERS):
            cell(row, f"{col}{n}", header if n == 8 else None, "2" if col == "E" else "1")
    return {"xl/workbook.xml": book, "xl/_rels/workbook.xml.rels": rels,
            "xl/styles.xml": styles, LIVE: live, FEED: feed,
            "xl/worksheets/unaffected.xml": b"synthetic untouched package part",
            "xl/vbaProject.bin": b"synthetic opaque macro bytes"}


def original_style_parts(alignment="centerContinuous"):
    """Synthetic anchors, trailing blank cells, and full-width column ranges."""
    parts = package_parts()
    xfs = parts["xl/styles.xml"].find("s:cellXfs", NS)
    style = str(len(xfs))
    ET.SubElement(ET.SubElement(xfs, S + "xf", numFmtId="0"), S + "alignment", horizontal=alignment)
    xfs.set("count", str(len(xfs)))
    live = parts[LIVE]
    merges = live.find("s:mergeCells", NS)
    merges[:] = [ET.Element(S + "mergeCell", ref="B4:R4")]
    merges.set("count", "1")
    for row in live.findall("s:sheetData/s:row", NS):
        number = int(row.get("r"))
        if number == 12:
            for c in row:
                c.set("s", style)
                report._set_value(c, {"C12": "ISDA CP", "N12": "NON-ISDA CP"}.get(c.get("r")))
        if 12 <= number <= 22:
            for col in range(19, 57):
                cell(row, f"{report._column_name(col)}{number}", style="4" if number == 16 else "1")
    live.find("s:dimension", NS).set("ref", "A1:BD30")
    columns = live.find("s:cols", NS)
    columns[1].set("width", "10.16")
    ET.SubElement(columns, S + "col", min="19", max="19", width="10.08", customWidth="1", style="3")
    ET.SubElement(columns, S + "col", min="20", max="16384", width="8.43", customWidth="1", hidden="1")
    return parts


class OriginalSummaryLayoutTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="rfq-v2-synthetic-", dir=Path(__file__).parent)
        self.addCleanup(temporary.cleanup)
        self.folder = Path(temporary.name)
        self.path = self.folder / "synthetic.xlsm"

    def write_package(self, parts=None):
        with ZipFile(self.path, "w") as archive:
            archive.comment = b"synthetic archive comment"
            for name, content in (parts or package_parts()).items():
                info = ZipInfo(name, (2026, 1, 1, 0, 0, 0))
                info.external_attr = 0o600 << 16
                archive.writestr(info, content if isinstance(content, bytes) else ET.tostring(content))
        return self.read_package()

    def read_package(self):
        with ZipFile(self.path) as archive:
            return {name: archive.read(name) for name in archive.namelist()}

    def export(self, metrics=None, path=None):
        metrics = metrics if metrics is not None else synthetic_metrics()
        sessions = [({"session_id": "synthetic-input", "date": "2026-01-02"}, {})]
        with patch.object(report, "_metrics", return_value=(metrics, "synthetic scope label")) as calculate:
            result = report.attach_release_summary(path or self.path, sessions,
                                                   include_synthetic=False, insight_scores={"ANZ": 0})
        calculate.assert_called_once_with(sessions, False, {"ANZ": 0})
        return result

    def assert_parity(self, parts, metrics):
        live, feed = cells(parts[LIVE]), cells(parts[FEED])
        by_cp = {ranking["cp_name"]: ranking for ranking in metrics["rankings"]}
        feed_by_cp = {value(c): int(ref[1:]) for ref, c in feed.items()
                      if ref.startswith("A") and int(ref[1:]) >= 9 and value(c) is not None}
        for ref, header in live.items():
            if not ref.endswith("13") or ref in ("A13", "B13", "K13"):
                continue
            col, cp = ref[:-2], value(header)
            if cp is None or cp == "":
                continue
            for number, (_, key, feed_col) in METRICS.items():
                expected = by_cp[cp][key] if cp in by_cp else None
                if key == "weighted_score" and cp in by_cp:
                    expected = by_cp[cp].get("raw_weighted_score", expected)
                if expected == "-":
                    expected = None
                if expected is not None:
                    expected = expected / 1440 if number == 16 else expected
                    expected = Decimal(str(expected))
                self.assertEqual(value(live[f"{col}{number}"]), expected, (cp, key))
                if cp in feed_by_cp:
                    self.assertEqual(value(live[f"{col}{number}"]), value(feed[f"{feed_col}{feed_by_cp[cp]}"]))

    def test_canonical_position_and_raw_metric_feed_parity(self):
        self.write_package()
        metrics = synthetic_metrics()
        self.assertEqual(self.export(metrics, str(self.path)), str(self.path))
        parts = self.read_package()
        self.assert_parity(parts, metrics)
        live = cells(parts[LIVE])
        self.assertEqual({col: value(live[f"{col}13"]) for col in CP_COLUMNS}, CP_COLUMNS)
        self.assertEqual(value(live["C2"]), "synthetic scope label")
        self.assertEqual(value(live["C3"]), metrics["ranking_status"])
        self.assertEqual(value(live["B4"]), NOTE)
        self.assertEqual(value(live["K16"]), None)
        self.assertFalse(ET.fromstring(parts[LIVE]).findall(".//s:f", NS))

    def test_preserves_layout_unaffected_cells_parts_and_zip_metadata(self):
        before = self.write_package()
        with ZipFile(self.path) as archive:
            metadata = [(i.filename, i.date_time, i.external_attr) for i in archive.infolist()]
        self.export()
        after = self.read_package()
        for name in before.keys() - {LIVE, FEED}:
            self.assertEqual(before[name], after[name], name)
        for name in (LIVE, FEED):
            self.assertEqual(report._SHEET_DATA.sub(b"DATA", before[name]),
                             report._SHEET_DATA.sub(b"DATA", after[name]))
        # Exact byte preservation, including gap cells and literal labels.
        owned = {"C2", "C3", *(f"{c}{n}" for c in CP_COLUMNS for n in METRICS)}
        fragments = lambda xml: {re.search(rb'\br="([A-Z]+\d+)"', m[0])[1].decode(): m[0]
                                 for m in report._CELL.finditer(xml)}
        old_cells, new_cells = fragments(before[LIVE]), fragments(after[LIVE])
        for ref in old_cells.keys() - owned:
            self.assertEqual(old_cells[ref], new_cells[ref], ref)
        with ZipFile(self.path) as archive:
            self.assertEqual(archive.comment, b"synthetic archive comment")
            self.assertEqual(metadata, [(i.filename, i.date_time, i.external_attr) for i in archive.infolist()])

    def test_zero_null_absent_and_refresh_clear_stale_metrics(self):
        self.write_package()
        self.export()
        metrics = synthetic_metrics(["ANZ", "BNP"])
        for key in report._KEYS[2:]:
            metrics["rankings"][0][key] = 0
            metrics["rankings"][1][key] = None
        self.export(metrics)
        parts = self.read_package()
        self.assert_parity(parts, metrics)
        live = cells(parts[LIVE])
        for n in METRICS:
            self.assertEqual(value(live[f"C{n}"]), 0)
            self.assertIsNotNone(live[f"C{n}"].find("s:v", NS))
            self.assertIsNone(value(live[f"D{n}"]))
            self.assertIsNone(value(live[f"R{n}"]))

    def test_v2_feed_and_summary_use_raw_weighted_score_without_rounding(self):
        self.write_package()
        metrics = synthetic_metrics(["ANZ", "BNP", "CITI", "CIMB/I", "JPM"])
        raw_score = Decimal("1.666666666666666666666666667")
        for ranking, raw in zip(metrics["rankings"], (raw_score, 0, None, "-")):
            ranking.update(weighted_score=Decimal("1.67"), raw_weighted_score=raw)
        original = deepcopy(metrics)
        self.export(metrics)
        parts = self.read_package()
        self.assert_parity(parts, metrics)
        live, feed = cells(parts[LIVE]), cells(parts[FEED])
        for col, row, expected in (("C", 9, raw_score), ("D", 10, 0), ("E", 11, None),
                                   ("F", 12, None), ("G", 13, metrics["rankings"][4]["weighted_score"])):
            self.assertEqual(value(live[f"{col}21"]), expected)
            self.assertEqual(value(feed[f"N{row}"]), expected)
        self.assertEqual(live["C21"].findtext("s:v", namespaces=NS), str(raw_score))
        self.assertEqual(feed["N9"].findtext("s:v", namespaces=NS), str(raw_score))
        self.assertEqual(metrics, original)

    def test_unknown_counterparties_extend_past_z_with_copied_styles_and_widths(self):
        before = self.write_package()
        names = [f"SYNTHETIC CP {i:02}" for i in range(12)]
        metrics = synthetic_metrics([*CP_COLUMNS.values(), *names])
        metrics["rankings"][15]["isda_category"] = "Non-ISDA"
        self.export(metrics)
        after = self.read_package()
        self.assert_parity(after, metrics)
        live = ET.fromstring(after[LIVE])
        output = cells(after[LIVE])
        self.assertEqual(live.find("s:dimension", NS).get("ref"), "A1:AD30")
        self.assertEqual(value(output["S13"]), names[0])
        self.assertEqual(value(output["AD13"]), names[-1])
        self.assertEqual(value(output["S12"]), "Non-ISDA")
        self.assertEqual(value(output["T12"]), "Unclassified")
        for n in range(12, 23):
            self.assertEqual(output[f"S{n}"].get("s"), output[f"R{n}"].get("s"))
        for column in live.findall("s:cols/s:col", NS)[2:]:
            self.assertEqual(column.get("width"), "19.25")
            self.assertEqual(column.get("style"), "1")
        self.assertEqual(ET.fromstring(before[LIVE]).find("s:mergeCells", NS).attrib,
                         live.find("s:mergeCells", NS).attrib)
        # Repeat exports do not duplicate headers/widths or retain stale data.
        self.export(synthetic_metrics(["ANZ"]))
        refreshed = cells(self.read_package()[LIVE])
        self.assertEqual(value(refreshed["AD13"]), names[-1])
        self.assertIsNone(value(refreshed["AD14"]))

    def test_original_anchor_categories_and_blank_header_cells_are_preserved(self):
        for alignment in ("left", "centerContinuous"):
            with self.subTest(alignment=alignment):
                parts = original_style_parts(alignment)
                # The public ATM export can omit this optional OOXML element.
                parts[FEED].remove(parts[FEED].find("s:dimension", NS))
                before = self.write_package(parts)
                self.export()
                after = self.read_package()
                self.assert_parity(after, synthetic_metrics())
                self.assertEqual(before["xl/styles.xml"], after["xl/styles.xml"])
                for name in (LIVE, FEED):
                    self.assertEqual(report._SHEET_DATA.sub(b"DATA", before[name]),
                                     report._SHEET_DATA.sub(b"DATA", after[name]))
                original_row = report._rows(ET.fromstring(before[LIVE]))[12]
                output_row = report._rows(ET.fromstring(after[LIVE]))[12]
                self.assertEqual(ET.tostring(original_row), ET.tostring(output_row))
                self.assertEqual(value(cells(after[LIVE])["C12"]), "ISDA CP")
                self.assertEqual(value(cells(after[LIVE])["N12"]), "NON-ISDA CP")

    def test_unknown_widths_split_full_ranges_and_preserve_unused_columns(self):
        for matching_s in (False, True):
            with self.subTest(matching_s=matching_s):
                parts = original_style_parts()
                definitions = parts[LIVE].find("s:cols", NS)
                if matching_s:
                    definitions[2].attrib = {**definitions[1].attrib, "min": "19", "max": "19"}
                before = self.write_package(parts)
                metrics = synthetic_metrics(["ANZ", "SYNTHETIC NEW CP A", "SYNTHETIC NEW CP B"])
                self.export(metrics)
                after = self.read_package()
                self.assert_parity(after, metrics)
                output = cells(after[LIVE])
                for row in range(13, 23):
                    self.assertEqual(output[f"S{row}"].get("s"), output[f"R{row}"].get("s"))
                    self.assertEqual(output[f"T{row}"].get("s"), output[f"R{row}"].get("s"))
                actual = ET.fromstring(after[LIVE]).findall("s:cols/s:col", NS)
                for number in (18, 19, 20, 21, 56, 16384):
                    matches = [c for c in actual if int(c.get("min")) <= number <= int(c.get("max"))]
                    self.assertEqual(len(matches), 1, number)
                    expected = definitions[1] if number <= 20 else definitions[3]
                    self.assertEqual({k: v for k, v in matches[0].attrib.items() if k not in ("min", "max")},
                                     {k: v for k, v in expected.attrib.items() if k not in ("min", "max")})
                before_cols = re.search(rb'<(?:\w+:)?cols\b.*?</(?:\w+:)?cols>', before[LIVE]).group()
                after_cols = re.search(rb'<(?:\w+:)?cols\b.*?</(?:\w+:)?cols>', after[LIVE]).group()
                for i in (0, 1, *([2] if matching_s else [])):
                    self.assertIn(list(report._COLUMN.finditer(before_cols))[i][0], after_cols)
                # Unused styled cells and all surrounding layout remain intact.
                for ref in ("U13", "BD16", "K16"):
                    self.assertEqual(ET.tostring(cells(before[LIVE])[ref]), ET.tostring(output[ref]))
                scrub = lambda xml: report._SHEET_DATA.sub(b"DATA", re.sub(
                    rb'<(?:\w+:)?cols\b.*?</(?:\w+:)?cols>', b"COLS", xml))
                self.assertEqual(scrub(before[LIVE]), scrub(after[LIVE]))
                self.export(metrics)
                self.assertEqual(self.read_package()[LIVE], after[LIVE])

    def test_both_schema_routes_use_existing_metrics_dispatch(self):
        for schema, engine in ((1, "calculate_monthly_summary"), (2, "calculate_flexible_cumulative")):
            with self.subTest(schema=schema):
                self.write_package()
                metrics = synthetic_metrics(["ANZ"])
                session = {"session_id": "synthetic-rfq", "date": "2026-01-02",
                           "structure_schema_version": schema}
                with patch.object(report, engine, return_value=metrics) as calculate:
                    report.attach_release_summary(self.path, [(session, {})])
                calculate.assert_called_once()
                self.assert_parity(self.read_package(), metrics)
                self.assertIn("Standard ATM" if schema == 1 else "Flexible", value(cells(self.read_package()[LIVE])["C2"]))

    def test_actual_standard_metrics_match_the_exported_snapshot(self):
        self.write_package()
        session = {"session_id": "synthetic-rfq", "date": "2026-01-02", "rfq_t": "10:00:00",
                   "tenors": ["Q1 2027"], "bands": ["ATM"],
                   "bbg_benchmarks": {"Q1 2027|ATM": {"premium": "2.123456789", "strike": "70"}}}
        approved = {cp: {"rfq_a": "10:01:01", "quotes": [{"tenor": "Q1 2027", "band": "ATM",
                    "premium": premium, "strike": "70", "quoted_at": "10:01:01"}]}
                    for cp, premium in (("ANZ", "1.123456789"), ("BNP", "1.234567891"))}
        sessions = [(session, approved)]
        metrics, label = report._metrics(sessions, True, None)
        self.assertEqual(sum(r["total_quotes"] for r in metrics["rankings"]), 2)
        report.attach_release_summary(self.path, sessions)
        self.assert_parity(self.read_package(), metrics)
        self.assertEqual(value(cells(self.read_package()[LIVE])["C2"]), label)
        self.assertIsNone(value(cells(self.read_package()[LIVE])["R22"]))

    def test_public_clean_v2_standard_and_flexible_exports(self):
        from excel_writer import RFQExcelWriter
        from rfq_platform.application.flexible_excel import export_flexible_session_to_excel
        from tests.flexible_rfq_helpers import flexible_example, legacy_example

        for flexible in (False, True):
            with self.subTest(flexible=flexible):
                session, responses = flexible_example() if flexible else legacy_example()
                output = self.folder / ("flexible.xlsx" if flexible else "standard.xlsx")
                if flexible:
                    export_flexible_session_to_excel(session, responses, output)
                else:
                    RFQExcelWriter().export_session(session, responses, output)
                with ZipFile(output) as archive:
                    book = report._xml(archive.read("xl/workbook.xml"))
                    rels = report._xml(archive.read("xl/_rels/workbook.xml.rels"))
                    live = report._sheet_part(book, rels, "Live_Summary", archive.namelist())
                    feed = report._sheet_part(book, rels, report.FEED_SHEET, archive.namelist())
                    parts = {LIVE: archive.read(live), FEED: archive.read(feed)}
                metrics, _ = report._metrics([(session, responses)], True, None)
                self.assert_parity(parts, metrics)
                summary = cells(parts[LIVE])
                self.assertEqual(value(summary["B13"]), "CP")
                # The cleaned public assets retain the original anchor text.
                self.assertEqual(value(summary["C12"]), "ISDA CP")
                self.assertEqual(value(summary["N12"]), "NON-ISDA CP")
                extended = {**metrics, "rankings": [*metrics["rankings"],
                            *synthetic_metrics(["SYNTHETIC PUBLIC CP"])["rankings"]]}
                with patch.object(report, "_metrics", return_value=(extended, "synthetic extended scope")):
                    report.attach_release_summary(output, [(session, responses)])
                with ZipFile(output) as archive:
                    parts = {LIVE: archive.read(live), FEED: archive.read(feed)}
                self.assert_parity(parts, extended)
                self.assertEqual(value(cells(parts[LIVE])["S13"]), "SYNTHETIC PUBLIC CP")

    def test_public_exports_normalize_mli_alias_before_metrics_and_ranking(self):
        from excel_writer import RFQExcelWriter
        from rfq_platform.application.flexible_excel import export_flexible_session_to_excel
        from tests.flexible_rfq_helpers import flexible_example, legacy_example

        for flexible in (False, True):
            with self.subTest(flexible=flexible):
                session, approved = flexible_example() if flexible else legacy_example()
                approved["MLI"] = {**deepcopy(approved["ANZ"]), "cp_name": "MLI"}
                original = deepcopy((session, approved))
                canonical = {"ANZ": deepcopy(approved["ANZ"]),
                             "MLIL": {**deepcopy(approved["MLI"]), "cp_name": "MLIL"}}
                expected, _ = report._metrics([(session, canonical)], True, None)
                output = self.folder / ("alias-flexible.xlsx" if flexible else "alias-standard.xlsx")
                with patch.object(report, "_metrics", wraps=report._metrics) as calculate:
                    if flexible:
                        export_flexible_session_to_excel(session, approved, output)
                    else:
                        RFQExcelWriter().export_session(session, approved, output)
                calculate.assert_called_once()
                actual_approved = calculate.call_args.args[0][0][1]
                self.assertIn("MLIL", actual_approved)
                self.assertNotIn("MLI", actual_approved)
                self.assertEqual(actual_approved["MLIL"]["cp_name"], "MLIL")
                self.assertEqual((session, approved), original)
                with ZipFile(output) as archive:
                    book = report._xml(archive.read("xl/workbook.xml"))
                    rels = report._xml(archive.read("xl/_rels/workbook.xml.rels"))
                    live = report._sheet_part(book, rels, "Live_Summary", archive.namelist())
                    feed = report._sheet_part(book, rels, report.FEED_SHEET, archive.namelist())
                    parts = {LIVE: archive.read(live), FEED: archive.read(feed)}
                self.assert_parity(parts, expected)
                summary = cells(parts[LIVE])
                self.assertGreater(value(summary["I17"]), 0)
                self.assertIsNotNone(value(summary["I22"]))
                names = [value(c) for ref, c in cells(parts[FEED]).items()
                         if re.fullmatch(r"A(?:9|[1-9]\d+)", ref)]
                self.assertEqual(names.count("MLIL"), 1)
                self.assertNotIn("MLI", names)

    def test_alias_inputs_preserve_snapshot_classification_and_insight_scores(self):
        self.write_package()
        session = {"session_id": "synthetic-alias", "date": "2026-01-02",
                   "counterparty_snapshot": {"MLI": {"classification": "Non-ISDA", "active": True}},
                   "insight_ratings": {"MLI": 0}}
        approved = {"MLI": {"cp_name": "MLI", "quotes": []}}
        scores = {"MLI": 0}
        original = deepcopy((session, approved, scores))
        with patch.object(report, "_metrics", return_value=(synthetic_metrics(), "synthetic scope")) as calculate:
            report.attach_release_summary(self.path, [(session, approved)], insight_scores=scores)
        normalized, _, insights = calculate.call_args.args
        normalized_session, normalized_approved = normalized[0]
        self.assertEqual(normalized_session["counterparty_snapshot"],
                         {"MLIL": {"classification": "Non-ISDA", "active": True}})
        self.assertEqual(normalized_session["insight_ratings"], {"MLIL": 0})
        self.assertEqual(normalized_approved, {"MLIL": {"cp_name": "MLIL", "quotes": []}})
        self.assertEqual(insights, {"MLIL": 0})
        self.assertEqual((session, approved, scores), original)

    def test_conflicting_alias_inputs_fail_before_ranking_without_replacement(self):
        self.write_package()
        before = self.path.read_bytes()
        session = {"session_id": "synthetic-alias", "date": "2026-01-02"}
        approved = {"MLI": {"cp_name": "MLI", "quotes": []},
                    "MLIL": {"cp_name": "MLIL", "quotes": [{"premium": "1"}]}}
        with patch.object(report, "_metrics") as calculate:
            with self.assertRaisesRegex(report.ReleaseWorkbookError, "Conflicting V2 inputs"):
                report.attach_release_summary(self.path, [(session, approved)])
        calculate.assert_not_called()
        self.assertEqual(self.path.read_bytes(), before)

    def test_v1_success_keeps_presentation_bytes_unchanged(self):
        parts = package_parts()
        parts["xl/workbook.xml"].find("s:definedNames/s:definedName", NS).set("name", report.MARKER)
        live = parts[LIVE]
        live.remove(live.find("s:mergeCells", NS))
        data = live.find("s:sheetData", NS)
        data[:] = []
        for number in range(9, 24):
            row = ET.SubElement(data, S + "row", r=str(number))
            for col in report._COLS:
                c = cell(row, f"{col}{number}", style="2" if col == "E" else "1")
                ET.SubElement(c, S + "f").text = report._reference(col, number)
        before = self.write_package(parts)
        metrics = synthetic_metrics()
        for ranking in metrics["rankings"]:
            ranking.update(weighted_score=Decimal("1.67"), raw_weighted_score=Decimal("1.6666666666666667"))
        self.export(metrics)
        self.assertEqual(self.read_package()[LIVE], before[LIVE])
        self.assertNotEqual(self.read_package()[FEED], before[FEED])
        self.assertEqual(value(cells(self.read_package()[FEED])["N9"]), Decimal("1.67"))

    def test_shared_string_headers_and_unmerged_category_cells(self):
        parts = package_parts()
        parts[LIVE].find("s:mergeCells", NS)[:] = [ET.Element(S + "mergeCell", ref="B4:R4")]
        parts[LIVE].find("s:mergeCells", NS).set("count", "1")
        all_cells = {c.get("r"): c for c in parts[LIVE].findall("s:sheetData/s:row/s:c", NS)}
        for col, cp in CP_COLUMNS.items():
            report._set_value(all_cells[f"{col}12"], report.CP_CLASSIFICATION[cp])
        all_cells["B13"][:] = []
        all_cells["B13"].set("t", "s")
        ET.SubElement(all_cells["B13"], S + "v").text = "0"
        strings = ET.Element(S + "sst")
        ET.SubElement(ET.SubElement(strings, S + "si"), S + "t").text = "CP"
        parts["xl/sharedStrings.xml"] = strings
        before = self.write_package(parts)
        self.export()
        self.assertEqual(self.read_package()["xl/sharedStrings.xml"], before["xl/sharedStrings.xml"])

    def test_unmarked_noop_and_v1_error_contract(self):
        parts = package_parts()
        names = parts["xl/workbook.xml"].find("s:definedNames", NS)
        names[:] = []
        self.write_package(parts)
        before = self.path.read_bytes()
        self.assertIs(report.attach_release_summary(self.path, []), self.path)
        self.assertEqual(self.path.read_bytes(), before)
        ET.SubElement(names, S + "definedName", name=report.MARKER).text = "1"
        self.write_package(parts)
        before = self.path.read_bytes()
        with self.assertRaisesRegex(report.ReleaseWorkbookError, "presentation requires rows 9:23|reference cells"):
            report.attach_release_summary(self.path, [])
        self.assertEqual(self.path.read_bytes(), before)

    def test_malformed_contracts_fail_without_replacement_or_temporary_files(self):
        def mutate_cell(parts, ref, action):
            target = next(c for c in parts[LIVE].findall("s:sheetData/s:row/s:c", NS) if c.get("r") == ref)
            action(target)

        def add_marker(parts, name=report.ORIGINAL_MARKER):
            ET.SubElement(parts["xl/workbook.xml"].find("s:definedNames", NS), S + "definedName", name=name).text = "1"

        cases = {
            "marker duplicate": lambda p: add_marker(p),
            "markers exclusive": lambda p: add_marker(p, report.MARKER),
            "marker case": lambda p: p["xl/workbook.xml"].find("s:definedNames/s:definedName", NS).set("name", report.ORIGINAL_MARKER.lower()),
            "marker value": lambda p: setattr(p["xl/workbook.xml"].find("s:definedNames/s:definedName", NS), "text", "2"),
            "marker scope": lambda p: p["xl/workbook.xml"].find("s:definedNames/s:definedName", NS).set("localSheetId", "0"),
            "visible feed": lambda p: p["xl/workbook.xml"].findall("s:sheets/s:sheet", NS)[1].set("state", "visible"),
            "wrong summary name": lambda p: p["xl/workbook.xml"].findall("s:sheets/s:sheet", NS)[0].set("name", "Live Summary"),
            "unprotected": lambda p: p[LIVE].remove(p[LIVE].find("s:sheetProtection", NS)),
            "protection false": lambda p: p[LIVE].find("s:sheetProtection", NS).set("sheet", "0"),
            "unlocked metric": lambda p: mutate_cell(p, "C14", lambda c: c.set("s", "3")),
            "missing metric": lambda p: p[LIVE].find("s:sheetData/s:row[@r='22']", NS).remove(p[LIVE].find("s:sheetData/s:row/s:c[@r='C22']", NS)),
            "formula outside metrics": lambda p: mutate_cell(p, "A30", lambda c: ET.SubElement(c, S + "f")),
            "category misplaced": lambda p: mutate_cell(p, "N12", lambda c: report._set_value(c, "ISDA")),
            "duration gap": lambda p: mutate_cell(p, "K16", lambda c: c.set("s", "4")),
            "duration body": lambda p: mutate_cell(p, "R16", lambda c: c.set("s", "1")),
            "invalid style": lambda p: mutate_cell(p, "C16", lambda c: c.set("s", "999")),
            "merged metric": lambda p: ET.SubElement(p[LIVE].find("s:mergeCells", NS), S + "mergeCell", ref="C14:D14"),
            "feed header": lambda p: report._set_value(p[FEED].find("s:sheetData/s:row/s:c[@r='A8']", NS), "wrong"),
            "feed style": lambda p: p[FEED].find("s:sheetData/s:row/s:c[@r='A23']", NS).attrib.pop("s"),
            "feed row": lambda p: p[FEED].find("s:sheetData", NS).remove(p[FEED].find("s:sheetData/s:row[@r='23']", NS)),
        }
        for ref in ("B2", "B3", "B4", "B13", *[f"B{n}" for n in METRICS], *[f"{c}13" for c in CP_COLUMNS], "K13"):
            cases[f"literal {ref}"] = lambda p, ref=ref: mutate_cell(p, ref, lambda c: report._set_value(c, "wrong"))
        for name, mutate in cases.items():
            with self.subTest(name=name):
                parts = package_parts()
                mutate(parts)
                self.write_package(parts)
                before = self.path.read_bytes()
                with patch.object(report, "_metrics") as calculate:
                    with self.assertRaises(report.ReleaseWorkbookError):
                        report.attach_release_summary(self.path, [])
                calculate.assert_not_called()
                self.assertEqual(self.path.read_bytes(), before)
                self.assertEqual(list(self.folder.iterdir()), [self.path])

    def test_invalid_metric_failure_is_atomic(self):
        for invalid in (float("nan"), float("inf"), "invalid\x00text"):
            with self.subTest(value=repr(invalid)):
                self.write_package()
                before = self.path.read_bytes()
                metrics = synthetic_metrics(["ANZ"])
                metrics["rankings"][0]["raw_avg_delta_bbg"] = invalid
                with self.assertRaises(report.ReleaseWorkbookError):
                    self.export(metrics)
                self.assertEqual(self.path.read_bytes(), before)
                self.assertEqual(list(self.folder.iterdir()), [self.path])

    def test_atomic_replace_failure_removes_only_its_temporary_output(self):
        self.write_package()
        before = self.path.read_bytes()
        with patch.object(report.os, "replace", side_effect=OSError("synthetic replace failure")):
            with self.assertRaisesRegex(OSError, "synthetic replace failure"):
                self.export()
        self.assertEqual(self.path.read_bytes(), before)
        self.assertEqual(list(self.folder.iterdir()), [self.path])


if __name__ == "__main__":
    unittest.main()
