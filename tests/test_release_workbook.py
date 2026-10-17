"""Synthetic-only proof of the opt-in RELEASE summary package contract."""
from copy import deepcopy
from decimal import Decimal
from pathlib import Path
import shutil
import xml.etree.ElementTree as ET
from unittest.mock import patch
from zipfile import ZipFile

from openpyxl import Workbook, load_workbook
from openpyxl.styles import Font, PatternFill
from openpyxl.workbook.defined_name import DefinedName
import pytest

import release_workbook as release
from analytics_engine import calculate_monthly_summary
from rfq_platform.application.flexible_history import calculate_flexible_cumulative


NS = {"s": release.MAIN}
FEED = "xl/worksheets/sheet1.xml"
LIVE = "xl/worksheets/sheet2.xml"
EXPECTED_HEADERS = (
    "Counterparty", "Class", "Mean delta vs BBG (USD/bbl)", "Mean delta vs Best (USD/bbl)", "Mean response",
    "Quotes", "Best quotes", "BBG rank", "Best rank", "Wins rank", "Response rank",
    "FO Insight", "FO rank", "Weighted score", "Overall rank", "Coverage (%)", "Win rate (%)",
)
EXPECTED_KEYS = (
    "cp_name", "isda_category", "raw_avg_delta_bbg", "raw_avg_delta_best", "raw_avg_speed_minutes",
    "total_quotes", "best_quote_count", "rank_bbg", "rank_best", "rank_best_quotes", "rank_resp",
    "insight_score", "rank_insight", "weighted_score", "rank", "coverage_pct", "win_rate_pct",
)


def _package(path):
    with ZipFile(path) as archive:
        return {i.filename: archive.read(i) for i in archive.infolist()}


def _rewrite(path, part, transform):
    """Mutate a synthetic fixture, never a checked-in or operational workbook."""
    with ZipFile(path) as archive:
        parts = [(i, archive.read(i)) for i in archive.infolist()]
        comment = archive.comment
    with ZipFile(path, "w") as archive:
        archive.comment = comment
        for info, value in parts:
            archive.writestr(info, transform(value) if info.filename == part else value)


def _edit_xml(path, part, edit):
    def transform(source):
        root = ET.fromstring(source)
        edit(root)
        return ET.tostring(root, encoding="utf-8", xml_declaration=True)
    _rewrite(path, part, transform)


def _book(path, *, marked=True, summary="Live_Summary"):
    wb = Workbook()
    feed = wb.active
    feed.title = "RFQ_Report_Data"
    live = wb.create_sheet(summary)
    other = wb.create_sheet("Unrelated")
    other["A1"] = "Synthetic unrelated content"
    other["B1"] = "=SUM(1,2)"
    feed["A1"] = "Backend export snapshot"
    live["A1"] = "Synthetic release presentation"
    for number, label in enumerate(("Scope", "Ranking status", "Calculation version", "Sessions",
                                    "Weighting", "Eligible RFQs"), 2):
        feed.cell(number, 1, label)
        feed.cell(number, 2, "")
    for column, label in enumerate(EXPECTED_HEADERS, 1):
        feed.cell(8, column, label)
        live.cell(8, column, label)
    for number in range(9, 24):
        for column, letter in enumerate("ABCDEFGHIJKLMNOPQ", 1):
            cell = feed.cell(number, column, "")
            cell.number_format = "[h]:mm:ss" if letter == "E" else "0.00"
            target = live.cell(number, column, f'=IF(\'RFQ_Report_Data\'!{letter}{number}="","",\'RFQ_Report_Data\'!{letter}{number})')
            target.number_format = "[h]:mm:ss" if letter == "E" else "0.00"
            target.font = Font(name="Calibri", color="123456", bold=letter == "A")
            target.fill = PatternFill("solid", fgColor="DDEEFF")
        live.row_dimensions[number].height = 21
    live.protection.sheet = True
    live.protection.set_password("synthetic")
    if marked:
        wb.defined_names.add(DefinedName("RFQ_RELEASE_TEMPLATE_V1", attr_text="1"))
    wb.save(path)
    wb.close()
    with ZipFile(path, "a") as archive:
        archive.comment = b"synthetic archive comment"
        archive.writestr("customXml/synthetic.xml", b"<synthetic preserve='exactly'/>")
    return path


def _session(*, flexible=False, count=3, sid="20301001-01", day="2030-10-01"):
    # No files or source corpora: these terms and prices are invented in memory.
    names = ["ANZ", "BNP", "CITI"][:count]
    names += [f"CP_{n:03}" for n in range(3, count)]
    session = dict(session_id=sid, date=day, rfq_t="10:00:00",
                   counterparty_snapshot={cp: {"classification": "ISDA"} for cp in names})
    approved = {}
    if flexible:
        session.update(structure_schema_version=2,
            delivery_periods=[dict(period_id="p1", label="Jan-31", delivery_months=["2031-01"],
                                   monthly_quantities_bbl=["1000"])],
            requested_structures=[dict(structure_id="s1", period_id="p1", buy_put_strike="80",
                                      sell_put_strike="75", quote_basis="synthetic",
                                      settlement_convention="synthetic")],
            benchmarks=[dict(structure_id="s1", net_premium="2.5", terms_confirmed=True)])
    else:
        session.update(tenor_band_pairs=[dict(tenor="Jan31", band="-5")],
            bbg_benchmarks={"Jan31|-5": dict(premium="2.5", atm_strike="80", lower_strike="75")})
    for index, cp in enumerate(names):
        price = str(Decimal("2.500000123456789") + Decimal(index) / Decimal(1000))
        quote = (dict(structure_id="s1", net_premium=price, terms_confirmed=True, review_status="approved")
                 if flexible else dict(tenor="Jan31", band="-5", premium=price,
                                       atm_strike="80", lower_strike="75", strike_source="quoted"))
        quote.update(requested_at=f"{day}T10:00:00.000000+08:00",
                     quoted_at=f"{day}T10:01:01.123456+08:00")
        approved[cp] = dict(cp_name=cp, rfq_a="10:01:01.123456", quotes=[quote])
    return session, approved


def _cells(path, part=FEED):
    root = ET.fromstring(_package(path)[part])
    return {cell.get("r"): cell for cell in root.findall("s:sheetData/s:row/s:c", NS)}


def _value(cell):
    if cell.get("t") == "inlineStr":
        return "".join(t.text or "" for t in cell.findall("s:is//s:t", NS))
    value = cell.findtext("s:v", namespaces=NS)
    if value is None:
        return None
    return float(value) if cell.get("t") not in ("str", "e") else value


def _assert_parity(path, metrics):
    cells = _cells(path)
    assert tuple(_value(cells[f"{c}8"]) for c in "ABCDEFGHIJKLMNOPQ") == EXPECTED_HEADERS
    for number, ranking in enumerate(metrics["rankings"], 9):
        for column, key in zip("ABCDEFGHIJKLMNOPQ", EXPECTED_KEYS):
            expected = ranking[key]
            if column == "E" and expected is not None:
                expected /= 1440
            assert _value(cells[f"{column}{number}"]) == expected
    assert _value(cells["B3"]) == metrics["ranking_status"]
    assert _value(cells["B4"]) == metrics["calculation_version"]
    assert _value(cells["B5"]) == metrics["session_count"]
    assert _value(cells["B7"]) == ", ".join(metrics["selected_session_ids"])
    return cells


@pytest.mark.parametrize("flexible", [False, True])
@pytest.mark.parametrize("summary", ["Live_Summary", "Live Summary"])
@pytest.mark.parametrize("count", [3, 15])
def test_both_engines_match_all_17_columns_and_preserve_source_and_parts(tmp_path, flexible, summary, count):
    source = _book(tmp_path / "template.xlsx", summary=summary)
    source_bytes = source.read_bytes()
    output = tmp_path / "export.xlsx"
    shutil.copyfile(source, output)
    before = _package(output)
    sessions = [_session(flexible=flexible, count=count),
                _session(flexible=flexible, count=count, sid="20301002-01", day="2030-10-02")]
    inputs = deepcopy(sessions)
    insights = {"ANZ": 4.123456789, "BNP": {"score": 3}, "CITI": 0}
    payloads = {s["session_id"]: dict(session=s, approved_cps=cps, insight_ratings=insights)
                for s, cps in sessions}
    expected = (calculate_flexible_cumulative(payloads) if flexible else
                calculate_monthly_summary("2030-10", payloads, insight_scores=insights))
    assert release.attach_release_summary(output, sessions, insight_scores=insights) == output
    cells = _assert_parity(output, expected)
    assert "Backend export snapshot" in _value(cells["B2"])
    assert ("Flexible" if flexible else "Standard ATM") in _value(cells["B2"])
    assert "2030-10" in _value(cells["B2"])
    for key, value in expected["effective_weights"].items():
        assert f"{key}: {value}" in _value(cells["B6"])
    after = _package(output)
    assert before.keys() == after.keys()
    assert {p for p in before if before[p] != after[p]} == {FEED}
    assert source.read_bytes() == source_bytes
    assert sessions == inputs
    with ZipFile(output) as archive:
        assert archive.comment == b"synthetic archive comment"
    # Independent reader can still load the generated package.
    wb = load_workbook(output)
    assert wb[summary].protection.sheet
    assert wb[summary]["E9"].number_format == "[h]:mm:ss"
    wb.close()


@pytest.mark.parametrize("flexible", [False, True])
def test_missing_values_and_true_zeros_are_distinct_and_precision_is_raw(tmp_path, flexible):
    path = _book(tmp_path / "export.xlsx")
    session, approved = _session(flexible=flexible)
    session["counterparty_snapshot"]["EMPTY"] = {"classification": "Non-ISDA"}
    approved["BNP"]["quotes"][0]["quoted_at"] = None
    approved["BNP"].pop("rfq_a")
    if flexible:
        # Missing BBG makes delta null, while genuine peer-best remains zero.
        session["benchmarks"] = []
    else:
        session["bbg_benchmarks"] = {}
    release.attach_release_summary(path, [(session, approved)])
    cells = _cells(path)
    rows = {_value(cells[f"A{n}"]): n for n in range(9, 24)}
    assert _value(cells[f"C{rows['ANZ']}"]) is None
    assert _value(cells[f"D{rows['ANZ']}"]) == 0
    assert cells[f"D{rows['ANZ']}"].get("t") is None
    assert _value(cells[f"E{rows['BNP']}"]) is None
    assert _value(cells[f"F{rows['EMPTY']}"]) == 0
    assert _value(cells[f"P{rows['EMPTY']}"]) == 0
    assert _value(cells[f"L{rows['EMPTY']}"]) is None
    # With BBG restored, the full backend float is serialized, not display rounding.
    original, approved = _session(flexible=flexible)
    release.attach_release_summary(path, [(original, approved)])
    cells = _cells(path)
    assert _value(cells["C9"]) == 0.000000123456789
    expected_duration = float(Decimal("61.123456") / 60) / 1440
    assert _value(cells["E9"]) == expected_duration
    assert cells["E9"].findtext("s:v", namespaces=NS) == str(expected_duration)
    assert _value(cells["E9"]) * 86400 == pytest.approx(61.123456, abs=1e-12)
    wb = load_workbook(path)
    assert wb["RFQ_Report_Data"]["E9"].number_format == "[h]:mm:ss"
    assert wb["Live_Summary"]["E9"].number_format == "[h]:mm:ss"
    wb.close()


def test_unmarked_workbook_is_byte_identical_and_does_not_inspect_inputs(tmp_path):
    path = _book(tmp_path / "legacy.xlsx", marked=False)
    # No valid feed/presentation should be needed for a legacy no-op.
    _rewrite(path, LIVE, lambda _: b"legacy content intentionally not parsed")
    before = path.read_bytes()
    with patch.object(release, "calculate_monthly_summary", side_effect=AssertionError("called")), \
            patch.object(release.os, "replace", side_effect=AssertionError("called")):
        result = release.attach_release_summary(str(path), None)
    assert result == str(path)
    assert path.read_bytes() == before
    assert not list(tmp_path.glob("*.tmp"))


def test_unsafe_text_and_aliases_are_literals_never_formulas(tmp_path):
    path = _book(tmp_path / "export.xlsx")
    session, approved = _session(count=1, sid='=1+2 <& "RFQ"')
    session["counterparty_snapshot"] = {'=1+2 <& "CP"': {"classification": '=HYPERLINK("bad")'},
                                         "BNP": {"classification": "ISDA"}}
    approved['=1+2 <& "CP"'] = approved.pop("ANZ")
    approved["bnpp"] = deepcopy(next(iter(approved.values())))
    release.attach_release_summary(path, [(session, approved)])
    cells = _cells(path)
    assert _value(cells["B7"]) == '=1+2 <& "RFQ"'
    assert cells["B7"].get("t") == "inlineStr"
    names = [_value(cells[f"A{n}"]) for n in range(9, 24)]
    assert '=1+2 <& "CP"' in names
    assert "BNP" in names
    assert not any(c.find("s:f", NS) is not None for c in cells.values())
    wb = load_workbook(path)
    assert wb["RFQ_Report_Data"]["B7"].data_type == "s"
    wb.close()


@pytest.mark.parametrize("flexible", [False, True])
def test_large_panel_extends_reference_rows_styles_without_corrupting_existing_xml(tmp_path, flexible):
    path = _book(tmp_path / "export.xlsx")
    before = _package(path)
    inputs = [_session(flexible=flexible, count=19)]
    release.attach_release_summary(path, inputs)
    after = _package(path)
    assert {p for p in before if before[p] != after[p]} == {FEED, LIVE}
    assert _value(_cells(path)["A27"]) is not None
    old_root, new_root = ET.fromstring(before[LIVE]), ET.fromstring(after[LIVE])
    old_rows = old_root.findall("s:sheetData/s:row", NS)
    new_rows = new_root.findall("s:sheetData/s:row", NS)
    for old_row in old_rows:
        new_row = next(r for r in new_rows if r.get("r") == old_row.get("r"))
        assert ET.tostring(new_row) == ET.tostring(old_row)
    first = _cells(path, LIVE)
    for row in range(24, 28):
        assert next(r for r in new_rows if r.get("r") == str(row)).get("ht") == "21"
        for col in "ABCDEFGHIJKLMNOPQ":
            assert first[f"{col}{row}"].get("s") == first[f"{col}9"].get("s")
            assert first[f"{col}{row}"].findtext("s:f", namespaces=NS) == (
                f'IF(\'RFQ_Report_Data\'!{col}{row}="","",\'RFQ_Report_Data\'!{col}{row})')
            assert first[f"{col}{row}"].find("s:v", NS) is None
    assert new_root.find("s:dimension", NS).get("ref") == "A1:Q27"
    # Re-running never duplicates presentation rows or leaves a stale feed body.
    release.attach_release_summary(path, inputs)
    assert _package(path)[LIVE] == after[LIVE]
    release.attach_release_summary(path, [_session(flexible=flexible, count=1)])
    cells = _cells(path)
    assert "A24" not in cells
    assert all(_value(cells[f"{col}{row}"]) is None
               for row in range(10, 24) for col in "ABCDEFGHIJKLMNOPQ")


def test_old_feed_formulas_caches_and_extra_columns_are_cleared(tmp_path):
    path = _book(tmp_path / "export.xlsx")
    def dirty(root):
        data = root.find("s:sheetData", NS)
        for number in (9, 23, 100):
            row = next((r for r in data if r.get("r") == str(number)), None)
            if row is None:
                row = ET.SubElement(data, f"{{{release.MAIN}}}row", r=str(number))
            for column in ("A", "C", "Q", "R"):
                cell = next((c for c in row if c.get("r") == f"{column}{number}"), None)
                if cell is None:
                    cell = ET.SubElement(row, f"{{{release.MAIN}}}c", r=f"{column}{number}")
                cell[:] = []
                ET.SubElement(cell, f"{{{release.MAIN}}}f").text = "1+2"
                ET.SubElement(cell, f"{{{release.MAIN}}}v").text = "987654321"
    _edit_xml(path, FEED, dirty)
    release.attach_release_summary(path, [_session(count=1)])
    cells = _cells(path)
    assert "A100" not in cells
    assert "R9" not in cells
    assert all(c.find("s:f", NS) is None for c in cells.values())
    assert b"987654321" not in _package(path)[FEED]
    assert _value(cells["A23"]) is None


@pytest.mark.parametrize("case", ["mixed", "months", "schema", "duplicate", "missing_id", "empty"])
def test_invalid_session_scope_fails_before_writing(tmp_path, case):
    path = _book(tmp_path / "export.xlsx")
    session, approved = _session()
    inputs = [(session, approved)]
    if case == "mixed":
        inputs.append(_session(flexible=True, sid="20301002-01"))
    elif case == "months":
        inputs.append(_session(sid="20301101-01", day="2030-11-01"))
    elif case == "schema":
        session["structure_schema_version"] = 3
    elif case == "duplicate":
        inputs *= 2
    elif case == "missing_id":
        session.pop("session_id")
    elif case == "empty":
        inputs = []
    before = path.read_bytes()
    with pytest.raises(release.ReleaseWorkbookError):
        release.attach_release_summary(path, inputs)
    assert path.read_bytes() == before


@pytest.mark.parametrize("fault", ["marker_value", "marker_formula", "local_marker", "duplicate_marker",
    "missing_feed", "wrong_feed", "external_feed", "traversal_feed", "aliased_parts", "bad_headers",
    "missing_summary", "unprotected", "bad_reference", "missing_body", "duration_format"])
def test_malformed_marked_packages_fail_closed(tmp_path, fault):
    path = _book(tmp_path / "export.xlsx")
    def book_edit(root):
        marker = root.find("s:definedNames/s:definedName", NS)
        if fault == "marker_value":
            marker.text = "0"
        elif fault == "marker_formula":
            marker.text = "1+0"
        elif fault == "local_marker":
            marker.set("localSheetId", "0")
        elif fault == "duplicate_marker":
            root.find("s:definedNames", NS).append(deepcopy(marker))
        elif fault == "missing_feed":
            root.find("s:sheets", NS).remove(root.find("s:sheets/s:sheet", NS))
        elif fault == "wrong_feed":
            root.find("s:sheets/s:sheet", NS).set("name", "rfq_report_data")
        elif fault == "missing_summary":
            root.findall("s:sheets/s:sheet", NS)[1].set("name", "Unknown Summary")
    def rel_edit(root):
        feed = root[0]
        if fault == "external_feed":
            feed.set("TargetMode", "External")
        elif fault == "traversal_feed":
            feed.set("Target", "../xl/worksheets/sheet1.xml")
        elif fault == "aliased_parts":
            root[1].set("Target", feed.get("Target"))
    def feed_edit(root):
        if fault == "bad_headers":
            root.find("s:sheetData/s:row[@r='8']/s:c/s:is/s:t", NS).text = "Wrong"
    def live_edit(root):
        if fault == "unprotected":
            root.remove(root.find("s:sheetProtection", NS))
        elif fault == "bad_reference":
            root.find("s:sheetData/s:row[@r='9']/s:c/s:f", NS).text = "SUM(1,2)"
        elif fault == "missing_body":
            data = root.find("s:sheetData", NS)
            data.remove(data.find("s:row[@r='23']", NS))
        elif fault == "duration_format":
            root.find("s:sheetData/s:row[@r='9']/s:c[@r='E9']", NS).set("s", "0")
    _edit_xml(path, "xl/workbook.xml", book_edit)
    _edit_xml(path, "xl/_rels/workbook.xml.rels", rel_edit)
    _edit_xml(path, FEED, feed_edit)
    _edit_xml(path, LIVE, live_edit)
    before = path.read_bytes()
    with pytest.raises(release.ReleaseWorkbookError):
        release.attach_release_summary(path, [_session()])
    assert path.read_bytes() == before
    assert not list(tmp_path.glob("*.tmp"))


def test_synthetic_flag_and_insight_inputs_use_engine_policies(tmp_path):
    path = _book(tmp_path / "export.xlsx")
    session, approved = _session()
    approved["ANZ"]["quotes"][0]["is_synthetic"] = True
    for include in (True, False):
        expected = calculate_monthly_summary("2030-10", {session["session_id"]:
                    dict(session=session, approved_cps=approved)}, include_synthetic=include)
        release.attach_release_summary(path, [(session, approved)], include_synthetic=include)
        _assert_parity(path, expected)
    session, approved = _session(flexible=True)
    approved["ANZ"]["quotes"][0]["is_synthetic"] = True
    session["insight_ratings"] = {cp: 0 for cp in approved}
    expected = calculate_flexible_cumulative({session["session_id"]:
               dict(session=session, approved_cps=approved, insight_ratings=session["insight_ratings"])})
    for include in (True, False):
        release.attach_release_summary(path, [(session, approved)], include_synthetic=include)
        _assert_parity(path, expected)


@pytest.mark.parametrize("text", ["x" * 32768, "😀" * 16384, "invalid\x00xml"],
                         ids=["too-long-ascii", "too-long-utf16", "invalid-xml"])
def test_excel_text_limits_fail_without_omission_or_replacement(tmp_path, text):
    path = _book(tmp_path / "export.xlsx")
    session, approved = _session(sid=text)
    before = path.read_bytes()
    with pytest.raises(release.ReleaseWorkbookError):
        release.attach_release_summary(path, [(session, approved)])
    assert path.read_bytes() == before


def test_excel_row_limit_checked_before_materializing_report_rows(tmp_path):
    path = _book(tmp_path / "export.xlsx")
    before = path.read_bytes()
    metrics = calculate_monthly_summary("2030-10", {})
    class OversizedPanel:
        def __len__(self):
            return 1_048_569
        def __iter__(self):
            raise AssertionError("Oversized report must not be truncated or iterated")
    metrics["rankings"] = OversizedPanel()
    with patch.object(release, "_metrics", return_value=(metrics, "Synthetic")), \
            pytest.raises(release.ReleaseWorkbookError, match="row limit"):
        release.attach_release_summary(path, [_session()])
    assert path.read_bytes() == before


def test_atomic_failure_preserves_output_and_removes_sibling_temp(tmp_path):
    path = _book(tmp_path / "export.xlsx")
    before = path.read_bytes()
    with patch.object(release.os, "replace", side_effect=OSError("synthetic replace failure")) as replace:
        with pytest.raises(OSError, match="synthetic replace failure"):
            release.attach_release_summary(path, [_session()])
    assert path.read_bytes() == before
    temporary, target = replace.call_args.args
    assert Path(temporary).parent == path.parent
    assert target == path
    assert not Path(temporary).exists()
