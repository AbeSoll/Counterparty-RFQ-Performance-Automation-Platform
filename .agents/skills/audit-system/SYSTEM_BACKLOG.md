# System Backlog
**Counterparty RFQ Performance Automation Platform**  
**Group Corporate Treasury & Tax (GCEM) — Crude Oil Brent Hedging Desk**  
**Audit Baseline:** September 27, 2026  
**Status Policy:** All items are initially marked `Not Started`. No production code modifications may occur without explicit user review.

---

## 1. Complete Issues & Remediation Backlog

| ID | Type | Severity | Description | Files | Proposed Fix | Status |
|:---|:---|:---:|:---|:---|:---|:---:|
| **BCK-01** | Technical Debt | **CRITICAL** | `_build_live_summary_xml` in `excel_writer.py` is uncalled dead code; `Live_Summary` relies entirely on static template formula recalculation. | `excel_writer.py` | Either wire into `sync_month_to_master` as an opt-in dependency-free snapshot or retire the dead method with explicit architectural documentation. | `Not Started` |
| **BCK-02** | Bug / Architecture | **HIGH** | `flexible_excel.py` uses hardcoded `CANONICAL_15_CPS` and `CP_ALIASES` dictionaries rather than querying the dynamic counterparty directory. | `rfq_platform/application/flexible_excel.py` | Refactor `populate_flexible_sheet` to accept active counterparties and aliases dynamically from `counterparty_store.py`. | `Not Started` |
| **BCK-03** | Testing | **HIGH** | Running plain `pytest` from repository root fails with 10 collection errors due to duplicate vendored test files in `scratch/`. | `pytest.ini` (to create in repo root) | Create a standard `pytest.ini` in the root directory specifying `testpaths = tests`. | `Not Started` |
| **BCK-04** | Security | **HIGH** | Mutating endpoints (`/api/sessions/new`, `/api/approve`, `/api/sessions/delete`) lack authentication; broad CORS allowed if bound to LAN. | `web_app.py` | Enforce loopback IP binding (`127.0.0.1`) and add a local random session bearer token generated at server startup. | `Not Started` |
| **BCK-05** | Architecture | **MEDIUM** | Monolithic `web_app.py` (>2,500 lines) contains high branching complexity for Schema 1 vs Schema 2 dual routing. | `web_app.py` | Decompose `web_app.py` into modular route handlers (`rfq_platform/api/`). | `Not Started` |
| **BCK-06** | Business Logic | **MEDIUM** | Schema 2 flexible live comparison focuses primarily on price & tie count, omitting the full 5-pillar composite ordinal ranking present in Schema 1. | `rfq_platform/application/flexible_comparison.py` | Add optional 5-pillar ordinal ranking evaluation to flexible comparison results for reporting parity. | `Not Started` |
| **BCK-07** | Security | **MEDIUM** | Static file serving relies on `SimpleHTTPRequestHandler.translate_path` without defense-in-depth relative path validation. | `web_app.py` | Add explicit assertion that resolved file path is relative to `WEB_DIR` before sending file content. | `Not Started` |
| **BCK-08** | Performance | **MEDIUM** | Background 30-second OneDrive snapshot thread can cause transient SQLite lock contention during heavy burst quote parsing. | `onedrive_state.py` | Implement exponential backoff or use SQLite online backup API (`sqlite3.Connection.backup`) to eliminate read locks during snapshotting. | `Not Started` |
| **BCK-09** | Technical Debt | **MEDIUM** | 800+ lines of historical workbook ingestion staging and preview code exist in `web_app.py` despite being disabled in Front Office workflow. | `web_app.py`, `workbook_import/` | Conditionally load staging routes only when `RFQ_ENABLE_WORKBOOK_IMPORT=1` to minimize server startup surface. | `Not Started` |
| **BCK-10** | Security / Resilience | **MEDIUM** | HTTP request body reader reads raw stream without enforcing max byte ceiling before JSON deserialization. | `web_app.py` | Enforce maximum payload limit (e.g. 10MB) on `_read_body()` to protect against memory exhaustion attacks. | `Not Started` |
| **BCK-11** | Excel Fidelity | **MEDIUM** | `openpyxl` re-serialization in Schema 2 export discards Excel calculation chain (`calcChain.xml`) and custom shape drawing parts. | `rfq_platform/application/flexible_excel.py` | Evaluate porting Schema 2 multi-structure blocks to the zero-dependency surgical zip/ETree writer used in Schema 1. | `Not Started` |
| **BCK-12** | UI/UX | **LOW** | Minor CSS style discrepancies between standard mode (`btn-primary`) and flexible mode buttons and icons. | `web/styles.css`, `web/flexible_quotes.js` | Unify button CSS utility classes and ensure consistent design token application across all tabs. | `Not Started` |
| **BCK-13** | Observability | **LOW** | `ParseDraftStore` and `bbg_previews` drop expired entries silently without emitting metrics or telemetry to operator UI. | `rfq_platform/application/__init__.py` | Add structured logging when draft items expire or are evicted by the LRU capacity limit. | `Not Started` |
| **BCK-14** | Testing Maintenance | **LOW** | Hardcoded `2026-09-23` and `2026-09-24` dates in UAT seed fixtures require manual roll-forward for future fiscal years. | `tests/test_september_data_generation.py`, `tests/fixtures/` | Parameterize fixture generator with dynamic relative fiscal dates. | `Not Started` |
| **BCK-15** | Database Maintenance | **LOW** | SQLite database WAL journal mode lacks automated maintenance script for periodic vacuuming and checkpointing. | `database.py`, `onedrive_state.py` | Add `PRAGMA wal_checkpoint(TRUNCATE)` call during snapshot export or server shutdown. | `Not Started` |
| **BCK-16** | Performance | **INFO** | HTTP server does not compress JSON responses (e.g., multi-month cumulative payload ~150KB). | `web_app.py` | Add optional gzip content-encoding for payloads exceeding 10KB. | `Not Started` |

---

## 2. Priority Phasing & Execution Plan

```
[Phase 1: Tooling & Test Hardening] (Zero Logic Impact)
 └── BCK-03: Create root pytest.ini
 └── BCK-14: Parameterize fixture dates
 └── BCK-15: Add WAL checkpointing

[Phase 2: Master Excel & Counterparty Alignment]
 └── BCK-01: Decide and document Live_Summary contract; clean or wire dead code
 └── BCK-02: Connect flexible_excel.py to dynamic counterparty directory
 └── BCK-11: Investigate unified zip/XML exporter for Schema 2

[Phase 3: Security & Network Safeguards]
 └── BCK-04: Implement loopback binding validation and session token
 └── BCK-07: Add path traversal assertion in static handler
 └── BCK-10: Enforce maximum request body size limits

[Phase 4: Architecture Consolidation]
 └── BCK-05: Decompose web_app.py into modular blueprints
 └── BCK-06: Align 5-pillar composite ranking across Schema 1 and Schema 2
 └── BCK-08: Migrate OneDrive snapshot to SQLite online backup API
 └── BCK-09: Decouple workbook import staging routes
 └── BCK-12: Unify UI design tokens
```
