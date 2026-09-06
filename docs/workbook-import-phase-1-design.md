# Workbook import: Phase 1 domain and migration contract

Date: 2026-09-06. Status: Design complete for review; no production schema or behavior changed.

This is the Phase 1 deliverable for [the implementation plan](../.agents/skills/gemini/future-workbook-import-framework.md). Proposed APIs and schemas below are contracts for later phases, not implemented features. No Git commit or production migration is implied by this document.

## 1. Scope and architecture decisions

Keep Python, SQLite, the existing dashboard, and the canonical analytics engine. Add a staged import service and revision repository, rather than embedding more persistence in the Excel reader. Keep existing session IDs as the stable RFQ identity: a second UUID for the same RFQ would add unnecessary compatibility work. New IDs continue to use date and a never-reused sequence, allocated inside the commit transaction. An ID is an opaque identity after creation; never regenerate it from a renamed sheet.

The public session shape remains `session`, `approved_cps`, and Insight data, with additive `revision_id` and `row_version`. A repository adapter materializes that shape from one revision. The analytics engine remains a pure calculation function; HTTP handlers must supply a coherent database snapshot rather than mixing database values with global in-memory data.

Proposed modules:

| Module | Responsibility | First phase |
|---|---|---|
| workbook_import/models.py | Candidate, finding, provenance, decision contracts | 2 |
| workbook_import/storage.py | Bounded immutable source storage and recovery | 2 |
| workbook_import/extractor.py | Read-only package reader and known-layout adapter | 2 |
| workbook_import/service.py | Preview, correction, conflict resolution; later commit coordination | 2-4 |
| workbook_import/fingerprint.py | Versioned canonicalization and fingerprints | 3 |
| revision_repository.py | Transaction-scoped revision and batch operations | 4 |
| web/import.js | Upload, preview, conflict, confirmation, history UI | 2-5 |

Do not import `web_app` or construct `SessionManager` inside extraction: both can initialize storage. SQLite statements for a batch must share the caller-owned connection; calling today's `save_session()` in a loop is not atomic across sessions.

## 2. Source inspection and mutation inventory

Evidence refers to current functions, not assumed future behavior.

| Entry point | Current behavior / risk | Phase 4 transition |
|---|---|---|
| `RFQExcelReader.__init__`, `ingest_all_dated_sheets`, `_parse_sheet` | Constructs a manager, recognizes named sheets, saves as it iterates; fixed 8 blocks and default times | Extraction returns candidates only; legacy ingest stages and requests review |
| `SQLiteSessionRepository.save` | Upserts session then deletes/rebuilds benchmarks and responses | Replace with append snapshot + active pointer CAS in one transaction |
| `SessionManager.__init__`, `_migrate_json_sessions` | Initializes/migrates DB and imports missing JSON on construction | Startup version check only after explicit upgrade; completed revision migration disables automatic legacy JSON ingestion |
| `_handle_new_session` | Allocates sequence and saves with Insight inheritance | Allocate atomically; revision 1 includes frozen inherited Insight |
| `_handle_update_session` | Mutates global configuration and saves; date change rejected | Build candidate from DB revision, validate, CAS append; date stays immutable |
| `_handle_approve` | Validates parse draft/config binding and stores approved response | Retain gates; bind additionally to revision ID/row version; append complete snapshot |
| `_handle_save_bbg_benchmark` | Replaces benchmark map and auto-syncs | Validate full replacement and append; show removed benchmarks |
| `_handle_remove_cp`, `_handle_update_cp_time` | Edits response map then saves | Append snapshot; leave predecessor intact |
| `_handle_reset_session` | Clears CPs and benchmarks; retains separately stored Insight | Append empty-pricing snapshot, retain Insight explicitly |
| `_handle_delete_session` | Soft-deletes RFQ; updates global selected session | Tombstone RFQ, null active pointer, increment row version; keep revision history |
| `_handle_save_insight_ratings`, `_handle_reset_insight_ratings` | Writes separate ratings table, with inherited-score rationale checks | Copy active snapshot, apply ratings/reset, append revision; preserve rationale checks |
| `_handle_load_session`, parse, BOP extract | Switches selection or produces a draft; not a business save | No revision for selection/parsing; drafts bind to exact active revision |
| `_auto_sync_master`, exports, summary handlers | Can combine current globals with stored data; writer reads template package | Read explicit revision selection consistently; output after commit with separate status |
| repository delete / save / Insight methods used outside HTTP | Potential bypass of handler validation | Route supported callers through revision service; prevent direct legacy writes after cutover |

`ParseDraftStore` already protects configuration revisions but `get_rfq_revision` does not represent every quote/Insight change. Do not treat its hash as the database concurrency token.

`SessionConfig` currently omits revision fields; add them to API envelopes rather than silently losing them through `from_dict`. The UI must send target session ID and row version for every mutation, not assume the globally selected RFQ is still the user's target.

## 3. Identity, matching and complete-snapshot decisions

Each candidate has a stable `candidate_id` within a preview, source worksheet ID/name and region, source RFQ label, proposed date, and full proposed business content. Source `RFQ1` is retained as provenance even if a distinct exercise receives local RFQ2.

Matching order:

1. A valid internal RFQ ID from a platform export suggests a target, but context and contents must still agree; metadata cannot authorize replacement.
2. A previously committed source/candidate mapping suggests its RFQ. An identical file can show that historical import even if the RFQ has since changed; it must never revert the current revision automatically.
3. Date, sequence, commodity and semantic fingerprint produce possible matches, not implicit cross-file linking.
4. If no match is found, propose Create new RFQ. If a collision exists, require Link to existing RFQ, Declare distinct exercise, or Skip. A distinct declaration requires a reason and a newly allocated local sequence.

After target resolution, compare against that target's current active revision: unchanged => No change; changed => Skip or Create revision. A payload equal to an older revision but different from current is a proposed revision/reversion, never a no-op against current.

Require an explicit decision for every candidate, including exclusions. Reject two candidates in the same batch targeting the same existing RFQ: the user must choose one; do not order or merge them. Exact duplicate candidates within a workbook must be excluded or explicitly declared distinct.

An import revision replaces the complete pricing snapshot: omitted CPs, structures and benchmarks are shown as removals. Partial coverage is allowed only with acknowledgement of the missing coverage and removals. No silent quote merge.

Insight is a separate, explicit input section of the proposed snapshot:

- Existing target with no imported Insight section: carry forward the target active revision's Insight, show that policy in preview, and include it in the final fingerprint. This is deliberate metadata preservation, not quote merging.
- New imported RFQ: propose the latest prior Insight per CP under existing date/sequence semantics, freeze the source revision and scores in preview, and display inheritance. No prior score remains null.
- Explicit imported Insight section: unsupported in the first known-template adapter; flag rather than ingest silently. Later support must show replacement and validate finite scores and rationale.
- Manual inherited-score override retains the existing rationale requirement; no new numeric score scale is introduced.
- If an inheritance source changes between preview and commit, reject the stale preview. Subsequent changes to a source do not rewrite an already committed inherited snapshot.

## 4. Canonical business payload and fingerprints

Contract version: `rfq-import-v1`; fingerprint version: `rfq-content-v1`.

Required top-level canonical fields: `date`, `context`, `sent_at`, `structures`, `responses`, `benchmarks`, `insights`. Context contains commodity, instrument, currency, premium unit, and timezone. Each structure has canonical tenor, signed protection band, delivery start/end when known, and the instrument context needed to disambiguate it. Responses contain canonical CP, arrival time and quote list; quotes include premium, initial/final premium when present, ATM/lower strike, swap reference, quote type, synthetic flag, and derivation inputs when synthetic. Benchmarks include corresponding values, valuation time and BOP ID if present. Insight includes score, rationale, source kind and source revision if inherited.

Canonicalization, in order:

1. Validate shape, unique CP/structure keys and supported context; reject nonfinite numbers and booleans masquerading as numbers.
2. Use canonical CP names and tenor normalizers. Normalize band to signed negative width, e.g. `-5.0` -> `-5`. Do not use price tie tolerance to decide equal content.
3. Parse numbers with Decimal; emit plain decimal strings without insignificant trailing zeroes, negative zero or exponent notation. Preserve all supplied significant digits; reporting rounding is separate. `2.4500` and `2.45` match, `2.45001` differs.
4. Include optional business fields explicitly as null when missing. Preserve zero as zero even when a separate validation rule blocks it. Blank/NA become null with their distinct raw source retained outside the fingerprint.
5. Normalize dates to ISO and resolved timestamps to ISO with offset. Unknown timestamp stays null; retain time resolution status in the payload (`supplied`, `confirmed_rollover`, `missing`, `legacy_unverified`). Equivalent instants use the configured context timezone consistently.
6. Sort structures by canonical key, CP responses/Insight by CP, and nested quotes/benchmarks by structure key. Keep presentation order separately. Reject duplicate keys rather than silently overwriting.
7. Serialize as UTF-8 JSON, sorted object keys, compact separators, no NaN; hash SHA-256 over UTF-8 `rfq-content-v1\n` followed by JSON bytes.

Exclude technical IDs, filenames, upload/approval wall-clock times, parser confidence, cell locations, user interface order and generated report values. Include inherited source revision IDs because they are business lineage, not incidental generated IDs. Keep creator/correction provenance in the audit and revision evidence even when values are unchanged; a provenance-only acknowledgement need not add analytical activity.

File SHA-256 is computed over original bytes without normalization. A registry source is unique by hash and size. Repeated upload attempts are audit events retaining each submitted filename. Optional parent source links are user-confirmed lineage, never inferred from similar names.

## 5. Validation and financial context

The supported first adapter is the established Brent APO put-spread indicative workbook. Metadata defaults for this adapter are explicitly labelled `template_assumption`: Brent/CO1, APO put spread, USD/bbl, Asia/Kuala_Lumpur, Indicative. Require preview acknowledgement for absent context; conflicting context blocks the candidate. This does not authorize other instruments or unit conversion.

Read actual tenor/band fields and validate each block; do not infer eight populated structures just because template positions exist. Empty known blocks do not become artificial quotes. Counterparty identity must agree with row labels/known layout. Existing reference layout may use fixed locations as an adapter, with header/context validation.

| Finding code | Severity / action |
|---|---|
| INVALID_PACKAGE, ENCRYPTED_PACKAGE, LIMIT_EXCEEDED | Block whole source; no extraction. Do not advise bypassing a sensitivity policy |
| UNKNOWN_LAYOUT, AMBIGUOUS_DATE, DATE_CONFLICT, RFQ_BOUNDARY_UNKNOWN | Block candidate until corrected/mapped or excluded |
| DUPLICATE_STRUCTURE, CP_CONFLICT, NONFINITE_NUMBER, UNIT_CONFLICT | Block affected candidate; show cell references |
| MISSING_PREMIUM on a claimed quote, nonpositive premium | Block that quote's candidate until corrected or explicitly removed; never coerce to zero |
| MISSING_TIMESTAMP | Warning; retain null and apply current missing-metric policy |
| MISSING_STRIKE_OR_REFERENCE | Review warning for known legacy layout; disclose inability to verify comparability. Do not invent CP strikes from BBG |
| STRIKE_OR_VALUATION_MISMATCH | Require review acknowledgement; retain distinct values, not a new automatic ranking exclusion policy |
| PARTIAL_COVERAGE, REMOVALS, ASSUMED_CONTEXT | Require acknowledgement before commit |
| FORMULA_CACHE_UNVERIFIED | Require reviewer acknowledgement of a numeric cache; retain formula and cached value provenance |
| FORMULA_CACHE_MISSING, FORMULA_ERROR, EXTERNAL_FORMULA | Block affected business field until replaced by a reviewed literal or candidate excluded |
| SUMMARY_SHEET, EMPTY_SHEET | Reference/ignored with explanation; never a quote observation |

Continue the existing ranking policy: synthetic inclusion default, weights, ties and worst-active-rank treatment of missing pillars. Missing response time does not add a response observation. No reweighting solely because an import field is absent. Metadata comparability flags are disclosed; new commercial eligibility thresholds require a separately approved policy change.

Date policy: explicit ISO dates preferred; named months are locale-independent English names/abbreviations for v1. Numeric day/month where both are <=12 requires an explicit DMY/MDY confirmation stored with preview; never guess from OS locale. Two-digit years map to 2000-2099 and require the displayed full date to be acknowledged; four-digit years are validated directly. Conflicting cell/name/metadata dates require correction. Preserve Excel 1900/1904 date-system metadata; serial 60 in the 1900 system is invalid as a real date. Excel time fraction 0 means midnight, not missing.

Time policy: timestamp with supplied date takes precedence. Time-only input attaches to confirmed RFQ date and context timezone. If arrival precedes sent time, propose next-day rollover, require acknowledgement, and store the resolved date. A fully dated negative interval is an error, not automatic rollover. Unknown timezone requires confirmation before time comparisons. Existing historical timestamps are retained unchanged on migration with `legacy_unverified` provenance; do not infer that a stored default was actually missing.

Initial configurable resource limits for Phase 2: 25 MiB compressed upload, 250 MiB aggregate uncompressed content, 10,000 ZIP members, 200 worksheets and 1,000,000 parsed cells per workbook. Enforce during streaming/extraction as well as central-directory inspection. These are engineering starting limits, not Excel/Microsoft limits. Disable DTD/entity processing, reject unsafe ZIP paths and never execute macros/external links. Parse Strict and Transitional OOXML namespaces and shared/inline strings explicitly.

## 6. Schema and constraints

Phase 2 adds only source/preview tables. Phase 4 adds revisions, batches and report manifests. Verify the actual schema version at implementation; do not overwrite a newer schema with a hardcoded expected number (current source declares version 6).

All IDs are TEXT; UUIDs for new non-RFQ entities. All timestamps are UTC ISO strings for system events; business timestamps retain explicit offsets. Financial decimals are TEXT, never SQLite REAL as the canonical store. Required JSON columns use `json_valid` where available and application validation in all cases. Foreign keys are enabled on every connection.

| Table | Fields and constraints |
|---|---|
| workbook_sources | source_id PK; sha256 NOT NULL; size_bytes >=0; UNIQUE(sha256,size_bytes); storage_key UNIQUE NOT NULL; original_filename; actor_kind CHECK(local_operator,authenticated); actor_id nullable; created_at; state CHECK(receiving,ready,failed,archived); parent_source_id nullable FK self; error_json nullable |
| import_previews | preview_id PK; source_id FK; version positive; adapter_version; contract_version; fingerprint_version; state CHECK(review,ready,committed,expired); candidates_json; decisions_json; dependency_versions_json; created_at; expires_at; updated_at; UNIQUE(preview_id,version) implicit via current row; updates require version CAS |
| rfq_sessions additions | Preserve session_id PK; add active_revision_id nullable; row_version INTEGER NOT NULL DEFAULT 0; preserve deleted_at. UNIQUE(exercise_date,exercise_sequence) across live and deleted rows; sequences never reused |
| rfq_revisions | revision_id PK; session_id FK; revision_number positive; predecessor_id nullable; content_hash; fingerprint_version; snapshot_json; origin CHECK(baseline,manual,import); source_id nullable; candidate_id nullable; batch_id nullable; actor_kind/id; created_at; reason; UNIQUE(session_id,revision_number); UNIQUE(session_id,revision_id) for composite references |
| revision_structures | revision_id FK; structure_key; tenor; band; delivery_start/end nullable; context_json; display_order; PRIMARY KEY(revision_id,structure_key) |
| revision_responses | revision_id FK; cp_code FK counterparties; arrival_at nullable; raw_text nullable; provenance_json; PRIMARY KEY(revision_id,cp_code) |
| revision_quotes | revision_id; cp_code; structure_key; premium/initial/final/ATM/lower/swap decimal TEXT nullable; quote_type; is_synthetic CHECK(0,1); provenance_json; PRIMARY KEY(revision_id,cp_code,structure_key); composite FKs to response and structure |
| revision_benchmarks | revision_id; structure_key; corresponding decimal fields, valuation_at, bop_id nullable; provenance_json; PRIMARY KEY(revision_id,structure_key); composite FK structure |
| revision_insights | revision_id; cp_code; score decimal TEXT; rationale; source_kind; source_session_id/revision_id nullable; rated_at/by nullable; provenance_json; PRIMARY KEY(revision_id,cp_code); source revision FK when known |
| import_batches | batch_id PK; preview_id UNIQUE FK; source_id FK; idempotency_key UNIQUE; request_hash; state CHECK(committed,rolled_back); result_json; actor; committed_at; rolled_back_at nullable |
| import_batch_items | batch_id FK; candidate_id; action CHECK(create,revision,no_change,skip); session_id nullable; prior_revision_id nullable; new_revision_id nullable; before_row_version/after_row_version nullable; reason; PRIMARY KEY(batch_id,candidate_id) |
| report_manifests | report_id PK; revision_selection_json; policy_version/config; calculation_version; application_build; scope_json; result_snapshot_json; template_version nullable; output_hash/path nullable; created_at |

Use composite foreign keys or triggers to ensure active/predecessor revision belongs to the same RFQ. Insert revision children and snapshot together, verify consistency before activation, and reject UPDATE/DELETE of frozen revision data with triggers. Snapshot JSON and normalized children are one immutable representation written together, not independently editable stores. Avoid delete cascades that erase revision evidence. Existing audit_events remains append-only through supported APIs; rollback is a new audit event.

`rfq_sessions` legacy data columns and old normalized tables become read-only migration evidence in Phase 4. New repository reads come only from revisions; do not dual-write a second editable copy. Update direct SQL tests/callers accordingly. Drop the old source_workbook/source_sheet unique matching constraint once import identity uses source/candidate mapping; filenames cannot remain canonical source identity.

## 7. Proposed API and UI contract

All routes below are new unless identified as legacy. Responses use `{code,message,findings,request_id}` for errors. A finding carries severity, candidate_id, field path, raw/normalized values, sheet/range, reason and allowed resolution. Escape filenames/cell text in HTML.

| Request | Contract |
|---|---|
| POST /api/workbook-sources | Bounded multipart `file`; server chooses path. 201 new source or 200 duplicate; returns source_id, hash, state, duplicate_of/import history |
| POST /api/import-previews | source_id, adapter_id optional; returns 201 preview with version, candidates, dependencies and findings |
| GET /api/import-previews/{id} | Returns staged snapshot and decision readiness; 410 expired, 404 unknown |
| POST /api/import-previews/{id}/decisions | expected_version, corrections with field path/new literal/reason, candidate actions and acknowledgements; increment version and recompute findings/diff; 409 stale |
| POST /api/import-batches | preview_id, expected_version, Idempotency-Key header; commit exactly the saved ready decisions; 201 committed, 200 exact replay, 409 stale/key reuse/conflict, 422 not ready |
| GET /api/import-batches/{id} | Counts per action, selected revisions, database status, output status and history links |
| GET /api/sessions/{id}/revisions | Revision metadata; historical retrieval must never activate it |
| POST /api/import-batches/{id}/rollback-preview | Dependency check and effects; returns batch/pointer row-version token |
| POST /api/import-batches/{id}/rollback | Token + idempotency key + reason; all-or-nothing compensating action, 409 dependencies changed |

Preview defaults: expires 24 hours after last correction, bounded to seven days from creation. No automatic import upon expiry. Correcting a committed preview is rejected; create another preview. Phase 3 displays confirmation summary but Commit remains unavailable until Phase 4.

Decision example:

```json
{"expected_version":3,"decisions":[{"candidate_id":"sheet1:rfq1","target_session_id":"20260906-01","expected_revision_id":"rev-2","expected_row_version":2,"action":"revision","reason":"Correct CP premium","acknowledged_findings":["removal-1"]}]}
```

Each candidate card shows source label, resolved local RFQ, date/time context, quote/benchmark counts, missing fields and status. Diff includes removals prominently, with full precision available and supplied vs derived markers. Before Commit, show exact creates/revisions/no-changes/skips. Avoid automatically switching the user's selected RFQ after import; offer Open imported RFQ. Rollback preview shows which records/reports are affected and why a conflict blocks action.

Existing mutation endpoints add `session_id`, `expected_revision_id`, `expected_row_version` and return the new tokens. Validate missing tokens after coordinated frontend/backend deployment rather than allowing old requests to bypass concurrency. Parse approval adds tokens to its existing binding. A CAS token is row_version, not just revision ID: deletion/restoration/rollback can produce the same active ID with a newer history (ABA problem).

## 8. Commit, retry, rollback and recovery algorithm

Commit: validate outside transaction; start `BEGIN IMMEDIATE`; look up idempotency key before stale checks; exact key/request replay returns stored success, different request returns 409. Verify preview state/version, all target row_versions and inherited-source dependencies. Allocate new RFQ IDs/sequences under the write lock, insert complete revisions and children, move pointers with CAS, record batch/items/audit and preview committed state, then commit. Any exception rolls back all these writes. No network, file copy or Excel calculation within the transaction. A failed attempt is an audit event in a separate short transaction after rollback; it cannot masquerade as a committed batch. An all-skip/no-change batch records decisions but adds zero revisions.

Snapshot consumers: read the complete selected RFQ/pointer/Insight set within one read transaction, then calculate outside it on immutable payloads. Record the selection and computed result in a report manifest before publishing. A historical report serves the stored result; recomputation needs matching policy/build or is explicitly labelled current-policy recomputation. Reject two revisions of the same RFQ in one aggregate selection.

Output status is independent (`pending`, `succeeded`, `failed`). A post-commit workbook lock leaves batch committed and exposes Retry export; it never triggers reimport. Output attempts reference a frozen report selection, not whatever is active at retry time.

Rollback: preview all batch-created/revised sessions; require current row_versions and active IDs to equal the recorded post-import state and no live inherited-revision dependency from later work. In one transaction restore predecessor pointers; tombstone newly created RFQs; increment every affected row_version; mark batch rolled_back and append audit. Preserve revisions, sources and report manifests. Reports referencing reversed revisions remain historical artifacts and show a later reversal notice via audit metadata. If a dependent RFQ exists, block automatic rollback even if current active pointer is unchanged. No partial or cascading rollback. Replay returns the previous rollback result.

Upload recovery: reserve receiving row/storage key, stream bounded bytes to a temporary file, validate hash/package, atomically rename into immutable storage, then mark ready. On duplicate hash, reuse existing ready source and log attempt; reconcile the temporary file. Startup recovery marks missing-file ready sources failed and verifies receiving files before promoting; unmatched temporary files are quarantined/cleaned under a documented retention rule, never counted as RFQs. Disk failure does not change active data. No automatic deletion of ready evidence is in scope.

## 9. Migration and phased compatibility

1. Phase 2 adds registry/staging tables only. Existing business tables and reader route remain operational. Source snapshot registration is explicit and idempotent; a current workbook snapshot is not proof of which historical file produced existing data.
2. Before Phase 4, stop writes and take a consistent SQLite backup (backup API or stopped service, not an unsafe live copy omitting WAL), plus workbook/JSON backups and hashes. Run migration rehearsal on copies and capture the parity matrix below.
3. Preflight schema version, duplicate date/sequence keys, orphan rows, malformed JSON and divergent normalized/JSON representations. Report and stop on unresolvable inconsistencies; never silently discard a quote. Match the current read semantics when assembling a baseline, retaining contradictory legacy evidence for review.
4. In a single migration transaction, create revision schema; create baseline revision 1 for every RFQ including soft-deleted RFQs. Active RFQs point to baseline with row_version 1; deleted RFQs keep null active pointer. Preserve ID/date/sequence, quotes, missing values, synthetic flags and existing Insight provenance. Mark origin baseline and source_id null unless a verified historical source exists. Retain legacy filenames as unverified provenance. Do not reparse a workbook or infer missing timestamps during migration.
5. Check counts, FK integrity, full snapshot equivalence and analytics parity. Set schema metadata only on success; fail atomically otherwise. Migration is idempotent and must not generate second baseline revisions.
6. Activate revision repository and all mutation routes together. Legacy HTTP import becomes a staging/preview response at Phase 4; it cannot update active rows directly even though full UI cutover occurs in Phase 7. Old direct mutator APIs fail explicitly or route through the revision service. Legacy JSON auto-import is disabled; explicit recovery uses reviewed staging. JSON backups may still be emitted after commit as non-authoritative materialized snapshots with revision metadata.
7. Startup performs version checks; it must not run old data-cleanup migrations against frozen history. Older application builds must refuse a newer schema. Recovery before new writes may restore the backup and matching application build. After new writes, use forward repair or export/reconcile newer revisions before any restore; a downgrade is not a lossless rollback.

Future new imports use nulls for absent timestamps and validated fields; baseline migration preserves historical stored values. These intentional differences must be shown separately from migration parity failures.

## 10. Fixture and acceptance matrix

The companion [contract cases](workbook-import-phase-1-cases.json) contain synthetic concrete business payloads and expected decisions; they are not live CP data. They are design fixtures, not evidence that the future importer passes. Existing test fixtures cover known workbook layout and golden business results; extend those in implementation rather than maintaining a second production workbook copy in this phase.

| ID | Input / operation | Required expected result | Implement in |
|---|---|---|---|
| A01 | Same bytes uploaded twice, second filename changed | Same source, two audited attempts, zero implicit RFQs | 2 |
| A02 | Equivalent decimals/order, linked current target | No change, zero revisions/wins/response increments | 3-4 |
| A03 | Same date/RFQ label, different context | Unresolved collision; explicit distinct creates next unused sequence | 3-4 |
| A04 | Linked incoming snapshot omits CP quote | Removal diff + acknowledgement; new revision, predecessor retained | 3-4 |
| A05 | Arrival absent | Null, no response observation, missing-pillar policy preserved | 2-4 |
| A06 | Two candidates target one existing RFQ | Block until one excluded, never merge | 3-4 |
| A07 | Failure inserting second selected RFQ | Zero new revisions/pointer changes/batch success | 4 |
| A08 | Identical commit replay / same key different body | Original result / 409 respectively | 4 |
| A09 | CP edit or Insight edit after preview | 409 stale; old preview cannot replace newer work | 4 |
| A10 | Revision 2 then 3; rollback batch introducing 2 | Block; revision 3 remains active | 5 |
| A11 | Rollback revision 2 with no subsequent work | Restore 1, increment row_version, preserve both and audit | 5 |
| A12 | Pointer returns to old ID after rollback | Old token still stale because row_version changed | 4-5 |
| A13 | New imported RFQ has inherited Insight; source later changes | Frozen score unchanged; rollback source batch blocked if dependency exists | 4-5 |
| A14 | Summary-only workbook or copied metadata on summary | Zero RFQ observations; explanatory preview | 6 |
| A15 | Missing formula cache / cached value acknowledged | Block field / import reviewed cached literal with provenance | 2-3 |
| A16 | Time 0 / 23:59 to 00:01 without dates | Midnight preserved / confirmed next-day = 120 seconds | 2-3 |
| A17 | 03/04/26 or cell/name date conflict | Explicit date correction/locale acknowledgement required | 3,6 |
| A18 | New source removed after import; approved template present | Analytics/export still work from selected DB revisions | 7 |
| A19 | Two RFQs in one sheet with missing boundary | Block ambiguity; no combined RFQ | 6 |
| A20 | Locked export after successful commit | Batch committed; retry output only against frozen selection | 4,7 |
| A21 | Deleted historical session and legacy JSON exist | Migration preserves tombstone; restart does not resurrect it | 4 |
| A22 | One revision selected twice or two revisions of one RFQ | Deduplicate identical selection / reject conflicting selection | 4 |
| A23 | Phase 2 extraction constructor and invocation | No writes outside staging/source/audit; business state unchanged | 2 |
| A24 | Exact data matches historical revision, current differs | Proposed revision/reversion, not current No change | 3-4 |
| A25 | Upload interrupted before/after rename | Recover or fail source deterministically; no RFQ changes | 2 |
| A26 | Price difference inside tie tolerance but not exact | May share win, but still a content change | 3-4 |

Before/after parity gates on a migrated database copy:

| Dimension | Before baseline | Expected after baseline / revision |
|---|---|---|
| Sessions | Active + deleted IDs/date/sequence | Identical; revisions do not create extra sessions |
| Quote/benchmark values | Stored canonical payloads, source and synthetic flags | Identical baseline; full-precision differences only when explicitly revised |
| Daily golden fixture | Existing Aug 11 test: MSCG first, TOTSA 6 wins, SUMI 2 | Same results, including provisional Insight status |
| Cumulative selection | Monthly, YTD/custom and selected IDs | Same observations/weights/coverage with active baseline revisions |
| Insight | Existing score/rationale/source and inheritance behavior | Frozen baseline; new writes append, no historical propagation |
| UI IDs/sort | Stable selector IDs and backend metric ranks | Existing shape plus tokens; no revision-count inflation |
| Excel | Canonical-engine Live_Summary values | Same business metrics for same selected snapshots |
| Missing timestamps | Historical stored values vs newly missing input | Baseline preserved; new missing input remains null, documented correction |
| JSON recovery | Existing legacy import behavior | Intentional change: explicit staged recovery only after migration |

Existing regression anchors: test_database.py, test_session_manager.py, test_excel_reader.py, test_excel_sync_ingest_e2e.py, test_analytics_engine.py, test_explicit_pairs.py, test_insight_api.py, test_monthly_excel_export.py, test_ranking_ui.py. The in-place restore expectations in test_excel_reader.py intentionally change at Phase 4; retain a test demonstrating the new non-resurrection behavior rather than deleting coverage.

## 11. Decisions for checkpoint review

Engineering contracts above are ready to implement. Business defaults below are proposed explicitly and must be accepted or adjusted before their dependent behavior ships:

| Decision | Proposed default | Dependency |
|---|---|---|
| D1 | Known-template absent context requires acknowledgement of Brent APO/Indicative/USD per bbl/Kuala Lumpur | Phase 2 preview |
| D2 | Two-digit years mean 2000-2099; ambiguous numeric dates require confirmation | Phase 2-3 |
| D3 | Existing RFQ Insight carried forward; new imports propose latest-prior frozen inheritance | Phase 3-4 |
| D4 | Missing CP strike/context comparability is review-required, not a new automatic ranking exclusion | Phase 3-4 |
| D5 | Numeric formula caches require acknowledgement; external formulas blocked until literal correction | Phase 2-3 |

These are visible defaults, not claims of business approval. No unresolved engineering choice blocks registry/extraction scaffolding once the Phase 1 checkpoint is accepted. No production migration SQL, upload endpoint or revision engine is delivered in Phase 1.

## 12. Phase 1 verification evidence

Verified on 2026-09-06:

- Parsed the synthetic fixture JSON, checked unique case IDs, and successfully applied all 10 case patches to independent copies of the base snapshot.
- Checked exact Decimal equivalence vs a small real premium change and the three-quote result of the removal example.
- Adapted A05/A16 to the existing pure analytics engine: missing ANZ arrival remained null, the cumulative missing-time example retained four quotes with one response observation, and confirmed midnight rollover produced 120 seconds.
- Read-only AST inspection identified 10 HTTP handlers directly calling business persistence methods; every one is included in the mutation inventory. Additional constructor, repository, selection, extraction and output paths were reviewed separately.
- Ran `python -B -m unittest discover -s tests` against a temporary copy of current source, tests, fixtures and workbook: **91 tests passed**. Used the bundled Python runtime because the WindowsApps Python alias is not executable in this tool environment. Temporary log: `C:/Users/soleh/AppData/Local/Temp/rfq-phase1-25770ab3735a42b28aef928112fbac5c/phase1-tests.log` (ephemeral local evidence, not a repository dependency).
- `git diff --check` passed. Companion document links resolve.

These checks establish design-fixture consistency and the current regression baseline. They do not execute the proposed migration, fingerprint implementation, upload, commit, or rollback APIs; those acceptance cases remain assigned to later phases. No operational DB/workbook was migrated or edited. Production code and existing tests are unchanged by this phase.
