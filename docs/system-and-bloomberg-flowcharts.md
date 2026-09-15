# Current system flowcharts

These diagrams continue the corrected use-case diagram. They describe the
current implementation only; the use-case diagram itself is not changed here.

## 1. RFQ platform system flow

```mermaid
flowchart TD
    FO[Front Office operator] --> UI[Local RFQ web dashboard]
    Viewer[Read-only user] --> UI
    UI --> Role{Operating mode}

    Role -->|Operator| Create[Create or select RFQ session]
    Role -->|Operator| Parse[Paste and parse CP response]
    Role -->|Operator| Review[Review and approve CP quote]
    Role -->|Viewer| Read[Read current snapshot and analytics]

    Create --> SQLite[(Local SQLite operational database)]
    Parse --> SQLite
    Review --> SQLite
    SQLite --> Revision[Immutable RFQ revision and audit trail]
    Revision --> Analytics[Live comparison and Executive Analytics]
    Revision --> Export[Excel sync/export]
    Revision --> Snapshot[Checksum-verified OneDrive snapshot]
    Snapshot --> Handover[Next operator laptop restores snapshot]
    Handover --> SQLite

    Import[Workbook recovery importer] -. disabled in normal FO workflow .-> SQLite
    JSON[Legacy JSON backup] -. compatibility evidence only .-> SQLite
```

Operational rule: only one laptop is the active writer. Other laptops use
Viewer Mode, or take over explicitly after the current writer stops and the
OneDrive snapshot is fully synced. OneDrive is a handover/snapshot channel,
not a concurrent SQLite merge engine.

## 2. Bloomberg benchmark automation flow

```mermaid
flowchart TD
    Start[Operator opens Bloomberg tab] --> Ready[Confirm Bloomberg is logged in and<br/>OVML is visible and calibrated]
    Ready --> Consent{Desktop confirmation checked?}
    Consent -->|No| Block[Keep Run disabled and explain requirement]
    Consent -->|Yes| Context[Server captures current RFQ,<br/>revision and exact tenor-band pairs]
    Context --> Countdown[Five-second countdown]
    Countdown --> Lock[Acquire one desktop-capture lock]
    Lock --> Capture[Bot enters delivery, date and strip settings]
    Capture --> Price[Bot enters ATM and lower strike,<br/>recalculates and reads OVML values]
    Price --> Row[Write one row to result.json and update progress]
    Row --> More{More structures?}
    More -->|Yes| Price
    More -->|No| Complete[Complete result with session/revision tokens]

    Countdown -->|Stop or Esc| Stopped[Stop safely; keep existing benchmark unchanged]
    Capture -->|Stop, error or fail-safe| Partial[Partial result; reject import]

    Complete --> Review[Web server validates file, structure,<br/>strikes, timestamps and revision tokens]
    Review --> Preview[Show review preview]
    Preview --> Decision{Operator approves preview?}
    Decision -->|No| Discard[Discard preview; database unchanged]
    Decision -->|Yes| Save[Save benchmark revision and audit evidence]
```

The server does not accept browser-supplied commands or paths. A capture is
attended and local to the Bloomberg laptop. The normal in-system path is
Run Capture → Review captured values → Save Benchmark. The cross-device
fallback remains Download job → run bot on Bloomberg laptop → Import result.
Both paths are preview-first and do not save automatically.

## 3. Database and evidence flow

```mermaid
flowchart LR
    Input[New RFQ, CP response and<br/>reviewed BBG value] --> Revision[rfq_revisions]
    Revision --> Session[rfq_sessions active revision pointer]
    Revision --> Q[revision_quotes]
    Revision --> B[revision_benchmarks]
    Revision --> R[revision_responses]
    Revision --> I[revision_insights]
    Revision --> Audit[audit_events]
    Session --> Reports[report_manifests freeze selected revision]
    Session --> Output[Dashboard and Excel export]

    Source[Workbook recovery source] --> Staging[workbook_sources and import_previews]
    Staging -->|administrator enables recovery| Revision
    Staging -. uncommitted and unreferenced only .-> Cleanup[Safe maintenance cleanup with backup]
```

The maintenance boundary is deliberately narrow: remove abandoned staging
previews only after a SQLite backup and protected-table fingerprint check.
Never delete RFQ sessions, revisions, quotes, benchmark provenance, reports,
or audit history merely because a UI feature was retired.
