# Independent review of workbook import phases 4–7

Reviewed on 6 September 2026 against commit `02113d2ee882d67953e86cec2761b95ee50ae6b0`.

Original review conclusion (6 September): implementation was present, but six service-level reproductions exposed defects outside the existing passing suite. The findings below describe the reviewed commit, with line references retained for that baseline.

Current status (7 September): all six findings have been corrected in the working tree and verified with regression tests. Related UI/API field mismatches discovered during browser verification have also been corrected. Operational RFQ data and the operational master workbook were not changed. The verification scope and remaining boundaries are recorded below.

## Remediation verified on 7 September 2026

| Finding | Implemented correction | Verification |
|---|---|---|
| Master sync deletes other months | Both single-session and monthly sync start from a temporary snapshot of the actual target master, then atomically replace it. Standalone exports retain the clean-template behavior. | Historical August worksheet XML remains byte-for-byte unchanged after September sync; a subsequent October sync retains September. Failed writes leave the master checksum unchanged. |
| Rollback accepts a returned revision pointer with a newer row version | Require both the active revision and the recorded post-import row version to match. | Import revisions A/B/C, roll back C, then reject rollback B with a fresh preview token; preserve the live session. |
| Multi-RFQ evidence and findings leak between candidates | Separate readers and bounded cell regions per RFQ, with shared worksheet context only above the first header. Multi-RFQ adapter version is now 1.0.1. Reject blocks that overlap the next header. | Errors remain with the appropriate candidate in both directions. Skipping a blocked RFQ permits its valid neighbour to commit, with only that neighbour's provenance. |
| Export retry replaces a prior manifest's artifact | Verify and reuse successful output for the same batch/month/revision selection. Regeneration uses a unique report-ID path. Record output failures and preserve rollback metadata. | Delayed retry reuses the same manifest, path and checksum; missing or altered files generate a new path; partial failure retries only the remaining month; newer live revisions do not change the frozen selection; rollback marks reports stale. |
| Deleted RFQ crashes rollback preview | Handle deleted/deactivated sessions explicitly and return a blocked effect with current and expected versions. | Preview returns a useful explanation; execution returns `ROLLBACK_BLOCKED`/409 without changing the deleted session. |
| Shifted-header input corrections are rejected | Validate supported columns and actual exposed source cells, combining evidence from every candidate on a sheet. | `N13` correction survives save/re-extraction with its original value and reason; decisions reset. Header and unexposed cells remain rejected; corrections to both multi-RFQ blocks are accepted independently. |

The UI now consumes the API's actual `state`, `committed_at`, `rollback_info`, `blocking_reasons` and `effects` fields. It displays deletion/version conflicts, completed rollback history, report staleness and valid action counts. Batch detail includes saved output paths/checksums after page reload. The retry button now says “Verify or retry Excel output”, and skipped items display an unchanged row version.

### Final verification

- Added **16 regression tests** in [test_import_review_regressions.py](../tests/test_import_review_regressions.py).
- Final isolated-copy run: `python -m unittest discover -s tests -v` — **174 unittest tests passed in 23.557 seconds**. This is 158 existing tests plus 16 new tests. Separately printed module-level checks are not included in this count.
- `node --check web/import.js` passed.
- Browser verification against an isolated local application covered: correcting `N13` while retaining `#VALUE!` as original evidence; skipping RFQ1 and committing valid RFQ2; exporting and retrying with the same displayed path/checksum; displaying deleted-session and changed-row-version rollback blocks; displaying completed rollback history; reloading persisted report details.
- The synthetic batch was also rolled back through the UI. Its audit record contains the entered reason, one session was deactivated, and the report manifest became `stale_due_to_rollback` while its file checksum remained unchanged. The browser tool initially timed out around the native confirmation dialog; the completed outcome was subsequently verified in both the database and the reloaded UI.
- Test runtime: `C:/Users/soleh/AppData/Local/Temp/rfq-review-fixes-cmp10y6n`. Final suite log: `review-fixes-suite-final.log` in that directory. All test imports, deletions, rollbacks, exports and syncs used temporary databases/workbooks.

### Scope and existing artifacts

These checks close the six reproduced defects and the related UI field mismatches. They do not certify every workbook layout or deployment configuration. Existing staged previews remain stored extraction snapshots: re-extract pending multi-RFQ previews created with adapter 1.0.0 to use the corrected 1.0.1 extraction. Previously committed revisions and historical report manifests were not rewritten by this remediation.

## Confirmed findings

### 1. [P1] Master sync removes worksheets from other months

Location: `excel_writer.py:344` (also the default template choice in the writer constructor).

The default writer now reads the clean export template. `sync_month_to_master` generates only the requested month's sessions from that template and replaces the existing master file. `prune_unrelated=False` cannot preserve sheets which were never read from the target master.

Reproduction: copy the existing master into a temporary directory, then call `RFQExcelWriter().sync_month_to_master('2026-09', september_sessions, master_path=copy)`. The operation reports success, but removes `6_Aug_26_RFQ1`, `11_Aug_26_RFQ1`, `24_Aug_26_RFQ1`, `26_Aug_26_RFQ1`, `27_Aug_26` and `Aug_26`. Approval/edit auto-sync calls this path, so this affects ordinary operation as well as explicit sync. SQLite history remains present; the loss is in the master workbook.

Recommendation: use a consistent copy of the actual target master as the base for an in-place month update, or explicitly rebuild every retained month from selected database revisions. Keep the clean export-template path for standalone outputs. Add a two-month preservation regression test, including the default writer used by auto-sync.

### 2. [P1] Rollback accepts a newer row version when the revision pointer returns to an older value

Location: `workbook_import/rollback.py:174`–`178`.

Rollback checks the active revision ID but does not compare `live_row_ver` with the batch item's recorded `after_row_version`. Generating a fresh rollback token only binds the current state; it does not enforce the original post-import version required by the plan.

Reproduction: create revision 1, import revision 2 as batch B, import revision 3 as batch C, then roll back C. Batch B recorded row version 2; the current RFQ is now row version 4 with revision 2 active. `preview_rollback(B)` nevertheless returns `can_rollback: true`. Thus intervening history can be overwritten by an earlier batch rollback despite the explicit row-version guard in the accepted design.

Recommendation: require both current active revision ID and current row version to equal the item's recorded post-import state for every changed item. Return an explanatory conflict when either differs. Retain the preview-token check as an additional protection.

### 3. [P1] Multiple RFQs share mutable findings and source evidence

Location: `workbook_import/classification.py:187`–`192`; the returned references are populated in `workbook_import/extractor.py`.

`MultiRfqGcemAdapter` passes the same `SheetReader` to every extraction. The reader accumulates findings, provenance and field-source mappings, and each candidate returns those same objects. A later extraction rewrites the earlier finding IDs to its own candidate ID and carries earlier errors into the next RFQ.

Reproduction: place complete header blocks at rows 16 and 56, with an external-formula error only in RFQ1. Both candidates become blocked, including valid RFQ2. All RFQ1 finding owners become `sheet1:rfq2`; RFQ1 contains `N57` evidence and RFQ2 contains `N17` evidence. This breaks both independent review and the provenance later frozen into revisions.

Recommendation: construct an independent reader and bounded evidence context for each RFQ region. Test disjoint finding IDs, provenance and field sources, and verify that skipping one blocked exercise permits a valid neighbouring exercise to proceed.

### 4. [P1] Export retry overwrites the file referenced by an earlier report manifest

Location: `workbook_import/commit.py:118`–`123`.

Every export creates a new report manifest but writes to the same `{batch_id}/{month}.xlsx` path. The workbook includes a new timestamp, so retries at different times produce different bytes. Earlier manifests retain their original checksum while their file path now points at the replacement artifact.

Reproduction: export a committed batch, wait 2.2 seconds, then export it again. Both exports report success and share the same path, but their SHA-256 hashes differ. The existing immediate-retry test does not expose this reliably because both runs can finish in the same timestamp interval.

Recommendation: reuse and verify an existing successful artifact for an identical retry, or write each new report to a unique report/attempt path and preserve every prior artifact. Explicitly record template/build identity if regeneration is allowed. Add a delayed-retry test that checks every retained manifest against its referenced file.

### 5. [P2] Rollback preview crashes after the imported RFQ is deleted

Location: `workbook_import/rollback.py:180`.

Deletion sets `active_revision_id` to null. The divergence message slices `live_active[:8]` unconditionally.

Reproduction: import a new RFQ, delete it through the repository, then request its batch rollback preview. This raises `TypeError: 'NoneType' object is not subscriptable` instead of returning the expected blocked rollback explanation. The operator history flow consequently cannot inspect this ordinary conflict case.

Recommendation: handle tombstoned/missing active revisions explicitly before formatting the ID; return `can_rollback: false` with the deletion and version information.

### 6. [P2] Shifted-header layouts cannot correct cells above row 17

Location: `workbook_import/review.py:230`.

Phase 6 accepts header rows other than 16, but correction validation still restricts business cells to row 17 and below. An otherwise supported layout with headers on row 12 exposes its premium at `N13`, then rejects a correction to that exact source cell.

Reproduction: shift the standard synthetic fixture up four rows, create its preview, and save a literal `N13` correction with a reason. The API raises `INVALID_CORRECTION: Only known-layout business input cells can be corrected.`

Recommendation: validate correction addresses against the selected adapter's exposed input cells and RFQ bounds rather than the original fixed row number. Test correcting a blocking value in a shifted layout, including persistence and re-extraction.

## Original review verification (6 September)

- Working tree was clean at the reviewed commit. Phases 4, 5, 6 and 7 are separately committed.
- Copied application code, templates, configuration and fixture JSON to a temporary directory. Operational database and workbooks were not used as write targets.
- `python -m unittest discover -s tests -v` completed successfully: **158 unittest tests in 14.859 seconds**. The plan's 182-test total was not reproduced as a unittest discovery count; additional module-level harness output should be counted separately if included in that total.
- All six findings above were reproduced with additional synthetic inputs and temporary databases/workbooks.
- The reproduction script is retained at `scratch/phase4-7-review/reproduce.py`. Run from the repository root with the project's Python runtime; it creates its own temporary workspaces and prints a compact JSON result.
- This was a code and service-level review. It does not assert that every UI interaction, deployment setting or supported workbook variant has been validated.

## Original recommended completion order — completed above

1. Fix master preservation and immutable export artifacts before running approval/auto-sync against an operational master.
2. Fix rollback version/null handling and candidate isolation.
3. Fix adapter-aware correction validation.
4. Turn these reproductions into regression tests, rerun the complete suite, and verify the affected UI flows before updating phase acceptance status.
