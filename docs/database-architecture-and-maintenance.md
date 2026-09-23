# Database architecture and maintenance

## Current source of truth

SQLite is the operational source of truth on the active operator laptop. The
database is copied through the SQLite backup API into a checksum-verified
OneDrive snapshot for handover. JSON files are compatibility evidence; Excel
is a reporting/export artefact and the workbook recovery importer is disabled
for normal Front Office work.

The current model is a single-writer design. It is suitable for one active
operator plus read-only users, but it is not a concurrent multi-user database.
If users must create RFQs at the same time, the repository should later move to
a centrally hosted PostgreSQL/Dataverse service with authentication and row
locking; placing SQLite in a shared OneDrive folder would create split-brain
and last-writer-wins risk.

## Counterparty directory and historical classification

Counterparties are managed through Settings → Manage Counterparties. The
directory is an append-only, effective-dated history rather than a
delete-and-reseed list. Deactivating a CP excludes it from new RFQs, while its
identity, quotes, comparisons and Excel evidence remain available for prior
RFQs. Reactivation uses the same stable code.

Each RFQ revision stores a `counterparty_snapshot`. Analytics and exports use
that snapshot for the RFQ date; they do not look up today's category and
rewrite old results. A CP can therefore be ISDA in one period and Non-ISDA in
another. Aggregates spanning both periods are labelled `Mixed`, rather than
silently using the latest directory value.

The legacy fifteen-row workbook layout remains a compatibility presentation
layout. Each exported RFQ also has a `Quotes_YYYYMMDD_N` evidence sheet with
the complete panel, captured category and quote provenance, so adding a CP
cannot silently drop its data. Existing legacy sheets retain their historical
CP rows, including a retired CP such as MERC.

The schema-8 migration seeds a baseline from the existing directory and
records the known panel removal decision. It cannot recover category changes
that were never stored historically; those legacy baselines are marked as
inferred migration baselines rather than reconstructed facts.

## Data layers

| Layer | Current role | Retention rule |
|---|---|---|
| `rfq_sessions` | Session identity and active revision pointer | Keep; soft-delete only through the application |
| `rfq_revisions` and `revision_*` | Immutable operational snapshot and normalized evidence | Keep; this is the analytics source |
| `audit_events` | Append-only action history | Keep; do not purge as feature cleanup |
| `report_manifests` | Frozen report selection/result evidence | Keep; historical reports must remain reproducible |
| `counterparties`, legacy quote/response/benchmark tables | Compatibility reads and migration evidence | Keep until a planned migration removes every reader |
| `workbook_sources`, `import_previews`, `import_batches` | Controlled recovery importer staging | Do not use in normal FO flow; clean only uncommitted unreferenced staging |

### Schema 9: flexible-structure foundation

The updated repository migrates schema 8 to 9 on initialisation. This is an
additive foundation, not activation of the new RFQ workflow. Five immutable
revision-child tables retain the v2 contract, delivery periods, exact structures,
CP quotes and benchmarks: `revision_contracts`, `revision_delivery_periods`,
`revision_exact_structures`, `revision_exact_quotes` and
`revision_exact_benchmarks`. Financial values use exact decimal text; the
structure's month schedule and exact strikes distinguish equal-width spreads.
Foreign keys, uniqueness checks and revision-seal triggers protect these rows.

The migration takes a validated SQLite backup, including committed WAL data,
under `migration-backups/schema-8-flexible-<id>.db` beside the local database,
before transactional DDL. It never rewrites old snapshots, hashes or quote
rows. Existing reads remain unchanged; a separate versioned read adapter exposes
legacy terms as unverified instead of guessing missing strikes or leg prices.
Normal UI callers remain on the legacy workflow; v2 repository operations need
an explicit internal opt-in until the later phases are ready.

Upgrade all laptops before handing over schema-9 snapshots. Updated OneDrive
transport rejects unsupported schemas and manifest/database version mismatch;
already distributed older launchers do not gain that protection automatically.
Recovery uses a validated pre-migration backup, not destructive down-migration.
Stop database users and retain the current image before a restore: restoring an
older backup would otherwise omit subsequent writes. The development tests use
temporary databases and do not migrate the operational database.

See [Phase 1 evidence and deployment limits](flexible-rfq-structures-phased-plan.md#10-phase-1-implementation-and-verification--24-september-2026)
for the test scope and remaining rollout gates.

The retired Desktop API and pasted BOP-identifier workflow is no longer an
active UI path. Its old endpoint returns `410 Gone`, and the current Bloomberg
path is attended OVML screen capture or manual benchmark entry. Nullable
`bop_id` fields may still exist inside historical JSON/revision evidence; they
are compatibility/provenance fields, not active user input, so dropping them
would damage old evidence without improving current analytics.

## Cleanup completed in the project database

The maintenance audit verified:

- SQLite integrity: `ok`.
- Foreign-key errors: none.
- Invalid active revision pointers: none.
- Seven uncommitted import previews had no committed batch or revision link.
- All five workbook sources remain referenced by RFQ history and were kept.
- The seven abandoned previews were removed from `data/rfq_platform.db`.
- A pre-cleanup SQLite backup and JSON maintenance report were written under
  `exports/maintenance-backups/20260915` and `exports/maintenance-reports`.
- Protected data fingerprints were unchanged after cleanup.

The separate per-user runtime database under `%LOCALAPPDATA%` has the same
seven staging candidates, but it is intentionally not merged with the project
database. A runtime database must be cleaned on that laptop with the same
backup-first command when elevated filesystem access is available.

## Why the project and runtime counts differ

The repository database and a local runtime database are different snapshots.
For example, one can contain the seeded/dummy history while another contains
only the restored 15-session operational snapshot. A download or checkout does
not merge those histories. The operator must restore the intended OneDrive
snapshot during startup, and a viewer must open the snapshot replica.

Do not solve this by deleting the extra sessions blindly. First identify the
authoritative snapshot and preserve historical RFQ evidence; otherwise the
dashboard and audit reports can become irreproducible.

## Safe maintenance command

Audit only:

```powershell
python scripts/database_maintenance.py --database data/rfq_platform.db
```

Cleanup is explicit and requires a separate backup directory:

```powershell
python scripts/database_maintenance.py `
  --database data/rfq_platform.db `
  --cleanup-staging `
  --backup-dir exports/maintenance-backups/20260915 `
  --report exports/maintenance-reports/staging-cleanup.json
```

The command refuses to proceed when integrity, foreign keys, or active
revision pointers are invalid. It never removes RFQ history, and it refuses to
overwrite a report file.
