# Comprehensive Regression Testing Checklist
**Counterparty RFQ Performance Automation Platform**  
**Group Corporate Treasury & Tax (GCEM) — Crude Oil Brent Hedging Desk**  
**Checklist Version:** 2.0 (Post-Audit Baseline)  
**Mandate:** Execute and verify every item below before and after any code modification or deployment.

---

## 1. Startup & Environment Verification

- [ ] **1.1 Python Runtime:** Verify Python version is 3.10+ (specifically tested on 3.14.7).
- [ ] **1.2 Dependencies:** Verify all packages in `requirements.txt` install cleanly via `pip install -r requirements.txt`.
- [ ] **1.3 Automated Test Suite:** Run `python -m pytest tests/` and confirm all 884 tests pass with 0 failures and 0 errors.
- [ ] **1.4 Direct Pytest Discovery:** Verify `pytest` runs without module import mismatch errors once `pytest.ini` is in place.
- [ ] **1.5 Desktop Launcher Execution:**
  - Launch `start.bat` on Windows.
  - Verify environment checks pass (Python detected, dependencies verified).
  - Verify OneDrive detection executes without crashing.
  - Verify Menu options display: `[1] Operator Mode`, `[2] Read-Only Viewer Mode`, `[3] Local Offline Mode`.
- [ ] **1.6 Read-Only Viewer Mode:**
  - Launch `start.bat` with Option 2 or set `RFQ_VIEWER_MODE=1`.
  - Confirm UI displays amber "Read-Only Viewer" badge in header.
  - Verify that attempting a POST mutation (e.g. `/api/sessions/new` or `/api/approve`) returns HTTP 403 `read_only_viewer`.

---

## 2. Session Management & RFQ Setup

- [ ] **2.1 Schema 1 Session Creation (Standard Mode):**
  - Create a new session with valid date `YYYY-MM-DD` and commodity `Brent (CO1)`.
  - Verify standard 4 tenors and 2 delta bands are assigned (total 8 structures).
  - Verify session sequence auto-increments if multiple sessions are created on the same date.
- [ ] **2.2 Schema 2 Session Creation (Flexible RFQ Mode):**
  - Create a flexible session with custom delivery periods (e.g. `1H'27`, `2H'27`, `Q1'27`).
  - Configure arbitrary strike pairs (e.g. `87.00/77.00`, `72.00/62.00`).
  - Confirm buy put strike must strictly exceed sell put strike ($K_{\text{buy}} > K_{\text{sell}}$).
  - Verify that invalid dates or empty structures return HTTP 400 with a descriptive error.
- [ ] **2.3 Session Switching & Persistence:**
  - Switch between active sessions via the session dropdown.
  - Reload browser and verify current session and approved counterparties persist accurately from SQLite.
- [ ] **2.4 Soft Deletion & Rollback:**
  - Delete a test session and verify it is hidden from the active list but preserved with `deleted_at` in SQLite.
  - Verify audit log records the session deletion event.

---

## 3. Counterparty Quote Parsing & Disambiguation

- [ ] **3.1 Multi-Dealer Parser Recognition:**
  - Paste sample raw text quotes for all 15 panel counterparties:
    `ANZ`, `BNP`, `CITI`, `CIMB/I`, `JPM`, `MACQ`, `MLIL`, `MSCG`, `SCBB/S`, `TOTSA`, `NATIXIS`, `ENGIE`, `SUMI`, `MERC`, `ICBC`.
  - Confirm `CPParserFactory` correctly identifies the counterparty name.
- [ ] **3.2 Leg Arithmetic Extraction:**
  - Verify buy put premium, sell put premium, and net premium are extracted.
  - Confirm net premium equals Buy Put minus Sell Put ($P_{\text{net}} = P_{\text{buy}} - P_{\text{sell}}$) to 4 decimal places.
  - Verify underlying Brent swap reference level is extracted to 2 decimal places.
- [ ] **3.3 Response Time & Midnight Handling:**
  - Ingest quotes received across the hour boundary and quotes arriving after midnight.
  - Verify elapsed responsiveness minutes are computed accurately relative to RFQ send time ($T_0$).
- [ ] **3.4 In-Place Editing & Disambiguation:**
  - Edit a parsed cell directly in the verification table.
  - Confirm amber highlight confirms manual modification.
  - Confirm clicking "Approve" locks the quotes into the session with an immutable SHA-256 revision hash.

---

## 4. Bloomberg Benchmark Ingestion & Diagnostics

- [ ] **4.1 Manual Benchmark Entry:**
  - Enter ATM implied volatility, strike volatilities, and swap reference.
  - Verify calculated net premium matches Black-76 APO put spread pricing.
  - Save benchmark and verify benchmark values persist to SQLite.
- [ ] **4.2 Screen Automation & OVML Bot:**
  - Trigger Bloomberg screen automation job.
  - Confirm job creation returns a tracking ID.
  - Verify diagnostics validate all required fields (ATM vol, skew, swap ref) before marking status `ready`.
- [ ] **4.3 Benchmark Delta Computation:**
  - In the Live Comparison table, verify:
    $$\Delta_{\text{BBG}} = \text{CP Net Premium} - \text{BBG Net Premium}$$
  - Confirm positive delta (green/amber) indicates quote is above benchmark; negative delta (cyan) indicates aggressive discount.

---

## 5. Live Comparison & Pricing Analytics

- [ ] **5.1 Best Quote Determination:**
  - For each structure leg, verify the lowest net premium is identified as the panel-best quote.
  - Verify:
    $$\Delta_{\text{Best}} = \text{CP Net Premium} - \min(\text{Panel Net Premiums})$$
- [ ] **5.2 Shared Best Quotes & Price Tie Tolerance:**
  - Test quotes where two dealers differ by less than `PRICE_TIE_TOLERANCE` ($0.0001).
  - Verify both dealers are awarded a winning quote (`best_quote_count += 1`).
  - Verify both dealers receive shared rank 1.
- [ ] **5.3 Synthetic / Derived Quote Rules:**
  - Verify synthetic quotes generated from individual leg quotes are clearly tagged as `[SYNTHETIC]`.
  - Confirm `EXCLUDE_SYNTHETIC_FROM_OFFICIAL_RANKING` configuration properly includes or excludes synthetic quotes from official scores.
- [ ] **5.4 Counterparty Grouping (ISDA vs Non-ISDA):**
  - Verify counterparties are correctly grouped into Banks (ISDA Master Agreement) vs Merchants.
  - Confirm overall, ISDA, and Non-ISDA sub-rankings remain mutually consistent.

---

## 6. 5-Pillar Ordinal Leaderboard Ranking

- [ ] **6.1 Standard 5-Pillar Score Calculation:**
  - Verify leaderboard score follows official formula:
    $$\text{Score} = 0.20 R_{\text{BBG}} + 0.20 R_{\text{Best}} + 0.20 R_{\text{Wins}} + 0.30 R_{\text{Speed}} + 0.10 R_{\text{Insight}}$$
  - Confirm lower score represents superior rank (#1 is best).
- [ ] **6.2 Dynamic Weight Normalization:**
  - Clear Front Office Insight score for an active counterparty.
  - Verify ranking status changes to `provisional_incomplete_fo_insight`.
  - Confirm measurable pillar weights automatically normalize to sum to 100% (22.2% BBG, 22.2% Best, 22.2% Wins, 33.3% Speed).
- [ ] **6.3 Ordinal Rank Sorting:**
  - Verify leaderboard sorts counterparties ascending by weighted score.
  - Confirm tie-breaker rules resolve identical weighted scores deterministically.

---

## 7. Dynamic Scope Filtering & Cross-Session Cumulative Analytics

- [ ] **7.1 Dynamic Scope Projection:**
  - In the UI, deselect one or more counterparties from the analysis scope.
  - Verify the leaderboard immediately re-ranks remaining counterparties without altering underlying database records.
  - Verify the best quote re-evaluates strictly against the included counterparty panel.
- [ ] **7.2 Monthly Cumulative Scorecard:**
  - Navigate to Executive Analytics tab.
  - Select a multi-day date range within a calendar month.
  - Verify aggregate metrics:
    - Average Delta vs BBG
    - Average Delta vs Best
    - Average Responsiveness Latency
    - Cumulative Win Count and Win Rate %
    - Overall Participation Coverage %
- [ ] **7.3 Quantile & Distribution Charts:**
  - Verify box-and-whisker distribution charts display correct median, 25th percentile (Q1), and 75th percentile (Q3).
  - Verify pairwise head-to-head win-loss matrix displays symmetrical tallies.

---

## 8. Master Excel Export & Template Preservation

- [ ] **8.1 Schema 1 Daily Export (`excel_writer.py`):**
  - Export standard session to Excel.
  - Open generated `.xlsx` in Microsoft Excel.
  - Confirm no repair warnings or XML corruption alerts appear.
  - Verify formulas in Columns S (`vs BBG`), T (`vs Best`), and W (`Responsiveness`) evaluate dynamically.
- [ ] **8.2 Preservation of `Live Summary` Worksheet:**
  - Verify `Live Summary` / `Live_Summary` worksheet is intact.
  - Confirm protected sheets (`Summary`, `FO_Checklist`, `Cover`) were not stripped, renamed, or corrupted.
  - Confirm cached formula errors (`#REF!`) in historical populated sheets were cleanly resolved.
- [ ] **8.3 Schema 2 Multi-Structure Export (`flexible_excel.py`):**
  - Export flexible multi-structure session to Excel.
  - Confirm daily sheet title matches date convention (e.g. `'23 Sep 26'`).
  - Verify structure blocks are organized in standard 15-row counterparty groupings.
  - Verify scorecard summary formulas (`AVERAGEIF`, `COUNTIFS`, `RANK`) calculate accurately.

---

## 9. OneDrive Snapshot Synchronization & Concurrency

- [ ] **9.1 Snapshot Publication:**
  - With Operator mode running, wait 30 seconds.
  - Confirm an immutable `.sqlite` snapshot and updated `manifest.json` are written to the configured OneDrive shared folder.
  - Verify SHA-256 checksum in `manifest.json` matches snapshot file hash.
- [ ] **9.2 Viewer Replica Restoration:**
  - Launch a second instance in Read-Only Viewer mode.
  - Confirm viewer successfully restores the latest snapshot from OneDrive into its local cache.
  - Verify analytics match the operator session exactly.
- [ ] **9.3 Concurrency & Lock Handling:**
  - Perform burst quote parsing while background snapshot sync is running.
  - Confirm SQLite WAL mode prevents read/write lockouts and no unhandled `sqlite3.OperationalError` exceptions occur.

---

## 10. Edge Cases & Defensive Safeguards

- [ ] **10.1 Single Counterparty Quoting:**
  - Approve a session with only 1 counterparty.
  - Verify $\Delta_{\text{Best}} = 0.0000$, win count equals total structures, and rankings do not crash with division-by-zero.
- [ ] **10.2 All Zero Premiums:**
  - Ingest zero-cost or test structure ($0.0000$ net premium).
  - Verify arithmetic handles zero correctly without crashing.
- [ ] **10.3 Incomplete Counterparty Coverage:**
  - Ingest quotes where a dealer quotes on only 2 of 8 structures.
  - Verify coverage percentage evaluates to 25.0%.
  - Verify unquoted structures are excluded from average delta calculations.
- [ ] **10.4 Special Characters & Emoji in Chat:**
  - Paste chat text containing unicode characters, currency symbols, and emojis.
  - Verify parser strips non-printable characters cleanly without throwing encoding errors.
- [ ] **10.5 High-Latency Response (>120 minutes):**
  - Enter response time 3 hours after RFQ send time.
  - Verify latency evaluates to 180 min and responsiveness rank drops accordingly without numerical overflow.
