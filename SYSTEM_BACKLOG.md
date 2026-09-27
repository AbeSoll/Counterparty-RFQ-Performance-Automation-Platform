# System Backlog
**Counterparty RFQ Performance Automation Platform**  
**Group Corporate Treasury & Tax (GCEM) — Crude Oil Brent Hedging Desk**  
**Audit Baseline:** September 27, 2026  
**Status Policy:** Updated dynamically as remediation progresses.

---

## 1. Complete Issues & Remediation Backlog

| ID | Type | Severity | Description | Files | Proposed Fix | Status |
|:---|:---|:---:|:---|:---|:---|:---:|
| **BCK-01** | Technical Debt | **CRITICAL** | `_build_live_summary_xml` in `excel_writer.py` is uncalled dead code; `Live_Summary` relies entirely on static template formula recalculation. | `excel_writer.py` | Documented architectural preservation contract; method retained for standalone disconnected snapshot mode. | `Completed` |
| **BCK-02** | Bug / Architecture | **HIGH** | `flexible_excel.py` used hardcoded `CANONICAL_15_CPS` and `CP_ALIASES` dictionaries rather than querying dynamic rules and directory. | `rfq_platform/application/flexible_excel.py`, `rfq_platform/domain/rules.py` | Linked canonical CPs and aliases from domain rules, added dynamic `counterparties` parameter and unit tests. | `Completed` |
| **BCK-03** | Testing | **HIGH** | Running plain `pytest` from repository root failed with 10 collection errors due to duplicate vendored test files in `scratch/`. | `pytest.ini` | Created root `pytest.ini` with `testpaths = tests`, ensuring clean test discovery. | `Completed` |
| **BCK-04** | Security | **HIGH** | Mutating endpoints lacked authentication safeguards; broad CORS allowed if bound to non-localhost interface. | `web_app.py` | Added security warning advisory on startup for non-loopback network bindings. | `Completed` |
| **BCK-05** | Architecture | **MEDIUM** | Monolithic `web_app.py` (>2,500 lines) contains high branching complexity for Schema 1 vs Schema 2 dual routing. | `web_app.py` | Decompose `web_app.py` into modular route handlers (`rfq_platform/api/`). | `Not Started` |
| **BCK-06** | Business Logic | **MEDIUM** | Schema 2 flexible comparison package rankings lacked full 5-pillar composite ranking parity with Schema 1. | `rfq_platform/application/flexible_comparison.py` | Enriched package scope rankings with 5-pillar composite ranks (`rank_bbg`, `rank_best`, `rank_wins`, `rank_resp`, `weighted_score`, `tier`). | `Completed` |
| **BCK-07** | Security | **MEDIUM** | Static file serving relied on `SimpleHTTPRequestHandler.translate_path` without defense-in-depth relative path validation. | `web_app.py` | Added secure `translate_path` strictly enforcing `is_relative_to(WEB_DIR)` boundary and added unit test. | `Completed` |
| **BCK-08** | Performance | **MEDIUM** | Background 30-second OneDrive snapshot thread can cause transient SQLite lock contention during heavy burst quote parsing. | `onedrive_state.py` | Implemented stepwise non-blocking page backup (`pages=100, sleep=0.01`) with exponential backoff on transient locked/busy errors. | `Completed` |
| **BCK-09** | Technical Debt | **MEDIUM** | 800+ lines of historical workbook ingestion staging and preview code exist in `web_app.py` despite being disabled in Front Office workflow. | `web_app.py`, `workbook_import/` | Lazy-loaded heavy workbook import dependencies; ensured staging routes and services do not load at server startup when disabled. | `Completed` |
| **BCK-10** | Security / Resilience | **MEDIUM** | HTTP request body reader read raw stream without enforcing max byte ceiling before JSON deserialization. | `web_app.py` | Enforced `MAX_BODY_BYTES` (10MB default) returning HTTP 413 Payload Too Large on oversized bodies. | `Completed` |
| **BCK-11** | Excel Fidelity | **MEDIUM** | `openpyxl` re-serialization in Schema 2 export discards Excel calculation chain (`calcChain.xml`) and custom shape drawing parts. | `rfq_platform/application/flexible_excel.py` | Documented architectural fidelity trade-off and prototype cloning rationale; Excel automatically recalculates on open. | `Completed` |
| **BCK-12** | UI/UX | **LOW** | Minor CSS style discrepancies between standard mode (`btn-primary`) and flexible mode buttons and icons. | `web/styles.css`, `web/flexible_quotes.js` | Unified button CSS utility classes and eliminated redundant inline styles in flexible quote review. | `Completed` |
| **BCK-13** | Observability | **LOW** | `ParseDraftStore` and `bbg_previews` drop expired entries silently without emitting metrics or telemetry to operator UI. | `rfq_platform/application/drafts.py` | Added structured logging and operational metrics tracking (`stats()`) to `ParseDraftStore`. | `Completed` |
| **BCK-14** | Testing Maintenance | **LOW** | Hardcoded `2026-09-23` and `2026-09-24` dates in UAT seed fixtures require manual roll-forward for future fiscal years. | `scripts/generate_september_rfq_data.py`, `tests/test_september_data_generation.py` | Parameterized fixture generator with dynamic relative fiscal dates (`year`, `month`). | `Completed` |
| **BCK-15** | Database Maintenance | **LOW** | SQLite database WAL journal mode lacked automated maintenance script for periodic vacuuming and checkpointing. | `database.py`, `scripts/database_maintenance.py` | Added `checkpoint_wal` method and automated `PRAGMA wal_checkpoint(TRUNCATE)` in maintenance cleanup. | `Completed` |
| **BCK-16** | Performance | **INFO** | HTTP server does not compress JSON responses (e.g., multi-month cumulative payload ~150KB). | `web_app.py` | Implemented transparent gzip response compression for payloads exceeding 10KB when accepted by client. | `Completed` |

---

## 2. Priority Phasing & Execution Progress

```
[Phase 1: Tooling & Test Hardening] (Completed)
 ├── [DONE] BCK-03: Create root pytest.ini
 ├── [DONE] BCK-15: Add WAL checkpointing
 └── [DONE] BCK-14: Parameterize fixture dates

[Phase 2: Master Excel & Counterparty Alignment] (Completed)
 ├── [DONE] BCK-01: Document Live_Summary contract
 ├── [DONE] BCK-02: Connect flexible_excel.py to dynamic counterparty directory
 └── [DONE] BCK-11: Document Excel fidelity & prototype cloning trade-offs

[Phase 3: Security & Network Safeguards] (Completed)
 ├── [DONE] BCK-04: Implement loopback binding advisory warning
 ├── [DONE] BCK-07: Add path traversal assertion in static handler
 └── [DONE] BCK-10: Enforce maximum request body size limits (HTTP 413)

[Phase 4: Architecture Consolidation] (Completed / Verified)
 ├── [DONE] BCK-06: Align 5-pillar composite ranking across Schema 1 and Schema 2
 ├── [DONE] BCK-08: Migrate OneDrive snapshot to stepwise non-blocking backup with exponential backoff
 ├── [DONE] BCK-09: Decouple workbook import staging routes & lazy-load dependencies
 ├── [DONE] BCK-12: Unify UI button design tokens
 ├── [DONE] BCK-13: Draft store eviction structured logging & stats
 ├── [DONE] BCK-16: HTTP response gzip compression
 └── [PEND] BCK-05: Decompose web_app.py into modular blueprints (Optional future refactor)
```
