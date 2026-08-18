# Counterparty RFQ Performance Automation Platform — Expert Study

> **Dual Perspective: Senior Commodity Hedging Specialist + Senior Fullstack Developer**
> **Date reviewed:** 14 August 2026 | **Author:** Ahmad Solehin Asmadi (PROTEGE-GEES, Petronas)

---

## 1. Domain Context — What This Is Actually Doing

### 1.1 The Instrument

This workflow prices and benchmarks **APO Put Spreads on Crude Oil (Brent, CO1)** — an Asian (Average Price Option) structure very common in oil & gas hedging.

| Component | Value |
|---|---|
| Underlying | Crude Oil Brent (CO1 Future) |
| Option Type | APO (Asian Price Option) — average fixings over the month |
| Strategy | Put Spread (Buy ATM put, Sell lower put) |
| Purpose | Downside price protection with cost reduction via sold put |
| Averaging | End of month backward fixings |
| Delivery | 14 business days |
| Notional | ~500 kb/month (500,000 barrels) |

### 1.2 The Protection Bands

Two protection bands are requested simultaneously for 4 tenors:

| Band | Structure | Example (Jan 27, ATM ≈ 74.25) |
|---|---|---|
| ATM − USD5/bbl | Buy ATM put, Sell ATM−5 put | Buy 74.25P, Sell 69.25P |
| ATM − USD10/bbl | Buy ATM put, Sell ATM−10 put | Buy 74.25P, Sell 64.25P |

For **4 tenors** (Jan27, Feb27, Mar27, Q1'27) × **2 bands** = **8 structures** total (Indicative only).

### 1.3 Why Quarterly (Q1) is Also Requested

Q1'27 = average of Jan27 + Feb27 + Mar27. Used for quarterly hedging decisions and as a cross-check on individual monthly quotes. Some counterparties price quarterly structures more efficiently.

### 1.4 ISDA vs Non-ISDA Significance

| Category | CPs | Significance |
|---|---|---|
| ISDA | ANZ, BNP, CITI, CIMB/I, JPM, MACQ, MLIL, MSCG, SCBB/S, NATIXIS | Standard ISDA-documented trades, more liquid |
| Non-ISDA | TOTSA, ENGIE, SUMI, MERC, ICBC | Physical traders / commodity houses, may have different credit terms |

Ranking is tracked separately for ISDA vs Non-ISDA to compare like-for-like since credit considerations differ.

### 1.5 RFQ.T vs RFQ.A

| Field | Meaning | Why it Matters |
|---|---|---|
| **RFQ.T** | Time user sent the blast RFQ message | Start of the clock |
| **RFQ.A** | Time counterparty responded with their indic | Response latency |
| **Response Time** | RFQ.A − RFQ.T | Measures CP responsiveness |

Responsiveness is a real scoring factor because in volatile markets, a slow quote is effectively a worse quote — the market may have moved against you.

---

## 2. Current Manual Process — Full Flow Analysis

```
Bloomberg OVML (APO Put Spread)
    │
    ├─ User manually configures 8 structures one-by-one
    │     (Jan-5, Jan-10, Feb-5, Feb-10, Mar-5, Mar-10, Q1-5, Q1-10)
    │
    ├─ Takes screenshot each time
    │
    ├─ Manually reads: Strike, Premium, Swap Ref, Timestamp
    │
    └─ Pastes into Excel → BBG section

Bloomberg RFQ Blast (Teams/Bloomberg Chat)
    │
    ├─ User drafts and sends bulk message to 15 CPs simultaneously
    │
    ├─ Records RFQ.T (send timestamp)
    │
    ├─ Receives replies — EACH CP in a DIFFERENT FORMAT
    │     (see Section 4 for CP format mapping)
    │
    ├─ Manually reads Premium + ATM Swap from each response
    │
    ├─ Records RFQ.A (reply timestamp)
    │
    └─ Pastes into Excel → CP section

Excel Workbook (FY2027 PCHP CP P&R Analysis.xlsx)
    │
    ├─ Pre-built formulas auto-calculate:
    │     - Premium vs BBG (diff)
    │     - Premium vs Best CP (diff)
    │     - Response time (RFQ.A - RFQ.T)
    │
    └─ Generates ranking and narrative output
```

### 2.1 Pain Points Identified

| # | Pain Point | Severity | Frequency |
|---|---|---|---|
| 1 | 8× manual Bloomberg OVML screenshotting | 🔴 High | Every session |
| 2 | Manual copy/paste from OVML to Excel | 🔴 High | Every session |
| 3 | Each CP has unique response format | 🔴 High | Every session |
| 4 | 15 chat windows to monitor simultaneously | 🟡 Medium | Every session |
| 5 | Transcription errors (copying wrong values) | 🔴 High | Occasional |
| 6 | Timestamp recording manually (RFQ.T, RFQ.A) | 🟡 Medium | Every session |
| 7 | Narrative report written manually | 🟡 Medium | Every session |

---

## 3. Bloomberg Architecture — Confirmed Constraints (from BBG Support)

### 3.1 What IS Possible

| Capability | Status | Method |
|---|---|---|
| Python `blpapi` Desktop API | ✅ Confirmed | Same-machine, logged-in Terminal |
| Retrieve OVML saved deal values | ✅ Confirmed | Via BOP deal ID |
| Pull premium from saved deal | ✅ Confirmed | `=BDP("BOPXXXXXX Comdty", "FXOPT_PREMIUM")` |
| Pull forward/swap ref | ✅ Confirmed | `=BDP("BOPXXXXXX Comdty", "FXOPT_FORWARD")` |
| Pull strike prices | ✅ Confirmed | `=BDP("BOPXXXXXX Comdty", "FXOPT_STRIKE")` |
| Historical backdating | ✅ Confirmed | `FXOPT_TRADE_DATE` override |

### 3.2 What Is NOT Possible Without Premium Tooling

| Limitation | Impact | Workaround |
|---|---|---|
| No auto BOP ID generation from code | 🔴 Must manually save in OVML | Save deal → note BOP → paste into tool |
| No bulk OVML deal creation | 🟡 No MARS FO | Manual save per structure |
| No auto "last BOP created" retrieval | 🔴 Key blocker | User copies BOP after save |
| RPA/automation of OVML screen | ⚠️ License risk | Confirm with KAI LUN KOH at BBG |

### 3.3 Current automation-script.py Approach

The existing script uses **RPA (Robotic Process Automation)** via `pyautogui`:

```python
# Example: click, type, copy from screen coordinates
pyautogui.moveTo(self.coords['Upper_strike'], duration=0.5)
pyautogui.click()
pyautogui.write(str(strike))
...
pyperclip.paste()  # reads clipboard
```

**This is coordinate-based automation** — fragile and potentially in violation of Bloomberg licensing terms per BBG's reply. This works today but needs to evolve toward BOP-based API retrieval once the user manually saves deals.

---

## 4. Counterparty Response Format Mapping

This is the most critical insight from studying the screenshots. Every CP responds differently:

| CP | Format Style | Key Characteristics |
|---|---|---|
| **CITI** | Clean table | ATM Strike \| Lower Put \| Premium — per band, per month |
| **BNP** | Tabular grid | Cols: ATM/Swap ref, ATM-5 Offer, ATM-10 Offer |
| **SCB** | Two tables | Band 1 (buy ATM, sell ATM-5) table + Band 2 (ATM-10) table with date ranges |
| **MSCG (MS)** | Free text | "jan27 74/64 4.5 offer, feb27..." comma-separated inline text |
| **Sumitomo** | Structured table | Tenor \| Swap \| ATM-5 PS \| ATM-10 PS columns |
| **ENGIE** | Long-form list | "Jan27 buy 74.25 put, sell 69.25 put: 2.75" — one line per leg |
| **ICBC** | Text block | "74.35/69.35 put spread = 2.60 offer" per tenor per band |

### 4.1 Parsing Complexity

```
MSCG raw:
"jan27 74/64 4.5 offer, feb27 74/64 4.56 offer, mar27 73/63 4.39 offer, q127 74/64 4.56 offer"
"jan27 74/69 2.61 offer, feb27 74/69 2.62 offer, mar27 73/68 2.52 offer, q127 74/69 2.62 offer"
"refs jan27 74.27, feb27 73.81, mar27 73.4, q127 73.83"

→ Need regex to extract: tenor, upper strike, lower strike, premium, swap ref

CITI raw (tabular):
Jan | 74.29 | 69.29 | 2.67
Jan | 74.29 | 64.29 | 4.54
→ Two rows per tenor (one per band), need to know row 1 = -5 band, row 2 = -10 band

ENGIE raw:
"Jan27 buy 74.25 put, sell 69.25 put: 2.75"
→ Need to parse "buy X put, sell Y put: Z" pattern
```

---

## 5. Existing Code Review

### 5.1 `automation-script.py` — Strengths

- ✅ Well-structured OOP design (`BloombergBot`, `ConfigManager`)
- ✅ ESC kill switch for safety
- ✅ Config-driven coordinates (supports multi-monitor)
- ✅ Strike pairs configurable (not hardcoded)
- ✅ Monthly/Quarterly/Yearly aggregation logic
- ✅ Teams webhook integration (Adaptive Cards)
- ✅ Excel workbook creation/population

### 5.2 `automation-script.py` — Gaps / Issues

| Issue | Severity | Detail |
|---|---|---|
| No counterparty parsing | 🔴 Critical | Phase 2 (CP automation) not yet implemented |
| Coordinate-based (brittle) | 🟡 Medium | Will break if screen/layout changes |
| No Bloomberg API (blpapi) | 🟡 Medium | Still RPA-based, not using BOP IDs |
| No timestamp capture | 🟡 Medium | RFQ.T and RFQ.A not automated |
| No ranking/comparison logic | 🟡 Medium | Relies on Excel formulas, not in-code |
| Single config file | 🟢 Low | `config_Dzul.json` — should support multiple users |
| No web UI | 🟢 Low | No interface for CP response entry / review |

### 5.3 `action-script.py` — Actually a JSON Config

The file `action-script.py` is actually a **JSON config file** (not a Python script) that defines:
- Strike pairs (e.g., `[75.00, 63.00]`)
- Screen coordinates for pyautogui clicks
- Webhook URL for Power Automate/Teams
- Monitor selection

---

## 6. FY2027 PCHP CP P&R Analysis — Excel Workbook Understanding

From the screenshots, the Excel workbook has:

### 6.1 BBG Section
| Column | Description |
|---|---|
| Strike | e.g., `74.715/69.715` (ATM/Lower) |
| Prem | BBG indicative premium (USD/bbl) |
| Swap | BBG swap reference price |
| Time | Timestamp of BBG data capture |

### 6.2 CP Section (per tenor, per band)
| Column | Description |
|---|---|
| CP | Counterparty name |
| Prem.In | Premium (USD/bbl) — indic offered |
| Prem.F | Premium final (if executed) |
| Swap | ATM swap reference from CP |
| Type | Indic / Firm |
| RFQ.T | Time user sent RFQ blast |
| RFQ.A | Time CP responded |

### 6.3 Competitiveness Metrics (Auto-calculated by Excel)
- **vs BBG**: `Prem.In - BBG_Prem` → cheaper = better (negative = better than BBG)
- **vs Best**: `Prem.In - min(all CP premiums)` → distance from best quote
- **Response time**: `RFQ.A - RFQ.T` in minutes

---

## 7. Aug 6 & 11 Analysis — Understanding the Narrative

### 7.1 Aug 11th Session
- **TOTSA ranked 1st** — Best price for Jan/Feb/Q1'27 on both bands (6 of 8 best quotes)
- **Sumitomo** was better only on Mar27 (both bands), beat TOTSA by USD0.10-0.11/bbl on Mar
- **TOTSA average**: only USD0.03/bbl above the overall best quote (essentially competitive)
- **TOTSA vs BBG**: USD0.06/bbl BELOW BBG price — but 16-minute gap between timestamps (market moved)
- **Responsiveness**: MSCG fastest (~5 min), JPM slowest (~58 min), avg 20 min

### 7.2 Combined Aug 6 + 11 (16 quotes)
- **SCB ranked 1st** — All 8 best quotes came from Aug 6 session, avg USD0.04/bbl below BBG
- **Non-ISDA**: Sumitomo best, ICBC fastest (~7 min)
- **Engie** consistently underperforms (ranked 15th/last overall)

### 7.3 Key Insight for Automation
The narrative reports follow a **standard template**:
1. Who ranked first, what sessions/tenors they dominated
2. By how much vs BBG and vs best quote
3. Responsiveness ranking with specific minute counts
4. Non-ISDA sub-ranking

→ This narrative is **fully automatable** from structured Excel data.

---

## 8. Proposed Platform Architecture

```
┌─────────────────────────────────────────────────────────────────┐
│                   AUTOMATION PLATFORM                           │
│                                                                 │
│  ┌──────────────┐    ┌──────────────┐    ┌──────────────────┐  │
│  │  Phase 1     │    │  Phase 2     │    │  Phase 3         │  │
│  │  BBG Data    │───▶│  CP Response │───▶│  Report &        │  │
│  │  Extraction  │    │  Parser      │    │  Ranking Engine  │  │
│  └──────────────┘    └──────────────┘    └──────────────────┘  │
│         │                   │                     │            │
│         ▼                   ▼                     ▼            │
│  ┌────────────────────────────────────────────────────────┐    │
│  │              Web Dashboard (React/Next.js)             │    │
│  │   BBG Data │ CP Entry/Review │ Rankings │ Reports       │    │
│  └────────────────────────────────────────────────────────┘    │
│                            │                                   │
│                            ▼                                   │
│  ┌────────────────────────────────────────────────────────┐    │
│  │       Excel Export + Teams Adaptive Card + Email       │    │
│  └────────────────────────────────────────────────────────┘    │
└─────────────────────────────────────────────────────────────────┘
```

### 8.1 Phase 1 — Bloomberg Automation (90% feasible)

**Approach A (Preferred):** BOP-based API
1. User manually prices + saves each structure in OVML
2. User pastes 8 BOP IDs into the tool
3. Python `blpapi` retrieves: Premium, Swap, Strike, Timestamp
4. Auto-populates BBG section of Excel

**Approach B (Current, transitional):** RPA via pyautogui
- Keep current `automation-script.py` as fallback
- Add BOP ID input fallback mode

### 8.2 Phase 2 — Counterparty Response Parser (Highest value)

**Parser design** — must handle 7+ distinct CP formats:

```python
class CPResponseParser:
    def parse(self, cp_name: str, raw_text: str, timestamp: str) -> CPQuote:
        parser = self._get_parser(cp_name)
        return parser.extract(raw_text, timestamp)

    def _get_parser(self, cp_name):
        parsers = {
            'CITI': CITITableParser(),      # Tabular ATM/Lower/Premium
            'BNP': BNPGridParser(),          # ATM/Swap | ATM-5 | ATM-10
            'SCB': SCBDualTableParser(),     # Two table blocks
            'MSCG': MSCGFreeTextParser(),    # Inline comma-separated
            'SUMI': SUMITableParser(),       # Tenor|Swap|ATM-5PS|ATM-10PS
            'ENGIE': ENGIEListParser(),      # "buy X put, sell Y put: Z"
            'ICBC': ICBCTextParser(),        # "X/Y put spread = Z"
            # ... other CPs
        }
        return parsers.get(cp_name, GenericParser())
```

### 8.3 Phase 3 — Report Automation

Auto-generate narrative using structured data:
```python
def generate_narrative(session_date, quotes_df, ranking_df):
    winner = ranking_df.iloc[0]
    return f"""
    {winner['CP']} ranked first, with best price quoted for {winner['best_tenors']} 
    for both protection bands ({winner['best_quote_count']} best prices out of 
    {total_tenors} tenors requested)...
    """
```

---

## 9. Recommended Tech Stack

| Component | Technology | Rationale |
|---|---|---|
| **Backend** | Python (FastAPI) | Existing Python codebase, `blpapi` support |
| **Bloomberg API** | `blpapi` (Desktop API) | Confirmed available, same machine |
| **CP Parser** | Python + regex + NLP | Unstructured text parsing |
| **Excel I/O** | `openpyxl` + `xlwings` | Already in use; `xlwings` for live Excel |
| **Web UI** | Next.js or vanilla HTML/JS | Operator review dashboard |
| **Teams Notif** | Power Automate webhook | Already implemented |
| **Config** | JSON (per-user) | Already in use |
| **Scheduling** | Windows Task Scheduler | Run bot at market open |

---

## 10. Immediate Next Steps (Priority Order)

| Priority | Action | Owner |
|---|---|---|
| 🔴 P1 | Build CP Response Parser for all 15 CPs | Dev |
| 🔴 P1 | Create web UI for CP response paste + review | Dev |
| 🟡 P2 | Build BOP-based BBG data retrieval (`blpapi`) | Dev |
| 🟡 P2 | Add RFQ.T auto-capture (button = timestamp) | Dev |
| 🟡 P2 | Auto-populate Excel from parsed CP data | Dev |
| 🟢 P3 | Auto-generate narrative report | Dev |
| 🟢 P3 | Dashboard with rankings, charts, history | Dev |
| 🟢 P3 | MARS FO licence assessment for bulk OVML | Ahmad + BBG Sales (KAI LUN KOH) |

---

## 11. Open Questions for Ahmad

1. **Bloomberg licence**: Has RPA of OVML been explicitly approved or denied? (Pending reply from KAI LUN KOH)
2. **Excel workbook**: Is `FY2027 PCHP CP P&R Analysis.xlsx` the canonical template? Should the automation write into this exact file or produce a new dated output?
3. **CP onboarding**: Do all 15 CPs respond via Bloomberg Chat, or are some via email/other platforms?
4. **Multi-user**: Is it just Ahmad and Muaz running this, or should the tool support multiple concurrent users?
5. **Historical sessions**: Should the tool maintain a database of all past sessions (6 Aug, 11 Aug, etc.) for trend analysis?
6. **Non-ISDA weighting**: Should the ranking treat ISDA and Non-ISDA as completely separate pools, or show a unified ranking with a sub-table?
