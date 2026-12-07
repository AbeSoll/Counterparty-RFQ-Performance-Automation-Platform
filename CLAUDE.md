# CLAUDE.md — Counterparty RFQ Performance Automation Platform
**Group Corporate Treasury & Tax (GCEM) — Crude Oil Brent Hedging Desk**  
**Platform Version:** 2026.09.27.2  
**Handover Date:** 27 September 2026  
**Read this file before touching any code.**

---

## 1. What This System Does (Domain Context)

This is an **enterprise financial analytics platform** for PETRONAS Treasury's crude oil hedging desk. It automates the end-to-end RFQ (Request for Quote) workflow for **Brent Asian Put Option Spread** (APO) hedging:

1. **Send RFQ** → 15 panel counterparty banks receive structured multi-period option requests.
2. **Parse Responses** → Raw Bloomberg/email text is parsed into structured premium data (buy put, sell put, net).
3. **Capture Bloomberg Benchmark** → Real-time OVML screen automation extracts fair-value benchmark premiums.
4. **Analytics & Rankings** → 5-pillar composite ranking (BBG delta, best quote, responsiveness, wins, tier).
5. **Excel Export** → Master workbook `FY2027 PCHP CP P&R Analysis 2.xlsx` is the source of truth for board-level reporting.

**Financial precision is non-negotiable.** All monetary values use Python `Decimal`, 4 decimal places minimum. Do not use `float` for premium calculations.

---

## 2. Architecture Overview

```
web_app.py                    <- HTTP server + route handlers (~2,600 lines). DO NOT delete. Tests patch its module-level state.
├── /api/session              <- Load current RFQ session
├── /api/sessions             <- List all sessions
├── /api/approve              <- Approve a counterparty quote
├── /api/parse                <- Parse raw CP text -> structured quote
├── /api/bbg-benchmark        <- Save Bloomberg benchmark prices
├── /api/export               <- Generate Excel export
└── /web/                     <- Static frontend assets

analytics_engine.py           <- 5-pillar analytics & monthly summary (Schema 1 + 2)
dashboard_metrics.py          <- Live Comparison dashboard row-level metrics
database.py                   <- SQLite WAL (Schema v9) — session, quote, approval storage
revision_store.py             <- Immutable audit log + revision token chain
session_manager.py            <- Session CRUD, state transitions
onedrive_state.py             <- Background OneDrive snapshot sync

department_server.py          <- Authenticated department workspace (waitress, host-side Bloomberg API)
runtime_launcher.py           <- start.bat / start-department.bat entry; localhost:8080 single-user mode
bbg_*.py                      <- Bloomberg tooling: OVML screen bot, blpapi client/extractor, diagnostics
cp_parser/                    <- Deterministic CP response parsers (regex/token rules, no ML model)
workbook_import/              <- Workbook import pipeline (staging, review, commit, rollback)

rfq_platform/
├── api/
│   └── approval_rules.py     <- Stateless approval/review-gate/narrative rules (extracted from web_app.py)
├── domain/
│   ├── rules.py              <- CANONICAL_CPS, CP_ALIASES, 5-pillar weights. INNERMOST layer.
│   ├── counterparties.py     <- CP classification (ISDA vs Non-ISDA), category mapping
│   ├── structures.py         <- PutSpreadStructure, DeliveryPeriod dataclasses
│   └── structure_snapshot.py <- Revision fingerprinting, hash chains
├── application/
│   ├── flexible_excel.py     <- Schema 2 Excel export via openpyxl template cloning
│   ├── flexible_quotes.py    <- Schema 2 quote approval workflow
│   ├── flexible_benchmarks.py<- Schema 2 benchmark capture
│   ├── flexible_comparison.py<- Schema 2 live comparison package rankings
│   ├── structure_composer.py <- UI -> Domain structure builder
│   └── drafts.py             <- ParseDraftStore (TTL-based in-memory cache)
└── infrastructure/
    ├── structure_storage.py  <- SQLite <-> domain object adapters
    ├── safe_xml.py           <- Hardened XML parsing (rejects DOCTYPE/entities) - use instead of ET.fromstring
    ├── manual_*.py           <- SQLite adapters that call pure planners in application/
    └── schema.py             <- DB schema constants

web/
├── app.js                    <- Main frontend controller. All UI state lives here.
├── analytics.js              <- Package leaderboard & chart rendering
├── flexible_quotes.js        <- Schema 2 quote review UI
├── flexible_benchmarks.js    <- Schema 2 benchmark entry panel
├── flexible_comparison.js    <- Schema 2 live comparison matrix
├── bloomberg.js              <- BBG benchmark tab
├── treasury_dashboard.js     <- Executive analytics dashboard
├── styles.css                <- ALL styling. Dark mode. No Tailwind.
└── index.html                <- Single page app entry point
```

---

## 3. Schema 1 vs Schema 2 (Critical Distinction)

The system supports **two RFQ schemas** that share the same database and UI but have separate code paths:

| | Schema 1 (Standard Mode) | Schema 2 (Flexible Mode) |
|---|---|---|
| Tenors | Fixed: Jan27, Feb27, Mar27, Q127 | Custom delivery periods (1H27, Q127, etc.) |
| Bands | Fixed: -5 (USD5/bbl), -10 (USD10/bbl) | Custom strike pairs (e.g. 87.00/77.00) |
| DB Table | `rfq_sessions` | `flexible_rfq_sessions` |
| Analytics | `analytics_engine.py` | `analytics_engine.py` (shared) + `flexible_comparison.py` |
| Excel Export | `excel_writer.py` (XML surgery on zip) | `flexible_excel.py` (openpyxl template clone) |
| URL Param | `?mode=standard` or default | `?mode=flexible` |

**Do not mix Schema 1 and Schema 2 code paths.** They share `analytics_engine.py` and `dashboard_metrics.py` but have separate route handlers in `web_app.py`.

---

## 4. The 15 Panel Counterparties

```python
CANONICAL_CPS = (
    "ANZ", "BNP", "CITI", "CIMB/I", "JPM", "MACQ", "MLIL", "MSCG",
    "SCBB/S", "TOTSA", "NATIXIS", "ENGIE", "SUMI", "MERC", "ICBC",
)
```

- Always resolve aliases via `CP_ALIASES` in `rfq_platform/domain/rules.py` before storing.
- `CIMB/I` has a slash — handle carefully in URLs and filenames.
- `SCBB/S` = Standard Chartered Bank Bahrain / Singapore.
- ISDA: ANZ, BNP, CITI, CIMB/I, JPM, MACQ, MLIL, MSCG, SCBB/S, TOTSA
- Non-ISDA: NATIXIS, ENGIE, SUMI, MERC, ICBC

---

## 5. The 5-Pillar Ranking System

Every approved counterparty quote is ranked on 5 pillars (see `rfq_platform/domain/rules.py`):

| Pillar | Weight | Metric |
|---|---|---|
| BBG Delta | 30% | premium - bloomberg_benchmark (lower is better) |
| Best Quote | 25% | Cheapest net premium across all tenors |
| Responsiveness | 20% | Minutes to respond from RFQ send time |
| Win Rate | 15% | Historical frequency of being best quote |
| Tier Classification | 10% | ISDA > Non-ISDA |

**BBG Delta eligibility requires:**
- Both quote and benchmark have verified `atm_strike` and `lower_strike` (not None, not zero).
- Strike difference within `STRIKE_MATCH_TOLERANCE = Decimal("0.0001")`.
- Structure width (atm - lower) matches the requested band within tolerance.
- Quote `strike_source` is NOT in `{inferred, assumed, rfq_context, benchmark}`.
- Quote `is_synthetic` is not True.

This logic lives in `_benchmark_mismatch_reason()` in `analytics_engine.py` and is shared with `dashboard_metrics.py`. Do NOT duplicate this function.

---

## 6. Master Excel Workbook Contract

THIS IS THE MOST IMPORTANT CONSTRAINT IN THE SYSTEM.

The file `FY2027 PCHP CP P&R Analysis 2.xlsx` is the master template. It contains:
- `Live Summary` sheet: 2,800+ pre-built formulas that recalculate automatically when data is written.
- `CP Drilldown` sheets: Per-counterparty historical performance.

Rules:
1. NEVER modify formula cells in `Live Summary` — the export writes only data cells.
2. The export uses template cloning (copy prototype sheet -> populate -> delete prototype).
3. Schema 2 export block size = `max(15, len(active_cps))` rows per structure.
   The MIN formula range must use this block size: `N${r_start}:N${r_start+block_rows-1}`.
4. After cloning, clear all data cells (rows 17+, and rows 3-10 cols D+) BEFORE writing new data. Skip `MergedCell` instances.
5. Verify formula integrity with `tests/test_flexible_rfq_excel.py::test_flexible_live_summary_formula_integrity`.

---

## 7. Revision Token System (Concurrency Safety)

Every mutating API call uses revision tokens to prevent concurrent overwrites:
- Frontend holds `revisionTokens` (object keyed by `rfq_id`).
- Every POST request includes `revision_token` in the JSON body.
- Backend validates token before writing; returns HTTP 409 on conflict.
- `rfqFetch()` in `web/app.js` auto-injects tokens.
- EXCEPTION: `/api/bbg-benchmark` must NOT auto-update `revisionTokens` because it may run concurrently with quote approval workflows. Tokens for benchmark saves are managed separately.

---

## 8. Running and Testing

```bash
# Start the server
python web_app.py
# Opens http://localhost:8080

# Run ALL tests (must pass 100%)
python -m pytest
# Expected: 0 failures (1717 passed, 62 skipped on a clean checkout as of 2026-12-07; skips need private data)

# Run targeted tests
python -m pytest tests/test_analytics_engine.py tests/test_flexible_rfq_excel.py -v

# Install dependencies
pip install -r requirements.txt
```

Zero test failures is a hard requirement. Never commit code that breaks existing tests.

---

## 9. Key Files and What NOT to Change

| File | Constraint |
|---|---|
| `rfq_platform/domain/rules.py` | Innermost layer — no imports from outside domain |
| `web/styles.css` | Dark mode design system. All components use CSS custom properties. |
| `excel_writer.py` | Schema 1 Excel exporter using XML surgery. Don't refactor without full regression. |
| `database.py` | Schema v9 with WAL mode. Any schema change needs migration + version bump. |
| `revision_store.py` | Immutable audit log. Do not add DELETE or UPDATE operations. |
| `FY2027 PCHP CP P&R Analysis 2.xlsx` | Master template. Never overwrite with test exports. |
| `.gitignore` | `exports/*.xlsx` is ignored — test exports must not be committed. |

---

## 10. Completed Work (Phase 1-5 All Done)

All Phase 1-5 items in `.agents/docs/SYSTEM_BACKLOG.md` are Completed.
Dependency direction: `domain` <- `application` <- `infrastructure` (adapters may import inward, never the reverse; enforced for domain/application by `tests/test_architecture.py`).

Recently completed (Phase 5 — High Severity Audit):
- EX-02: Excel prototype leak fixed — clear data body before write, dynamic MIN formula range.
- PB-01: BBG delta eligibility unified across `analytics_engine.py` + `dashboard_metrics.py` via `_benchmark_mismatch_reason()`.
- FE-01: Session reset now validates HTTP status before clearing UI state.
- FE-04: Session list load failures now show operator toast notification.
- FE-22: Benchmark save no longer prematurely updates revision tokens.
- FE-09: `rfq:session-updated` event dispatched after quote approval/benchmark save to refresh matrix.

---

## 11. Remaining Work

| ID | Priority | Description |
|---|---|---|
| BCK-05 | MEDIUM | Decompose `web_app.py` into route modules under `rfq_platform/api/`. Started: stateless approval rules extracted. Remaining handlers share module-level state (`current_session`, `approved_cps`, `session_manager`) that 40+ tests patch; move state into an object first. |
| FE-SPLIT | MEDIUM | Split `web/app.js` (~6,800 lines, 15 sections) into ordered classic scripts; 27 test files read it as one file and must be migrated first. |

Potential future work (discuss with operator first):
- Delete Flexible Quote API (currently disabled — backend not implemented).
- Medium-priority audit findings from `.agents/docs/SYSTEM_AUDIT_REPORT.md` Sections 6-20.

---

## 12. Development Conventions

1. Python: `from __future__ import annotations`. Use `Decimal` for all financial arithmetic. No `float` in analytics paths.
2. Frontend: Vanilla JS only. No frameworks, no npm, no build step. CDN imports via `/web/vendor/`.
3. CSS: All styles in `web/styles.css`. Use CSS custom properties. No inline styles (helper classes `is-N` in styles.css replace former index.html attributes; some JS-toggled `display` styles remain inline by design).
4. Tests: All tests in `tests/`. Use `unittest.TestCase` or pytest functions.
5. Commit messages: `fix(scope): description` / `feat(scope): description`
6. Architecture boundary: Domain layer NEVER imports from application, infrastructure, or web.
7. Anti-slop rule: -5 and -10 package costs must NEVER be numerically equal. This is a domain invariant.
8. Period labels: group and compare delivery windows by `delivery_months`, never by label text. Show one spelling via `display_period_label` / `canonical_period_label` (`rfq_platform/domain/structures.py`): Mar'27, Q1'27, 1H'27, Cal'27, Mar-May'27. Custom names are kept as typed.

---

## 13. Quick Reference — Key Invariants

```python
# BBG delta ONLY counted if:
_benchmark_mismatch_reason(quote, benchmark, band) is None  # in analytics_engine.py

# All analytics use Decimal:
from decimal import Decimal
STRIKE_MATCH_TOLERANCE = Decimal("0.0001")

# CP panel (always resolve aliases first):
from rfq_platform.domain.rules import CANONICAL_CPS, CP_ALIASES

# Test suite must always pass:
# pytest -> 0 failed, 0 errors (private-data tests skip on a clean checkout)

# Excel block size (Schema 2):
block_rows = max(15, len(active_cps))
MIN_formula = f"MIN(N${r_start}:N${r_start+block_rows-1})"
```

---

Two doc sets exist, both current: `.agents/docs/` = full system audit (Phases 1-5); repo-root `SYSTEM_*.md` / `REGRESSION_CHECKLIST.md` = scoped calculation remediation (Oct 2026). Do not delete either.
For full audit history, see `.agents/docs/SYSTEM_AUDIT_REPORT.md`.
For backlog status, see `.agents/docs/SYSTEM_BACKLOG.md`.
For architecture diagrams, see `.agents/docs/SYSTEM_ARCHITECTURE.md`.
For regression checklist, see `.agents/docs/REGRESSION_CHECKLIST.md`.
