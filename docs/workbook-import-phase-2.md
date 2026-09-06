# Phase 2: immutable upload and staged extraction

Completed: 2026-09-06. This phase introduces staging only; it has no business-data commit endpoint.

## Operator workflow

Open **Workbook upload** from the dashboard, or `/import.html` on the local server. Upload an XLSX file or choose **Snapshot current master workbook**. Both actions preserve an immutable source copy and allow extraction for inspection. The latter is explicit and idempotent; it does not automatically register or import the master on application startup.

Extraction results show worksheet classifications, candidate RFQs, quote/benchmark values, validation findings, original cell contents and formula evidence. Stored sources can be inspected again; previews expire after 24 hours. No candidate is added to the active RFQ selector or rankings in this phase. The old Ingest button retains its existing behavior until the Phase 4 transition; use Workbook upload for the new staged workflow.

## Delivered

- `workbook_import/` separates read-only OOXML extraction, bounded HTTP decoding, immutable local storage and preview orchestration. It never constructs SessionManager during extraction.
- Additive `workbook_sources`, `import_previews`, and `workbook_import_metadata` tables use the existing DB path, with the existing audit_events format. Business schema version 6 and RFQ tables are not migrated. Staging schema version is separately tracked as 1; newer versions are rejected before DDL.
- A receiving source temporarily has no checksum; readiness requires the final checksum. Upload deduplication removes only the provisional receiving registry row and retains its audit attempt, returning the existing immutable source.
- Streamed compressed/decompressed limits, archive-member/cell/sheet limits, CRC checks, DTD rejection, safe internal paths and formula evidence checks are included. Strict/Transitional OOXML and inline/shared strings are supported.
- Actual tenors are normalized; protection band is derived from supplied Bloomberg strike pairs with recorded provenance. No CP strike is fabricated from the benchmark. Decimal precision and explicit tenor/band pairs survive extraction.
- Missing times remain null; midnight zero is valid; time-only rollover is a review proposal. Explicit labelled context conflicts block candidates. Unknown layouts and missing bands remain visible instead of being guessed.
- Original file contents, source hash, upload actor kind, failures, duplicate attempts and preview creation/expiry are auditable. Missing/changed stored evidence blocks extraction. Recovery promotes only a verified interrupted upload; unmatched temporary evidence is quarantined rather than imported or deleted.

## API and configuration

Implemented: GET/POST `/api/workbook-sources`, POST `/api/workbook-sources/register-current` (empty JSON; no client path), POST `/api/import-previews`, GET `/api/import-previews/{id}`. The browser uses a bounded multipart upload with one field named `file`.

Source files live in `data/workbook_sources/`, ignored by Git. Back this folder up together with the database. Recovery runs when the staging service is first initialized; quarantined files and failed upload evidence are retained for operator inspection. One local server process should own this store; recovery is not a multi-process coordination service.

Optional positive-integer environment settings (bytes where specified):

| Setting | Default |
|---|---:|
| RFQ_IMPORT_MAX_UPLOAD_BYTES | 26214400 |
| RFQ_IMPORT_MAX_EXPANDED_BYTES | 262144000 |
| RFQ_IMPORT_MAX_MEMBERS | 10000 |
| RFQ_IMPORT_MAX_WORKSHEETS | 200 |
| RFQ_IMPORT_MAX_CELLS | 1000000 |

POST request reads time out after 15 seconds. HTTP multipart decoding is bounded in memory; file storage and archive-member validation stream within the configured limits. Encrypted/legacy Office containers are rejected without bypassing document protections.

## Evidence and limits

109 unittest tests passed in a temporary application copy, including 18 new staging/HTTP tests. Cases cover identical-file deduplication, source integrity, actual bands/precision, no business writes, null/rollover times, formula caches, context conflicts, invalid/oversized inputs, additive schema behavior, expired previews, interrupted uploads and quarantine. JavaScript syntax and Git whitespace checks passed.

Browser verification against the temporary server covered the empty-source page, snapshot/extraction of the copied master, a synthetic XLSX uploaded through the file chooser, persisted source display and extraction results. The existing master produced three populated review candidates and two incomplete candidates requiring correction; the monthly summary was classified as reference. No RFQ activation occurred through the new workflow.

This is a known-layout adapter, not arbitrary Excel interpretation. Metadata-led classification, multiple exercises in one sheet, revision matching, corrections and final commit belong to later phases. Numeric caches are flagged, not recalculated; unresolved shared/external formulas require literal correction. D1-D5 remain visible review rules, with no silent financial data approval.
