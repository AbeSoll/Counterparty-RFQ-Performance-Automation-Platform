# RFQ Performance Automation Platform — Copilot Instructions

## 1. Domain & Project Overview
- **Enterprise Unit:** PETRONAS Group Treasury & Tax (GCEM)
- **Financial Derivative:** Crude Oil Brent Asian Premium Options (APO) Put Spread
- **Core Workflow:**
  1. Benchmark acquisition via Bloomberg Terminal (Screen RPA / BOP ID / Manual).
  2. RFQ blasting to 15 canonical counterparties across configurable tenors (e.g. Jan27, Feb27, Mar27, Q127) and protection bands (-5, -10 USD/bbl).
  3. Real-time multi-format chat response parsing with automatic latency tracking (`RFQ.A - RFQ.T`).
  4. Best quote identification, live comparison matrix, and Delta vs BBG spread calculation.
  5. Master Excel export replicating `FY2027 PCHP CP P&R Analysis.xlsx` with dated session sheets and monthly rollup summaries (`Aug_26`).

## 2. Canonical Counterparties (15 Banks/Dealers)
`ANZ`, `BNP`, `CIMB` (CIMB/I), `CITI`, `ENGIE`, `ICBC`, `JPM`, `MACQ`, `MERC` (Mercuria), `MLIL` (BofA Merrill Lynch), `MSCG` (Morgan Stanley), `NATIXIS`, `SCB` (SCBB/S), `SUMI` (Sumitomo), `TOTSA` (TotalEnergies).

## 3. Mathematical Invariants & Business Rules
- **Price Separation:** Strikes $\ge 30.0$, Premiums $< 25.0$.
- **Strict Unrounded Swap Ref:** Derive all strikes strictly from unrounded market Swap Ref (e.g. `74.67` $\rightarrow$ ATM `74.67`, Lower-5 `69.67`, Lower-10 `64.67`), ignoring rounded numbers in dealer Put 1/Put 2 columns.
- **Quarterly Auto-Synthesis:** If an active session contains a quarterly strip (e.g. `Q127`) and a CP only quotes the individual months (`Jan27`, `Feb27`, `Mar27`), compute the exact arithmetic average.
- **Stateful Section Memory:** Contextual headers (e.g. `$10 wide PS with same ATM strikes as above`) pass down strike memory to single-price lines.

## 4. Tech Stack & Architecture
- **Backend:** Python (FastAPI / stdlib HTTP server) with `cp_parser` NLP package.
- **Database:** Embedded SQLite (`rfq_platform.db`) for zero-configuration, ACID-compliant persistence.
- **Frontend:** Vanilla HTML/CSS/JS with modern dark glassmorphic design and responsive widgets.
- **Excel Engine:** `openpyxl` / stdlib XML workbook generator with 3D formula linking.
- **Automation/RPA:** `pyautogui`, `pyperclip`, PowerAutomate webhooks, and `raw_BBG_data.xlsx` loader.
