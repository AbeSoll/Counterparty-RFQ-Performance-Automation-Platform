# Phase 7 — Export Separation and Cutover

Completed: 6 September 2026. This delivery finalizes the RFQ Workbook Upload and Import Framework by establishing clean export separation, introducing a dedicated versioned layout template, embedding revision provenance in output metadata, retiring direct legacy workbook ingestion in favor of staged preview review, and documenting complete operational procedures.

---

## Overview of Changes

### 1. Storage Architecture & Directory Separation
Storage roles are cleanly decoupled across the platform:
- **Immutable Source Storage (`data/workbook_sources/<source_id>/source.xlsx`)**: Read-only source workbooks uploaded by operators. Each source is verified with SHA-256 checksums and immutable file sizes. Deleting or archiving a source workbook never mutates or impairs database records.
- **Versioned Clean Export Template (`templates/export_template_v1.xlsx`)**: Pure layout asset containing strictly the 6 canonical prototype sheets (`FO_Checklist`, `TemplateFOComm`, `TemplateByDay`, `Live_Summary`, `Random`, `Order`). Contains zero historical daily RFQ sheets or business data.
- **Generated Output Destinations (`data/generated_reports/<batch_id>/<month>.xlsx` and `exports/`)**: Excel reports produced exclusively from frozen database revisions (`rfq_revisions.snapshot_json`).
- **Master Workbook Destination (`templates/FY2027 PCHP CP P&R Analysis.xlsx` or configured path)**: Canonical destination for live desktop master sync, preserved without destructive pruning.
- **Database (`data/rfq.db`)**: Authoritative single source of truth for business RFQ data and immutable revision history.

### 2. Sheet Isolation & Unrelated Sheet Pruning (`excel_writer.py`)
When generating reports via `export_session`, `export_monthly_master`, or `export_batch`:
- **Active Sheets Only**: Only the explicitly selected database sessions (and corresponding monthly summary) are written to the output package.
- **Unrelated Sheet Pruning**: Any dated RFQ sheets or monthly summary sheets in the template that do not belong to the exported session list are cleanly stripped from `xl/workbook.xml`, `xl/_rels/workbook.xml.rels`, `[Content_Types].xml`, and the output ZIP.
- **Master Sync Preservation**: Live desktop synchronization (`sync_to_master` and `sync_month_to_master`) operates with `prune_unrelated=False`, updating master files in-place without erasing existing historical sheets.

### 3. Dublin Core Metadata & Revision Provenance
Every generated `.xlsx` workbook embeds revision provenance into `docProps/core.xml`:
- **`dc:title`**: `GCEM Crude Oil Brent APO Put Spread RFQ Report`
- **`dc:subject`**: `PETRONAS GCEM RFQ Pricing Analysis`
- **`dc:creator`**: `Counterparty RFQ Performance Automation Platform`
- **`cp:keywords`**: `policy=frozen_revisions; template_version=export_template_v1; session_count=N; sessions=...`
- **`dc:description`**: `Exported from database revisions at YYYY-MM-DDTHH:MM:SSZ. Sessions: ...`
- **`cp:lastModifiedBy`**: `Counterparty RFQ Performance Automation Platform`
- **`dcterms:modified`**: ISO 8601 UTC timestamp.

### 4. Cutover & Direct Ingestion Retirement
- **Dashboard Routing (`web/app.js`)**:
  - The dashboard "📥 Ingest" button (`#btnIngestExcel` and `#btnIngestExcelQuick`) calls `POST /api/ingest-master-excel`.
  - The endpoint registers the master workbook snapshot as an immutable source, creates a staged preview, and returns `{status: "review_required", review_url: "/import.html?preview=..."}`.
  - The dashboard automatically redirects the operator to the preview review URL, ensuring all incoming RFQ data passes through the review, conflict check, and decision workflow.
  - Redundant duplicate function declarations in `web/app.js` were cleaned up.
- **Direct Bypass Retirement (`excel_reader.py`)**:
  - `RFQExcelReader.ingest_all_dated_sheets()` permanently raises `WorkbookValidationError("Direct workbook ingestion is retired. Upload, review and commit through the staged import workflow.")`.
  - Direct database mutation without staging is completely retired.

### 5. Configuration Reference

| Environment Variable | Default Value | Description |
|---|---|---|
| `RFQ_EXPORT_DIR` | `data/generated_reports` / `exports/` | Directory where generated Excel reports are saved. |
| `RFQ_EXPORT_TEMPLATE` | `templates/export_template_v1.xlsx` | Path to the clean versioned export layout template. |
| `RFQ_MASTER_WORKBOOK_PATH` | `templates/FY2027 PCHP CP P&R Analysis.xlsx` | Path to the canonical master Excel workbook for live sync. |
| `RFQ_BIND_HOST` | `127.0.0.1` | HTTP server host binding. |
| `RFQ_PORT` | `8080` | HTTP server port. |
| `RFQ_MAX_UPLOAD_BYTES` | `26214400` (25 MiB) | Maximum allowed workbook upload size. |

---

## Operational Procedures & Resilience

### Backup and Restore
1. **Database Backup**:
   - The primary database `data/rfq.db` can be backed up at any time. When making changes, automated migration backups are placed in `data/migration-backups/schema-X-<timestamp>.db`.
   - SQLite backup command: `sqlite3 data/rfq.db ".backup 'backup_rfq.db'"`
2. **Workbook Source Storage**:
   - The `data/workbook_sources/` directory stores raw `.xlsx` evidence keyed by `source_id`.
   - Backup `data/workbook_sources/` alongside `data/rfq.db` to maintain immutable audit evidence.
3. **Restoring**:
   - Restoring `data/rfq.db` immediately restores all RFQ sessions, active revisions, and report manifests.
   - Excel reports can be regenerated at any time from restored revisions using the approved export template.

### Interrupted Upload Recovery
- Uploaded chunks in `data/workbook_sources/_incoming/` that are interrupted or exceed size limits are automatically cleaned up.
- Uncommitted sources remain in `receiving` or `failed` state and do not pollute the active RFQ catalog.

### Failed Export Retry
- If an Excel export generation fails (e.g. disk full or file lock), the batch result updates `output_status = "failed"` with the error message.
- The operator can click "Regenerate Excel output" in `web/import.html` or call `POST /api/import-batches/{batch_id}/export`.
- Export generation is **idempotent**: it reads exclusively from the batch's frozen revision snapshots, updates `report_manifests` with fresh SHA-256 checksums, and transitions `output_status` to `"succeeded"`.

### Complete Operator Workflow
```
1. Upload / Register
   └─ Upload .xlsx via /import.html OR click "📥 Ingest" from dashboard
   └─ Source stored immutably with SHA-256 verification
2. Staged Preview
   └─ Modular layout adapters classify sheets (Standard, Flexible, Multi-RFQ, Reference)
   └─ Date normalization, two-digit year disclosure, numeric ambiguity checks
   └─ Automatic diff against existing database RFQs
3. Review & Staged Decisions
   └─ Operator chooses: Create, Revision, No Change, or Skip
   └─ Resolve conflicts / acknowledge review findings / enter correction cells
4. Atomic Commit
   └─ Idempotent single-transaction commit (BEGIN IMMEDIATE)
   └─ Creates immutable schema-7 revisions; updates active session pointers
5. Export Generation
   └─ Generates clean monthly/batch workbooks using export_template_v1.xlsx
   └─ Unrelated historical sheets pruned; revision provenance embedded in docProps
6. History & Rollback
   └─ Inspect chronological timelines and frozen snapshots via dashboard "📜 History"
   └─ Non-cascading dependency-aware rollback available via /import.html
```

### Supported Limitations
- **External Formulas & Links**: Uploaded workbooks with unverified external formula links or macros (`.xlsm`) are rejected.
- **Cached vs Recalculated Values**: Python writes values into standard OOXML cell tags; full recalculation occurs upon opening in Microsoft Excel (`fullCalcOnLoad="1"`).
- **Template Layout Integrity**: The export template requires the PETRONAS GCEM standard table layout (columns E, I, J, K, N, O, P, Q, R for input data; columns S, T, W for Excel formulas).

---

## Verification Evidence

### Automated Acceptance Tests (`tests/test_phase7_export_cutover.py`)
All 8 acceptance tests passed:
1. `test_clean_export_template_contains_only_structural_sheets`: Confirms `export_template_v1.xlsx` has strictly 6 layout sheets and 0 historical business sheets.
2. `test_export_prunes_unrelated_dated_sheets`: Confirms September exports prune August sheets from template packages.
3. `test_export_includes_revision_provenance_metadata`: Confirms `docProps/core.xml` embeds Dublin Core metadata, revision tokens, and export policy.
4. `test_source_deletion_does_not_affect_db_analytics_or_export`: Confirms deleting source files leaves database analytics and export generation 100% operational.
5. `test_export_batch_retry_idempotency`: Confirms export regeneration produces identical checksums and updates manifests.
6. `test_direct_excel_reader_ingest_remains_permanently_retired`: Confirms `ingest_all_dated_sheets` raises `WorkbookValidationError`.
7. `test_export_destinations_configuration_via_env`: Confirms `RFQ_EXPORT_DIR` and `RFQ_EXPORT_TEMPLATE` override defaults cleanly.
8. `test_ingest_master_excel_routes_to_preview_url`: Confirms former master-import endpoint redirects to staged review without direct database mutation.

### Full Platform Regression
All **182 platform tests** passed with zero failures across the entire suite (`pytest -p no:capture`).
