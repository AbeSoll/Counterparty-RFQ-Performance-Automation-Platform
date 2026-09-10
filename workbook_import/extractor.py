"""Read-only OOXML extraction. No database, SessionManager or Excel automation."""
from __future__ import annotations

import posixpath
import re
import zipfile
import xml.etree.ElementTree as ET
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation, ROUND_HALF_EVEN, ROUND_HALF_UP
from pathlib import Path, PurePosixPath

from rfq_platform.domain.rules import CANONICAL_CPS, canonical_cp_name
from cp_parser.normalizers import normalize_tenor
from .models import ADAPTER_VERSION, CONTRACT_VERSION, ImportFailure, Limits, finding


def local(tag):
    return tag.rsplit("}", 1)[-1]


class SafeTreeBuilder(ET.TreeBuilder):
    def doctype(self, name, pubid, system):
        raise ImportFailure("INVALID_PACKAGE", "XML document types and entities are not supported.")


def xml(data):
    try:
        return ET.fromstring(data, parser=ET.XMLParser(target=SafeTreeBuilder()))
    except ET.ParseError as exc:
        raise ImportFailure("INVALID_PACKAGE", "The workbook contains malformed XML.") from exc


class Package:
    """Check every member while streaming, including actual decompressed size and CRC."""
    def __init__(self, path, limits=Limits()):
        self.parts = {}
        if Path(path).stat().st_size > limits.upload_bytes:
            raise ImportFailure("LIMIT_EXCEEDED", "The workbook exceeds the configured file size limit.", 413)
        try:
            with open(path, "rb") as stream:
                signature = stream.read(8)
            if signature == bytes.fromhex("D0CF11E0A1B11AE1"):
                raise ImportFailure("ENCRYPTED_PACKAGE", "This encrypted or legacy Office container is unsupported. Use an authorized, readable XLSX source.")
            with zipfile.ZipFile(path) as archive:
                infos = archive.infolist()
                if len(infos) > limits.members or sum(i.file_size for i in infos) > limits.expanded_bytes:
                    raise ImportFailure("LIMIT_EXCEEDED", "The expanded workbook exceeds the configured resource limits.")
                names = set()
                total = 0
                for info in infos:
                    name = info.filename
                    if (name in names or "\\" in name or ":" in name or name.startswith("/")
                            or ".." in PurePosixPath(name).parts or info.flag_bits & 1):
                        raise ImportFailure("INVALID_PACKAGE", "The workbook contains duplicate, unsafe or encrypted archive entries.")
                    names.add(name)
                    chunks = []
                    with archive.open(info) as member:
                        while chunk := member.read(64 * 1024):
                            total += len(chunk)
                            if total > limits.expanded_bytes:
                                raise ImportFailure("LIMIT_EXCEEDED", "The expanded workbook is too large.")
                            if name.endswith((".xml", ".rels")):
                                chunks.append(chunk)
                    if name.endswith((".xml", ".rels")):
                        data = b"".join(chunks)
                        xml(data)  # Reject unsafe XML even in parts not used for extraction.
                        self.parts[name] = data
                if any("vbaproject" in name.lower() for name in names):
                    raise ImportFailure("INVALID_PACKAGE", "Macro-enabled workbooks are not supported.")
                required = {"[Content_Types].xml", "xl/workbook.xml", "xl/_rels/workbook.xml.rels"}
                if not required.issubset(self.parts):
                    raise ImportFailure("INVALID_PACKAGE", "The file is not an OOXML workbook.")
        except (zipfile.BadZipFile, EOFError, RuntimeError, NotImplementedError) as exc:
            raise ImportFailure("INVALID_PACKAGE", "The workbook is corrupt or uses an unsupported archive format.") from exc
        self.workbook = xml(self.parts["xl/workbook.xml"])
        if local(self.workbook.tag) != "workbook":
            raise ImportFailure("INVALID_PACKAGE", "The workbook definition is invalid.")
        self.sheets = [n for n in self.workbook.iter() if local(n.tag) == "sheet"]
        if len(self.sheets) > limits.worksheets:
            raise ImportFailure("LIMIT_EXCEEDED", "Too many worksheets in this workbook.")
        self.date1904 = any(local(n.tag) == "workbookPr" and n.get("date1904") in ("1", "true") for n in self.workbook.iter())
        self.relationships = {n.get("Id"): n for n in xml(self.parts["xl/_rels/workbook.xml.rels"])}
        self.strings = []
        if "xl/sharedStrings.xml" in self.parts:
            self.strings = ["".join(n.text or "" for n in si.iter() if local(n.tag) == "t")
                            for si in xml(self.parts["xl/sharedStrings.xml"])]
        self.limits = limits
        self.cell_count = 0

    def grid(self, sheet):
        rid = next((v for k, v in sheet.attrib.items() if local(k) == "id"), None)
        rel = self.relationships.get(rid)
        if rel is None or rel.get("TargetMode") == "External":
            raise ImportFailure("INVALID_PACKAGE", "A worksheet relationship is missing or external.")
        target = rel.get("Target", "")
        path = posixpath.normpath(target.lstrip("/") if target.startswith("/") else "xl/" + target)
        if not path.startswith("xl/") or path not in self.parts:
            raise ImportFailure("INVALID_PACKAGE", "A worksheet part is missing or outside the workbook.")
        grid = {}
        for cell in xml(self.parts[path]).iter():
            if local(cell.tag) != "c":
                continue
            self.cell_count += 1
            if self.cell_count > self.limits.cells:
                raise ImportFailure("LIMIT_EXCEEDED", "Too many worksheet cells to extract.")
            ref = cell.get("r", "")
            if not re.fullmatch(r"[A-Z]{1,3}[1-9]\d{0,6}", ref) or ref in grid:
                raise ImportFailure("INVALID_PACKAGE", "A worksheet has an invalid or duplicate cell reference.")
            kind = cell.get("t", "n")
            value = next((n.text for n in cell if local(n.tag) == "v"), None)
            formula_node = next((n for n in cell if local(n.tag) == "f"), None)
            formula = None if formula_node is None else (formula_node.text or "[shared formula]")
            if kind == "s":
                try:
                    index = int(value)
                    if index < 0: raise ValueError()
                    value = self.strings[index]
                except (ValueError, TypeError, IndexError) as exc:
                    raise ImportFailure("INVALID_PACKAGE", "A shared-string reference is invalid.") from exc
            elif kind == "inlineStr":
                value = "".join(n.text or "" for n in cell.iter() if local(n.tag) == "t")
            grid[ref] = {"value": value, "formula": formula, "type": kind}
        return grid


def validate_package(path, limits=Limits()):
    package = Package(path, limits)
    # Enforce cell limits before accepting an immutable source, not just in preview.
    for sheet in package.sheets:
        package.grid(sheet)


def decimal_text(value):
    number = Decimal(str(value))
    if not number.is_finite():
        raise InvalidOperation()
    # Excel stores numeric cells with at most 15 significant decimal digits.
    # Formula caches may nevertheless contain IEEE-754 tails such as
    # 2.5499999999999998 or 74.180000000000007. Canonicalise only values that
    # exceed Excel's precision contract so legitimate values such as 2.45001
    # remain untouched while binary noise does not enter staging or SQLite.
    significant_digits = len(number.as_tuple().digits)
    if significant_digits > 15 and number:
        quantum = Decimal(1).scaleb(number.adjusted() - 14)
        number = number.quantize(quantum, rounding=ROUND_HALF_EVEN)
    result = format(number, "f")
    return (result.rstrip("0").rstrip(".") if "." in result else result) if number else "0"


class SheetReader:
    def __init__(self, name, grid, date1904=False, confirmed_date=None):
        self.name, self.grid, self.date1904 = name, grid, date1904
        self.confirmed_date = confirmed_date
        self.findings, self.provenance = [], {}
        self.field_sources = {}

    def bind(self, field_path, *refs):
        self.field_sources[field_path] = [{"sheet": self.name, "range": ref} for ref in refs]

    def issue(self, code, message, ref=None, severity="blocked", normalized=None):
        self.findings.append(finding(code, message, severity=severity, sheet=self.name,
                                     cell=ref, raw=self.grid.get(ref, {}).get("value"), normalized=normalized))

    def read(self, ref):
        cell = self.grid.get(ref, {})
        value, formula = cell.get("value"), cell.get("formula")
        original = cell.get("original_cell", cell)
        self.provenance[ref] = {"sheet": self.name, "range": ref, "raw_value": original.get("value"),
                                "formula": original.get("formula"), "kind": "formula_cache" if formula is not None else "supplied"}
        if "correction" in cell:
            self.provenance[ref].update(kind="corrected_literal", corrected_value=value, correction=cell["correction"])
        if cell.get("type") == "e":
            self.issue("FORMULA_ERROR", "Replace the Excel error with a reviewed value.", ref)
            return None
        if formula is not None:
            if "[" in formula or re.search(r"https?:|file:|WEBSERVICE|DDE|RTD", formula, re.I):
                self.issue("EXTERNAL_FORMULA", "An external or unresolved shared formula needs a reviewed literal.", ref)
                return None
            if value in (None, ""):
                self.issue("FORMULA_CACHE_MISSING", "The formula has no saved result.", ref)
                return None
            self.issue("FORMULA_CACHE_UNVERIFIED", "The saved formula result has not been recalculated or verified.", ref, "review")
        if value is None or str(value).strip().upper() in ("", "NA", "N/A", "-"):
            return None
        return str(value).strip()

    def number(self, ref, required=False):
        value = self.read(ref)
        if value is None:
            if required: self.issue("MISSING_PREMIUM", "A claimed quote is missing a usable premium.", ref)
            return None
        try:
            if self.grid.get(ref, {}).get("type") == "b": raise InvalidOperation()
            result = decimal_text(value)
            self.provenance[ref]["normalized_value"] = result
            if Decimal(result) <= 0:
                self.issue("INVALID_NUMBER", "A market value must be greater than zero.", ref)
            return result
        except (InvalidOperation, ValueError):
            self.issue("NONFINITE_NUMBER", "This market field must contain a finite decimal number.", ref)
            return None

    def date_value(self, value, ref=None):
        if not value: return None
        val_str = str(value).strip()
        val_clean = re.sub(r"(?i)[ _-]?(?:rfq\d+|am|pm|\(\d+\))$", "", val_str).strip()
        from .classification import MONTH_NAMES

        try:
            # 1. ISO format (YYYY-MM-DD) or realistic separators (YYYY/MM/DD, YYYY.MM.DD, YYYY_MM_DD)
            m_iso = re.fullmatch(r"(\d{4})[ _./-](\d{1,2})[ _./-](\d{1,2})", val_clean)
            if m_iso:
                y, m, d = int(m_iso.group(1)), int(m_iso.group(2)), int(m_iso.group(3))
                return date(y, m, d).isoformat()

            # 2. Excel serial number (e.g. 46269)
            if ref and re.fullmatch(r"\d+(?:\.0+)?", val_str):
                serial = int(Decimal(val_str))
                if serial == 60 and not self.date1904: raise ValueError()
                base = date(1904, 1, 1) if self.date1904 else date(1899, 12, 31)
                return (base + timedelta(days=serial - (1 if not self.date1904 and serial > 60 else 0))).isoformat()

            # 3. Day - MonthText - Year (e.g. 06-Sep-2026, 6_Sep_26, 4 August 2026, 4.August.2026)
            m_dmy = re.fullmatch(r"(\d{1,2})[ _./-]([A-Za-z]+)[ _./-](\d{2}|\d{4})", val_clean)
            if m_dmy:
                d_str, m_str, y_str = m_dmy.groups()
                m_lower = m_str.lower()
                if m_lower in MONTH_NAMES:
                    m_num = MONTH_NAMES[m_lower]
                    yr = int(y_str) + (2000 if len(y_str) == 2 else 0)
                    result = date(yr, m_num, int(d_str)).isoformat()
                    if len(y_str) == 2:
                        self.issue("TWO_DIGIT_YEAR", f"Confirm the full RFQ date: {result}.", ref, "review", result)
                    return result

            # 4. MonthText - Day - Year (e.g. Sep-06-2026, August 4 2026)
            m_mdy = re.fullmatch(r"([A-Za-z]+)[ _./-](\d{1,2})(?:,?[ _./-](\d{2}|\d{4}))?", val_clean)
            if m_mdy:
                m_str, d_str, y_str = m_mdy.groups()
                m_lower = m_str.lower()
                if m_lower in MONTH_NAMES and y_str:
                    m_num = MONTH_NAMES[m_lower]
                    yr = int(y_str) + (2000 if len(y_str) == 2 else 0)
                    result = date(yr, m_num, int(d_str)).isoformat()
                    if len(y_str) == 2:
                        self.issue("TWO_DIGIT_YEAR", f"Confirm the full RFQ date: {result}.", ref, "review", result)
                    return result

            # 5. Pure numeric dates (DD/MM/YYYY, MM/DD/YYYY, DD.MM.YYYY, etc.)
            m_num = re.fullmatch(r"(\d{1,2})[ _./-](\d{1,2})[ _./-](\d{2}|\d{4})", val_clean)
            if m_num:
                p1_str, p2_str, y_str = m_num.groups()
                p1, p2 = int(p1_str), int(p2_str)
                yr = int(y_str) + (2000 if len(y_str) == 2 else 0)
                if p1 > 12 and p2 <= 12:
                    result = date(yr, p2, p1).isoformat()
                    if len(y_str) == 2:
                        self.issue("TWO_DIGIT_YEAR", f"Confirm the full RFQ date: {result}.", ref, "review", result)
                    return result
                elif p1 <= 12 and p2 > 12:
                    result = date(yr, p1, p2).isoformat()
                    if len(y_str) == 2:
                        self.issue("TWO_DIGIT_YEAR", f"Confirm the full RFQ date: {result}.", ref, "review", result)
                    return result
                elif p1 == p2 and p1 <= 12:
                    result = date(yr, p1, p2).isoformat()
                    if len(y_str) == 2:
                        self.issue("TWO_DIGIT_YEAR", f"Confirm the full RFQ date: {result}.", ref, "review", result)
                    return result
                elif p1 <= 12 and p2 <= 12 and p1 != p2:
                    self.issue("AMBIGUOUS_DATE", f"Numeric date '{val_str}' has ambiguous day/month order (both <= 12). Confirm explicit date with @rfq_date correction.", ref)
                    return None
        except (ValueError, OverflowError):
            pass
        self.issue("AMBIGUOUS_DATE", f"Confirm a valid ISO RFQ date; '{val_str}' cannot be resolved by the layout adapter.", ref)
        return None

    def timestamp(self, ref, rfq_date, sent=None):
        value = self.read(ref)
        if value is None:
            self.issue("MISSING_TIMESTAMP", "No timestamp was supplied; no time is invented.", ref, "warning")
            return {"value": None, "status": "missing"}
        try:
            dated = bool(re.match(r"\d{4}-\d{2}-\d{2}[T ]", value))
            tz = timezone(timedelta(hours=8))
            if dated:
                dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
                dt = dt.replace(tzinfo=tz) if dt.tzinfo is None else dt.astimezone(tz)
            else:
                if not rfq_date: raise ValueError()
                if re.fullmatch(r"\d+(?:\.\d+)?|\.\d+", value):
                    serial = Decimal(value)
                    seconds = int((serial * 86400).quantize(Decimal("1"), rounding=ROUND_HALF_UP))
                    if serial >= 1:
                        dated = True
                        if sent is None or serial >= 366:
                            epoch = date(1904, 1, 1) if self.date1904 else date(1899, 12, 30)
                            seconds -= (date.fromisoformat(rfq_date) - epoch).days * 86400
                else:
                    match = re.fullmatch(r"(\d{1,2}):(\d{2})(?::(\d{2}(?:\.\d+)?))?", value)
                    if not match: raise ValueError()
                    h, m, s = match.groups()
                    if int(h) > 23 or int(m) > 59 or Decimal(s or 0) >= 60: raise ValueError()
                    seconds = int(h) * 3600 + int(m) * 60 + int(Decimal(s or 0).quantize(Decimal("1"), rounding=ROUND_HALF_UP))
                dt = datetime.combine(date.fromisoformat(rfq_date), datetime.min.time(), tz) + timedelta(seconds=seconds)
            status = "supplied"
            if sent and sent.get("value") and dt < datetime.fromisoformat(sent["value"]):
                if dated:
                    self.issue("INVALID_TIME_INTERVAL", "A fully dated arrival precedes the sent timestamp.", ref)
                else:
                    dt += timedelta(days=1)
                    status = "proposed_rollover"
                    self.issue("MIDNIGHT_ROLLOVER", "Confirm that this arrival belongs to the following day.", ref, "review", dt.isoformat())
            result = {"value": dt.isoformat(), "status": status}
            self.provenance[ref]["normalized_value"] = result
            return result
        except (ValueError, InvalidOperation, OverflowError):
            self.issue("INVALID_TIMESTAMP", "The supplied timestamp cannot be resolved.", ref)
            return {"value": None, "status": "invalid"}


HEADERS = {"C16": "Date", "E16": "Tenor", "H16": "Strike", "I16": "Prem",
           "J16": "Swap", "K16": "Time", "L16": "CP", "N16": "Prem.Fin",
           "O16": "Swap", "Q16": "RFQ.T", "R16": "RFQ.A"}


def extract_workbook(path, limits=Limits(), corrections=None):
    package = Package(path, limits)
    candidates, sheets = [], []
    for index, sheet in enumerate(package.sheets, 1):
        name = sheet.get("name", "")
        grid = package.grid(sheet)
        date_override = None
        for correction in corrections or []:
            if correction["sheet_name"] != name: continue
            ref = correction["cell"]
            if ref == "@rfq_date":
                date_override = correction["value"]
                continue
            original = grid.get(ref, {"value": None, "formula": None, "type": "n"})
            grid[ref] = {"value": correction["value"], "formula": None, "type": "inlineStr",
                         "original_cell": original, "correction": correction}
        reader = SheetReader(name, grid, package.date1904, date_override)
        from .classification import classify_and_extract_sheet
        sheet_item, extracted_candidates = classify_and_extract_sheet(reader, index, sheet)
        sheets.append(sheet_item)
        candidates.extend(extracted_candidates)
    return {"contract_version": CONTRACT_VERSION, "adapter_version": ADAPTER_VERSION,
            "date_system": "1904" if package.date1904 else "1900", "sheets": sheets,
            "candidates": candidates, "can_commit": False}


def extract_known_sheet(r, candidate_id, header_row=16, max_row=None, rfq_index=1):
    # Dynamic header row support. Discover actual tenor rows under the specified header row.
    min_row = header_row + 1
    starts = sorted(int(ref[1:]) for ref, cell in r.grid.items()
                    if re.fullmatch(r"E\d+", ref) and int(ref[1:]) >= min_row and cell.get("value") not in (None, ""))
    if max_row is not None:
        starts = [row for row in starts if row <= max_row]
    starts = [row for row in starts if r.grid.get(f"L{row}", {}).get("value")]
    if any(b - a < len(CANONICAL_CPS) for a, b in zip(starts, starts[1:])):
        r.issue("RFQ_BOUNDARY_UNKNOWN", "Overlapping structure blocks cannot be safely separated.")
    name_date = r.date_value(r.name) if re.match(r"\d", r.name) and not r.confirmed_date else None
    dates = {r.date_value(r.read(f"C{row}"), f"C{row}") for row in starts if r.grid.get(f"C{row}", {}).get("value")} if not r.confirmed_date else {r.confirmed_date}
    dates.discard(None)
    if len(dates) > 1:
        r.issue("RFQ_BOUNDARY_UNKNOWN", "This sheet contains multiple RFQ dates; separate session boundaries require review.")
    rfq_date = next(iter(sorted(dates)), name_date)
    if r.confirmed_date:
        r.issue("DATE_CORRECTED", "RFQ date was explicitly corrected; original worksheet evidence is retained.", severity="info", normalized=r.confirmed_date)
    if name_date and dates and name_date not in dates:
        r.issue("DATE_CONFLICT", f"The worksheet date ({name_date}) and cell date ({rfq_date}) disagree.", normalized=rfq_date, severity="review")
    if not rfq_date:
        r.issue("AMBIGUOUS_DATE", "No unambiguous RFQ date is available.")
    sent_values = []
    for ref, cell in r.grid.items():
        if re.fullmatch(r"Q\d+", ref):
            r_num = int(ref[1:])
            if r_num >= min_row and (max_row is None or r_num <= max_row) and cell.get("value") not in (None, "", "NA"):
                value = r.timestamp(ref, rfq_date)
                if value["value"]: sent_values.append(value["value"])
    if len(set(sent_values)) > 1:
        r.issue("RFQ_BOUNDARY_UNKNOWN", "Conflicting sent timestamps may indicate multiple exercises in one worksheet.")
    sent = r.timestamp(f"Q{starts[0] if starts else min_row}", rfq_date)
    r.bind("/sent_at", f"Q{starts[0] if starts else min_row}")
    r.bind("/date", *(f"C{row}" for row in starts))
    r.issue("ASSUMED_CONTEXT", "Confirm known-template context: Brent CO1, APO put spread, USD/bbl, Indicative, Asia/Kuala_Lumpur.", severity="review")
    # Recognize explicit labelled context without guessing meaning from arbitrary notes.
    accepted_context = {"commodity": {"brent", "brent (co1)", "co1"},
                        "instrument": {"apo put spread", "apo_put_spread"},
                        "currency": {"usd"}, "premium unit": {"usd/bbl"},
                        "timezone": {"asia/kuala_lumpur"}}
    for ref, cell in r.grid.items():
        label = str(cell.get("value") or "").strip().lower().rstrip(":")
        if label not in accepted_context: continue
        match = re.fullmatch(r"([A-Z]+)(\d+)", ref)
        if not match: continue
        letters, row_num = match.groups()
        number = 0
        for char in letters: number = number * 26 + ord(char) - 64
        number += 1
        adjacent = ""
        while number:
            number, remainder = divmod(number - 1, 26)
            adjacent = chr(65 + remainder) + adjacent
        value_ref = adjacent + row_num
        value = r.read(value_ref)
        if value and value.lower() not in accepted_context[label]:
            r.issue("UNIT_CONFLICT" if label in ("currency", "premium unit") else "CONTEXT_CONFLICT",
                    f"The supplied {label} conflicts with the supported Brent indicative template.", value_ref)
    structures, benchmarks, responses, seen = [], [], {}, set()
    for row in starts:
        if max_row is not None and row + len(CANONICAL_CPS) - 1 > max_row:
            r.issue("RFQ_BOUNDARY_UNKNOWN", "The counterparty block overlaps the next RFQ header; confirm the worksheet boundaries.", f"E{row}")
        tenor_raw = r.read(f"E{row}")
        tenor = normalize_tenor(tenor_raw or "")
        if not tenor:
            r.issue("INVALID_TENOR", "The tenor cannot be normalized.", f"E{row}")
            continue
        strike_ref = f"H{row}"
        strike = r.read(strike_ref)
        atm = lower = band = None
        try:
            parts = (strike or "").split("/")
            atm, lower = [decimal_text(v.strip()) for v in parts]
            width = Decimal(atm) - Decimal(lower)
            if width <= 0 or Decimal(lower) <= 0: raise ValueError()
            band = decimal_text(-width)
            r.provenance[strike_ref]["normalized_value"] = {"atm_strike": atm, "lower_strike": lower, "band": band}
            r.provenance[strike_ref]["band_derivation"] = "negative difference of supplied Bloomberg strikes"
        except (ValueError, InvalidOperation):
            r.issue("MISSING_STRUCTURE_BAND", "A valid supplied strike pair is required to establish the protection band in this layout.", strike_ref)
        if band is None: continue
        key = tenor + "|" + band
        if key in seen:
            r.issue("DUPLICATE_STRUCTURE", "Repeated tenor/band may indicate multiple RFQs; no automatic merge.", f"E{row}")
            continue
        seen.add(key)
        structures.append({"tenor": tenor, "band": band, "delivery_start": None, "delivery_end": None})
        r.bind(f"/structures/{len(structures)-1}/tenor", f"E{row}")
        r.bind(f"/structures/{len(structures)-1}/band", strike_ref)
        benchmarks.append({"tenor": tenor, "band": band, "atm_strike": atm, "lower_strike": lower,
                           "premium": r.number(f"I{row}"), "swap_ref": r.number(f"J{row}"),
                           "valuation_at": r.timestamp(f"K{row}", rfq_date)["value"], "bop_id": None})
        for field, column in (("premium", "I"), ("swap_ref", "J"), ("valuation_at", "K"), ("atm_strike", "H"), ("lower_strike", "H")):
            r.bind(f"/benchmarks/{len(benchmarks)-1}/{field}", f"{column}{row}")
        for offset, expected_cp in enumerate(CANONICAL_CPS):
            n = row + offset
            if max_row is not None and n > max_row:
                continue
            cp_ref = f"L{n}"
            cp = canonical_cp_name(r.read(cp_ref))
            if cp != expected_cp:
                r.issue("CP_CONFLICT", f"Expected {expected_cp} in the known layout; row labels must agree.", cp_ref)
                continue
            # Blank CP rows are absence of a quote, not a zero-valued response.
            if not any(r.grid.get(f"{col}{n}", {}).get("value") not in (None, "", "NA", "N/A")
                       or r.grid.get(f"{col}{n}", {}).get("formula") is not None for col in ("M", "N", "O", "R")):
                continue
            premium = r.number(f"N{n}", required=True)
            arrival = r.timestamp(f"R{n}", rfq_date, sent)
            response = responses.setdefault(cp, {"cp": cp, "arrival_at": arrival, "quotes": []})
            if response["arrival_at"] != arrival:
                r.issue("RESPONSE_TIME_CONFLICT", f"Different arrival times supplied for {cp}; select the intended response time.", f"R{n}")
            quote_type = r.read(f"P{n}") or "Indicative"
            if quote_type.lower() not in ("indic", "indicative", "synthetic"):
                r.issue("QUOTE_TYPE_CONFLICT", "This adapter supports indicative quotes only.", f"P{n}")
            premium_formula = r.grid.get(f'N{n}',{}).get('formula') or ''
            synthetic = quote_type.lower() == 'synthetic' or bool(re.search(r'\bAVERAGE\(',premium_formula,re.I))
            quote = {"tenor": tenor, "band": band, "premium": premium,
                     "premium_initial": r.number(f"M{n}"), "premium_final": premium,
                     "swap_ref": r.number(f"O{n}"), "atm_strike": None, "lower_strike": None,
                     "quote_type": "Indicative", "is_synthetic": synthetic}
            response["quotes"].append(quote)
            response_index = list(responses).index(cp)
            quote_path = f"/responses/{response_index}/quotes/{len(response['quotes'])-1}"
            for field, column in (("premium", "N"), ("premium_final", "N"), ("premium_initial", "M"), ("swap_ref", "O"), ("quote_type", "P")):
                r.bind(f"{quote_path}/{field}", f"{column}{n}")
            r.bind(f"/responses/{response_index}/arrival_at", f"R{n}")
            # Only the explicitly labelled ATM/Swap template supports this
            # interpretation. A generic Swap column is not evidence of strike.
            atm_header = f'O{header_row-1}'
            if str(r.grid.get(atm_header,{}).get('value') or '').strip().upper() == 'ATM' and quote['swap_ref'] is not None:
                cp_upper = Decimal(quote['swap_ref'])
                cp_lower = cp_upper + Decimal(band)
                if cp_upper > 0 and cp_lower > 0:
                    quote.update(atm_strike=decimal_text(cp_upper), lower_strike=decimal_text(cp_lower), strike_source='template_atm_swap')
                    r.read(atm_header)
                    r.provenance[f'O{n}']['strike_derivation'] = {'rule':'ATM-labelled CP Swap is upper strike; lower = upper + negative band', 'header':atm_header,'band_source':strike_ref}
                    r.bind(f'{quote_path}/atm_strike',f'O{n}',atm_header)
                    r.bind(f'{quote_path}/lower_strike',f'O{n}',atm_header,strike_ref)
                    r.issue('CP_STRIKES_DERIVED_FROM_ATM', f'{cp}: confirm ATM-labelled CP Swap {quote["atm_strike"]} as upper strike; lower {quote["lower_strike"]} is derived using band {band}. No Bloomberg strike is copied.', f'O{n}', 'review')
                else:
                    r.issue('INVALID_CP_STRIKES','ATM value and width produce a non-positive strike.',f'O{n}')
            else:
                r.issue("MISSING_STRIKE_OR_REFERENCE", f"CP strikes are not supplied for {cp}; Bloomberg strikes are not copied into the CP quote.", f"N{n}", "review")
            if synthetic:
                r.bind(f'{quote_path}/is_synthetic',f'N{n}',f'P{n}')
                r.issue('SYNTHETIC_QUOTE',f'{cp}: this is an averaged/synthetic quote, not a direct counterparty price.', f'N{n}', 'review')
    if not structures:
        r.issue("EMPTY_RFQ", "No valid explicit tenor-band pairs were extracted.")
    total_quotes = sum(len(resp["quotes"]) for resp in responses.values())
    if structures and total_quotes < len(structures) * len(CANONICAL_CPS):
        r.issue("PARTIAL_COVERAGE", f"Extracted {total_quotes} of {len(structures) * len(CANONICAL_CPS)} possible CP quotes.", severity="review")
    for index, issue in enumerate(r.findings):
        issue.update(id=f"{candidate_id}:finding{index+1}", candidate_id=candidate_id)
        issue["fields"] = [path for path, sources in r.field_sources.items() if any(s["range"] == issue["range"] for s in sources)]
    
    # Derive source RFQ label
    rfq_name_match = re.search(r"RFQ\d+", r.name, re.I)
    source_rfq_label = rfq_name_match.group(0).upper() if rfq_name_match and rfq_index == 1 else f"RFQ{rfq_index}"

    return {"candidate_id": candidate_id, "sheet_name": r.name,
            "source_rfq_label": source_rfq_label,
            "status": "blocked" if any(f["severity"] == "blocked" for f in r.findings) else "review",
            "snapshot": {"date": rfq_date, "context": {"commodity": "Brent (CO1)", "instrument": "APO_PUT_SPREAD", "currency": "USD", "premium_unit": "USD/bbl", "timezone": "Asia/Kuala_Lumpur"},
                         "sent_at": sent, "structures": structures, "responses": list(responses.values()), "benchmarks": benchmarks, "insights": []},
            "insight_policy": "not_resolved_until_target_review", "context_origin": "template_assumption",
            "provenance": r.provenance, "field_sources": r.field_sources, "findings": r.findings}
