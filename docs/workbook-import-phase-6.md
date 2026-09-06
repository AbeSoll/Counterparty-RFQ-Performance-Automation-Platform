# Phase 6 — Classification and Additional Supported Layouts

Completed: 6 September 2026. This delivery introduces a modular, versioned layout adapter architecture, realistic date normalization and disambiguation, reference and summary worksheet recognition without quote double-counting, disjoint multi-RFQ single-worksheet extraction, and unsupported layout classification with missing evidence disclosure.

## Overview of Changes

### 1. Modular Layout Adapter Architecture (`workbook_import/classification.py`)
Worksheet classification and candidate extraction are decoupled into versioned layout adapters inheriting from `BaseLayoutAdapter`:
- **`adapter_id` and `adapter_version`**: Every supported layout adapter exposes a stable identifier and semantic version (`1.0.0`) that is tracked across staging, preview, and candidate metadata.
- **`can_handle(reader) -> Tuple[bool, List[str]]`**: Evaluates whether a sheet matches the layout's structural requirements and produces classification evidence strings.
- **`extract_candidates(reader, preview_corrections, ...) -> List[ExtractionCandidate]`**: Extracts candidates tailored to the layout structure, creating isolated `SheetReader` instances per RFQ block to ensure clean field bindings and provenance tracking.
- **`classify_and_extract_sheet(sheet, workbook, preview_corrections)`**: Orchestrator that tests sheets against reference criteria and registered adapters, returning a `SheetClassification` and extraction candidates.

### 2. Supported Layout Matrix

| Adapter ID | Version | Layout Name | Detection Criteria | Extraction Scope | Restrictions |
|---|---|---|---|---|---|
| `gcem_standard_v1` | `1.0.0` | Standard GCEM RFQ Sheet | Standard GCEM header at row 16 (`C16: "Sent:"`, `E16: "Prem"`), single RFQ structure block | Single RFQ candidate (`candidate_id: sheetX`) | Requires standard row 16 layout. |
| `gcem_flexible_v1` | `1.0.0` | Flexible Shifted GCEM Sheet | Shifted GCEM header found within rows 1–50 (`Sent:` and `Prem` in same row), single RFQ structure block | Single RFQ candidate with dynamic `header_row` offset | Single RFQ block per worksheet. |
| `gcem_multi_rfq_v1` | `1.0.0` | Multi-RFQ Disjoint GCEM Sheet | 2 or more disjoint GCEM header and structure blocks on a single worksheet | Multiple independent candidates (`sheetX:rfq1`, `sheetX:rfq2`, etc.) | Overlapping or unparseable structure blocks block sheet with `RFQ_BOUNDARY_UNKNOWN`. |
| `reference` | `1.0.0` | Reference / Summary Sheet | Sheet name matches Monthly (`Aug-26`, `August 2026`), Quarterly (`Q1-2026`), YTD/Annual (`FY2026`), or keywords (`Summary`, `Checklist`, `Template`) | 0 RFQ candidates (informational only) | Emits `SUMMARY_SHEET` finding with classification evidence; zero double-counting. |
| `unknown` | `1.0.0` | Unsupported Worksheet | Does not match reference criteria or any registered adapter | 0 RFQ candidates; sheet marked `unknown` | Requires explicit operator exclusion before staging commit; discloses missing evidence. |

### 3. Date Normalization & Disambiguation Engine (`workbook_import/extractor.py`)
The `SheetReader.date_value()` parser was enhanced to comply with the Phase 1 date policy:
- **Realistic Separators**: Handles hyphen (`-`), underscore (`_`), period (`.`), slash (`/`), and whitespace separators across date strings.
- **Text Month Recognition**: Recognizes 3-letter English month abbreviations (`Jan`–`Dec`) and full month names (`January`–`December`).
- **Two-Digit Year Mapping**: Interprets 2-digit years `00`–`99` as `2000`–`2099` and emits a `TWO_DIGIT_YEAR` review finding (`severity: review`, `requires_acknowledgement: true`) so operators explicitly acknowledge the inferred century.
- **Ambiguous Date Detection**: For numeric formats where day $\le 12$ and month $\le 12$ (e.g. `04/05/2026`), emits an `AMBIGUOUS_DATE` finding (`severity: blocked`, `requires_acknowledgement: false`) that blocks preview confirmation until the operator provides a literal correction via `@rfq_date`.
- **Date Conflict Detection**: Compares dates parsed from worksheet names against date cells in the sheet body; discrepancies emit a `DATE_CONFLICT` finding (`severity: review`, `requires_acknowledgement: true`).

### 4. Reference & Summary Worksheet Classifier
Worksheets representing monthly aggregates, quarterly recaps, year-to-date tracking, or operational templates are detected and classified as `reference`:
- Classified sheets produce `0` extraction candidates, preventing analytical double-counting in quote tables and ranking engines.
- Surrounding classification evidence explains why the sheet was recognized as reference (e.g., `Recognized quarterly summary sheet name 'Q1-2026'`).
- Retains independent quarter preset logic in analytics without interference.

### 5. Multi-RFQ Extraction Engine
When a single worksheet contains multiple RFQs:
- Scans the sheet for all GCEM header occurrences (`Sent:` and `Prem`).
- Validates structure boundaries: if headers are separated by disjoint structure blocks, parses each block into an independent candidate (`candidate_id: sheetX:rfq1`, `candidate_id: sheetX:rfq2`) with explicit sequence labels (`RFQ 1`, `RFQ 2`).
- If headers overlap or have ambiguous structure row ranges, blocks extraction with `RFQ_BOUNDARY_UNKNOWN` (`severity: blocked`), preventing partial or mangled data ingestion.

### 6. User Interface Integration (`web/import.js`)
- **Layout Adapter Visibility**: The worksheet classification table displays a dedicated `Layout Adapter` column showing the adapter ID and version (e.g. `gcem_standard_v1 (v1.0.0)`).
- **Multi-RFQ Candidate Labels**: The candidate collapsible summary displays the sheet name, candidate sequence label (e.g. `Sheet · RFQ 2 · 2026-08-20 · Needs review`), and layout adapter metadata.
- **Worksheet Correction Deduplication**: The correction worksheet select dropdown deduplicates sheet names for multi-candidate worksheets.

---

## Verification Evidence

### Automated Test Suite (`tests/test_phase6_classification.py`)
10 acceptance tests covering all Phase 6 specifications passed:
1. `test_realistic_date_separators`: Confirms `-`, `_`, `.`, `/`, and spaces are normalized to ISO `YYYY-MM-DD`.
2. `test_numeric_ambiguous_date_requires_confirmation`: Confirms `04/05/2026` produces `AMBIGUOUS_DATE` blocking finding.
3. `test_two_digit_year_mapping`: Confirms `20-Aug-26` maps to `2026-08-20` and produces `TWO_DIGIT_YEAR` review finding.
4. `test_date_conflict_between_sheet_and_cell`: Confirms mismatched dates emit `DATE_CONFLICT` review finding.
5. `test_monthly_and_quarterly_summary_sheets_classified_as_reference`: Confirms `Aug-26` and `Q1-2026` extract 0 candidates and are marked `reference`.
6. `test_ytd_and_checklist_sheets_classified_as_reference`: Confirms `Live_Summary` and `Template` extract 0 candidates with `SUMMARY_SHEET` finding.
7. `test_multi_rfq_single_worksheet_extraction`: Confirms two disjoint RFQ blocks on one sheet extract two distinct candidates (`sheet:rfq1`, `sheet:rfq2`).
8. `test_overlapping_multi_rfq_rejected_with_rfq_boundary_unknown`: Confirms overlapping header rows block extraction with `RFQ_BOUNDARY_UNKNOWN`.
9. `test_flexible_adapter_shifted_header_row`: Confirms shifted header rows (e.g. row 20) extract correctly via `gcem_flexible_v1`.
10. `test_unknown_layout_and_metadata_retention`: Confirms non-GCEM layouts are classified as `unknown` with missing evidence and metadata retained in preview.

### Full Platform Regression
All **174 platform tests** passed with zero regressions across the entire suite (`pytest -p no:capture`):
- Analytics engine & summary logic (20 tests)
- Database schema & migrations (12 tests)
- Workbook import, staging, review, commit, and rollback (49 tests)
- Multi-format & tenor presets (18 tests)
- UI and session management (75 tests)
