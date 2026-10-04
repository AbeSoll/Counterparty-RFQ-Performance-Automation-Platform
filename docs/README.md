# Documentation map

This folder contains the current operating and design references for the RFQ
platform. The application database is SQLite on the active operator laptop;
OneDrive carries checksum-verified snapshots for handover, and Excel is a
sync/export and review artefact.

## Current operating guides

- [OneDrive local single-writer mode](onedrive-local-mode.md) — startup modes,
  operator handover, viewer mode, snapshot recovery, and operating limits.
- [Bloomberg screen automation guide](bloomberg-screen-automation-guide.md) —
  attended cursor automation, calibration, result naming, review, and import.
- [Bloomberg BOP integration phased plan](bloomberg-bop-integration-phased-plan.md)
  — two-leg API/Excel check, shared direct-price preview, local mapping setup and live activation gates.
- [Parser response governance](parser-response-governance-implementation-plan.md)
  — accepted quote states, strike checks, ambiguity, and review policy.

## Current system and data references

- [Flexible RFQ tenors and multi-structure phased plan](flexible-rfq-structures-phased-plan.md) — **Phase 1 domain/storage foundation**; exact-strike identity, schema-9 migration, compatibility tests and phased delivery gates. New-mode UI remains disabled; business validation and later workflow phases are pending.
- [System and Bloomberg flowcharts](system-and-bloomberg-flowcharts.md) — direct
  use-flow diagrams for the application, database, and Bloomberg bot.
- [Database architecture and maintenance](database-architecture-and-maintenance.md)
  — source of truth, snapshot layers, safe maintenance, and retained history.
- [Dashboard analytics governance](dashboard-analytics-governance.md) — metric
  definitions, eligibility, weighting, box plots, pairwise comparisons, and UI
  interpretation rules.
- [Clean architecture](clean-architecture.md) — code boundaries and migration
  rules.
- [Requirements validation R1–R5](requirements-validation-r1-r5.md) — compact
  requirements and acceptance reference.

## Documentation policy

The normal Front Office workflow does not upload or ingest historical workbooks.
Retired workbook-import plans, old BLPAPI/BOP setup notes, dated response samples,
large handover transcripts, and superseded dashboard drafts are not maintained in
this folder. Compatibility code or historical database rows are separate from
the documentation set and are not removed by this cleanup.
