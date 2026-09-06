# RFQ Workbook Upload and Import Framework

Status: All phases (1 through 7) complete.
Updated: 6 September 2026.

## Objective

Replace the single configured workbook import with a controlled workflow that accepts supported workbooks, explains extracted data, detects conflicts, and commits auditable RFQ revisions. Preserve the existing RFQ review, analytics, and Excel reporting workflows during migration.

Database records are the source of truth for business data. Uploaded workbooks are immutable evidence. Export templates are separately versioned layout assets; generated workbooks are outputs.

## Delivery agreement

- Implement one phase at a time, in order. Do not start implementation merely because this plan exists.
- Complete the phase's code, applicable migration, meaningful tests, and acceptance criteria before reporting completion.
- Stop at each completed phase and wait for the user's instruction to proceed. An explicit instruction covering multiple phases takes precedence.
- Do not leave incomplete changes behind a declaration that a phase is complete. Report blockers and failed checks honestly.
- Preserve unrelated changes and operational data. Test migrations and import/export against temporary copies.
- Record each phase's evidence and decisions in the progress table below.

## Verified starting point

The current implementation already has SQLite persistence, audit events, soft deletion, multiple RFQs per date, and import-target resolution using source workbook/sheet and RFQ identity. Do not describe duplicate checks or audit history as wholly absent.

Remaining limitations:

- The HTTP import route uses a hardcoded default workbook; worksheet discovery primarily uses a naming pattern and extraction assumes the known layout.
- Extraction and persistence are coupled; sheets are saved individually, allowing partial imports if a later sheet fails.
- Existing sessions are updated in place; normalized benchmarks and responses are replaced during save.
- There is no upload registry, staged preview, immutable RFQ revision model, batch-wide commit, or dependency-aware rollback.
- Missing timestamps can receive plausible default times, affecting responsiveness calculations.
- The current export template and mutable master workbook share a role that must be separated.

Primary integration points: excel_reader.py, database.py, session_manager.py, analytics_engine.py, excel_writer.py, web_app.py, and web/.

## Non-negotiable data contracts

### Identity and duplicate handling

- Give each RFQ a stable internal identity. Preserve existing session IDs as compatibility identifiers during migration.
- Date and RFQ sequence are display/business identifiers, not sufficient evidence for automatic cross-workbook linking.
- Distinguish a new RFQ, an unchanged existing RFQ, and a proposed revision of an existing RFQ.
- A possible identity collision requires the user to confirm the target RFQ or explicitly declare a distinct exercise. Never silently link unrelated RFQs.
- An unchanged normalized business payload is a no-op, not a new revision. Re-uploading or renaming identical content must not duplicate activity.
- For a confirmed existing RFQ, allow Skip or Create Revision. No automatic merge or in-place overwrite.
- A revision is a complete proposed snapshot. Missing incoming records must be shown as removals; do not silently retain or erase them.
- Use a canonical, versioned fingerprint specification. Include relevant values and missing-value states; exclude incidental filenames, upload times, and generated IDs.
- Exact file hashes identify identical bytes. Semantic fingerprints identify equivalent normalized RFQ contents. They serve different purposes.

### Revision model and analytical correctness

- One RFQ has at most one active revision; inactive or rolled-back revisions do not add RFQ participation, quotes, wins, or response observations.
- Quotes and benchmarks belong to a revision and a structure. A structure includes explicit tenor and band fields, not only a flattened key string.
- Preserve commodity, instrument, delivery-period, currency, unit, actual-strike, valuation-time, and quote-origin context where supplied. Document supported defaults and mark their provenance.
- Tenor/band identifies a structure only within the supported instrument context. Conflicting or unsupported contexts require review or rejection.
- Preserve raw values, normalized values, and workbook/sheet/cell-range provenance for imported fields and user corrections.
- Missing time stays null; never invent an arrival, sent, or benchmark time. Define date, timezone, midnight rollover, and missing-metric behavior explicitly.
- Distinguish supplied, synthetic, and formula-derived values. Do not execute uploaded formulas or external links. Flag missing or unverified formula caches.
- Imported summary worksheets are reference material, not additional quote observations. Recompute official results through the canonical analytics engine.
- Freeze the Insight snapshot/provenance used by a revision. An import without Insight values must not silently reset existing ratings.
- Record calculation-policy version and revision selection for reproducible reports. Label current-data recomputation separately from a historical snapshot.
- Normal UI saves, CP approvals, benchmark edits, Insight updates, and legacy import paths must not mutate a frozen revision. Define their transition into the revision model before enabling it.

### Staging and validation

- Registry, staging, and audit writes are allowed before confirmation. Active business records must remain unchanged until Commit.
- Container failures block extraction: invalid/corrupt packages, unsupported encryption, or exceeded configured resource limits.
- Content failures appear in preview: ambiguous dates, unknown sheets, missing fields, inconsistent units, or conflicting structures. Block only affected candidates; the user may explicitly exclude them.
- Metadata is evidence, not unquestionable authority. Check metadata against content and surface disagreement.
- Confidence is an explained heuristic unless calibrated. Show reasons and source locations, not an unsupported probability claim.
- Snapshot the preview and its corrections. At commit, revalidate the staged version and target active revisions. A stale preview requires renewed review.

### Storage, transactions, and audit

- Store uploads under generated internal names with original filename, content hash, byte size, actor, and timestamp. Never modify source files in place.
- Treat upload storage and SQLite commit as separate operations; recover failed/incomplete uploads and orphaned files through explicit lifecycle states.
- Enforce configured file size, decompressed size, archive member count, and extraction limits. Do not trust client paths or extensions alone.
- Commit all user-selected eligible sessions in one database transaction. Persist revisions, active pointers, batch items, and commit audit events atomically.
- Use a commit idempotency key. Retrying a successful request must return the existing result, not create another batch.
- Export/sync happens after commit. Its failure must not imply the database import failed or cause an import retry to duplicate records.
- Audit upload, validation, preview creation/correction, decisions, commit, and rollback. Log meaningful actions rather than every preview redraw.
- Application audit events are append-only. Do not claim tamper-proof storage against a local database administrator.
- Use authenticated actor identity if available; otherwise explicitly label the actor as a local operator, not a verified user.

## Proposed conceptual entities

Finalize names and migrations in Phase 1; avoid creating unused tables merely to match this list.

| Entity | Purpose / minimum information |
|---|---|
| workbook_sources | Immutable file ID, original filename, hash, size, storage key, actor, timestamp, lifecycle/error details; optional explicit parent source |
| import_previews | Source ID, parser/schema version, staging version, extracted candidates, corrections, validation findings, expiry |
| rfq_sessions | Stable RFQ identity, business context, compatibility ID, active revision pointer |
| rfq_revisions | RFQ ID, revision number, predecessor, normalized fingerprint, provenance, creator/reason, source/batch reference |
| revision structures/quotes/benchmarks/Insight | Complete revision-owned business snapshot; enforce structure and CP uniqueness |
| import_batches and batch_items | Source/preview IDs, idempotency key, decisions, prior/new active revision IDs, counts, actor, timestamps, outcome |
| audit_events | Append-only action history, extending existing infrastructure |
| report snapshots/manifests | Selected revision IDs, policy version, scope, output provenance |

Keep file lifecycle separate from batch status: one source can have several previews or import attempts. Do not force the existing workbook to numeric registry ID 1.

## Phase 1 - Domain contracts and migration design

Scope:

- Inspect current reader, writer, repository, all business mutation routes, analytics, and tests.
- Finalize RFQ identity, explicit conflict resolution, fingerprinting, complete-snapshot semantics, Insight policy, and active revision rules.
- Specify validation severity, supported date/year conventions, formula policy, and instrument/unit assumptions.
- Design backward-compatible schema changes and how legacy JSON, session IDs, UI writes, and existing imports transition.
- Define how current RFQs become baseline revisions without fabricating source provenance or ratings.
- Assemble representative fixtures and a before/after parity matrix.

Acceptance:

- A checked-in design specifies fields, constraints, API/UI contracts, migration/recovery behavior, and exact test cases.
- Examples cover same-date distinct RFQs, identical re-upload, partial incoming snapshots, missing time, and later edits after import.
- No operational database/workbook changes. Record unresolved business decisions before dependent implementation.

Checkpoint: approve the contracts before schema implementation.

## Phase 2 - Immutable uploads and staged extraction for the known template

Scope:

- Implement registry, upload endpoint, storage lifecycle, resource validation, and staging.
- Register a snapshot of the existing workbook idempotently; do not modify the original or activate imported records.
- Refactor known-layout extraction into a function/service that returns candidates without constructing a writing SessionManager or saving RFQs.
- Preserve explicit pairs, field provenance, formula indicators, and null timestamps.
- Add a minimal upload/result surface. Keep the legacy workflow available during this phase.

Acceptance:

- Valid supported files produce inspectable staged candidates with source locations.
- Corrupt, encrypted, renamed non-XLSX, and oversized inputs fail clearly; content issues produce actionable findings.
- Repeated registration/upload does not create duplicate business records.
- Extraction cannot modify active RFQs, the master workbook, or source files, including constructor/import side effects.

Checkpoint: review extracted fixtures and validation behavior.

## Phase 3 - Preview and conflict decisions

Scope:

- Build Upload -> Review extraction -> Resolve conflicts -> Confirm screens.
- Show worksheet classification evidence, candidate RFQs, coverage, missing data, and source cell/range details.
- Show added, changed, and removed values side by side; distinguish blank, zero, missing, and synthetic values.
- Support correction, exclusion, explicit identity resolution, Skip, and Create Revision decisions.
- Bind decisions to a versioned preview and observed active revision IDs. Until Phase 4 introduces revision persistence, bind to complete legacy-record tokens; replace/augment those tokens at atomic commit, as documented in the Phase 3 delivery.

Acceptance:

- Unsupported/ambiguous content cannot silently become an approved import.
- Unchanged candidates show No change; changed candidates show the complete impact.
- All review actions remain staged and audited; this phase does not commit active business data.
- Labels, focus behavior, keyboard access, and error placement make decisions unambiguous.

Checkpoint: review the workflow with representative conflict examples.

## Phase 4 - Revision persistence and atomic import

Scope:

- Implement the approved migration and baseline revisions using database copies first.
- Wire all mutation paths to preserve frozen revisions; prevent the legacy route from bypassing revision rules.
- Implement batch commit, uniqueness constraints, idempotency, stale-preview checks, and active revision transitions.
- Make session readers and analytics consume active revision snapshots. Preserve historical report selection/provenance.
- Separate post-commit output generation from import success; return explicit database and export outcomes.

Acceptance:

- Injected failure on a later selected session leaves no partial active-business import.
- Retried requests and identical imports do not add revisions or change counts.
- A new revision replaces one analytical contribution; old revisions remain inspectable.
- Stale previews cannot replace newer work. Dashboard and exported business metrics agree for selected revisions.
- Current create/edit/approve/Insight workflows continue to work without changing frozen history.
- Missing times never become invented response observations. Migration preserves baseline results except documented intentional corrections.

Checkpoint: verify the complete supported-template workflow before broadening formats.

## Phase 5 - History and dependency-aware rollback

Scope:

- Expose batch history, revision comparisons, actors, reasons, and source provenance.
- Implement rollback preview and an atomic compensating action; retain source and revision evidence.
- Restore prior active pointers only when current pointers still match the revisions introduced by that batch.
- Deactivate newly created RFQs only if there are no intervening changes/dependencies requiring review.
- Block automatic rollback on later edits/revisions; show exact conflicts. Do not implement an implicit cascading rollback.
- Mark affected report manifests and offer regeneration without rewriting previously issued artifacts.

Acceptance:

- A clean rollback restores the prior analytical selection and logs a new event.
- Batch A rollback cannot erase Batch B revisions or subsequent manual work.
- Repeated rollback is idempotent; partial reversal is not reported as success.
- History remains accessible after reversal; source deletion is not part of rollback.

Checkpoint: review both safe and blocked rollback cases.

## Phase 6 - Classification and additional supported layouts

Scope:

- Add versioned layout adapters, checking metadata, content, and worksheet names together.
- Support realistic date separators and two/four-digit years under the Phase 1 date policy; ambiguous dates require confirmation.
- Recognize monthly, quarterly, YTD, and live-summary sheets without treating them as RFQ observations.
- Extract multiple RFQs from one worksheet only when session boundaries can be established; otherwise request mapping or reject that candidate.
- Keep unsupported layouts visible and explain what information is missing. Do not promise arbitrary Excel compatibility.
- Keep quarter preset logic independent of workbook classification.

Acceptance:

- Fixtures cover renamed sheets, copied/stale metadata, conflicting dates, multiple RFQs, unknown layouts, and summary-only workbooks.
- No inferred RFQ silently combines separate exercises or double-counts summary rows.
- Parser/adapter version and classification evidence are retained with the preview and import.

Checkpoint: approve the supported-layout matrix.

## Phase 7 - Export separation and cutover

Scope:

- Separate immutable source storage, a clean versioned export template, and generated output/master destinations.
- Export business values exclusively from explicitly selected database revisions; template files may supply layout only.
- Include revision/policy provenance in output metadata. Never carry unrelated historical business sheets from an uploaded source.
- Route the former master-import entry point into the new preview workflow, then retire the bypass after parity checks.
- Preserve a documented configuration for export destinations rather than conflating them with an import source.
- Document backup, interrupted-upload recovery, failed-export retry, operator workflow, and supported limitations.

Acceptance:

- Changing or removing the original imported workbook does not change DB-derived analytics or prevent export with the approved template.
- Exports cannot mutate source evidence or contain unrelated source business data.
- One supported import path remains; its errors, decisions, batch result, history, and rollback are accessible to operators.
- Known-template round trips and selected-revision dashboard/export parity pass.

Checkpoint: confirm cutover readiness with evidence before retiring the old path.

## Non-goals

- Automatic quote merging, silent cross-workbook linking, or in-place revision replacement.
- Arbitrary spreadsheet interpretation, uploaded macro/formula execution, or bypassing document protection policies.
- New ranking weights, new quarter-preset rules, or full physical-exposure/hedge-position management.
- Cloud hosting, enterprise authentication, or a database-platform migration solely for this feature.
- Cosmetic redesign unrelated to clear import/review decisions.

## Progress and next action

| Phase | Status | Evidence / decisions |
|---|---|---|
| 1. Contracts and migration design | Complete - checkpoint review | [Design](../../../docs/workbook-import-phase-1-design.md), [10 synthetic cases](../../../docs/workbook-import-phase-1-cases.json); 26 acceptance scenarios; 91 existing unittest tests passed in a temporary copy. Proposed defaults D1-D5 are explicit, not yet business-approved. |
| 2. Upload and staging | Complete | [Phase 2 delivery and verification](../../../docs/workbook-import-phase-2.md); 109 unittest tests passed; browser snapshot and synthetic upload verified. |
| 3. Preview and conflicts | Complete | [Phase 3 delivery and verification](../../../docs/workbook-import-phase-3.md); 120 unittest tests passed; browser correction, acknowledgement, confirmation and existing-RFQ diff verified. All decisions remain staged. |
| 4. Atomic revision import | Complete | [Phase 4 delivery and verification](../../../docs/workbook-import-phase-4.md); 131 unittest tests passed; schema-7 immutable revision migration, concurrency guards on legacy mutations, atomic staged commit with idempotency, and frozen revision batch export verified. |
| 5. History and rollback | Complete | [Phase 5 delivery and verification](../../../docs/workbook-import-phase-5.md); 164 unit tests passed (including 9 Phase 5 acceptance tests); revision timeline inspection, compensating atomic rollback, non-cascading conflict guards, idempotency replay, and stale report tagging verified. |
| 6. Additional layouts | Complete | [Phase 6 delivery and verification](../../../docs/workbook-import-phase-6.md); 174 platform tests passed (including 10 Phase 6 classification & layout tests); modular versioned adapters (Standard, Flexible, Multi-RFQ, Reference), separator normalization, 2-digit year disclosure, numeric date ambiguity detection, disjoint multi-RFQ extraction, overlap rejection (`RFQ_BOUNDARY_UNKNOWN`), and zero-candidate reference sheet handling verified. |
| 7. Export separation and cutover | Complete | [Phase 7 delivery and verification](../../../docs/workbook-import-phase-7.md); 182 platform tests passed (including 8 Phase 7 export cutover tests); clean versioned export template (`templates/export_template_v1.xlsx`) with 0 historical business sheets, unrelated sheet pruning on export, OOXML Dublin Core revision provenance metadata, source deletion decoupling, batch retry idempotency, direct ingest retirement, env var destination configuration, and master-import preview routing verified. |

At each checkpoint report: what changed, acceptance-test evidence, migration/data impact, remaining limitations, and the next phase. Update this table without marking unverified work complete.

Next action: Framework delivery complete. All phases 1 through 7 implemented, verified, documented, and fully integrated with 182 passing regression tests.
