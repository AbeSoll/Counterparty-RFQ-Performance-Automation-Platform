"""Multi-Structure Master Excel Export for Flexible RFQ Sessions (Phase 6).

Adheres strictly to Clean Architecture, Treasury 40 Golden Rules, and the
production layout verified in 'FY2027 PCHP CP P&R Analysis 2.xlsx' (sheet '23 Sep 26').

Key Design Principles:
1. Exact Structure Blocks: Each requested structure occupies a standard 15-row block
   (rows 17-31 for Block 1, 32-46 for Block 2, etc.) matching the 15 panel counterparties.
2. Excel Formulas Preserved:
   - vs BBG: `=IF(OR(N{r}="",I${R_k}=""),"",N{r}-I${R_k})`
   - vs Best: `=IF(N{r}="","",N{r}-MIN(N${R_k}:N${R_k+14}))`
   - Responsiveness: dated arrival minus dated blast; missing or earlier arrivals stay blank.
3. Summary Scorecard (Rows 3-10):
   - Against BBG: `=IFERROR(AVERAGEIF($L$17:$L${last_row},{col}3,$S$17:$S${last_row}),"")`
   - Against Best: `=IFERROR(AVERAGEIF($L$17:$L${last_row},{col}3,$T$17:$T${last_row}),"")`
   - Responsiveness: `=IFERROR(AVERAGEIF($L$17:$L${last_row},{col}3,$W$17:$W${last_row}),"")`
   - # of quotes: `=COUNTIFS($L$17:$L${last_row},{col}3,$N$17:$N${last_row},"<>")`
   - RANK: `=IF({col}5="","",RANK({col}5,$D$5:$R$5,1))`
   - # best quote: `=COUNTIFS($L$17:$L${last_row},{col}3,$T$17:$T${last_row},0)`
4. Exact Decimal Arithmetic & Provenance: Values are formatted with exact financial precision.
5. Excel Fidelity & Prototype Cloning (BCK-11):
   - Uses `openpyxl.copy_worksheet` to clone formatting, column widths, and fonts
     from prototype sheet ('23 Sep 26'). Raw zip manipulation would corrupt complex style indices.
   - Excel automatically recalculates dynamic formulas upon file open.
"""
from __future__ import annotations

import os
import shutil
import tempfile
from collections.abc import Mapping
from copy import copy, deepcopy
from datetime import datetime, time
from decimal import Decimal
from pathlib import Path
from typing import Any, Dict, List, Optional

import openpyxl
from runtime_paths import runtime_default
from openpyxl.utils import get_column_letter
from openpyxl.cell.cell import MergedCell

from rfq_platform.domain.structures import (
    DeliveryPeriod,
    PutSpreadStructure,
    decimal_text,
    validate_request,
)
from rfq_platform.domain.rules import (
    CANONICAL_CPS,
    CP_ALIASES as DOMAIN_CP_ALIASES,
    canonical_cp_name,
)
from rfq_platform.domain.time import MYT, infer_response_datetime, request_datetime, quote_request_time
from rfq_platform.domain.counterparties import session_directory

ROOT = Path(__file__).resolve().parent.parent.parent

CANONICAL_15_CPS = list(CANONICAL_CPS)
CP_ALIASES = dict(DOMAIN_CP_ALIASES)


def find_flexible_template() -> Path:
    """Use the reviewed data-free prototype, never historical working reports."""
    from export_templates import find_clean_export_template
    return find_clean_export_template(ROOT, flexible=True)


def flexible_sheet_name(session_data: Dict[str, Any]) -> str:
    """Determine the standard Excel sheet name for a flexible RFQ session."""
    dt_str = session_data.get("date", datetime.now().strftime("%Y-%m-%d"))
    try:
        dt = datetime.strptime(dt_str, "%Y-%m-%d")
    except ValueError:
        dt = datetime.now()
    sequence = max(1, int(session_data.get("exercise_sequence") or 1))
    base = f"{dt.day} {dt.strftime('%b')} {dt.strftime('%y')}"
    return base if sequence == 1 else f"{base} RFQ{sequence}"


def _parse_time_val(t_val: Any) -> Optional[time]:
    if not t_val:
        return None
    if isinstance(t_val, time):
        return t_val
    if isinstance(t_val, datetime):
        return t_val.time()
    s = str(t_val).strip()
    if not s:
        return None
    if "T" in s:
        s = s.split("T")[-1]
    s = s.replace("Z", "")
    for fmt in ("%H:%M:%S", "%H:%M", "%I:%M:%S %p", "%I:%M %p"):
        try:
            return datetime.strptime(s.split("+")[0].strip(), fmt).time()
        except ValueError:
            pass
    return None


def _arrival_datetime(value: Any, session_date: str, blast: time) -> Optional[datetime]:
    """Keep explicit arrival dates and apply the shared policy to clock-only values."""
    if not value:
        return None
    try:
        if isinstance(value, datetime):
            stamp = value
        elif 'T' in str(value) or (' ' in str(value).strip() and str(value).strip()[4:5] == '-'):
            stamp = datetime.fromisoformat(str(value).replace('Z', '+00:00'))
        else:
            clock = _parse_time_val(value)
            if clock is None:
                return None
            stamp = infer_response_datetime(session_date, blast.isoformat(), clock.isoformat())
        if stamp.tzinfo is not None:
            stamp = stamp.astimezone(MYT)
        return stamp.replace(tzinfo=None)  # Excel datetimes cannot carry a timezone.
    except (ValueError, TypeError):
        return None


def _recorded_structure_context(approved_map, structure_id):
    """Only export clip, dealer and mandate values supported by source evidence."""
    found = {'clip': set(), 'dealer': set(), 'mandate_premium': set()}
    for response in approved_map.values():
        if not isinstance(response, dict):
            continue
        for quote in response.get('quotes', []):
            if not isinstance(quote, dict) or quote.get('structure_id') != structure_id:
                continue
            evidence = quote.get('source_evidence') or {}
            manual = evidence.get('workbook_context') or evidence.get('manual_workbook') or {}
            original = evidence.get('original_record') or {}
            raw = evidence.get('raw_context') or []
            for key, position in (('clip', 0), ('dealer', 1), ('mandate_premium', 6)):
                value = manual.get(key) if key in manual else original.get(key)
                if value in (None, '') and len(raw) > position:
                    value = raw[position]
                if value is None or str(value).strip().upper() in ('', 'NA', 'N/A', '-'):
                    continue
                try:
                    value = Decimal(str(value)) if key == 'mandate_premium' else str(value).strip()
                    if key == 'mandate_premium' and not value.is_finite():
                        continue
                except Exception:
                    continue
                found[key].add(value)
    return {key: next(iter(values)) if len(values) == 1 else None for key, values in found.items()}


def populate_flexible_sheet(
    ws: Any,
    session_data: Dict[str, Any],
    approved_cps: Any,
    counterparties: Optional[List[str]] = None,
) -> None:
    """Populate a worksheet with exact flexible structure blocks and formulas."""
    raw_periods = session_data.get("delivery_periods", [])
    raw_structures = session_data.get("requested_structures", [])
    periods, structures = validate_request(raw_periods, raw_structures)
    period_map = {p.period_id: p for p in periods}

    panel = counterparties if counterparties is not None else session_data.get("counterparties")
    active_cps = list(CANONICAL_15_CPS if panel is None else panel)
    if not active_cps and approved_cps:
        raise ValueError('No RFQs/counterparties remain in the export selection.')

    # Normalize approved CPs mapping
    if isinstance(approved_cps, list):
        approved_map = {item.get("cp_name"): item for item in approved_cps if isinstance(item, dict) and item.get("cp_name")}
    elif isinstance(approved_cps, dict):
        approved_map = approved_cps
    else:
        approved_map = {}

    benchmarks_list = session_data.get("benchmarks", [])
    benchmarks_by_sid = {b["structure_id"]: b for b in benchmarks_list if isinstance(b, dict) and "structure_id" in b}

    dt_str = session_data.get("date", datetime.now().strftime("%Y-%m-%d"))
    try:
        rfq_dt = datetime.strptime(dt_str, "%Y-%m-%d")
    except ValueError:
        rfq_dt = datetime.now()

    num_structures = len(structures)
    block_rows = max(15, len(active_cps))
    last_row = 17 + num_structures * block_rows - 1
    blast_datetime = request_datetime(dt_str, session_data.get('rfq_t'))
    blast_datetime = blast_datetime.replace(tzinfo=None) if blast_datetime else None

    # Extend the existing block layout rather than writing unformatted cells
    # beyond the template's original structure capacity. Never copy source data.
    template_last_row = ws.max_row
    style_columns = max(30, ws.max_column)
    prototype_styles = [[copy(ws.cell(17 + i, c)._style)
                         for c in range(1, style_columns + 1)] for i in range(15)]
    prototype_dimensions = [copy(ws.row_dimensions[17 + i]) for i in range(15)]
    for row in range(17, last_row + 1):
        offset = (row - 17) % block_rows
        prototype = min(offset, 14)
        if row > template_last_row or not ws.cell(row, 12).has_style:
            ws.row_dimensions[row] = copy(prototype_dimensions[prototype])
            ws.row_dimensions[row].index = row
        for col, style in enumerate(prototype_styles[prototype], 1):
            cell = ws.cell(row, col)
            if row > template_last_row or not cell.has_style:
                cell._style = copy(style)

    # Cloning copies values as well as styles. Clear the target's entire data body,
    # including unused CP slots, leg columns, comments and old summary columns.
    # Other worksheets (including Live Summary) are not touched here.
    for row in ws.iter_rows(min_row=17, max_row=max(last_row, ws.max_row)):
        for cell in row:
            if not isinstance(cell, MergedCell):
                cell.value = None
                cell.comment = None
                cell.hyperlink = None
    for row in ws.iter_rows(min_row=3, max_row=10, min_col=4):
        for cell in row:
            if not isinstance(cell, MergedCell):
                cell.value = None
                cell.comment = None
                cell.hyperlink = None

    # 1. Update Top Summary Table (Rows 3-10, Columns D to R = CPs)
    ws.cell(1, 1).value = "DONE"
    last_col_letter = get_column_letter(3 + len(active_cps))
    for idx, cp_name in enumerate(active_cps):
        col_idx = 4 + idx  # Col D = 4
        col_letter = get_column_letter(col_idx)

        ws.cell(3, col_idx).value = cp_name
        ws.cell(4, col_idx).value = f'=IFERROR(AVERAGEIF($L$17:$L${last_row},{col_letter}3,$S$17:$S${last_row}),"")'
        ws.cell(5, col_idx).value = f'=IFERROR(AVERAGEIF($L$17:$L${last_row},{col_letter}3,$T$17:$T${last_row}),"")'
        ws.cell(6, col_idx).value = f'=IFERROR(AVERAGEIF($L$17:$L${last_row},{col_letter}3,$W$17:$W${last_row}),"")'
        ws.cell(6, col_idx).number_format = '[h]:mm:ss'
        ws.cell(7, col_idx).value = f'=COUNTIFS($L$17:$L${last_row},{col_letter}3,$N$17:$N${last_row},"<>")'
        ws.cell(8, col_idx).value = f'=IF({col_letter}5="","",RANK({col_letter}5,$D$5:${last_col_letter}$5,1))'
        ws.cell(10, col_idx).value = f'=COUNTIFS($L$17:$L${last_row},{col_letter}3,$T$17:$T${last_row},0)'

    # 2. Populate Structure Blocks (15 rows per structure starting at Row 17)
    for k, s in enumerate(structures):
        r_start = 17 + k * block_rows
        p = period_map[s.period_id]
        bm = benchmarks_by_sid.get(s.structure_id)

        strike_text = s.strike_label
        tenor_text = p.label.replace("'", "-")  # e.g. Q1-27 or 1H-27

        bm_prem = float(bm["net_premium"]) if bm and bm.get("net_premium") is not None else None
        bm_swap = float(bm["swap_ref"]) if bm and bm.get("swap_ref") is not None else None
        bm_stamp = request_datetime(dt_str, bm.get('valuation_at') or bm.get('timestamp')) if bm else None
        bm_time = bm_stamp.replace(tzinfo=None) if bm_stamp else None

        # Block Header Row (r_start)
        context = _recorded_structure_context(approved_map, s.structure_id)
        clip = context['clip']
        ws.cell(r_start, 1).value = int(clip) if clip and clip.isdigit() else clip
        ws.cell(r_start, 2).value = context['dealer']
        ws.cell(r_start, 3).value = rfq_dt
        ws.cell(r_start, 5).value = tenor_text
        quantities = p.monthly_quantities_bbl
        if quantities and len(set(quantities)) == 1:
            ws.cell(r_start, 6).value = float(quantities[0])
        if context['mandate_premium'] is not None:
            ws.cell(r_start, 7).value = float(context['mandate_premium'])
        ws.cell(r_start, 8).value = strike_text
        ws.cell(r_start, 9).value = bm_prem
        ws.cell(r_start, 10).value = bm_swap
        ws.cell(r_start, 11).value = bm_time
        if bm_time and bm_time.date() != rfq_dt.date():
            ws.cell(r_start, 11).number_format = 'dd/mm/yyyy hh:mm:ss'

        # CP Rows for this structure
        for i, cp_name in enumerate(active_cps):
            r = r_start + i

            # Sub-headers
            if i > 0:
                ws.cell(r, 8).value = "OTM"

            ws.cell(r, 12).value = cp_name

            # Lookup quotes for this CP (checking canonical name & aliases)
            cp_entry = approved_map.get(cp_name)
            if not cp_entry:
                c_name = canonical_cp_name(cp_name)
                cp_entry = approved_map.get(c_name)
                if not cp_entry:
                    for alt_name, target in CP_ALIASES.items():
                        if target == cp_name and alt_name in approved_map:
                            cp_entry = approved_map[alt_name]
                            break

            q = None
            if cp_entry:
                quotes = cp_entry.get("quotes", [])
                q = next((item for item in quotes if item.get("structure_id") == s.structure_id), None)

            initial_prem_val = None
            net_prem_val = None
            swap_ref_val = None
            arrival_time_val = None

            row_request = request_datetime(dt_str, quote_request_time(q or {}, session_data))
            row_blast = row_request.replace(tzinfo=None) if row_request else blast_datetime
            from rfq_platform.application.flexible_comparison import _eligible_quote
            if q and _eligible_quote(q):
                if q.get('premium_initial') is not None:
                    initial_prem_val = float(Decimal(str(q['premium_initial'])))
                raw_net = next((q.get(key) for key in ('net_premium', 'calculated_net', 'effective_net')
                                if q.get(key) is not None), None)
                if raw_net is not None:
                    try:
                        net_prem_val = float(Decimal(str(raw_net)))
                    except Exception:
                        pass
                if q.get("swap_ref") is not None:
                    try:
                        swap_ref_val = float(Decimal(str(q["swap_ref"])))
                    except Exception:
                        pass
                raw_arrival = (q.get("quoted_at") if "quoted_at" in q
                               else cp_entry.get("first_quoted_at"))
                # Without a request time, only a dated arrival is unambiguous.
                if row_blast or (isinstance(raw_arrival, str) and
                                 len(raw_arrival) >= 11 and raw_arrival[4:5] == '-'):
                    arrival_time_val = _arrival_datetime(
                        raw_arrival,
                        row_blast.date().isoformat() if row_blast else dt_str,
                        row_blast.time() if row_blast else time.min,
                    )

            ws.cell(r, 13).value = initial_prem_val
            ws.cell(r, 14).value = net_prem_val
            ws.cell(r, 15).value = swap_ref_val
            ws.cell(r, 16).value = q.get('quote_type', 'Indic') if q else 'Indic'
            ws.cell(r, 17).value = row_blast
            ws.cell(r, 17).number_format = 'dd/mm/yyyy hh:mm:ss' if row_blast and row_blast.date() != rfq_dt.date() else 'h:mm:ss'
            ws.cell(r, 18).value = arrival_time_val
            ws.cell(r, 18).number_format = (
                'dd/mm/yyyy hh:mm:ss' if arrival_time_val and arrival_time_val.date() != rfq_dt.date()
                else 'h:mm:ss'
            )

            # Formulas
            ws.cell(r, 19).value = (None if q and q.get('benchmark_excluded') is True
                                    else f'=IF(OR(N{r}="",I${r_start}=""),"",N{r}-I${r_start})')
            ws.cell(r, 20).value = f'=IF(N{r}="","",N{r}-MIN(N${r_start}:N${r_start+block_rows-1}))'
            ws.cell(r, 23).value = f'=IF(OR(R{r}="NA",R{r}="",Q{r}=""),"",IF(R{r}<Q{r},"",R{r}-Q{r}))'
            ws.cell(r, 23).number_format = '[h]:mm:ss'

    # EX-02: Eliminate prototype data leaks by truncating residual rows
    # cloned from prototype sheets that had more structures than current session.
    if ws.max_row > last_row:
        ws.delete_rows(last_row + 1, ws.max_row - last_row)



def _clone_flexible_sheet(wb, prototype_sheet, target_sheet):
    ws_proto = wb[prototype_sheet]
    ws = wb.copy_worksheet(ws_proto)
    ws.title = target_sheet
    # copy_worksheet omits these features. Preserve the clean prototype's
    # native presentation without copying arbitrary historical objects.
    if prototype_sheet == 'FlexiblePrototype':
        ws.views = deepcopy(ws_proto.views)
        ws.conditional_formatting = deepcopy(ws_proto.conditional_formatting)
        ws.data_validations = deepcopy(ws_proto.data_validations)
    return ws


def _populate_flexible_export_sheet(wb, ws, session_data, approved_cps, counterparties):
    populate_flexible_sheet(ws, session_data, approved_cps, counterparties=counterparties)
    if 'RFQ_ORIGINAL_LAYOUT_V2' in wb.defined_names:
        for row in ws.iter_rows(min_row=17):
            for column in (11, 17, 18):
                cell = row[column - 1]
                if 'dd/' not in cell.number_format:
                    cell.number_format = 'hh:mm:ss'
            row[22].number_format = '[hh]:mm:ss'
        for row in ws.iter_rows(min_row=6, max_row=6, min_col=4, max_col=18):
            for cell in row:
                cell.number_format = '[hh]:mm:ss'


def export_flexible_session_to_excel(
    session_data: Dict[str, Any],
    approved_cps: Any,
    output_path: Optional[Path] = None,
    template_path: Optional[Path] = None,
    counterparties: Optional[List[str]] = None,
    *,
    insight_scores: Optional[Dict[str, Any]] = None,
) -> Path:
    """Atomically export a flexible session and its backend summary snapshot.

    Explicit scores override session_data['insight_ratings'], including an
    explicitly empty mapping. Revision payload callers must pass sibling ratings.
    """
    src_template = Path(template_path or find_flexible_template()).resolve()
    target_sheet = flexible_sheet_name(session_data)
    timestamp_str = datetime.now().strftime("%Y%m%d_%H%M%S")

    if output_path is None:
        export_dir = Path(os.environ['RFQ_EXPORT_DIR']) if os.environ.get('RFQ_EXPORT_DIR') else runtime_default('exports', ROOT / "exports")
        export_dir.mkdir(parents=True, exist_ok=True)
        safe_sheet_name = target_sheet.replace(" ", "_").replace("-", "_")
        output_path = export_dir / f"FY2027_PCHP_CP_PR_{safe_sheet_name}_{timestamp_str}.xlsx"
    else:
        output_path = Path(output_path).resolve()
        output_path.parent.mkdir(parents=True, exist_ok=True)

    if output_path.resolve() == src_template:
        raise ValueError('The export destination must not overwrite its source template.')

    wb = openpyxl.load_workbook(src_template)

    # Locate or create the worksheet
    if target_sheet in wb.sheetnames:
        ws = wb[target_sheet]
    else:
        # Clone from prototype sheet (prefer '23 Sep 26' if available)
        prototype_sheet = next((name for name in ('FlexiblePrototype', '23 Sep 26', 'TemplateByDay', 'TemplateByDaily')
                                if name in wb.sheetnames), wb.sheetnames[-1])
        ws = _clone_flexible_sheet(wb, prototype_sheet, target_sheet)

    # Populate data & formulas
    _populate_flexible_export_sheet(wb, ws, session_data, approved_cps, counterparties)

    # Move active sheet to target
    wb.active = wb.sheetnames.index(target_sheet)

    from release_workbook import attach_release_summary
    with tempfile.TemporaryDirectory(prefix='rfq-flex-export-', dir=output_path.parent) as scratch:
        staged = Path(scratch) / 'report.xlsx'
        try:
            wb.save(staged)
        finally:
            wb.close()
        attach_release_summary(
            staged, [(session_data, approved_cps)],
            insight_scores=(insight_scores if insight_scores is not None
                            else session_data.get('insight_ratings')),
        )
        os.replace(staged, output_path)
    return output_path


def export_flexible_cumulative_to_excel(
    payloads: Dict[str, dict],
    *,
    report_metrics: dict,
    output_path: Optional[Path] = None,
) -> Path:
    """Export a projected backend report with one clean daily sheet per RFQ.

    Payloads and metrics are copied. Frozen projected panels, including empty
    panels, take precedence over legacy counterparties; no metrics are rebuilt.
    """
    from release_workbook import _validated_report_metrics, attach_release_summary

    if not isinstance(payloads, dict) or not payloads:
        raise ValueError('No RFQs/counterparties remain in the export selection.')
    payloads = deepcopy(payloads)
    sessions = []
    for sid, payload in payloads.items():
        if not isinstance(payload, Mapping) or not isinstance(payload.get('session'), dict):
            raise ValueError('Flexible export payloads require a session dictionary.')
        session = payload['session']
        if not isinstance(sid, str) or not sid.strip() or session.get('session_id') != sid:
            raise ValueError('Flexible export payload keys must match their session identifiers.')
        if 'insight_ratings' in payload:
            session['insight_ratings'] = payload['insight_ratings']
        sessions.append((session, payload.get('approved_cps', {})))
    metrics, _ = _validated_report_metrics(sessions, report_metrics)
    if metrics.get('structure_schema_version', 1) != 2:
        raise ValueError('Flexible cumulative export requires Flexible RFQs only.')
    if not metrics.get('rankings'):
        raise ValueError('No RFQs/counterparties remain in the export selection.')

    plans, exercises, names = [], set(), set()
    for session, approved in sessions:
        sequence = session.get('exercise_sequence', 1)
        sequence = 1 if sequence is None else sequence
        if isinstance(sequence, bool) or not isinstance(sequence, int) or sequence < 1:
            raise ValueError('Flexible export exercise sequences must be positive integers.')
        exercise = (session['date'], sequence)
        if exercise in exercises:
            raise ValueError('Flexible export cannot contain duplicate (date, exercise_sequence) RFQs.')
        exercises.add(exercise)
        snapshot = session.get('counterparty_snapshot')
        if snapshot is not None and not isinstance(snapshot, Mapping):
            raise ValueError('Flexible export counterparty snapshots must be mappings.')
        panel = (list(session_directory(session)) if snapshot is not None
                 else session.get('counterparties'))
        if panel is None:
            panel = list(session_directory(session))
        if not isinstance(panel, (list, tuple)):
            raise ValueError('No RFQs/counterparties remain in the export selection.')
        if (any(not isinstance(cp, str) or not cp.strip() for cp in panel)
                or len({canonical_cp_name(cp) for cp in panel}) != len(panel)):
            raise ValueError('Flexible export counterparty panels require unique nonempty names.')
        validate_request(session.get('delivery_periods', []), session.get('requested_structures', []))
        target_sheet = flexible_sheet_name(session)
        if len(target_sheet) > 31 or target_sheet.casefold() in names:
            raise ValueError('Flexible export RFQs require unique valid worksheet names.')
        names.add(target_sheet.casefold())
        plans.append((session, approved, list(panel), target_sheet, sequence))
    plans.sort(key=lambda plan: (plan[0]['date'], plan[4], plan[0]['session_id']))

    src_template = Path(find_flexible_template()).resolve()
    if output_path is None:
        export_dir = (Path(os.environ['RFQ_EXPORT_DIR']) if os.environ.get('RFQ_EXPORT_DIR')
                      else runtime_default('exports', ROOT / 'exports'))
        output_path = export_dir / f"FY2027_PCHP_CP_PR_Flexible_Cumulative_{datetime.now():%Y%m%d_%H%M%S}.xlsx"
    else:
        output_path = Path(output_path).resolve()
    if output_path.resolve() == src_template:
        raise ValueError('The export destination must not overwrite its source template.')
    output_path.parent.mkdir(parents=True, exist_ok=True)

    wb = openpyxl.load_workbook(src_template)
    try:
        if 'FlexiblePrototype' not in wb.sheetnames:
            raise ValueError('Flexible cumulative export requires the clean FlexiblePrototype.')
        helpers = {'FO_Checklist', 'TemplateFOComm', 'TemplateByDay', 'Live_Summary',
                   'Random', 'Order', 'RFQ_Report_Data', 'FlexiblePrototype'}
        for sheet in list(wb):
            if sheet.title not in helpers:
                wb.remove(sheet)
        for session, approved, panel, target_sheet, _ in plans:
            ws = _clone_flexible_sheet(wb, 'FlexiblePrototype', target_sheet)
            _populate_flexible_export_sheet(wb, ws, session, approved, panel)
        wb.active = wb.sheetnames.index(plans[0][3])
        with tempfile.TemporaryDirectory(prefix='rfq-flex-export-', dir=output_path.parent) as scratch:
            staged = Path(scratch) / 'report.xlsx'
            wb.save(staged)
            attach_release_summary(staged, sessions, report_metrics=metrics)
            os.replace(staged, output_path)
    finally:
        wb.close()
    return output_path
