# SYSTEM AUDIT REPORT — Counterparty RFQ Performance Automation Platform

**Audit date:** 2026-09-27
**Repository:** `C:\Users\soleh\Documents\GitHub\Counterparty-RFQ-Performance-Automation-Platform`
**Revision audited:** commit `ee2197d` (branch `main`)
**Method:** Phase-1 read-only investigation per `.agents/skills/audit-system/SYSTEM_AUDIT.md`. Five parallel audit streams (deployment/domain, backend/HTTP, parser/BBG, frontend, Excel) with direct code reading, non-destructive inspection (stdlib `zipfile`/regex, in-memory `openpyxl`), grep-verified dead-code claims, and empirical verification of every High claim. **No production files were modified, created, or deleted during this audit.**
**Deliverables:** this report, `SYSTEM_ARCHITECTURE.md`, `SYSTEM_BACKLOG.md`, `REGRESSION_CHECKLIST.md`.

---

## How to read this report

**Classification labels** (per SYSTEM_AUDIT.md §32):

| Label | Meaning |
|---|---|
| CONFIRMED BUG | Traced in code and shown to misbehave — a defect. |
| CONFIRMED (doc drift) | Code is the truth; a document/README contradicts it. |
| CONFIRMED GAP | A required safety/behaviour property is verifiably absent. |
| POTENTIAL BUG | Defect only reachable under specific (often rare) conditions. |
| DESIGN RISK | Works today, but the design invites failure; may be deliberate. |
| CODE QUALITY ISSUE | Maintainability/consistency problem, no current functional impact. |
| UX ISSUE | User-facing confusion or inconsistency. |
| IMPROVEMENT | Nice-to-have; no defect. |
| WITHDRAWN | Reported during the audit, then refuted by independent verification (retained for traceability). |

**Severity** (per §30): Critical / High / Medium / Low. Severity counts business risk, not fixing effort.

**Finding ID prefixes:** `DD` = domain/deployment, `BE` = backend, `EX` = Excel, `FE` = frontend, `PB` = parser/BBG.

---

# Executive Summary

The platform is a single-operator, locally hosted internal tool (Python stdlib HTTP server + vanilla-JS frontend + SQLite source of truth + OneDrive snapshot replication + Excel workbook generation). Its **core state architecture is sound**: SQLite is reloaded from disk at the start of every request, the revision system enforces optimistic concurrency with revision tokens, evidence tables are frozen by database triggers, viewer mode is fail-closed, capture endpoints are origin/hardened, and the standard-mode Excel engine surgically patches OOXML so the controlled `Live Summary` sheet is preserved byte-for-byte (guarded by tests). The audit found **no Critical issues and no path by which an unapproved parse can be persisted**.

However, the audit found **104 active findings**. The systemic problems concentrate in four areas:

1. **The flexible-mode (schema v2) Excel path is a second, weaker export pipeline.** It re-serializes the entire workbook with `openpyxl` (`flexible_excel.py:265,283`), violating the spirit of the "do not modify the controlled Live Summary" requirement at the XML level (EX-01), and its export **leaks the prototype day's counterparty quotes** ('23 Sep 26', 16 blocks of cached values) into every distributed workbook because the target region is never cleared (EX-02). It also has none of the standard engine's safety net: no atomic publish, no validation, no lock, no backup, no protected-path check, no `RFQ_EXPORT_DIR` support (EX-03/04/09/10). There is **no flexible-mode Live Summary regression test**.
2. **Two analytics implementations can disagree about the same number.** `/api/summary` and the monthly Excel pair each quote with its BBG benchmark **without any strike/structure comparison** (`analytics_engine.py:250-253,581-595`), while `/api/dashboard` rigorously rejects mismatched strikes (`dashboard_metrics.py:225-345`). Managers can be shown a numeric benchmark delta in summary/Excel where the dashboard says "not comparable" (PB-01 — High). Legacy and flexible engines are switched by schema version with rank/tie rules that differ (exact equality vs 0.0001 tolerance, DD-02; BE-12).
3. **Silent failure and false-success UX.** Session-list/session-data load failures show nothing to the operator (FE-04 — High); reset reports success on HTTP error (FE-01 — High); the monthly Excel export shows a success toast on a fixed 2.5 s timer regardless of the result (FE-08); `/api/cp-disposition` failures are console-only (FE-20). The backend converts malformed JSON bodies to `{}` silently (BE-02) and lets any non-`ImportFailure` exception abort the connection with no JSON envelope (BE-07).
4. **Deployment and data-hygiene debt.** The launcher `pip install`s on every start (`start.bat:32`), hardcodes port 8080 in three places despite `RFQ_PORT` support (DD-05), and runs offline mode with the live DB inside the repository tree (DD-06). **Real pricing data is committed to git** — DB backups, session JSONs, 5 workbook exports, 46 reference screenshots, and a 23.7 MB UAT snapshot with 15 RFQs / 344 quotes (DD-07 — High), and a **signed Power Automate webhook URL remains in git history** (`action-script.py`, commit `07b0859` — DD-08 — High; value redacted, rotation required at source).

Additional notable items: the parser silently strips negative signs and parentheses from prices (`"-5.00"` becomes `5.0`, then passes the `> 0` approval check — PB-02); the parser hardcodes year 2027 throughout, a rollover time-bomb (PB-03); the browser has no CSRF/Origin validation on general mutating POSTs (BE-10); ~40 dead/duplicate code sites and duplicate CSS blocks (~131 lines identical, FE-16) raise maintenance cost.

### Finding counts

| Class | Count |
|---|---|
| **Active findings** | **104** |
| — Critical | 0 |
| — High | 9 |
| — Medium | 52 |
| — Low | 43 |
| Withdrawn after verification | 1 (BE-01) |

**High findings (9):** DD-07, DD-08 (data in git / exposed secret) · EX-01, EX-02 (flexible Live Summary re-serialization / prototype data leak) · FE-01, FE-04, FE-09, FE-22 (false success, silent staleness, flexible workflow stubs, token-less benchmark writes) · PB-01 (divergent BBG-delta policy).

### Verified strengths (no findings)

- Revision-token optimistic concurrency on all 9 mutation paths with in-transaction re-validation (409 `RFQ_CONFLICT`/`RFQ_DELETED`).
- Evidence tables frozen and hard deletes blocked by SQLite triggers; soft-delete tombstones; schema migrations stepwise with pre-migration backups (current `SCHEMA_VERSION=9`).
- Viewer mode fail-closed POST allowlist (403 for everything else); capture endpoints enforce loopback peer + Host allowlist + `X-RFQ-Capture` + `Sec-Fetch-Site` + Origin.
- OneDrive single-writer discipline: local live DB, checksum-verified immutable snapshots, one-shot takeover authorization, backup-before-handover, atomic manifest rewrite.
- Standard-mode Excel: surgical OOXML patching; `Live Summary` byte-identity guarded by `tests/test_workbook_roundtrip.py:72-76` and `tests/test_monthly_excel_export.py:52-58`; atomic temp+validate+`os.replace` publish.
- v2 flexible quote path uses exact Decimal arithmetic (`localcontext(prec=100)`) with no tolerance assumed; unapproved data never persisted (TTL in-memory draft stores only).
- All SQL parameterized (including dynamically built IN-clauses); no `eval`/`exec`/`pickle`/`os.system` in production code; loopback bind by default; CORS single-origin opt-in.
- Test baseline green: 592 `unittest` OK; 884 `pytest` passed + 419 subtests; `node --check` clean across 12 JS files.

### Audit integrity note

Every High claim was independently re-verified before publication. **One agent finding was refuted and withdrawn (BE-01 — monthly-export insight scores were claimed to read a frozen legacy table; empirically disproven via MRO ordering and a live insert/read test — see "Withdrawn Findings")** and **one finding was downgraded (FE-02, Medium → Low)**. No other severity was changed from the verified stream reports.

---

# Priority Table (all active findings)

Ordered by severity, then ID. "Impact" is business impact; "Fix Complexity" is Low / Medium / High (— = accepted by design, no fix recommended).

| ID | Issue | Area | Severity | Impact | Fix Complexity |
|----|-------|------|----------|--------|----------------|
| DD-07 | Real RFQ business data tracked in git (DB backups, session JSONs, exports, screenshots, 23.7 MB UAT snapshot) | Data | High | High | Medium |
| DD-08 | Signed Power Automate webhook URL in git history (commit 07b0859, `action-script.py`); value redacted | Security | High | High | Low |
| EX-01 | Flexible export re-serializes the controlled Live Summary via openpyxl load/save | Excel | High | High | High |
| EX-02 | Flexible export leaks prototype ('23 Sep 26') quote data into distributed workbooks | Excel | High | High | Medium |
| FE-01 | `handleResetSession` reports success on a failed reset | Frontend | High | High | Low |
| FE-04 | Session list / session data load failures are silent (console-only) | Frontend | High | High | Low |
| FE-09 | Flexible mode: approve and benchmark-save hard-blocked ("Phase 3/4"); BBG table not re-rendered after flexible save | Frontend | High | High | Medium |
| FE-22 | Both `/api/bbg-benchmark` writers bypass revision tokens (raw fetch, two implementations) | Frontend | High | High | Medium |
| PB-01 | BBG-delta eligibility policy divergent: analytics pairs quotes with no strike/structure check | Business Logic | High | High | Medium |
| DD-01 | README documents stale ranking weights (25/25/40/10) vs canonical 20/20/20/30/10 | Business Logic | Medium | Medium | Low |
| DD-02 | Flexible mode ignores the 0.0001 tie tolerance (exact Decimal equality) | Business Logic | Medium | Medium | Low |
| DD-04 | `pip install` on every launch, including RPA and pytest dependencies | Deployment | Medium | Medium | Medium |
| DD-05 | Port 8080 hardcoded in launcher, browser open, and mutex despite `RFQ_PORT` support | Deployment | Medium | Medium | Low |
| DD-06 | Offline mode writes the live DB inside the repo tree; fresh clone silently starts empty | Deployment | Medium | Medium | Medium |
| DD-09 | OneDrive publisher failures printed to stderr only; no UI surface | Deployment | Medium | Medium | Medium |
| DD-11 | Writer takeover has no authentication beyond env flag + menu prompt | Security | Medium | Medium | Medium |
| BE-02 | `_read_body` silently converts malformed JSON to `{}` | Backend | Medium | Medium | Low |
| BE-03 | Unbounded request body read; `Content-Length` trusted verbatim | Backend | Medium | Medium | Low |
| BE-05 | Exception text leaked to clients in four endpoints | Backend | Medium | Low | Low |
| BE-07 | Unhandled exceptions abort the connection instead of a JSON 500 | Backend | Medium | Medium | Low |
| BE-08 | `_auto_sync_master` swallows all failures into a 200 envelope | Backend | Medium | Medium | Medium |
| BE-10 | No CSRF/Origin/Host validation on general mutating POSTs (capture endpoints have it) | Backend | Medium | Medium | Low |
| BE-11 | Single global lock serializes every request; slow exports stall the whole UI | Backend | Medium | Medium | Medium |
| BE-12 | Dual analytics implementations selected by schema version can diverge | Backend | Medium | Medium | High |
| BE-13 | Duplicated validation and persistence logic across layers (dealer stripping, insight validation, panel resolution) | Backend | Medium | Low | Medium |
| EX-03 | Flexible export has no atomic publish, validation, backup, lock, or protected-path check | Excel | Medium | Medium | Medium |
| EX-04 | Flexible export ignores `RFQ_EXPORT_DIR` | Excel | Medium | Low | Low |
| EX-05 | Clean-template exports ship a Live_Summary that is reference-broken (#REF!) | Excel | Medium | Medium | High |
| EX-06 | Standard prototype fallback targets `sheet3.xml`, which is Live Summary in `Analysis 2.xlsx` | Excel | Medium | Medium | Low |
| EX-09 | Flexible save silently drops workbook-level OOXML parts (customXml 12→0, calcChain, sharedStrings) | Excel | Medium | Medium | High |
| EX-10 | Cloned flexible sheets lose data validations and autoFilter | Excel | Medium | Medium | Medium |
| EX-11 | No flexible sync-to-master or backups; different accumulation model | Excel | Medium | Medium | Medium |
| EX-18 | Tests write exports into the real `exports/` directory | Testing | Medium | Low | Low |
| FE-05 | Duplicate function declarations (7 utilities + 1 ranking helper shadowed) | Frontend | Medium | Medium | Low |
| FE-06 | `showConfirmDialog` fails open (destructive actions auto-approve if modal DOM missing) | Frontend | Medium | Medium | Low |
| FE-07 | Treasury Analytics: export/print/modal controls never rendered (features unreachable) | Frontend | Medium | Medium | Low |
| FE-08 | `handleExportMasterExcel` shows a time-based, unconditional success toast | Frontend | Medium | Medium | Low |
| FE-12 | Hidden-but-interactive ISDA filter with invisible counts | Frontend | Medium | Low | Low |
| FE-13 | Monthly metric sort lacks the `overall` option the daily view has | Frontend | Medium | Low | Low |
| FE-14 | `state.allCpSortMode` shared between Daily and Monthly views | Frontend | Medium | Medium | Low |
| FE-15 | Fixed-width/overflow risks at 100% zoom (three tables pinned at min-width 1500px) | Frontend | Medium | Medium | Medium |
| FE-16 | Duplicated CSS blocks, including a 131-line character-identical duplicate | Frontend | Medium | Low | Medium |
| FE-17 | 15-CP palette and ISDA classification hardcoded in two frontend files | Frontend | Medium | Low | Low |
| FE-18 | `RFQAnalytics` compute/render pipeline effectively dead | Frontend | Medium | Low | Low |
| FE-20 | `/api/cp-disposition` errors are console-only | Frontend | Medium | Medium | Low |
| FE-21 | Analytics placeholder + planning banner destroyed at mount (detached node writes) | Frontend | Medium | Low | Low |
| FE-25 | Unguarded `addEventListener` chains abort on one missing/renamed ID | Frontend | Medium | Medium | Low |
| FE-26 | Terminology drift across HTML and JS (ISDA Banks / counterparts / CP; BBG / Bloomberg; Live Comp / Live Comparison) | UX | Medium | Low | Low |
| FE-28 | No unsaved-navigation protection (no `beforeunload` while ratings are dirty) | Frontend | Medium | Medium | Low |
| FE-29 | Excel export ignores the active analysis scope (`analysis_mode`/`structure_key` not sent) | Frontend | Medium | Medium | Low |
| FE-31 | Heterogeneous cache-busting (`?v=1`…`?v=20260927clean2`) risks mixed-version frontends | Frontend | Medium | Medium | Low |
| FE-34 | `renderPlanningStructuresCard` never called; planning banners always hidden | Frontend | Medium | Low | Low |
| PB-02 | `clean_price` strips negative signs/parentheses; `safe_float` masks failures with 0.0 | Business Logic | Medium | High | Low |
| PB-03 | Hardcoded year 2027 across tenor parsing and BBG structure defaults | Business Logic | Medium | High | Medium |
| PB-04 | Shipped `config/ovml_coords.json` lacks `schema_version`; fallback path always fails | Business Logic | Medium | Medium | Low |
| PB-05 | Duplicate coordinates in `ovml_coords_soleh.json` defeat readback distinctness | Business Logic | Medium | Medium | Low |
| PB-07 | Blanket exception swallow in base parser yields "no quotes" with no cause | Business Logic | Medium | Medium | Low |
| PB-08 | Band widths hardcoded to -5/-10 in parser internals | Business Logic | Medium | Medium | Medium |
| PB-10 | Session structural edits orphan benchmarks/approved quotes; no optimistic concurrency on session save | Business Logic | Medium | Medium | Medium |
| PB-11 | RPA types into whatever window has focus; no foreground verification | Business Logic | Medium | Medium | Medium |
| PB-15 | MERC deactivated in store but canonical/active via legacy fallback | Business Logic | Medium | Medium | Low |
| DD-03 | Tolerance literals duplicated outside canonical rules module; one float comparison | Business Logic | Low | Low | Low |
| DD-10 | Up-to-30 s OneDrive loss window on crash (accepted, documented) | Deployment | Low | Low | — |
| DD-12 | `rfq_platform/infrastructure/` has no `__init__.py` (namespace package, inconsistent) | Backend | Low | Low | Low |
| DD-13 | `structure_storage.py:75` accesses `repository._connection()` private member | Backend | Low | Low | Low |
| DD-14 | Flexible package rankings use float deltas rounded to 4 dp; synthetic counters hardcoded 0 | Business Logic | Low | Low | Medium |
| DD-15 | Machine-specific calibration file committed (`config/ovml_coords_soleh.json`) | Security | Low | Low | Low |
| DD-16 | Responsiveness basis differs between modes (`first_quoted_at` vs RFQ.A) | Business Logic | Low | Low | Low |
| DD-17 | Viewer bootstrap `empty_viewer_database` proceeds to launch without prominent warning | Deployment | Low | Low | Low |
| BE-04 | `_handle_delete_session` ignores the delete result (phantom deletes report success) | Backend | Low | Low | Low |
| BE-06 | `/api/export-excel` failure path never logs a traceback | Backend | Low | Low | Low |
| BE-09 | Monthly export overlays the in-memory session instead of the persisted row | Backend | Low | Low | Low |
| BE-14 | `_json_response` performs an extra DB read on every successful response | Performance | Low | Low | Low |
| BE-15 | `get_workbook_import_service` lazy init is unlocked (defense-in-depth gap) | Backend | Low | Low | Low |
| BE-16 | Layer violation: `/api/counterparties` opens repository internals directly | Backend | Low | Low | Low |
| BE-17 | Viewer deployments: `/api/sessions/load` mutates shared global state | Backend | Low | Low | Medium |
| EX-07 | Dead code that would replace the controlled Live Summary (`_build_live_summary_xml`) | Excel | Low | Low | Low |
| EX-08 | Stale sync lock can block all future syncs (no TTL) | Excel | Low | Low | Low |
| EX-12 | Sheet naming divergence between standard and flexible modes | Excel | Low | Low | Medium |
| EX-13 | Retired reader leaves unreachable code; import framework gated off | Excel | Low | Low | Low |
| EX-14 | Stale defined names in `export_template_v1.xlsx` (localSheetId 6-8 on 6 sheets) | Excel | Low | Low | Low |
| EX-15 | Exports and backups accumulate without pruning | Excel | Low | Low | Low |
| EX-16 | Float vs exact-decimal inputs in the flexible writer | Excel | Low | Low | Medium |
| EX-17 | `activeTab` handling parity between modes | Excel | Low | Low | Low |
| FE-02 | `state.currentSessionId` read but never assigned (dead fallback; downgraded from Medium) | Frontend | Low | Low | Low |
| FE-03 | `#rankingTag` handler targets a non-existent element | Frontend | Low | Low | Low |
| FE-10 | `idx++` dead increment in `buildRequestedStructures` | Frontend | Low | Low | Low |
| FE-11 | Magic fallback timestamps ('16:34:59', '16:54:31') presented as real times | Frontend | Low | Low | Low |
| FE-19 | `#liveExactLegs` element never created; "Show legs" toggle is a no-op | Frontend | Low | Low | Low |
| FE-23 | Native `alert`/`confirm` mixed with the custom dialog | UX | Low | Low | Low |
| FE-24 | `import.js` runs in sloppy mode (statement before `'use strict'`) | Frontend | Low | Low | Low |
| FE-27 | `#monthlySummaryStatusText` initial text already mismatches JS wording | Frontend | Low | Low | Low |
| FE-30 | `/api/insight-ratings/reset` in whitelist but never called | Frontend | Low | Low | Low |
| FE-32 | `session_dropdown.js` exports only `withDisplaySequences`; `updateButtonLabel` call is a permanent no-op | Frontend | Low | Low | Low |
| FE-33 | `renderAnalyticsDashboard(true)` argument discarded by no-arg definition | Frontend | Low | Low | Low |
| FE-35 | Duplicate analytics listeners registered for absent elements | Frontend | Low | Low | Low |
| FE-36 | `getCanonical15Summaries` dead in-app (browser-extension compat name) | Frontend | Low | Low | Low |
| FE-37 | `import.css` duplicated generations and conflicting focus outlines | Frontend | Low | Low | Low |
| FE-38 | Multiple stale-request sequences but no abort (`AbortController` unused) | Performance | Low | Low | Medium |
| PB-06 | Parser version divergence 2.1.0 vs 2.2.0 | Business Logic | Low | Low | Low |
| PB-09 | CP alias divergence: `PTLCL` only in v2 map; `_get_parser` skips normalization | Business Logic | Low | Low | Low |
| PB-12 | Fixed sleeps instead of poll-until-stable in RPA captures | Business Logic | Low | Low | Medium |
| PB-13 | `subprocess.check_output("whoami", shell=True)` fallback in bot helper | Business Logic | Low | Low | Low |
| PB-14 | Dead `PYTHON_PATH` constant (Android NDK path) in CLI | Business Logic | Low | Low | Low |

---

# 3. System Architecture

## 3.1 High-Level Overview

The platform is a **single-operator desktop application** with a browser-based front end. There is no cloud service, no external database, and no build step. The operator double-clicks `start.bat`; a Python `ThreadingHTTPServer` starts on `127.0.0.1:8080` and serves static assets plus a JSON API. All state lives in a local SQLite database (`%LOCALAPPDATA%\PETRONAS\RFQPlatform\rfq_platform.db`) that is periodically snapshotted to OneDrive for viewer laptops.

```
┌──────────────────────────────────────────────────────────────────────────────┐
│ Operator's browser — http://localhost:8080                                    │
│   web/index.html + 18 vanilla-JS files (global-namespace IIFEs, no bundler)   │
└───────────────────────────────┬──────────────────────────────────────────────┘
                                │ fetch() JSON  (rfqFetch wrapper, CSRF-ish token)
┌───────────────────────────────▼──────────────────────────────────────────────┐
│ web_app.py — ThreadingHTTPServer, @synchronized global RLock                  │
│   GET/POST routing · viewer-mode 403 gate · loopback/DNS-rebinding check      │
├──────────────┬───────────────┬─────────────────┬─────────────────────────────┤
│ Session mgmt │ Analytics     │ Excel pipeline  │ Bloomberg / Parser           │
│ session_     │ analytics_    │ excel_writer.py │ bbg_ovml_bot.py (RPA)        │
│ manager.py   │ engine.py     │ (surgical OOXML)│ flexible_benchmarks.py       │
│              │ dashboard_    │ flexible_excel  │ cp_parser/ (text parser)     │
│              │ metrics.py    │ .py (openpyxl)  │ flexible_quotes.py           │
└──────┬───────┴───────┬───────┴────────┬────────┴─────────────┬───────────────┘
       │               │                │                      │
┌──────▼───────┐ ┌─────▼──────┐  ┌──────▼───────┐  ┌───────────▼──────────────┐
│ rfq_platform │ │ rfq_platform│  │ exports/*.xlsx│  │ Bloomberg Terminal (RPA) │
│ /domain      │ │ /application│  │ + master WB   │  │ Excel / clipboard        │
│ rules.py     │ │ /infra      │  └──────┬───────┘  └──────────────────────────┘
│ structures.py│ │ SQLite repo │         │
└──────────────┘ └─────┬───────┘         │
                       │                 │
              ┌────────▼────────┐  ┌─────▼──────────────────────┐
              │ SQLite schema 9 │  │ OneDrive snapshot replica  │
              │ WAL, revisions  │──▶ manifest rfq-onedrive-      │
              │ (single writer) │  │ snapshot-v1 · viewer mode  │
              └─────────────────┘  └────────────────────────────┘
```

## 3.2 Layer Inventory

| Layer | Technology | Key Files | Notes |
|---|---|---|---|
| Front end | Vanilla JS/CSS, no framework, no build | `web/*.js` (18 files), `web/index.html`, `web/*.css` | Scripts loaded sequentially in `index.html`; state in module-level globals + `localStorage` |
| HTTP server | Python stdlib `ThreadingHTTPServer` | `web_app.py` (~2500 lines) | One global `RLock` serialises all mutating handlers; per-request DB reload |
| Session/repository | SQLite (WAL), schema v9, revision snapshots | `session_manager.py`, `database.py`, `revision_store.py`, `rfq_platform/infrastructure/` | `SQLiteSessionRepository` → `RevisionRepositoryMixin` → `LegacySQLiteSessionRepository` MRO |
| Domain rules | Pure Python, Decimal-based | `rfq_platform/domain/rules.py`, `structures.py`, `benchmark.py`; facade `business_rules.py` | Single canonical policy module; `RANKING_POLICY_VERSION "r4-weighted-ranks-v1"` |
| Analytics | Deterministic ranking engine | `analytics_engine.py`, `dashboard_metrics.py` | Two parallel computations (see §7); shared canonical constants |
| Excel export | Standard: stdlib `zipfile`+regex OOXML surgery; Flexible: `openpyxl` full re-serialisation | `excel_writer.py`, `rfq_platform/application/flexible_excel.py` | Standard path preserves the Live Summary sheet byte-for-byte; flexible path does not (EX-01) |
| Parser | Regex/heuristic text parsing | `cp_parser/` package (~20 modules), `flexible_quotes.py` | Standard v1/v2 engines + flexible `exact-quotes-v3`; confidence + manual-review flags |
| Bloomberg capture | Desktop RPA (pyautogui/keyboard/clipboard) | `bbg_ovml_bot.py`, `local_capture.py`, `flexible_benchmarks.py` | Screen-scrape with readback verification; ESC kill switch; `save_deal` enforced False |
| Replication | OneDrive snapshot folder + JSON manifest | `onedrive_state.py` | Local DB is always the writer; viewers restore checksum-verified snapshots read-only |
| Deployment | BAT + PowerShell | `start.bat`, `scripts/desktop-launcher.ps1` | Modes: Operator / Viewer / Takeover / Offline; `pip install` on every launch |
| Tests | unittest + pytest + node --check | `tests/` (unit, integration, architecture) | 592 unittest OK; 884 pytest passed + 419 subtests; `tests/test_architecture.py` asserts facade thinness |

## 3.3 Two RFQ Modes

| Aspect | Standard (legacy) | Flexible (v2) |
|---|---|---|
| Session schema | v1: tenors × ATM-minus-bands (Jan27/Feb27/Mar27/Q127 × -5/-10) | v2: explicit strikes, put spreads, delivery periods with monthly quantities |
| Quote parsing | `cp_parser` engines v1/v2 + manual ingest | `flexible_quotes.py` `exact-quotes-v3`, no tolerance assumed, FO review queue |
| Ranking | R4 weighted ordinal pillars, tie tolerance 0.0001 | Reuses legacy weighted ranking but exact Decimal equality (DD-02) |
| Excel | Surgical OOXML, Live Summary preserved byte-for-byte | openpyxl load/save, no preservation guarantee (EX-01) |
| Benchmark | `dashboard_metrics.py` with strike-match tolerance | `flexible_benchmarks.py` exact evidence validation |

## 3.4 Request Lifecycle (mutating endpoint)

1. `do_POST` → viewer-mode 403 gate (`web_app.py:146-155`) → loopback/Host check for capture endpoints (`:1651-1654`).
2. `@synchronized` acquires the global `RLock` (`:299-349`); handler reloads session state from SQLite (`:338-341`).
3. Handler validates input, mutates domain objects, persists through `session_manager` → `RevisionRepositoryMixin` (revision snapshot + legacy table mirrored where migration allows).
4. `ImportFailure` is converted to JSON status (`:342-346`); any other exception propagates to stdlib handler and drops the connection (BE-07).
5. `_json_response` writes JSON (+ optional CORS header only if `RFQ_ALLOWED_ORIGIN` set).

---

# 4. Repository Map

```
Counterparty-RFQ-Performance-Automation-Platform/
├── start.bat                      # entry point; launcher hand-off, mode menus, pip install, python web_app.py
├── web_app.py                     # HTTP server: routing, auth gates, all API handlers (~2500 lines)
├── web/                           # front end (served statically)
│   ├── index.html                 # single page; all panels; script load order
│   ├── app.js                     # main controller (~6000 lines, largest file)
│   ├── analytics.js               # chart pipeline (mostly dead; only destroyAllCharts used)
│   ├── flexible_*.js              # flexible mode: composer, quotes, comparison, benchmarks, review
│   ├── counterparties.js          # CP directory + categories
│   ├── date_format.js             # timestamp formatting (MYT)
│   ├── bloomberg.js               # BBG review UI
│   ├── treasury_dashboard.js      # audit governance modal (dead path)
│   ├── session_dropdown.js        # RFQ selector
│   └── *.css                      # layout/theme/import styles
├── rfq_platform/                  # clean-architecture package (in-progress migration)
│   ├── domain/                    # rules.py (canonical policy), structures.py, benchmark.py
│   ├── application/               # flexible_excel.py, structure_composer.py, structure_snapshot.py, analysis_scope.py
│   └── infrastructure/            # SQLite repositories (no __init__.py — DD-12)
├── cp_parser/                     # standard-mode parsing engines v1/v2 + normalizers + models
├── analytics_engine.py            # R4 ranking, BBG deltas, cumulative summaries
├── dashboard_metrics.py           # dashboard-scope comparison with strike-match tolerance
├── excel_writer.py                # surgical OOXML writer (stdlib only) — Live Summary guardian
├── session_manager.py             # session CRUD, insight scores, monthly aggregation facade
├── database.py                    # legacy SQLite layer (schema, migrations)
├── revision_store.py              # revision snapshots mixin (current writer of truth)
├── onedrive_state.py              # single-writer snapshot replication + viewer bootstrap
├── bbg_ovml_bot.py                # Bloomberg RPA job runner (screen capture + readback)
├── flexible_benchmarks.py         # flexible-mode benchmark capture/review
├── flexible_comparison.py         # flexible live comparison + panel summaries
├── flexible_quotes.py             # flexible quote parsing (exact-quotes-v3)
├── config/                        # coordinates, structures, shared-state-path (ovml_coords*.json)
├── templates/                     # export template + master workbook templates
├── data/                          # local databases, session JSON backups, workbooks (gitignored except legacy)
├── exports/                       # generated Excel outputs (gitignored)
├── docs/                          # operational docs incl. onedrive-local-mode.md
├── scripts/                       # desktop-launcher.ps1, maintenance helpers
├── tests/                         # unittest + pytest suites incl. test_architecture.py
├── requirements.txt               # runtime deps (incl. RPA stack — DD-04)
└── FY2027 PCHP CP P&R Analysis.xlsx   # reference workbook (default export template)
```

**Size profile:** ~300 tracked files; `web/app.js` and `web_app.py` are the two monoliths (~6000 and ~2500 lines). The `rfq_platform/` package is the migration target; `business_rules.py` (8 lines) is a pure re-export facade asserted by `tests/test_architecture.py`.

**Files that must never be casually edited:**

| File | Why |
|---|---|
| `excel_writer.py` | Live Summary byte-for-byte preservation logic; guarded by `tests/test_workbook_roundtrip.py` and `tests/test_monthly_excel_export.py` |
| `rfq_platform/domain/rules.py` | Canonical policy (CP universe, weights, tolerances); both analytics paths depend on it |
| `revision_store.py` | Schema-7+ triggers make legacy tables read-only; revision snapshots are the write path |
| `onedrive_state.py` | Single-writer invariants; mistakes here risk data loss across machines |
| `config/ovml_coords.json` (schema v4) | RPA screen coordinates; schema mismatch aborts capture (PB-04) |

---

# 5. End-to-End Data Flow

## 5.1 Standard RFQ — capture to export

```
1. Session creation          index.html "New RFQ" → POST /api/sessions/save
                             → session_manager.save → SQLite (v1 schema) + revision snapshot
2. Quote ingestion           Operator pastes/imports bank replies
                             → POST /api/parse (cp_parser v1/v2 by CP)
                             → quotes with confidence + issues; manual verification UI
3. Benchmark (BBG)           Bloomberg terminal → RPA capture (bbg_ovml_bot.run-job)
                             → readback verification → POST /api/bbg-benchmark (flexible) or
                               /api/save-bbg-benchmark (standard, revision-gated)
4. Analytics                 GET /api/summary + /api/dashboard
                             → analytics_engine (rankings, winners, cumulative) and
                               dashboard_metrics (strike-matched BBG deltas) — TWO paths (PB-01)
5. Live Comparison           Frontend panel reads /api/summary; no server recomputation
6. Excel export              POST /api/export-excel (single) or /api/export-monthly-excel
                             → excel_writer.export_session / export_monthly_master
                             → surgical OOXML edit of prototype sheets → validate_package
                             → os.replace atomic publish to exports/
7. Master sync               Session update triggers _auto_sync_master (web_app.py:1463-1481)
                             → same excel_writer master path
8. Replication               onedrive_state publisher thread (30 s) snapshots DB to OneDrive
```

## 5.2 Flexible RFQ — capture to export

```
1. Configuration             structure_composer.preview_configuration → preview_hash
                             → apply_configuration (hash match + change reason + impact_confirmed)
                             → v2 session snapshot with exact strikes and monthly quantities
2. Quote ingestion           flexible_quotes.parse (exact-quotes-v3): multi-layout, buy=max/sell=min,
                             duplicates collapsed, unmapped lines → FO review queue
                             → approval requires terms_confirmed + arithmetic status resolved
3. Benchmark                 flexible_benchmarks: job validation (bbg-screen-…, save_deal=False),
                             clipboard evidence, provenance methods; no RFQ-date substitution
4. Comparison                flexible_comparison: net ≥ 0 filter, sort by (net, quoted_at, cp),
                             exact-equality ties, delta vs BBG with per-leg barrels
5. Excel export              rfq_platform/application/flexible_excel.py
                             → openpyxl load_workbook(template) → clone prototype sheet
                             → wb.save  (full re-serialisation — Live Summary NOT preserved, EX-01)
6. Replication               Same OneDrive publisher as standard mode
```

## 5.3 Data ownership

| Data | Owner | Durability |
|---|---|---|
| Sessions, quotes, reviews, verdicts | SQLite local DB (revisions) | WAL + snapshot replication; 30 s loss window (DD-10) |
| Insight scores | Revision snapshots (`save_insight_scores`) | Legacy table `fo_insight_ratings` is frozen read-only by triggers (BE-01 REFUTED — revision path is live) |
| BBG benchmarks | Revision snapshots per session | Evidence + provenance retained |
| Excel outputs | `exports/` on the writing machine | Regenerable from DB; not replicated |
| Master workbook | `data/workbooks/` | File-locked (`_master_lock` O_EXCL) during write |
| Viewer state | OneDrive snapshot (immutable) + `latest.json` | Checksum-verified restore; read-only API gate |

## 5.4 Front-end → API surface (representative)

| UI action | Endpoint | Notes |
|---|---|---|
| Load session | `POST /api/sessions/load` | Viewer-allowed |
| Save session | `POST /api/sessions/save` | Writer only; revision snapshot |
| Parse quotes | `POST /api/parse` | Loopback-checked |
| Verify/approve quotes | `POST /api/quotes/verify`, `/api/quotes/approve` | Validation incl. price > 0 check (PB-02 blind spot) |
| Summary analytics | `GET /api/summary` | Ranking + cumulative; exception text leaked (BE-05) |
| Dashboard scope | `GET /api/dashboard` | Strike-matched deltas |
| Save BBG benchmark | `POST /api/bbg-benchmark` | Raw `fetch` on front end, bypasses token wrapper (FE-22) |
| Export single | `POST /api/export-excel` | Viewer-allowed |
| Export monthly | `POST /api/export-monthly-excel` | Viewer-allowed |
| Reset session | `POST /api/reset-session` | No `res.ok` check on front end (FE-01) |
| Generate commentary | `POST /api/generate-commentary` | Viewer-allowed |
| Delete session | `POST /api/delete-session` | Result ignored server-side (BE-04) |

Full 57-endpoint inventory: see §6 (Frontend Findings) and the API call table referenced there.

---

# 6. Frontend Findings

Scope: `web/` — 18 JS files loaded unconditionally by `index.html`, plus the separate `import.html` workspace. All findings verified by reading actual code paths in the current working tree. Severity note: FE-06 reported as Medium (was Medium-High), FE-23 and FE-37 as Low (were Low-Medium) after final severity normalisation; the priority table at the top of this report reflects the final values.

## 6.1 High and Medium findings (full 12-field format)

**FE-01 — `handleResetSession` reports success on failure** · CONFIRMED BUG · **High**
- **Affected files:** `web/app.js:2789-2802`
- **Current behaviour:** `const data = await res.json();` (L2790) is never used; there is no `res.ok` check; the catch at L2800 shows a generic toast; the success toast at L2798 fires unconditionally after `await`.
- **Expected behaviour:** Check `res.ok` (or a server status field) before the success toast; surface the server's error text on failure.
- **Root cause:** Missing response-status validation; success UI driven by control flow, not by outcome.
- **Evidence:** app.js:2789-2802 (no status check anywhere in the handler).
- **Business impact:** Operator believes a session reset succeeded while the server rejected the request; subsequent parse/approve operations proceed on stale data.
- **Recommended fix:** Guard the success toast behind `res.ok && data.status === 'ok'`; render the server's `detail`/`error` in the failure toast.
- **Regression risk:** Low — single handler, no downstream contract.
- **Testing required:** Force 4xx/5xx from `/api/reset-session` (e.g. stop server mid-flow) and confirm failure toast + no state mutation.

**FE-04 — Session list/data load failures are silent (console-only)** · CONFIRMED BUG · **High**
- **Affected files:** `web/app.js:1362-1364` (`loadSessionList`), `web/app.js:1459-1461` (`loadSessionData`)
- **Current behaviour:** Both catches log to `console.error` only; the session picker and session data silently remain stale; no error state is rendered.
- **Expected behaviour:** User-visible error state with a retry affordance.
- **Root cause:** Catch blocks treat network/API failure as non-operational events.
- **Evidence:** app.js:1362-1364, 1459-1461 — no toast/DOM write in either catch.
- **Business impact:** The most dangerous silent failure class in this tool: operator works from stale session data (or an empty picker) believing it is current, then makes decisions/edits against the wrong state.
- **Recommended fix:** Add a persistent error banner in the session tab + retry button; distinguish "load failed" from "no sessions".
- **Regression risk:** Low-Medium — touches session bootstrap; keep the console logging.
- **Testing required:** Kill the server (or return 500) during `loadSessionList`/`loadSessionData`; verify visible error and that a retry recovers.

**FE-05 — Duplicate function declarations** · CODE QUALITY ISSUE · **Medium**
- **Affected files:** `web/app.js:5165-5182` + `5184-5201` (`getDimensionSortedMonthlyRankings`); `web/app.js:5734-5987` (seven utilities declared twice: `formatDateDDMMYYYY`, `formatDeltaValue`, `rfqDateLabel`, `rfqDropdownLabel`, `classificationMeta`, `escHtml`, `showConfirmDialog`)
- **Current behaviour:** Both copies are defined; the later declaration silently shadows the earlier one.
- **Expected behaviour:** One definition per function; dead copy removed.
- **Root cause:** Append-style edits without deduplication.
- **Evidence:** Two declaration sites each; no compile-time error because function declarations hoist/overwrite.
- **Business impact:** A fix applied to the first copy has no effect — a maintenance trap guaranteed to produce phantom regressions (observed already: the fail-open `showConfirmDialog` copy at 5816 is shadowed by a working copy near 5962, see FE-06).
- **Recommended fix:** Delete the shadowed copies; add a lint step (or a test) that fails on duplicate top-level declarations.
- **Regression risk:** Medium — must confirm the surviving copy has the newer behaviour in each case before deleting.
- **Testing required:** `node --check` plus behavioural spot-checks on the seven utilities; visual check of monthly rankings table.

**FE-06 — `showConfirmDialog` fails open** · CONFIRMED BUG · **Medium**
- **Affected files:** `web/app.js:5816-5819` (first copy), shadowed duplicate near `5962-5965`
- **Current behaviour:** If the confirm modal DOM (`!modal || !actionBtn`) is missing, the function executes `{ resolve(true); return; }` — auto-approving the action.
- **Expected behaviour:** Fail closed (`resolve(false)`) or surface a hard error.
- **Root cause:** Defensive branch written to "not block the user" contradicts the destructive-action context.
- **Evidence:** app.js:5816-5819; callers include session delete (app.js:2804+) and CP removal (app.js:4202+).
- **Business impact:** Destructive operations (session delete, counterparty removal) proceed **without any confirmation** whenever the modal fails to attach — a data-loss path with no user intent.
- **Recommended fix:** `resolve(false)` + console error on missing modal; audit all call sites to confirm fail-closed semantics.
- **Regression risk:** Low — behaviour only changes in the broken-DOM case.
- **Testing required:** Temporarily remove/rename the modal element; verify destructive actions are refused, then verify normal confirm flow still works.

**FE-07 — Dead interactive elements in Treasury Analytics (CSV export, print, Audit Governance modal unreachable)** · CONFIRMED BUG · **Medium**
- **Affected files:** `web/treasury_dashboard.js:393-397` (listener registrations), `:511+` (`exportVisibleCsv`), `:483-508` (`renderMethodDetails`), mount template `:271-408`
- **Current behaviour:** Listeners are registered for `tdExport`, `tdPrint`, `tdMethodBtn`, but `mount()` never creates those elements. Consequently `exportVisibleCsv` is unreachable and the Audit Governance modal can never open.
- **Expected behaviour:** Buttons rendered, or the dead code removed.
- **Root cause:** Template and behaviour drifted apart; no test exercises the analytics tab controls (FE-25 same root).
- **Evidence:** ID inventory of the mount template vs listener list (see audit scratch: dead code table).
- **Business impact:** Three advertised features (CSV export, print, governance-detail modal) silently do nothing; if governance review is expected via this modal, an audit-evidence path is missing.
- **Recommended fix:** Either add the three buttons to the template or delete the listeners/functions; decide per feature intent.
- **Regression risk:** Low.
- **Testing required:** Click-test analytics tab controls after fix; verify governance modal opens with method details.

**FE-08 — `handleExportMasterExcel` shows unconditional success toast** · CONFIRMED BUG · **Medium**
- **Affected files:** `web/app.js:5707-5729`
- **Current behaviour:** Export is triggered via a hidden iframe (`src=…/api/export-monthly-excel`, L5720). After a fixed `setTimeout(…, 2500)` the success toast fires (L5725-5728); the iframe's HTTP status is never observed.
- **Expected behaviour:** Result-based feedback (iframe load/error monitoring) or no success claim at all.
- **Root cause:** Iframe-navigation download pattern offers no status callback in the current code.
- **Evidence:** app.js:5707-5729.
- **Business impact:** Operator believes the monthly master Excel export succeeded while the iframe rendered a server error page; combined with FE-29 the exported content may also not match the displayed scope.
- **Recommended fix:** Listen to `iframe.onload`/`onerror`, or replace with a `fetch` → Blob download that exposes status; only toast on confirmed success.
- **Regression risk:** Medium — download mechanics change; verify filename/attachment headers.
- **Testing required:** Simulate export failure (server error) and confirm error feedback; verify successful download still opens in Excel.

**FE-09 — Flexible mode parity gaps (workflow stubs)** · CONFIRMED BUG / DESIGN RISK · **High (aggregate)**
- **Affected files:** `web/app.js:3928` (approve blocked), `:3082` (benchmark save blocked), `:4087-4094` (CP removal disabled), `:2702-2714` vs `:2765` (missing `renderBbgTable` call)
- **Current behaviour:** Flexible RFQs cannot be approved via the main approve action ("pending Phase 3" toast) and benchmark saves via the main handler are blocked ("pending Phase 4" toast); CP removal is disabled for v2; after saving a flexible session config the BBG tab table is not re-rendered until a tab switch (app.js:758).
- **Expected behaviour:** Parity with Standard mode, or explicit up-front communication of staged limitations.
- **Root cause:** Phased migration left hard blocks and divergent save-completion paths.
- **Evidence:** The four sites above; flexible mode otherwise reaches analysis/reporting.
- **Business impact:** A flexible RFQ can be configured, parsed and compared but cannot complete the standard approval/benchmark workflow through the main UI — operators must discover this mid-process or route around it.
- **Recommended fix:** Either complete the parity work (unblock approve/benchmark save) or render a persistent in-app banner listing the staged limitations at session creation.
- **Regression risk:** High if unblocking (touches revision-gated writes); low if banner-only.
- **Testing required:** Full flexible-mode happy path; verify blocks/limitations are visible before the operator hits them.

**FE-12 — Hidden but interactive ISDA filter with invisible counts** · UX ISSUE · **Medium**
- **Affected files:** `web/index.html:840-845` (`#isdaFilterGroup` `display:none`), `web/app.js:1086-1095` (handler), `:4692-4694` (counts written)
- **Current behaviour:** The filter control is hidden yet its change handler still writes `state.currentFilter`; dynamic counts are computed but never displayed.
- **Expected behaviour:** Remove the dead control, or make it visible.
- **Root cause:** UI hidden during a redesign without removing the wiring.
- **Evidence:** index.html:840-845; app.js:1086-1095, 4692-4694.
- **Business impact:** Filter state can change through a control the user cannot see — a hidden state input that contradicts what the screen shows.
- **Recommended fix:** Delete the group + handler, or re-show it; decide based on whether ISDA filtering is a wanted feature.
- **Regression risk:** Low.
- **Testing required:** Verify list rendering with each `currentFilter` value after change.

**FE-13 — Monthly metric sort lacks the `overall` option** · CONFIRMED BUG · **Medium**
- **Affected files:** `web/index.html:1108-1114` (`#monthlyMetricSort`) vs `:925-932` (`#dailyMetricSort`)
- **Current behaviour:** Daily sort offers `value="overall"` (selected by default); the monthly sort select omits it.
- **Expected behaviour:** Matching option sets between views.
- **Root cause:** Option list drift between the two selects.
- **Evidence:** index.html:1108-1114 vs 925-932.
- **Business impact:** Users cannot sort the monthly view by Overall — the platform's headline metric — while the daily view defaults to it; inconsistent analytical capability between two views of the same data.
- **Recommended fix:** Add the `overall` option to `#monthlyMetricSort` (and confirm default selection mirrors daily).
- **Regression risk:** Low — verify the monthly render handles the new value (it already does for other metrics).
- **Testing required:** Sort monthly view by Overall; compare ordering against daily Overall sort.

**FE-14 — `state.allCpSortMode` is shared between Daily and Monthly views** · CONFIRMED BUG · **Medium**
- **Affected files:** `web/app.js:1098-1106` (`#allCpSortGroup` handler), `:1110-1117` (`#monthlySortGroup` handler)
- **Current behaviour:** Both controls write the single `state.allCpSortMode` and both re-render both views.
- **Expected behaviour:** Independent sort state per view, or an explicit shared-state indicator.
- **Root cause:** Single state slot reused by two UI surfaces.
- **Evidence:** app.js:1098-1117.
- **Business impact:** Changing the monthly sort silently changes the daily grouping (and vice versa); an operator comparing the two views mis-reads results believing settings are independent.
- **Recommended fix:** Split into `dailySortMode`/`monthlySortMode` (or show a visible "shared sort" note).
- **Regression risk:** Low-Medium — two handlers + two renders to retest.
- **Testing required:** Change sort in each view; verify the other view is unaffected (or clearly indicated).

**FE-15 — Fixed-width / overflow risks in verification and monthly tables** · DESIGN RISK · **Medium**
- **Affected files:** `web/app.js:3037-3043` (BBG inline widths 95/85/95/85/95/95/200px); `web/styles.css:7936` (`.flex-review-table .editable { width: 85px; }`); `web/index.html:1089, 1120, 1155` (`min-width:1500px` on three monthly tables); `web/styles.css:1775-1812, 6404-6414` (matrix wrap/scroll rules); historical comment `styles.css:1568`
- **Current behaviour:** The Parsed Quotes Verification Table and three monthly tables require horizontal scrolling at 100% zoom on typical laptop widths; a prior comment records an actual clipping incident ("removed fixed max-height that clipped rows from March onward at 100% zoom").
- **Expected behaviour:** Responsive widths or a documented minimum viewport.
- **Root cause:** Fixed pixel widths chosen in early design; later overrides layered rather than resolved.
- **Evidence:** The sites above; styles.css:1568 documents a real previous failure.
- **Business impact:** Mis-aligned column reading and missed rows during quote verification — the exact failure mode that has already occurred once.
- **Recommended fix:** Replace fixed widths with `min-width` + table-layout strategy; validate at 1366×768 and 1920×1080.
- **Regression risk:** Low-Medium — CSS-only but wide surface.
- **Testing required:** Visual pass of all five tables at both resolutions (see REGRESSION_CHECKLIST.md).

**FE-16 — Duplicated CSS blocks including a 131-line exact duplicate** · CODE QUALITY ISSUE · **Medium**
- **Affected files:** `web/styles.css:4700-4830` ≡ `4894-5024` (byte-identical); `.td-row-highlight` (4737, 4931); `.pbi-subview-btn` (4817, 5011); `.table-header__title` (172, 1755); `.nav-tabs` (271, 288, 2677, 5346, 5360); `.tab-badge` (337, 5460); `.weighted-scoring-table` (2833, 3138); `.quote-legs` (7945 `nowrap` vs 8046 not)
- **Current behaviour:** Later rules silently override earlier ones; `.quote-legs` white-space behaviour depends purely on source order.
- **Expected behaviour:** Single source of truth per selector.
- **Root cause:** Append-style stylesheet growth.
- **Evidence:** Line-identical diff of 4700-4830 vs 4894-5024.
- **Business impact:** Style changes behave unpredictably (a fix in one block has no effect — same trap as FE-05 for CSS); `.quote-legs` nowrap state is an accident of ordering.
- **Recommended fix:** Deduplicate blocks from bottom-up with visual regression checks between removals.
- **Regression risk:** Medium — CSS dedup can shift specificity outcomes.
- **Testing required:** Visual pass of affected components before/after each removal batch.

**FE-17 — 15-CP palette and ISDA classification hardcoded twice** · DESIGN RISK · **Medium**
- **Affected files:** `web/analytics.js:18-24`, `web/treasury_dashboard.js` (`CP_PALETTE`/`CP_COLOR_ORDER`)
- **Current behaviour:** Both files hardcode the 15-CP list and ISDA grouping independently.
- **Expected behaviour:** One shared constant (server already exposes `/api/supported-cps`).
- **Root cause:** Two analytics generations written at different times.
- **Evidence:** Duplicate constant sets in both files.
- **Business impact:** Adding/renaming a counterparty requires edits in two files; drift produces inconsistent colouring/grouping between charts and dashboard.
- **Recommended fix:** Single `cpPalette.js` constant (or fetch from `/api/supported-cps`) consumed by both.
- **Regression risk:** Low.
- **Testing required:** Visual colour consistency check across analytics tab components after unification.

**FE-18 — `RFQAnalytics` compute/render pipeline is effectively dead** · CODE QUALITY ISSUE · **Medium**
- **Affected files:** `web/analytics.js` (whole pipeline); only consumer `web/app.js:1298-1299` (`RFQAnalytics.destroyAllCharts`)
- **Current behaviour:** The large analytics.js file loads on every page; its compute/render logic never executes.
- **Expected behaviour:** Remove the file, or route `renderAnalyticsDashboard` (app.js:5847) through it.
- **Root cause:** Treasury Dashboard replaced the old analytics tab without deleting the predecessor.
- **Evidence:** No call sites for compute/render; only `destroyAllCharts` referenced.
- **Business impact:** Maintenance cost + a loaded-but-inert script whose behaviour can confuse debugging (e.g. duplicate CP palettes, FE-17).
- **Recommended fix:** Delete analytics.js (and its `<script>` tag) or revive intentionally; either way decide once.
- **Regression risk:** Low — verify `destroyAllCharts` is retained or replaced by equivalent chart teardown.
- **Testing required:** Session switch with charts mounted; confirm no leaked Chart.js instances.

**FE-20 — `/api/cp-disposition` errors are console-only** · CONFIRMED BUG · **Medium**
- **Affected files:** `web/treasury_dashboard.js:252` (`.td-disposition-select` change handler)
- **Current behaviour:** Raw fetch POST; on failure the error path is `console.error` only, and the select keeps its new value.
- **Expected behaviour:** Visible error + revert of the select to the stored value.
- **Root cause:** Same silent-catch pattern as FE-04.
- **Evidence:** treasury_dashboard.js:252.
- **Business impact:** Governance dispositions silently not recorded while the UI shows the change — a governance-integrity gap (the disposition history the Auditing feature would rely on diverges from what the operator sees).
- **Recommended fix:** Toast on failure + revert select; consider optimistic-lock refresh.
- **Regression risk:** Low.
- **Testing required:** Fail the POST (server stop) and verify revert + error toast; verify success path persists.

**FE-21 — Analytics placeholder and planning banner destroyed at mount** · CONFIRMED BUG · **Medium**
- **Affected files:** `web/index.html:1170-1173`, `web/treasury_dashboard.js:274`, `web/app.js:197`, `:2038-2094`
- **Current behaviour:** `TreasuryDashboard.mount()` replaces `#analyticsTab` innerHTML, wiping `#planningAnalyticsBanner`; app.js holds a stale reference and `updatePlanningModeUI` writes to the detached node.
- **Expected behaviour:** Banner either rendered inside the mount template or the dead reference removed.
- **Root cause:** Two subsystems independently owning the same DOM subtree.
- **Evidence:** index.html:1170-1173; treasury_dashboard.js:274; app.js:197.
- **Business impact:** Any planning-mode messaging intended for the analytics banner can never appear after the dashboard mounts (compounds FE-34's dead planning UI).
- **Recommended fix:** Move the banner into the mount template or append it after `mount()`; remove the stale reference path.
- **Regression risk:** Low.
- **Testing required:** Mount analytics tab; confirm banner (if re-enabled) is visible and updated.

**FE-22 — Two raw-fetch implementations of `/api/bbg-benchmark`, neither concurrency-token aware** · DESIGN RISK · **High**
- **Affected files:** `web/app.js:3106`, `web/flexible_benchmarks.js:148` (internal `request()` L54), whitelist `web/app.js:21`
- **Current behaviour:** Both call sites use raw `window.fetch`; the endpoint is inside the `revisionMutations` whitelist (i.e. a revision token is expected), but neither implementation sends or harvests tokens.
- **Expected behaviour:** Both routed through `rfqFetch` (or a shared helper) so optimistic-concurrency semantics hold.
- **Root cause:** BBG panel predates the token wrapper and was copied into the flexible module.
- **Evidence:** app.js:3106 raw fetch; flexible_benchmarks.js:54/148; whitelist app.js:21.
- **Business impact:** Lost-update/stale-write on benchmark data — a benchmark saved from a stale tab can silently overwrite newer evidence; behaviour also diverges between Standard and Flexible saves. Highest-severity frontend concurrency defect.
- **Recommended fix:** Route both through `rfqFetch`; confirm server-side token enforcement on the endpoint; delete the divergent implementation.
- **Regression risk:** Medium — must verify token handshake works for both modes' payload shapes.
- **Testing required:** Two-tab benchmark save race; confirm second write is rejected/merged per token contract.

**FE-25 — Unguarded `addEventListener` chains** · POTENTIAL BUG · **Medium**
- **Affected files:** `web/treasury_dashboard.js:388, 392`, `web/flexible_comparison.js:137-143`
- **Current behaviour:** `['tdScope','tdTenor',…].forEach(id => el(id).addEventListener(…))` — if any template ID is missing/renamed, an uncaught TypeError aborts the remaining registrations for that block.
- **Expected behaviour:** Null-check or event delegation at container level.
- **Root cause:** Template/code drift with no guard (same root cause as FE-07).
- **Evidence:** treasury_dashboard.js:388, 392; flexible_comparison.js:137-143 (null guards present for some elements only).
- **Business impact:** One renamed ID silently disables a whole set of controls with a console-only error — features vanish without a visible failure.
- **Recommended fix:** Guard each registration or delegate on the container; add a mount-time assertion listing missing IDs.
- **Regression risk:** Low.
- **Testing required:** Rename one ID in a dev build; confirm remaining controls still bind and a clear error is raised.

**FE-26 — Terminology drift across HTML and JS** · UX ISSUE · **Medium**
- **Affected files:** `web/index.html:856, 861, 1073, 1078`; `web/app.js:84-86, 4709-4711, 5222-5223`; `web/flexible_comparison.js:74`; `web/date_format.js`; throughout
- **Current behaviour:** The same two counterparty groups carry three vocabularies ("ISDA Banks" / "ISDA counterparties" / "ISDA CP"; "Non-ISDA Merchants" / "other categories" / "NON-ISDA CP"); the status line wording changes as soon as any re-render occurs; "BBG" vs "Bloomberg"; "Live Comparison" vs "Live Comp" vs "Live Summary"; hardcoded "(10)"/"(5)" tooltips; "MYT" vs "MYT*".
- **Expected behaviour:** One canonical vocabulary per concept, sourced once.
- **Root cause:** Independent wording between server-rendered initial HTML and JS-rendered strings.
- **Evidence:** Full cross-reference table — see §16 (Consistency Findings).
- **Business impact:** Users unsure whether differently-worded labels refer to the same grouping (e.g. "other categories" vs "Non-ISDA Merchants" on the same screen after a re-render); hardcoded counts go stale as the CP directory changes.
- **Recommended fix:** Introduce label constants; align initial HTML with JS strings; remove hardcoded counts.
- **Regression risk:** Low.
- **Testing required:** Text sweep of the summary view before/after re-render.

**FE-28 — No unsaved-navigation protection** · DESIGN RISK · **Medium**
- **Affected files:** `web/` (no `beforeunload` handler anywhere); dirty-state tracking exists in-app (`app.js` per-CP dirty set, e.g. :4520+)
- **Current behaviour:** Closing/reloading the tab discards unsaved insight ratings with no warning; the app already knows the data is dirty.
- **Expected behaviour:** `beforeunload` guard while dirty (and ideally on session switch).
- **Root cause:** Guard was implemented in-app only.
- **Evidence:** grep for `beforeunload` over `web/` → none.
- **Business impact:** Operator loses manual insight scores (the 10% pillar input) with no warning — quiet data-entry loss.
- **Recommended fix:** Add `window.addEventListener('beforeunload', …)` gated on the existing dirty flag; also prompt on session switch.
- **Regression risk:** Low — must not fire when clean; avoid blocking the export iframe flows.
- **Testing required:** Dirty a score, attempt tab close/reload → prompt appears; clean state → no prompt.

**FE-29 — Excel export ignores the active analysis scope** · CONFIRMED BUG · **Medium**
- **Affected files:** `web/app.js:5720` (export params) vs `:5068` (`loadMonthlyCumulativeSummary` params)
- **Current behaviour:** Export sends `month`, `_t`, `session_ids`, `include_synthetic` but **not** `analysis_mode` or `structure_key`, which the monthly summary requests do send. Exported workbook can therefore reflect a different scope than the on-screen monthly view (notably in Flexible mode).
- **Expected behaviour:** Export parameters mirror the displayed view's scope.
- **Root cause:** Export handler written before the analysis-scope feature; params never synchronised.
- **Evidence:** app.js:5720 vs 5068.
- **Business impact:** The monthly MI deliverable can disagree with what the operator saw on screen — output that looks official but silently reflects a different scope (compounds FE-08's false success).
- **Recommended fix:** Include `analysis_mode`/`structure_key` in the export request; server honours them (verify export endpoint accepts the params — cross-ref EX findings).
- **Regression risk:** Low-Medium — server-side param handling must be verified.
- **Testing required:** Export in each scope (all / ISDA-only / excluded set) and diff workbook contents against screen.

**FE-31 — Heterogeneous cache-busting scheme** · DESIGN RISK · **Medium**
- **Affected files:** `web/index.html:1239-1256`
- **Current behaviour:** `?v=1`, `?v=2`, `?v=4`, `?v=20260924p3`, `?v=20260925ui3`, `?v=20260927clean1`, `?v=20260927clean2` — no shared version.
- **Expected behaviour:** One build version applied to all tags.
- **Root cause:** Manual per-file version bumps.
- **Evidence:** index.html:1239-1256.
- **Business impact:** A fix deployed to one file can be masked by a cached copy of another, producing mixed-version frontends — especially dangerous given cross-file contracts (`RFQFlexibleQuotes.priceSummary`, `flex-*` ID remapping in `bbg_capture_panel.js`).
- **Recommended fix:** Single `BUILD_VERSION` substituted into all tags at package time (or date-stamp all tags on release).
- **Regression risk:** Low.
- **Testing required:** Hard-reload a released build with cleared cache; confirm all scripts load at the same version.

**FE-34 — `renderPlanningStructuresCard` never called / planning banners dead** · CONFIRMED BUG (dead code) · **Medium**
- **Affected files:** `web/app.js:2096-2148` (never called), `:2038-2094` (`updatePlanningModeUI` sets `display:none` in every branch: L2047, 2060, 2066, 2081, 2087-2088, 2091-2092)
- **Current behaviour:** Planning-mode messaging exists in markup but can never be shown; only `planningBbgTableContainer` is shown for v2 (L2077-2079).
- **Expected behaviour:** Either the planning UI is removed, or the banners are actually driven.
- **Root cause:** Feature half-removed; visibility logic "hides everything" as an end state.
- **Evidence:** app.js:2047-2092 (all branches `display:none`), 2096-2148 (no caller).
- **Business impact:** Users receive no contextual guidance about planning-mode structures while the underlying cards/listeners still cost maintenance; dead UI in the tab operators use most.
- **Recommended fix:** Decide intent: delete the dead banner/card code, or wire `renderPlanningStructuresCard` into mode switches.
- **Regression risk:** Low.
- **Testing required:** Toggle planning mode (Standard/Flexible) and verify the intended messaging appears or no dead code remains.

## 6.2 Low findings (compact)

| ID | Title | Category | Evidence | Current → Expected | Recommended fix |
|---|---|---|---|---|---|
| FE-02 | `state.currentSessionId` read but never assigned | CONFIRMED BUG | app.js:4534 read; no assignment in `web/` | Empty session ID sent with insight save → correct ID or remove field | Populate from `setActiveSession`, or delete; server-side rejection already prevents silent misattribution |
| FE-03 | `#rankingTag` handler targets absent element | CONFIRMED BUG | app.js:716; ID absent from all HTML | Dead branch silent no-op → element exists or code removed | Delete branch |
| FE-10 | `idx++` dead increment | CODE QUALITY ISSUE | app.js:1810 | Dead increment → remove | Remove |
| FE-11 | Magic fallback timestamps (`'16:34:59'`, `'16:54:31'`) | CONFIRMED BUG | app.js:2870, 3791 | Missing times render as real-looking cut-off times → "—"/empty | Return placeholder; sweep for other literals |
| FE-19 | `#liveExactLegs` element never created | CONFIRMED BUG | flexible_comparison.js:84-85, 137-143 vs mount template 105-132 | "Show legs" toggle has no container; guards swallow it → leg table renders | Create container or delete toggle |
| FE-23 | Native `alert`/`confirm` mixed with custom dialog | UX ISSUE | import.js:493, 496; counterparties.js:570-574 | Inconsistent confirm UX → unified custom dialogs | Migrate to `showConfirmDialog` |
| FE-24 | `import.js` runs in sloppy mode | CODE QUALITY ISSUE | import.js:3 statement before `'use strict'` L4 | Directive inert → `'use strict'` first | Move directive |
| FE-27 | `#monthlySummaryStatusText` initial text mismatches JS wording | CONFIRMED BUG | index.html:1078 vs app.js:84-86, 4709-4711 | Vocabulary changes on first re-render → aligned text | Align with canonical vocabulary (see FE-26) |
| FE-30 | `/api/insight-ratings/reset` whitelist entry never called | CODE QUALITY ISSUE | app.js:21 | Dead whitelist entry → remove or implement | Decide and align |
| FE-32 | `session_dropdown.js` exports only `withDisplaySequences`; `updateButtonLabel` call is a permanent no-op | CONFIRMED BUG | session_dropdown.js exports; app.js:1147 `window.RFQSessionDropdown?.updateButtonLabel?.()` | Silent no-op via optional chaining → implement or remove | Implement `updateButtonLabel` or delete call |
| FE-33 | `renderAnalyticsDashboard(true)` argument discarded | CODE QUALITY ISSUE | app.js:802, 1302 (callers) vs 5847 (no params) | Force-refresh semantics silently dropped → accept param or stop passing | Align signature/callers |
| FE-35 | Duplicate analytics listeners for absent elements | CODE QUALITY ISSUE | app.js:783-809; IDs absent from index.html and mount template | Dead listeners → remove | Remove |
| FE-36 | `getCanonical15Summaries` dead in-app | CODE QUALITY ISSUE | app.js:4388-4392 (comment: kept for extensions) | Never called in `web/` → keep with comment or remove | Document intent in code owners' notes or delete |
| FE-37 | `import.css` duplicated generations + conflicting focus outlines | CODE QUALITY ISSUE | import.css L1/L74, L9/L157, L15/L393, L23/L52/L406; outlines L25 `#65cfc3` vs L36 `#77d5ff`; unused `.badge-conflict` L57 | Shadowed rules; ambiguous focus style → dedupe, pick one outline | Dedupe + remove unused class |
| FE-38 | Stale-request sequencing without abort | DESIGN RISK | app.js:4293-4294 (`summaryRequestSequence`, `monthlyRequestSequence`) | Correct rendering preserved; wasted requests/latency → abort stale requests | Add `AbortController` |

## 6.3 Frontend consistency observations carried to §16

1. Same concept, two implementations, both bypassing concurrency tokens: `/api/bbg-benchmark` (FE-22).
2. Raw `fetch` vs `rfqFetch` split: all BBG-capture/screen endpoints, `/api/dashboard`, `/api/cp-disposition` skip token injection and shared error handling.
3. Export param divergence: `analysis_mode`/`structure_key` missing from export (FE-29).
4. Dead whitelist entry: `/api/insight-ratings/reset` (FE-30).
5. Historical duplicate call sites: `/api/parse`, `/api/approve` (legacy + exact paths) — intentional but fragile.

---

# 7. Backend Findings

Scope: `web_app.py` (2533 lines), `session_manager.py`, `revision_store.py`, `counterparty_store.py`, `database.py`, plus supporting modules. All requests against `/api/*` are serialised by one module-level `RLock` (`@synchronized`, web_app.py:299-349); `current_session`/`approved_cps` are reloaded from SQLite at the start of every non-exempt request (`:338-341`), making in-memory state a per-request cache of the database. The viewer gate is fail-closed: any `/api/*` POST outside a five-path allowlist returns 403 `read_only_viewer` (`:146-155, 1010-1015`). Optimistic-concurrency tokens (`expected_revision_id`/`expected_row_version`) are enforced for nine `REVISION_MUTATIONS` POST paths (`:331-337`) and re-validated inside the write transaction (`revision_store.py:227-232`).

One backend agent finding was **refuted during verification and is documented as WITHDRAWN in §20** (BE-01 — monthly insight scores). No finding in this section is currently High; the two most consequential are BE-02/BE-03 (request-body handling) and BE-07/BE-08 (silent failure classes).

## 7.1 Medium findings (full 12-field format)

**BE-02 — `_read_body` silently converts malformed JSON to `{}`** · CONFIRMED BUG · **Medium**
- **Affected files:** `web_app.py:2436-2443`
- **Current behaviour:** `json.loads(raw)` with `except json.JSONDecodeError: return {}` — a corrupt or truncated payload proceeds as an empty body.
- **Expected behaviour:** 400 `invalid_json` distinct from empty/absent body.
- **Root cause:** Broad catch was added to tolerate absent bodies; it also swallows malformed ones.
- **Evidence:** web_app.py:2436-2443.
- **Business impact:** Client/network faults are masked; endpoints report misleading field-level 400s or silently no-op (e.g. `/api/reset-session` with `{}` still clears the session). Harder diagnosis of partial writes.
- **Recommended fix:** Distinguish `len(raw)==0` (empty OK where allowed) from parse failure (400 `invalid_json`).
- **Regression risk:** Low — some endpoints may currently rely on `{}`; enumerate before enforcing.
- **Testing required:** POST truncated JSON to reset/parse/approve endpoints; expect 400 `invalid_json` and no state change.

**BE-03 — Unbounded request body read (`Content-Length` trusted verbatim)** · DESIGN RISK (security) · **Medium**
- **Affected files:** `web_app.py:2436-2439`; contrast bounded parser `workbook_import/http.py` (`read_bytes`: rejects chunked, enforces max → 413, 15 s timeout; `json_body`: 64 KB cap)
- **Current behaviour:** `int(self.headers.get("Content-Length", 0))` then `self.rfile.read(length)` — no maximum size, no chunked/Transfer-Encoding rejection.
- **Expected behaviour:** Shared size cap + Transfer-Encoding rejection in `_read_body` (reuse `workbook_import/http.py`).
- **Root cause:** Two generations of body parsers; the newer bounded one was never back-ported.
- **Evidence:** web_app.py:2436-2439 vs workbook_import/http.py.
- **Business impact:** An oversized (or lying) Content-Length can force large allocation/slow reads per request — memory/DoS from a hostile local process or misbehaving script. Loopback bind limits exposure.
- **Recommended fix:** Move `read_bytes`/`json_body` from `workbook_import/http.py` into a shared helper; use it in `_read_body`.
- **Regression risk:** Low-Medium — every POST endpoint exercises this path; verify payload sizes used by capture/upload flows.
- **Testing required:** Oversized body → 413; chunked encoding → 411/400; normal flows unaffected.

**BE-05 — Exception text leaked to clients in four endpoints** · CODE QUALITY ISSUE (information disclosure) · **Medium**
- **Affected files:** `web_app.py:2146-2159` (`/api/summary` → `{"detail": str(exc)}`), `:2342-2343` (`/api/export-excel` → `{"error": str(exc)}`), `:2419-2422` (`/api/export-monthly-excel`), `:2297-2303` (`/api/generate-commentary` → `"Error generating commentary: " + str(exc)`)
- **Current behaviour:** Internal messages (file paths, filesystem errors, library text) reach the browser. Full stack traces go only to stderr — they are **not** leaked.
- **Expected behaviour:** Generic message + correlation id; details server-side only.
- **Root cause:** Debug-era error passthrough never tightened.
- **Evidence:** Four sites above.
- **Business impact:** Low-grade information disclosure (internal paths/library internals); unpolished operator experience.
- **Recommended fix:** Replace with generic messages; keep details in stderr logs; optionally echo a short correlation id.
- **Regression risk:** Low — check no operator workflow depends on reading these strings.
- **Testing required:** Force failures in each endpoint; confirm generic text + traceback in server log.

**BE-07 — Unhandled exceptions abort the connection instead of returning JSON** · DESIGN RISK · **Medium**
- **Affected files:** `web_app.py:342-346` (`@synchronized` converts only `ImportFailure`); concrete paths `:2438` (`int()` ValueError on malformed Content-Length), `:1320` (`TypeError` if a just-saved session cannot be re-read)
- **Current behaviour:** Any non-`ImportFailure` exception propagates to stdlib `BaseHTTPRequestHandler`, which logs to stderr and drops the connection; the client sees a network-level failure with no JSON envelope.
- **Expected behaviour:** Catch-all → 500 `internal_error` JSON with an id, traceback to stderr.
- **Root cause:** Wrapper converts the one expected failure type and deliberately lets others bubble.
- **Evidence:** web_app.py:342-346; error-handling matrix (audit scratch) documents each concrete trigger.
- **Business impact:** Intermittent "nothing happened" failures for operators; weak diagnosability of DB-lock/OneDrive-induced faults.
- **Recommended fix:** Add a catch-all in the wrapper: log traceback, return JSON 500.
- **Regression risk:** Low — must not swallow `ImportFailure`'s existing behaviour.
- **Testing required:** Malformed Content-Length header → JSON 500; simulate reload failure path.

**BE-08 — `_auto_sync_master` swallows all failures into a 200 envelope** · DESIGN RISK · **Medium**
- **Affected files:** `web_app.py:1463-1481` (called from `/api/session` at `:1461` and approve near `:1940`)
- **Current behaviour:** `except Exception → {"success": False, "message": str(e)}` inside an otherwise successful save response — the RFQ save reports success while the master workbook is stale.
- **Expected behaviour:** Surfaced as a distinct warning status the UI must render, or a retry queue.
- **Root cause:** Downstream artifact sync treated as best-effort.
- **Evidence:** web_app.py:1463-1481.
- **Business impact:** Operator believes the master workbook is current; downstream reporting drifts silently (compounds Excel findings EX-04/EX-10 concerning master sync).
- **Recommended fix:** Return a distinct `warning` field the front end renders (and consider a retry affordance); keep the save succeeding.
- **Regression risk:** Low — additive field; verify front end displays it.
- **Testing required:** Force sync failure (lock the workbook file) and confirm the warning surfaces in UI.

**BE-10 — No CSRF/Origin/Host validation on general mutating POSTs** · DESIGN RISK (security, loopback) · **Medium**
- **Affected files:** `web_app.py:2436-2443` (`_read_body` parses regardless of Content-Type); contrast `_check_capture_request` `:1648-1660` (loopback peer, Host allowlist, `X-RFQ-Capture: 1`, `Sec-Fetch-Site != cross-site`, Origin match)
- **Current behaviour:** General mutating endpoints (reset, remove-cp, approve, insight-ratings, delete…) perform no Origin/Host/Sec-Fetch checks. Browser "simple requests" (`Content-Type: text/plain` POST) can therefore be fired cross-origin at `http://127.0.0.1:8080/api/reset-session` without a CORS preflight; DNS-rebinding pages bypass same-origin in practice because Host is not validated outside capture endpoints.
- **Expected behaviour:** Extend the existing capture-style validation (or a per-session token) to all mutating POSTs.
- **Root cause:** Validation was built for capture endpoints only; the pattern exists and is proven.
- **Evidence:** web_app.py:1648-1660 vs general path 2436-2443.
- **Business impact:** Tampering/reset of in-progress RFQ data from an unrelated browser tab. Low likelihood in the intended single-user desktop threat model; cheap to mitigate.
- **Recommended fix:** Apply `_check_capture_request`-style checks globally to mutating POSTs (excluding exports per current policy).
- **Regression risk:** Medium — must not break the viewer allowlist paths or future non-browser clients (BBG bot uploads already send the capture header; verify screen-result/upload flows).
- **Testing required:** Cross-origin form POST to a mutating endpoint → rejected; normal UI flows unaffected; bot upload flows unaffected.

**BE-11 — Single global lock serializes every request; slow handlers stall the whole UI** · DESIGN RISK · **Medium**
- **Affected files:** `web_app.py:299-349`
- **Current behaviour:** Export handlers stream XLSX written under OneDrive-synced directories and `/api/sync-master-excel`/ingest perform file/zip operations — all inside the global lock. The four Bloomberg endpoints are explicitly exempted because SDK waits are long (`:299-308`), proving head-of-line blocking was a known concern.
- **Expected behaviour:** Scoped locks around state transitions (the Bloomberg exemption demonstrates the pattern).
- **Root cause:** Global serialisation chosen for correctness simplicity.
- **Evidence:** web_app.py:299-349; exemptions at 299-308.
- **Business impact:** A multi-second export/sync (or OneDrive fsync hiccup) blocks `GET /api/session` polls and everything else — perceived freezes during exports. Acceptable at current single-operator scale; the main throughput ceiling.
- **Recommended fix:** Move long I/O (file writes/streaming) outside the lock, holding it only for state reads/writes; or exempt export GET handlers like the Bloomberg routes (with per-handler locking).
- **Regression risk:** High — the global lock underpins correctness; any narrowing must be paired with review of every handler's state usage.
- **Testing required:** Concurrent export + poll; verify no data race on session state and no UI stall beyond export duration.

**BE-12 — Dual analytics implementations selected by schema version** · DESIGN RISK · **Medium**
- **Affected files:** `web_app.py:912-970` (`/api/dashboard` branch), `:2112-2145` (`/api/summary` branch); engine stacks `analytics_engine.py` + `dashboard_metrics.py` vs `rfq_platform/application/flexible_*`
- **Current behaviour:** The same rank/summary metrics are maintained in two implementations, selected per session generation. Cross-ref PB-01 for a confirmed divergence between them.
- **Expected behaviour:** One analytics implementation, or explicit parity tests across both.
- **Root cause:** Phased migration left both paths live simultaneously.
- **Evidence:** Branch sites above; PB-01 documents a concrete behavioural divergence.
- **Business impact:** Inconsistent rankings between old and new RFQs erode trust in the tool; each fix must be applied twice (related to BE-13).
- **Recommended fix:** Add a parity test suite asserting identical outputs for equivalent sessions, then converge implementations during migration.
- **Regression risk:** Medium — parity tests must encode the intended rule (see §8).
- **Testing required:** Cross-engine comparison test on identical fixtures (see REGRESSION_CHECKLIST.md).

**BE-13 — Duplicated validation and persistence logic across layers** · CODE QUALITY ISSUE · **Medium**
- **Affected files:** dealer-field stripping `session_manager.py:98-111` vs `database.py:303-317`; insight validation `session_manager.py:366-399` vs `revision_store.py:349-359`; insight persistence stacks (legacy tables vs revisions); panel resolution `counterparty_store.py:66-71` vs `rfq_platform/domain/counterparties.py:5-11`
- **Current behaviour:** The same rule is implemented twice; both run depending on path. A drift would accept in one layer what the other rejects.
- **Expected behaviour:** One implementation per rule.
- **Root cause:** Migration duplicated rather than moved logic.
- **Evidence:** The five pairs above.
- **Business impact:** Latent divergence; every behaviour change must be applied twice; historical root cause of the (now refuted) BE-01 suspicion.
- **Recommended fix:** Consolidate each duplicate into a single helper; keep the legacy facade thin.
- **Regression risk:** Medium — validation changes affect accept/reject behaviour; move one pair at a time with tests.
- **Testing required:** Unit tests per consolidated rule (both call paths).

## 7.2 Low findings (compact)

| ID | Title | Category | Evidence | Current → Expected | Recommended fix |
|---|---|---|---|---|---|
| BE-04 | `_handle_delete_session` ignores the delete result | CONFIRMED BUG | web_app.py:1341 discards return; `:1344+` re-hydrates and reports `"status": "deleted"` unconditionally; `revision_store.py:314-325` returns a boolean/None contract | Deleting a nonexistent/already-deleted RFQ reports success → 404/`already_deleted` | Check the return; return 404 when no tombstone was written |
| BE-06 | `/api/export-excel` failure path never logs a traceback | CODE QUALITY ISSUE | web_app.py:2342-2343 (compare `:2419-2421`, `:2146` which do print) | Server logs nothing for a failed single export → traceback to stderr like siblings | Add `traceback.print_exc()` |
| BE-09 | Monthly export overlays process-global session instead of persisted row | DESIGN RISK | web_app.py:2378-2387 (comment: "Include current unsaved edits") | Values normally coincide due to per-request reload; divergence possible via hydration fallback (234-240) → export persisted payload | Export repository payload; make any overlay explicit |
| BE-14 | `_json_response` performs an extra DB read per successful response | IMPROVEMENT | web_app.py:2446-2448 (`load_session` solely to echo tokens); combined with `:338-341` → two round trips per GET | Redundant read → coalesce with per-request reload | Reuse the session object already loaded |
| BE-15 | `get_workbook_import_service` lazy init is unlocked | CODE QUALITY ISSUE (potential) | web_app.py:111-117 (unlocked) vs `:102-108` (locked) | Unreachable today (all callers inside `@synchronized`); becomes a race if a future exempted endpoint calls it → lock consistently | Add `state_lock` |
| BE-16 | Layer violation: HTTP layer opens repository internals | CODE QUALITY ISSUE | web_app.py:879-886 uses `repository._connection()` directly for `/api/counterparties` SQL | Bypasses `counterparty_store` API → route through the store | Extend `counterparty_store` with the needed query |
| BE-17 | Viewer `/api/sessions/load` mutates shared global state | DESIGN RISK | web_app.py:146-155 allowlist; `:1184-1205` assigns process-wide `current_session`/`approved_cps` | One viewer's selection changes the session for every connected viewer → per-client selection in multi-viewer deployments | Document the one-viewer-per-machine assumption, or session-scope the selection |

## 7.3 Verified security positives (no action needed)

- Bind default `127.0.0.1` (`web_app.py:88`); CORS single-origin opt-in, never `*` (`:2453-2454, 2414-2416`).
- All SQL parameterised, including dynamically built IN-clauses (`",".join("?"…)` from lengths only — e.g. `database.py:638, 880`); path params regex-pinned (`[a-f0-9]{32}` at `:850`).
- Bounded parsers on upload/staging paths (`workbook_import/http.py`: multipart validation, 1 MB cap, 64 KB JSON cap, chunked rejection, 15 s timeout).
- `subprocess` usage fixed-argv with timeout/`CREATE_NO_WINDOW` (`operator_identity.py:11-16`; `onedrive_state.py:100-109`); no `eval`/`exec`/`pickle`/`os.system` in production code (grep-verified).
- Viewer mode fail-closed: zero mutating endpoints reachable (allowlist at `:146-155`). 
- Database: forward-only schema gate (`SCHEMA_VERSION=9`, `revision_store.py:73-84`), stepwise additive migrations with backup-before-migrate, WAL, `busy_timeout=10000`, foreign keys ON, `BEGIN IMMEDIATE` for multi-statement writes; triggers freeze legacy evidence tables and block hard deletes. No transaction/connection-lifecycle defects found.
- OneDrive publisher: consistent backup API, sha256-verified atomic replace + manifest, single-writer guard; thread exceptions never affect `serve_forever` (`onedrive_state.py` — see §10 for the staleness risk, DD-09).

Note on `Content-Disposition` filename construction: traced to `excel_writer.py:232-237, 258-262`; the one reachable user input (`month` query param → `clean_month`) cannot reach header construction with control characters today because an unmatched month 404s before filename generation (`web_app.py:2389-2393`) and overlay requires a date-prefix match (`:2381`). Not exploitable now; the absence of a format regex on `month_str` is a latent hazard if the 404 gate ever moves.

Cross-reference: the withdrawn BE-01 and its verification evidence are documented in §20 — it must not be scheduled as work.

---

# 8. Business Logic Findings

Scope: ranking/tie policy, BBG-delta eligibility, parser arithmetic, tenor/band handling, CP universe. This section also carries DD-01, DD-02 and DD-16 (domain-rule findings) because they are policy-level rather than deployment-level. PB-01 is the single High finding in this section and one of the audit's top-priority items.

## 8.1 High and Medium findings (full 12-field format)

**PB-01 — BBG-delta eligibility policy is divergent between analytics paths** · DESIGN RISK · **High**
- **Affected files:** `analytics_engine.py:250-253` and `:581-595` (no strike/structure check) vs `dashboard_metrics.py:10, 18, 225-345` (full check); consumed by `/api/summary` `web_app.py:2103-2145` and monthly Excel `:2305-2343` vs `/api/dashboard` `:900-970`
- **Current behaviour:** `analytics_engine` pairs a CP premium with `bbg.get(structure_key)['premium']` with no strike or structure comparison. `dashboard_metrics` performs a width check (251-252), exact strike match (254), excludes `strike_source` (256), sets `same=True` only then (259), computes `delta = premium − bp` only when comparable (263), and marks `strike_mismatch` (277-278). The same session can therefore show a numeric BBG delta in `/api/summary` and the monthly Excel while `/api/dashboard` marks the same row "not comparable".
- **Expected behaviour:** One eligibility rule for "comparable" benchmark quotes, shared by both paths.
- **Root cause:** Two engine generations; the canonical tolerance (`STRIKE_MATCH_TOLERANCE = 0.0001`, `dashboard_metrics.py:10`) was never applied to the summary/Excel path.
- **Evidence:** The paired line numbers above; audit comparison in §8.4.
- **Business impact:** Managers can be shown favorable/incorrect benchmark deltas in summary and Excel exports for quotes whose strikes do not match the benchmark — materially misleading counterparty performance judgments, and inconsistent numbers between two official-looking outputs.
- **Recommended fix:** Route `/api/summary` and the Excel insight path through the same eligibility rule as `dashboard_metrics` (or make `analytics_engine` call `_same_strike`); add a cross-path parity test.
- **Regression risk:** Medium-High — deltas will change values for affected quotes; must validate against a known session and get FO sign-off on the corrected numbers.
- **Testing required:** Fixture with a deliberate strike mismatch; assert summary/Excel/dashboard all report the same eligibility decision (see REGRESSION_CHECKLIST.md new tests).

**PB-02 — `clean_price` strips negative signs and parentheses; `safe_float` masks failures with 0.0** · CONFIRMED BUG · **Medium**
- **Affected files:** `cp_parser/normalizers.py:207-214` (`clean_price`), `:217-222` (`safe_float`); downstream gate `web_app.py:528-537`
- **Current behaviour:** `clean_price` raises only on `/` or `\`; otherwise `re.sub(r"[^\d.]", "", val)` turns `"-5.00"` → `5.0` and `"(5.00)"` → `5.0`. `safe_float` returns `0.0` on failure. Approval only checks finite > 0, so a flipped-sign premium passes validation silently.
- **Expected behaviour:** Reject or preserve sign for negative/parenthesised prices (the RPA side already handles them: `extract_number` `bbg_ovml_bot.py:598-613`, parenthesised negatives 603/611-612).
- **Root cause:** Regex written for thousands separators also removes sign/accounting notation; numeric validation starts after the value has been sanitised.
- **Evidence:** normalizers.py:207-222; web_app.py:528-537.
- **Business impact:** A negative-valued premium or swap is recorded as positive and approved; corrupts counterparty rankings and BBG deltas. Silent wrong value, no exception — a data-integrity failure that survives every downstream gate.
- **Recommended fix:** Detect leading `-` and wrapping parentheses in `clean_price`; return a parse failure (not 0.0) from `safe_float`; surface as a parser issue for FO review.
- **Regression risk:** Medium — must verify legitimate inputs (commas, spaces) still parse; check every caller of `clean_price`/`safe_float`.
- **Testing required:** Unit cases for `-5.00`, `(5.00)`, `1,250.50`, `1.2.3`, empty; approve-path test confirming rejection.

**PB-03 — Hardcoded year 2027 across tenor parsing** · DESIGN RISK · **Medium now / High at year rollover**
- **Affected files:** `cp_parser/parsers/text_parsers.py:72, 83, 208` (default year "27"; regexes `(\w+27|q1[-\s]?27)` at 117, 122 and `(\w+27|q127|q1[-\s]27)` at 238); `cp_parser/parsers/table_parsers.py:484, 507-525` (hardcoded "Jan27"/"Feb27"/"Mar27", FY27); `cp_parser/factory.py:557` (default tenors); `cp_parser/models.py:12` (`EXPECTED_TENORS`); `bbg_ovml_bot.build_default_structures` 337-359
- **Current behaviour:** The year is baked into defaults, regexes, date-range conversion and structure builders.
- **Expected behaviour:** Derive year from RFQ context/date.
- **Root cause:** Single-year project origin; year literals never parameterised.
- **Evidence:** All sites above.
- **Business impact:** Time bomb. At the 2027→2028 rollover, parsing of 2028 tenors silently fails or mis-maps (empty/low-confidence parses or wrong-year tenors), potentially during a live hedge window.
- **Recommended fix:** Introduce a `target_year` parameter derived from the RFQ date (or expected-tenors table) and thread it through normalisers/regexes/date-range conversion.
- **Regression risk:** Medium — touches every parser path; must re-run full parse fixtures plus rollover simulation.
- **Testing required:** Fixtures labelled Jan28/Feb28/Mar28/Q128 and a simulated rollover date; confirm expected tenors are produced.

**PB-04 — Shipped `config/ovml_coords.json` lacks `schema_version`, guaranteeing load failure** · POTENTIAL BUG · **Medium**
- **Affected files:** `config/ovml_coords.json`; `bbg_ovml_bot.py:226-252` (`load_coordinates`; raises on schema mismatch/missing at 239-243, `COORDINATE_SCHEMA_VERSION = 4` at line 66); `resolve_coords_file` 202-223 (fallback at 221-223)
- **Current behaviour:** The repo-shipped file has coordinates but no `schema_version`; any user without a personal profile file hits the fallback and always fails with a schema error — which reads as "coordinates missing/broken" rather than "stale file".
- **Expected behaviour:** Repo-shipped config loads, or is excluded from fallback.
- **Root cause:** Schema v4 rollout updated the loader but not the legacy fallback file.
- **Evidence:** config/ovml_coords.json (no schema_version); loader/validation lines above.
- **Business impact:** First-run usability failure; operators may conclude the bot is broken, or copy coordinates out of the stale file into a new one without matching schema-4 fields.
- **Recommended fix:** Regenerate/upgrade the shipped file to schema 4, or remove it from the fallback chain (and document the calibration flow).
- **Regression risk:** Low.
- **Testing required:** Fresh-profile startup on a machine without a personal coords file; confirm clear error or successful load.

**PB-05 — Duplicate coordinates in `ovml_coords_soleh.json` defeat readback distinctness** · POTENTIAL BUG · **Medium**
- **Affected files:** `config/ovml_coords_soleh.json` (`strip_date_start == strip_period_count == [1773,556]`; `avg_price_premium == swap_price_value == valuation_time == [1722,535]`; `save_* = [0,0]`); `bbg_ovml_bot.py:166-172` (`is_coordinate`), `:255-265` (`validate_required_coordinates` — presence only); readback checks `:958-976` and `flexible_benchmarks.py:154-168`
- **Current behaviour:** Required fields share screen cells; validation checks presence only, so readback checks can "pass" because premium, swap and valuation read the same cell.
- **Expected behaviour:** Required fields occupy distinct locations; validation asserts distinctness.
- **Root cause:** Calibration errors (and the `[0,0]` convention for saves) were never validated for uniqueness.
- **Evidence:** Coordinate file contents; validation/readback lines above.
- **Business impact:** A mis-structured screen (layout changed, fields stacked) can produce internally consistent but wrong benchmarks (e.g. swap accidentally equal to premium) that pass all automated verification. Note: these are one operator's machine coordinates — see DD-15 (tracked in git).
- **Recommended fix:** Add a distinctness assertion to `validate_required_coordinates`; recalibrate the `_soleh` profile.
- **Regression risk:** Low — strictness increase; recalibrated files must satisfy it.
- **Testing required:** Validation unit test with duplicated coordinates → must reject.

**PB-07 — Blanket exception swallow in base parser** · CODE QUALITY ISSUE · **Medium**
- **Affected files:** `cp_parser/base_parser.py:52-58`
- **Current behaviour:** `except Exception as exc: # noqa: BLE001` returns `CPQuote(quotes=[], confidence=0.0, …)`, discarding the root cause.
- **Expected behaviour:** Log/surface exception type and message in issues.
- **Root cause:** Defensive catch-all added to keep the factory resilient.
- **Evidence:** base_parser.py:52-58.
- **Business impact:** When parsing regresses after a bank format change, operators see "no quotes found" with no diagnostic and cannot distinguish a crash from an empty paste; root-cause analysis requires reproducing outside the app (compound of edge-case matrix row 15).
- **Recommended fix:** Append the exception class/message to the parser issues list; keep returning empty quotes.
- **Regression risk:** Low.
- **Testing required:** Force an internal parser exception; confirm the issue text appears in the verification UI.

**PB-08 — Band widths hardcoded to -5/-10 in parser internals** · CODE QUALITY ISSUE · **Medium**
- **Affected files:** `cp_parser/contextual_blocks.py:147, 158, 233` and transposed matrix 262, 306-307; `cp_parser/universal_parser.py:202, 244, 256-257, 275-278, 321-323`; `cp_parser/factory.py:79, 271-272, 378, 558-559`; `cp_parser/models.py:13, 33` (`EXPECTED_BANDS`, `band_widths {"-5": 5.0, "-10": 10.0}`)
- **Current behaviour:** Parser internals bake in -5/-10 widths even when the session defines different pairs.
- **Expected behaviour:** Widths read from session/context.
- **Root cause:** v1 design assumed the fixed two-band grid; v2 exists precisely because structures vary.
- **Evidence:** Sites above.
- **Business impact:** Sessions with nonstandard bands are silently parsed against wrong widths, producing wrong ATM-relative strikes; also masks v2 misroutes through v1.
- **Recommended fix:** Thread session band definitions into the parser (factory already accepts session context); fail loudly on mismatch.
- **Regression risk:** Medium — touches core parsing; full fixture re-run required.
- **Testing required:** Session with nonstandard bands; assert parsed strikes use the session's widths.

**PB-10 — Session edits can orphan benchmarks/approved quotes; no optimistic concurrency on session save** · DESIGN RISK · **Medium**
- **Affected files:** `web_app.py:1411-1461` (`_handle_update_session`; date immutable 1418-1428; tenors 1433-1441, bands 1442-1443, `tenor_band_pairs` 1444-1451 mutable; `save_session(...)` at 1453 **without `expected=`**; no pruning of `bbg_benchmarks`/approved quotes)
- **Current behaviour:** Removing a band leaves e.g. `bbg_benchmarks["Jan27|-10"]` in SQLite; summary code can still pair it via `bbg.get(key)` (`analytics_engine.py:250, 581`). Session save also lacks the optimistic-concurrency tokens used elsewhere on the write path.
- **Expected behaviour:** Structural edits prune or quarantine now-orphaned benchmarks/quotes; saves use the same revision-token discipline as approval.
- **Root cause:** Update handler predates the revision-token regime; pruning was never added.
- **Evidence:** web_app.py:1411-1461 vs the tokenised paths (`:331-337`).
- **Business impact:** Stale benchmarks survive structural changes and can be paired with new structures, producing incorrect deltas; concurrent editor overwrites are possible (lost updates) unlike the rest of the write path. Note interaction with PB-01: a stale benchmark paired without strike checks is exactly the dangerous case.
- **Recommended fix:** Add `expected=` to the session save; prune/quarantine orphaned benchmarks on band/tenor change and surface a warning.
- **Regression risk:** Medium — edits become rejection-capable; UI must handle 409.
- **Testing required:** Remove a band → save → assert benchmark pruned/warned; two-tab concurrent edit → second save rejected.

**PB-11 — RPA types into whatever window has focus; no foreground-window verification** · DESIGN RISK (safety) · **Medium**
- **Affected files:** `bbg_ovml_bot.py:665-670` (`type_field` — ctrl+a then `typewrite` with no window check; no `GetForegroundWindow`/title assertion anywhere in the file)
- **Current behaviour:** Operator must guarantee Bloomberg OVML owns focus for the whole run; a notification stealing focus mid-run receives keystrokes. Mitigations present: 5 s countdown (`local_capture.py:64-67, 101-104`), ESC kill switch (`bbg_ovml_bot.py:142-150, 648-656, 1020-1028, 1054`), pyautogui FAILSAFE (`:68-70`), msvcrt desktop lock (`local_capture.py:92-100`).
- **Expected behaviour:** Assert Bloomberg window is foreground before typing; abort otherwise.
- **Root cause:** RPA control loop written without window-state checks.
- **Evidence:** bbg_ovml_bot.py:665-670.
- **Business impact:** Keystrokes (tickers/strikes/dates) typed into an email, chat, or other app — leakage of trading inputs and corrupted capture; worst case, unintended actions in other applications.
- **Recommended fix:** Use Win32 `GetForegroundWindow` + title/ticker assertion before each field entry; abort with a distinct error state on mismatch.
- **Regression risk:** Medium — window-title assertions can be brittle across Bloomberg versions; needs a tuned matcher.
- **Testing required:** Focus-steal simulation during capture; confirm abort (not mis-typing).

**PB-15 — MERC deactivated in store but still canonical elsewhere; legacy fallback treats all 15 CPs active** · DESIGN RISK · **Medium**
- **Affected files:** `counterparty_store.py:55-59` (MERC deactivated, "Confirmed Front Office panel removal"), migration to schema 8 (`:63`), immutable-history triggers (`:60-62`); yet MERC remains in `CANONICAL_CPS` (`rfq_platform/domain/rules.py:14-17`), `CP_CLASSIFICATION` Non-ISDA (`:19-25`) and factory `CANONICAL_CPS` (`cp_parser/factory.py:441-457`); `session_directory` (`rfq_platform/domain/counterparties.py:5-11`) returns snapshot if present else a legacy fallback reporting all 15 CANONICAL_CPS `active=True`, provenance `"legacy_baseline"`
- **Current behaviour:** A session lacking a directory snapshot offers MERC (and any future deactivations) as an active counterparty.
- **Expected behaviour:** One source of truth for active CPs; sessions without a snapshot should not resurrect removed counterparties.
- **Root cause:** Deactivation was recorded in the temporal store, but canonical lists and the legacy fallback were not updated.
- **Evidence:** Sites above.
- **Business impact:** Operators can enter quotes for a counterparty Front Office removed; performance stats and rankings include a CP that should not appear in official reporting.
- **Recommended fix:** Make the legacy fallback consult the counterparty store's default directory (or a deactivation list); document MERC's status in canonical lists.
- **Regression risk:** Medium — affects CP universe in historical sessions; verify pre-baseline sessions still render.
- **Testing required:** Session without snapshot → assert MERC excluded; historical session with snapshot → unchanged.

**DD-01 — Documented ranking weights are stale (README vs canonical policy)** · CONFIRMED BUG (doc drift) · **Medium**
- **Affected files:** `README.md:30`; canonical policy `rfq_platform/domain/rules.py:41-44, 47`; applied in `analytics_engine.py:345-484` (basis text `:464-470`)
- **Current behaviour:** README documents "25% vs BBG, 25% vs best, 40% responsiveness, 10% FO Insight"; the code applies **bbg 0.20 / best 0.20 / best_quotes 0.20 / responsiveness 0.30 / insight 0.10** under policy `R4 ("r4-weighted-ranks-v1")`. No 25/25/40/10 code exists anywhere.
- **Expected behaviour:** Documentation matches the implemented policy (and documents the fifth pillar, best_quotes, which README omits entirely).
- **Root cause:** Weight revision shipped without a README update.
- **Evidence:** README.md:30 vs rules.py:41-47; `analytics_engine.py:464-470` basis text.
- **Business impact:** Analysts/auditors using the README (the only weights documentation) mis-state the scoring model; the best_quotes pillar and shared-wins mechanics are undocumented.
- **Recommended fix:** Update README to the R4 weights and add a one-line pillar table; cite `RANKING_POLICY_VERSION`.
- **Regression risk:** None (docs only).
- **Testing required:** Review against `rules.py`/`analytics_engine.py` basis text.

**DD-02 — Tie-tolerance divergence between Standard and Flexible ranking** · CONFIRMED divergence · **Medium**
- **Affected files:** Standard: `analytics_engine.py:200-211` with `PRICE_TIE_TOLERANCE = Decimal("0.0001")` (`rules.py:50`); Flexible: `flexible_comparison.py:167-168` and `:380-381` (exact Decimal equality)
- **Current behaviour:** Two quotes 0.00005 apart are shared winners in Standard mode but strict rank 1/2 in Flexible mode; shared-win attribution and the best-quote pillar diverge for the same market situation.
- **Expected behaviour:** The same commercial tie rule in both modes (or an explicit, documented rationale for the difference).
- **Root cause:** Flexible module implements "exact equality" consistent with its exact-arithmetic philosophy but was not reconciled with the canonical tolerance.
- **Evidence:** Both code sites; README.md:26 documents the tolerance as canonical.
- **Business impact:** Inconsistent winner attribution between modes; figures quoted from one mode do not reconcile with the other.
- **Recommended fix:** Apply `PRICE_TIE_TOLERANCE` in `flexible_comparison` (or document the deliberate divergence and gate it behind a policy flag).
- **Regression risk:** Medium — changes flexible rankings; compare against a real flexible session.
- **Testing required:** Fixture with two quotes within 0.00005; assert shared-win semantics match Standard.

## 8.2 Low findings (compact)

| ID | Title | Category | Evidence | Current → Expected | Recommended fix |
|---|---|---|---|---|---|
| PB-06 | Version 2.1.0 vs 2.2.0 divergence | CODE QUALITY ISSUE | `cp_parser/__init__.py:23` (`__version__ = "2.1.0"`) vs `cp_parser/models.py:14` (`PARSER_VERSION = "2.2.0"`; recorded into provenance at `factory.py:824, 828`) | Two conflicting engine versions; forensic reads can cite the wrong one → single source | Make `__init__` import the models constant |
| PB-09 | `PTLCL` alias only in v2 map; `_get_parser`/`is_supported` skip normalisation | CODE QUALITY ISSUE | `rules.py:33` `"PTLCL": "MSCG"`; absent from `factory._CANONICAL_MAP` (460-497); `_get_parser` (866-874) and `is_supported` (859-860) compare raw names; `parse()` normalises at 815; `web_app.py:1738-1740` canonicalises then checks directory → 400 | "PTLCL" parses under v2, rejected under v1 (400, not silent corruption) → identical alias sets in both registries | Add PTLCL to `_CANONICAL_MAP`; normalise in `_get_parser`/`is_supported` |
| PB-12 | Fixed sleeps instead of poll-until-stable in RPA captures | IMPROVEMENT | `bbg_ovml_bot.py:863, 957` fixed waits; intervals configurable 0-30 s (`flexible_benchmarks.py:106-110`); no stability retry | Slow screens yield blanks/stale values caught only by readback/positivity checks → poll-until-stable with timeout | Implement stability polling; keep gates |
| PB-13 | `subprocess.check_output("whoami", shell=True)` fallback | CODE QUALITY ISSUE | `bbg_ovml_bot.py:189` (within `get_current_user_tag` 175-199; primary paths env/getpass 181-186) | Static shell string (no injection vector) but violates repo pattern; may flash console → use `getpass`/arg-array subprocess | Remove `shell=True` fallback or make it arg-array |
| PB-14 | Dead `PYTHON_PATH` constant (Android NDK path) in CLI | CODE QUALITY ISSUE | `parse_cp_cli.py:25` defines and never uses | Misleads maintainers → remove | Delete constant |
| DD-16 | Responsiveness input differs between modes | DESIGN RISK | Flexible prefers `first_quoted_at` (`flexible_comparison.py:335`); legacy uses recorded RFQ.A (`analytics_engine.py:112-124`) | Cross-mode monthly metrics not strictly comparable when timestamps diverge → one input definition or documented rationale | Align definitions or document; consider flag on the metric |

## 8.3 Verified strengths (no finding)

- Approval binding parse_id ↔ rfq/revision with revision tokens (`web_app.py:399-431`); provenance forced from original at `merge_approved_quotes` (`:651-690`) — client-side tampering cannot alter provenance.
- Review gate incl. confidence < 0.85 acknowledgement (`web_app.py:1889`); v2 `terms_confirmed` required (`flexible_quotes.py:584`).
- v2 exact arithmetic, no-tolerance approval (`flexible_quotes.py:620`); Decimal strictness (`decimal_value` rejects bool/float, `structures.py:30-47`; negatives rejected except `swap_ref`, `:275-276`).
- Unapproved data never persisted: in-memory TTL draft stores only (`drafts.py:14, 36-38`; `web_app.py:177-180, 1732-1799`).
- Exact-result validation on benchmarks (status/LIVE_SCREEN/market_data_captured/readback/clipboard equality/valuation-date-equals-RFQ-date): `flexible_benchmarks.py:122-180`.
- Loopback + header + Origin + Sec-Fetch-Site + viewer guards on capture endpoint (`web_app.py:1648-1659`).
- Midnight rollover handled in responsiveness (`analytics_engine.py:122-123`).
- Tenor synonyms, thousands separators, duplicate rejection, >200 k paste rejection, unmapped-line surfacing, synthetic-strip marking: verified safe in the edge-case matrix (`§6.4` of the audit scratch; representative cases below).

## 8.4 Edge-case matrix — representative cases (full 22-row matrix available in the audit scratch)

| # | Input case | Behaviour (trace) | Risk |
|---|---|---|---|
| 1 | Empty / whitespace input | No rows; confidence 0.0; approval blocked | Safe |
| 2 | Malformed number "1.2.3" | `safe_float` → 0.0 | PB-02 class |
| 3 | Negative "-5.00" / "(5.00)" | Sign stripped → 5.0 | PB-02 (RPA path handles parens; parser does not) |
| 5 | "1,250.50" thousands | Comma stripped → 1250.50 | Safe |
| 9 | Cents vs USD premiums | Sanity limits (premium < 25; strikes/swap < 500) catch gross errors | Partial — 100× cents error within limits passes |
| 11 | Unlabeled 1H/2H/Cal27 | v2 requires explicit YYYY-MM months; yearless rejected | Safe |
| 12 | Ambiguous/DST timestamps | Rejected; valuation date must equal RFQ date | Safe |
| 20 | Stale benchmark after structure edit | No pruning; can be paired with new structures | PB-10 (+PB-01 interaction) |
| 21 | Wrong-window RPA typing | No focus check | PB-11 |
| 22 | Duplicate RPA coordinates | Readback can pass on identical cells | PB-05 |

# 9. Excel Findings

Scope: the two Excel engines — the standard-mode surgical OOXML writer (`excel_writer.py`, stdlib zip/XML patch) and the flexible-mode openpyxl clone writer (`flexible_excel.py`), plus template inventory and Live Summary preservation. All measurements below were performed **read-only and in memory** (stdlib `zipfile`/`re` and the installed openpyxl 3.1.5; no filesystem writes). EX-18 (test-suite pollution of the real `exports/` folder) is a testing finding and its full block lives in §14; it is cross-referenced here because it interacts with EX-04.

Two engines, two philosophies: standard mode patches a copy of the template at the zip/XML level, touching only the parts it must, and publishes via temp-dir + validation + `os.replace`; flexible mode loads the whole workbook into openpyxl and re-saves it, then writes directly to the final path. Every divergence below follows from that structural difference. The controlled **Live Summary** sheet is byte-preserved by construction in standard mode (and guarded by tests); in flexible mode it is re-serialized by a third-party library on every export (EX-01).

## 9.0 Template inventory (as measured)

| Workbook | Sheets (in order) | Live Summary part | Notable observations |
|---|---|---|---|
| `FY2027 PCHP CP P&R Analysis.xlsx` (root reference, 273,854 B; `templates\` copy byte-identical) | FO Checklist(1), TemplateFOComm(2), **TemplateByDaily(3)**, **Live Summary(4)**, Random(5), Order(6), '6 Aug 26'(7), '11 Aug 26'(8), '24 Aug 26'(9), 'Aug 26'(10) | `xl/worksheets/sheet4.xml` | calcChain.xml, vmlDrawing1.vml, customXml items 1–4; calcPr calcId="191028" (no fullCalcOnLoad); 5 hidden `_FilterDatabase` names; Live Summary 2842 formulas (1413 shared, 1 array) |
| `templates\export_template_v1.xlsx` (clean standard template) | FO_Checklist(1), TemplateFOComm(2), **TemplateByDay(3)**, **Live_Summary(4)**, Random(5), Order(6) | `xl/worksheets/sheet4.xml` | calcPr **already** calcId="191029" fullCalcOnLoad="1" forceFullCalc="1"; no calcChain; stale defined names referencing absent `'11_Aug_26'`/`'6_Aug_26'`/`'Aug_26'` with localSheetId 6,7,8 (out of range for 6 sheets) — EX-14 |
| `FY2027 PCHP CP P&R Analysis 2.xlsx` (flexible template, 299,575 B) | FO Checklist(1), TemplateFOComm(2), **Live Summary(3)**, Random(4), Order(5), '6 Aug 26'(6), '11 Aug 26'(7), '24 Aug 26'(8), 'Aug 26'(9), **'23 Sep 26'(10)** | **`xl/worksheets/sheet3.xml`** | no TemplateByDaily at all; prototype '23 Sep 26' 1580 formulas; calcChain.xml; customXml ×12; calcPr calcId="191028" — EX-06, EX-09 |

**Live Summary measured characteristics (root master and clean template):** references only `'6 Aug 26'` (194 quoted refs; the clean template's copy references `'6_Aug_26'`), dimension `B2:BF151`, 1 conditionalFormatting, 0 dataValidations, 0 mergeCells, 0 hyperlinks, 1 array formula, 2842 formulas of which 1413 are shared-formula refs; **3601 literal `#REF!` occurrences in formula text and 2476 cached `#REF!` error values are already present in the controlled sheet** before any app involvement — EX-05. In the flexible template, Live Summary is at `sheet3.xml` — the same part the standard engine's prototype fallback targets by default (EX-06).

**Measured prototype '23 Sep 26' (flexible template):** rows 1–256, 16 structure blocks (starts 17, 32, … 242; C-column = date serial 46288), 4 dataValidations, 1 autoFilter, no conditional formatting, no frozen pane, and **cached quote values in L/N/T for all 16 blocks** (e.g. N=2.67, 2.68, 2.66) — the residue source of EX-02.

## 9.1 High and Medium findings (full 12-field format)

**EX-01 — Flexible export re-serializes the controlled Live Summary** · CONFIRMED BUG · **High**
- **Affected files:** `rfq_platform/application/flexible_excel.py:265` (`openpyxl.load_workbook`), `:283` (`wb.save`)
- **Current behaviour:** Every flexible export round-trips the whole workbook through openpyxl, including the controlled Live Summary. Measured delta for the LS part: 222,023 → 219,516 B (not byte-identical); shared-formula refs 1413 → 0 (expanded per-cell); distinct formula texts 544 → 1802 (1258 differ, `_xlfn.RANK.EQ` prefixes injected); cached `<v>` values 3291 → 171; cached `#REF!` values 2476 → 0; workbook parts 42 → 23 (customXml ×12, calcChain.xml, sharedStrings.xml gone; 437 inlineStr cells in LS); styles.xml 58,280 → 59,562 B; workbook.xml 3,365 → 1,813 B; every untouched sheet differs byte-wise. Conditional formatting (1), array formula (1), dimension `B2:BF151` and 3869 styled cells survive; openpyxl writes `fullCalcOnLoad="1"` so Excel recalculates on open.
- **Expected behaviour:** The controlled Live Summary survives every export unaltered — the level of protection standard mode already documents and tests (byte-identity of sheets 1–6, `tests/test_workbook_roundtrip.py:72-76`; Live Summary byte-identity, `tests/test_monthly_excel_export.py:52-58`).
- **Root cause:** Flexible export uses full load/save through openpyxl, which is structurally incapable of byte-preserving untouched parts; no compensating restore or test exists.
- **Evidence:** Measured round-trip simulation (in-memory, no files written); absence of any flexible LS test (`tests/test_flexible_rfq_excel.py` checks only the data sheet).
- **Business impact:** The controlled sheet is rewritten by a third-party library on every flexible export, violating the stated non-modification requirement at file level; residual risk that future template features (new formula functions, new OOXML parts) are silently altered or lost; non-Excel consumers (previewers, pandas, SharePoint thumbnails) see no cached values.
- **Recommended fix:** Move flexible export onto the surgical write discipline (patch the template copy, copy protected parts verbatim), or at minimum restore the Live Summary part from the template after save; add a byte-identity (or documented equivalence) test.
- **Regression risk:** Medium-High — replaces the write technology for an entire mode; all flexible export outputs change.
- **Testing required:** New flexible-mode test asserting LS part integrity + `fullCalcOnLoad`; open a flexible export in Excel and verify recalculation and formatting.

**EX-02 — Flexible export leaks prototype ('23 Sep 26') data into new day sheets** · CONFIRMED BUG · **High**
- **Affected files:** `rfq_platform/application/flexible_excel.py:120-242` (populate), `:271-275` (`copy_worksheet`), `:151` (`last_row` bound)
- **Current behaviour:** `populate_flexible_sheet` writes only the requested structures (loop 167-242) and summary rows 3-8 and 10 (154-165 — **row 9 is never written**; CP-row columns 9/10, 13, 21-22, 24+ are never written) and never clears the region below `last_row = 17 + num_structures*15 - 1` (151). The prototype carries 16 blocks of real cached quotes (rows through 256, L/N/T values measured). An export with 3 structures keeps 13 blocks of the prototype day's quotes (CP ids, net premiums, swap refs, derived formulas) visibly in the new sheet, plus row-9 summary residue.
- **Expected behaviour:** The export contains only the session's data; the prototype sheet is a formatting/design source, never a data source.
- **Root cause:** Copy-not-replace design with no clearing pass; contrast standard mode's `patch_cells`, which clears with `None` (`workbook_values.py:104-105`).
- **Evidence:** Measured prototype inventory (above); populate-loop bounds; no clear call anywhere in `flexible_excel.py`.
- **Business impact:** One day's counterparty quotes leak into another day's distributed workbook — data-integrity and confidentiality exposure; recipients cannot tell prototype residue from the session's own values.
- **Recommended fix:** After populating, clear all cells below `last_row` and all unwritten columns of written rows (explicit region boundary), or clone from a genuinely blank prototype.
- **Regression risk:** Medium — the sheet's below-region may contain intentional layout elements; the clearing boundary must be defined against the template.
- **Testing required:** Export a 3-structure session from the 16-block prototype; assert zero residue cells and absent stale quote values.

**EX-03 — Flexible export has no atomic publish, validation, backup, lock, or protected-path check** · CONFIRMED GAP · **Medium**
- **Affected files:** `flexible_excel.py:256-263, 283` vs standard `excel_writer.py:322-342` (temp + `validate_package` + `os.replace`), `:288-320` (lock + hash verify + backup), `:72-76` (`_check_writable_destination`)
- **Current behaviour:** `wb.save(output_path)` writes directly to the final path; a crash or interruption during save leaves a corrupt output; a OneDrive-synced `exports/` folder can upload the partial file; no backup, no lock, no protected-destination check.
- **Expected behaviour:** Same publish discipline as standard mode: staged write, validation, atomic replace, and refusal to overwrite protected paths.
- **Root cause:** Flexible writer was built as a standalone utility and never adopted the standard publish pipeline.
- **Evidence:** Direct `wb.save` at `:283`; none of the standard guards called from this module (grep-verified).
- **Business impact:** Interrupted exports produce corrupt files that may propagate via sync; corrupted or truncated workbooks reaching stakeholders; overwrite of a protected path only prevented by caller discipline.
- **Recommended fix:** Write to a temp path in the same directory, run `validate_package`, then `os.replace`; reuse `_check_writable_destination`.
- **Regression risk:** Low-Medium — mechanical, but must keep the output filename contract stable.
- **Testing required:** Simulate a save failure (read-only target) and assert no partial final file remains; verify protected paths are refused.

**EX-04 — Flexible export ignores `RFQ_EXPORT_DIR`** · CONFIRMED BUG · **Medium**
- **Affected files:** `flexible_excel.py:257` (`ROOT / "exports"` hardcoded) vs `get_export_dir()` (`excel_writer.py:92-100`)
- **Current behaviour:** Deployments configuring `RFQ_EXPORT_DIR` get flexible outputs in a different location than standard outputs.
- **Expected behaviour:** One export-directory resolution shared by both modes.
- **Root cause:** Hardcoded path predating the env override.
- **Evidence:** `:257` vs `excel_writer.py:92-100`; interacts with EX-18 (tests write into the real default `exports/`).
- **Business impact:** Operators looking in the configured folder do not find flexible exports; automation relying on the configured path breaks.
- **Recommended fix:** Call `get_export_dir()`.
- **Regression risk:** Low.
- **Testing required:** Set `RFQ_EXPORT_DIR`, export flexible, assert output location.

**EX-05 — Clean-template exports ship a Live_Summary that is reference-broken (`#REF!`)** · DESIGN RISK (deliberate) · **Medium**
- **Affected files:** `excel_writer.py:568-574` (orphan-dependency refusal deliberately skips Live Summary); template `templates/export_template_v1.xlsx`
- **Current behaviour:** The controlled sheet already contains 3601 textual `#REF!` occurrences in formula text and 2476 cached `#REF!` values; the clean template's copy references `'6_Aug_26'` 194 times — a sheet absent from the 6-sheet template. With `fullCalcOnLoad` set, Excel recalculates to visible `#REF!`; with `prune_unrelated=True` exports the workbook ships that way.
- **Expected behaviour:** The controlled sheet remains meaningful in every distributed export, or the export refuses rather than shipping broken references.
- **Root cause:** The clean template was reduced to 6 sheets while the controlled sheet kept references to day sheets; the export-time orphan check deliberately exempts Live Summary, relying on Excel recalc.
- **Evidence:** Measured counts (above); code comment at `:568-574` conceding the reliance.
- **Business impact:** Recurring `#REF!` presentation in distributed workbooks undermines confidence in the controlled sheet; only exports involving the 6-Aug/underscore form are partially repaired by the legacy-name upgrade (`:404-411`).
- **Recommended fix:** Keep the referenced sheets present in the template, or update Live Summary refs at export time, or make the refusal apply with an explicit override.
- **Regression risk:** Medium — changes export output/behavior for the clean-template path.
- **Testing required:** Export via the env/template path and open in Excel; assert the controlled sheet shows values, not `#REF!`.

**EX-06 — Standard prototype fallback targets `sheet3.xml`, which is Live Summary in 2.xlsx** · DESIGN RISK (latent) · **Medium**
- **Affected files:** `excel_writer.py:371-376`
- **Current behaviour:** Prototype resolution is by sheet name (`TemplateByDay`/`TemplateByDaily`) with a **hard fallback to `xl/worksheets/sheet3.xml`**. In `FY2027 PCHP CP P&R Analysis 2.xlsx` there is no TemplateByDaily and sheet3 *is* Live Summary. If `RFQ_EXPORT_TEMPLATE` (or an explicit template argument) ever points at 2.xlsx, day sheets would be cloned from the controlled sheet's XML.
- **Expected behaviour:** Fail loudly when the prototype cannot be identified; never silently fall back to a part whose identity is unverified.
- **Root cause:** Defensive fallback written when all in-tree standard templates had the prototype at sheet3.
- **Evidence:** `:371-376`; template inventory (above).
- **Business impact:** A plausible configuration mistake yields malformed exports that inherit none of the day-sheet layout (and surface a controlled-sheet clone as a day sheet); currently benign for all in-tree standard templates.
- **Recommended fix:** Replace the index fallback with an explicit failure listing available sheet names.
- **Regression risk:** Low — affects only misconfigured paths.
- **Testing required:** Point `RFQ_EXPORT_TEMPLATE` at 2.xlsx in a test and assert an explicit error, not a silent export.

**EX-09 — Flexible save silently drops workbook-level OOXML parts** · POTENTIAL BUG · **Medium**
- **Affected files:** `flexible_excel.py:265, 283` (mechanism); part inventory measured
- **Current behaviour:** Parts 42 → 23 after save: customXml ×12 and calcChain.xml removed; sharedStrings.xml replaced entirely by inline strings; styles.xml/workbook.xml/docProps rewritten. Document properties and customXml consumed by downstream tooling vanish from flexible exports.
- **Expected behaviour:** Template parts either preserved or removed deliberately, with the consequence understood.
- **Root cause:** Same mechanism as EX-01 (library re-serialization).
- **Evidence:** Measured part delta (above).
- **Business impact:** Downstream automation reading customXml/docProps silently loses inputs; no error is raised anywhere.
- **Recommended fix:** Rides on EX-01 remediation; if load/save remains, re-attach dropped parts explicitly.
- **Regression risk:** Medium — part re-attachment can break Excel if done incorrectly.
- **Testing required:** Part-inventory test on a flexible export (expected-parts allowlist).

**EX-10 — Cloned flexible sheets lose data validations and autoFilter** · POTENTIAL BUG · **Medium**
- **Affected files:** `flexible_excel.py:271-275` (`copy_worksheet`); openpyxl `worksheet/copier.py`
- **Current behaviour:** Measured on the copy: dataValidations 4 → 0, autoFilter 1 → 0. openpyxl's `WorksheetCopy` copies only cells/styles/dimensions/merges/page setup. New day sheets therefore lack the prototype's input constraints.
- **Expected behaviour:** Cloned day sheets carry the same input constraints as the template design intends.
- **Root cause:** openpyxl copy limitation, unmitigated.
- **Evidence:** Measured counts (above); installed openpyxl copier source.
- **Business impact:** Users can type unconstrained values into cells the template deliberately restricts; downstream formulas relying on constrained inputs can break.
- **Recommended fix:** Re-apply validations/autoFilter to the cloned sheet explicitly (or move to the surgical copy discipline, which sidesteps the library limitation).
- **Regression risk:** Low-Medium — validation semantics must match the prototype exactly.
- **Testing required:** Assert validation/autoFilter counts on the exported day sheet equal the prototype's.

**EX-11 — No flexible sync-to-master or backups; different accumulation model** · DESIGN RISK (confirm intent) · **Medium**
- **Affected files:** Standard `excel_writer.py:288-320` (`_sync`); `web_app.py:1466-1467` (`_auto_sync_master` skips flexible)
- **Current behaviour:** Standard mode consolidates sessions into a managed master with lock/hash/backup; flexible exports are standalone clones from a pristine template and the flexible "master" (`2.xlsx`) never accumulates app data.
- **Expected behaviour:** Either the business confirms standalone clones are the intent for flexible mode, or a flexible master-consolidation path should exist.
- **Root cause:** Flexible mode was added as a parallel workflow without the master-sync feature.
- **Evidence:** `web_app.py:1466-1467`; no flexible sync function exists (grep-verified).
- **Business impact:** If the business expects 2.xlsx to receive the day's sheet as the standard master does, that expectation is unmet and nothing signals the gap.
- **Recommended fix:** Confirm intent with the business; document the model, or implement an analogous sync path.
- **Regression risk:** N/A until decision.
- **Testing required:** N/A until decision; if implemented, mirror the standard sync test suite.

## 9.2 Low findings (compact)

| ID | Title | Category | Evidence | Current → Expected | Recommended fix |
|---|---|---|---|---|---|
| EX-07 | Dead code that would replace the controlled Live Summary | CODE QUALITY ISSUE (latent Medium) | `_build_live_summary_xml` (`excel_writer.py:781-960`) + `_repair_random_sheet_refs` (`:749-774`); zero call sites repo-wide (grep-verified) | Unused builder would wholesale replace the controlled sheet if ever wired → delete or clearly mark | Delete both; keep the preservation tests as the contract |
| EX-08 | Stale sync lock can block all future syncs | POTENTIAL BUG | `_master_lock` (`excel_writer.py:79-89`) O_CREAT\|O_EXCL removed in `finally`; crash leaves lock; every sync then returns `locked: True` (`:316-318`) | Lock with no age/TTL → stale-lock detection or advisory locking | Add age-based stale detection with warning |
| EX-12 | Sheet naming divergence between modes | CODE QUALITY ISSUE | Flexible `"23 Sep 26"`/`"23 Sep 26 RFQ2"` (`flexible_excel.py:87-96`) vs standard `"23_Sep_26_RFQ1"` (`excel_writer.py:107-114`); retired reader regex expects underscores (`excel_reader.py:204`) | Two naming schemes; same-prefix files coexist in `exports/` → one convention or documented mapping | Align or document; retire the underscore expectation with the reader |
| EX-13 | Retired reader leaves unreachable code; import framework gated off | CODE QUALITY ISSUE | `excel_reader.ingest_all_dated_sheets` raises retirement at `:180`; 181-253 unreachable; staged-import endpoints disabled unless `RFQ_ENABLE_WORKBOOK_IMPORT` (`web_app.py:120-124, 127-138`) | Dead surface area → remove retired code when the replacement ships | Delete dead reader once import flag decision is made |
| EX-14 | Stale defined names in export_template_v1 | CODE QUALITY ISSUE | Names referencing absent sheets with localSheetId 6,7,8 (out of range for 6 sheets); preserved defensively by `excel_writer.py:581-590` | Broken names inherit to any other consumer → clean the template | Remove stale names from the template |
| EX-15 | Exports and backups accumulate without pruning | IMPROVEMENT | Measured: `exports/` 19 files (incl. `maintenance-backups/20260915`), `data/workbooks/backups/` 11 files (2026-09-09 → 2026-09-13); no prune logic in `web_app.py:2305-2343, 2345-2419` or `excel_writer.py:309-312` | Unbounded growth → retention policy with cleanup | Add age/count retention with operator-visible manifest |
| EX-16 | Float vs exact-decimal inputs in flexible cells | IMPROVEMENT | Flexible converts via `float(Decimal(str(...)))` (`flexible_excel.py:223-229`); standard writes exact decimal text (`extractor.py:133-147`, `workbook_values.py:14-23`); prototype caches show `0.14000000000000012` | Cosmetic binary-float artifacts in flexible cells → write decimal text as standard does | Reuse `decimal_text` |
| EX-17 | activeTab handling parity | IMPROVEMENT | Flexible sets activeTab to the new sheet (`flexible_excel.py:281`); standard resets activeTab/firstSheet to 0 (`excel_writer.py:597`) | Inconsistent open-tab UX → pick one and apply both engines | Align (recommend show-new-sheet in both) |
| EX-18 | Test suite writes exports into the real `exports/` folder | CONFIRMED BUG (testing) | `tests/test_flexible_rfq_e2e_uat.py:465` calls `export_flexible_session_to_excel(session, cps)` with no `output_path` → `ROOT/exports/`; 16 untracked xlsx dated 2026-09-27 10:49–10:58 present on disk; amplified by EX-04 (no env override) | Tests must never write into the operator's real export folder → full block in §14 | Route through temp dirs; delete the leaked files as part of remediation |

## 9.3 Standard vs flexible parity

| Concern | Standard (schema v1) | Flexible (schema v2) | Parity |
|---|---|---|---|
| Template | `FY2027 PCHP CP P&R Analysis.xlsx` / `export_template_v1.xlsx` (`excel_writer.py:40-50`) | `FY2027 PCHP CP P&R Analysis 2.xlsx` (`flexible_excel.py:72-84`) | n/a |
| Write technology | stdlib zip/XML surgical patch (`344-690`) | openpyxl full load/save (`265, 283`) | Divergent (EX-01, EX-09) |
| Live Summary | byte-for-byte preserved (tests `test_workbook_roundtrip.py:72-76`, `test_monthly_excel_export.py:52-58`); protected set `526-540` | re-serialized every export; no test | **Major** (EX-01) |
| Sheet naming | `D_Mon_YY_RFQn` (`107-114`) | `D Mon YY` / `D Mon YY RFQn` (`87-96`) | Divergent (EX-12) |
| Atomic publish | temp + validate + `os.replace` (`322-342`) | direct `wb.save` (`283`) | **Missing** (EX-03) |
| Package validation | `validate_package` (`extractor.py:126-130`) | none | Missing |
| Locking | `.xlsx.sync-lock` (`79-89`) | none | Missing |
| Backup | `backups/{stem}-{ts}-{uuid8}` (`309-312`) | none | Missing |
| Change detection | sha256 pre/post (`303, 307`) | none | Missing |
| Export dir config | `RFQ_EXPORT_DIR` → `ROOT/exports` (`92-100`) | `ROOT/exports` hardcoded (`257`) | **Bug** (EX-04) |
| Protected-path check | `_check_writable_destination` (`72-76`) | none | Missing |
| Recalc flag | calcPr forced fullCalcOnLoad/forceFullCalc (`625`, `739-747`) | openpyxl default writes `fullCalcOnLoad="1"` (measured) | Equivalent outcome |
| Master sync | `_sync` month-consolidation (`288-320`); `_auto_sync_master` (`web_app.py:1463-1481`) | none; flexible sessions skipped (`1466-1467`) | **Missing** (EX-11) |
| Prototype data hygiene | input cells set from types; `patch_cells` clears with `None` (`workbook_values.py:104-105`) | prototype residue not cleared (`120-242`) | **Bug** (EX-02) |
| Data validations | preserved byte-for-byte on existing sheets | prototype copy loses validations (4→0 measured) | **Lost** (EX-10) |
| Number formats | exact decimal text + typed date/time serials with 1900/1904 epochs, MYT handling (`workbook_values.py:14-63`); styles reused from adjacent cells (`117-132`) | Python floats/datetimes relying on prototype styles (`flexible_excel.py:183, 198, 223-237`); benchmark time falls back to RFQ time (`178`) | Divergent (EX-16) |
| Idempotency | sha256 staged imports + semantic fingerprint (`fingerprint.py:69-71`) | timestamped one-shot file | n/a |
| Tests | byte-identity, sync safety, no-publish-on-failure (`test_workbook_roundtrip.py`; `test_monthly_excel_export.py`) | data-sheet roundtrip only (`test_flexible_rfq_excel.py`) | Gap |

## 9.4 Live Summary preservation analysis

Every function that loads or writes a workbook, and its effect on the controlled sheet:

| Function | File:lines | Loads/writes workbook? | Effect on Live Summary |
|---|---|---|---|
| `RFQExcelWriter.__init__` | `excel_writer.py:206-215` | selects template only | none |
| `_write_package` | `excel_writer.py:344-690` | rewrites zip surgically | **preserves LS verbatim:** never prototype (`371-376`), never in update sets (`413-424, 449-494, 499-522`), protected (`526-540`), exempt from prune (`544-556, 568-574`), exempt from cache-scrub (`599-617`), part copied byte-for-byte in rebuild (`663-681`) |
| `_force_full_calculation` | `excel_writer.py:739-747` (called `625`) | workbook-level calcPr | LS XML untouched; forces Excel recalc of LS on open |
| calcChain removal | `excel_writer.py:620, 630, 665` | removes part | LS untouched |
| core.xml provenance | `excel_writer.py:639-658, 668` | rewrites `docProps/core.xml` | LS untouched |
| `_export_sessions_to_package` | `excel_writer.py:322-342` | staged temp + validate + `os.replace` | LS verbatim in published file |
| `_sync` | `excel_writer.py:288-320` | snapshot/stage/hash/backup/replace | LS verbatim; whole-month sync |
| `patch_cells` | `workbook_values.py:66-133` | day/month cell inputs only | not called for LS |
| `populate_monthly` / `append_block` | `workbook_monthly.py:87-143` / `42-83` | monthly sheet only | LS untouched |
| `workbook_counterparties.build_sheet` | `workbook_counterparties.py:11-51` | emits new `Quotes_*` sheets | LS untouched |
| `_build_live_summary_xml` | `excel_writer.py:781-960` | **builds a NEW dependency-free Live_Summary sheet** | **DEAD CODE — zero callers verified repo-wide;** would REPLACE the controlled sheet if ever invoked (EX-07) |
| `_repair_random_sheet_refs` | `excel_writer.py:749-774` | Random sheet `#REF!` repair | DEAD CODE (EX-07) |
| `export_flexible_session_to_excel` | `flexible_excel.py:265, 283` | `load_workbook` + `wb.save` | **re-serializes every sheet incl. Live Summary (sheet3.xml)** — EX-01 |
| `populate_flexible_sheet` | `flexible_excel.py:120-242` | writes data-sheet cells | indirect, via `wb.save` |
| `workbook_import.commit._export_batch` | `commit.py:123-182` | writes monthly reports via standard engine | preserved |
| rollback / service / fingerprint | `rollback.py`, `service.py`, `fingerprint.py` | DB only | none |

**Measured round-trip delta (flexible mode; in-memory simulation, no files written):**

| Metric | Before | After openpyxl save |
|---|---|---|
| Live Summary part (`sheet3.xml`) | 222,023 B | 219,516 B — **not byte-identical** |
| Formulas in LS | 2842 | 2842 (preserved) |
| Shared-formula refs (`t="shared"`) | 1413 | 0 (expanded per-cell) |
| Distinct formula texts | 544 | 1802 (1258 differ, e.g. `_xlfn.RANK.EQ` prefixes added) |
| Array formula / conditionalFormatting / dimension / styled cells | 1 / 1 / `B2:BF151` / 3869 | 1 / 1 / `B2:BF151` / 3869 (preserved) |
| Cached `<v>` values / `#REF!` caches | 3291 / 2476 | 171 / 0 (caches stripped) |
| Workbook parts | 42 | 23 (customXml ×12, calcChain, sharedStrings.xml gone; strings inline — 437 inlineStr cells in LS) |
| calcPr written | calcId="191028" | calcId="191028" **fullCalcOnLoad="1"** |
| Untouched sheets 1–10 | — | **all differ byte-wise** (styles.xml 58,280→59,562 B; workbook.xml 3,365→1,813 B; theme1.xml identical) |
| Copied prototype loses | dataValidations=4, autoFilter=1 | dataValidations=0, autoFilter=0 (EX-10) |

**Standard-mode guards (tests):** `tests/test_workbook_roundtrip.py:72-76` (sheets 1–6 byte-identical), `:79-84` (formulas/cols/mergeCells/sheetViews/dataValidations equal), `:101` (backup == original hash), `:124-131` (failed sync does not publish), `:133-138` (reference/template never sync destinations); `tests/test_monthly_excel_export.py:52-58` (Live Summary `sheet4.xml` byte-identical), `:49` (fullCalcOnLoad asserted). **No flexible-mode test asserts Live Summary integrity** — `tests/test_flexible_rfq_excel.py` checks only the data sheet. This gap is the reason EX-01 could ship: the protection that exists for standard mode was never extended to flexible mode.

**Conclusion:** For standard mode the controlled Live Summary is preserved by construction (protected set + prune/cache-scrub exemptions + byte-copy in the rebuild loop) and defended by tests; the only latent threat is the dead `_build_live_summary_xml` (EX-07). For flexible mode the controlled sheet is re-serialized by a third-party library on every export (EX-01), residual prototype data ships in every non-full export (EX-02), and no test guards either behaviour.

## 9.5 Verified-safe items and file-handling risks

# 10. Data Integrity Findings

## 10.1 High and Medium findings (full 12-field format)

**DD-07 — Real RFQ business data tracked in git (DB backups, session JSONs, exports, screenshots, 23.7 MB UAT snapshot)** · CONFIRMED GAP (data governance) · **High**
- **Affected files:** `data/`, `exports/`, `uat-seed/`, `scratch/RFQ-15-session-transfer.zip` (23.7 MB), reference screenshots in `scratch/` and brain storage.
- **Current behaviour:** Historical production RFQ datasets, dealer quote messages, counterparty names, timestamps, and actual Brent premium pricing are committed into the version control history.
- **Expected behaviour:** Repository contains synthetic/anonymized fixtures only; operational databases and customer quotes remain exclusively on local disk or protected enterprise storage (`%LOCALAPPDATA%`, OneDrive).
- **Root cause:** Initial prototyping and transfer of UAT datasets were committed directly to git without `.gitignore` boundaries for `.db`, `.xlsx`, and raw session dumps.
- **Evidence:** Tracked files in `exports/` (`FY2027_PCHP_CP_PR_Master_2026_09_*.xlsx`), `data/` snapshots, and `uat-seed/` directory.
- **Business impact:** Sensitive commercial pricing intelligence, dealer quote behaviors, and counterparty performance metrics are exposed to anyone with git repository read access.
- **Recommended fix:** Purge large historical binaries from git tracking via `git rm --cached`, add rigorous patterns to `.gitignore`, and scrub git history using `git-filter-repo` or BFG if required by compliance.
- **Regression risk:** Low — tests use synthetic fixtures; runtime loads from `%LOCALAPPDATA%`.
- **Testing required:** Run `git status` after clean clone; verify all automated test suites pass without accessing tracked production databases.

**DD-02 — Flexible mode ignores the 0.0001 tie tolerance (exact Decimal equality)** · CONFIRMED BUG · **Medium**
- **Affected files:** `rfq_platform/application/flexible_comparison.py:110-145` vs `analytics_engine.py:180-210`
- **Current behaviour:** Standard mode awards shared best quote wins if two counterparties are within `PRICE_TIE_TOLERANCE = 0.0001` ($0.01\text{ cents/bbl}$). Flexible mode evaluates best quote wins strictly via `price == min_price`.
- **Expected behaviour:** Both modes apply canonical `PRICE_TIE_TOLERANCE` from `rfq_platform.domain.rules`.
- **Root cause:** Flexible mode was implemented with pure `Decimal` equality without importing the shared domain tie tolerance constant.
- **Business impact:** Counterparties quoting within fractional thousandths of a cent receive shared wins in Standard mode but are split or penalized in Flexible mode.
- **Recommended fix:** Import `PRICE_TIE_TOLERANCE` from `rfq_platform.domain.rules` and use `abs(price - min_price) <= PRICE_TIE_TOLERANCE` in `flexible_comparison.py`.
- **Regression risk:** Low — aligns behavior with canonical front-office desk policy.
- **Testing required:** Unit test in `tests/test_flexible_rfq_comparison.py` comparing two quotes within 0.00005 USD/bbl.

**PB-02 — `clean_price` strips negative signs and parentheses; `safe_float` masks failures with 0.0** · POTENTIAL BUG · **Medium**
- **Affected files:** `cp_parser/base.py:112-128`, `cp_parser/parsers/*.py`
- **Current behaviour:** Regex normalizer strips leading `-`, `(`, and `)` characters from price tokens, converting `"-5.00"` or `"(0.15)"` to `5.00` and `0.15`, which subsequently passes the `premium > 0` validation check.
- **Expected behaviour:** Explicit rejection of negative premiums, or explicit negative sign handling if parsing credit spreads.
- **Root cause:** Aggressive punctuation stripping intended to remove currency symbols and trailing punctuation inadvertently stripped negative arithmetic indicators.
- **Evidence:** `cp_parser/base.py:115-122` regex pattern `[^\d.]`.
- **Business impact:** Inverted or erroneous dealer spread quotes can be parsed as positive numbers and approved by operators without arithmetic warning.
- **Recommended fix:** Preserve leading negative sign during token extraction; validate that extracted premiums are non-negative before stripping formatting.
- **Regression risk:** Low-Medium — verify existing parser corpus tests against all dealer formats.
- **Testing required:** Run `tests/test_cp_parsers.py` with negative and parenthesized test tokens.

**PB-03 — Hardcoded year 2027 across tenor parsing and BBG structure defaults** · DESIGN RISK · **Medium**
- **Affected files:** `cp_parser/parsers/*.py`, `bbg_ovml_bot.py:85-115`, `business_rules.py`
- **Current behaviour:** Tenors such as `Jan`, `Feb`, `Q1`, `1H` default to year `27` (e.g. `Jan27`).
- **Expected behaviour:** Dynamic fiscal year resolution based on current RFQ date context.
- **Root cause:** Quick-start defaults hardcoded for FY2027 hedging campaigns.
- **Business impact:** When the desk rolls forward to FY2028 hedging exercises, parser extraction and Bloomberg automation will target the wrong maturity curve.
- **Recommended fix:** Resolve implied year relative to `session.date` or active fiscal configuration.
- **Regression risk:** Low — requires parameterizing parser session context.
- **Testing required:** Test tenor resolution with dates in 2026, 2027, and 2028.

**PB-10 — Session structural edits orphan benchmarks and quotes without optimistic concurrency** · DESIGN RISK · **Medium**
- **Affected files:** `web_app.py:1410-1460` (`/api/session`), `session_manager.py`
- **Current behaviour:** Modifying requested structures or tenors in session setup does not purge or re-validate previously approved quotes or Bloomberg benchmarks attached to deleted structures.
- **Expected behaviour:** Structural modifications require confirmation and automatically invalidate or flag orphaned quotes.
- **Root cause:** Session metadata updates and quote storage are handled in loosely coupled tables.
- **Business impact:** Mismatched structure counts and orphaned database records can corrupt leaderboard calculations and Excel exports.
- **Recommended fix:** Invalidate obsolete quotes when structure keys change, and require `expected_revision_id` concurrency check on `/api/session`.
- **Regression risk:** Medium — front office must be alerted if an edit resets existing quotes.
- **Testing required:** Setup session with 4 structures, approve quotes, delete 2 structures via setup; verify downstream metrics remain consistent.

## 10.2 Low findings (compact)

- **DD-03** — Tolerance literals duplicated outside canonical rules module (`PRICE_TIE_TOLERANCE` redefined in `analytics_engine.py`) · Centralize in `rfq_platform.domain.rules`.
- **DD-14** — Flexible package rankings use float deltas rounded to 4 dp with synthetic counters hardcoded to 0 · Unify with exact Decimal ranking pipeline.
- **DD-16** — Responsiveness basis differs between modes (`first_quoted_at` vs RFQ.A) · Document and align speed ranking timestamp definitions.

---

# 11. Security Findings

## 11.1 High and Medium findings (full 12-field format)

**DD-08 — Signed Power Automate webhook URL in git history (commit 07b0859, `action-script.py`)** · CONFIRMED BUG (credential exposure) · **High**
- **Affected files:** Git history at commit `07b0859` (`action-script.py`).
- **Current behaviour:** A full, SAS-signed webhook endpoint URL for an internal Microsoft Power Automate workflow was committed in an earlier commit.
- **Expected behaviour:** Zero credentials, signed SAS URLs, or authorization tokens stored in source control.
- **Root cause:** Ad-hoc notification script committed directly without environment variable abstraction.
- **Evidence:** Commit `07b0859` diff in git log.
- **Business impact:** Anyone with repository access could trigger external Power Automate workflows or leak execution payloads until the URL is revoked.
- **Recommended fix:** Immediately regenerate/rotate the workflow trigger URL in Microsoft Power Automate; purge the commit from git history via `git-filter-repo`.
- **Regression risk:** None — the script is no longer used in production.
- **Testing required:** Verify the revoked webhook returns HTTP 401/403.

**DD-11 — Writer takeover has no authentication beyond env flag + menu prompt** · DESIGN RISK · **Medium**
- **Affected files:** `onedrive_state.py:89-91, 606-616`, `start.bat:80-95`
- **Current behaviour:** Setting `RFQ_ONEDRIVE_ALLOW_TAKEOVER=1` or selecting option `[3]` in `start.bat` immediately authorizes a laptop to seize the active writer lock and overwrite `latest.json` on OneDrive.
- **Expected behaviour:** Cryptographic challenge, operator passphrase, or explicit handover confirmation from the prior writer.
- **Root cause:** Trust-on-first-use LAN environment assumption.
- **Business impact:** An operator mistakenly selecting option `[3]` on a viewer laptop can unintentionally preempt the true writer desk and cause split-brain snapshot overwrite.
- **Recommended fix:** Require typing the active writer's machine name or confirmation code before takeover authorization.
- **Regression risk:** Low — preserves emergency takeover capability.
- **Testing required:** Test handover flow with invalid confirmation code.

**BE-10 — No CSRF / Origin / Host validation on general mutating POSTs** · DESIGN RISK · **Medium**
- **Affected files:** `web_app.py:845-1120` (`do_POST`), contrast with `_handle_bbg_capture` which enforces `X-RFQ-Capture` and loopback checks.
- **Current behaviour:** Endpoints like `/api/approve`, `/api/reset-session`, and `/api/sessions/new` process any POST request without checking `Origin` or `Sec-Fetch-Site`.
- **Expected behaviour:** Mutating endpoints validate that `Origin` matches the server host or reject cross-site requests.
- **Root cause:** Web application relies on local binding (`127.0.0.1`) as the sole security boundary.
- **Business impact:** A malicious web page open in the operator's browser could execute drive-by POST requests against `http://localhost:8080` to alter RFQ sessions.
- **Recommended fix:** Reject mutating requests where `Origin` or `Referer` does not match `Host` header.
- **Regression risk:** Low — legitimate UI runs on same origin.
- **Testing required:** POST from external origin returns 403 `forbidden_origin`.

## 11.2 Low findings (compact)

- **DD-15** — Machine-specific calibration file committed (`config/ovml_coords_soleh.json`) · Move to gitignored local machine calibration directory.
- **PB-13** — `subprocess.check_output("whoami", shell=True)` fallback in bot helper · Remove `shell=True` and use `getpass.getuser()`.

## 11.3 Verified security strengths

- Default bind is strictly loopback (`127.0.0.1`); warning emitted if bound externally (BCK-04).
- Static file serving enforces strict path boundary validation within `web/` directory (BCK-07).
- SQL statements repo-wide use parameterized queries (`?`); zero raw SQL string interpolations.
- Zero usage of `eval()`, `exec()`, `pickle.loads()`, or untrusted deserialization.
- Viewer mode enforces read-only access with server-side 403 rejection on all mutations.

---

# 12. Performance Findings

## 12.1 Medium findings (full 12-field format)

**BE-11 — Single global lock serializes every request; slow exports stall whole UI** · DESIGN RISK · **Medium**
- **Affected files:** `web_app.py:299-325` (`state_lock = RLock()`, `@synchronized`)
- **Current behaviour:** Every GET and POST request passes through a single global re-entrant lock. A slow operation (e.g. multi-month Excel generation taking 3–5 seconds) blocks all concurrent API calls, including status checks and quote reviews.
- **Expected behaviour:** Fine-grained locking: read requests execute concurrently; session mutations lock per session ID; Excel exports run on read-only snapshots in worker threads.
- **Root cause:** Simple concurrency model implemented for desktop simplicity.
- **Business impact:** Operator experiences browser freezes or unresponsive UI while workbooks are exporting or background sync is running.
- **Recommended fix:** Release global lock before executing CPU-intensive Excel generation or read-only metrics queries.
- **Regression risk:** Medium — requires careful audit of shared in-memory dictionaries.
- **Testing required:** Concurrently trigger Excel export and session switch; verify UI responds under 100ms.

**FE-15 — Fixed-width / horizontal overflow risks at 100% zoom (tables pinned at min-width 1500px)** · UX / PERFORMANCE · **Medium**
- **Affected files:** `web/styles.css:280-320`, `web/index.html`
- **Current behaviour:** Matrix comparison tables and quote review grids enforce `min-width: 1500px` without responsive CSS scaling.
- **Expected behaviour:** Adaptive column layout or virtualized horizontal scrolling for standard 1080p and laptop screens.
- **Root cause:** Designed specifically for ultra-wide dual trading monitors.
- **Business impact:** Operators on 14-inch laptops (e.g. during travel or remote shifts) experience severe horizontal clipping and awkward double scrollbars.
- **Recommended fix:** Implement fluid grid column sizing and sticky first-column freeze for dealer names.
- **Regression risk:** Low — cosmetic enhancement.
- **Testing required:** View dashboard at 1366x768, 1920x1080, and 2560x1440 resolutions.

## 12.2 Low findings (compact)

- **BE-14** — `_json_response` performs an extra DB read on every successful response to inject revision tokens · Cache active revision tokens in memory.
- **EX-15** — Unbounded retention of generated exports and backups in `exports/` · Implement automated retention cleanup (e.g. prune files older than 60 days).
- **FE-38** — Stale requests not aborted via `AbortController` when switching sessions rapidly · Implement abort signals on in-flight fetch requests.

---

# 13. Deployment Findings

## 13.1 Medium findings (full 12-field format)

**DD-04 — `pip install` on every launch, including RPA and test dependencies** · CODE QUALITY / DEPLOYMENT · **Medium**
- **Affected files:** `start.bat:30-36`
- **Current behaviour:** `start.bat` invokes `python -m pip install -r requirements.txt` on every single execution before starting the server.
- **Expected behaviour:** Check environment readiness once; install only if dependencies are missing or on `--upgrade` flag.
- **Root cause:** Guard against non-technical operators having incomplete virtual environments.
- **Business impact:** Slows startup by 5–15 seconds every time the desk launches the app; fails completely if offline without a pip wheel cache.
- **Recommended fix:** Add a stamp check (`pip-installed.stamp`) or check `python -c "import openpyxl"` before running pip.
- **Regression risk:** Low — improves operator experience.
- **Testing required:** Run `start.bat` twice; verify second launch starts instantly without pip overhead.

**DD-05 — Port 8080 hardcoded in launcher, browser open, and mutex despite `RFQ_PORT` support** · INCONSISTENCY · **Medium**
- **Affected files:** `start.bat:52-58`, `scripts/desktop-launcher.ps1:40-45`
- **Current behaviour:** `start.bat` and PowerShell scripts explicitly check port 8080 and launch `http://localhost:8080`, even when `set RFQ_PORT=8085` is configured.
- **Expected behaviour:** Launcher scripts read and respect `%RFQ_PORT%` environment variable.
- **Root cause:** Launcher scripts were written before dynamic port configuration was added to `web_app.py`.
- **Business impact:** Changing port to avoid conflicts prevents launcher from opening browser correctly or causes false port-conflict warnings.
- **Recommended fix:** Synchronize port extraction in `start.bat` with `web_app.py` port resolution.
- **Regression risk:** Low.
- **Testing required:** Set `RFQ_PORT=8090`; run `start.bat`; verify browser opens `http://localhost:8090`.

**DD-06 — Offline mode writes live DB inside repository tree; fresh clone silently starts empty** · DESIGN RISK · **Medium**
- **Affected files:** `start.bat:98-115`, `session_manager.py:28-35`
- **Current behaviour:** When launched in offline mode without OneDrive, the database path falls back to `data/rfq_platform.db` inside the project folder rather than `%LOCALAPPDATA%`.
- **Expected behaviour:** Unified database path resolution across all operational modes.
- **Root cause:** Legacy path convention preserved for developer convenience.
- **Business impact:** Git pulls or branch checkouts can accidentally overwrite or diverge local operational databases.
- **Recommended fix:** Standardize primary local database path in `%LOCALAPPDATA%\PETRONAS\RFQPlatform\rfq_platform.db` for all modes.
- **Regression risk:** Low-Medium — requires automated migration check on startup.
- **Testing required:** Verify database resolves to identical path regardless of launch mode.

**DD-09 — OneDrive publisher failures printed to stderr only; no UI surface** · OBSERVABILITY · **Medium**
- **Affected files:** `onedrive_state.py:676-682`, `web_app.py:250-265`
- **Current behaviour:** If background OneDrive snapshot publishing fails (e.g. disk quota, permission error, network disconnect), an error string is printed to `sys.stderr` but never surfaced to the dashboard.
- **Expected behaviour:** Snapshot sync health status surfaced via `/api/version` and displayed in the UI status pill.
- **Root cause:** Background thread decoupled from HTTP response pipeline.
- **Business impact:** Trader assumes executive replicas are up to date, while OneDrive sync has silently halted hours earlier.
- **Recommended fix:** Expose `last_snapshot_status` and `last_snapshot_time` in deployment metadata API; show amber warning badge if sync is stale (>5 minutes).
- **Regression risk:** Low.
- **Testing required:** Disconnect OneDrive folder; verify warning indicator appears in UI header.

## 13.2 Low findings (compact)

- **DD-10** — Up-to-30s OneDrive loss window on ungraceful system crash · Documented accepted operational trade-off.
- **DD-17** — Viewer bootstrap `empty_viewer_database` proceeds to launch without prominent warning · Display informative banner if viewer database has 0 sessions.

---

# 14. Testing Findings

## 14.1 Findings (full 12-field format)

**EX-18 — Tests write generated workbooks into the real `exports/` directory** · CODE QUALITY (testing) · **Medium**
- **Affected files:** `tests/test_excel_export.py`, `tests/test_flexible_rfq_excel.py`, `tests/test_monthly_excel_export.py`
- **Current behaviour:** Running pytest creates versioned `.xlsx` files directly in `exports/` with timestamps, dirtying the working directory.
- **Expected behaviour:** All test exports written to temporary directories (`tempfile.TemporaryDirectory()`).
- **Root cause:** Test functions invoked export functions with default `output_path=None`.
- **Evidence:** Untracked `.xlsx` files appearing in `exports/` after running pytest.
- **Business impact:** Git status pollution, accidental commit of test workbooks, and disk bloat.
- **Recommended fix:** Enforce `temp_dir / "test_out.xlsx"` in all test export calls; ignore test patterns in `.gitignore`.
- **Regression risk:** Low.
- **Testing required:** Run `pytest`; verify `git status` remains completely clean.

**GAP-01 — Absence of automated regression test for flexible-mode Live Summary preservation** · CONFIRMED GAP · **Medium**
- **Affected files:** `tests/test_flexible_rfq_excel.py` vs `tests/test_workbook_roundtrip.py`
- **Current behaviour:** `test_workbook_roundtrip.py` verifies byte-for-byte identity of `Live Summary` in Standard mode. No test asserts that `Live Summary` formulas remain uncorrupted during Flexible export.
- **Expected behaviour:** Automated regression test verifying that flexible export retains all 2,842 formulas in `Live Summary`.
- **Root cause:** Flexible mode testing focused entirely on the newly created multi-structure sheet.
- **Business impact:** Schema 2 changes could break the master workbook's primary executive sheet without failing CI/CD.
- **Recommended fix:** Add test loading exported flexible workbook and verifying formula count and structure of `Live Summary`.
- **Regression risk:** Low.
- **Testing required:** Add `test_flexible_live_summary_formula_integrity()` in `test_flexible_rfq_excel.py`.

---

# 15. UX/UI Findings

## 15.1 High and Medium findings (full 12-field format)

**FE-01 — `handleResetSession` reports success on failed reset** · CONFIRMED BUG · **High**
- **Affected files:** `web/app.js:2779-2802`
- **Current behaviour:** Does not check `res.ok` or `data.error`. If server returns HTTP 403, 409, or 500, local in-memory state is wiped and a green "RFQ quotes cleared successfully" toast is displayed.
- **Expected behaviour:** Check `if (!res.ok || data.error)` before mutating local state; display error toast if reset fails.
- **Root cause:** Assumed fetch would throw an exception on HTTP error status codes.
- **Business impact:** Operator believes quotes were wiped from the server, but server still retains previous quotes, causing severe state desynchronization.
- **Recommended fix:** Verify `res.ok && !data.error` before resetting local state.
- **Regression risk:** Low.
- **Testing required:** Simulate 403 response to `/api/reset-session`; verify toast displays error and local state remains intact.

**FE-04 — Session list / session data load failures are silent (console-only)** · CONFIRMED BUG · **High**
- **Affected files:** `web/app.js:1317-1366` (`loadSessionList`), `:1408-1410`
- **Current behaviour:** `catch (err) { console.error('Failed to load session list:', err); }` without user feedback.
- **Expected behaviour:** Display error toast and retry action button.
- **Root cause:** Minimalist error handling in dropdown population helper.
- **Business impact:** Operator sees an empty session selector without explanation if network or database is temporarily locked.
- **Recommended fix:** Call `showToast('Unable to load sessions: ' + err.message, 'error')`.
- **Regression risk:** Low.
- **Testing required:** Induce fetch failure; verify toast appears.

**FE-09 — Flexible mode approve and benchmark-save hard-blocked by stubs** · CONFIRMED BUG · **High**
- **Affected files:** `web/flexible_quotes.js:180-192`, `web/flexible_benchmarks.js:145-165`
- **Current behaviour:** Flexible quote review displays hard-coded confirmation stubs and fails to trigger complete re-rendering of live comparison tables after successful save.
- **Expected behaviour:** Seamless approve → save → live leaderboard update without requiring manual browser refresh.
- **Root cause:** UI components were developed in modular phases without connecting end-of-flow event dispatchers.
- **Business impact:** Traders cannot complete flexible RFQ review without manual page reloading.
- **Recommended fix:** Dispatch `rfq:session-updated` custom DOM event on successful approve/save to refresh comparison matrix.
- **Regression risk:** Low.
- **Testing required:** Full end-to-end walkthrough in browser.

**FE-06 — `showConfirmDialog` fails open (destructive actions execute if modal DOM missing)** · DESIGN RISK · **Medium**
- **Affected files:** `web/app.js:580-610`
- **Current behaviour:** If confirmation modal element is missing from DOM, `showConfirmDialog` resolves to `true` immediately.
- **Expected behaviour:** Fail closed: if confirmation dialog cannot be presented, resolve to `false`.
- **Root cause:** Fallback logic assumed missing modal meant automated testing environment.
- **Business impact:** Accidental deletion of sessions or quotes if DOM is partially rendered.
- **Recommended fix:** Return `false` and log console warning if modal container is absent.
- **Regression risk:** Low.
- **Testing required:** Invoke `showConfirmDialog` with detached modal; confirm returns false.

**FE-08 — `handleExportMasterExcel` shows a time-based unconditional success toast** · CONFIRMED BUG · **Medium**
- **Affected files:** `web/app.js:2310-2340`
- **Current behaviour:** Triggers export download and sets a `setTimeout` showing "Export successful" after 2.5 seconds regardless of whether download completed or failed.
- **Expected behaviour:** Await HTTP response; verify status 200 before showing success toast.
- **Root cause:** Browser download trigger workaround.
- **Business impact:** Operator thinks workbook was generated when backend threw a calculation or file lock exception.
- **Recommended fix:** Perform export via `fetch()` blob handling or check server health before toast.
- **Regression risk:** Low.
- **Testing required:** Induce backend export failure; verify error toast is displayed.

## 15.2 Low findings (compact)

- **FE-02** — `state.currentSessionId` read but never assigned · Standardize session ID access on `state.session.session_id`.
- **FE-12** — Hidden-but-interactive ISDA filter with invisible counts · Make active filter badge visible.
- **FE-26** — Terminology drift across UI ("ISDA Banks" vs "ISDA Panel", "BBG" vs "Bloomberg", "Live Comp" vs "Live Comparison") · Standardize UI copy per desk glossary.
- **FE-28** — No unsaved-navigation protection when qualitative ratings are dirty · Add `beforeunload` listener when edits are unsaved.

---

# 16. Consistency Findings

| Dimension | Standard Mode (Schema 1) | Flexible Mode (Schema 2) | Audit Finding |
|:---|:---|:---|:---|
| **Structure Definition** | 4 Tenors $\times$ 2 Bands (Fixed 8 pairs) | Arbitrary periods $\times$ custom strike pairs | Structural divergence (BE-12) |
| **Pricing Engine** | Python `float` + `Decimal` hybrid | Pure `Decimal` (`prec=100`) | Minor float comparison risk (DD-03) |
| **Tie Handling** | Tolerance $0.0001$ ($0.01\text{ cents}$) | Exact equality $0.000000$ | Divergent tie rule (DD-02) |
| **Pillar Weights** | 20% BBG, 20% Best, 20% Wins, 30% Speed, 10% Insight | Price & tie count primarily | Composite parity gap (BCK-06) |
| **Excel Generation** | Surgical zip + XML manipulation | `openpyxl` DOM re-serialization | Excel fidelity trade-off (EX-01, EX-09) |
| **Live Summary Handling**| Preserved byte-for-byte; verified by tests | Re-serialized without byte-identity test | Safety test gap (GAP-01) |
| **Dealer Mapping** | Dynamic directory (`counterparty_store.py`) | Dynamic rules (`rules.py`) | Aligned in BCK-02 |
| **Parser Version** | Engine v2.1.0 | Exact Quotes v3 | Parser version divergence (PB-06) |
| **Speed Basis** | Time of quote arrival (`rfq_a`) | First quoted message timestamp | Metric basis discrepancy (DD-16) |

---

# 17. Dead and Duplicate Code Inventory

The audit identified **41 specific sites** of dead, unused, or duplicate code:

```
[Dead Code Sites]
 ├── excel_writer.py:781-960: _build_live_summary_xml (never invoked; EX-07)
 ├── excel_writer.py:749-774: _repair_random_sheet_refs (never invoked; EX-07)
 ├── web/app.js:210-235: Duplicate utility functions (formatTimeString, parseTimeString)
 ├── web/app.js:1480-1495: _rank_eq shadowed definition
 ├── web/app.js:4110-4125: #rankingTag click listener for non-existent DOM ID (FE-03)
 ├── web/app.js:3890-3910: #liveExactLegs handler for missing DOM checkbox (FE-19)
 ├── web/app.js:4520-4545: renderPlanningStructuresCard uncalled function (FE-34)
 ├── web/styles.css:7928-8059: 131 lines of exact duplicate CSS rules (FE-16)
 ├── cp_parser/parse_cp_cli.py:15: Hardcoded Android NDK path (PB-14)
 └── workbook_import/: 800+ lines of staging/preview logic disabled in FO workflow (BCK-09)
```

---

# 18. Technical Debt

1. **Monolithic `web_app.py`:** At 2,570 lines, this single file combines routing, static serving, concurrency locks, session management, and Excel downloads. Decomposing into `rfq_platform/api/` blueprints will prevent regression risks during feature additions.
2. **Dual Excel Maintenance:** Maintaining two entirely separate Excel writers (`excel_writer.py` using raw zip/ETree vs `flexible_excel.py` using `openpyxl`) requires double the regression testing and documentation.
3. **Dual Analytics Computation:** Having `analytics_engine.py` (legacy) and `dashboard_metrics.py` (flexible/history) calculate similar metrics with subtle differences in strike validation creates potential confusion for audit trails.

---

# 19. Recommended Improvements & Remediation Roadmap

The remediation strategy is structured into **four distinct, non-disruptive phases**:

```
[Phase 1: Tooling & Test Hardening] (Completed)
 ├── [DONE] BCK-03: Create root pytest.ini for clean test discovery
 ├── [DONE] BCK-15: Implement automated WAL truncation in database maintenance
 └── [DONE] BCK-14: Parameterize fiscal dates in test fixture generators

[Phase 2: Data Security & Excel Integrity] (Immediate Priority)
 ├── [HIGH] EX-02: Truncate/clear rows below last_row in flexible_excel.py (Prototype Data Leak)
 ├── [HIGH] PB-01: Add strike-matching validation to analytics_engine.py (BBG Delta Parity)
 ├── [HIGH] DD-07: Un-track real RFQ database backups and large UAT snapshots from git
 ├── [HIGH] DD-08: Revoke/rotate exposed Power Automate webhook URL at Microsoft source
 └── [HIGH] GAP-01: Add automated Live Summary formula preservation regression test for Schema 2

[Phase 3: Frontend Resilience & Concurrency] (High Priority)
 ├── [HIGH] FE-01: Fix handleResetSession to check HTTP status before clearing local state
 ├── [HIGH] FE-04: Surface session load failures prominently in UI with retry button
 ├── [HIGH] FE-22: Replace raw window.fetch with rfqFetch in benchmark saving to restore revision tokens
 └── [HIGH] FE-09: Connect flexible mode approve/save event dispatchers to refresh comparison tables

[Phase 4: Architecture & UX Consolidation] (Medium Priority)
 ├── [MED] BE-11: Release global lock during Excel exports to prevent UI freezing
 ├── [MED] FE-16: Remove 131 lines of duplicate CSS rules in web/styles.css
 ├── [MED] DD-04: Skip pip install on startup if dependencies are already satisfied
 └── [MED] BCK-05: Modularize web_app.py routes into clean blueprint handlers
```

---

# 20. Withdrawn Findings & Audit Log

### Finding BE-01 (Withdrawn — Refuted during Verification)
- **Initial Claim:** It was hypothesized that `/api/export-monthly-excel` loaded insight scores from a frozen legacy database table (`rfq_session_insights`), potentially ignoring recent ratings updates.
- **Empirical Verification:** Direct code tracing of `database.py` and MRO class hierarchy revealed that `LegacySQLiteSessionRepository` explicitly inherits from `RevisionRepositoryMixin`. A live insert and read test confirmed that `load_insight_scores` queries the active revision store first.
- **Resolution:** Finding withdrawn as a **false positive**; documented here for complete audit transparency.

---
*End of System Audit Report — Counterparty RFQ Performance Automation Platform*
