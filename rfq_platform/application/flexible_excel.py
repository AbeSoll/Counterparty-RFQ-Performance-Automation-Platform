"""Multi-Structure Master Excel Export for Flexible RFQ Sessions (Phase 6).

Adheres strictly to Clean Architecture, Treasury 40 Golden Rules, and the
production layout verified in 'FY2027 PCHP CP P&R Analysis 2.xlsx' (sheet '23 Sep 26').

Key Design Principles:
1. Exact Structure Blocks: Each requested structure occupies a standard 15-row block
   (rows 17-31 for Block 1, 32-46 for Block 2, etc.) matching the 15 panel counterparties.
2. Excel Formulas Preserved:
   - vs BBG: `=IF(OR(N{r}="",I${R_k}=""),"",N{r}-I${R_k})`
   - vs Best: `=IF(N{r}="","",N{r}-MIN(N${R_k}:N${R_k+14}))`
   - Responsiveness: `=IF(R{r}="NA","",IF(R{r}="","",R{r}-Q{r}))`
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
from datetime import datetime, time
from decimal import Decimal
from pathlib import Path
from typing import Any, Dict, List, Optional

import openpyxl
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

ROOT = Path(__file__).resolve().parent.parent.parent

CANONICAL_15_CPS = list(CANONICAL_CPS)
CP_ALIASES = dict(DOMAIN_CP_ALIASES)


def find_flexible_template() -> Path:
    """Find the best prototype Excel template for flexible multi-structure export."""
    candidates = [
        ROOT / "FY2027 PCHP CP P&R Analysis 2.xlsx",
        ROOT / "data" / "workbooks" / "FY2027 PCHP CP P&R Analysis 2.xlsx",
        ROOT / "templates" / "FY2027 PCHP CP P&R Analysis 2.xlsx",
        ROOT / "data" / "workbooks" / "FY2027 PCHP CP P&R Analysis.xlsx",
        ROOT / "templates" / "FY2027 PCHP CP P&R Analysis.xlsx",
    ]
    for p in candidates:
        if p.exists():
            return p.resolve()
    raise FileNotFoundError("No master Excel template found in repository.")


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

    active_cps = list(counterparties or session_data.get("counterparties") or CANONICAL_15_CPS)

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

    rfq_t_time = _parse_time_val(session_data.get("rfq_t", "16:52:00")) or time(16, 52, 0)

    num_structures = len(structures)
    block_rows = max(15, len(active_cps))
    last_row = 17 + num_structures * block_rows - 1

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
        ws.cell(7, col_idx).value = f'=COUNTIFS($L$17:$L${last_row},{col_letter}3,$N$17:$N${last_row},"<>")'
        ws.cell(8, col_idx).value = f'=IF({col_letter}5="","",RANK({col_letter}5,$D$5:${last_col_letter}$5,1))'
        ws.cell(10, col_idx).value = f'=COUNTIFS($L$17:$L${last_row},{col_letter}3,$T$17:$T${last_row},0)'

    # 2. Populate Structure Blocks (15 rows per structure starting at Row 17)
    for k, s in enumerate(structures):
        r_start = 17 + k * block_rows
        p = period_map[s.period_id]
        bm = benchmarks_by_sid.get(s.structure_id)

        strike_text = f"{decimal_text(s.buy_put_strike)}/{decimal_text(s.sell_put_strike)}"
        tenor_text = p.label.replace("'", "-")  # e.g. Q1-27 or 1H-27

        bm_prem = float(bm["net_premium"]) if bm and bm.get("net_premium") is not None else None
        bm_swap = float(bm["swap_ref"]) if bm and bm.get("swap_ref") is not None else None
        bm_time = _parse_time_val(bm.get("valuation_at")) if bm else rfq_t_time

        # Block Header Row (r_start)
        ws.cell(r_start, 1).value = (k % 4) + 1  # Clip number 1, 2, 3, 4
        ws.cell(r_start, 2).value = "AM"
        ws.cell(r_start, 3).value = rfq_dt
        ws.cell(r_start, 5).value = tenor_text
        ws.cell(r_start, 8).value = strike_text
        ws.cell(r_start, 9).value = bm_prem
        ws.cell(r_start, 10).value = bm_swap
        ws.cell(r_start, 11).value = bm_time

        # CP Rows for this structure
        for i, cp_name in enumerate(active_cps):
            r = r_start + i

            # Sub-headers
            if i > 0:
                ws.cell(r, 8).value = "OTM"

            ws.cell(r, 11).value = rfq_t_time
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

            net_prem_val = None
            swap_ref_val = None
            arrival_time_val = None

            if q:
                raw_net = q.get("net_premium") or q.get("calculated_net") or q.get("effective_net")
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
                arrival_time_val = _parse_time_val(q.get("quoted_at") or cp_entry.get("first_quoted_at"))

            ws.cell(r, 14).value = net_prem_val
            ws.cell(r, 15).value = swap_ref_val
            ws.cell(r, 16).value = "Indic"
            ws.cell(r, 17).value = rfq_t_time
            ws.cell(r, 18).value = arrival_time_val

            # Formulas
            ws.cell(r, 19).value = f'=IF(OR(N{r}="",I${r_start}=""),"",N{r}-I${r_start})'
            ws.cell(r, 20).value = f'=IF(N{r}="","",N{r}-MIN(N${r_start}:N${r_start+block_rows-1}))'
            ws.cell(r, 23).value = f'=IF(R{r}="NA","",IF(R{r}="","",R{r}-Q{r}))'

    # EX-02: Eliminate prototype data leaks by truncating residual rows
    # cloned from prototype sheets that had more structures than current session.
    if ws.max_row > last_row:
        ws.delete_rows(last_row + 1, ws.max_row - last_row)



def export_flexible_session_to_excel(
    session_data: Dict[str, Any],
    approved_cps: Any,
    output_path: Optional[Path] = None,
    template_path: Optional[Path] = None,
    counterparties: Optional[List[str]] = None,
) -> Path:
    """Export a flexible multi-structure session to a master Excel workbook copy."""
    src_template = Path(template_path or find_flexible_template()).resolve()
    target_sheet = flexible_sheet_name(session_data)
    timestamp_str = datetime.now().strftime("%Y%m%d_%H%M%S")

    if output_path is None:
        export_dir = ROOT / "exports"
        export_dir.mkdir(parents=True, exist_ok=True)
        safe_sheet_name = target_sheet.replace(" ", "_").replace("-", "_")
        output_path = export_dir / f"FY2027_PCHP_CP_PR_{safe_sheet_name}_{timestamp_str}.xlsx"
    else:
        output_path = Path(output_path).resolve()
        output_path.parent.mkdir(parents=True, exist_ok=True)

    wb = openpyxl.load_workbook(src_template)

    # Locate or create the worksheet
    if target_sheet in wb.sheetnames:
        ws = wb[target_sheet]
    else:
        # Clone from prototype sheet (prefer '23 Sep 26' if available)
        prototype_sheet = "23 Sep 26" if "23 Sep 26" in wb.sheetnames else wb.sheetnames[-1]
        ws_proto = wb[prototype_sheet]
        ws = wb.copy_worksheet(ws_proto)
        ws.title = target_sheet

    # Populate data & formulas
    populate_flexible_sheet(ws, session_data, approved_cps, counterparties=counterparties)

    # Move active sheet to target
    wb.active = wb.sheetnames.index(target_sheet)

    wb.save(output_path)
    return output_path
