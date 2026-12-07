"""Populate opt-in RELEASE report snapshots after an export has been generated.

This is a backend-calculated export snapshot. Editing quote cells in Excel does
not recalculate these rankings. Unmarked legacy packages are never rewritten.
V1 updates its feed and appends reference rows for larger reports. V2 also fills
the original horizontal summary, preserving surrounding presentation XML bytes.
"""
from __future__ import annotations

from collections.abc import Mapping
from copy import deepcopy
from datetime import date
from decimal import Decimal
import math
import os
from pathlib import Path, PurePosixPath
import re
import tempfile
import xml.etree.ElementTree as ET
from rfq_platform.infrastructure.safe_xml import fromstring as safe_fromstring
from zipfile import ZipFile

from analytics_engine import calculate_monthly_summary
from rfq_platform.application.flexible_history import calculate_flexible_cumulative
from rfq_platform.domain.rules import CANONICAL_CPS, CP_CLASSIFICATION, canonical_cp_name


MAIN = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
DOCREL = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
REL = "http://schemas.openxmlformats.org/package/2006/relationships"
NS = {"s": MAIN}
MARKER = "RFQ_RELEASE_TEMPLATE_V1"
ORIGINAL_MARKER = "RFQ_ORIGINAL_LAYOUT_V2"
_ORIGINAL_COLS = tuple("CDEFGHIJLMNOPQR")
_ORIGINAL_METRICS = (
    (14, "Against BBG", "raw_avg_delta_bbg"),
    (15, "Against Best", "raw_avg_delta_best"),
    (16, "Responsiveness", "raw_avg_speed_minutes"),
    (17, "# of quotes", "total_quotes"),
    (18, "# best quote", "best_quote_count"),
    (19, "BBG rank", "rank_bbg"),
    (20, "Best rank", "rank_best"),
    (21, "Weighted score", "weighted_score"),
    (22, "RANK", "rank"),
)
_SNAPSHOT_NOTE = "System export snapshot. Update RFQs in the application and export again."
FEED_SHEET = "RFQ_Report_Data"
HEADERS = (
    "Counterparty", "Class", "Mean delta vs BBG (USD/bbl)", "Mean delta vs Best (USD/bbl)", "Mean response",
    "Quotes", "Best quotes", "BBG rank", "Best rank", "Wins rank", "Response rank",
    "FO Insight", "FO rank", "Weighted score", "Overall rank", "Coverage (%)", "Win rate (%)",
)
_KEYS = (
    "cp_name", "isda_category", "raw_avg_delta_bbg", "raw_avg_delta_best",
    "raw_avg_speed_minutes", "total_quotes", "best_quote_count", "rank_bbg", "rank_best",
    "rank_best_quotes", "rank_resp", "insight_score", "rank_insight", "weighted_score",
    "rank", "coverage_pct", "win_rate_pct",
)
_COLS = tuple("ABCDEFGHIJKLMNOPQ")
_MAX_ROWS = 1_048_576
_MAX_TEXT = 32_767
_SHEET_DATA = re.compile(rb"<(?P<tag>(?:[\w]+:)?sheetData)\b[^>]*(?:/>|>.*?</(?P=tag)\s*>)", re.S)
_ROW = re.compile(rb"<(?:[\w]+:)?row\b[^>]*(?:/>|>.*?</(?:[\w]+:)?row\s*>)", re.S)
_CELL = re.compile(rb"<(?:[\w]+:)?c\b[^>]*?(?:/>|>.*?</(?:[\w]+:)?c\s*>)", re.S)
_ORIGINAL_ROW = re.compile(rb"<(?:[\w]+:)?row\b[^>]*?(?:/>|>.*?</(?:[\w]+:)?row\s*>)", re.S)
_COLUMN = re.compile(rb"<(?:[\w]+:)?col\b[^>]*?(?:/>|>.*?</(?:[\w]+:)?col\s*>)", re.S)


class ReleaseWorkbookError(ValueError):
    """A marked package or input cannot safely satisfy the release contract."""


def _xml(data):
    try:
        return safe_fromstring(data)
    except ET.ParseError as exc:
        raise ReleaseWorkbookError("Malformed RELEASE workbook XML") from exc


def _text(value):
    value = str(value)
    if any(not (c in "\t\n\r" or 0x20 <= ord(c) <= 0xD7FF or
                0xE000 <= ord(c) <= 0xFFFD or 0x10000 <= ord(c) <= 0x10FFFF) for c in value):
        raise ReleaseWorkbookError("Report text contains an invalid XML character")
    if len(value.encode("utf-16-le")) // 2 > _MAX_TEXT:
        raise ReleaseWorkbookError("Report text exceeds Excel's 32767-character cell limit")
    return value


def _set_value(cell, value):
    # Remove every old formula/value/inline string, including cached results.
    cell[:] = []
    cell.attrib.pop("t", None)
    if value is None:
        return
    if isinstance(value, bool):
        cell.set("t", "b")
        ET.SubElement(cell, f"{{{MAIN}}}v").text = "1" if value else "0"
    elif isinstance(value, (int, float, Decimal)):
        if not math.isfinite(value):
            raise ReleaseWorkbookError("Report numbers must be finite")
        ET.SubElement(cell, f"{{{MAIN}}}v").text = str(value)
    else:
        cell.set("t", "inlineStr")
        node = ET.SubElement(ET.SubElement(cell, f"{{{MAIN}}}is"), f"{{{MAIN}}}t")
        node.set("{http://www.w3.org/XML/1998/namespace}space", "preserve")
        node.text = _text(value)


def _rows(root):
    data = root.find("s:sheetData", NS)
    if data is None:
        raise ReleaseWorkbookError("RELEASE worksheet is missing sheetData")
    rows = {}
    for row in data:
        if row.tag != f"{{{MAIN}}}row":
            raise ReleaseWorkbookError("Invalid RELEASE sheetData child")
        try:
            number = int(row.attrib["r"])
        except (KeyError, ValueError) as exc:
            raise ReleaseWorkbookError("Invalid RELEASE row reference") from exc
        if number in rows or not 1 <= number <= _MAX_ROWS:
            raise ReleaseWorkbookError("Duplicate or out-of-bounds RELEASE row")
        rows[number] = row
    return rows


def _cells(row):
    cells = {}
    for cell in row:
        ref = cell.get("r", "")
        if cell.tag != f"{{{MAIN}}}c" or ref in cells or not re.fullmatch(r"[A-Z]+[1-9]\d*", ref):
            raise ReleaseWorkbookError("Invalid or duplicate RELEASE cell")
        if re.sub(r"^[A-Z]+", "", ref) != row.get("r"):
            raise ReleaseWorkbookError("RELEASE cell is in the wrong row")
        cells[ref] = cell
    return cells


def _cell_text(cell, strings):
    if cell.find("s:f", NS) is not None:
        raise ReleaseWorkbookError("RELEASE headers must be literal text")
    if cell.get("t") == "s":
        try:
            index = int(cell.findtext("s:v", namespaces=NS))
            if index < 0:
                raise IndexError
            return strings[index]
        except (TypeError, ValueError, IndexError) as exc:
            raise ReleaseWorkbookError("Invalid shared-string RELEASE header") from exc
    if cell.get("t") == "inlineStr":
        return "".join(n.text or "" for n in cell.findall("s:is//s:t", NS))
    return cell.findtext("s:v", default="", namespaces=NS)


def _sheet_part(book, rels, name, members):
    sheets = book.findall("s:sheets/s:sheet", NS)
    matches = [s for s in sheets if s.get("name") == name]
    if len(matches) != 1:
        raise ReleaseWorkbookError(f"RELEASE requires exactly one {name} worksheet")
    rid = matches[0].get(f"{{{DOCREL}}}id")
    links = [r for r in rels if r.get("Id") == rid]
    if len(links) != 1:
        raise ReleaseWorkbookError("Invalid RELEASE worksheet relationship")
    link = links[0]
    target = link.get("Target", "")
    path = PurePosixPath(target)
    if (link.tag != f"{{{REL}}}Relationship" or link.get("Type") != DOCREL + "/worksheet"
            or link.get("TargetMode", "Internal") != "Internal" or not target or "\\" in target
            or ".." in path.parts or ":" in target):
        raise ReleaseWorkbookError("Unsafe RELEASE worksheet relationship")
    part = str(path).lstrip("/") if path.is_absolute() else str(PurePosixPath("xl") / path)
    if not part.startswith("xl/worksheets/") or not part.endswith(".xml") or part not in members:
        raise ReleaseWorkbookError("Missing or unsafe RELEASE worksheet part")
    return part


def _reference(column, row):
    ref = f"'{FEED_SHEET}'!{column}{row}"
    return f'IF({ref}="","",{ref})'


def _check_presentation_row(row, number):
    cells = _cells(row)
    if set(cells) != {f"{col}{number}" for col in _COLS}:
        raise ReleaseWorkbookError("RELEASE presentation requires A:Q reference cells")
    for col in _COLS:
        formula = cells[f"{col}{number}"].find("s:f", NS)
        if formula is None or formula.attrib or formula.text != _reference(col, number):
            raise ReleaseWorkbookError("Malformed RELEASE presentation reference formula")


def _duration_style(presentation, archive):
    style = _cells(presentation[9])["E9"].get("s", "0")
    try:
        styles = _xml(archive.read("xl/styles.xml"))
        xfs = styles.find("s:cellXfs", NS)
        index = int(style)
        if index < 0:
            raise IndexError
        fmt = xfs[index].get("numFmtId", "0")
        custom = {n.get("numFmtId"): n.get("formatCode", "")
                  for n in styles.findall("s:numFmts/s:numFmt", NS)}
        code = custom.get(fmt, {"21": "h:mm:ss", "46": "[h]:mm:ss"}.get(fmt, "")).lower()
    except (KeyError, TypeError, IndexError, ValueError) as exc:
        raise ReleaseWorkbookError("Missing RELEASE response duration style") from exc
    if not re.fullmatch(r"(?:hh?|\[hh?\]):mm:ss", code):
        raise ReleaseWorkbookError("RELEASE response must display HH:MM:SS through its number format")
    return style


def _original_metric_inputs(sessions, insight_scores):
    """Resolve V2 CP identities before eligibility, pooling, and ranking."""
    def canonical_map(values, *, responses=False):
        if responses and isinstance(values, list):
            entries = [(item['cp_name'], item) for item in values
                       if isinstance(item, Mapping) and item.get('cp_name')]
        elif isinstance(values, Mapping):
            entries = values.items()
        else:
            raise ReleaseWorkbookError("V2 counterparty inputs must be mappings")
        normalized = {}
        for name, value in entries:
            cp = canonical_cp_name(name)
            if not cp:
                raise ReleaseWorkbookError("V2 counterparty inputs require names")
            if responses and isinstance(value, Mapping):
                value = {**value, "cp_name": cp}
            if cp in normalized and normalized[cp] != value:
                raise ReleaseWorkbookError(f"Conflicting V2 inputs for canonical counterparty {cp}")
            normalized[cp] = value
        return normalized

    normalized_sessions = []
    for session, approved in sessions:
        session = dict(session)
        for field in ("counterparty_snapshot", "insight_ratings"):
            if session.get(field) is not None:
                session[field] = canonical_map(session[field])
        normalized_sessions.append((session, canonical_map(approved or {}, responses=True)))
    return normalized_sessions, canonical_map(insight_scores) if insight_scores is not None else None


def _metrics(sessions, include_synthetic, insight_scores):
    if not sessions:
        raise ReleaseWorkbookError("A RELEASE report requires at least one RFQ session")
    payloads, schemas, dates = {}, set(), []
    for session, approved in sessions:
        schema = session.get("structure_schema_version", 1)
        if isinstance(schema, bool) or schema not in (1, 2):
            raise ReleaseWorkbookError("Unsupported RELEASE RFQ schema")
        schemas.add(schema)
        sid = session.get("session_id")
        if not isinstance(sid, str) or not sid.strip() or sid in payloads:
            raise ReleaseWorkbookError("RELEASE RFQ identifiers must be present and unique")
        _text(sid)
        try:
            dates.append(date.fromisoformat(session["date"]))
        except (KeyError, TypeError, ValueError) as exc:
            raise ReleaseWorkbookError("RELEASE sessions require ISO exercise dates") from exc
        payloads[sid] = {"session": session, "approved_cps": approved,
                         "insight_ratings": insight_scores if insight_scores is not None
                         else session.get("insight_ratings", {})}
    if len(schemas) != 1:
        raise ReleaseWorkbookError("RELEASE summary cannot mix Standard ATM and Flexible RFQs")
    months = {d.strftime("%Y-%m") for d in dates}
    period = next(iter(months)) if len(months) == 1 else f"{min(dates).isoformat()} to {max(dates).isoformat()}"
    if schemas == {1}:
        if len(months) != 1:
            raise ReleaseWorkbookError("Standard ATM RELEASE summary requires one export month")
        return calculate_monthly_summary(period, payloads, include_synthetic=include_synthetic,
                                         insight_scores=insight_scores), f"Standard ATM | {period} | Backend export snapshot"
    # Flexible cumulative owns synthetic eligibility and FO averaging. Its input
    # contract reads insight_ratings from each payload, not from a keyword.
    return calculate_flexible_cumulative(payloads, scope="monthly" if len(months) == 1 else "custom",
                                         period_label=period), f"Flexible | {period} | Backend export snapshot"


def _validated_report_metrics(sessions, report_metrics):
    """Copy a trusted backend result and verify its exported selection boundary."""
    if not isinstance(report_metrics, dict):
        raise ReleaseWorkbookError("RELEASE report_metrics must be a backend result dictionary")
    metrics = deepcopy(report_metrics)
    if not sessions:
        raise ReleaseWorkbookError("A RELEASE report requires at least one RFQ session")
    identifiers, schemas, dates = set(), set(), []
    for session, _ in sessions:
        if not isinstance(session, Mapping):
            raise ReleaseWorkbookError("RELEASE sessions must be mappings")
        sid = session.get("session_id")
        if not isinstance(sid, str) or not sid.strip() or sid in identifiers:
            raise ReleaseWorkbookError("RELEASE RFQ identifiers must be present and unique")
        _text(sid)
        identifiers.add(sid)
        schema = session.get("structure_schema_version", 1)
        if isinstance(schema, bool) or schema not in (1, 2):
            raise ReleaseWorkbookError("Unsupported RELEASE RFQ schema")
        schemas.add(schema)
        try:
            day = date.fromisoformat(session["date"])
            if day.isoformat() != session["date"]:
                raise ValueError
            dates.append(day)
        except (KeyError, TypeError, ValueError) as exc:
            raise ReleaseWorkbookError("RELEASE sessions require ISO exercise dates") from exc
    if len(schemas) != 1:
        raise ReleaseWorkbookError("RELEASE summary cannot mix Standard ATM and Flexible RFQs")
    selected = metrics.get("selected_session_ids")
    if (not isinstance(selected, (list, tuple))
            or any(not isinstance(sid, str) or not sid.strip() for sid in selected)
            or len(selected) != len(identifiers) or set(selected) != identifiers):
        raise ReleaseWorkbookError("RELEASE report selection must match exported RFQ identifiers exactly")
    if (isinstance(metrics.get("session_count"), bool)
            or metrics.get("session_count") != len(identifiers)):
        raise ReleaseWorkbookError("RELEASE report session count must match exported RFQs")
    flexible = schemas == {2}
    report_schema = metrics.get("structure_schema_version", 1)
    if isinstance(report_schema, bool) or report_schema != (2 if flexible else 1):
        raise ReleaseWorkbookError("RELEASE report schema must match exported RFQs")
    period = metrics.get("period_label")
    if not isinstance(period, str) or not period.strip():
        raise ReleaseWorkbookError("RELEASE report requires a nonempty period_label")
    try:
        start, end = (date.fromisoformat(metrics[key]) for key in ("date_from", "date_to"))
        if (start.isoformat() != metrics["date_from"] or end.isoformat() != metrics["date_to"]
                or start > min(dates) or end < max(dates)):
            raise ValueError
    except (KeyError, TypeError, ValueError) as exc:
        raise ReleaseWorkbookError("RELEASE report requires consistent ISO date_from/date_to bounds") from exc
    mode = "Flexible" if flexible else "Standard ATM"
    label = f"{mode} | {period} | {start.isoformat()} to {end.isoformat()} | Backend export snapshot"
    _text(label)
    return metrics, label


def _replace_data(source, data):
    if len(list(_SHEET_DATA.finditer(source))) != 1:
        raise ReleaseWorkbookError("Malformed RELEASE sheetData markup")
    return _SHEET_DATA.sub(lambda _: data, source, count=1)


def _dimension(source, last, *, shrink=False):
    pattern = re.compile(rb'<(?:[\w]+:)?dimension\b[^>]*/>')
    match = pattern.search(source)
    if match is None:
        raise ReleaseWorkbookError("RELEASE worksheet requires a dimension")
    ref = re.search(rb'\bref="([A-Z]+[1-9]\d*(?::[A-Z]+[1-9]\d*)?)"', match[0])
    if ref is None:
        raise ReleaseWorkbookError("Invalid RELEASE worksheet dimension")
    end = ref[1].split(b":")[-1]
    column, row = re.fullmatch(rb"([A-Z]+)(\d+)", end).groups()
    row = last if shrink else max(last, int(row))
    column = b"Q" if shrink or len(column) == 1 and column < b"Q" else column
    tag = match[0][:ref.start(1)] + b"A1:" + column + str(row).encode() + match[0][ref.end(1):]
    return source[:match.start()] + tag + source[match.end():]


def _feed_xml(source, rows, metrics, label, duration_style, *, allow_missing_dimension=False):
    data = ET.Element(f"{{{MAIN}}}sheetData")
    copied = {n: deepcopy(r) for n, r in rows.items() if n <= 8}
    weights = ", ".join(f"{k}: {v}" for k, v in metrics["effective_weights"].items())
    weighting = metrics.get("method", {}).get("weighting", "Canonical monthly summary")
    metadata = (label, metrics["ranking_status"], metrics["calculation_version"],
                metrics["session_count"], f"{weighting}; effective ranking weights: {weights}",
                ", ".join(metrics["selected_session_ids"]))
    for number, value in enumerate(metadata, 2):
        row = copied.setdefault(number, ET.Element(f"{{{MAIN}}}row", r=str(number)))
        cell = _cells(row).get(f"B{number}")
        if cell is None:
            cell = ET.SubElement(row, f"{{{MAIN}}}c", r=f"B{number}")
        _set_value(cell, value)
        row[:] = sorted(row, key=lambda c: (len(re.sub(r"\d+", "", c.get("r"))), c.get("r")))
    data.extend(copied[n] for n in sorted(copied))
    styles = _cells(rows[9])
    rankings = metrics["rankings"]
    last = max(23, len(rankings) + 8)
    if last > _MAX_ROWS:
        raise ReleaseWorkbookError("RELEASE counterparties exceed Excel's worksheet row limit")
    # Replace the entire body, including all formerly populated rows and caches.
    for number in range(9, last + 1):
        row = ET.SubElement(data, f"{{{MAIN}}}row", {**rows[9].attrib, "r": str(number)})
        ranking = rankings[number - 9] if number - 9 < len(rankings) else None
        for col, key in zip(_COLS, _KEYS):
            original = styles.get(f"{col}9")
            attrs = {"r": f"{col}{number}"}
            if original is not None and original.get("s") is not None:
                attrs["s"] = original.get("s")
            if col == "E":
                attrs["s"] = duration_style
            cell = ET.SubElement(row, f"{{{MAIN}}}c", attrs)
            value = ranking[key] if ranking is not None else None
            if col == "E" and value is not None:
                value = value / 1440  # Raw minutes -> Excel days; no rounding.
            _set_value(cell, value)
    source = _replace_data(source, ET.tostring(data, encoding="utf-8"))
    if allow_missing_dimension and re.search(rb'<(?:[\w]+:)?dimension\b', source) is None:
        return source  # dimension is optional OOXML; preserve its omission in V2.
    return _dimension(source, last, shrink=True)


def _extend_presentation(source, rows, count):
    last = count + 8
    if last <= 23:
        return source
    if last > _MAX_ROWS:
        raise ReleaseWorkbookError("RELEASE counterparties exceed Excel's worksheet row limit")
    additions = []
    for number in range(24, last + 1):
        if number in rows:
            _check_presentation_row(rows[number], number)
            continue
        row = deepcopy(rows[9])
        row.set("r", str(number))
        for cell in row:
            col = re.sub(r"\d+", "", cell.get("r"))
            cell.set("r", f"{col}{number}")
            cell.find("s:f", NS).text = _reference(col, number)
            for cache in list(cell):
                if cache.tag != f"{{{MAIN}}}f":
                    cell.remove(cache)
            cell.attrib.pop("t", None)
        additions.append((number, ET.tostring(row, encoding="utf-8")))
    if not additions:
        return source
    match = _SHEET_DATA.search(source)
    if match is None or match[0].endswith(b"/>"):
        raise ReleaseWorkbookError("Malformed RELEASE presentation sheetData")
    # Insert XML fragments around existing rows; their formulas and bytes stay intact.
    data = match[0]
    pending = iter(additions)
    following = next(pending, None)
    pieces, start = [], 0
    for existing in _ROW.finditer(data):
        number = int(re.search(rb'\br="(\d+)"', existing[0])[1])
        pieces.append(data[start:existing.start()])
        while following is not None and following[0] < number:
            pieces.append(following[1])
            following = next(pending, None)
        pieces.append(existing[0])
        start = existing.end()
    while following is not None:
        pieces.append(following[1])
        following = next(pending, None)
    pieces.append(data[start:])
    return _dimension(_replace_data(source, b"".join(pieces)), last)


def _column_number(name):
    number = 0
    for char in name:
        number = number * 26 + ord(char) - ord("A") + 1
    if not 1 <= number <= 16_384:
        raise ReleaseWorkbookError("Invalid V2 worksheet column")
    return number


def _column_name(number):
    if not 1 <= number <= 16_384:
        raise ReleaseWorkbookError("V2 counterparties exceed Excel's worksheet column limit")
    name = ""
    while number:
        number, remainder = divmod(number - 1, 26)
        name = chr(65 + remainder) + name
    return name


def _original_contract(live, rows, feed_rows, strings, archive):
    """Validate the literal horizontal template without normalizing its XML."""
    if live.find(".//s:f", NS) is not None:
        raise ReleaseWorkbookError("V2 Live Summary must contain snapshot values, not formulas")
    for number in range(9, 24):
        if number not in feed_rows:
            raise ReleaseWorkbookError("V2 feed requires styled rows 9:23")
        cells = _cells(feed_rows[number])
        if (set(cells) != {f"{c}{number}" for c in _COLS}
                or any(c.get("s") is None for c in cells.values())):
            raise ReleaseWorkbookError("V2 feed requires styled A:Q cells in rows 9:23")
    cells = {ref: cell for row in rows.values() for ref, cell in _cells(row).items()}
    expected = {"B2": "Selected RFQs", "B3": "Ranking status", "B4": _SNAPSHOT_NOTE,
                "B13": "CP", **{f"B{n}": label for n, label, _ in _ORIGINAL_METRICS},
                **{f"{col}13": cp for col, cp in zip(_ORIGINAL_COLS, CANONICAL_CPS)}}
    for ref, value in expected.items():
        if ref not in cells or _cell_text(cells[ref], strings) != value:
            raise ReleaseWorkbookError(f"V2 summary contract mismatch at {ref}")
    required = {"C2", "C3", "K16", *expected,
                *(f"{col}{n}" for col in _ORIGINAL_COLS for n in range(14, 23))}
    if not required <= cells.keys() or 12 not in rows:
        raise ReleaseWorkbookError("V2 summary requires styled metadata and metric cells")
    for number in range(13, 23):
        gap = cells.get(f"K{number}")
        if gap is not None and _cell_text(gap, strings):
            raise ReleaseWorkbookError("V2 summary column K must remain a gap")
    styles = _xml(archive.read("xl/styles.xml"))
    xfs = styles.find("s:cellXfs", NS)
    formats = {n.get("numFmtId"): n.get("formatCode")
               for n in styles.findall("s:numFmts/s:numFmt", NS)}

    def style_for(cell):
        try:
            index = int(cell.get("s", "0"))
            if index < 0:
                raise IndexError
            return xfs[index]
        except (TypeError, ValueError, IndexError) as exc:
            raise ReleaseWorkbookError("Invalid V2 cell style") from exc

    for ref in required:
        protection = style_for(cells[ref]).find("s:protection", NS)
        if protection is not None and protection.get("locked", "1") in ("0", "false"):
            raise ReleaseWorkbookError("V2 summary cells must be locked")
    for col in "CDEFGHIJKLMNOPQR":
        cell = cells.get(f"{col}16")
        if cell is None or formats.get(style_for(cell).get("numFmtId")) != "[hh]:mm:ss":
            raise ReleaseWorkbookError("V2 response duration requires [hh]:mm:ss on C16:R16")
    # Original headings are anchored at C12 and N12, with left or center-across
    # alignment. Other templates may repeat text or merge row-12 headings.
    category_anchors = []
    for left, right in (("C", "M"), ("N", "R")):
        anchor = cells.get(f"{left}12")
        if anchor is not None:
            category_anchors.append((_column_number(left), _column_number(right), anchor))
    groups = []
    for merge in live.findall("s:mergeCells/s:mergeCell", NS):
        match = re.fullmatch(r"([A-Z]+)(\d+):([A-Z]+)(\d+)", merge.get("ref", ""))
        if match is None:
            raise ReleaseWorkbookError("Invalid V2 merged range")
        left, top, right, bottom = match.groups()
        left, right, top, bottom = _column_number(left), _column_number(right), int(top), int(bottom)
        if left > right or top > bottom:
            raise ReleaseWorkbookError("Invalid V2 merged range")
        if top <= 22 and bottom >= 13 and left <= 18 and right >= 2:
            raise ReleaseWorkbookError("V2 summary headers and metrics must not be merged")
        if top <= 12 <= bottom and right >= 3:
            if top != 12 or bottom != 12 or right > 18 or left < 3:
                raise ReleaseWorkbookError("Invalid V2 category heading merge")
            groups.append((left, right, cells.get(f"{_column_name(left)}12")))
    for col, cp in zip(_ORIGINAL_COLS, CANONICAL_CPS):
        anchors = [cell for left, right, cell in groups if left <= _column_number(col) <= right]
        if len(anchors) > 1:
            raise ReleaseWorkbookError("Overlapping V2 category headings")
        cell = anchors[0] if anchors else cells.get(f"{col}12")
        if not anchors and (cell is None or not _cell_text(cell, strings).strip()):
            cell = next((anchor for left, right, anchor in category_anchors
                         if left <= _column_number(col) <= right), None)
        category = "" if cell is None else _cell_text(cell, strings).strip()
        category = re.sub(r"\s+CP$", "", category, flags=re.I)
        if category.casefold() != CP_CLASSIFICATION[cp].casefold():
            raise ReleaseWorkbookError(f"V2 category heading mismatch at {col}12")
    return cells["C16"].get("s", "0")


def _patch_original_cells(source, rows, replacements):
    """Replace only owned cells; retain surrounding row and cell bytes verbatim."""
    match = _SHEET_DATA.search(source)
    if match is None:
        raise ReleaseWorkbookError("Malformed V2 sheetData")

    def patch_row(match):
        raw = match[0]
        number = int(re.search(rb'\br=["\'](\d+)["\']', raw)[1])
        pending = dict(replacements.get(number, {}))
        if not pending:
            return raw
        existing = _cells(rows[number])
        additions = sorted((ref for ref in pending if ref not in existing),
                           key=lambda ref: _column_number(re.sub(r"\d+", "", ref)))

        def patch_cell(match):
            ref = re.search(rb'\br=["\']([A-Z]+\d+)["\']', match[0])[1].decode()
            prefix = []
            while additions and _column_number(re.sub(r"\d+", "", additions[0])) < _column_number(re.sub(r"\d+", "", ref)):
                prefix.append(ET.tostring(pending.pop(additions.pop(0)), encoding="utf-8"))
            cell = pending.pop(ref, None)
            return b"".join(prefix) + (ET.tostring(cell, encoding="utf-8") if cell is not None else match[0])

        raw = _CELL.sub(patch_cell, raw)
        if pending.keys() != set(additions):
            raise ReleaseWorkbookError("Malformed V2 cell markup")
        suffix = b"".join(ET.tostring(pending[ref], encoding="utf-8") for ref in additions)
        if raw.endswith(b"/>"):
            return raw[:-2] + b">" + suffix + b"</" + re.match(rb"<([^\s/>]+)", raw)[1] + b">"
        return re.sub(rb"</(?:[\w]+:)?row\s*>$", lambda m: suffix + m[0], raw)

    return _replace_data(source, _ORIGINAL_ROW.sub(patch_row, match[0]))


def _extend_original_dimensions(source, live, last):
    if last <= 18:
        return source
    # Expand only the used dimension and the new CP columns' widths. Preserve
    # unrelated column markup, splitting ranges that cross the new columns.
    dimension = re.search(rb'<(?:[\w]+:)?dimension\b[^>]*/>', source)
    ref = re.search(rb'\bref="([A-Z]+[1-9]\d*(?::[A-Z]+[1-9]\d*)?)"', dimension[0]) if dimension else None
    if ref is None:
        raise ReleaseWorkbookError("V2 worksheet requires a valid dimension")
    end = re.fullmatch(rb"([A-Z]+)(\d+)", ref[1].split(b":")[-1])
    end_col = _column_name(max(last, _column_number(end[1].decode())))
    start = ref[1].split(b":")[0]
    value = start + b":" + end_col.encode() + str(max(22, int(end[2]))).encode()
    source = source[:dimension.start()] + dimension[0][:ref.start(1)] + value + dimension[0][ref.end(1):] + source[dimension.end():]
    cols = live.find("s:cols", NS)
    definitions = [] if cols is None else list(cols)
    try:
        base = [col for col in definitions if int(col.get("min")) <= 18 <= int(col.get("max"))]
        if len(base) > 1:
            raise ValueError
        attrs = dict(base[0].attrib) if base else {}
        for col in definitions:
            low, high = int(col.get("min")), int(col.get("max"))
            if not 1 <= low <= high <= 16_384:
                raise ValueError
    except (ValueError, TypeError) as exc:
        raise ReleaseWorkbookError("Invalid V2 column dimensions") from exc
    layout = lambda col_attrs: {k: v for k, v in col_attrs.items() if k not in ("min", "max")}
    intervals = [(int(col.get("min")), int(col.get("max")), col) for col in definitions]
    covered = sorted((max(19, low), min(last, high)) for low, high, _ in intervals
                     if low <= last and high >= 19)
    if any(right >= following for (_, right), (following, _) in zip(covered, covered[1:])):
        raise ReleaseWorkbookError("Overlapping V2 column dimensions")
    matching = sorted((max(19, low), min(last, high)) for low, high, col in intervals
                      if low <= last and high >= 19 and layout(col.attrib) == layout(attrs))
    additions, following = [], 19
    for low, high in [*matching, (last + 1, last)]:
        if following < low:
            additions.append((following, ET.tostring(ET.Element(
                f"{{{MAIN}}}col", {**attrs, "min": str(following), "max": str(low - 1)}), encoding="utf-8")))
        following = high + 1
    if not additions:
        return source
    markup = re.search(rb'<(?P<tag>(?:[\w]+:)?cols)\b[^>]*?(?:/>|>.*?</(?P=tag)\s*>)', source, re.S)
    if markup is None:
        if cols is not None:
            raise ReleaseWorkbookError("Malformed V2 column markup")
        start = _SHEET_DATA.search(source).start()
        return source[:start] + b'<cols xmlns="' + MAIN.encode() + b'">' + b"".join(raw for _, raw in additions) + b"</cols>" + source[start:]
    tag = re.match(rb"<([^\s/>]+)", markup[0])[1]
    if markup[0].endswith(b"/>"):
        opening, body, closing = markup[0][:-2] + b">", b"", b"</" + tag + b">"
    else:
        start, end = markup[0].index(b">") + 1, markup[0].rfind(b"</")
        opening, body, closing = markup[0][:start], markup[0][start:end], markup[0][end:]
    if len(list(_COLUMN.finditer(body))) != len(intervals):
        raise ReleaseWorkbookError("Malformed V2 column markup")
    pending = list(additions)
    existing = iter(intervals)

    def with_bounds(raw, low, high):
        return re.sub(rb'(\b(min|max)\s*=\s*)(["\'])\d+\3',
                      lambda m: m[1] + m[3] + str(low if m[2] == b"min" else high).encode() + m[3], raw)

    def replace_column(match):
        low, high, col = next(existing)
        pieces = [(low, match[0])]
        if low <= last and high >= 19 and layout(col.attrib) != layout(attrs):
            pieces = []
            if low < 19:
                pieces.append((low, with_bounds(match[0], low, 18)))
            if high > last:
                pieces.append((last + 1, with_bounds(match[0], last + 1, high)))
        result = []
        for low, raw in pieces:
            while pending and pending[0][0] < low:
                result.append(pending.pop(0)[1])
            result.append(raw)
        return b"".join(result)

    body = _COLUMN.sub(replace_column, body)
    content = opening + body + b"".join(raw for _, raw in pending) + closing
    return source[:markup.start()] + content + source[markup.end():]


def _original_summary_xml(source, live, rows, metrics, label, strings):
    by_cp = {}
    for ranking in metrics["rankings"]:
        cp = canonical_cp_name(ranking["cp_name"])
        if not cp or cp in by_cp:
            raise ReleaseWorkbookError("V2 ranking counterparties must be present and unique")
        by_cp[cp] = ranking
    columns = dict(zip(_ORIGINAL_COLS, CANONICAL_CPS))
    # Preserve already exported unknown CP columns, clearing absent metrics on a
    # subsequent snapshot. Newly encountered names append after the last header.
    extras = sorted(((_column_number(re.sub(r"\d+", "", ref)), cell)
                     for ref, cell in _cells(rows[13]).items()
                     if _column_number(re.sub(r"\d+", "", ref)) > 18))
    for number, cell in extras:
        cp = _cell_text(cell, strings)
        if not cp:
            continue  # Original layout includes styled blank cells beyond R.
        if number != len(columns) + 4 or not cp or cp != canonical_cp_name(cp) or cp in columns.values():
            raise ReleaseWorkbookError("Invalid V2 extra counterparty header")
        columns[_column_name(number)] = cp
    for cp in by_cp:
        if cp not in columns.values():
            columns[_column_name(len(columns) + 4)] = cp
    replacements = {}

    def put(col, number, value):
        existing = _cells(rows[number])
        original = existing.get(f"R{number}") if _column_number(col) > 18 else existing.get(f"{col}{number}")
        cell = deepcopy(original)
        if cell is None:
            cell = ET.Element(f"{{{MAIN}}}c")
        cell.set("r", f"{col}{number}")
        _set_value(cell, value)
        replacements.setdefault(number, {})[cell.get("r")] = cell

    put("C", 2, label)
    put("C", 3, metrics["ranking_status"])
    for col, cp in columns.items():
        ranking = by_cp.get(cp)
        if _column_number(col) > 18:
            put(col, 12, (ranking.get("isda_category") if ranking else None) or "Unclassified")
            put(col, 13, cp)
        for number, _, key in _ORIGINAL_METRICS:
            value = ranking[key] if ranking is not None else None
            if number == 16 and value is not None:
                value = value / 1440
            put(col, number, value)
    source = _patch_original_cells(source, rows, replacements)
    return _extend_original_dimensions(source, live, max(_column_number(c) for c in columns))


def attach_release_summary(output_path, sessions: list[tuple[dict, object]], *,
                           include_synthetic=True, insight_scores=None, report_metrics=None):
    """Atomically populate an already-generated, explicitly marked RELEASE output.

    Returns the supplied path unchanged in type. Invalid marked packages fail
    before replacement; the caller must pass the output, never a source template.
    A supplied backend report is copied, scope-validated and used without
    recalculation. Only this explicit path permits multi-month Standard ATM.
    """
    path = Path(output_path)
    temporary = None
    try:
        with ZipFile(path) as archive:
            book = _xml(archive.read("xl/workbook.xml"))
            markers = [n for n in book.findall("s:definedNames/s:definedName", NS)
                       if n.get("name", "").casefold() in (MARKER.casefold(), ORIGINAL_MARKER.casefold())]
            if not markers:
                return output_path
            if (len(markers) != 1 or markers[0].get("name") not in (MARKER, ORIGINAL_MARKER)
                    or markers[0].get("localSheetId") is not None or (markers[0].text or "").strip() != "1"):
                raise ReleaseWorkbookError("Invalid RELEASE template marker")
            original = markers[0].get("name") == ORIGINAL_MARKER
            members = archive.namelist()
            if len(members) != len(set(members)):
                raise ReleaseWorkbookError("Duplicate RELEASE ZIP parts")
            rels = _xml(archive.read("xl/_rels/workbook.xml.rels"))
            names = [s.get("name", "") for s in book.findall("s:sheets/s:sheet", NS)]
            if len(set(n.casefold() for n in names)) != len(names):
                raise ReleaseWorkbookError("Duplicate RELEASE worksheet names")
            summaries = [n for n in names if n in ("Live_Summary", "Live Summary")]
            if len(summaries) != 1:
                raise ReleaseWorkbookError("RELEASE requires exactly one known Live Summary")
            if original and (summaries[0] != "Live_Summary" or not any(
                    s.get("name") == FEED_SHEET and s.get("state") in ("hidden", "veryHidden")
                    for s in book.findall("s:sheets/s:sheet", NS))):
                raise ReleaseWorkbookError("V2 requires Live_Summary and a hidden report feed")
            feed_part = _sheet_part(book, rels, FEED_SHEET, members)
            live_part = _sheet_part(book, rels, summaries[0], members)
            if feed_part == live_part:
                raise ReleaseWorkbookError("RELEASE feed and presentation must be separate parts")
            feed_source, live_source = archive.read(feed_part), archive.read(live_part)
            feed, live = _xml(feed_source), _xml(live_source)
            feed_rows, live_rows = _rows(feed), _rows(live)
            protection = live.find("s:sheetProtection", NS)
            if protection is None or protection.get("sheet", "0") not in ("1", "true"):
                raise ReleaseWorkbookError("RELEASE Live Summary must be protected")
            strings = []
            if "xl/sharedStrings.xml" in members:
                strings = ["".join(t.text or "" for t in si.findall(".//s:t", NS))
                           for si in _xml(archive.read("xl/sharedStrings.xml"))]
            if 8 not in feed_rows or 9 not in feed_rows:
                raise ReleaseWorkbookError("RELEASE feed requires header row 8 and styled row 9")
            headers = _cells(feed_rows[8])
            if (set(headers) != {f"{c}8" for c in _COLS}
                    or tuple(_cell_text(headers[f"{c}8"], strings) for c in _COLS) != HEADERS):
                raise ReleaseWorkbookError("RELEASE feed A:Q headers do not match the report contract")
            if original:
                duration_style = _original_contract(live, live_rows, feed_rows, strings, archive)
            else:
                for number in range(9, 24):
                    if number not in live_rows:
                        raise ReleaseWorkbookError("RELEASE presentation requires rows 9:23")
                    _check_presentation_row(live_rows[number], number)
                duration_style = _duration_style(live_rows, archive)
            if report_metrics is None:
                metric_sessions, metric_insights = (_original_metric_inputs(sessions, insight_scores) if original
                                                   else (sessions, insight_scores))
                metrics, label = _metrics(metric_sessions, include_synthetic, metric_insights)
            else:
                metrics, label = _validated_report_metrics(sessions, report_metrics)
            if original:
                # Policy uses '-' for unavailable ranks/scores. V2's visible and
                # hidden cells use true blanks and the unrounded weighted score.
                rankings = []
                for ranking in metrics["rankings"]:
                    values = {key: ranking[key] for key in _KEYS[2:]}
                    values["weighted_score"] = ranking.get("raw_weighted_score", ranking["weighted_score"])
                    rankings.append({**ranking, **{key: None if value == "-" else value
                                                  for key, value in values.items()}})
                metrics = {**metrics, "rankings": rankings}
            feed_options = {"allow_missing_dimension": True} if original else {}
            updates = {feed_part: _feed_xml(feed_source, feed_rows, metrics, label, duration_style, **feed_options)}
            extended = (_original_summary_xml(live_source, live, live_rows, metrics, label, strings) if original
                        else _extend_presentation(live_source, live_rows, len(metrics["rankings"])))
            if extended != live_source:
                updates[live_part] = extended
            # Read/validate the complete source before creating any sibling output.
            parts = [(info, updates.get(info.filename, archive.read(info))) for info in archive.infolist()]
            comment = archive.comment
        mode = path.stat().st_mode
        with tempfile.NamedTemporaryFile(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent,
                                         delete=False) as stream:
            temporary = Path(stream.name)
            with ZipFile(stream, "w") as target:
                target.comment = comment
                for info, content in parts:
                    target.writestr(info, content)
            stream.flush()
            os.fsync(stream.fileno())
        temporary.chmod(mode)
        os.replace(temporary, path)
        temporary = None
        return output_path
    except KeyError as exc:
        raise ReleaseWorkbookError("Missing required RELEASE package part or metric") from exc
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)
