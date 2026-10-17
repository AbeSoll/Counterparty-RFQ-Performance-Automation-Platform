"""Workbook sheet classification and versioned layout adapters."""
from __future__ import annotations

import re
from abc import ABC, abstractmethod
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

from rfq_platform.domain.rules import CANONICAL_CPS, canonical_cp_name
from cp_parser.normalizers import normalize_tenor
from .models import ADAPTER_VERSION, CONTRACT_VERSION, finding

# Expected header columns in the GCEM indicative RFQ format
GCEM_HEADER_COLS = {
    "C": "Date",
    "E": "Tenor",
    "H": "Strike",
    "I": "Prem",
    "J": "Swap",
    "K": "Time",
    "L": "CP",
    "N": "Prem.Fin",
    "O": "Swap",
    "Q": "RFQ.T",
    "R": "RFQ.A",
}

MONTH_NAMES = {
    "jan": 1, "january": 1,
    "feb": 2, "february": 2,
    "mar": 3, "march": 3,
    "apr": 4, "april": 4,
    "may": 5,
    "jun": 6, "june": 6,
    "jul": 7, "july": 7,
    "aug": 8, "august": 8,
    "sep": 9, "september": 9,
    "oct": 10, "october": 10,
    "nov": 11, "november": 11,
    "dec": 12, "december": 12,
}


def find_gcem_header_rows(grid: dict[str, dict]) -> list[int]:
    """Scan rows 10 to 60 for rows where all GCEM headers match."""
    matching_rows = []
    # Find candidate rows by checking 'L' column for 'CP' or 'E' for 'Tenor'
    candidate_rows = set()
    for ref, cell in grid.items():
        val = str(cell.get("value") or "").strip().lower()
        if ref.startswith("L") and val == "cp":
            candidate_rows.add(int(ref[1:]))
        elif ref.startswith("E") and val == "tenor":
            candidate_rows.add(int(ref[1:]))

    for r in sorted(candidate_rows):
        if r < 5 or r > 100:
            continue
        all_match = True
        for col, expected in GCEM_HEADER_COLS.items():
            actual = str(grid.get(f"{col}{r}", {}).get("value") or "").strip().lower()
            if actual != expected.lower():
                all_match = False
                break
        if all_match:
            matching_rows.append(r)
    return matching_rows


def is_reference_sheet(sheet_name: str) -> tuple[bool, str, str]:
    """Identify if a sheet name represents a reference or summary worksheet.
    
    Returns (is_ref, category, explanation).
    """
    name = sheet_name.strip()

    # Consolidated exports repeat the individual RFQ sheets for viewing only.
    # Never offer this duplicate presentation as another operational import.
    if name.casefold() == 'all rfqs':
        return True, 'reference', 'Consolidated RFQ export view; individual RFQ sheets are authoritative'

    # Operational templates, checklists, summary, random/order sheets
    if re.search(r"(?i)summary|checklist|template|^random$|^order$|^cover$|^notes$|^readme$|^instructions$|^settings$", name):
        return True, "reference", f"Reference/summary sheet ({name})"

    # Quarterly summaries: e.g. Q1-2026, Q1 2026, Q126, 3Q26, H1-26, H226
    if re.fullmatch(r"(?i)(?:Q[1-4]|H[1-2]|[1-4]Q)[ _.-]?(?:\d{2}|\d{4})?", name):
        return True, "quarterly", f"Quarterly summary sheet ({name})"

    # Annual / YTD: e.g. YTD, FY2026, FY26, 2026 Summary, P&R Summary
    if re.fullmatch(r"(?i)YTD|FY\d{2,4}|(?:\d{4}[ _-]Summary)|(?:P&R[ _-]Summary)|(?:Annual[ _-]Summary)", name):
        return True, "annual_ytd", f"Annual/YTD summary sheet ({name})"

    # Monthly summaries: e.g. Aug-26, August 2026, Aug 2026, 08-2026, Aug26
    # Note: Must NOT match daily sheets with a day number (e.g. 06_Sep_26, 4 Aug 2026, 2026-08-04)
    month_regex = r"(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|jun(?:e)?|jul(?:y)?|aug(?:ust)?|sep(?:tember)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)"
    
    # Text month + year without day (e.g. Aug-26, August 2026, Aug26, Aug_2026)
    if re.fullmatch(r"(?i)(?:" + month_regex + r")[ _.-]?(?:\d{4}|\d{2})", name):
        return True, "monthly", f"Monthly summary sheet ({name})"
    
    # Numeric month + year without day (e.g. 08-2026, 2026-08)
    if re.fullmatch(r"(?:0?[1-9]|1[0-2])[ _.-](?:\d{4})", name) or re.fullmatch(r"(?:\d{4})[ _.-](?:0?[1-9]|1[0-2])", name):
        return True, "monthly", f"Monthly summary sheet ({name})"

    return False, "", ""


class BaseLayoutAdapter(ABC):
    adapter_id: str
    adapter_version: str
    description: str

    @abstractmethod
    def can_adapt(self, sheet_name: str, grid: dict[str, dict]) -> tuple[bool, float, list[str]]:
        """Return (can_adapt, confidence 0.0-1.0, evidence_list)."""
        pass

    @abstractmethod
    def extract_candidates(self, reader, candidate_id_prefix: str, sheet_id: str | None = None) -> list[dict]:
        """Extract candidate RFQs from the sheet."""
        pass


class StandardGcemAdapter(BaseLayoutAdapter):
    """Standard GCEM layout with headers strictly at row 16."""
    adapter_id = "gcem_standard_v1"
    adapter_version = "1.0.0"
    description = "Standard row-16 GCEM indicative RFQ layout"

    def can_adapt(self, sheet_name: str, grid: dict[str, dict]) -> tuple[bool, float, list[str]]:
        header_rows = find_gcem_header_rows(grid)
        if len(header_rows) == 1 and header_rows[0] == 16:
            return True, 1.0, ["Known GCEM row-16 input headers match."]
        return False, 0.0, []

    def extract_candidates(self, reader, candidate_id_prefix: str, sheet_id: str | None = None) -> list[dict]:
        from .extractor import extract_known_sheet
        candidate = extract_known_sheet(reader, f"{candidate_id_prefix}:rfq1", header_row=16)
        candidate["adapter_id"] = self.adapter_id
        candidate["adapter_version"] = self.adapter_version
        if sheet_id:
            candidate["source_sheet_id"] = sheet_id
        return [candidate]


class FlexibleGcemAdapter(BaseLayoutAdapter):
    """GCEM layout with headers shifted to another single row (e.g. row 12 or 20)."""
    adapter_id = "gcem_flexible_v1"
    adapter_version = "1.0.0"
    description = "Shifted-header GCEM indicative RFQ layout"

    def can_adapt(self, sheet_name: str, grid: dict[str, dict]) -> tuple[bool, float, list[str]]:
        header_rows = find_gcem_header_rows(grid)
        if len(header_rows) == 1 and header_rows[0] != 16:
            return True, 0.95, [f"Discovered GCEM input headers shifted to row {header_rows[0]}."]
        return False, 0.0, []

    def extract_candidates(self, reader, candidate_id_prefix: str, sheet_id: str | None = None) -> list[dict]:
        from .extractor import extract_known_sheet
        header_rows = find_gcem_header_rows(reader.grid)
        header_row = header_rows[0] if header_rows else 16
        candidate = extract_known_sheet(reader, f"{candidate_id_prefix}:rfq1", header_row=header_row)
        candidate["adapter_id"] = self.adapter_id
        candidate["adapter_version"] = self.adapter_version
        if sheet_id:
            candidate["source_sheet_id"] = sheet_id
        return [candidate]


class MultiRfqGcemAdapter(BaseLayoutAdapter):
    """Multiple distinct GCEM header rows within a single worksheet."""
    adapter_id = "gcem_multi_rfq_v1"
    adapter_version = "1.0.1"
    description = "Multiple GCEM RFQ exercises in a single worksheet"

    def can_adapt(self, sheet_name: str, grid: dict[str, dict]) -> tuple[bool, float, list[str]]:
        header_rows = find_gcem_header_rows(grid)
        if len(header_rows) > 1:
            return True, 0.98, [f"Detected {len(header_rows)} distinct GCEM RFQ header blocks at rows: {', '.join(map(str, header_rows))}."]
        return False, 0.0, []

    def extract_candidates(self, reader, candidate_id_prefix: str, sheet_id: str | None = None) -> list[dict]:
        from .extractor import SheetReader, extract_known_sheet
        header_rows = find_gcem_header_rows(reader.grid)
        candidates = []

        # Determine boundaries for each header row
        for idx, h_row in enumerate(header_rows, 1):
            next_h_row = header_rows[idx] if idx < len(header_rows) else None
            cid = f"{candidate_id_prefix}:rfq{idx}"
            # Share only worksheet-level context above the first header. Each
            # exercise owns its findings, provenance and field-source mappings.
            region = {
                ref: cell for ref, cell in reader.grid.items()
                if (row := int(re.search(r"\d+$", ref).group())) < header_rows[0]
                or (row >= h_row and (next_h_row is None or row < next_h_row))
            }
            region_reader = SheetReader(reader.name, region, reader.date1904, reader.confirmed_date)
            candidate = extract_known_sheet(
                region_reader,
                cid,
                header_row=h_row,
                max_row=next_h_row - 1 if next_h_row else None,
                rfq_index=idx
            )
            candidate["adapter_id"] = self.adapter_id
            candidate["adapter_version"] = self.adapter_version
            if sheet_id:
                candidate["source_sheet_id"] = sheet_id
            candidates.append(candidate)

        return candidates


# Registry of registered layout adapters in priority order
ADAPTER_REGISTRY: list[BaseLayoutAdapter] = [
    StandardGcemAdapter(),
    FlexibleGcemAdapter(),
    MultiRfqGcemAdapter(),
]


def classify_and_extract_sheet(
    reader,
    sheet_index: int,
    sheet_obj: dict,
) -> tuple[dict, list[dict]]:
    """Classify a worksheet and invoke the appropriate adapter to extract candidates.
    
    Returns (sheet_info_dict, list_of_candidates).
    """
    sheet_name = reader.name
    sheet_id = sheet_obj.get("sheetId")

    # 1. Check for reference / summary sheet
    is_ref, category, explanation = is_reference_sheet(sheet_name)
    if is_ref:
        item = {
            "sheet_name": sheet_name,
            "sheet_id": sheet_id,
            "type": "reference",
            "evidence": [explanation, "Summary sheets are retained as reference material; no RFQ observations extracted."],
            "findings": [
                finding(
                    "SUMMARY_SHEET",
                    f"Reference/summary sheet ({explanation}); no RFQ observations extracted.",
                    severity="info",
                    sheet=sheet_name,
                )
            ],
            "adapter_id": "summary_reference_classifier",
            "adapter_version": "1.0.0",
        }
        return item, []

    # 2. Check layout adapters
    for adapter in ADAPTER_REGISTRY:
        can_adapt, confidence, evidence = adapter.can_adapt(sheet_name, reader.grid)
        if can_adapt:
            candidates = adapter.extract_candidates(reader, f"sheet{sheet_index}", sheet_id)
            item = {
                "sheet_name": sheet_name,
                "sheet_id": sheet_id,
                "type": "daily_rfq",
                "evidence": evidence,
                "findings": [],
                "adapter_id": adapter.adapter_id,
                "adapter_version": adapter.adapter_version,
            }
            if len(candidates) == 1:
                item["candidate_id"] = candidates[0]["candidate_id"]
            else:
                item["candidate_ids"] = [c["candidate_id"] for c in candidates]
            return item, candidates

    # 3. Unknown / Unsupported layout
    # Build helpful diagnostic evidence of what was found vs missing
    diagnostic_evidence = []
    cp_found = sum(1 for ref, c in reader.grid.items() if ref.startswith("L") and canonical_cp_name(c.get("value")) in CANONICAL_CPS)
    if cp_found > 0:
        diagnostic_evidence.append(f"Found {cp_found} counterparty label(s) in column L, but no matching GCEM header row was detected.")
    else:
        diagnostic_evidence.append("No counterparty labels or GCEM header structure detected in this worksheet.")

    item = {
        "sheet_name": sheet_name,
        "sheet_id": sheet_id,
        "type": "unknown",
        "evidence": diagnostic_evidence,
        "findings": [
            finding(
                "UNKNOWN_LAYOUT",
                "This sheet does not match any supported RFQ layout adapter or summary pattern.",
                severity="blocked",
                sheet=sheet_name,
            )
        ],
        "adapter_id": "unsupported",
        "adapter_version": "1.0.0",
    }
    return item, []
