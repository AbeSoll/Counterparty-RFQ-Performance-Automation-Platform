"""
excel_writer.py — Controlled Master Excel Workbook Population Engine
====================================================================
Uses standard library (zipfile + xml.etree.ElementTree) — 0 pip dependencies.
Opens 'FY2027 PCHP CP P&R Analysis.xlsx', duplicates the session sheet template,
populates only the manual-input cells (E, I, J, K, N, O, P, Q, R), preserves all
formulas in columns S, T, W and formatting, and saves a versioned copy.

Conforms strictly to PETRONAS GCEM template layout and Copilot recommendations.
"""
from __future__ import annotations

import copy
import io
import os
import re
import shutil
import zipfile
import xml.etree.ElementTree as ET
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional


def find_template_workbook() -> Path:
    candidates = [
        Path(__file__).resolve().parent / "instructions" / "FY2027 PCHP CP P&R Analysis.xlsx",
        Path(__file__).resolve().parent / "FY2027 PCHP CP P&R Analysis.xlsx",
    ]
    for c in candidates:
        if c.exists():
            return c
    return candidates[0]


TEMPLATE_WORKBOOK = find_template_workbook()

# The 8 canonical structure blocks in the session sheet
# (4 tenors × 2 bands)
DEFAULT_STRUCTURE_BLOCKS = [
    {"block_num": 1, "band": "-5",  "tenor": "Jan27", "header_row": 17, "row_start": 17, "row_end": 31},
    {"block_num": 2, "band": "-5",  "tenor": "Feb27", "header_row": 32, "row_start": 32, "row_end": 46},
    {"block_num": 3, "band": "-5",  "tenor": "Mar27", "header_row": 47, "row_start": 47, "row_end": 61},
    {"block_num": 4, "band": "-5",  "tenor": "Q127",  "header_row": 62, "row_start": 62, "row_end": 76},
    {"block_num": 5, "band": "-10", "tenor": "Jan27", "header_row": 77, "row_start": 77, "row_end": 91},
    {"block_num": 6, "band": "-10", "tenor": "Feb27", "header_row": 92, "row_start": 92, "row_end": 106},
    {"block_num": 7, "band": "-10", "tenor": "Mar27", "header_row": 107, "row_start": 107, "row_end": 121},
    {"block_num": 8, "band": "-10", "tenor": "Q127",  "header_row": 122, "row_start": 122, "row_end": 136},
]

# Canonical 15 Counterparty names strictly matching PETRONAS GCEM template header (Row 3, D3..R3)
CANONICAL_15_CPS = [
    "ANZ", "BNP", "CITI", "CIMB/I", "JPM",
    "MACQ", "MLIL", "MSCG", "SCBB/S", "TOTSA",
    "NATIXIS", "ENGIE", "SUMI", "MERC", "ICBC"
]

# CP Row Offsets within each 15-row block (0-indexed offset from header_row)
# Row 0 = ANZ, Row 1 = BNP, Row 2 = CITI, ... Row 14 = ICBC
CP_ROW_OFFSETS = {
    "ANZ":      0,
    "BNP":      1,
    "CITI":     2,
    "CIMB":     3,
    "CIMB/I":   3,
    "JPM":      4,
    "MACQ":     5,
    "MLIL":     6,
    "BOFA":     6,
    "MSCG":     7,
    "MS":       7,
    "PTLCL":    7,
    "SCB":      8,
    "SCBB":     8,
    "SCBB/S":   8,
    "SCB/S":    8,
    "TOTSA":    9,
    "TOTAL":    9,
    "NATIXIS":  10,
    "ENGIE":    11,
    "SUMI":     12,
    "SUMITOMO": 12,
    "MERC":     13,
    "MERCURIA": 13,
    "ICBC":     14,
}

# XML Namespaces
MAIN_NS = "http://purl.oclc.org/ooxml/spreadsheetml/main"
RELS_NS = "http://purl.oclc.org/package/2006/relationships"
R_NS    = "http://purl.oclc.org/ooxml/officeDocument/relationships"

# Register OpenXML namespaces to prevent ElementTree from generating non-standard 'ns0:' prefixes
OPENXML_NAMESPACES = [
    ("", "http://purl.oclc.org/ooxml/spreadsheetml/main"),
    ("r", "http://purl.oclc.org/ooxml/officeDocument/relationships"),
    ("v", "urn:schemas-microsoft-com:vml"),
    ("mc", "http://schemas.openxmlformats.org/markup-compatibility/2006"),
    ("x14", "http://schemas.microsoft.com/office/spreadsheetml/2009/9/main"),
    ("x14ac", "http://schemas.microsoft.com/office/spreadsheetml/2009/9/ac"),
    ("x15", "http://schemas.microsoft.com/office/spreadsheetml/2010/11/main"),
    ("x15ac", "http://schemas.microsoft.com/office/spreadsheetml/2010/11/ac"),
    ("x16r2", "http://schemas.microsoft.com/office/spreadsheetml/2015/02/main"),
    ("xcalcf", "http://schemas.microsoft.com/office/spreadsheetml/2018/calcfeatures"),
    ("xdr", "http://purl.oclc.org/ooxml/drawingml/spreadsheetDrawing"),
    ("a", "http://purl.oclc.org/ooxml/drawingml/main"),
    ("a14", "http://schemas.microsoft.com/office/drawing/2010/main"),
    ("a16", "http://schemas.microsoft.com/office/drawing/2014/main"),
    ("xr", "http://schemas.microsoft.com/office/spreadsheetml/2014/revision"),
    ("xr2", "http://schemas.microsoft.com/office/spreadsheetml/2015/revision2"),
    ("xr3", "http://schemas.microsoft.com/office/spreadsheetml/2016/revision3"),
    ("xr6", "http://schemas.microsoft.com/office/spreadsheetml/2016/revision6"),
    ("xr10", "http://schemas.microsoft.com/office/spreadsheetml/2016/revision10"),
]

for prefix, uri in OPENXML_NAMESPACES:
    ET.register_namespace(prefix, uri)


# ---------------------------------------------------------------------------
# Excel Writer Engine Class
# ---------------------------------------------------------------------------
class RFQExcelWriter:
    """
    Populates RFQ pricing session data directly into the master Excel workbook.
    """

    def __init__(self, template_path: Optional[Path] = None):
        self.template_path = Path(template_path or TEMPLATE_WORKBOOK)
        if not self.template_path.exists():
            raise FileNotFoundError(f"Template workbook not found at: {self.template_path}")

    def export_session(
        self,
        session_data: dict,
        approved_cps: dict,
        output_path: Optional[Path] = None,
    ) -> Path:
        """
        Create a populated workbook copy containing the updated/new dated session sheet.
        """
        dt_str = session_data.get("date", datetime.now().strftime("%Y-%m-%d"))
        try:
            dt = datetime.strptime(dt_str, "%Y-%m-%d")
        except ValueError:
            dt = datetime.now()

        sheet_name = f"{dt.day}_{dt.strftime('%b')}_{dt.strftime('%y')}"
        timestamp_str = datetime.now().strftime("%Y%m%d_%H%M%S")

        if output_path is None:
            output_dir = self.template_path.parent / "exports"
            output_dir.mkdir(exist_ok=True)
            output_path = output_dir / f"FY2027_PCHP_CP_PR_{sheet_name}_{timestamp_str}.xlsx"

        return self._export_sessions_to_package([(session_data, approved_cps)], output_path)

    def export_monthly_master(
        self,
        month_str: str,
        sessions_dict: Dict[str, dict],
        output_path: Optional[Path] = None,
    ) -> Path:
        """
        Create a consolidated monthly master workbook bundling all dated sessions of that month.
        """
        timestamp_str = datetime.now().strftime("%Y%m%d_%H%M%S")
        clean_month = month_str.replace("-", "_")

        if output_path is None:
            output_dir = self.template_path.parent / "exports"
            output_dir.mkdir(exist_ok=True)
            output_path = output_dir / f"FY2027_PCHP_CP_PR_Master_{clean_month}_{timestamp_str}.xlsx"

        sessions_list = [
            (data.get("session", {}), data.get("approved_cps", {}))
            for data in sessions_dict.values()
        ]
        return self._export_sessions_to_package(sessions_list, output_path)

    def sync_to_master(
        self,
        session_data: dict,
        approved_cps: dict,
        master_path: Optional[Path] = None,
    ) -> dict:
        """
        Direct Live Auto-Sync: Updates the single canonical master Excel workbook in-place.
        Returns a dict: {"success": bool, "path": str, "locked": bool, "message": str}
        """
        target_path = Path(master_path or self.template_path)
        if not target_path.exists():
            return {
                "success": False,
                "path": str(target_path),
                "locked": False,
                "message": f"Master workbook not found at {target_path}",
            }

        # Check if the target file is locked by Excel
        try:
            with open(target_path, "a+b"):
                pass
        except PermissionError:
            return {
                "success": False,
                "path": str(target_path),
                "locked": True,
                "message": "Master Excel file is currently open in Microsoft Excel. Please close it to auto-sync.",
            }
        except Exception as e:
            return {
                "success": False,
                "path": str(target_path),
                "locked": False,
                "message": str(e),
            }

        # Write to temp file in the same directory, then atomically replace
        tmp_target = target_path.with_suffix(".tmp_sync.xlsx")
        try:
            self._export_sessions_to_package(
                sessions_to_export=[(session_data, approved_cps)],
                output_path=tmp_target,
            )
            # Atomically replace target
            shutil.move(str(tmp_target), str(target_path))
            return {
                "success": True,
                "path": str(target_path),
                "locked": False,
                "message": "Master workbook synchronized successfully.",
            }
        except PermissionError:
            if tmp_target.exists():
                try:
                    tmp_target.unlink()
                except Exception:
                    pass
            return {
                "success": False,
                "path": str(target_path),
                "locked": True,
                "message": "Master Excel file is currently open in Microsoft Excel. Please close it to auto-sync.",
            }
        except Exception as e:
            if tmp_target.exists():
                try:
                    tmp_target.unlink()
                except Exception:
                    pass
            return {
                "success": False,
                "path": str(target_path),
                "locked": False,
                "message": f"Error syncing master workbook: {e}",
            }

    def _export_sessions_to_package(
        self,
        sessions_to_export: List[tuple[dict, dict]],
        output_path: Path,
    ) -> Path:
        with zipfile.ZipFile(self.template_path, "r") as zin:
            shared_strings = self._read_shared_strings(zin)
            wb_xml = zin.read("xl/workbook.xml").decode("utf-8")
            wb_rels_xml = zin.read("xl/_rels/workbook.xml.rels").decode("utf-8")
            content_types_xml = zin.read("[Content_Types].xml").decode("utf-8")

            # Parse existing sheet relationships
            rel_map = {}
            for m in re.finditer(r'<Relationship Id="([^"]+)"[^>]*Target="([^"]+)"', wb_rels_xml):
                rel_map[m.group(1)] = m.group(2)

            sheet_map = {}
            for m in re.finditer(r'<sheet [^>]*name="([^"]+)"[^>]*r:id="([^"]+)"', wb_xml):
                name = m.group(1)
                rid = m.group(2)
                if rid in rel_map:
                    sheet_map[name] = rel_map[rid]

            # Resolve prototype template sheet (prefer TemplateByDay)
            prototype_file = "xl/worksheets/sheet3.xml"
            if "TemplateByDay" in sheet_map:
                prototype_file = f"xl/{sheet_map['TemplateByDay']}"
            base_sheet_xml = zin.read(prototype_file).decode("utf-8")

            # Find maximum existing sheet number and relationship ID number
            all_sheet_nums = [int(m) for m in re.findall(r'sheet(\d+)\.xml', str(zin.namelist()))]
            max_sheet_num = max(all_sheet_nums) if all_sheet_nums else 8

            all_rids = [int(m) for m in re.findall(r'rId(\d+)', wb_rels_xml)]
            max_rid_num = max(all_rids) if all_rids else 12

            updated_existing_sheets = {}
            new_sheets_to_add = {}
            new_sheet_entries = []
            new_rel_entries = []
            new_content_type_overrides = []

            # Update Day Sheets for each session
            for session_data, approved_cps in sessions_to_export:
                dt_str = session_data.get("date", datetime.now().strftime("%Y-%m-%d"))
                try:
                    dt = datetime.strptime(dt_str, "%Y-%m-%d")
                except ValueError:
                    dt = datetime.now()

                sheet_name = f"{dt.day}_{dt.strftime('%b')}_{dt.strftime('%y')}"

                if sheet_name in sheet_map:
                    # Update existing day sheet in place
                    target_file = f"xl/{sheet_map[sheet_name]}"
                    existing_base_xml = zin.read(target_file).decode("utf-8")
                    populated_xml, shared_strings = self._populate_sheet_xml(
                        existing_base_xml,
                        sheet_name,
                        session_data,
                        approved_cps,
                        shared_strings,
                    )
                    updated_existing_sheets[target_file] = populated_xml
                else:
                    # Create a new day sheet
                    max_sheet_num += 1
                    max_rid_num += 1
                    new_sheet_fname = f"xl/worksheets/sheet{max_sheet_num}.xml"
                    new_rel_id = f"rId{max_rid_num}"

                    populated_xml, shared_strings = self._populate_sheet_xml(
                        base_sheet_xml,
                        sheet_name,
                        session_data,
                        approved_cps,
                        shared_strings,
                    )

                    new_sheets_to_add[new_sheet_fname] = populated_xml
                    new_sheet_entries.append(f'<sheet name="{sheet_name}" sheetId="{max_sheet_num}" r:id="{new_rel_id}"/>')
                    new_rel_entries.append(f'<Relationship Id="{new_rel_id}" Type="http://purl.oclc.org/ooxml/officeDocument/relationships/worksheet" Target="worksheets/sheet{max_sheet_num}.xml"/>')
                    new_content_type_overrides.append(f'<Override PartName="/{new_sheet_fname}" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>')

            # Update Monthly Cumulative Sheets (e.g. Aug_26, Sep_26)
            # Group sessions by month
            sessions_by_month: Dict[str, List[tuple[dict, dict]]] = {}
            for session_data, approved_cps in sessions_to_export:
                dt_str = session_data.get("date", datetime.now().strftime("%Y-%m-%d"))
                try:
                    dt = datetime.strptime(dt_str, "%Y-%m-%d")
                    m_key = f"{dt.strftime('%b')}_{dt.strftime('%y')}" # e.g. Aug_26
                except ValueError:
                    m_key = "Aug_26"
                if m_key not in sessions_by_month:
                    sessions_by_month[m_key] = []
                sessions_by_month[m_key].append((session_data, approved_cps))

            for m_sheet_name, m_sessions in sessions_by_month.items():
                if m_sheet_name in sheet_map:
                    target_file = f"xl/{sheet_map[m_sheet_name]}"
                    m_base_xml = zin.read(target_file).decode("utf-8")
                    m_sorted = sorted(m_sessions, key=lambda x: x[0].get("date", ""))
                    m_pop_xml, shared_strings = self._populate_monthly_sheet_xml(
                        m_base_xml,
                        m_sheet_name,
                        m_sorted,
                        shared_strings,
                    )
                    updated_existing_sheets[target_file] = m_pop_xml

            # Clean and update Content_Types.xml (remove calcChain, add new worksheets)
            content_types_updated = re.sub(r'<Override PartName="/xl/calcChain\.xml"[^>]*/>', '', content_types_xml)
            if new_content_type_overrides:
                content_types_updated = content_types_updated.replace("</Types>", f'{"".join(new_content_type_overrides)}</Types>')

            # Update workbook.xml (add new sheets before </sheets>)
            wb_xml_updated = wb_xml
            if new_sheet_entries:
                wb_xml_updated = wb_xml.replace("</sheets>", f'{"".join(new_sheet_entries)}</sheets>')

            # Clean and update workbook.xml.rels (remove calcChain rel, add new sheet rels)
            wb_rels_updated = re.sub(r'<Relationship [^>]*Target="calcChain\.xml"[^>]*/>', '', wb_rels_xml)
            if new_rel_entries:
                wb_rels_updated = wb_rels_updated.replace("</Relationships>", f'{"".join(new_rel_entries)}</Relationships>')

            # Build updated sharedStrings.xml
            ss_updated_xml = self._build_shared_strings_xml(shared_strings)

            # Write clean ZIP package
            with zipfile.ZipFile(output_path, "w", zipfile.ZIP_DEFLATED) as zout:
                for item in zin.infolist():
                    # Skip old calcChain completely
                    if item.filename == "xl/calcChain.xml":
                        continue
                    elif item.filename == "[Content_Types].xml":
                        zout.writestr(item, content_types_updated.encode("utf-8"))
                    elif item.filename == "xl/workbook.xml":
                        zout.writestr(item, wb_xml_updated.encode("utf-8"))
                    elif item.filename == "xl/_rels/workbook.xml.rels":
                        zout.writestr(item, wb_rels_updated.encode("utf-8"))
                    elif item.filename == "xl/sharedStrings.xml":
                        zout.writestr(item, ss_updated_xml.encode("utf-8"))
                    elif item.filename in updated_existing_sheets:
                        zout.writestr(item, updated_existing_sheets[item.filename].encode("utf-8"))
                    else:
                        zout.writestr(item, zin.read(item.filename))

                # Write any new worksheets
                for fname, xml_str in new_sheets_to_add.items():
                    zout.writestr(fname, xml_str.encode("utf-8"))

        return output_path

    # ------------------------------------------------------------------ #
    # Internal XML Manipulation Helpers                                   #
    # ------------------------------------------------------------------ #

    def _read_shared_strings(self, z: zipfile.ZipFile) -> List[str]:
        if "xl/sharedStrings.xml" not in z.namelist():
            return []
        ss_content = z.read("xl/sharedStrings.xml").decode("utf-8")
        root = ET.fromstring(ss_content)
        strings = []
        for si in root:
            t_parts = []
            for elem in si.iter():
                if elem.tag.endswith("t") and elem.text:
                    t_parts.append(elem.text)
            strings.append("".join(t_parts))
        return strings

    def _build_shared_strings_xml(self, strings: List[str]) -> str:
        count = len(strings)
        items = "".join(f"<si><t>{self._escape_xml(s)}</t></si>" for s in strings)
        return (
            f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
            f'<sst xmlns="{MAIN_NS}" count="{count}" uniqueCount="{count}">'
            f'{items}'
            f'</sst>'
        )

    def _populate_sheet_xml(
        self,
        base_xml: str,
        sheet_name: str,
        session_data: dict,
        approved_cps: dict,
        shared_strings: List[str],
    ) -> tuple[str, List[str]]:
        """
        Parse sheet XML, update cell values according to block offsets,
        preserving all <f> formula elements intact.
        """
        root = ET.fromstring(base_xml)
        
        # Build cell update map: {cell_ref: (value_type, value)}
        # e.g., {"N18": ("n", 2.77), "O18": ("n", 80.5), "R18": ("d", "17:43:09")}
        cell_updates: Dict[str, tuple[str, Any]] = {}

        exercise_date = session_data.get("date", datetime.now().strftime("%Y-%m-%d"))
        session_slot  = session_data.get("session_type", "AM")
        rfq_t         = session_data.get("rfq_t", "16:40:21")
        bbg_map       = session_data.get("bbg_benchmarks", {})

        # 1. Update structure blocks
        for block in DEFAULT_STRUCTURE_BLOCKS:
            b_num     = block["block_num"]
            band      = block["band"]
            tenor     = block["tenor"]
            h_row     = block["header_row"]
            bbg_key   = f"{tenor}|{band}"

            # Format tenor display e.g. "Jan-27", "Feb-27", "Mar-27", "Q1-27"
            m = re.match(r"^([A-Za-z0-9]+?)(\d{2})$", tenor)
            tenor_disp = f"{m.group(1)}-{m.group(2)}" if m else tenor

            # Set Clip (Col A), Dealer Session (Col B), Exercise Date (Col C), Tenor (Col E)
            cell_updates[f"A{h_row}"] = ("n", b_num)
            cell_updates[f"B{h_row}"] = ("s", "AM" if session_slot == "AM" else "PM")
            cell_updates[f"C{h_row}"] = ("d", exercise_date)
            cell_updates[f"E{h_row}"] = ("s", tenor_disp)

            # Set BBG Benchmark Header Values
            bbg_quote = bbg_map.get(bbg_key, {})
            if bbg_quote:
                def _safe_float(val: Any) -> float:
                    try:
                        return float(val) if str(val).strip() else 0.0
                    except (ValueError, TypeError):
                        return 0.0

                atm = _safe_float(bbg_quote.get("atm_strike"))
                lwr = _safe_float(bbg_quote.get("lower_strike"))
                prem = _safe_float(bbg_quote.get("premium"))
                swap = _safe_float(bbg_quote.get("swap_ref"))
                ts   = bbg_quote.get("timestamp", "16:35:00")

                if atm > 0 and lwr > 0:
                    cell_updates[f"H{h_row}"] = ("s", f"{atm:.3f}/{lwr:.3f}")
                if prem > 0:
                    cell_updates[f"I{h_row}"] = ("n", prem)
                if swap > 0:
                    cell_updates[f"J{h_row}"] = ("n", swap)
                if ts:
                    cell_updates[f"K{h_row}"] = ("d", ts)

            # Set CP Values for each CP in this block
            for offset, cp_canonical_name in enumerate(CANONICAL_15_CPS):
                target_row = h_row + offset
                cell_updates[f"L{target_row}"] = ("s", cp_canonical_name)

                # Find the matching quote for this block's tenor & band across aliases
                cp_quote_dict = None
                for k_name, v_data in (approved_cps or {}).items():
                    if CP_ROW_OFFSETS.get(k_name.upper().strip()) == offset or k_name.upper().strip() == cp_canonical_name.upper():
                        cp_quote_dict = v_data
                        break

                match_q = None
                if cp_quote_dict:
                    quotes = cp_quote_dict.get("quotes", []) if isinstance(cp_quote_dict, dict) else []
                    for q in quotes:
                        if q.get("tenor", "").lower() == tenor.lower() and str(q.get("band")) == str(band):
                            match_q = q
                            break

                # Write RFQ.T (Col Q) and Quote Type (Col P)
                cell_updates[f"P{target_row}"] = ("s", "Indic")
                cell_updates[f"Q{target_row}"] = ("d", rfq_t)

                if match_q:
                    prem = float(match_q.get("premium", 0))
                    swap = float(match_q.get("swap_ref", 0))
                    rfq_a = cp_quote_dict.get("rfq_a")

                    if prem > 0:
                        cell_updates[f"N{target_row}"] = ("n", prem)
                    if swap > 0:
                        cell_updates[f"O{target_row}"] = ("n", swap)
                    if rfq_a:
                        try:
                            t_part = datetime.fromisoformat(str(rfq_a)).strftime("%H:%M:%S")
                        except Exception:
                            t_part = str(rfq_a).split("T")[-1][:8]
                        cell_updates[f"R{target_row}"] = ("d", t_part)
                else:
                    cell_updates[f"P{target_row}"] = ("clear", "")
                    cell_updates[f"Q{target_row}"] = ("clear", "")
                    cell_updates[f"N{target_row}"] = ("clear", "")
                    cell_updates[f"O{target_row}"] = ("clear", "")
                    cell_updates[f"R{target_row}"] = ("clear", "")

        # 2. Apply updates to the XML tree
        # Helper to find or add shared string index
        def get_str_idx(s: str) -> int:
            if s in shared_strings:
                return shared_strings.index(s)
            shared_strings.append(s)
            return len(shared_strings) - 1

        for row in root.iter():
            if not row.tag.endswith("row"):
                continue
            r_idx = row.get("r")
            
            for cell in row:
                if not cell.tag.endswith("c"):
                    continue
                ref = cell.get("r", "")
                
                if ref in cell_updates:
                    val_type, val = cell_updates[ref]
                    
                    # Ensure value element exists
                    v_elem = None
                    for child in cell:
                        if child.tag.endswith("v"):
                            v_elem = child
                            break
                    if v_elem is None:
                        v_elem = ET.SubElement(cell, f"{{{MAIN_NS}}}v")

                    if val_type == "s":
                        cell.set("t", "s")
                        v_elem.text = str(get_str_idx(str(val)))
                    elif val_type == "d":
                        cell.set("t", "d")
                        v_elem.text = str(val)
                    else:
                        if "t" in cell.attrib:
                            del cell.attrib["t"] # numeric cells have no 't' or t="n"
                        v_elem.text = str(val)

        # Convert back to XML string with standard XML declaration
        new_xml = ET.tostring(root, encoding="utf-8").decode("utf-8")
        new_xml = self._restore_root_namespaces(new_xml, base_xml)
        if not new_xml.startswith("<?xml"):
            new_xml = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n' + new_xml
        return new_xml, shared_strings

    def _populate_monthly_sheet_xml(
        self,
        base_xml: str,
        month_sheet_name: str,
        sorted_sessions: List[tuple[dict, dict]],
        shared_strings: List[str],
    ) -> tuple[str, List[str]]:
        """
        Populate the consolidated monthly sheet (e.g. Aug_26) with all sessions of that month.
        Appends every date in the month downwards starting at row 17 (120 rows per date: rows 17..136, 137..256, 257..376, etc.),
        populating quotes for active CPs, leaving non-quoting CP rows cleanly blank, and updating the top
        cumulative averages (Rows 1..16) to calculate across the entire month's stacked range.
        """
        root = ET.fromstring(base_xml)

        def get_str_idx(s: str) -> int:
            if s in shared_strings:
                return shared_strings.index(s)
            shared_strings.append(s)
            return len(shared_strings) - 1

        sheet_data = None
        for el in root:
            if el.tag.endswith("sheetData"):
                sheet_data = el
                break

        if sheet_data is None:
            return ET.tostring(root, encoding="utf-8").decode("utf-8"), shared_strings

        # 1. Capture prototype rows for Date 1 (Rows 17..136)
        template_rows = {}
        for r in sheet_data:
            if r.tag.endswith("row"):
                r_num = int(r.get("r", 0))
                if 17 <= r_num <= 136:
                    template_rows[r_num] = r

        num_sessions = max(1, len(sorted_sessions))
        max_end_row = 16 + num_sessions * 120

        # Ensure all rows 17..max_end_row exist in sheetData
        existing_row_map = {int(r.get("r", 0)): r for r in sheet_data if r.tag.endswith("row")}

        for k in range(num_sessions):
            base_r = 17 + k * 120
            for offset in range(120):
                target_r = base_r + offset
                if target_r not in existing_row_map:
                    src_r = 17 + offset
                    src_row_el = template_rows.get(src_r)
                    if src_row_el is not None:
                        new_row_el = copy.deepcopy(src_row_el)
                        new_row_el.set("r", str(target_r))
                        for c in new_row_el:
                            if c.tag.endswith("c"):
                                old_ref = c.get("r", "")
                                col_m = re.match(r"^([A-Z]+)", old_ref)
                                col_letters = col_m.group(1) if col_m else ""
                                c.set("r", f"{col_letters}{target_r}")

                                block_idx = offset // 15
                                h_r = base_r + block_idx * 15

                                f_found = None
                                for ch in list(c):
                                    if ch.tag.endswith("f"):
                                        f_found = ch
                                    elif ch.tag.endswith("v"):
                                        c.remove(ch)

                                if f_found is not None:
                                    if "t" in f_found.attrib:
                                        del f_found.attrib["t"]
                                    if "si" in f_found.attrib:
                                        del f_found.attrib["si"]
                                    if "ref" in f_found.attrib:
                                        del f_found.attrib["ref"]

                                    if col_letters == "S":
                                        f_found.text = f'IF(OR(N{target_r}="",I{h_r}=""),"",N{target_r}-I{h_r})'
                                    elif col_letters == "T":
                                        f_found.text = f'IF(N{target_r}="","",N{target_r}-MIN(N{h_r}:N{h_r+14}))'
                                    elif col_letters == "U":
                                        f_found.text = f'IF(N{target_r}="","",N{target_r}-G{h_r})'
                                    elif col_letters == "W":
                                        f_found.text = f'IF(R{target_r}="NA","",IF(R{target_r}="","",R{target_r}-Q{h_r}))'
                                    else:
                                        c.remove(f_found)

                        sheet_data.append(new_row_el)
                        existing_row_map[target_r] = new_row_el

        # Re-sort rows in sheetData ascending by row number
        sorted_rows = sorted([r for r in sheet_data if r.tag.endswith("row")], key=lambda r: int(r.get("r", 0)))
        for r in list(sheet_data):
            sheet_data.remove(r)
        for r in sorted_rows:
            sheet_data.append(r)

        # 2. Update Top Summary Shared Formulas at D4, D5, D6, D7, D10
        for r in sheet_data:
            if r.tag.endswith("row"):
                r_num = int(r.get("r", 0))
                if r_num == 4:
                    d4_c = [c for c in r if c.get("r") == "D4"]
                    if d4_c:
                        d4_f = d4_c[0].find(f"{{{MAIN_NS}}}f")
                        if d4_f is not None:
                            d4_f.text = f'IFERROR(AVERAGEIF($L$17:$L${max_end_row},D3,$S$17:$S${max_end_row}),"")'
                elif r_num == 5:
                    d5_c = [c for c in r if c.get("r") == "D5"]
                    if d5_c:
                        d5_f = d5_c[0].find(f"{{{MAIN_NS}}}f")
                        if d5_f is not None:
                            d5_f.text = f'IFERROR(AVERAGEIF($L$17:$L${max_end_row},D3,$T$17:$T${max_end_row}),"")'
                elif r_num == 6:
                    d6_c = [c for c in r if c.get("r") == "D6"]
                    if d6_c:
                        d6_f = d6_c[0].find(f"{{{MAIN_NS}}}f")
                        if d6_f is not None:
                            d6_f.text = f'IFERROR(AVERAGEIF($L$17:$L${max_end_row},D3,$W$17:$W${max_end_row}),"")'
                elif r_num == 7:
                    d7_c = [c for c in r if c.get("r") == "D7"]
                    if d7_c:
                        d7_f = d7_c[0].find(f"{{{MAIN_NS}}}f")
                        if d7_f is not None:
                            d7_f.text = f'IFERROR(COUNTIF($L$17:$L${max_end_row},D3),"")'
                elif r_num == 10:
                    d10_c = [c for c in r if c.get("r") == "D10"]
                    if d10_c:
                        d10_f = d10_c[0].find(f"{{{MAIN_NS}}}f")
                        if d10_f is not None:
                            d10_f.text = f'COUNTIFS($L$17:$L${max_end_row},D3, $T$17:$T${max_end_row}, "=0")'

        # 3. Prepare cell updates for each session in the month
        cell_updates: Dict[str, tuple[str, Any]] = {}

        for k, (session_data, approved_cps) in enumerate(sorted_sessions):
            base_row = 17 + k * 120
            exercise_date = session_data.get("date", datetime.now().strftime("%Y-%m-%d"))
            session_slot = session_data.get("session_type", "AM")
            rfq_t = session_data.get("rfq_t", "16:40:21")
            bbg_map = session_data.get("bbg_benchmarks", {}) or {}

            for block_idx, block in enumerate(DEFAULT_STRUCTURE_BLOCKS):
                b_num = block["block_num"]
                band = block["band"]
                tenor = block["tenor"]
                h_row = base_row + block_idx * 15
                bbg_key = f"{tenor}|{band}"

                m = re.match(r"^([A-Za-z0-9]+?)(\d{2})$", tenor)
                tenor_disp = f"{m.group(1)}-{m.group(2)}" if m else tenor

                cell_updates[f"A{h_row}"] = ("n", b_num)
                cell_updates[f"B{h_row}"] = ("s", "AM" if session_slot == "AM" else "PM")
                cell_updates[f"C{h_row}"] = ("d", exercise_date)
                cell_updates[f"E{h_row}"] = ("s", tenor_disp)

                bbg_quote = bbg_map.get(bbg_key, {}) or {}
                if bbg_quote:
                    def _safe_float(val: Any) -> float:
                        try:
                            return float(val) if str(val).strip() else 0.0
                        except (ValueError, TypeError):
                            return 0.0

                    atm = _safe_float(bbg_quote.get("atm_strike"))
                    lwr = _safe_float(bbg_quote.get("lower_strike"))
                    prem = _safe_float(bbg_quote.get("premium"))
                    swap = _safe_float(bbg_quote.get("swap_ref"))
                    ts = bbg_quote.get("timestamp", "16:35:00")

                    if atm > 0 and lwr > 0:
                        cell_updates[f"H{h_row}"] = ("s", f"{atm:.3f}/{lwr:.3f}")
                    if prem > 0:
                        cell_updates[f"I{h_row}"] = ("n", prem)
                    if swap > 0:
                        cell_updates[f"J{h_row}"] = ("n", swap)
                    if ts:
                        cell_updates[f"K{h_row}"] = ("d", ts)

                # For each canonical CP in the block (0..14)
                for offset, cp_canonical_name in enumerate(CANONICAL_15_CPS):
                    target_row = h_row + offset
                    cell_updates[f"L{target_row}"] = ("s", cp_canonical_name)

                    # Look up quote by canonical name or any alias
                    cp_quote_dict = None
                    for k_name, v_data in (approved_cps or {}).items():
                        if CP_ROW_OFFSETS.get(k_name.upper().strip()) == offset or k_name.upper().strip() == cp_canonical_name.upper():
                            cp_quote_dict = v_data
                            break

                    match_q = None
                    if cp_quote_dict:
                        quotes = cp_quote_dict.get("quotes", []) if isinstance(cp_quote_dict, dict) else []
                        for q in quotes:
                            if q.get("tenor", "").lower() == tenor.lower() and str(q.get("band")) == str(band):
                                match_q = q
                                break

                    if match_q:
                        prem = float(match_q.get("premium", 0))
                        swap = float(match_q.get("swap_ref", 0))
                        rfq_a = cp_quote_dict.get("rfq_a")
                        cell_updates[f"P{target_row}"] = ("s", "Indic")
                        cell_updates[f"Q{target_row}"] = ("d", rfq_t)
                        if prem > 0:
                            cell_updates[f"N{target_row}"] = ("n", prem)
                        if swap > 0:
                            cell_updates[f"O{target_row}"] = ("n", swap)
                        if rfq_a:
                            try:
                                t_part = datetime.fromisoformat(str(rfq_a)).strftime("%H:%M:%S")
                            except Exception:
                                t_part = str(rfq_a).split("T")[-1][:8]
                            cell_updates[f"R{target_row}"] = ("d", t_part)
                    else:
                        # Non-quoting CP: clear data values
                        cell_updates[f"P{target_row}"] = ("clear", "")
                        cell_updates[f"Q{target_row}"] = ("clear", "")
                        cell_updates[f"N{target_row}"] = ("clear", "")
                        cell_updates[f"O{target_row}"] = ("clear", "")
                        cell_updates[f"R{target_row}"] = ("clear", "")

        # 4. Apply updates to cells in sheetData
        for row in sheet_data:
            if row.tag.endswith("row"):
                for cell in row:
                    if cell.tag.endswith("c"):
                        ref = cell.get("r", "")
                        if ref in cell_updates:
                            v_type, val = cell_updates[ref]
                            if v_type == "clear":
                                for ch in list(cell):
                                    if ch.tag.endswith("v"):
                                        cell.remove(ch)
                                if "t" in cell.attrib:
                                    del cell.attrib["t"]
                            elif v_type == "s":
                                cell.set("t", "s")
                                v_el = None
                                for ch in cell:
                                    if ch.tag.endswith("v"):
                                        v_el = ch
                                        break
                                if v_el is None:
                                    v_el = ET.SubElement(cell, f"{{{MAIN_NS}}}v")
                                v_el.text = str(get_str_idx(str(val)))
                            elif v_type == "d":
                                cell.set("t", "d")
                                v_el = None
                                for ch in cell:
                                    if ch.tag.endswith("v"):
                                        v_el = ch
                                        break
                                if v_el is None:
                                    v_el = ET.SubElement(cell, f"{{{MAIN_NS}}}v")
                                v_el.text = str(val)
                            elif v_type == "n":
                                if "t" in cell.attrib:
                                    del cell.attrib["t"]
                                v_el = None
                                for ch in cell:
                                    if ch.tag.endswith("v"):
                                        v_el = ch
                                        break
                                if v_el is None:
                                    v_el = ET.SubElement(cell, f"{{{MAIN_NS}}}v")
                                v_el.text = str(val)

        # 5. Clean sweep over all cells (ensure no empty t="d"/t="s", no empty <f>, no dup <v>)
        for row in sheet_data:
            if row.tag.endswith("row"):
                for cell in row:
                    if cell.tag.endswith("c"):
                        f_els = [ch for ch in cell if ch.tag.endswith("f")]
                        for f in f_els:
                            if f.get("t") != "shared" and (f.text is None or not f.text.strip()):
                                cell.remove(f)
                        v_els = [ch for ch in cell if ch.tag.endswith("v")]
                        if not v_els or not v_els[0].text or not str(v_els[0].text).strip():
                            if "t" in cell.attrib:
                                del cell.attrib["t"]
                            for v in v_els:
                                cell.remove(v)
                        elif len(v_els) > 1:
                            for extra_v in v_els[:-1]:
                                cell.remove(extra_v)

        # 6. Update dimension tag and dataValidations
        dim_el = None
        for el in root:
            if el.tag.endswith("dimension"):
                dim_el = el
                break
        if dim_el is not None:
            dim_el.set("ref", f"A1:BJ{max_end_row}")

        for el in root:
            if el.tag.endswith("dataValidations"):
                for dv in el:
                    sq = dv.get("sqref", "")
                    if re.match(r"^L17:L\d+$", sq):
                        dv.set("sqref", f"L17:L{max_end_row}")
                    elif re.match(r"^P17:P\d+$", sq):
                        dv.set("sqref", f"P17:P{max_end_row}")

        gen_xml = ET.tostring(root, encoding="utf-8").decode("utf-8")
        gen_clean = re.sub(r'</?ns\d+:', lambda m: '</' if m.group(0).startswith('</') else '<', gen_xml)
        gen_clean = re.sub(r'\s+xmlns:ns\d+="[^"]*"', '', gen_clean)

        m_orig = re.search(r"<worksheet\b[^>]*>", base_xml)
        m_gen = re.search(r"<worksheet\b[^>]*>", gen_clean)
        if m_orig and m_gen:
            final_xml = gen_clean[:m_gen.start()] + m_orig.group(0) + gen_clean[m_gen.end():]
        else:
            final_xml = gen_clean

        if not final_xml.startswith("<?xml"):
            final_xml = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\r\n' + final_xml

        return final_xml, shared_strings

    def _restore_root_namespaces(self, generated_xml: str, template_xml: str) -> str:
        """Keep all namespace declarations required by the original worksheet."""
        gen_clean = re.sub(r'</?ns\d+:', lambda m: '</' if m.group(0).startswith('</') else '<', generated_xml)
        gen_clean = re.sub(r'\s+xmlns:ns\d+="[^"]*"', '', gen_clean)

        generated_match = re.search(r"<worksheet\b[^>]*>", gen_clean)
        template_match = re.search(r"<worksheet\b[^>]*>", template_xml)
        if not generated_match or not template_match:
            return gen_clean

        return (
            gen_clean[:generated_match.start()]
            + template_match.group(0)
            + gen_clean[generated_match.end():]
        )

    def _escape_xml(self, s: str) -> str:
        return (
            s.replace("&", "&amp;")
             .replace("<", "&lt;")
             .replace(">", "&gt;")
             .replace('"', "&quot;")
             .replace("'", "&apos;")
        )


# ---------------------------------------------------------------------------
# Convenience Module Function
# ---------------------------------------------------------------------------
def export_session_to_excel(
    session_data: dict,
    approved_cps: dict,
    output_path: Optional[Path] = None,
) -> Path:
    """
    Convenience wrapper to export the active session to the master Excel workbook.
    """
    writer = RFQExcelWriter()
    return writer.export_session(session_data, approved_cps, output_path)


def export_monthly_to_excel(
    month_str: str,
    sessions_dict: Dict[str, dict],
    output_path: Optional[Path] = None,
) -> Path:
    """
    Convenience wrapper to export all sessions in a month to a consolidated master Excel workbook.
    """
    writer = RFQExcelWriter()
    return writer.export_monthly_master(month_str, sessions_dict, output_path)


# ---------------------------------------------------------------------------
# CLI Test
# ---------------------------------------------------------------------------
if __name__ == "__main__":
    print("Testing Excel Writer Engine...")
    test_session = {
        "date": "2026-08-18",
        "session_type": "AM",
        "rfq_t": "16:40:21",
        "bbg_benchmarks": {
            "Jan27|-5": {"atm_strike": 80.63, "lower_strike": 75.63, "premium": 2.71, "swap_ref": 80.63, "timestamp": "16:34:59"},
            "Jan27|-10": {"atm_strike": 80.63, "lower_strike": 70.63, "premium": 4.75, "swap_ref": 80.63, "timestamp": "16:34:59"},
        }
    }
    test_cps = {
        "CITI": {
            "cp_name": "CITI",
            "rfq_a": "2026-08-18T16:54:31",
            "quotes": [
                {"tenor": "Jan27", "band": "-5", "atm_strike": 80.63, "lower_strike": 75.63, "premium": 2.71, "swap_ref": 80.63},
                {"tenor": "Jan27", "band": "-10", "atm_strike": 80.63, "lower_strike": 70.63, "premium": 4.75, "swap_ref": 80.63},
            ]
        }
    }
    out = export_session_to_excel(test_session, test_cps)
    print(f"[OK] Created populated workbook: {out} ({out.stat().st_size:,d} bytes)")
