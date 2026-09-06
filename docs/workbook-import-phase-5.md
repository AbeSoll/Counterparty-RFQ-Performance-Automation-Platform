# Phase 5 — History and Dependency-Aware Rollback

Completed: 6 September 2026. This delivery introduces import batch audit history, RFQ session revision timelines with point-in-time snapshot inspection, dependency-aware rollback preview with non-cascading safeguards, atomic compensating rollback execution with idempotency, and stale report manifest tagging.

## Overview of Changes

### 1. Revision History & Snapshot APIs
- **Revision Timeline (`GET /api/sessions/{session_id}/revisions`)**:
  - Returns chronological list of all revisions recorded for the session.
  - Exposes `revision_number`, `revision_id`, `created_at`, `origin` (`baseline`, `manual`, `import`), `reason`, `source_id`, `candidate_id`, and `batch_id`.
  - Flags `active_revision_id` and reports `row_version`.
- **Snapshot Inspection (`GET /api/sessions/{session_id}/revisions/{revision_id}`)**:
  - Returns full point-in-time business payload frozen at that revision.
  - Includes sent time (RFQ.T), configured commodity, tenors, bands, explicit structures, Bloomberg benchmark rates, approved counterparty responses with arrival timestamps (RFQ.A), and frozen Market Insight ratings.

### 2. Batch History & Rollback Inspection
- **Batch History (`GET /api/import-batches`)**:
  - Lists latest import batches with associated source workbook filename, creation timestamp, database status (`committed`, `rolled_back`), output status, candidate action counts (`create`, `revision`, `no_change`, `skip`), and rollback metadata.
- **Batch Detail (`GET /api/import-batches/{batch_id}`)**:
  - Returns comprehensive batch details, including item-by-item transitions (`before_row_version → after_row_version`, prior vs new revision IDs) and generated report manifests.
- **Rollback Preview (`GET` / `POST /api/import-batches/{batch_id}/rollback-preview`)**:
  - Evaluates the batch for rollback eligibility against current platform state.
  - Returns `can_rollback` (boolean), `rollback_token` (cryptographic HMAC-SHA256 signature sealing state), `affected_sessions` (compensating actions: `tombstone` or `revert_to_prior`), `conflicts` (blocking reasons if ineligible), and `affected_reports` (report manifests that will be marked stale).

### 3. Dependency-Aware Safeguards (Non-Cascading)
Rollback is **strictly blocked** (HTTP 409 `ROLLBACK_BLOCKED`) with explicit conflict descriptions if any of the following conditions exist:
1. **Subsequent Manual Edits**: Any session modified in the batch has since received a manual edit via the dashboard or API (current `active_revision_id` differs from the batch's revision).
2. **Subsequent Batch Revisions**: Any session was revised in a newer committed import batch.
3. **Inherited Market Insight Dependencies**: Any active RFQ session in the platform inherits its counterparty Market Insight ratings from an RFQ created or revised in this batch.
4. **Already Rolled Back**: Batches cannot be rolled back twice (replay returns stored rollback outcome).
5. **No Implicit Cascading**: Rollbacks never silently erase downstream manual work or newer batches. Operators must resolve downstream conflicts before rolling back.

### 4. Atomic Compensating Rollback Execution
- **Endpoint**: `POST /api/import-batches/{batch_id}/rollback`
- **Idempotency**: Requires `Idempotency-Key` header (8–128 chars). Replaying a request with the same key and payload returns HTTP 200 OK with `replayed: true` and the cached outcome.
- **Stale Token Check**: Validates `rollback_token` ensuring the platform state has not changed between preview and execution. If catalogue drift occurred, request is rejected with HTTP 409 (`ROLLBACK_TOKEN_STALE`).
- **Required Reason**: Operators must provide an explanatory rollback reason (minimum 5 characters).
- **Compensating Action (`BEGIN IMMEDIATE`)**:
  - **Created Sessions**: Tombstoned by setting `active_revision_id = NULL`, `deleted_at = now()`, and incrementing `row_version`.
  - **Revised Sessions**: Active pointer restored by setting `active_revision_id = prior_revision_id` and incrementing `row_version`.
  - **Audit Logging**: Recorded in `audit_events` as `workbook_batch_rollback`.
  - **Zero Loss of History**: Neither stored workbook sources nor revision records are ever deleted.
- **Stale Report Tagging**:
  - Any records in `report_manifests` that reference affected revisions update `output_status = 'stale_due_to_rollback'`.
  - Issued Excel workbooks on disk are preserved; operators are notified that reports should be regenerated.

### 5. UI Integration
- **Workbook Import UI (`web/import.html`, `web/import.js`, `web/import.css`)**:
  - Added "Import batches & rollback" audit panel below Stored Sources.
  - Shows batch ID, status badges (`Committed` / `Rolled Back`), creation date, source filename, and breakdown counts.
  - Includes "Inspect & Rollback" button opening the interactive Rollback Modal.
  - The modal displays safety status, conflict warnings with resolution advice, affected session transitions, impacted report manifests, and operator reason input with a confirmation action.
- **Dashboard UI (`web/index.html`, `web/app.js`, `web/styles.css`)**:
  - Added "📜 History" button to the session selector toolbar.
  - Opens the "RFQ Revision History & Snapshots" modal displaying a chronological timeline.
  - Highlights the currently active revision with an "Active Now" badge and shows origin pills (`baseline`, `manual`, `import`).
  - Includes "🔍 Inspect Frozen Snapshot" button that expands an interactive inspection card showing benchmark quotes, counterparty arrival times, Market Insight scores, and raw snapshot JSON.

---

## API Contracts

### Rollback Preview
```http
GET /api/import-batches/a9c6809e20514ecba03b0c9586111867/rollback-preview
```

Response (HTTP 200 OK — Safe):
```json
{
  "batch_id": "a9c6809e20514ecba03b0c9586111867",
  "batch_status": "committed",
  "can_rollback": true,
  "conflicts": [],
  "rollback_token": "a9c6809e2051...:2...:c81e728d...",
  "affected_sessions": [
    {
      "session_id": "20260906-01",
      "action": "tombstone",
      "active_revision_id": "rev_001",
      "target_revision_id": null
    },
    {
      "session_id": "20260906-02",
      "action": "revert_to_prior",
      "active_revision_id": "rev_002",
      "target_revision_id": "rev_baseline"
    }
  ],
  "affected_reports": []
}
```

Response (HTTP 200 OK — Blocked):
```json
{
  "batch_id": "a9c6809e20514ecba03b0c9586111867",
  "batch_status": "committed",
  "can_rollback": false,
  "conflicts": [
    {
      "session_id": "20260906-02",
      "type": "subsequent_manual_edit",
      "reason": "Session was manually modified after import (active revision changed)."
    }
  ],
  "rollback_token": "...",
  "affected_sessions": [...],
  "affected_reports": [...]
}
```

### Rollback Execution
```http
POST /api/import-batches/a9c6809e20514ecba03b0c9586111867/rollback
Idempotency-Key: rollback-a9c6809e20514ecba03b0c9586111867-1725619200
Content-Type: application/json

{
  "rollback_token": "a9c6809e2051...:2...:c81e728d...",
  "reason": "Benchmark strike corrections required from source desk"
}
```

Response (HTTP 200 OK):
```json
{
  "batch_id": "a9c6809e20514ecba03b0c9586111867",
  "database_status": "rolled_back",
  "tombstoned_count": 1,
  "reverted_count": 1,
  "affected_sessions": [...],
  "affected_reports": [],
  "replayed": false
}
```

---

## Verification Evidence

All 9 acceptance test scenarios in `tests/test_phase5_rollback.py` passed cleanly, and the full platform regression test suite (164 tests) passed with zero failures.

| Test Case | Method | Description | Result |
|---|---|---|---|
| Clean Rollback | `test_clean_rollback_of_created_and_revised_sessions` | Reverts revised sessions to prior revisions and tombstones created sessions in a single transaction. | PASSED |
| Manual Edit Guard | `test_subsequent_manual_edit_blocks_rollback` | Blocks rollback when a session has an intervening manual edit; conflict details returned. | PASSED |
| Batch Edit Guard | `test_subsequent_batch_revision_blocks_prior_batch_rollback` | Blocks rollback of Batch 1 when Batch 2 has subsequently revised a shared session. | PASSED |
| Insight Dependency Guard | `test_inherited_insight_dependency_blocks_rollback` | Blocks rollback when an active downstream RFQ inherits Market Insight scores from a batch RFQ. | PASSED |
| Stale Token Guard | `test_stale_rollback_token_rejected` | Rejects rollback when catalogue state drifts between preview and execution. | PASSED |
| Idempotency & Replay | `test_rollback_idempotency_and_replay` | Verifies identical request with same `Idempotency-Key` replays result without duplicate execution. | PASSED |
| Stale Report Tagging | `test_report_manifest_marked_stale_on_rollback` | Confirms report manifest status changes to `stale_due_to_rollback` while file on disk is retained. | PASSED |
| Revision Timeline | `test_session_revision_history_inspection` | Inspects full revision timeline and validates point-in-time snapshot retrieval. | PASSED |
| Batch History Listing | `test_list_batches_returns_history_with_metadata` | Verifies batch listing returns source metadata, counts, and rollback details. | PASSED |
