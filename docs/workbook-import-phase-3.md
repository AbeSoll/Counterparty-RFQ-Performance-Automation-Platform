# Phase 3 — Preview and conflict decisions

Completed: 6 September 2026. This delivery extends the Phase 2 upload page with an audited review workflow. It does not activate RFQs or create business revisions.

## Operator workflow

1. Open **Workbook upload** from the dashboard, upload a workbook or inspect a stored source.
2. Review worksheet classification, actual structure coverage, quotes, timestamps, validation findings and original cell/formula evidence. Explicitly exclude unsupported worksheets; skip incomplete candidates when appropriate.
3. Expand **Correct extracted values** to supply a literal correction for a business cell exposed in the evidence. Enter a reason. `@rfq_date` accepts an explicit ISO date when the worksheet date is ambiguous. Clearing a value preserves its absence; zero stays visible and is subject to existing positive-market-value validation.
4. Choose **Create distinct RFQ**, **Create revision of existing RFQ**, **Verify no change**, or **Skip** for each candidate. Same-date creation requires a distinct-exercise declaration and reason. Deleted RFQs are visible but cannot be selected for revision.
5. Use **Compare and save review** to see every added, changed and removed field against the selected active RFQ. The scrollable comparison distinguishes absent fields, null values, blank strings and zero. Quote tables identify synthetic quotes. Replacing a populated value with null also requires removal acknowledgement.
6. Review the grouped findings, supply a revision reason where content changes, and acknowledge omissions/removals. Save again. Equal content is reported as **No change**. The confirmation summary reports all actions and unresolved issues; the import button stays disabled until Phase 4.

Corrections re-extract the immutable source and clear all candidate decisions and acknowledgements. Original values/formulas remain visible alongside corrected values and reasons. Removing a correction is audited as a new review version. Source bytes are never edited.

The browser URL identifies the saved preview, so it can be reopened until expiry. **Reload saved preview** recovers after another tab saves a newer version. **Refresh matches and clear decisions** rebuilds matching after business data changes, retaining corrections. Preview lifetime remains the Phase 2 fixed 24 hours; saving does not extend it. Older Phase 2 previews need re-extraction from their stored sources.

## Matching, fingerprints and concurrency

`workbook_import/review.py` reads the existing SQLite records through a read-only connection without constructing SessionManager or migrating business tables. Same-date active/deleted records are suggestions only: selection is explicit, and date/context must agree. Two candidates cannot target the same RFQ in a batch. Identical incoming creates need distinct-exercise declarations and reasons.

`workbook_import/fingerprint.py` implements version `rfq-content-v1`: decimal text normalization without analytics tolerance/rounding, CP and tenor normalization, timezone normalization, deterministic ordering and duplicate-key rejection. The diff uses CP and tenor/band keys, so array order cannot hide a change. Source paths, extraction findings and display order are outside the business snapshot.

For an existing target, its Insight values are carried into the proposed snapshot. A new RFQ receives a frozen proposal of the latest available prior Insight per CP, with source session IDs and dependency tokens. Both policies are visible in review; a changed dependency invalidates the saved decision context.

**Phase 3 bridge to Phase 4:** immutable active revision IDs do not exist in schema 6. The review therefore binds to a content-derived `expected_target_token` covering the complete legacy session row, responses and Insight records, plus a catalogue token. Phase 4 must replace/augment these with persisted active revision IDs and row versions and revalidate them during atomic commit. These tokens are not represented as revision IDs.

Saving checks the caller's preview version, source integrity and catalogue token. A second catalogue check runs while the staging save holds a SQLite write reservation, preventing a business write between that check and saving. The preview update uses compare-and-swap; the full decisions/corrections and version are audited in the same transaction. No session ID or exercise sequence is allocated by review.

## API

New endpoint: `POST /api/import-previews/{preview_id}/decisions` with JSON:

```json
{
  "expected_version": 1,
  "decisions": [{
    "candidate_id": "candidate1",
    "action": "revision",
    "target_session_id": "20260806-01",
    "expected_target_token": "token returned in target_options",
    "reason": "Confirmed updated quotation",
    "acknowledged_findings": ["IDs returned by the preview"],
    "acknowledge_removals": true
  }],
  "excluded_sheets": []
}
```

The example candidate ID is illustrative; clients must use the returned ID. Optional `corrections` is a full replacement list of `{sheet_name, cell, value, reason}`. Values are text or null to preserve decimal precision. Optional `refresh_matches: true` clears decisions. Corrections and decisions are saved in separate steps because a changed correction invalidates prior review.

Responses include the incremented version, per-candidate differences/errors, proposed Insight snapshot, decision counts and `ready_for_import`. `can_commit` remains false even when review is ready. Unresolved review findings are returned in a successful staged-save response; malformed requests are 400, stale versions/catalogue changes are 409, and expired previews are 410. The existing bounded 64 KiB JSON request limit applies.

## Verification and limits

120 unittest tests passed in a temporary application copy, including 11 Phase 3 acceptance tests and the extended HTTP staging test. Coverage includes semantic equality and precise changes, legacy snapshot adaptation, missing/removal acknowledgement, duplicate targets, deleted targets, distinct exercises, unsupported-sheet exclusion, formula/date/zero corrections, original evidence preservation, stale preview versions, changed Insight dependencies, audit persistence, invalid requests and absence of business writes. JavaScript syntax and Git whitespace checks passed.

Browser checks against the temporary server covered correction/re-extraction, mandatory acknowledgements, completed staged confirmation, and selecting an existing RFQ from the copied master. The existing RFQ comparison displayed 360 field differences, including legacy CP strikes becoming explicitly missing; the workflow required review rather than treating that workbook as unchanged. Deleted same-date RFQs appeared disabled. The copied master retained five candidates across twelve worksheets, including two blocked/incomplete candidates and a reference-only monthly summary.

No business schema migration is included. The existing legacy ingest/edit paths remain unchanged until Phase 4 closes those bypasses and implements atomic revision persistence. This release supports the known GCEM layout only; arbitrary mapping, multiple exercises per worksheet, history/rollback and final import remain in their planned later phases.
