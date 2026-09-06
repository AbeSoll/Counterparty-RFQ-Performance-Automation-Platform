# Phase 4 — Revision Persistence and Atomic Import

Completed: 6 September 2026. This delivery introduces immutable RFQ revision storage (schema 7), closes legacy mutation bypasses, enables atomic import batch commits with idempotency, and provides frozen-revision report exports.

## Overview of Changes

### 1. Schema-7 Migration and Immutable Storage
- **Automatic Backup**: Migration safely snapshots the active SQLite database using SQLite's backup API to `data/migration-backups/` before applying DDL.
- **Sealed Revisions**: Revisions are stored across `rfq_revisions`, `revision_structures`, `revision_responses`, `revision_quotes`, `revision_benchmarks`, `revision_insights`, and `report_manifests`. Each revision is sealed with an SHA-256 content hash and immutable timestamp.
- **Frozen Revision Triggers**: Database-level triggers (`freeze_rfq_revisions_*`, `freeze_revision_*`, `seal_revision_*`) reject any `UPDATE` or `DELETE` statements on revision tables once written.
- **Legacy Table Write Triggers**: Direct modifications to legacy pricing tables (`cp_responses`, `cp_quotes`, `bbg_benchmarks`, `fo_insight_ratings`) are blocked by triggers (`legacy_*_INSERT`, `legacy_*_UPDATE`, `legacy_*_DELETE`). All modifications must proceed through `_append_revision` in `revision_store.py`.
- **Baseline Revisions**: On migration from schema 6, baseline revisions are automatically generated for all existing sessions, preserving historical analysis and analytical continuity.

### 2. Concurrency Protection and Mutation Routing
- **`mutation_expected` Guard**: All interactive mutations routed via `web_app.py` (`REVISION_MUTATIONS`) validate `expected_revision_id` and `expected_row_version` against current database state. Conflicting concurrent edits are rejected with HTTP 409 (`RFQ_CONFLICT`).
- **Revision Tokens in API Responses**: Every mutation response includes updated `revision_tokens`, which the frontend client tracks via `rfqFetch` in `web/app.js` and propagates in request headers and JSON payloads.
- **Revision-Backed Reads**: Dashboard reads (`save`, `load`, `list_active_sessions`, `list_range`, `list_month`, `delete_session`, Insight ratings) read from sealed revision snapshots, guaranteeing exact reproducibility.

### 3. Atomic Staged Import Commit
- **Endpoint**: `POST /api/import-batches`
- **Idempotency**: Clients supply an `Idempotency-Key` header (8–128 characters). Retried requests with identical parameters return the cached result with `replayed: true` without creating redundant revisions or sessions. Conflicting requests with the same key or preview raise HTTP 409 (`IDEMPOTENCY_CONFLICT`).
- **Atomic Transaction**: Candidate actions (`create`, `revision`, `no_change`, `skip`) are executed in an immediate database transaction. Injected failures or exceptions cause a complete rollback with zero partial active-business changes; the failure is logged to `audit_events` as `workbook_batch_failed`.
- **Stale Preview Rejection**: Commits verify preview `state == 'ready'` and `version == expected_version`. If another operator or tab modified the preview or the 24-hour expiry passed, commit is rejected (HTTP 409 / 410).
- **Catalogue Drift Protection**: The database catalogue token is checked before and during commit. If active RFQs change in the background, commit is rejected with HTTP 409 (`TARGETS_CHANGED`).
- **Precision Preservation**: Missing or null sent/arrival timestamps are never defaulted to fake timestamps.

### 4. Frozen-Revision Batch Export
- **Endpoint**: `POST /api/import-batches/{batch_id}/export`
- Reconstructs monthly summaries and generates Excel workbooks strictly from the batch's frozen revision snapshots.
- Manifest records in `report_manifests` record generation status, file path, and SHA-256 checksums. Subsequent modifications to active sessions do not impact previously exported reports.

### 5. Import UI Updates
- **Enabled Commit**: The import UI enables the "Import confirmed RFQs" button when review is complete and `can_commit` is true.
- **Batch Results Panel**: Renders a dedicated card upon commit displaying:
  - Batch ID and status badge (`Committed` / `Replayed`)
  - Action counts (created, revised, unchanged, skipped)
  - Detailed batch items table showing session IDs, action, prior and new revision IDs, row version transitions (`v1 → v2`), and review reasons.
  - Excel export trigger with generated report paths and SHA-256 checksums.

## API Contracts

### Commit Preview
```http
POST /api/import-batches
Idempotency-Key: preview-627fda4ba9f243edb9368cf3ae2f0125-v2
Content-Type: application/json

{
  "preview_id": "627fda4ba9f243edb9368cf3ae2f0125",
  "expected_version": 2
}
```

Response (HTTP 201 Created / HTTP 200 OK for replayed):
```json
{
  "batch_id": "a9c6809e20514ecba03b0c9586111867",
  "preview_id": "627fda4ba9f243edb9368cf3ae2f0125",
  "database_status": "committed",
  "output_status": "not_requested",
  "counts": {
    "create": 1,
    "revision": 0,
    "no_change": 0,
    "skip": 0,
    "undecided": 0
  },
  "items": [
    {
      "candidate_id": "candidate1",
      "action": "create",
      "session_id": "20260906-01",
      "prior_revision_id": null,
      "new_revision_id": "893df829ac014fb5917411bcbb0f1577",
      "before_row_version": null,
      "after_row_version": 1,
      "reason": "Initial batch import"
    }
  ],
  "replayed": false
}
```

### Export Batch
```http
POST /api/import-batches/{batch_id}/export
Content-Type: application/json

{}
```

Response (HTTP 200 OK):
```json
{
  "batch_id": "a9c6809e20514ecba03b0c9586111867",
  "output_status": "succeeded",
  "outputs": [
    {
      "report_id": "1",
      "month": "2026-09",
      "path": "data/generated_reports/a9c6809e20514ecba03b0c9586111867/2026-09.xlsx",
      "sha256": "4b611e9f..."
    }
  ]
}
```

## Acceptance Test Evidence

The Phase 4 test suite (`tests/test_phase4_commit.py`) verifies all 8 framework acceptance criteria:
1. `test_migration_schema6_to_schema7_creates_baseline_revisions`: Verified database migration, backup creation, baseline revision generation, and legacy trigger enforcement.
2. `test_atomic_commit_creates_session_and_revision`: Verified session and revision creation, batch logging, and revision-backed session loading.
3. `test_injected_failure_leaves_no_partial_active_business_import`: Injected exceptions trigger immediate transaction abort; 0 partial sessions or revisions committed.
4. `test_idempotency_retried_requests_and_conflict_rejection`: Verified repeated commit requests replay identical results, and conflicting payloads with the same key fail with 409.
5. `test_stale_preview_version_and_unready_state_rejected`: Outdated versions and unready states are blocked.
6. `test_catalogue_drift_rejects_commit`: Background database alterations invalidate the review and block commit with `TARGETS_CHANGED`.
7. `test_no_change_and_skip_decisions`: Confirmed that `no_change` preserves existing revisions without creating redundant revisions, and `skip` leaves sessions untouched.
8. `test_revision_decision_replaces_active_revision_and_freezes_prior`: Verified pointer advancement to new revision, row version incrementation, and frozen prior revision protection against mutation.
9. `test_missing_times_never_invented`: Null timestamps are preserved as null.
10. `test_export_batch_from_frozen_revisions`: Verified isolated monthly export and checksum registration in `report_manifests`.
11. `test_legacy_mutation_paths_honor_revision_tokens_and_concurrency`: Verified optimistic concurrency control on legacy mutation paths.

All 131 tests in the platform test suite pass.

## Next Phase
Phase 5 — History and Rollback: Provide operators with revision history browsing, audit inspection, and rollback/restoration of prior revisions via explicit revision pointers.
