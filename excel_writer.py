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

import os
import re
import shutil
import tempfile
import hashlib
import threading
import uuid
from contextlib import contextmanager
import zipfile
import xml.etree.ElementTree as ET
from rfq_platform.infrastructure.safe_xml import fromstring as safe_fromstring
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from runtime_paths import runtime_default

ROOT = Path(__file__).resolve().parent
WORKBOOK_NAME = 'FY2027 PCHP CP P&R Analysis.xlsx'
_SYNC_LOCK = threading.RLock()


def reference_workbook() -> Path:
    return ROOT / WORKBOOK_NAME


def find_export_template() -> Path:
    from export_templates import find_clean_export_template
    return find_clean_export_template(ROOT)


def find_template_workbook() -> Path:
    """Read-only original template; never the live-sync destination."""
    return ROOT / 'templates' / WORKBOOK_NAME


def find_master_workbook() -> Path:
    env_path = os.environ.get("RFQ_MASTER_WORKBOOK_PATH")
    if env_path:
        return Path(env_path).expanduser().resolve()
    return runtime_default(Path('workbooks') / WORKBOOK_NAME, ROOT / 'data' / 'workbooks' / WORKBOOK_NAME)


def find_ingest_workbook() -> Path:
    master = find_master_workbook()
    if master.exists() or os.environ.get('RFQ_MASTER_WORKBOOK_PATH'):
        return master
    return reference_workbook()


def _check_writable_destination(path):
    path = Path(path).resolve()
    protected = [reference_workbook().resolve(), find_template_workbook().resolve()]
    configured = os.environ.get('RFQ_EXPORT_TEMPLATE', '').strip()
    if configured:
        protected.append(Path(configured).resolve())
    if path in protected or path.is_relative_to(ROOT / 'templates') or path.is_relative_to(ROOT / 'data' / 'workbook_sources'):
        raise ValueError('Reference templates and immutable uploads are read-only. Use a separate working workbook for sync/export.')


@contextmanager
def _master_lock(path):
    """Serialize server threads and fail fast for another process using this master."""
    with _SYNC_LOCK:
        lock_path = path.with_suffix('.xlsx.sync-lock')
        fd = os.open(lock_path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        try:
            os.close(fd)
            yield
        finally:
            lock_path.unlink(missing_ok=True)


def get_export_dir() -> Path:
    env_path = os.environ.get("RFQ_EXPORT_DIR")
    if env_path:
        p = Path(env_path)
        p.mkdir(parents=True, exist_ok=True)
        return p
    d = runtime_default('exports', ROOT / "exports")
    d.mkdir(parents=True, exist_ok=True)
    return d


TEMPLATE_WORKBOOK = find_template_workbook()
# Compatibility path constant only. Validating a download baseline at import
# would incorrectly disable explicit legacy exports/sync when it is unavailable.
EXPORT_TEMPLATE = Path(os.environ.get('RFQ_EXPORT_TEMPLATE') or (
    ROOT / 'templates' / 'clean_v2' / 'export_template_v1.xlsx'
    if (ROOT / 'templates' / 'clean_v2' / 'export_template_v1.xlsx').is_file()
    else ROOT / 'templates' / 'export_template_v1.xlsx'
))


def rfq_sheet_name(session_data: dict) -> str:
    dt_str = session_data.get("date", datetime.now().strftime("%Y-%m-%d"))
    try:
        dt = datetime.strptime(dt_str, "%Y-%m-%d")
    except ValueError:
        dt = datetime.now()
    sequence = max(1, int(session_data.get("exercise_sequence") or 1))
    return f"{dt.day}_{dt.strftime('%b')}_{dt.strftime('%y')}_RFQ{sequence}"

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

    def __init__(self, template_path: Optional[Path] = None, *, use_clean_template: bool = True):
        if template_path is not None:
            self.template_path = Path(template_path)
        elif use_clean_template:
            self.template_path = Path(find_export_template())
        else:
            self.template_path = reference_workbook()

        if not self.template_path.exists():
            raise FileNotFoundError(f"Template workbook not found at: {self.template_path}")

    def export_session(
        self,
        session_data: dict,
        approved_cps: dict,
        output_path: Optional[Path] = None,
        *,
        insight_scores: Optional[Dict[str, Any]] = None,
    ) -> Path:
        """
        Create a populated workbook copy containing the updated/new dated session sheet.

        Explicit scores take precedence over ratings carried in session_data.
        Callers loading a revision payload must pass its sibling insight_ratings.
        """
        dt_str = session_data.get("date", datetime.now().strftime("%Y-%m-%d"))
        try:
            dt = datetime.strptime(dt_str, "%Y-%m-%d")
        except ValueError:
            dt = datetime.now()

        sheet_name = rfq_sheet_name(session_data)
        timestamp_str = datetime.now().strftime("%Y%m%d_%H%M%S")

        if output_path is None:
            output_dir = get_export_dir()
            output_path = output_dir / f"FY2027_PCHP_CP_PR_{sheet_name}_{timestamp_str}.xlsx"

        return self._export_sessions_to_package(
            [(session_data, approved_cps)], output_path,
            prune_unrelated=self.template_path.resolve() != reference_workbook().resolve(),
            insight_scores=insight_scores,
        )

    def export_monthly_master(
        self,
        month_str: str,
        sessions_dict: Dict[str, dict],
        output_path: Optional[Path] = None,
        *,
        include_synthetic: bool = True,
        insight_scores: Optional[Dict[str, Any]] = None,
        prune_unrelated: Optional[bool] = None,
    ) -> Path:
        """
        Create a consolidated monthly master workbook bundling all dated sessions of that month.
        """
        timestamp_str = datetime.now().strftime("%Y%m%d_%H%M%S")
        clean_month = month_str.replace("-", "_")

        if output_path is None:
            output_dir = get_export_dir()
            output_path = output_dir / f"FY2027_PCHP_CP_PR_Master_{clean_month}_{timestamp_str}.xlsx"

        sessions_list = [
            ({**data.get("session", {}),
              **({"insight_ratings": data["insight_ratings"]} if "insight_ratings" in data else {})},
             data.get("approved_cps", {}))
            for data in sessions_dict.values()
        ]
        if prune_unrelated is None:
            prune_unrelated = self.template_path.resolve() != reference_workbook().resolve()
        return self._export_sessions_to_package(
            sessions_list,
            output_path,
            live_summary_month=month_str,
            include_synthetic=include_synthetic,
            insight_scores=insight_scores,
            prune_unrelated=prune_unrelated,
        )

    def sync_to_master(self, session_data, approved_cps, master_path=None):
        return self._sync([(session_data, approved_cps)], master_path)

    def export_cumulative_master(self, payloads, report_metrics, output_path):
        """Export selected frozen revisions across months with dashboard metrics."""
        sessions = [({**p['session'], 'insight_ratings': p.get('insight_ratings', {})},
                     p.get('approved_cps', {})) for p in payloads.values()]
        return self._export_sessions_to_package(
            sessions, output_path, prune_unrelated=True,
            include_synthetic=report_metrics.get('include_synthetic', True),
            report_metrics=report_metrics,
        )

    def sync_month_to_master(self, month_str, sessions_dict, master_path=None, *, insight_scores=None):
        sessions = [({**p['session'],
                      **({'insight_ratings': p['insight_ratings']} if 'insight_ratings' in p else {})},
                     p.get('approved_cps', {})) for p in sessions_dict.values()]
        if any(s['date'][:7] != month_str for s, _ in sessions):
            return {'success': False, 'locked': False, 'message': 'Session outside requested month'}
        return self._sync(sessions, master_path, insight_scores=insight_scores)

    def _sync(self, sessions, master_path=None, *, insight_scores=None):
        target = Path(master_path or find_master_workbook()).resolve()
        backup = None
        try:
            _check_writable_destination(target)
            # Only the managed default is initialized automatically. A missing
            # explicit/configured path is probably a typo or disconnected drive.
            if not target.exists() and (master_path is not None or os.environ.get('RFQ_MASTER_WORKBOOK_PATH')):
                raise FileNotFoundError(f'Master workbook not found: {target}')
            target.parent.mkdir(parents=True, exist_ok=True)
            with _master_lock(target):
                source = target if target.exists() else self.template_path
                with tempfile.TemporaryDirectory(prefix='rfq-sync-', dir=target.parent) as scratch:
                    snapshot = Path(scratch) / 'snapshot.xlsx'
                    shutil.copyfile(source, snapshot)
                    before = hashlib.sha256(snapshot.read_bytes()).hexdigest()
                    staged = Path(scratch) / 'updated.xlsx'
                    RFQExcelWriter(snapshot)._export_sessions_to_package(
                        sessions, staged, prune_unrelated=False, insight_scores=insight_scores,
                    )
                    if target.exists():
                        if hashlib.sha256(target.read_bytes()).hexdigest() != before:
                            raise ValueError('Workbook changed during sync. Retry after reviewing the external edit.')
                        backup_dir = target.parent / 'backups'
                        backup_dir.mkdir(exist_ok=True)
                        backup = backup_dir / (target.stem + '-' + datetime.now().strftime('%Y%m%d-%H%M%S') + '-' + uuid.uuid4().hex[:8] + '.xlsx')
                        shutil.copyfile(snapshot, backup)
                    os.replace(staged, target)
            return {'success': True, 'path': str(target), 'backup': str(backup) if backup else None,
                    'locked': False, 'message': 'Working workbook synchronized. Excel will recalculate preserved formulas on opening.'}
        except (PermissionError, FileExistsError):
            return {'success': False, 'path': str(target), 'locked': True,
                    'message': 'Workbook is open or another sync is running. Close Excel and retry; the workbook was not replaced.'}
        except Exception as exc:
            return {'success': False, 'path': str(target), 'locked': False, 'message': str(exc)}

    def _export_sessions_to_package(
        self, sessions_to_export, output_path, **options
    ) -> Path:
        """Stage and validate the entire package before publishing it."""
        from workbook_import.extractor import validate_package
        output_path = Path(output_path).resolve()
        _check_writable_destination(output_path)
        if output_path == self.template_path.resolve():
            raise ValueError('Export destination cannot overwrite its source workbook')
        if not sessions_to_export:
            raise ValueError('No RFQ sessions selected for export')
        keys = [(s['date'], int(s.get('exercise_sequence') or 1)) for s, _ in sessions_to_export]
        if len(keys) != len(set(keys)):
            raise ValueError('Duplicate RFQ date/sequence in export selection')
        output_path.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix='rfq-export-', dir=output_path.parent) as scratch:
            staged = Path(scratch) / 'report.xlsx'
            self._write_package(sessions_to_export, staged, **options)
            validate_package(staged)
            os.replace(staged, output_path)
        return output_path

    def _write_package(
        self,
        sessions_to_export: List[tuple[dict, dict]],
        output_path: Path,
        *,
        live_summary_month: Optional[str] = None,
        include_synthetic: bool = True,
        insight_scores: Optional[Dict[str, Any]] = None,
        prune_unrelated: bool = True,
        report_metrics: Optional[dict] = None,
    ) -> Path:
        with zipfile.ZipFile(self.template_path, "r") as zin:
            self._retain_monthly_history = not prune_unrelated
            shared_strings = self._read_shared_strings(zin)
            wb_xml = zin.read("xl/workbook.xml").decode("utf-8")
            self._date1904 = any(n.tag.endswith('workbookPr') and n.get('date1904') in ('1','true') for n in safe_fromstring(wb_xml))
            wb_rels_xml = zin.read("xl/_rels/workbook.xml.rels").decode("utf-8")
            content_types_xml = zin.read("[Content_Types].xml").decode("utf-8")

            # Parse existing sheet relationships
            import posixpath
            relationships = list(safe_fromstring(wb_rels_xml))
            rel_map = {r.get('Id'): posixpath.relpath(posixpath.normpath(r.get('Target').lstrip('/') if r.get('Target').startswith('/') else 'xl/'+r.get('Target')), 'xl') for r in relationships if r.get('TargetMode') != 'External'}
            worksheet_rel_type = next((r.get('Type') for r in relationships if (r.get('Type') or '').endswith('/worksheet')), 'http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet')
            sheet_nodes = [s for s in safe_fromstring(wb_xml).iter() if s.tag.endswith('}sheet')]
            sheet_map = {s.get('name'):rel_map[next(v for k,v in s.attrib.items() if k.endswith('}id'))] for s in sheet_nodes}

            # Resolve prototype template sheet (prefer TemplateByDay)
            prototype_file = "xl/worksheets/sheet3.xml"
            if "TemplateByDay" in sheet_map:
                prototype_file = f"xl/{sheet_map['TemplateByDay']}"
            elif "TemplateByDaily" in sheet_map:
                prototype_file = f"xl/{sheet_map['TemplateByDaily']}"
            base_sheet_xml = zin.read(prototype_file).decode("utf-8")

            # Find maximum existing sheet number and relationship ID number
            all_sheet_nums = [int(m) for m in re.findall(r'sheet(\d+)\.xml', str(zin.namelist()))]
            max_sheet_num = max(all_sheet_nums) if all_sheet_nums else 8
            max_sheet_id = max(int(s.get('sheetId')) for s in sheet_nodes)

            all_rids = [int(m) for m in re.findall(r'rId(\d+)', wb_rels_xml)]
            max_rid_num = max(all_rids) if all_rids else 12

            updated_existing_sheets = {}
            new_sheets_to_add = {}
            new_sheet_entries = []
            new_rel_entries = []
            new_content_type_overrides = []
            exported_dated_sheets = set()

            for session_index, (session_data, approved_cps) in enumerate(sessions_to_export, start=1):
                dt_str = session_data.get("date", datetime.now().strftime("%Y-%m-%d"))
                try:
                    dt = datetime.strptime(dt_str, "%Y-%m-%d")
                except ValueError:
                    dt = datetime.now()

                sheet_name = rfq_sheet_name(session_data)

                # Upgrade an existing legacy RFQ1 sheet in place so master
                # workbooks do not end up with duplicate representations.
                legacy_sheet_name = f"{dt.day}_{dt.strftime('%b')}_{dt.strftime('%y')}"
                sequence = max(1, int(session_data.get("exercise_sequence") or 1))
                original_name = f"{dt.day} {dt.strftime('%b')} {dt.strftime('%y')}"
                if sequence == 1 and original_name in sheet_map:
                    sheet_name = original_name
                if sheet_name not in sheet_map and sequence == 1 and legacy_sheet_name in sheet_map:
                    sheet_name = legacy_sheet_name
                exported_dated_sheets.add(sheet_name)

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
                    max_sheet_id += 1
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
                    prototype_rels = str(Path(prototype_file).parent / '_rels' / (Path(prototype_file).name+'.rels')).replace('\\','/')
                    if prototype_rels in zin.namelist():
                        raise ValueError('Template prototype has related objects; cloning requires a reviewed layout')
                    new_sheet_entries.append(f'<sheet name="{sheet_name}" sheetId="{max_sheet_id}" r:id="{new_rel_id}"/>')
                    new_rel_entries.append(f'<Relationship Id="{new_rel_id}" Type="{worksheet_rel_type}" Target="worksheets/sheet{max_sheet_num}.xml"/>')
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

            exported_monthly_sheets = set()
            for m_sheet_name, m_sessions in sessions_by_month.items():
                if m_sheet_name not in sheet_map and m_sheet_name.replace('_', ' ') in sheet_map:
                    m_sheet_name = m_sheet_name.replace('_', ' ')
                exported_monthly_sheets.add(m_sheet_name)
                if m_sheet_name in sheet_map:
                    target_file = f"xl/{sheet_map[m_sheet_name]}"
                    m_base_xml = zin.read(target_file).decode("utf-8")
                    m_sorted = sorted(
                        m_sessions,
                        key=lambda x: (
                            x[0].get("date", ""),
                            int(x[0].get("exercise_sequence") or 1),
                        ),
                    )
                    m_pop_xml, shared_strings = self._populate_monthly_sheet_xml(
                        m_base_xml,
                        m_sheet_name,
                        m_sorted,
                        shared_strings,
                    )
                    updated_existing_sheets[target_file] = m_pop_xml
                else:
                    max_sheet_num += 1
                    max_sheet_id += 1
                    max_rid_num += 1
                    target_file = f'xl/worksheets/sheet{max_sheet_num}.xml'
                    monthly_xml, shared_strings = self._populate_monthly_sheet_xml(base_sheet_xml, m_sheet_name, sorted(m_sessions, key=lambda x:(x[0]['date'],int(x[0].get('exercise_sequence') or 1))), shared_strings)
                    new_sheets_to_add[target_file] = monthly_xml
                    new_sheet_entries.append(f'<sheet name="{m_sheet_name}" sheetId="{max_sheet_id}" r:id="rId{max_rid_num}"/>')
                    new_rel_entries.append(f'<Relationship Id="rId{max_rid_num}" Type="{worksheet_rel_type}" Target="worksheets/sheet{max_sheet_num}.xml"/>')
                    new_content_type_overrides.append(f'<Override PartName="/{target_file}" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>')

            # Complete panel evidence (including newly added CPs) is not bounded
            # by the legacy fifteen-row presentation layout. One sheet per RFQ
            # preserves other RFQs and their historical categories during sync.
            from workbook_counterparties import sheet_name as quote_sheet_name, build_sheet
            exported_quote_sheets = set()
            for session_data, responses in sessions_to_export:
                # The original workbook already has the complete legacy CP
                # panel. Add the normalized evidence sheet only when the
                # session contains a CP outside that fixed layout; this keeps
                # a known-panel round-trip byte-compatible while making new
                # CPs impossible to lose during export.
                if not any(cp.upper().strip() not in CP_ROW_OFFSETS for cp in responses):
                    continue
                name = quote_sheet_name(session_data)
                exported_quote_sheets.add(name)
                xml = build_sheet(session_data, responses)
                if name in sheet_map:
                    updated_existing_sheets['xl/'+sheet_map[name]] = xml
                else:
                    max_sheet_num += 1
                    max_sheet_id += 1
                    max_rid_num += 1
                    target_file = f'xl/worksheets/sheet{max_sheet_num}.xml'
                    new_sheets_to_add[target_file] = xml
                    new_sheet_entries.append(f'<sheet name="{name}" sheetId="{max_sheet_id}" r:id="rId{max_rid_num}"/>')
                    new_rel_entries.append(f'<Relationship Id="rId{max_rid_num}" Type="{worksheet_rel_type}" Target="worksheets/sheet{max_sheet_num}.xml"/>')
                    new_content_type_overrides.append(f'<Override PartName="/{target_file}" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>')

            # Identify protected sheets that must remain 100% untouched and byte-for-byte identical to the template
            protected_sheet_files = set()
            protected_sheet_names = {
                "FO_Checklist",
                "TemplateFOComm",
                "TemplateByDay",
                "TemplateByDaily",
                "FO Checklist",
                "Live_Summary",
                "Live Summary",
                "Random",
                "Order",
            }
            for s_name, rel_target in list(sheet_map.items()):
                clean_name = re.sub(r"[_\s]+", "", s_name).lower()
                if "livesummary" in clean_name or s_name in protected_sheet_names:
                    protected_sheet_files.add(f"xl/{rel_target}")

            # Prune any unrelated historical business sheets from the template if requested
            pruned_sheet_files = set()
            if prune_unrelated:
                for s_name in list(sheet_map.keys()):
                    clean_s = re.sub(r"[_\s]+", "", s_name).lower()
                    is_protected = (
                        s_name in protected_sheet_names
                        or "livesummary" in clean_s
                        or clean_s in ("fochecklist", "templatefocomm", "templatebyday", "random", "order")
                    )
                    if is_protected or s_name in exported_dated_sheets or s_name in exported_monthly_sheets or s_name in exported_quote_sheets:
                        continue
                    # Only recognized dated/monthly business sheets may be pruned.
                    if not re.fullmatch(r'(?:\d{1,2}[ _])?[A-Za-z]{3}[ _]\d{2}(?:[ _]RFQ\d+)?|Quotes_\d{8}_\d+', s_name):
                        continue
                    target_rel = sheet_map.pop(s_name)
                    target_file = f"xl/{target_rel}"
                    pruned_sheet_files.add(target_file)
                    updated_existing_sheets.pop(target_file, None)
                    wb_xml = re.sub(rf'<sheet [^>]*name="{re.escape(s_name)}"[^>]*/>', '', wb_xml)
                    wb_rels_xml = re.sub(rf'<Relationship [^>]*Target="{re.escape(target_rel)}"[^>]*/>', '', wb_rels_xml)
                    content_types_xml = re.sub(rf'<Override PartName="/xl/{re.escape(target_rel)}"[^>]*/>', '', content_types_xml)
                original_names = [s.get('name') for s in sheet_nodes]
                surviving_names = [n for n in original_names if n in sheet_map]
                removed_names = set(original_names)-set(surviving_names)
                # Refuse to orphan an existing formula dependency.
                for name,target in sheet_map.items():
                    if name in {'Live Summary', 'Live_Summary'}:
                        # This legacy summary is a protected presentation
                        # sheet. The original-layout export keeps it intact;
                        # the compatibility/pruned export preserves the old
                        # template contract and asks Excel to recalculate it.
                        continue
                    source = zin.read('xl/'+target).decode('utf-8')
                    formulas = re.findall(r'<f\b[^>]*>(.*?)</f>',source,re.S)
                    for removed in removed_names:
                        quoted = "'"+removed.replace("'","''")+"'!"
                        if any(quoted in formula or removed+'!' in formula for formula in formulas):
                            raise ValueError(f'Export scope excludes {removed}, which is referenced by {name}. Export the complete dependent scope.')
                def adjust_defined_name(match):
                    name = match[0]
                    index = re.search(r'localSheetId="(\d+)"',name)
                    if index:
                        if int(index[1]) >= len(original_names):
                            # Legacy workbooks may contain a stale hidden
                            # filter name. Preserve it rather than corrupting
                            # the package or guessing its worksheet.
                            return name
                        old_name=original_names[int(index[1])]
                        if old_name not in surviving_names: return ''
                        name=name.replace(index[0],f'localSheetId="{surviving_names.index(old_name)}"')
                    elif any(("'"+n.replace("'","''")+"'!") in name or n+'!' in name for n in removed_names):
                        raise ValueError('A workbook defined name depends on an excluded worksheet')
                    return name
                wb_xml=re.sub(r'<definedName\b[^>]*>.*?</definedName>',adjust_defined_name,wb_xml,flags=re.S)
                wb_xml=re.sub(r'\b(activeTab|firstSheet)="\d+"',lambda m:m[1]+'="0"',wb_xml)

            # Formula caches in the source workbook contain historical #REF!
            # values only in populated sheets. Clean only sheets that were actively updated or newly added.
            # NEVER touch Live_Summary or other template sheets!
            for worksheet_name in list(updated_existing_sheets.keys()):
                if worksheet_name in protected_sheet_files:
                    continue
                worksheet_xml = updated_existing_sheets[worksheet_name]
                cleaned_xml = self._clear_cached_formula_errors(worksheet_xml)
                if cleaned_xml != worksheet_xml:
                    updated_existing_sheets[worksheet_name] = cleaned_xml

            for worksheet_name, worksheet_xml in list(new_sheets_to_add.items()):
                new_sheets_to_add[worksheet_name] = self._clear_cached_formula_errors(
                    worksheet_xml
                )

            # Ensure protected sheets are NEVER overwritten in updated_existing_sheets
            for protected_file in protected_sheet_files:
                updated_existing_sheets.pop(protected_file, None)

            # Clean and update Content_Types.xml (remove calcChain, add new worksheets)
            content_types_updated = re.sub(r'<Override PartName="/xl/calcChain\.xml"[^>]*/>', '', content_types_xml)
            if new_content_type_overrides:
                content_types_updated = content_types_updated.replace("</Types>", f'{"".join(new_content_type_overrides)}</Types>')

            # Update workbook.xml (add new sheets before </sheets>)
            wb_xml_updated = self._force_full_calculation(wb_xml)
            if new_sheet_entries:
                wb_xml_updated = wb_xml_updated.replace("</sheets>", f'{"".join(new_sheet_entries)}</sheets>')

            # Clean and update workbook.xml.rels (remove calcChain rel, add new sheet rels)
            wb_rels_updated = re.sub(r'<Relationship [^>]*Target="calcChain\.xml"[^>]*/>', '', wb_rels_xml)
            if new_rel_entries:
                wb_rels_updated = wb_rels_updated.replace("</Relationships>", f'{"".join(new_rel_entries)}</Relationships>')

            # Build updated sharedStrings.xml
            # Preserve rich-text runs and styles in the original string table.
            # Input cells use inline strings, so existing indices never change.
            ss_updated_xml = zin.read('xl/sharedStrings.xml').decode('utf-8') if 'xl/sharedStrings.xml' in zin.namelist() else self._build_shared_strings_xml(shared_strings)

            # Build Dublin Core metadata with revision provenance
            now_iso = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
            session_ids = [s[0].get("session_id", "unknown") for s in sessions_to_export]
            template_ver = 'original_gcem' if self.template_path.resolve() == reference_workbook().resolve() else 'custom_template'
            keywords_str = f"policy=frozen_revisions; template_version={template_ver}; session_count={len(sessions_to_export)}; sessions={','.join(session_ids)}"
            desc_str = f"Exported from database revisions at {now_iso}. Sessions: {', '.join(session_ids)}"
            core_props_xml = (
                '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
                '<cp:coreProperties xmlns:cp="http://schemas.openxmlformats.org/package/2006/metadata/core-properties" '
                'xmlns:dc="http://purl.org/dc/elements/1.1/" xmlns:dcterms="http://purl.org/dc/terms/" '
                'xmlns:dcmitype="http://purl.org/dc/dcmitype/" xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance">'
                '<dc:title>GCEM Crude Oil Brent APO Put Spread RFQ Report</dc:title>'
                '<dc:subject>PETRONAS GCEM RFQ Pricing Analysis</dc:subject>'
                '<dc:creator>Counterparty RFQ Performance Automation Platform</dc:creator>'
                f'<cp:keywords>{self._escape_xml(keywords_str)}; compatible_export_template=export_template_v1</cp:keywords>'
                f'<dc:description>{self._escape_xml(desc_str)}</dc:description>'
                '<cp:lastModifiedBy>Counterparty RFQ Performance Automation Platform</cp:lastModifiedBy>'
                f'<dcterms:modified xsi:type="dcterms:W3CDTF">{now_iso}</dcterms:modified>'
                '</cp:coreProperties>'
            )

            # Write clean ZIP package
            with zipfile.ZipFile(output_path, "w", zipfile.ZIP_DEFLATED) as zout:
                core_written = False
                for item in zin.infolist():
                    # Skip old calcChain and pruned sheets
                    if item.filename == "xl/calcChain.xml" or item.filename in pruned_sheet_files:
                        continue
                    elif item.filename == "docProps/core.xml":
                        zout.writestr(item, core_props_xml.encode("utf-8"))
                        core_written = True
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

                if not core_written:
                    zout.writestr("docProps/core.xml", core_props_xml.encode("utf-8"))

        from release_workbook import attach_release_summary
        if insight_scores is None and len(sessions_to_export) == 1:
            insight_scores = sessions_to_export[0][0].get("insight_ratings")
        return attach_release_summary(
            output_path, sessions_to_export, include_synthetic=include_synthetic,
            insight_scores=insight_scores,
            report_metrics=report_metrics,
        )

    # ------------------------------------------------------------------ #
    # Internal XML Manipulation Helpers                                   #
    # ------------------------------------------------------------------ #

    def _read_shared_strings(self, z: zipfile.ZipFile) -> List[str]:
        if "xl/sharedStrings.xml" not in z.namelist():
            return []
        ss_content = z.read("xl/sharedStrings.xml").decode("utf-8")
        root = safe_fromstring(ss_content)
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
        self, base_xml, sheet_name, session_data, approved_cps, shared_strings,
    ):
        from workbook_values import session_inputs, patch_cells, structure_blocks
        approved_cps = {cp: data for cp, data in approved_cps.items() if cp.upper().strip() in CP_ROW_OFFSETS}
        updates = session_inputs(session_data, approved_cps, structure_blocks(session_data, DEFAULT_STRUCTURE_BLOCKS),
                                 CANONICAL_15_CPS, CP_ROW_OFFSETS,
                                 date1904=getattr(self, '_date1904', False))
        return patch_cells(base_xml, updates), shared_strings

    def _populate_monthly_sheet_xml(self, base_xml, month_sheet_name, sorted_sessions, shared_strings):
        from workbook_monthly import populate_monthly
        sorted_sessions = [(s, {cp: data for cp, data in responses.items() if cp.upper().strip() in CP_ROW_OFFSETS})
                           for s, responses in sorted_sessions]
        return populate_monthly(base_xml, sorted_sessions, shared_strings, DEFAULT_STRUCTURE_BLOCKS,
                                CANONICAL_15_CPS, CP_ROW_OFFSETS, date1904=getattr(self, '_date1904', False),
                                retain_history=getattr(self, '_retain_monthly_history', True))


    def _force_full_calculation(self, workbook_xml: str) -> str:
        """Tell Excel to rebuild all retained day/month formulas on open."""
        calc_pr = (
            '<calcPr calcId="191029" calcMode="auto" fullCalcOnLoad="1" '
            'forceFullCalc="1"/>'
        )
        if re.search(r"<calcPr\b[^>]*/>", workbook_xml):
            return re.sub(r"<calcPr\b[^>]*/>", calc_pr, workbook_xml, count=1)
        return workbook_xml.replace("</workbook>", f"{calc_pr}</workbook>")

    def _repair_random_sheet_refs(self, worksheet_xml: str) -> str:
        root = safe_fromstring(worksheet_xml)
        changed = False
        for cell in root.iter():
            if not cell.tag.endswith("c"):
                continue
            ref = cell.get("r", "")
            if not re.fullmatch(r"G\d+", ref):
                continue
            formula = next((child for child in cell if child.tag.endswith("f")), None)
            if formula is None or "#REF!" not in str(formula.text or ""):
                continue
            row_number = re.sub(r"\D", "", ref)
            formula.text = f'TEXT(E{row_number},"Mmm")'
            cell.set("t", "str")
            cached = next((child for child in cell if child.tag.endswith("v")), None)
            if cached is not None:
                cached.text = ""
            changed = True
        if not changed:
            return worksheet_xml
        generated = ET.tostring(root, encoding="utf-8").decode("utf-8")
        generated = self._restore_root_namespaces(generated, worksheet_xml)
        if not generated.startswith("<?xml"):
            generated = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n' + generated
        return generated

    def _clear_cached_formula_errors(self, worksheet_xml):
        from workbook_values import invalidate_result_caches
        return invalidate_result_caches(worksheet_xml)


    def _build_live_summary_xml(self, metrics: dict) -> str:
        """Build a dependency-free Live_Summary snapshot from canonical metrics.

        NOTE (Architectural Contract - BCK-01):
        By default in production, export_monthly_package() preserves the original
        'Live Summary' / 'Live_Summary' worksheet identically from the template workbook
        (verified by test_monthly_excel_export.py: assertEqual(orig_live_summary, live_summary_xml)),
        relying on Excel's calculation engine to evaluate cross-sheet formulas upon opening.
        This method is preserved for standalone value-snapshot export modes where external
        formula recalculation is unavailable.
        """

        def column_letter(number: int) -> str:
            letters = ""
            while number:
                number, remainder = divmod(number - 1, 26)
                letters = chr(65 + remainder) + letters
            return letters

        def cell_xml(ref: str, value: Any) -> str:
            if value is None:
                value = "—"
            if isinstance(value, bool):
                return f'<c r="{ref}" t="b"><v>{1 if value else 0}</v></c>'
            if isinstance(value, (int, float)):
                return f'<c r="{ref}"><v>{format(value, ".15g")}</v></c>'
            escaped = self._escape_xml(str(value))
            preserve = ' xml:space="preserve"' if str(value).strip() != str(value) else ""
            return f'<c r="{ref}" t="inlineStr"><is><t{preserve}>{escaped}</t></is></c>'

        rows: Dict[int, List[Any]] = {}

        def add_row(row_number: int, values: List[Any]) -> None:
            rows[row_number] = values

        month = metrics.get("month", "")
        rankings = list(metrics.get("rankings", []))
        selected_ids = list(metrics.get("selected_session_ids", []))
        weights = metrics.get("effective_weights", {})
        status = metrics.get("ranking_status", "")
        if status == "official":
            status_label = "Official — FO Insight complete and included"
        elif status == "provisional_incomplete_fo_insight":
            completion = metrics.get("insight_completion", {})
            status_label = (
                "Provisional — FO Insight incomplete "
                f"({completion.get('rated_active_cps', 0)}/{completion.get('active_cps', 0)}); "
                "pillar excluded"
            )
        else:
            status_label = "Provisional — FO Insight unavailable; measurable weights normalised"
        weight_text = ", ".join(
            f"{key}: {float(value) * 100:.2f}%" for key, value in weights.items()
        )

        add_row(1, ["Live Cross-Counterparty Comparison & Ranking"])
        add_row(
            2,
            [
                f"Month: {month} | Pricing Days: {metrics.get('session_count', 0)} | "
                f"Calculation version: {metrics.get('calculation_version', '')}"
            ],
        )
        add_row(3, [f"Ranking status: {status_label} | Effective weights: {weight_text}"])
        add_row(4, [f"Selected RFQ dates: {', '.join(selected_ids) or 'None'}"])

        add_row(5, ["Performance Metric"] + [row.get("cp_name", "") for row in rankings])

        def signed(value: Any, places: int = 4) -> str:
            if value is None:
                return "—"
            numeric = float(value)
            return f"{numeric:+.{places}f}"

        def fixed(value: Any, places: int = 1, suffix: str = "") -> str:
            if value is None:
                return "—"
            return f"{float(value):.{places}f}{suffix}"

        horizontal_metrics = [
            ("Avg Premium Delta vs BBG ($/bbl)", lambda row: signed(row.get("avg_delta_bbg"))),
            ("Avg Premium Delta vs Best ($/bbl)", lambda row: signed(row.get("avg_delta_best"))),
            ("Avg Responsiveness", lambda row: fixed(row.get("avg_speed_minutes"), 1, " min")),
            ("Winning Structures", lambda row: row.get("best_quote_count", 0)),
            ("Win Rate", lambda row: fixed(row.get("win_rate_pct"), 1, "%")),
            ("Quote Coverage", lambda row: fixed(row.get("coverage_pct"), 1, "%")),
            ("RFQ Dates Participated", lambda row: row.get("sessions_participated", 0)),
            ("FO Insight", lambda row: fixed(row.get("insight_score"), 1)),
            (
                "Weighted Rank Score",
                lambda row: row.get("weighted_score")
                if isinstance(row.get("weighted_score"), (int, float))
                else "—",
            ),
            ("Overall Rank", lambda row: f"#{row['rank']}" if isinstance(row.get("rank"), int) else "—"),
        ]
        for row_number, (label, getter) in enumerate(horizontal_metrics, start=6):
            add_row(row_number, [label] + [getter(ranking) for ranking in rankings])

        add_row(18, ["Detailed Monthly Leaderboard"])
        add_row(
            19,
            [
                "Final Rank",
                "Counterparty",
                "Classification",
                "Avg Delta vs BBG",
                "BBG Rank",
                "Avg Delta vs Best",
                "Best Rank",
                "Avg Response (min)",
                "Response Rank",
                "FO Insight",
                "Insight Rank",
                "Weighted Score",
                "Wins",
                "Win Rate",
                "Coverage",
                "Tier",
            ],
        )
        for row_number, ranking in enumerate(rankings, start=20):
            add_row(
                row_number,
                [
                    ranking.get("rank", "—"),
                    ranking.get("cp_name", ""),
                    ranking.get("isda_category", ""),
                    ranking.get("avg_delta_bbg"),
                    ranking.get("rank_bbg", "—"),
                    ranking.get("avg_delta_best"),
                    ranking.get("rank_best", "—"),
                    ranking.get("avg_speed_minutes"),
                    ranking.get("rank_resp", "—"),
                    ranking.get("insight_score"),
                    ranking.get("rank_insight", "—"),
                    ranking.get("weighted_score", "—"),
                    ranking.get("best_quote_count", 0),
                    ranking.get("win_rate_pct", 0),
                    ranking.get("coverage_pct", 0),
                    ranking.get("performance_tier", ""),
                ],
            )

        session_header_row = 37
        add_row(session_header_row - 1, ["Included RFQ Dates"])
        add_row(session_header_row, ["RFQ ID", "Date", "Approved CPs", "Structures"])
        for row_number, session in enumerate(metrics.get("sessions", []), start=session_header_row + 1):
            add_row(
                row_number,
                [
                    session.get("session_id", ""),
                    session.get("date", ""),
                    session.get("approved_count", 0),
                    session.get("requested_structures", 0),
                ],
            )

        max_row = max(rows) if rows else 1
        max_column = max((len(values) for values in rows.values()), default=1)
        sheet_rows = []
        for row_number in sorted(rows):
            cells = "".join(
                cell_xml(f"{column_letter(column_number)}{row_number}", value)
                for column_number, value in enumerate(rows[row_number], start=1)
            )
            sheet_rows.append(f'<row r="{row_number}">{cells}</row>')

        column_definitions = [
            '<col min="1" max="1" width="34" customWidth="1"/>',
            '<col min="2" max="2" width="18" customWidth="1"/>',
            f'<col min="3" max="{max(3, max_column)}" width="14" customWidth="1"/>',
        ]
        dimension = f"A1:{column_letter(max_column)}{max_row}"
        return (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
            f'<worksheet xmlns="{MAIN_NS}">'
            f'<dimension ref="{dimension}"/>'
            '<sheetViews><sheetView workbookViewId="0">'
            '<pane xSplit="1" ySplit="5" topLeftCell="B6" activePane="bottomRight" state="frozen"/>'
            '</sheetView></sheetViews>'
            '<sheetFormatPr defaultRowHeight="15"/>'
            f'<cols>{"".join(column_definitions)}</cols>'
            f'<sheetData>{"".join(sheet_rows)}</sheetData>'
            f'<autoFilter ref="A19:{column_letter(max_column)}{19 + len(rankings)}"/>'
            '<mergeCells count="4"><mergeCell ref="A1:P1"/><mergeCell ref="A2:P2"/>'
            '<mergeCell ref="A3:P3"/><mergeCell ref="A4:P4"/></mergeCells>'
            '</worksheet>'
        )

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
    *,
    insight_scores: Optional[Dict[str, Any]] = None,
) -> Path:
    """
    Convenience wrapper to export the active session to the master Excel workbook.
    """
    writer = RFQExcelWriter()
    return writer.export_session(
        session_data, approved_cps, output_path, insight_scores=insight_scores,
    )


def export_monthly_to_excel(
    month_str: str,
    sessions_dict: Dict[str, dict],
    output_path: Optional[Path] = None,
    *,
    include_synthetic: bool = True,
    insight_scores: Optional[Dict[str, Any]] = None,
) -> Path:
    """
    Convenience wrapper to export all sessions in a month to a consolidated master Excel workbook.
    """
    writer = RFQExcelWriter()
    return writer.export_monthly_master(
        month_str,
        sessions_dict,
        output_path,
        include_synthetic=include_synthetic,
        insight_scores=insight_scores,
    )


# ---------------------------------------------------------------------------
# CLI Test
# ---------------------------------------------------------------------------
if __name__ == "__main__":
    print("Testing Excel Writer Engine...")
    test_session = {
        "date": "2026-08-18",
        "exercise_sequence": 1,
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
