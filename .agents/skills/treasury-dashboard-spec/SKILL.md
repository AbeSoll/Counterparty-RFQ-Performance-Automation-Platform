---
name: treasury-dashboard-spec
description: Architecture, domain data governance, and UI/UX design framework for Oil & Gas Commodity Hedging (Brent APO Put Spread) Treasury Dashboards. Enforces Anti-AI-Slop standards, financial precision, and the 40 Golden Dashboard Rules.
---

# Treasury & Commodity Hedging Dashboard Specification Framework
**Anti-AI-Slop Standard for GCEM Crude Oil Brent APO Put Spread Automation Platform**

---

## 1. Domain Persona & Core Financial Decisions
Every visual element in a treasury hedging dashboard must serve one of three specific operational decisions. If a metric or visual does not inform an immediate decision, it is classified as **AI Slop** and must be omitted.

### Primary Users:
1. **Hedging Desk Dealer / Trader**: Needs to execute millions of barrels of Brent protection in seconds. Core question: *"Who has the tightest package right now, how much are we beating Bloomberg benchmark by, and does any bank have an axe in a specific tenor?"*
2. **Head of Market Risk / Group Treasury (GCEM)**: Evaluates counterparty credit exposure, liquidity resilience, and panel effectiveness. Core question: *"Which banks are reliable liquidity providers, who is dropping out (passes), and are we over-concentrating in specific ISDA tiers?"*
3. **CFO / Treasury Committee**: Quarterly audit and hedging cost governance. Core question: *"What was our weighted cost of protection per barrel over the fiscal cycle vs market budget?"*

---

## 2. Data Audit: Meaningful Metrics vs. AI Slop

| Financial Metric | Meaningful (Actionable) | AI Slop (Forbidden) | Rationale & Domain Mathematics |
| :--- | :--- | :--- | :--- |
| **Premium ($/bbl)** | ✅ Stratified by Structure (ATM put spread — USD5/bbl or USD10/bbl wide) & Tenor | ❌ Blended average of different widths | The purchased upper put is ATM-based; the sold lower put is below the reference. Different widths have different payout profiles and must remain separate. |
| **Benchmark Delta ($\Delta$ vs BBG)** | ✅ $(Quote - BBG\ Mid)$ in USD/bbl or cents/bbl | ❌ Percentage difference without dollar reference | In physical barrel hedging (e.g. 500,000 bbl/month), a 2 cent/bbl difference is $10,000 USD. Traders calculate in absolute cents/bbl, not vague percentages. |
| **Counterparty Ranking** | ✅ Ranked by lowest comparable indicative net spread premium | ❌ 3D Donut / Pie chart of "Counterparty Quote Share" | Counterparties do not have a fixed quota share in an RFQ. Only directly quoted, complete terms with matching strikes are comparable. |
| **Quote Latency** | ✅ Arrival timestamp (HH:MM:SS) correlated to Price | ❌ Animated gauge/speedometer of "Fastness" | Speedometers provide zero analytical context. A scatter plot of Latency vs. Premium Delta reveals whether early quoters (e.g., CITI 16:52) beat latecomers (Engie 17:01). |
| **Participation** | ✅ Responded / Partial response / No approved response | ❌ Calling missing data a pass or trade | An approved quote is not an execution. An absent response is not an explicit decline, and invitation records are required before calculating participation rates. |

---

## 3. The 4 Approved Visualizations (Zero Pasar Malam)

### Visual 1: Best Execution Package Leaderboard
- **Chart Type**: Horizontal Bar Chart (`type: 'bar'`, `indexAxis: 'y'`).
- **Data Displayed**: Total or Tenor-weighted Premium ($/bbl) per Counterparty, sorted strictly from Lowest (Rank 1) to Highest.
- **Context / Target**: Vertical reference line representing **Bloomberg Benchmark Mid**.
- **Color Semantics**:
  - Green (`#10b981`): Below Bloomberg Benchmark (Cost-saving / In the Money).
  - Amber (`#f59e0b`): Equal to or within 2 cents of Benchmark.
  - Slate/Muted (`#64748b`): Above Benchmark.
- **Actionable Decision**: Immediate dealer confirmation of which counterparty wins the package trade.

### Visual 2: Tenor Price Dispersion Matrix
- **Chart Type**: Grouped Bar Chart (`type: 'bar'`) or Small Multiples.
- **X-Axis**: Tenors (Jan'27, Feb'27, Mar'27, Q1'27).
- **Y-Axis**: Premium ($/bbl) with tight, honest range (e.g. 2.40 to 2.80 for +5 OTM).
- **Benchmark**: Stepped line overlay representing Bloomberg Benchmark for each tenor.
- **Actionable Decision**: Detects price skew. Identifies if one bank is aggressive on prompt tenors (Jan) but shading prices on deferred tenors (Q1), enabling split execution.

### Visual 3: Latency vs. Aggressiveness Scatter Plot
- **Chart Type**: 2D Scatter Plot (`type: 'scatter'`).
- **X-Axis**: Quote Arrival Time (e.g. 16:50 to 17:05).
- **Y-Axis**: Delta vs BBG Benchmark ($/bbl).
- **Quadrant Analysis**:
  - Top-Left: **Fast & Aggressive** (Tier-1 Market Makers - CITI, MS).
  - Top-Right: **Slow but Tight** (Price Improvers).
  - Bottom-Left: **Fast but Wide** (Algorithmic Placeholders).
  - Bottom-Right: **Slow & Wide** (Laggards).
- **Actionable Decision**: Used by Head of Treasury to enforce quoting SLA and tier allocation.

### Visual 4: Panel Health & Hit Rate Tracker
- **Chart Type**: Horizontal 100% Stacked Bar.
- **Categories**: Best Price (Rank 1), Competitive (Within 2¢), Off-Market (>2¢), Passed (No Response).
- **Actionable Decision**: Quarterly CP review to determine who remains on the panel.

---

## 4. Compliance Matrix: The 40 Golden Rules ("Pantang")

| Rule # | Golden Rule (Pantang) | Treasury Implementation Enforcement |
| :--- | :--- | :--- |
| **1-3** | No aimless dashboard / Don't dump all data / Don't dump all KPIs | Max 4 Headline Metric Cards: `Best Package Cost`, `Savings vs BBG ($/bbl & Total USD)`, `Responding CPs (e.g. 13/15)`, `Spread Range (Min vs Max)`. |
| **4-5** | No chart just for beauty / No 3D charts | 100% 2D canvas, flat borders, zero fake perspective, zero ornamental gradients. |
| **6, 10, 26** | Controlled palette / Purposeful color / No gratuitous red-green | Base theme is institutional dark/light slate. Green strictly reserved for savings ($< BBG$), Amber for near-market, Red for errors/breaches. |
| **7, 12, 24** | Clear font / Consistent number format / Controlled decimals | Font: `JetBrains Mono` / tabular numbers. Exactly 2 decimals for strikes/swaps, exactly 3 decimals for premiums (`2.580`). |
| **8-9** | Avoid visual overcrowding / No pie charts | Strict 2x2 grid layout max. Pie/Donut charts are strictly banned. |
| **11, 36** | Don't mix units / Don't mix non-comparable data | Never blend +5 OTM and +10 OTM. Always separate by explicit tabs or toggles with clear unit badges: `[ USD/bbl ]` and `[ HH:MM:SS ]`. |
| **14-18** | Clear titles / Context / Targets / Comparisons / Trends | Every chart title includes Tenor, Structure, and Unit (e.g., `"Jan'27 (+5 OTM) Put Spread: CP Quotes vs. Bloomberg Mid ($/bbl)"`). |
| **19-21** | Systematic visual hierarchy / No clutter / Generous whitespace | Top: Executive Headline KPIs. Center: Execution Leaderboard & Dispersion. Bottom: Latency & Panel Audit. |
| **22-23** | No excessive slicers / Clean filters | Exactly 2 operational slicers: `Tenor Filter` and `Structure Toggle (+5 OTM / +10 OTM)`. |
| **25, 40** | Actionable data only / Decision-driven | Every metric tells the trader: *Who to trade with, how much is saved, and who failed to quote.* |
| **30-31** | Screen responsiveness / Instant loading speed | Offline vendored Chart.js (`web/vendor/chart.umd.min.js`), no CDN delay, sub-50ms render, responsive on 1366x768 trading laptops. |
| **32, 37** | Handle null/error states / No redundant legends | Missing CPs explicitly tagged (`"MERC & JPM: No Quote Received"`). Direct axis/bar labels used where possible. |
| **35** | Do NOT truncate axis maliciously | Zero-origin or explicitly padded spread bounds with clear numeric tick marks. |
