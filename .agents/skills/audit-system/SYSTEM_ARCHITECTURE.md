# System Architecture Documentation
**Counterparty RFQ Performance Automation Platform**  
**Group Corporate Treasury & Tax (GCEM) — Crude Oil Brent Hedging Desk**  
**Document Revision:** 2.0 (Post-Audit Baseline)  
**Status:** Canonical System Architecture

---

## 1. System Purpose & Operational Context

The **Counterparty RFQ Performance Automation Platform** is an enterprise-grade financial analytics and workflow automation system built specifically for the **PETRONAS Group Corporate Treasury & Tax (GCEM)** Crude Oil Brent Hedging Desk.

The primary operational mandate of the platform is to automate, govern, and audit the end-to-end execution of **Brent Asian Put Spread (APO)** options Request for Quote (RFQ) exercises. The system enables front-office hedging operators to:
1. Formulate structured multi-period hedging requests across multiple delivery tenors and strike intervals.
2. Ingest, parse, and verify multi-dealer responses from unstructured sources (Bloomberg chat, emails, pricing runs).
3. Capture real-time market volatility surfaces and benchmark pricing from Bloomberg OVML / Screen Automation.
4. Execute real-time relative value analytics, computing net put spread premiums, market deltas, and 5-pillar composite ordinal rankings.
5. Maintain immutable cumulative monthly performance scorecards, eliminating manual transcription errors.
6. Generate audit-compliant master Excel workbooks adhering to PETRONAS Treasury 40 Golden Rules.
7. Coordinate dual-operator workflows across corporate desktop environments with OneDrive state synchronization and Read-Only Viewer safeguards.

---

## 2. High-Level Architecture Diagram

The system is organized according to **Clean Architecture** principles, maintaining strict separation between pure domain rules, application use cases, infrastructure adapters, and user interfaces.

```mermaid
flowchart TB
    subgraph UI_Layer ["Presentation Layer (Web UI & Operator Desktop)"]
        BrowserUI["Modern Dark-Mode Web Client (HTML5 / Vanilla JS / CSS3)"]
        Launcher["Desktop Shell Launcher (start.bat / desktop-launcher.ps1)"]
    end

    subgraph Interface_Layer ["Interface & Routing Layer (HTTP / API)"]
        HttpServer["Python ThreadingHTTPServer (web_app.py: DashboardHandler)"]
        StaticServer["Static Asset Dispatcher (/web)"]
        ApiRouter["JSON REST Router (/api/*)"]
    end

    subgraph App_Layer ["Application Services Layer (Use Cases)"]
        SessionService["Session Management & Lifecycle (session_manager.py)"]
        ParserService["Quote Parsing & Disambiguation (cp_parser/factory.py)"]
        BenchmarkService["Bloomberg Benchmark Capture (bbg_extractor.py / bbg_ovml_bot.py)"]
        AnalyticsService["5-Pillar Ranking & Quantiles (analytics_engine.py / dashboard_metrics.py)"]
        FlexibleApp["Flexible Multi-Structure Engine (rfq_platform/application/*)"]
        ScopeService["Dynamic Counterparty Scope (analysis_scope.py)"]
        OneDriveCoordinator["OneDrive Snapshot Sync (onedrive_state.py)"]
    end

    subgraph Domain_Layer ["Core Domain Layer (Pure Business Logic)"]
        DomainStructures["PutSpreadStructure & DeliveryPeriod (structures.py)"]
        DomainRules["5-Pillar Weight Rules & Ties (rules.py)"]
        DomainCP["Counterparty Classification & Registry (counterparties.py)"]
        DomainSnapshot["Revision Fingerprinting & Hash Chains (structure_snapshot.py)"]
    end

    subgraph Infra_Layer ["Infrastructure & Persistence Layer"]
        SQLiteRepo["SQLite WAL Database (Schema Version 9) (database.py)"]
        RevisionStore["Immutable Revision Store (revision_store.py)"]
        ExcelWriterS1["Legacy Master Excel Exporter (Zip + XML Surgery) (excel_writer.py)"]
        ExcelWriterS2["Flexible Multi-Structure Exporter (openpyxl) (flexible_excel.py)"]
        SharedState["OneDrive Shared State (.sqlite snapshots + manifest)"]
    end

    BrowserUI <-->|HTTP / JSON REST| HttpServer
    Launcher -->|Configures & Spawns| HttpServer
    HttpServer --> StaticServer
    HttpServer --> ApiRouter

    ApiRouter --> SessionService
    ApiRouter --> ParserService
    ApiRouter --> BenchmarkService
    ApiRouter --> AnalyticsService
    ApiRouter --> FlexibleApp
    ApiRouter --> ScopeService

    SessionService --> SQLiteRepo
    SessionService --> RevisionStore
    FlexibleApp --> DomainStructures
    AnalyticsService --> DomainRules
    ScopeService --> DomainCP
    RevisionStore --> DomainSnapshot

    SQLiteRepo --> OneDriveCoordinator
    OneDriveCoordinator --> SharedState
    FlexibleApp --> ExcelWriterS2
    SessionService --> ExcelWriterS1
```

---

## 3. Technology Stack

| Layer | Component | Technology / Library | Architectural Rationale |
|:---|:---|:---|:---|
| **Runtime** | Core Engine | Python 3.10+ (Tested on 3.14.7) | Enterprise desktop standard; zero external binary compiler dependencies. |
| **HTTP Server** | Web API & Static Hosting | Standard Library `http.server.ThreadingHTTPServer` | Self-contained, lightweight runtime; zero pip installation overhead for basic serving. |
| **Database** | Persistence & Audit | SQLite 3 with Write-Ahead Logging (`WAL`) | Embedded serverless database, zero administrative overhead, ACID transactional guarantees. |
| **Excel Handling** | Schema 1 (Standard) | Standard Library `zipfile` + `xml.etree.ElementTree` | Surgical XML editing; protects pre-existing formulas, macros, drawing objects, and formats without re-serializing. |
| **Excel Handling** | Schema 2 (Flexible) | `openpyxl` 3.1+ | Robust programmatic authoring of dynamic multi-block structure grids and formulas. |
| **Market Data** | Bloomberg Scraping | Python `subprocess` / Playwright / Selenium / OCR | Automated screen scraping and valuation extraction from Bloomberg Terminal OVML screens. |
| **Frontend** | User Interface | Vanilla JavaScript (ES6+), Modern CSS3, HTML5 | Zero build-step requirement (no Webpack, Vite, or Node.js runtime needed); instant loading. |
| **Typography** | Typography & Icons | Inter, JetBrains Mono, Custom SVG Vector Icons | High-density data scannability; tabular numerals prevent tabular visual jitter during pricing updates. |
| **Desktop Integration** | Launcher & Sync | Windows CMD (`start.bat`) + PowerShell (`desktop-launcher.ps1`) | Native Windows enterprise desktop integration; automatic path resolution and role assignment. |

---

## 4. Directory Structure

```
Counterparty-RFQ-Performance-Automation-Platform/
├── .agents/                               # Antigravity agent skills, rules, and governance specs
├── analytics_engine.py                    # Schema 1 calculation engine: 5 pillars, ranking, quantiles
├── bbg_client.py                          # Bloomberg Desktop API adapter (legacy)
├── bbg_diagnostics.py                     # Bloomberg capture screen diagnostics & field mapping
├── bbg_extractor.py                       # Bloomberg BOP and OVML text parser
├── bbg_ovml_bot.py                        # Automated Bloomberg Terminal interaction bot
├── bbg_time.py                            # Bloomberg timestamp parsing & timezone conversion
├── business_rules.py                      # Core business constants & tolerances
├── config/                                # Local path overrides and configuration files
├── counterparty_store.py                  # Dynamic counterparty directory & classification registry
├── cp_parser/                             # Multi-dealer quote parsing engine
│   ├── base.py                            # Abstract parser base class
│   ├── factory.py                         # Regex-driven CP detector and parser registry
│   ├── models.py                          # Data models: SessionConfig, Quote, Candidate, ParseContext
│   └── parsers/                           # 15 dealer-specific parsing strategies
├── dashboard_metrics.py                   # Treasury metrics, quantile distribution, pairwise comparison
├── database.py                            # SQLite database schema (Schema 9), migrations, session repo
├── excel_reader.py                        # Master workbook reader and cell mapping extractor
├── excel_writer.py                        # Schema 1 surgical XML Excel exporter
├── onedrive_state.py                      # Local SQLite snapshot publisher & OneDrive sync coordinator
├── operator_identity.py                   # Windows username and domain identity detector
├── revision_store.py                      # SHA-256 immutable revision store & staging audit events
├── rfq_platform/                          # Clean Architecture domain & Schema 2 implementation
│   ├── domain/                            # Pure domain entities: structures, rules, counterparties
│   ├── application/                       # Flexible RFQ application services (quotes, comparison, excel)
│   └── infrastructure/                    # Schema 2 storage, schema versioning, local capture
├── session_manager.py                     # High-level RFQ session lifecycle manager
├── start.bat                              # Enterprise desktop launcher & environment validator
├── tests/                                 # Pytest test suite (91 files, 884 tests)
├── web/                                   # Frontend web application (Vanilla JS, CSS3, HTML5)
│   ├── index.html                         # SPA root markup
│   ├── app.js                             # Schema 1 frontend controller
│   ├── flexible_quotes.js                 # Schema 2 frontend controller
│   └── styles.css                         # Dark theme design system & layout
└── exports/                               # Generated Excel workbook export directory
```

---

## 5. Core Domain Models

### 5.1 Structure Schema Models (Schema 2)
```python
@dataclass(frozen=True)
class DeliveryPeriod:
    period_id: str         # Unique identifier, e.g. "P1"
    label: str             # Front office label, e.g. "1H'27", "Q1'27"
    start_date: date       # Period start date, e.g. 2027-01-01
    end_date: date         # Period end date, e.g. 2027-06-30
    delivery_type: str     # "half_year", "quarter", "calendar_year", "month"

@dataclass(frozen=True)
class PutSpreadStructure:
    structure_id: str      # Unique identifier, e.g. "S1"
    period_id: str         # References DeliveryPeriod.period_id
    buy_put_strike: Decimal   # Upper strike, e.g. Decimal("87.00")
    sell_put_strike: Decimal  # Lower strike, e.g. Decimal("77.00")
    contract_type: str     # "APO_PUT_SPREAD"
```

### 5.2 Pricing & Benchmark Models
```python
@dataclass
class Quote:
    structure_id: str          # References PutSpreadStructure
    buy_put_premium: Decimal   # Premium paid for upper put
    sell_put_premium: Decimal  # Premium received for lower put
    net_premium: Decimal       # Calculated: buy_put - sell_put
    swap_ref: Decimal          # Brent swap reference level
    quoted_at: datetime        # Timestamp quote received

@dataclass
class Benchmark:
    structure_id: str          # References PutSpreadStructure
    atm_vol: Decimal           # At-The-Money implied volatility
    upper_vol: Decimal         # Volatility at buy strike
    lower_vol: Decimal         # Volatility at sell strike
    net_premium: Decimal       # Bloomberg calculated net premium
    swap_ref: Decimal          # Bloomberg underlying swap reference
    valuation_at: datetime     # Timestamp of market snapshot
```

### 5.3 Revision & Audit Model
```python
@dataclass(frozen=True)
class RevisionRecord:
    revision_id: str           # SHA-256 fingerprint of business payload
    session_id: str            # RFQ Session identifier (e.g. "2026-09-23-1")
    parent_revision_id: str    # Hash chain link to previous revision
    created_at: datetime       # UTC timestamp
    created_by: str            # Operator Windows account
    event_type: str            # "create", "approve", "modify", "rollback"
    payload_json: str          # Normalized JSON representation
```

---

## 6. Data Pipelines

### Pipeline A: RFQ Setup & Structure Definition
1. **Operator Input:** Trader specifies delivery periods and strike pairs in the Web UI.
2. **Validation:** `validate_request()` validates that buy strikes exceed sell strikes ($K_{\text{buy}} > K_{\text{sell}}$) and delivery dates do not overlap.
3. **Session Initialisation:** `SessionConfig` is instantiated, assigned a unique sequence number for the date (e.g. `2026-09-23-1`), and persisted to SQLite.

### Pipeline B: CP Parsing, Disambiguation & Verification
1. **Raw Ingestion:** Trader pastes raw text (chat/email) into the parser modal.
2. **Identification:** `CPParserFactory.detect()` scans message headers, signatures, and terminology to identify the counterparty.
3. **Extraction:** Dealer-specific parser runs regular expressions extracting upper put premiums, lower put premiums, net premiums, swap references, and response timestamps.
4. **Disambiguation:** If multiple candidates are extracted, confidence scores are computed. Low-confidence candidates are flagged for operator verification.
5. **Approval:** Trader confirms quotes. The system writes an immutable revision record to `revision_store.py` and clears temporary parse drafts.

### Pipeline C: Bloomberg Benchmark Capture
1. **Trigger:** Trader triggers screen capture or pastes Bloomberg OVML screen data.
2. **Extraction:** `BloombergBOPExtractor` or `bbg_ovml_bot.py` parses the option volatility matrix, extracting strike volatilities, skew, and net option values.
3. **Locking:** Benchmarks are timestamped and locked to the session, preventing market movement from distorting relative comparisons.

### Pipeline D: Live Pricing, Ranking & Analytics
1. **Delta Computation:** Premiums are compared against Bloomberg benchmarks and panel-best quotes.
2. **Ranking Engine:** `analytics_engine.py` evaluates 5-pillar ranks across all active counterparties.
3. **Scope Projection:** `analysis_scope.py` dynamically excludes any deselected counterparties, re-ranking the remaining panel without altering underlying records.

### Pipeline E: Master Excel Export & Synchronization
1. **Schema 1 Export:** `excel_writer.py` opens master template `FY2027 PCHP CP P&R Analysis.xlsx`, unzips XML parts, duplicates the session sheet, injects input cells, clears cached formula errors in populated sheets, preserves protected sheets (`Live Summary`), and re-zips.
2. **Schema 2 Export:** `flexible_excel.py` uses `openpyxl` to clone a prototype sheet, writing 15-row structure blocks and summary scorecard formulas.

---

## 7. Calculation Engine

The platform implements a pure mathematical calculation engine in `analytics_engine.py` and `rfq_platform/application/flexible_comparison.py`.

### 7.1 Net Premium Arithmetic
All arithmetic is executed using Python's arbitrary-precision `Decimal` module:
$$\text{Net Premium} = P_{\text{buy}} - P_{\text{sell}}$$
Where $P_{\text{buy}}$ is the premium for the $K_{\text{buy}}$ put and $P_{\text{sell}}$ is the premium for the $K_{\text{sell}}$ put.

### 7.2 5-Pillar Ordinal Leaderboard Ranking
The official ranking formula aggregates performance across five distinct operational dimensions:
$$\text{Score} = w_{\text{bbg}} R_{\text{bbg}} + w_{\text{best}} R_{\text{best}} + w_{\text{wins}} R_{\text{wins}} + w_{\text{speed}} R_{\text{speed}} + w_{\text{insight}} R_{\text{insight}}$$

**Standard Pillar Weights:**
- **BBG Premium Delta ($R_{\text{bbg}}$):** 20% weight. Measures price competitiveness against market benchmark.
- **Best Quote Delta ($R_{\text{best}}$):** 20% weight. Measures proximity to panel-best quote.
- **Winning Quotes Count ($R_{\text{wins}}$):** 20% weight. Rewards winning individual structure legs.
- **Responsiveness Speed ($R_{\text{speed}}$):** 30% weight. Evaluates elapsed turnaround time from RFQ send time ($T_0$).
- **Front Office Insight ($R_{\text{insight}}$):** 10% weight. Qualitative dealer service and relationship score.

**Dynamic Weight Normalization:**  
If Front Office Insight ratings are incomplete or unavailable, the insight pillar is omitted and measurable weights are proportionally scaled to maintain a 100% total:
$$w_i' = \frac{w_i}{\sum_{j \in \text{Measurable}} w_j}$$

### 7.3 Shared Wins & Price Tie Tolerance
- Minimum price evaluation incorporates `PRICE_TIE_TOLERANCE = 0.0001` ($0.01\text{ cents/bbl}$).
- If:
  $$\text{Price}_A \le \min(\text{Prices}) + \text{Tolerance}$$
  Counterparty A is credited with a winning quote (`best_quote_count += 1`).
- Shared ranks are computed using dense competition ranking.

---

## 8. Excel Integration & `Live Summary` Preservation

### 8.1 Dual Exporter Comparison

| Dimension | Schema 1 Exporter (`excel_writer.py`) | Schema 2 Exporter (`flexible_excel.py`) |
|:---|:---|:---|
| **Mechanism** | Standard library `zipfile` + `xml.etree` | `openpyxl` object model |
| **Formula Handling** | Preserves existing formula strings; injects values | Writes dynamic Excel formula strings |
| **Drawing / Shapes** | Completely preserved (untouched XML parts) | Stripped or simplified by `openpyxl` |
| **`calcChain.xml`** | Explicitly removed to force full Excel recalculation | Removed by `openpyxl` on save |
| **`Live Summary` Sheet** | **Preserved:** Explicitly shielded from edits & cache clearing | **Omitted:** Only daily structure sheets exported |

### 8.2 Architectural Contract for `Live Summary`
The `Live Summary` worksheet represents an executive reporting surface in the master workbook.
- In **Schema 1**, the engine explicitly includes `'Live Summary'` and `'Live_Summary'` in `protected_sheet_names`. These sheets are never overwritten, pruned, or cleaned. When an analyst opens the workbook, Excel recalculates summary formulas across the surviving daily tabs.
- The uncalled method `_build_live_summary_xml` in `excel_writer.py` represents a candidate feature for dependency-free snapshot generation, but current production relies on template formula recalculation.

---

## 9. Session Lifecycle & State Machine

```mermaid
stateDiagram-v2
    [*] --> Draft : Create New RFQ Session
    Draft --> Planning : Define Delivery Periods & Strikes
    Planning --> Active : Save Structure Configuration
    Active --> Benchmarking : Ingest Bloomberg Market Benchmark
    Active --> Parsing : Ingest Counterparty Quotes
    Benchmarking --> Verification : Benchmarks Locked
    Parsing --> Verification : Parse & Disambiguate Quotes
    Verification --> Approved : Operator Confirms & Approves Quotes
    Approved --> Analyzed : Leaderboard & Quantiles Computed
    Analyzed --> Exported : Master Excel Workbook Synchronized
    Exported --> Archived : Snapshot Backed Up to OneDrive
    Archived --> [*]
    
    Active --> Deleted : Soft Delete Session
    Approved --> Active : Rollback Revision
```

---

## 10. Future Architecture Recommendations & Target State

1. **Unified Structure Domain Substrate:**
   - Migrate Schema 1 fixed tenors into the Schema 2 flexible structure representation. This eliminates duplicate route handlers in `web_app.py` and consolidates domain logic into `rfq_platform/domain/`.
2. **Modular API Dispatcher:**
   - Decompose `web_app.py` into specialized blueprint-style handlers (`routes/session_routes.py`, `routes/quote_routes.py`, `routes/benchmark_routes.py`, `routes/export_routes.py`).
3. **Consolidated Excel Engine:**
   - Merge `flexible_excel.py` and `excel_writer.py` into a unified zip/XML streaming exporter that supports both arbitrary structure grids and perfect template preservation without `openpyxl` object model overhead.
4. **Local Loopback Security Layer:**
   - Implement an automated bearer token handshake between `start.bat` and `web_app.py` to cryptographically secure the local HTTP interface against unauthorized network access.
