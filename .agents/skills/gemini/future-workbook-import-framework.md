TASK: Build RFQ Workbook Upload + Import Framework. Replace single hardcoded workbook ingestion.

CORE RULE: DB = source of truth. Excel = import/export artifact only. Not the record.

CURRENT PROBLEM: 1 workbook, 1 location, 1 import source, hardcoded path, name-based sheet detection only, no upload, no preview, no dupe check, no history, no rollback.

BUILD IN PHASES. Stop after each phase, wait for go-ahead.

PHASE 1 - Workbook Registry
Table: id, filename, uploader, timestamp, status(pending/validated/imported/archived/deleted), version_link(parent_workbook_id, nullable)
Migrate current workbook in as registry entry #1.

PHASE 2 - Upload + Validation
Endpoint: accept .xlsx, store immutable file (never edit in place), create registry row status=pending.
Validate: file readable, required tenor-band fields present (R1), fail early w/ clear reason. Fail = stop, no preview.

PHASE 3 - Worksheet Classification Engine
Priority order:
1. Metadata tag (e.g. hidden _RFQ_META marker/defined name) - highest trust
2. Content detection - scan cols/headers for counterparty, benchmark, tenor, premium -> infer type (daily RFQ sheet / monthly summary / etc)
3. Sheet name pattern - supporting evidence only, not primary
Daily name formats to parse: 24-8-26, 24_8_26, 24_Aug_26, "24 Aug 26", 24_08_2026, 24-Aug-2026 (and other realistic variants - normalize separators - and 4-digit years too)
Monthly/summary names: Aug-26, "August 2026", "Monthly Summary", "Live Summary", YTD, "Q3 2026"
Output: type + confidence score per sheet. Low confidence -> flag in preview, don't auto-import.

PHASE 4 - Preview Screen
Show classified sheets + extracted sessions BEFORE any DB write. User confirms/corrects low-confidence sheets here. No import yet.

PHASE 5 - Duplicate Detection
Business key = date + RFQ# (RFQ1/RFQ2/RFQ3) + counterparty/tenor. Compare incoming vs DB.
Show existing vs incoming side by side.
OPTIONS: Skip / Create Revision ONLY.
NO Merge. NO Overwrite. (data integrity risk on CP quotes/benchmarks/response times - keep history instead)

PHASE 6 - Revision History
New upload matching known session = new revision row, linked to prior. Never overwrite in place. Full history kept.

PHASE 7 - Import Batch + Rollback
Batch record per import run: id, workbook_id, sessions_imported_count, user, timestamp, status.
Rollback = reverse one batch: soft-delete records it created, restore prior revision for records it updated. Log rollback as new audit entry.

PHASE 8 - Full Import Workflow Wiring
Connect: Upload -> Validate -> Preview -> Duplicate Check -> Import -> Audit Trail.
Decommission old single-workbook hardcoded path entirely.

CROSS-CUTTING RULES:
- Multi-session/date: one date sheet may hold RFQ1+RFQ2+RFQ3 - extract as separate records, never one blob. (R2)
- Preserve explicit tenor-band pair fields as structured columns, not flattened text. (R1)
- Ranking model (R3) reads DB only, never workbook files.
- Quarter presets (R5) consume classification engine output for grouping.
- Export: must read DB only, never source workbook file. Audit + fix any existing export code reading workbook directly.
- Audit log: append-only, every upload/validate/preview/decision/import/rollback logged. Never edited/deleted.

NON-GOALS this pass: no merge logic, no auto cross-workbook linking beyond explicit revision flag, no UI polish beyond functional preview/decision screens.

DELIVERABLE per phase: schema/migration, code, tests, 3-line summary of what changed.

START: Phase 1 only.
