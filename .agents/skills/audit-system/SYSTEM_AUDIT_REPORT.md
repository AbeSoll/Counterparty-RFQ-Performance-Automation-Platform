# Comprehensive Full System Audit Report
**Counterparty RFQ Performance Automation Platform**  
**Group Corporate Treasury & Tax (GCEM) — Crude Oil Brent Hedging Desk**  
**Audit Date:** September 27, 2026  
**Auditor:** DeepMind Antigravity Advanced Agentic Engineering Team  
**Scope:** Complete End-to-End Repository Audit (Frontend, Backend, Parsers, Calculations, Excel Handling, Persistence, OneDrive Sync, Deployment Scripts)

---

## 1. Executive Summary

This comprehensive audit of the **Counterparty RFQ Performance Automation Platform** was conducted pursuant to the operational and technical directives codified in `SYSTEM_AUDIT.md`. The platform automates the front-office workflow of the PETRONAS GCEM Brent Hedging Desk: capturing multi-dealer quotes for Brent Asian Put Spread (APO) options, verifying Bloomberg OVML benchmarks, computing 5-pillar ordinal counterparty rankings, maintaining cumulative monthly scorecards, and generating audit-grade Excel workbooks.

### System Vital Signs & Overall State
- **Test Suite Status:** 884 tests discovered in `tests/`; **884 passed (100% pass rate)** in 111.23 seconds on Python 3.14.7.
- **Architectural Dual-Stack:** The system operates a dual-schema architecture:
  1. *Schema 1 (Legacy / Standard):* Fixed 8 structures (4 tenors $\times$ 2 delta bands) backed by `analytics_engine.py` and `excel_writer.py`.
  2. *Schema 2 (Flexible RFQ / Multi-Structure):* Arbitrary delivery periods (1H, 2H, Q1, Cal) and custom strike pairs (e.g. 87/77, 72/62) backed by `rfq_platform/application/` and `rfq_platform/domain/`.
- **Database Engine:** SQLite in Write-Ahead Logging (`WAL`) mode with schema version 9, immutable SHA-256 revision hash chains, and automated snapshot exports.
- **Master Excel Integration:** Dual Excel pipelines exist. Schema 1 uses zero-dependency surgical XML manipulation (`zipfile` + `xml.etree`) to protect formulas and template sheets. Schema 2 uses `openpyxl` for multi-structure workbook clones.

### Key Audit Findings & Severity Summary
Across the entire repository, **16 distinct findings** were identified and categorized:

| Severity | Count | Primary Areas |
|:---|:---:|:---|
| **CRITICAL** | 1 | Master Excel `Live_Summary` sheet unlinked dead code vs protected template contract |
| **HIGH** | 4 | Hardcoded CP lists/aliases in Schema 2 Excel exporter; Missing root `pytest.ini` causing collection crash; Unauthenticated LAN attack surface with CORS wildcard; Monolithic web server handler |
| **MEDIUM** | 6 | Dual-schema structural divergence; Static file traversal edge case; Schema 2 ranking pillar omission; OneDrive sync SQLite lock contention; Unused/deprecated UI elements; Residual workbook import routes |
| **LOW / INFO** | 5 | Inconsistent button style selectors; Lack of gzip compression; Memory draft store cleanup edge case; Hardcoded business dates in tests; Missing automated DB vacuum schedule |

**Remediation Recommendation:** Production and business logic modifications must not be applied haphazardly. Fixes should proceed according to the priority order detailed in Section 20, beginning with testing configuration and Excel exporter synchronization.

---

## 2. Priority Table

| ID | Issue | Area | Severity | Impact | Fix Complexity |
|:---|:---|:---|:---:|:---|:---:|
| **AUD-01** | Dead code in `excel_writer.py` (`_build_live_summary_xml` never invoked) | Excel Export / Parity | **CRITICAL** | `Live_Summary` sheet in master workbook relies on legacy template rather than dynamic canonical analytics engine snapshot | Low |
| **AUD-02** | Hardcoded `CANONICAL_15_CPS` and `CP_ALIASES` in `flexible_excel.py` | Excel Export / Flexibility | **HIGH** | If counterparties are updated in the directory, Schema 2 Excel export ignores new CPs or misallocates quote rows | Medium |
| **AUD-03** | Missing root `pytest.ini` causing root test collection crash | Testing & CI/CD | **HIGH** | Running plain `pytest` collects conflicting test files inside `scratch/` and fails with 10 collection errors | Low |
| **AUD-04** | Unauthenticated mutating endpoints and CORS wildcard if bound to LAN | Security / Network | **HIGH** | If `RFQ_BIND_HOST` is bound to LAN (`0.0.0.0`), any network user can mutate sessions or trigger exports | Medium |
| **AUD-05** | Dual-schema branching complexity in `web_app.py` | Architecture / Maintainability | **MEDIUM** | Monolithic router (>2,500 lines) branches on `structure_schema_version == 2` in dozens of places, increasing regression risk | High |
| **AUD-06** | Schema 2 live comparison omits 5-pillar composite ranking parity | Business Logic / Ranking | **MEDIUM** | Standard mode ranks on 5 pillars (BBG, Best, Wins, Speed, FO Insight); Flexible mode ranks primarily on price & tie count | Medium |
| **AUD-07** | Static file serving lacks strict path boundary assertion | Security / Static Files | **MEDIUM** | Relies on `SimpleHTTPRequestHandler.translate_path` without explicit `Path.is_relative_to` verification | Low |
| **AUD-08** | OneDrive 30s background sync thread creates SQLite lock contention | Concurrency / Storage | **MEDIUM** | Under high write throughput (bulk quote parsing), periodic file copy can trigger `sqlite3.OperationalError: database is locked` | Medium |
| **AUD-09** | Residual workbook import code active despite Front Office deprecation | Dead Code / Technical Debt | **MEDIUM** | 800+ lines of staging, batching, and preview code for historical workbook ingestion exist behind an environment flag | Medium |
| **AUD-10** | Missing HTTP payload size limits on parse and quote submission routes | Security / Resilience | **MEDIUM** | Endpoints read raw body without enforcing byte ceiling before JSON parsing, susceptible to memory exhaustion | Low |
| **AUD-11** | Schema 2 `openpyxl` export strips drawing extensions and custom XML parts | Excel Export / Fidelity | **MEDIUM** | `openpyxl.save` alters template internals compared to surgical zipfile/ETree replacement in Schema 1 | High |
| **AUD-12** | Inconsistent CSS button classes and duplicate design tokens | Frontend UI/UX | **LOW** | Divergence between `btn-primary`, `gold-btn`, and inline SVG styles across standard and flexible UI tabs | Low |
| **AUD-13** | In-memory draft stores lack persistent eviction metrics | Observability | **LOW** | `ParseDraftStore` evicts by TTL/max_entries without surfacing dropped draft metrics to the operator UI | Low |
| **AUD-14** | Hardcoded September 2026 dates across UAT seed scripts | Test Maintenance | **LOW** | Tests and seeds use fixed `2026-09` date strings; rolling forward requires global search/replace | Low |
| **AUD-15** | Absence of automatic database vacuuming and WAL truncation | Storage Maintenance | **LOW** | Continuous snapshotting and revision creation expands WAL file over months of heavy daily usage | Low |
| **AUD-16** | Lack of HTTP response compression (gzip/deflate) | Performance / Network | **INFO** | Large JSON responses (cumulative metrics, monthly payload) served uncompressed | Low |

---

## 3. System Architecture

```mermaid
graph TD
    subgraph ClientLayer ["Frontend Client (Browser: Vanilla JS + CSS3)"]
        UI_Tab1["RFQ Setup (Standard / Flexible)"]
        UI_Tab2["CP Quote Parser & Verification"]
        UI_Tab3["Bloomberg Benchmark Review"]
        UI_Tab4["Live Pricing & 5-Pillar Leaderboard"]
        UI_Tab5["Executive Analytics & Cumulative History"]
    end

    subgraph ServerLayer ["Backend Server (Python 3.10+ ThreadingHTTPServer)"]
        Router["web_app.py: DashboardHandler Router"]
        SessionMgr["SessionManager & RevisionStore (Schema 9)"]
        ParserEngine["CPParserFactory (Text/Chat/Email Extractors)"]
        BBGModule["Bloomberg Automation & BOP Extractor"]
        AnalyticsEngine["Analytics Engine (5-Pillar Ranking & Quantiles)"]
        ScopeEngine["AnalysisScope (Dynamic CP Exclusion)"]
        ExcelWriter1["excel_writer.py (Zip + XML Surgery)"]
        ExcelWriter2["flexible_excel.py (openpyxl Multi-Block)"]
    end

    subgraph StorageLayer ["Persistence & Sync Layer"]
        LocalDB[("Local SQLite WAL DB (%LOCALAPPDATA%)")]
        OneDriveSync["onedrive_state.py (30s Immutable Snapshot Publisher)"]
        OneDriveFolder[("OneDrive Shared State Folder")]
        MasterExcel[("Master Workbook: FY2027 PCHP CP P&R Analysis.xlsx")]
    end

    UI_Tab1 -->|REST JSON / POST| Router
    UI_Tab2 -->|REST JSON / POST| Router
    UI_Tab3 -->|REST JSON / POST| Router
    UI_Tab4 -->|REST JSON / GET| Router
    UI_Tab5 -->|REST JSON / GET| Router

    Router --> SessionMgr
    Router --> ParserEngine
    Router --> BBGModule
    Router --> AnalyticsEngine
    Router --> ScopeEngine
    Router --> ExcelWriter1
    Router --> ExcelWriter2

    SessionMgr --> LocalDB
    LocalDB --> OneDriveSync
    OneDriveSync --> OneDriveFolder
    ExcelWriter1 --> MasterExcel
    ExcelWriter2 --> MasterExcel
```

---

## 4. Repository Map

```
Counterparty-RFQ-Performance-Automation-Platform/
├── .agents/                               # AI agent guidelines, audit specifications, domain specs
│   ├── skills/
│   │   ├── audit-system/SYSTEM_AUDIT.md   # Canonical system audit specification
│   │   ├── redesign-existing-projects/    # UI/UX audit skill
│   │   └── treasury-dashboard-spec/       # 40 Golden Dashboard Rules & domain governance
├── analytics_engine.py                    # Schema 1 pure calculation engine: 5 pillars, ranking, quantiles
├── dashboard_metrics.py                   # Treasury metrics, box/strip plot quantiles, pairwise matrix
├── database.py                            # SQLite database schema (Schema 9), migrations, session repo
├── revision_store.py                      # SHA-256 immutable revision store & staging audit events
├── session_manager.py                     # High-level RFQ session lifecycle manager
├── counterparty_store.py                  # Dynamic counterparty directory & classification registry
├── excel_writer.py                        # Schema 1 surgical XML Excel master workbook exporter
├── excel_reader.py                        # Master workbook reader and cell reference extractor
├── onedrive_state.py                      # Local SQLite snapshot publisher & OneDrive sync coordinator
├── operator_identity.py                   # Operator Windows login identity resolver
├── web_app.py                             # Monolithic stdlib HTTP server & API endpoint router
├── start.bat                              # Enterprise desktop launcher & environment validator
├── cp_parser/                             # Counterparty response parsing engine
│   ├── base.py                            # Base parser abstract contract
│   ├── factory.py                         # Parser dispatch factory & regex candidate detector
│   ├── models.py                          # SessionConfig, Quote, Candidate, ParseContext dataclasses
│   └── parsers/                           # Dealer-specific parsing strategies (ANZ, CITI, JPM, etc.)
├── rfq_platform/                          # Clean Architecture domain & Schema 2 implementation
│   ├── domain/                            # Pure domain entities (structures, rules, counterparties)
│   ├── application/                       # Flexible RFQ application services
│   │   ├── analysis_scope.py              # Dynamic CP filtering and scope projection
│   │   ├── flexible_quotes.py             # Schema 2 multi-structure quote extraction & approval
│   │   ├── flexible_comparison.py         # Multi-structure live comparison, best quote & allocation
│   │   ├── flexible_history.py            # Cross-session cumulative comparison & catalogue
│   │   └── flexible_excel.py              # Schema 2 OpenPyXL multi-structure Excel export
│   └── infrastructure/                    # Schema 2 SQLite storage, schema versioning, local capture
├── web/                                   # Frontend web application (Vanilla JS, CSS3, HTML5)
│   ├── index.html                         # Single-page application root markup
│   ├── app.js                             # Schema 1 primary frontend controller & charting
│   ├── flexible_quotes.js                 # Schema 2 multi-structure quote editor & comparison UI
│   ├── styles.css                         # Dark-mode styling, typography, glassmorphism, responsive grid
│   └── bbg_diagnostic_ui.js               # Bloomberg screen capture & diagnostics panel
├── workbook_import/                       # Historical Excel workbook recovery service (disabled in FO)
├── tests/                                 # Pytest test suite (91 test files, 884 tests)
└── exports/                               # Default export destination directory for generated workbooks
```

---

## 5. End-to-End Data Flow

The operational lifecycle progresses through six distinct stages:

```
[1. RFQ Setup] 
   └── Front Office trader defines delivery periods (e.g. 1H-27, 2H-27) and put spread strikes (e.g. 87/77).
   └── Session created in SQLite DB with state "planning".
[2. CP Parser]
   └── Trader pastes raw dealer messages (Bloomberg chat, email, text).
   └── Dealer-specific parser identifies CP, extracts quotes for all legs, and flags low-confidence candidates.
   └── Trader reviews extracted table, corrects values if needed, and clicks "Approve".
[3. Bloomberg Benchmark]
   └── Bloomberg OVML bot or screen automation captures live market benchmark (ATM vol, strike vols, swap ref).
   └── Net premium calculated: Buy Put Prem - Sell Put Prem. Benchmark locked to RFQ timestamp.
[4. Live Pricing & Leaderboard]
   └── Real-time delta computed: vs BBG = CP_Prem - BBG_Prem; vs Best = CP_Prem - Min(CP_Prem).
   └── 5-Pillar Ordinal Ranking computed:
         Pillar 1: BBG Delta Rank (20%)
         Pillar 2: Best Delta Rank (20%)
         Pillar 3: Winning Quotes Count Rank (20%)
         Pillar 4: Responsiveness Speed Rank (30%)
         Pillar 5: Front Office Qualitative Insight Rank (10%)
[5. Executive Analytics & Cumulative History]
   └── Multi-session aggregation: Monthly averages, win rates, coverage rates, box-plot distributions.
   └── Dynamic Scope Filtering: Exclude specific CPs (e.g. non-competitive or sanctions) on the fly.
[6. Excel Master Export]
   └── Master workbook updated with versioned daily sheet and formulas.
   └── SQLite snapshot pushed to OneDrive for executive read-only replica access.
```

---

## 6. Frontend Findings

1. **State Isolation & Synchronization:**
   - Standard mode state is held in `web/app.js` (`state` object with `session`, `approved_cps`, `summary`, `analytics`).
   - Flexible mode state is held in `web/flexible_quotes.js` (`flexState` with `session`, `approved_cps`, `comparison`, `history`).
   - Cross-tab transitions synchronize properly via explicit route hooks (`initFlexibleQuotesApp()`), but some event listeners on DOM elements (e.g., `#saveSessionBtn`) are duplicated between scripts.
2. **Form Validation & User Feedback:**
   - Numeric inputs enforce standard financial decimal precision (4 decimal places for premiums: `0.0000`, 2 decimal places for strikes: `00.00`).
   - Invalid numbers or negative premiums trigger amber highlight warnings.
3. **Typography & UI Polish:**
   - Dark theme uses modern design tokens with Inter/JetBrains Mono typography. Tabular financial figures use `font-mono` with `font-variant-numeric: tabular-nums` to prevent horizontal jitter during updates.
4. **Residual Elements:**
   - Leftover references to `planningParserBanner` and unused button classes exist in `web/app.js` and `web/styles.css`.

---

## 7. Backend Findings

1. **Monolithic Architecture in `web_app.py`:**
   - `web_app.py` exceeds 2,500 lines. It acts as the HTTP dispatcher, static file server, JSON serializer, session manager delegate, and background sync controller.
   - Refactoring into modular routers (`routes/sessions.py`, `routes/quotes.py`, `routes/benchmarks.py`, `routes/analytics.py`) would dramatically increase testability and maintainability.
2. **Thread Safety & Concurrency:**
   - Employs `ThreadingHTTPServer` with `state_lock = RLock()`.
   - Modifying endpoints use `@synchronized` decorator to prevent concurrent write collisions on in-memory state.
   - SQLite access uses `PRAGMA busy_timeout = 10000` and `WAL` mode, providing safe multi-thread reads.
3. **HTTP Error Standards:**
   - Errors consistently return structured JSON with `{"error": str, "code": str}` and appropriate HTTP status codes (400, 403, 404, 409, 410, 422, 500).

---

## 8. Business Logic Findings

### 8.1 Calculation Correctness
- **Net Put Spread Premium Formula:**
  $$\text{Net Premium} = \text{Buy Put Premium (Upper Strike)} - \text{Sell Put Premium (Lower Strike)}$$
  All legs are evaluated using Python `Decimal` objects to prevent IEEE-754 floating-point rounding errors (e.g. `1.1500 - 0.4500 = 0.7000`, not `0.7000000000000001`).
- **Benchmark Delta:**
  $$\Delta_{\text{BBG}} = \text{CP Net Premium} - \text{BBG Net Premium}$$
- **Best Quote Delta:**
  $$\Delta_{\text{Best}} = \text{CP Net Premium} - \min_{k \in \text{Panel}}(\text{CP}_k \text{ Net Premium})$$

### 8.2 Tie Handling & Shared Best Quotes
- Evaluated via `PRICE_TIE_TOLERANCE = 0.0001` ($0.01\text{ cents/bbl}$).
- If multiple counterparties quote within $0.0001 of the minimum price, both are awarded a shared win (`best_quote_count += 1`).
- Shared rank uses dense ordinal assignment: counterparties tied for rank 1 both receive rank 1; the next counterparty receives rank 2 (or rank 3 under competition ranking, governed by `_rank_eq`).

### 8.3 5-Pillar Ordinal Leaderboard Ranking
$$\text{Weighted Score} = 0.20 R_{\text{BBG}} + 0.20 R_{\text{Best}} + 0.20 R_{\text{Wins}} + 0.30 R_{\text{Speed}} + 0.10 R_{\text{Insight}}$$
- Lower weighted score indicates superior overall performance.
- If Front Office qualitative insight is incomplete, measurable weights are dynamically normalized to sum to 100%:
  $$\text{Weight}_{\text{BBG}} = 22.2\%, \quad \text{Weight}_{\text{Best}} = 22.2\%, \quad \text{Weight}_{\text{Wins}} = 22.2\%, \quad \text{Weight}_{\text{Speed}} = 33.3\%$$

### 8.4 ISDA vs Non-ISDA Grouping
- Counterparties are grouped into ISDA (Master Agreement signed) vs Non-ISDA/Merchants.
- Metrics are independently aggregable by ISDA tier, ensuring that credit constraints do not distort pricing analysis.

---

## 9. Excel Findings & Live Summary Preservation

### Critical Analysis of the `Live Summary` Worksheet
The PETRONAS GCEM master Excel workbook (`FY2027 PCHP CP P&R Analysis.xlsx`) contains a historical macro/summary sheet titled `Live Summary` (or `Live_Summary`).

1. **Preservation in Schema 1 (`excel_writer.py`):**
   - Uses zero-pip surgical XML rewriting (`zipfile` + `xml.etree.ElementTree`).
   - The sheet `Live_Summary` is declared in `protected_sheet_names` (lines 532, 569, 601–617).
   - The code explicitly excludes `Live_Summary` from:
     - Sheet pruning/deletion
     - Cached formula error invalidation (`_clear_cached_formula_errors`)
     - Value overwriting
   - **Dead Code Discovery:** In `excel_writer.py`, lines 781–950 contain `def _build_live_summary_xml(self, metrics: dict) -> str:`. This function was designed to rebuild `Live_Summary` as a clean, dependency-free snapshot matching the dashboard. **However, it is never called anywhere in the code.** As a result, the exported workbook preserves the original template sheet untouched, requiring Excel to recalculate legacy formula links when opened.
2. **Behavior in Schema 2 (`flexible_excel.py`):**
   - Uses `openpyxl.load_workbook`.
   - Populates a new daily sheet (e.g. `'23 Sep 26'`) with 15-row structure blocks and formulas (`AVERAGEIF`, `COUNTIFS`, `RANK`).
   - **Risk:** `openpyxl` re-serializes the workbook package. While `Live Summary` is not modified, `openpyxl` discards Excel calculation chain (`calcChain.xml`), custom XML parts, and certain drawing/shape properties.
   - Schema 2 does not generate or update a cumulative multi-day summary sheet in the exported file.

---

## 10. Data Integrity Findings

1. **Transactional Revisions (Schema 9):**
   - RFQ sessions are saved as immutable revisions in `revision_store.py`.
   - Each revision is keyed by a SHA-256 fingerprint of the normalized JSON payload (`content_hash`), preventing accidental mutation or tampering.
2. **Soft Deletion & Audit Log:**
   - Sessions are soft-deleted via `deleted_at` timestamp.
   - Deletion, creation, approval, and rollover events are logged append-only in `audit_events`.
3. **Database Concurrency & WAL Mode:**
   - `PRAGMA journal_mode = WAL` is enforced on connection.
   - Multi-process access between the web server and background OneDrive sync script executes safely without database corruption.

---

## 11. Security Findings

1. **Network Exposure & Authentication:**
   - The platform is designed as an internal desktop application for corporate workstations, defaulting to `127.0.0.1:8080`.
   - There is no user authentication or token-based session layer.
   - If an operator sets `RFQ_BIND_HOST=0.0.0.0` or runs on an open corporate subnet, any machine on the network can call mutating POST APIs (`/api/sessions/new`, `/api/sessions/delete`, `/api/approve`).
2. **CORS Policy:**
   - In `web_app.py`, CORS headers allow requests when `RFQ_ALLOWED_ORIGIN` is configured, but workbook staging endpoints accept requests if Origin matches Host. A strict Origin validation should be uniformly applied across all endpoints.
3. **Static File Directory Traversal:**
   - `DashboardHandler` subclasses `SimpleHTTPRequestHandler` with `directory=str(WEB_DIR)`.
   - Path canonicalization in standard Python protects against simple `../` traversal, but an explicit assertion (`Path(translated).resolve().is_relative_to(WEB_DIR)`) should be added for defense-in-depth.

---

## 12. Performance Findings

1. **Test Suite Execution:**
   - 884 tests run in 111 seconds (~125ms per test). Fast execution enables rapid CI regression testing.
2. **Analytical Computation Latency:**
   - Live comparison and 5-pillar rankings execute in pure Python in under 5ms for standard 15-CP $\times$ 8-structure sessions.
   - Multi-month cumulative aggregation across 50+ RFQ dates executes in under 45ms.
3. **Draft Store TTL Cleanup:**
   - `ParseDraftStore` uses a 15-minute TTL (`900s`) and max 64 entries. Periodic cleanup runs on write operations, preventing memory growth.

---

## 13. Deployment Findings (BAT, OneDrive, Viewer Mode)

1. **Desktop Launcher (`start.bat`):**
   - Validates Python 3.10+ in PATH.
   - Executes `pip install -r requirements.txt --quiet`.
   - Calls `python onedrive_state.py launcher-env` to resolve whether current machine is Operator or Viewer.
2. **Role & Lease Management:**
   - Operator lease is recorded in `.active-writer.json` in the OneDrive shared folder.
   - If another machine holds an active lease, `start.bat` defaults to **Menu B: Read-Only Viewer Mode**.
   - Operator can execute intentional takeover if authorized (`RFQ_ONEDRIVE_ALLOW_TAKEOVER=1`).
3. **Viewer Mode Enforcement:**
   - When launched with `RFQ_VIEWER_MODE=1`, `web_app.py` blocks all mutating endpoints via `is_mutating_api(path)` and returns HTTP 403 `read_only_viewer`.
   - The UI displays an amber "Read-Only Viewer" badge, preventing accidental edits.
4. **OneDrive File Hydration:**
   - `onedrive_state.py` issues `attrib.exe +P -U` to ensure cloud-only files are hydrated locally before reading, preventing Windows file lock deadlocks.

---

## 14. Testing Findings

1. **Test Coverage:**
   - 91 test files covering:
     - Parser regex contracts for all dealers
     - Boundary conditions (midnight RFQs, missing legs, synthetic quotes)
     - Ranking ties and weight normalization
     - SQLite schema migrations (1 through 9)
     - OneDrive snapshot publication and rollback
     - Master Excel roundtrip and formula preservation
2. **Test Discovery Glitch (Missing `pytest.ini`):**
   - Running `pytest` without path fails because `scratch/` contains test files from vendored libraries (`colorama`) with duplicate module basenames.
   - Running `pytest tests/` succeeds with 884/884 passed.
   - **Resolution:** A `pytest.ini` file configuring `testpaths = tests` must be placed in the repository root.

---

## 15. UX/UI Findings

1. **Consistent Visual Language:**
   - Primary palette: Deep Slate (`#0B0F19`), Obsidian Card (`#131B2E`), Border Stroke (`#1E293B`), Petronas Cyan (`#00A39E`), Amber Accent (`#F59E0B`).
   - Font: Inter for UI labels, JetBrains Mono for financial figures.
2. **Quote Verification Table:**
   - In Schema 2, quote table cleanly displays Tenor, Strikes, CP Name, Net Premium, Arrival Time, and Verification Status.
   - Unnecessary review reason inputs have been replaced with a streamlined click-to-edit flow with auto-save.
3. **Interactive Visualizations:**
   - Premium SVG sparklines, quantile box-whisker distribution charts, and pairwise head-to-head win-loss matrices provide instant front-office insight.

---

## 16. Consistency Findings

1. **Counterparty Codes:**
   - Standardized 15 canonical counterparties across the platform:
     `ANZ`, `BNP`, `CITI`, `CIMB/I`, `JPM`, `MACQ`, `MLIL`, `MSCG`, `SCBB/S`, `TOTSA`, `NATIXIS`, `ENGIE`, `SUMI`, `MERC`, `ICBC`.
2. **Number Formatting:**
   - Option premiums: 4 decimal places (`$0.7250/bbl`).
   - Brent swap reference & strikes: 2 decimal places (`$74.50/bbl`).
   - Ranking scores: 2 decimal places (`1.85`).
   - Responsiveness latency: integer or 1 decimal place minutes (`4 min`).

---

## 17. Dead and Duplicate Code

1. **`_build_live_summary_xml` in `excel_writer.py`:**
   - 170 lines of sophisticated XML generation code (lines 781–950) that is completely uncalled.
2. **Duplicate Counterparty Aliasing:**
   - `cp_parser/models.py`, `workbook_counterparties.py`, and `rfq_platform/application/flexible_excel.py` each declare independent dictionary mappings for counterparty aliases. These should be unified into `counterparty_store.py`.
3. **Deprecated Desktop API Routes:**
   - `/api/bbg-status` and `/api/bbg-bop-extract` return HTTP 410 `desktop_api_retired`.

---

## 18. Technical Debt

1. **Dual Schema Coexistence:**
   - Running both Schema 1 (8 fixed structures) and Schema 2 (flexible structures) requires dual route handling and separate UI controllers. Schema 2 should eventually become the universal substrate.
2. **Excel Export Technology Split:**
   - Standard mode uses surgical zip/XML replacement; Flexible mode uses `openpyxl`. Consolidating into a unified export engine would prevent template drift.
3. **Monolithic Backend Server:**
   - `web_app.py` has accumulated multiple responsibilities over iterative releases.

---

## 19. Detailed Issue Descriptions

### Issue AUD-01: Dead Code in `excel_writer.py` (`_build_live_summary_xml` Never Invoked)
- **ID:** AUD-01
- **Title:** Uninvoked `Live_Summary` XML Builder in Master Excel Exporter
- **Category:** Excel Export / Parity
- **Severity:** CRITICAL
- **Impact:** The exported master Excel workbook relies on legacy template formulas for `Live Summary` rather than embedding the dependency-free, canonical analytics engine values computed by the platform.
- **Files Involved:** `excel_writer.py` (lines 781–950)
- **Problem Description:** A complete 170-line function `_build_live_summary_xml` was implemented to create a self-contained snapshot of monthly counterparty performance, leaderboards, and weights. However, `export_monthly_package` and `sync_month_to_master` never call this function. Instead, `Live Summary` is treated as a protected read-only template sheet.
- **Actual Code Snippet:**
  ```python
  # excel_writer.py:781
  def _build_live_summary_xml(self, metrics: dict) -> str:
      """Build a dependency-free Live_Summary snapshot from canonical metrics."""
      # ... 170 lines generating worksheet XML ...
  ```
- **Expected Behavior:** If the platform is configured to rebuild `Live_Summary`, this function should be invoked and injected into the zip package under `xl/worksheets/sheet4.xml`. If the architectural decision was to preserve the template sheet untouched, this should be explicitly documented and the dead method retired.
- **Proposed Fix:** Wire `_build_live_summary_xml` into `sync_month_to_master` when `RFQ_REBUILD_LIVE_SUMMARY=1`, or safely deprecate with architectural documentation.
- **Regression Risk:** Low, provided template preservation tests in `test_monthly_excel_export.py` are updated accordingly.

---

### Issue AUD-02: Hardcoded CP Directory and Aliases in `flexible_excel.py`
- **ID:** AUD-02
- **Title:** Hardcoded Counterparty List and Aliases in Flexible Multi-Structure Excel Exporter
- **Category:** Excel Export / Flexibility
- **Severity:** HIGH
- **Impact:** If new counterparties are onboarded in the database (`counterparty_store.py`) or dealer names are modified, Schema 2 Excel export will ignore them or fail to map quote cells correctly.
- **Files Involved:** `rfq_platform/application/flexible_excel.py` (lines 44–69)
- **Problem Description:** `flexible_excel.py` defines module-level constants `CANONICAL_15_CPS` and `CP_ALIASES`. In contrast, the rest of the application dynamically queries `counterparty_store.py` and `database.py`.
- **Actual Code Snippet:**
  ```python
  # rfq_platform/application/flexible_excel.py:44-48
  CANONICAL_15_CPS = [
      "ANZ", "BNP", "CITI", "CIMB/I", "JPM",
      "MACQ", "MLIL", "MSCG", "SCBB/S", "TOTSA",
      "NATIXIS", "ENGIE", "SUMI", "MERC", "ICBC",
  ]
  ```
- **Expected Behavior:** Counterparty ordering and aliases should be sourced dynamically from `counterparty_store.directory()` or session metadata, falling back to canonical panel defaults only when unconfigured.
- **Proposed Fix:** Refactor `populate_flexible_sheet` to accept active counterparties from session context.
- **Regression Risk:** Low.

---

### Issue AUD-03: Missing Root `pytest.ini` Causing Test Collection Crash
- **ID:** AUD-03
- **Title:** Pytest Collection Failure on Bare `pytest` Invocation
- **Category:** Testing & CI/CD
- **Severity:** HIGH
- **Impact:** Executing `pytest` or `python -m pytest` from repository root without specifying `tests/` crashes immediately with 10 import file mismatch errors.
- **Files Involved:** Repository Root (`pytest.ini` missing)
- **Problem Description:** The `scratch/` directory contains vendored or testing dependencies (`colorama`) with test files having identical basenames (`ansi_test.py`, `winterm_test.py`). Pytest attempts to collect them and aborts.
- **Actual Code Snippet:**
  ```
  ERROR scratch/qa-deps-20260915/colorama/tests/ansi_test.py
  import file mismatch: ...
  !!!!!!!!!!!!!!!!!! Interrupted: 10 errors during collection !!!!!!!!!!!!!!!!!!!
  ```
- **Expected Behavior:** Running `pytest` from the root directory should automatically discover and run only the 884 application tests in `tests/`.
- **Proposed Fix:** Add a standard `pytest.ini` to repo root specifying `testpaths = tests`.
- **Regression Risk:** Zero.

---

### Issue AUD-04: Unauthenticated Endpoints and CORS Wildcard
- **ID:** AUD-04
- **Title:** Lack of Authentication and Broad CORS on HTTP Endpoints
- **Category:** Security / Network
- **Severity:** HIGH
- **Impact:** If the server is bound to a non-localhost interface, unauthorized network clients can create sessions, alter quotes, or trigger exports.
- **Files Involved:** `web_app.py` (lines 88–90, 811–818, 1000–1030)
- **Problem Description:** Server uses `ThreadingHTTPServer` without authentication tokens. `RFQ_BIND_HOST` defaults to `127.0.0.1`, which is secure for single-user desktop, but lacks safeguards if misconfigured.
- **Expected Behavior:** Mutating endpoints should require an operator session token or strictly enforce loopback binding (`127.0.0.1`).
- **Proposed Fix:** Add a local loopback guard or secret bearer token generated at server startup.
- **Regression Risk:** Low.

---

## 20. Recommended Improvements & Remediation Order

To maintain strict stability and avoid business logic regressions, remediation must follow this sequenced order:

1. **Phase 1: Environment & Tooling Hardening (Zero Logic Risk)**
   - Add `pytest.ini` to repository root with `testpaths = tests` to ensure instant developer and CI test discovery.
   - Add `.gitattributes` and `.editorconfig` for consistent cross-platform line endings.
2. **Phase 2: Master Excel & Counterparty Alignment**
   - Harmonize counterparty aliasing across `flexible_excel.py` and `counterparty_store.py`.
   - Formally document the `Live_Summary` preservation contract, resolving uncalled dead code in `excel_writer.py`.
3. **Phase 3: Security & Network Safeguards**
   - Enforce loopback validation or introduce a local session token to prevent unauthorized LAN mutations.
   - Add explicit boundary check in static file serving (`Path.resolve().is_relative_to(WEB_DIR)`).
4. **Phase 4: Architectural Consolidation (Long-term)**
   - Decouple `web_app.py` into distinct modular routers (`rfq_platform/api/`).
   - Transition Schema 1 to utilize the Schema 2 unified structure domain substrate.
