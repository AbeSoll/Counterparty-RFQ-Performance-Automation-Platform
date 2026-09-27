---
name: flexi-ui-ux-parity
description: Rules and execution plan for aligning Flexi mode UI/UX, forms, and HCI interaction patterns with Standard mode.
---

# SKILL: FLEXI MODE UI/UX PARITY & COGNITIVE FRICTION ELIMINATION

## CORE PHILOSOPHY: CAVEMAN RULES
- HIGH SIGNAL, ZERO NOISE.
- USER TRADING DESK SPEED > UNNECESSARY FORMS.
- STANDARD MODE IS THE SINGLE SOURCE OF TRUTH FOR UI PATTERNS.
- PREVENT SCROLL LOCKOUTS AND DEAD SPACE.

---

## 1. MISCONCEPTION CLARIFICATIONS & CORRECTIONS

1. **Bloomberg Benchmark Volume Allocation:**
   - **DO NOT** move or re-add volume columns to Bloomberg Benchmark Automation page. Bloomberg automation already has these fields.
   - **DELETE** `UPPER PUT VOL %` and `LOWER PUT VOL %` completely from the CP Parser saved/verification table. CPs never supply this value in their chat messages. It is dead space.

2. **Column Name & Subtext:**
   - Change column header to **`NET`**.
   - **DELETE** subtext `Supplied net` and `Calculated from legs`. The raw number is sufficient. Preserve original provenance silently in the backend payload.

3. **Correction Friction & HCI Over-Engineering:**
   - **STOP** forcing mandatory multiline "reason" text inputs when an operator manually corrects an extracted value. Traders need speed.
   - **REPLACE** mandatory reason fields with a clean, one-click confirmation mechanism (e.g., standard row click-to-edit with amber highlight like Standard mode, plus a simple "Confirmed" checkbox if audit verification is required).

4. **Dropdown Scroll Lock / Layout Clipping:**
   - When parsed response dropdown or table expands downward, the page container must allow vertical scrolling (`overflow-y: auto`, min-height constraints).
   - The submit/approval action button must never be pushed off-screen or rendered unreachable. Keep action buttons sticky or ensure page flow scrolls naturally to the bottom.

---

## 2. STANDARD MODE VS FLEXI PARITY CHECKLIST

| Component | Standard Mode Pattern (Target) | Current Flexi Bug | Action Required |
| :--- | :--- | :--- | :--- |
| **Top Status KPI Cards** | 5 clean metric cards: Counterparty, Direct Coverage, Confidence, Review Status, Turnaround Latency. | Banner/pill layout (`Exact-strike quote review`) lacking metric card structure. | Align Flexi verification header to use identical KPI card grid layout. |
| **Approved CP Sidebar** | Clean card items with CP code, quote count, arrival timestamp, and delete button `✕`. | Nested bulky buttons without clear metadata alignment. | Reuse standard layout classes for CP list items. |
| **Verification Table** | Editable cells (click to edit, turn amber), direct update button (`Update / Re-approve`). | Over-complicated reason prompt on edit; misplaced vol columns. | Strip vol columns; adopt click-to-edit without friction. |
| **Live Comparison Legs** | High contrast, bold net premium, compact secondary text. | Repeating `Buy - Sell: X` and `Quoted net: Y`. | Bold Net; muted small legs under it; strip arithmetic phrases. |
| **Missing Leg Status** | Clear, scan-friendly visual hierarchy. | Wall of text: repeating `Leg breakdown not supplied` across cells. | Replace with subtle neutral indicator (`—` or clean badge) + legend at top. |
| **Analytics Filtering** | Top master filter bar handles all counterparties. | Redundant `Choose counterparties (12/12)` checkbox block above matrix. | Remove duplicate checkbox block; wire master filter to matrix. |

---

## 3. STEP-BY-STEP IMPLEMENTATION INSTRUCTIONS

### Step 1: Clean CP Parser Verification & Saved Tables (`web/flexible_quotes.js`)
* Remove `upper_volume_allocation_pct` and `lower_volume_allocation_pct` columns from the CP Parser DOM table builder.
* Rename table header from `NET PREMIUM` / `NET` sub-labeled to clean `NET`.
* Remove all row subtitles (`Supplied net`, `Calculated from legs`).
* Fix page container CSS / container sizing: ensure `#flexQuoteReview` or parsing container allows scrolling down to the approval button when dropdowns/tables expand.

### Step 2: Simplify Verification & Editing Friction
* Remove strict blocking requirements for reason entry on field edit.
* Mirror Standard mode behavior:
  - User clicks cell to edit value.
  - Cell turns amber to indicate manual override.
  - Approve button updates active RFQ quote state directly.

### Step 3: Streamline Live Comparison Matrix (`web/flexible_comparison.js`)
* In `Net & legs` display:
  - Line 1: Primary **Net Premium** in prominent bold font.
  - Line 2: Compact muted leg values (e.g., `L: 2.74 | S: 0.98`).
  - Strip redundant text labels `Buy - Sell: ...` and `Quoted net: ...`.
* When legs are missing:
  - Remove repeated string `Leg breakdown not supplied`.
  - Display clean dash `—` or lightweight pill for missing leg rows.
  - Maintain table legend: `● Full Legs Available  ○ Net Only`.

### Step 4: Executive Analytics Redundant Filter Purge (`web/treasury_dashboard.js` & `web/index.html`)
* Locate the duplicate `Choose counterparties (12/12)` container above the Head-to-Head Pairwise Matrix.
* Remove or hide this duplicate control.
* Ensure matrix recalculations and visibility subscribe directly to the global `#analysisScopeCounterparties` master filter.

---

## 4. VERIFICATION COMMANDS
Run all test suites to confirm no regression in parser extraction or metric calculation:
```powershell
python -m unittest discover -s tests -p "test_*.py"