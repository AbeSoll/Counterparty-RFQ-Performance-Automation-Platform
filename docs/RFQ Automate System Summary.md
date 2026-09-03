# 1. Executive Summary

## What The System Does

The project is a local-first **Counterparty RFQ Performance Automation Platform** for crude oil Brent APO put-spread indicative pricing. It supports a daily RFQ workflow where Bloomberg benchmark values and counterparty quotes are collected, parsed, validated, ranked, stored, and exported back into a controlled Excel workbook.

Evidence: [README.md](</mnt/data/C:/Users/ahmadsolehin.asmadi/OneDrive - PETRONAS/Documents/Counterparty-RFQ-Performance-Automation-Platform-main/Counterparty-RFQ-Performance-Automation-Platform-main/README.md>) describes the system as parsing counterparty responses, recording Bloomberg benchmarks, calculating rankings, and exporting a validated master workbook. Core implementation is in [web_app.py](</mnt/data/C:/Users/ahmadsolehin.asmadi/OneDrive - PETRONAS/Documents/Counterparty-RFQ-Performance-Automation-Platform-main/Counterparty-RFQ-Performance-Automation-Platform-main/web_app.py>), [analytics_engine.py](</mnt/data/C:/Users/ahmadsolehin.asmadi/OneDrive - PETRONAS/Documents/Counterparty-RFQ-Performance-Automation-Platform-main/Counterparty-RFQ-Performance-Automation-Platform-main/analytics_engine.py>), [excel_writer.py](</mnt/data/C:/Users/ahmadsolehin.asmadi/OneDrive - PETRONAS/Documents/Counterparty-RFQ-Performance-Automation-Platform-main/Counterparty-RFQ-Performance-Automation-Platform-main/excel_writer.py>), and [database.py](</mnt/data/C:/Users/ahmadsolehin.asmadi/OneDrive - PETRONAS/Documents/Counterparty-RFQ-Performance-Automation-Platform-main/Counterparty-RFQ-Performance-Automation-Platform-main/database.py>).

## Main Business Purpose

The business purpose is to automate and standardize the manual evaluation of counterparty pricing competitiveness, Bloomberg benchmark deltas, best-counterparty comparison, quote responsiveness, and cumulative monthly performance.

Evidence: [docs/manual-process-flow.md](</mnt/data/C:/Users/ahmadsolehin.asmadi/OneDrive - PETRONAS/Documents/Counterparty-RFQ-Performance-Automation-Platform-main/Counterparty-RFQ-Performance-Automation-Platform-main/docs/manual-process-flow.md>) describes the manual process: check BBG prices, enter BBG values into Excel, contact 15 counterparties, enter CP values and response timestamps, then review competitiveness.

## Current Development Status

The project is a working local prototype or internal operations tool with substantial implemented functionality:

- Web dashboard is implemented using vanilla HTML/CSS/JS.
- Backend JSON API is implemented using Python standard-library HTTP server.
- SQLite persistence is implemented with normalized tables and audit events.
- Excel ingestion/export/sync is implemented.
- Parser framework supports 15 counterparties and multiple response formats.
- Automated tests exist across parser, database, analytics, Excel, Bloomberg extraction, and UI logic.

It is not yet a full enterprise multi-user platform. Evidence shows no login system, no role-based UI enforcement, no hosted deployment configuration, and no server-side user identity model.

# 2. Project Overview

## System Introduction

The platform digitizes the RFQ evaluation workflow for **Brent CO1 APO put spread structures**. The default RFQ structure is 4 tenors by 2 protection bands:

- Tenors: `Jan27`, `Feb27`, `Mar27`, `Q127`
- Bands: `-5`, `-10`
- Total default structures: 8

Evidence: [cp_parser/models.py](</mnt/data/C:/Users/ahmadsolehin.asmadi/OneDrive - PETRONAS/Documents/Counterparty-RFQ-Performance-Automation-Platform-main/Counterparty-RFQ-Performance-Automation-Platform-main/cp_parser/models.py>) defines `EXPECTED_TENORS`, `EXPECTED_BANDS`, `SessionConfig`, and `expected_quote_count`. [config/ovml_structures.json](</mnt/data/C:/Users/ahmadsolehin.asmadi/OneDrive - PETRONAS/Documents/Counterparty-RFQ-Performance-Automation-Platform-main/Counterparty-RFQ-Performance-Automation-Platform-main/config/ovml_structures.json>) defines the 8 Bloomberg OVML structures.

## Problem Statement

The codebase addresses a manual and error-prone workflow:

- Bloomberg benchmark values must be captured for each structure.
- 15 counterparties respond in different text/table formats.
- Manual copy-paste into Excel is slow and inconsistent.
- Performance ranking requires repeated calculations across price and responsiveness metrics.
- Historical/monthly comparison needs consistent aggregation.

Evidence: [docs/manual-process-flow.md](</mnt/data/C:/Users/ahmadsolehin.asmadi/OneDrive - PETRONAS/Documents/Counterparty-RFQ-Performance-Automation-Platform-main/Counterparty-RFQ-Performance-Automation-Platform-main/docs/manual-process-flow.md>) documents the original manual workflow.

## Project Objectives

Supported by codebase evidence, the objectives are:

- Parse heterogeneous Bloomberg Chat CP responses.
- Validate quote coverage, financial plausibility, and active RFQ structures.
- Store RFQ sessions transactionally.
- Compare CP premiums against Bloomberg benchmarks and best CP quotes.
- Track responsiveness using `RFQ.A - RFQ.T`.
- Export and synchronize Excel workbooks.
- Provide daily and cumulative monthly dashboards.

## Expected Outcomes

Expected outcomes are:

- Faster RFQ quote capture.
- Reduced manual Excel entry.
- Standardized ranking logic.
- Reusable audit trail.
- Better daily and monthly counterparty performance visibility.

# 3. Business Analysis

## Target Users / Stakeholders

Supported users and stakeholders inferred from code/docs:

- GCEM / treasury operators managing RFQs.
- Front office or pricing users reviewing CP competitiveness.
- Analysts preparing monthly performance review.
- Counterparties as external quote providers, indirectly represented as data sources.
- Excel workbook users who rely on the master workbook output.

Evidence: UI title references “Group Treasury & Tax (GCEM)” in [web/index.html](</mnt/data/C:/Users/ahmadsolehin.asmadi/OneDrive - PETRONAS/Documents/Counterparty-RFQ-Performance-Automation-Platform-main/Counterparty-RFQ-Performance-Automation-Platform-main/web/index.html>). Counterparty list and classifications are in [business_rules.py](</mnt/data/C:/Users/ahmadsolehin.asmadi/OneDrive - PETRONAS/Documents/Counterparty-RFQ-Performance-Automation-Platform-main/Counterparty-RFQ-Performance-Automation-Platform-main/business_rules.py>).

## User Roles And Permissions

Implemented roles: none.

The system has operational roles by workflow, but no authentication, login, or role-based authorization is implemented. Any local user with access to `http://localhost:8080` can call the API.

Assumption: In the current intended usage, machine-level access and localhost binding are treated as the main access control.

Evidence: [web_app.py](</mnt/data/C:/Users/ahmadsolehin.asmadi/OneDrive - PETRONAS/Documents/Counterparty-RFQ-Performance-Automation-Platform-main/Counterparty-RFQ-Performance-Automation-Platform-main/web_app.py>) binds to `127.0.0.1` by default and exposes API handlers without user/session authentication. README states the server binds to localhost and CORS is disabled unless configured.

## Key Business Workflows

```mermaid
flowchart TD
    A[Configure RFQ date, tenors, bands, RFQ.T] --> B[Capture Bloomberg OVML benchmark]
    B --> C[Paste or fetch BOP benchmark values]
    C --> D[Paste CP Bloomberg Chat response]
    D --> E[Parser extracts quotes]
    E --> F[User reviews warnings, coverage, synthetic quotes, edits]
    F --> G[Approve CP response]
    G --> H[Persist SQLite session, CP response, quote rows, audit event]
    H --> I[Auto-sync master Excel]
    H --> J[Daily comparison dashboard]
    H --> K[Monthly/YTD/custom cumulative dashboard]
    K --> L[Export master workbook]
```

## Business Value And Significance

The platform improves:

- Speed: automates parsing and workbook updates.
- Accuracy: validates tenors, bands, premiums, strikes, and duplicate/conflicting parses.
- Transparency: preserves raw text, parser provenance, diagnostics, and audit events.
- Decision support: ranks CPs using pricing and responsiveness metrics.
- Continuity: keeps SQLite as source of truth with JSON compatibility backups.

# 4. Functional Requirements

## Implemented Features

| Feature | Purpose | Inputs | Process | Outputs | Evidence |
|---|---|---|---|---|---|
| RFQ session configuration | Define active RFQ date, commodity, tenors, bands, RFQ.T | Date, commodity, tenors, bands, RFQ.T | Saved to active session and SQLite | Session config with expected quote count | [web_app.py](</mnt/data/C:/Users/ahmadsolehin.asmadi/OneDrive - PETRONAS/Documents/Counterparty-RFQ-Performance-Automation-Platform-main/Counterparty-RFQ-Performance-Automation-Platform-main/web_app.py>), [cp_parser/models.py](</mnt/data/C:/Users/ahmadsolehin.asmadi/OneDrive - PETRONAS/Documents/Counterparty-RFQ-Performance-Automation-Platform-main/Counterparty-RFQ-Performance-Automation-Platform-main/cp_parser/models.py>) |
| Counterparty parser | Convert Bloomberg Chat responses into quote rows | CP name, raw text, RFQ.A | CP-specific parser, universal parser, contextual fallback, quote audit | `CPQuote` with confidence, coverage, diagnostics | [cp_parser/factory.py](</mnt/data/C:/Users/ahmadsolehin.asmadi/OneDrive - PETRONAS/Documents/Counterparty-RFQ-Performance-Automation-Platform-main/Counterparty-RFQ-Performance-Automation-Platform-main/cp_parser/factory.py>) |
| Support for 15 CPs | Standardize CP names and Excel positions | CP names/aliases | Canonicalization and parser routing | Canonical CP code | [business_rules.py](</mnt/data/C:/Users/ahmadsolehin.asmadi/OneDrive - PETRONAS/Documents/Counterparty-RFQ-Performance-Automation-Platform-main/Counterparty-RFQ-Performance-Automation-Platform-main/business_rules.py>), [cp_parser/factory.py](</mnt/data/C:/Users/ahmadsolehin.asmadi/OneDrive - PETRONAS/Documents/Counterparty-RFQ-Performance-Automation-Platform-main/Counterparty-RFQ-Performance-Automation-Platform-main/cp_parser/factory.py>) |
| Bloomberg benchmark entry | Store BBG premium, strikes, swap ref, timestamp per structure | Manual values, pasted BOP data, BLPAPI data | Parse/fetch and save benchmarks | Session `bbg_benchmarks` | [bbg_extractor.py](</mnt/data/C:/Users/ahmadsolehin.asmadi/OneDrive - PETRONAS/Documents/Counterparty-RFQ-Performance-Automation-Platform-main/Counterparty-RFQ-Performance-Automation-Platform-main/bbg_extractor.py>), [web_app.py](</mnt/data/C:/Users/ahmadsolehin.asmadi/OneDrive - PETRONAS/Documents/Counterparty-RFQ-Performance-Automation-Platform-main/Counterparty-RFQ-Performance-Automation-Platform-main/web_app.py>) |
| Bloomberg OVML bot | Automate Bloomberg OVML BOP deal harvesting | Calibrated screen coordinates, structures | PyAutoGUI clicks, copies premium/swap/BOP ID | `config/bop_harvest_latest.json`, clipboard BOP IDs | [bbg_ovml_bot.py](</mnt/data/C:/Users/ahmadsolehin.asmadi/OneDrive - PETRONAS/Documents/Counterparty-RFQ-Performance-Automation-Platform-main/Counterparty-RFQ-Performance-Automation-Platform-main/bbg_ovml_bot.py>) |
| Approval workflow | Prevent stale or invalid parser approvals | Parse draft ID, RFQ revision, edited quote rows, review acknowledgement | Validates binding, active structures, numeric plausibility, review gate | Approved CP response saved | [web_app.py](</mnt/data/C:/Users/ahmadsolehin.asmadi/OneDrive - PETRONAS/Documents/Counterparty-RFQ-Performance-Automation-Platform-main/Counterparty-RFQ-Performance-Automation-Platform-main/web_app.py>) |
| Daily analytics | Rank CPs for active RFQ | Session, approved CPs, BBG benchmarks | Calculates deltas, best quote wins, responsiveness | Structures, best quotes, CP summaries | [analytics_engine.py](</mnt/data/C:/Users/ahmadsolehin.asmadi/OneDrive - PETRONAS/Documents/Counterparty-RFQ-Performance-Automation-Platform-main/Counterparty-RFQ-Performance-Automation-Platform-main/analytics_engine.py>) |
| Monthly/YTD/custom analytics | Aggregate performance over date ranges | Month, scope, selected sessions | Quote-weighted pricing and response aggregation | Rankings, sessions, summary KPIs | [session_manager.py](</mnt/data/C:/Users/ahmadsolehin.asmadi/OneDrive - PETRONAS/Documents/Counterparty-RFQ-Performance-Automation-Platform-main/Counterparty-RFQ-Performance-Automation-Platform-main/session_manager.py>), [analytics_engine.py](</mnt/data/C:/Users/ahmadsolehin.asmadi/OneDrive - PETRONAS/Documents/Counterparty-RFQ-Performance-Automation-Platform-main/Counterparty-RFQ-Performance-Automation-Platform-main/analytics_engine.py>) |
| Excel ingestion | Import dated worksheets from master workbook | `.xlsx` workbook sheets | Reads OOXML sheet XML, extracts BBG and CP rows | SQLite sessions and JSON backups | [excel_reader.py](</mnt/data/C:/Users/ahmadsolehin.asmadi/OneDrive - PETRONAS/Documents/Counterparty-RFQ-Performance-Automation-Platform-main/Counterparty-RFQ-Performance-Automation-Platform-main/excel_reader.py>) |
| Excel export/sync | Update or create workbook sheets and Live Summary | Session data, approved CPs, monthly sessions | OOXML package mutation and atomic replace | Versioned/exported workbook or synced master | [excel_writer.py](</mnt/data/C:/Users/ahmadsolehin.asmadi/OneDrive - PETRONAS/Documents/Counterparty-RFQ-Performance-Automation-Platform-main/Counterparty-RFQ-Performance-Automation-Platform-main/excel_writer.py>) |
| SQLite persistence | Transactional storage | Session, benchmarks, CP responses, quote rows, ratings | Normalized write and audit event insert | `data/rfq_platform.db` | [database.py](</mnt/data/C:/Users/ahmadsolehin.asmadi/OneDrive - PETRONAS/Documents/Counterparty-RFQ-Performance-Automation-Platform-main/Counterparty-RFQ-Performance-Automation-Platform-main/database.py>) |
| JSON backup/migration | Maintain compatibility with previous storage | JSON session files | Migrates absent JSON files into SQLite and writes backup | `data/sessions/*.json` | [session_manager.py](</mnt/data/C:/Users/ahmadsolehin.asmadi/OneDrive - PETRONAS/Documents/Counterparty-RFQ-Performance-Automation-Platform-main/Counterparty-RFQ-Performance-Automation-Platform-main/session_manager.py>) |

## Partially Completed Features

| Feature | Current State | Evidence |
|---|---|---|
| FO Insight scoring | DB table and API exist, monthly engine can consume scores, but `FO_INSIGHT_ENABLED = False` and UI tests assert FO Insight is hidden | [business_rules.py](</mnt/data/C:/Users/ahmadsolehin.asmadi/OneDrive - PETRONAS/Documents/Counterparty-RFQ-Performance-Automation-Platform-main/Counterparty-RFQ-Performance-Automation-Platform-main/business_rules.py>), [database.py](</mnt/data/C:/Users/ahmadsolehin.asmadi/OneDrive - PETRONAS/Documents/Counterparty-RFQ-Performance-Automation-Platform-main/Counterparty-RFQ-Performance-Automation-Platform-main/database.py>), [tests/test_summary_logic.py](</mnt/data/C:/Users/ahmadsolehin.asmadi/OneDrive - PETRONAS/Documents/Counterparty-RFQ-Performance-Automation-Platform-main/Counterparty-RFQ-Performance-Automation-Platform-main/tests/test_summary_logic.py>) |
| Bloomberg Desktop API extraction | Code supports `blpapi`, but dependency is optional/not listed in `requirements.txt`; fallback parsing exists | [bbg_extractor.py](</mnt/data/C:/Users/ahmadsolehin.asmadi/OneDrive - PETRONAS/Documents/Counterparty-RFQ-Performance-Automation-Platform-main/Counterparty-RFQ-Performance-Automation-Platform-main/bbg_extractor.py>), [requirements.txt](</mnt/data/C:/Users/ahmadsolehin.asmadi/OneDrive - PETRONAS/Documents/Counterparty-RFQ-Performance-Automation-Platform-main/Counterparty-RFQ-Performance-Automation-Platform-main/requirements.txt>) |
| Dynamic bands/tenors | UI and tests support dynamic bands, but Excel reader/writer still contains hardcoded default workbook block layout for 8 structures | [web/index.html](</mnt/data/C:/Users/ahmadsolehin.asmadi/OneDrive - PETRONAS/Documents/Counterparty-RFQ-Performance-Automation-Platform-main/Counterparty-RFQ-Performance-Automation-Platform-main/web/index.html>), [tests/test_dynamic_bands.py](</mnt/data/C:/Users/ahmadsolehin.asmadi/OneDrive - PETRONAS/Documents/Counterparty-RFQ-Performance-Automation-Platform-main/Counterparty-RFQ-Performance-Automation-Platform-main/tests/test_dynamic_bands.py>), [excel_reader.py](</mnt/data/C:/Users/ahmadsolehin.asmadi/OneDrive - PETRONAS/Documents/Counterparty-RFQ-Performance-Automation-Platform-main/Counterparty-RFQ-Performance-Automation-Platform-main/excel_reader.py>) |
| Executive commentary | API exists for generated commentary, but no external AI integration is evident in dependencies | [web_app.py](</mnt/data/C:/Users/ahmadsolehin.asmadi/OneDrive - PETRONAS/Documents/Counterparty-RFQ-Performance-Automation-Platform-main/Counterparty-RFQ-Performance-Automation-Platform-main/web_app.py>), [tests/test_summary_logic.py](</mnt/data/C:/Users/ahmadsolehin.asmadi/OneDrive - PETRONAS/Documents/Counterparty-RFQ-Performance-Automation-Platform-main/Counterparty-RFQ-Performance-Automation-Platform-main/tests/test_summary_logic.py>) |

## Planned / Missing Features

Supported by absence in codebase:

- User login and role-based authorization.
- Hosted production deployment.
- Multi-user conflict handling beyond process lock and SQLite timeout.
- Formal API schema/OpenAPI documentation.
- Full FO Insight rubric and UI workflow.
- Centralized secrets management beyond `.env` loading.
- Database migration framework beyond inline schema initialization.
- End-user/admin manuals with complete acceptance criteria.
- CI/CD configuration.

# 5. Non-Functional Requirements

## Security

Implemented:

- Localhost bind by default: `RFQ_BIND_HOST` defaults to `127.0.0.1`.
- CORS disabled unless `RFQ_ALLOWED_ORIGIN` is set.
- Parse approval requires server-side draft IDs and RFQ revision validation.
- Power Automate webhook must be supplied by environment variable according to README.

Gaps:

- No authentication.
- No role-based authorization.
- No CSRF protection.
- No request rate limiting.
- Local API can be called by any local process/browser.

## Performance

Implemented:

- SQLite with WAL mode.
- `ThreadingHTTPServer`.
- Parser instance caching in `CPParserFactory`.
- Short-lived parse draft store with pruning.
- Vanilla frontend with no build step.

Constraints:

- Excel sync mutates `.xlsx` packages and can be I/O-heavy.
- In-process active state limits horizontal scaling.

## Scalability

Current scale is local workstation/local team. SQLite and in-memory active session state are suitable for that, but simultaneous multi-user centralized hosting would require refactoring.

Evidence: README explicitly recommends PostgreSQL when the platform becomes simultaneous multi-user or centrally hosted.

## Reliability

Implemented:

- SQLite transactions.
- Foreign keys.
- Audit events.
- Soft deletion.
- JSON backup compatibility.
- Excel sync checks workbook lock and uses temporary file replacement.
- Unit/integration tests cover analytics, DB, Excel, parsers, and UI logic.

## Availability

Current availability depends on local machine, local server process, and file availability. No service manager, redundancy, health-check endpoint, or deployment config is present.

## Maintainability

Strengths:

- Business rules centralized in [business_rules.py](</mnt/data/C:/Users/ahmadsolehin.asmadi/OneDrive - PETRONAS/Documents/Counterparty-RFQ-Performance-Automation-Platform-main/Counterparty-RFQ-Performance-Automation-Platform-main/business_rules.py>).
- Analytics isolated in [analytics_engine.py](</mnt/data/C:/Users/ahmadsolehin.asmadi/OneDrive - PETRONAS/Documents/Counterparty-RFQ-Performance-Automation-Platform-main/Counterparty-RFQ-Performance-Automation-Platform-main/analytics_engine.py>).
- Parser package split into factory, models, normalizers, contextual parsing, table parsers, and text parsers.
- Test suite is broad.

Risks:

- `web_app.py` and `web/app.js` are large monolithic files.
- Excel OOXML manipulation is custom and complex.
- Some mojibake/encoding artifacts appear in comments/UI strings.
- There are generated files and caches committed or present in the folder.

## Usability

Implemented:

- Browser dashboard.
- CP parser tab, Bloomberg benchmark tab, live comparison tab.
- Config modal for tenors/bands.
- Editable parsed quote table.
- Review acknowledgement for warnings/synthetic/edited values.
- Toasts, confirmation modal, day/night mode.

## Compliance

Evidence exists for auditability but not formal regulatory compliance:

- Audit events table.
- Raw text preservation.
- Parser provenance and diagnostics.
- Approval metadata.

Assumption: The system is intended to support internal governance/audit, not certified compliance.

# 6. System Architecture

## High-Level Architecture

```mermaid
flowchart LR
    U[Local Operator Browser] --> FE[Vanilla HTML/CSS/JS Dashboard]
    FE --> API[Python stdlib HTTP JSON API]
    API --> Parser[CP Parser Engine]
    API --> Analytics[Analytics Engine]
    API --> DB[(SQLite rfq_platform.db)]
    API --> Excel[Excel Reader/Writer OOXML Engine]
    API --> BBG[Bloomberg BOP Extractor]
    BBG --> BLPAPI[Bloomberg Desktop API optional]
    Excel --> XLSX[Master Excel Workbook]
    Parser --> Rules[Business Rules]
    Analytics --> Rules
    DB --> JSON[JSON Compatibility Backups]
```

## Frontend Structure

Frontend files:

- [web/index.html](</mnt/data/C:/Users/ahmadsolehin.asmadi/OneDrive - PETRONAS/Documents/Counterparty-RFQ-Performance-Automation-Platform-main/Counterparty-RFQ-Performance-Automation-Platform-main/web/index.html>): dashboard layout.
- [web/app.js](</mnt/data/C:/Users/ahmadsolehin.asmadi/OneDrive - PETRONAS/Documents/Counterparty-RFQ-Performance-Automation-Platform-main/Counterparty-RFQ-Performance-Automation-Platform-main/web/app.js>): UI state, fetch calls, rendering, interactions.
- [web/bbg_fields.js](</mnt/data/C:/Users/ahmadsolehin.asmadi/OneDrive - PETRONAS/Documents/Counterparty-RFQ-Performance-Automation-Platform-main/Counterparty-RFQ-Performance-Automation-Platform-main/web/bbg_fields.js>): linked Bloomberg field calculations.
- [web/styles.css](</mnt/data/C:/Users/ahmadsolehin.asmadi/OneDrive - PETRONAS/Documents/Counterparty-RFQ-Performance-Automation-Platform-main/Counterparty-RFQ-Performance-Automation-Platform-main/web/styles.css>): styling, responsive rules, theme.

Main UI tabs:

- CP Parser
- Bloomberg Benchmark
- Live Comparison

## Backend Structure

Backend is a Python standard-library HTTP server in [web_app.py](</mnt/data/C:/Users/ahmadsolehin.asmadi/OneDrive - PETRONAS/Documents/Counterparty-RFQ-Performance-Automation-Platform-main/Counterparty-RFQ-Performance-Automation-Platform-main/web_app.py>), using:

- `ThreadingHTTPServer`
- `SimpleHTTPRequestHandler`
- Explicit `do_GET` and `do_POST` route dispatch
- In-memory active `current_session`
- In-memory `approved_cps`
- `RLock` for synchronized state access
- SQLite persistence through `SessionManager`

## Database Design

```mermaid
erDiagram
    COUNTERPARTIES ||--o{ CP_RESPONSES : has
    RFQ_SESSIONS ||--o{ BBG_BENCHMARKS : contains
    RFQ_SESSIONS ||--o{ CP_RESPONSES : contains
    CP_RESPONSES ||--o{ CP_QUOTES : contains
    RFQ_SESSIONS ||--o{ FO_INSIGHT_RATINGS : rated_for
    COUNTERPARTIES ||--o{ FO_INSIGHT_RATINGS : rated
    RFQ_SESSIONS ||--o{ AUDIT_EVENTS : audited_as_entity

    COUNTERPARTIES {
        text code PK
        text classification
        integer active
    }

    RFQ_SESSIONS {
        text session_id PK
        text exercise_date
        integer exercise_sequence
        text commodity
        text rfq_t
        text session_json
        text saved_at
        text deleted_at
    }

    BBG_BENCHMARKS {
        text session_id FK
        text structure_key
        text tenor
        text band
        text premium
        text atm_strike
        text lower_strike
        text swap_ref
        text bop_id
    }

    CP_RESPONSES {
        text session_id FK
        text cp_code FK
        text rfq_a
        text confidence
        text raw_text
        text response_json
    }

    CP_QUOTES {
        integer id PK
        text session_id
        text cp_code
        text tenor
        text band
        text premium
        text swap_ref
        integer is_synthetic
    }
```

Evidence: table definitions in [database.py](</mnt/data/C:/Users/ahmadsolehin.asmadi/OneDrive - PETRONAS/Documents/Counterparty-RFQ-Performance-Automation-Platform-main/Counterparty-RFQ-Performance-Automation-Platform-main/database.py>).

## API Architecture

The backend exposes JSON endpoints under `/api/*` and serves static web assets otherwise.

Available endpoints identified in [web_app.py](</mnt/data/C:/Users/ahmadsolehin.asmadi/OneDrive - PETRONAS/Documents/Counterparty-RFQ-Performance-Automation-Platform-main/Counterparty-RFQ-Performance-Automation-Platform-main/web_app.py>):

GET:

- `/api/supported-cps`
- `/api/sessions`
- `/api/session`
- `/api/summary`
- `/api/monthly-summary`
- `/api/generate-commentary`
- `/api/export-excel`
- `/api/export-monthly-excel`
- `/api/bbg-status`

POST:

- `/api/sessions/load`
- `/api/sessions/new`
- `/api/sessions/delete`
- `/api/session`
- `/api/bbg-benchmark`
- `/api/bbg-bop-extract`
- `/api/parse`
- `/api/approve`
- `/api/reset-session`
- `/api/remove-cp`
- `/api/update-cp-time`
- `/api/export-excel`
- `/api/export-monthly-excel`
- `/api/sync-master-excel`
- `/api/ingest-master-excel`
- `/api/generate-commentary`
- `/api/insight-ratings`
- `/api/export`

## Authentication / Authorization Flow

No application authentication flow is implemented.

Current protection flow is operational rather than identity-based:

```mermaid
sequenceDiagram
    participant Browser
    participant API
    participant DraftStore
    participant DB

    Browser->>API: POST /api/parse
    API->>DraftStore: store parse draft with parse_id and rfq_revision
    API-->>Browser: parsed quotes + parse_id + revision
    Browser->>API: POST /api/approve with parse_id, RFQ ID, revision, quote edits
    API->>DraftStore: verify draft exists and matches active RFQ
    API->>API: validate numeric quotes and review gate
    API->>DB: save approved response, quotes, audit event
    API-->>Browser: approved + excel sync result
```

# 7. Technical Stack

| Technology | Why Used | Benefits | Evidence |
|---|---|---|---|
| Python | Backend, parsing, analytics, persistence, Excel, automation | Simple local runtime, strong stdlib, easy file/SQLite handling | `.py` modules throughout project |
| Python stdlib HTTP server | Serves API and static frontend | No web framework dependency, small local deployment | [web_app.py](</mnt/data/C:/Users/ahmadsolehin.asmadi/OneDrive - PETRONAS/Documents/Counterparty-RFQ-Performance-Automation-Platform-main/Counterparty-RFQ-Performance-Automation-Platform-main/web_app.py>) |
| Vanilla HTML/CSS/JS | Dashboard UI | No build chain, easy local serving | [web/index.html](</mnt/data/C:/Users/ahmadsolehin.asmadi/OneDrive - PETRONAS/Documents/Counterparty-RFQ-Performance-Automation-Platform-main/Counterparty-RFQ-Performance-Automation-Platform-main/web/index.html>), [web/app.js](</mnt/data/C:/Users/ahmadsolehin.asmadi/OneDrive - PETRONAS/Documents/Counterparty-RFQ-Performance-Automation-Platform-main/Counterparty-RFQ-Performance-Automation-Platform-main/web/app.js>) |
| SQLite | Transactional local source of truth | Constraints, WAL, audit-friendly normalized data, no DB server | [database.py](</mnt/data/C:/Users/ahmadsolehin.asmadi/OneDrive - PETRONAS/Documents/Counterparty-RFQ-Performance-Automation-Platform-main/Counterparty-RFQ-Performance-Automation-Platform-main/database.py>) |
| JSON | Compatibility backup/session migration | Human-readable, backward compatibility | [session_manager.py](</mnt/data/C:/Users/ahmadsolehin.asmadi/OneDrive - PETRONAS/Documents/Counterparty-RFQ-Performance-Automation-Platform-main/Counterparty-RFQ-Performance-Automation-Platform-main/session_manager.py>), `data/sessions/*.json` |
| OOXML via `zipfile`/`xml.etree` | Excel ingestion/export without heavy Excel automation | Works directly on `.xlsx` packages, preserves formulas/formatting | [excel_reader.py](</mnt/data/C:/Users/ahmadsolehin.asmadi/OneDrive - PETRONAS/Documents/Counterparty-RFQ-Performance-Automation-Platform-main/Counterparty-RFQ-Performance-Automation-Platform-main/excel_reader.py>), [excel_writer.py](</mnt/data/C:/Users/ahmadsolehin.asmadi/OneDrive - PETRONAS/Documents/Counterparty-RFQ-Performance-Automation-Platform-main/Counterparty-RFQ-Performance-Automation-Platform-main/excel_writer.py>) |
| `openpyxl` | Workbook/testing support | Mature Excel library | [requirements.txt](</mnt/data/C:/Users/ahmadsolehin.asmadi/OneDrive - PETRONAS/Documents/Counterparty-RFQ-Performance-Automation-Platform-main/Counterparty-RFQ-Performance-Automation-Platform-main/requirements.txt>) |
| `pyautogui`, `pyperclip`, `keyboard` | Bloomberg OVML RPA bot | Automates screen interactions and clipboard capture | [bbg_ovml_bot.py](</mnt/data/C:/Users/ahmadsolehin.asmadi/OneDrive - PETRONAS/Documents/Counterparty-RFQ-Performance-Automation-Platform-main/Counterparty-RFQ-Performance-Automation-Platform-main/bbg_ovml_bot.py>), [requirements.txt](</mnt/data/C:/Users/ahmadsolehin.asmadi/OneDrive - PETRONAS/Documents/Counterparty-RFQ-Performance-Automation-Platform-main/Counterparty-RFQ-Performance-Automation-Platform-main/requirements.txt>) |
| Bloomberg `blpapi` optional | Fetch saved BOP deal fields from Bloomberg Desktop API | Direct benchmark extraction when Terminal/API is available | [bbg_extractor.py](</mnt/data/C:/Users/ahmadsolehin.asmadi/OneDrive - PETRONAS/Documents/Counterparty-RFQ-Performance-Automation-Platform-main/Counterparty-RFQ-Performance-Automation-Platform-main/bbg_extractor.py>) |
| `pytest` / `unittest` | Automated testing | Regression coverage across rules and workflows | [requirements.txt](</mnt/data/C:/Users/ahmadsolehin.asmadi/OneDrive - PETRONAS/Documents/Counterparty-RFQ-Performance-Automation-Platform-main/Counterparty-RFQ-Performance-Automation-Platform-main/requirements.txt>), `tests/` |

# 8. Folder Structure Analysis

| Path | Purpose |
|---|---|
| Project root | Main Python backend modules, CLI scripts, startup script, README, requirements |
| `cp_parser/` | Parser package for CP response extraction, models, normalizers, factory, contextual parsing |
| `cp_parser/parsers/` | CP-specific table and text parser classes |
| `web/` | Browser UI assets: HTML, CSS, JavaScript |
| `data/` | SQLite database and session JSON backups |
| `data/sessions/` | JSON compatibility backup files |
| `templates/` | Master Excel workbook template |
| `templates/exports/` | Generated exported workbooks |
| `config/` | Bloomberg OVML structure config; runtime bot configs may also be created here |
| `docs/` | Process documentation, analysis docs, Bloomberg PDFs, screenshots |
| `docs/reference_screenshots/` | Reference screenshots for Bloomberg and CP response formats |
| `agents/` | Agent instruction files for parser, fullstack platform, Excel exporter, Bloomberg RPA |
| `tests/` | Unit and integration tests |
| `__pycache__/` and `cp_parser/**/__pycache__/` | Python bytecode cache, generated artifact |

Important files:

- [README.md](</mnt/data/C:/Users/ahmadsolehin.asmadi/OneDrive - PETRONAS/Documents/Counterparty-RFQ-Performance-Automation-Platform-main/Counterparty-RFQ-Performance-Automation-Platform-main/README.md>): project purpose, stack, rules, quick start.
- [start.bat](</mnt/data/C:/Users/ahmadsolehin.asmadi/OneDrive - PETRONAS/Documents/Counterparty-RFQ-Performance-Automation-Platform-main/Counterparty-RFQ-Performance-Automation-Platform-main/start.bat>): Windows startup helper.
- [web_app.py](</mnt/data/C:/Users/ahmadsolehin.asmadi/OneDrive - PETRONAS/Documents/Counterparty-RFQ-Performance-Automation-Platform-main/Counterparty-RFQ-Performance-Automation-Platform-main/web_app.py>): web server and API.
- [business_rules.py](</mnt/data/C:/Users/ahmadsolehin.asmadi/OneDrive - PETRONAS/Documents/Counterparty-RFQ-Performance-Automation-Platform-main/Counterparty-RFQ-Performance-Automation-Platform-main/business_rules.py>): canonical CPs, classifications, weights.
- [analytics_engine.py](</mnt/data/C:/Users/ahmadsolehin.asmadi/OneDrive - PETRONAS/Documents/Counterparty-RFQ-Performance-Automation-Platform-main/Counterparty-RFQ-Performance-Automation-Platform-main/analytics_engine.py>): daily and monthly analytics.
- [database.py](</mnt/data/C:/Users/ahmadsolehin.asmadi/OneDrive - PETRONAS/Documents/Counterparty-RFQ-Performance-Automation-Platform-main/Counterparty-RFQ-Performance-Automation-Platform-main/database.py>): SQLite schema and repository.
- [session_manager.py](</mnt/data/C:/Users/ahmadsolehin.asmadi/OneDrive - PETRONAS/Documents/Counterparty-RFQ-Performance-Automation-Platform-main/Counterparty-RFQ-Performance-Automation-Platform-main/session_manager.py>): persistence orchestration and cumulative metrics.
- [excel_reader.py](</mnt/data/C:/Users/ahmadsolehin.asmadi/OneDrive - PETRONAS/Documents/Counterparty-RFQ-Performance-Automation-Platform-main/Counterparty-RFQ-Performance-Automation-Platform-main/excel_reader.py>): workbook ingestion.
- [excel_writer.py](</mnt/data/C:/Users/ahmadsolehin.asmadi/OneDrive - PETRONAS/Documents/Counterparty-RFQ-Performance-Automation-Platform-main/Counterparty-RFQ-Performance-Automation-Platform-main/excel_writer.py>): workbook export/sync.
- [bbg_extractor.py](</mnt/data/C:/Users/ahmadsolehin.asmadi/OneDrive - PETRONAS/Documents/Counterparty-RFQ-Performance-Automation-Platform-main/Counterparty-RFQ-Performance-Automation-Platform-main/bbg_extractor.py>): BOP extraction/parser.
- [bbg_ovml_bot.py](</mnt/data/C:/Users/ahmadsolehin.asmadi/OneDrive - PETRONAS/Documents/Counterparty-RFQ-Performance-Automation-Platform-main/Counterparty-RFQ-Performance-Automation-Platform-main/bbg_ovml_bot.py>): Bloomberg screen automation.

Dead/duplicate/unused items identified from structure:

- `__pycache__/` directories are generated runtime artifacts and should normally be ignored.
- `templates/exports/*.xlsx` are generated output artifacts, not source code.
- `parse_cp_cli.py` contains a hardcoded `PYTHON_PATH` that is not used by the script.
- CP alias maps exist in both [business_rules.py](</mnt/data/C:/Users/ahmadsolehin.asmadi/OneDrive - PETRONAS/Documents/Counterparty-RFQ-Performance-Automation-Platform-main/Counterparty-RFQ-Performance-Automation-Platform-main/business_rules.py>) and [cp_parser/factory.py](</mnt/data/C:/Users/ahmadsolehin.asmadi/OneDrive - PETRONAS/Documents/Counterparty-RFQ-Performance-Automation-Platform-main/Counterparty-RFQ-Performance-Automation-Platform-main/cp_parser/factory.py>), creating duplication risk.
- Existing docs include prior analysis files, but no formal API spec or ERD source file.

# 9. Database Analysis

## Tables / Entities

Implemented tables:

- `schema_metadata`
- `counterparties`
- `rfq_sessions`
- `bbg_benchmarks`
- `cp_responses`
- `cp_quotes`
- `fo_insight_ratings`
- `audit_events`

Evidence: [database.py](</mnt/data/C:/Users/ahmadsolehin.asmadi/OneDrive - PETRONAS/Documents/Counterparty-RFQ-Performance-Automation-Platform-main/Counterparty-RFQ-Performance-Automation-Platform-main/database.py>).

## Relationships

- One RFQ session has many Bloomberg benchmarks.
- One RFQ session has many CP responses.
- One CP response has many quote rows.
- One CP may have many responses across sessions.
- One session/CP may have one FO insight rating.
- Audit events store entity-level event payloads.

## Data Flow

```mermaid
flowchart TD
    A[RFQ Config] --> B[rfq_sessions]
    C[BBG Benchmark Entry] --> D[bbg_benchmarks]
    E[CP Parse + Approval] --> F[cp_responses]
    F --> G[cp_quotes]
    B --> H[analytics_engine]
    D --> H
    G --> H
    H --> I[Dashboard Summary]
    H --> J[Live_Summary Excel Snapshot]
    B --> K[JSON Backup]
```

## Key Business Data

- RFQ date and RFQ blast time.
- Commodity/underlying.
- Active tenors and protection bands.
- Bloomberg premiums, strikes, swap references, timestamps, BOP IDs.
- CP premiums, strikes, swap references, RFQ arrival time.
- Parser confidence, raw text, provenance, synthetic flag.
- Performance ranks and cumulative metrics.
- Audit events and optional FO insight scores.

# 10. API Analysis

## Request / Response Structure

The API uses JSON for normal operational endpoints. Excel export endpoints stream `.xlsx` binary responses with Excel content type.

Examples inferred from handlers:

- `/api/parse`
  - Request: CP name, raw text, RFQ.A/context.
  - Process: parser factory parses with active tenors/bands and stores parse draft.
  - Response: parsed quote result, confidence, diagnostics, parse ID/RFQ binding metadata.

- `/api/approve`
  - Request: CP name, parse ID, RFQ ID/revision, RFQ.A, quote rows, review acknowledgement.
  - Process: validates binding, quote plausibility, review gate, saves approved CP.
  - Response: approval status, CP name, approved count, review status, Excel sync result.

- `/api/summary`
  - Request: optional `include_synthetic`.
  - Response: structures, best quotes, CP summaries, ranking basis.

- `/api/monthly-summary`
  - Request query: `scope`, `month`, optional `date_from`, `date_to`, `session_id/session_ids`, `include_synthetic`.
  - Response: rankings, sessions, summary KPIs, selected session IDs, ranking status.

## Authentication Method

None implemented. Access is controlled only by local bind and optional CORS restriction.

## Integration Points

- Browser dashboard via fetch calls in [web/app.js](</mnt/data/C:/Users/ahmadsolehin.asmadi/OneDrive - PETRONAS/Documents/Counterparty-RFQ-Performance-Automation-Platform-main/Counterparty-RFQ-Performance-Automation-Platform-main/web/app.js>).
- Bloomberg Desktop API optionally through `blpapi` in [bbg_extractor.py](</mnt/data/C:/Users/ahmadsolehin.asmadi/OneDrive - PETRONAS/Documents/Counterparty-RFQ-Performance-Automation-Platform-main/Counterparty-RFQ-Performance-Automation-Platform-main/bbg_extractor.py>).
- Bloomberg Terminal UI automation through [bbg_ovml_bot.py](</mnt/data/C:/Users/ahmadsolehin.asmadi/OneDrive - PETRONAS/Documents/Counterparty-RFQ-Performance-Automation-Platform-main/Counterparty-RFQ-Performance-Automation-Platform-main/bbg_ovml_bot.py>).
- Master Excel workbook through [excel_reader.py](</mnt/data/C:/Users/ahmadsolehin.asmadi/OneDrive - PETRONAS/Documents/Counterparty-RFQ-Performance-Automation-Platform-main/Counterparty-RFQ-Performance-Automation-Platform-main/excel_reader.py>) and [excel_writer.py](</mnt/data/C:/Users/ahmadsolehin.asmadi/OneDrive - PETRONAS/Documents/Counterparty-RFQ-Performance-Automation-Platform-main/Counterparty-RFQ-Performance-Automation-Platform-main/excel_writer.py>).
- Possible Power Automate webhook mentioned in README; implementation evidence was not fully established in inspected excerpts, so treat as documented operational requirement.

# 11. Current Development Progress

## Completed Modules

- CP parser engine.
- Bloomberg benchmark smart paste and optional API extraction.
- Bloomberg OVML RPA bot.
- SQLite persistence.
- Session management and JSON migration.
- Daily analytics.
- Monthly/YTD/custom cumulative analytics.
- Excel ingestion/export/sync.
- Web dashboard.
- Automated tests.

## In-Progress / Partial Modules

- FO Insight governance.
- Dynamic structures end-to-end, especially Excel compatibility.
- Bloomberg API productionization, since `blpapi` is optional and not in requirements.
- Executive commentary if intended to be AI-generated.

## Missing Modules

- Authentication/authorization.
- Deployment/service packaging.
- OpenAPI/API contract.
- Formal database migration tooling.
- Admin configuration interface.
- User/role/audit identity management.
- CI/CD pipeline.

## Technical Debt

- Large monolithic [web_app.py](</mnt/data/C:/Users/ahmadsolehin.asmadi/OneDrive - PETRONAS/Documents/Counterparty-RFQ-Performance-Automation-Platform-main/Counterparty-RFQ-Performance-Automation-Platform-main/web_app.py>) and [web/app.js](</mnt/data/C:/Users/ahmadsolehin.asmadi/OneDrive - PETRONAS/Documents/Counterparty-RFQ-Performance-Automation-Platform-main/Counterparty-RFQ-Performance-Automation-Platform-main/web/app.js>).
- Duplicated CP alias/classification logic across business rules and parser factory.
- Generated artifacts in project folder.
- Some encoded characters appear corrupted in docs/UI comments.
- Custom OOXML manipulation is powerful but high-risk and should remain heavily tested.
- No Git command available in environment, so repository cleanliness could not be verified.

## Risks / Issues

- Local unauthenticated API is acceptable for a single workstation but risky if bound beyond localhost.
- Excel file locking can interrupt sync.
- In-memory active state is not suitable for distributed deployment.
- Dynamic tenor/band support may diverge from hardcoded Excel workbook layout.
- Bloomberg RPA depends on screen coordinates and Bloomberg UI stability.

## Recommended Next Steps

1. Add formal API documentation and request/response schemas.
2. Decide whether the target is local-only or hosted multi-user.
3. If hosted, add authentication, authorization, PostgreSQL, and deployment architecture.
4. Complete or remove FO Insight workflow until rubric is approved.
5. Centralize CP aliases fully in `business_rules.py`.
6. Move generated files and caches out of source tracking.
7. Split `web_app.py` into route/controller/service modules.
8. Add architecture, ERD, and sequence diagrams to docs.
9. Verify all tests in a clean environment.

# 12. Scope Of Project

## In-Scope Functionalities

- RFQ date/session management.
- Brent APO put-spread quote capture.
- Bloomberg benchmark capture.
- 15 named CP response parsing.
- Quote validation and approval.
- Daily comparison and ranking.
- Monthly/YTD/custom cumulative comparison.
- SQLite persistence and audit events.
- Excel workbook ingestion/export/sync.
- Bloomberg OVML BOP harvesting support.

## Out-Of-Scope Functionalities

Based on code absence:

- Direct messaging to counterparties.
- Trade execution.
- Market risk valuation beyond quote comparison.
- Enterprise SSO/login.
- Multi-asset portfolio management.
- Cloud deployment.
- Real-time collaborative editing.
- Full Bloomberg Terminal lifecycle management.

## Assumptions

- The primary users operate on a local Windows workstation.
- The master Excel workbook remains a required business artifact.
- CP responses are obtained externally through Bloomberg Chat and pasted into the system.
- Bloomberg Terminal and Desktop API availability are environment-dependent.
- One active RFQ per date is the approved business rule.

## Constraints

- SQLite local database.
- Local file-based Excel workbook.
- Hardcoded workbook layout for current master template.
- Bloomberg RPA requires calibrated coordinates.
- No external backend framework.
- No current user identity model.

# 13. Documentation Gaps

Missing or incomplete documentation:

- API reference with schemas and status codes.
- Database ERD in maintained source form.
- Deployment/operations manual beyond quick start.
- Security model and access-control statement.
- FO Insight scoring rubric.
- Parser extension guide for adding new CPs.
- Excel template mapping specification.
- Test coverage matrix.
- Disaster recovery and backup/restore guide.
- Known limitations and troubleshooting guide.
- Architecture decision records.

Existing useful documentation:

- [README.md](</mnt/data/C:/Users/ahmadsolehin.asmadi/OneDrive - PETRONAS/Documents/Counterparty-RFQ-Performance-Automation-Platform-main/Counterparty-RFQ-Performance-Automation-Platform-main/README.md>)
- [docs/manual-process-flow.md](</mnt/data/C:/Users/ahmadsolehin.asmadi/OneDrive - PETRONAS/Documents/Counterparty-RFQ-Performance-Automation-Platform-main/Counterparty-RFQ-Performance-Automation-Platform-main/docs/manual-process-flow.md>)
- [docs/walkthrough.md](</mnt/data/C:/Users/ahmadsolehin.asmadi/OneDrive - PETRONAS/Documents/Counterparty-RFQ-Performance-Automation-Platform-main/Counterparty-RFQ-Performance-Automation-Platform-main/docs/walkthrough.md>)
- Bloomberg PDFs under `docs/bloomberg_docs/`
- Reference screenshots under `docs/reference_screenshots/`

# 14. Final Summary

This project is a functional local-first RFQ automation and analytics platform for Brent APO put-spread counterparty performance review. It exists to replace a manual Bloomberg Chat, Bloomberg OVML, Excel entry, and ranking process with a structured browser workflow backed by parsers, validation rules, SQLite persistence, and Excel synchronization.

Its maturity level is best described as **advanced prototype / local operational tool**. The core business workflow is substantially implemented and tested, but the system is not yet an enterprise multi-user product because authentication, authorization, deployment, formal API documentation, and full governance documentation are missing.

Top priorities moving forward are: formalize the API and database docs, clarify local-only versus hosted scope, harden security if network access is required, complete or disable FO Insight intentionally, reduce duplicated business rules, and keep expanding regression tests around Excel and parser edge cases.