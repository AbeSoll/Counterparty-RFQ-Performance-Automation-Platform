# Treasury Dashboard — Current View Guide

**System:** Counterparty RFQ Automation Platform  
**Business context:** GCEM · Crude Oil Brent APO Put Spread  
**Last reviewed:** 8 September 2026

This note explains what the current dashboard does, how to read each view, what each metric means, and which limitations still exist. It is intended as a quick reference for Treasury, Commodity, Risk, and Data Analytics users.

## 1. Overall system flow

```text
CP Parser
    ↓
Bloomberg Benchmark
    ↓
Live Comparison
    ↓
Executive Analytics
```

The four areas have different responsibilities:

| Area | Main purpose |
|---|---|
| CP Parser | Parse, review, approve, and preserve counterparty evidence. |
| Bloomberg Benchmark | Store the benchmark premium, strikes, swap reference, and valuation time. |
| Live Comparison | Operational single-RFQ and cumulative comparison, ranking, and workbook-oriented review. |
| Executive Analytics | Visual decision cockpit for comparable pricing, response behaviour, and historical CP performance. |

## 2. Header and RFQ Session

The header establishes the data context for the entire application.

### RFQ Session

The session selector identifies the active RFQ date and tranche. For example:

```text
24 Aug 2026 RFQ1 · 4 Tenors · 8 Explicit Pairs
```

Changing the active session changes the CP quotes, Bloomberg benchmarks, ranking, response times, and current-session analytics.

### Header status indicators

- `Excel: Live Synced` indicates workbook integration status.
- `15 CPs Online` indicates the configured panel size, not the number of received quotes.
- `Night Mode` changes presentation only.
- `History` opens revision/session history.
- `New RFQ` creates a new RFQ session.

`15 CPs Online` must not be interpreted as a 15/15 response rate.

## 3. CP Parser

The CP Parser is the input and governance layer. It:

- accepts raw counterparty messages;
- identifies tenor, width, strikes, premium, and response time;
- distinguishes direct quotes from calculated or synthetic quotes;
- requires approval before a quote becomes an approved analytics input;
- preserves source evidence and provenance.

Calculated or averaged quotes may be displayed for traceability, but they must not be treated as direct market quotes for official comparable-price ranking.

`No approved response` does not automatically mean that a counterparty declined. A formal decline must be recorded separately.

## 4. Bloomberg Benchmark

The Bloomberg tab stores the benchmark for each explicit structure:

```text
Tenor × Spread Width
```

Examples:

```text
Jan-27 × USD5/bbl wide
Jan-27 × USD10/bbl wide
Q1-27 × USD5/bbl wide
```

The benchmark record contains:

- Bloomberg net premium;
- upper/ATM strike;
- lower strike;
- swap reference;
- valuation time;
- benchmark timestamp.

The primary benchmark comparison is:

```text
Δ vs BBG = CP Net Premium − Bloomberg Net Premium
```

Interpretation:

- negative value: CP is cheaper than Bloomberg;
- `0.000`: CP equals Bloomberg;
- positive value: CP is more expensive than Bloomberg.

## 5. Live Comparison

Live Comparison is the operational comparison and ranking area.

### Single Date Drilldown

This view answers:

> Which counterparty provides the best comparable quote for the active RFQ?

It includes the single-date ranking, quote matrix, ISDA/Non-ISDA grouping, market insight scoring, and detailed tenor-level review.

This area is broader than the strict pricing calculations in Executive Analytics. Operational scores should not be confused with the official comparable-premium calculation.

### Cumulative Summary

This view reviews multiple RFQs, typically for a month or another cumulative period. It supports:

- cumulative counterparty ranking;
- average or weighted performance;
- response behaviour;
- repeated RFQ participation;
- workbook-oriented reporting.

The cumulative view is table and ranking oriented. It is not the same visual model as the Executive Analytics cockpit.

## 6. Executive Analytics — current modes

The current frontend exposes two modes:

1. `RFQ Comparison`
2. `Historical CP Performance`

### Important current-state note

The backend contains package and combined-tenor calculation logic, but the current visible Executive Analytics selector does not yet expose `Package Analysis` or a combined-tenor selector. Therefore, the current Executive Analytics screen analyses one tenor and one spread width at a time.

## 7. Executive Analytics filters

### View Mode

#### RFQ Comparison

Used for the active RFQ and current market decision.

#### Historical CP Performance

Used for historical consistency, pricing trend, and response-speed analysis.

### Tenor Scope

The current screen selects one tenor, such as `Jan27`. This is intentional because Jan-27, Q1-27, and Q2-27 are different market structures and should not be silently blended.

### ATM Spread Width

The current screen selects one width, such as:

```text
USD5/bbl wide
USD10/bbl wide
```

Different widths have different payoff profiles and must remain separate.

### Benchmark Metric

#### Δ vs BBG

```text
CP Premium − Bloomberg Premium
```

This shows relative pricing against the market reference.

#### Δ vs Best

```text
CP Premium − Lowest Comparable CP Premium
```

Interpretation:

- `0.000`: session winner;
- `+0.010`: 0.010 USD/bbl above the winner;
- `+0.100`: 0.100 USD/bbl above the winner.

### From / To

These fields are used for Historical CP Performance only.

## 8. RFQ Comparison KPI cards

### Lowest Matched Premium

The lowest premium among direct quotes with valid and matching benchmark strikes. It is an indicative market comparison, not proof of execution.

### Difference vs BBG

The best comparable quote's difference against Bloomberg. The value is in USD/bbl.

If `Δ vs Best` is selected, this card becomes `Best-to-Worst Spread`, which shows the gap between the lowest and highest comparable quotes.

### Panel Response Rate

The current logic counts direct quotes and formal declines as active panel participation, excluding explicitly uninvited counterparties from the denominator where the relevant disposition exists.

This is not:

- trade acceptance rate;
- execution rate;
- hedge completion rate;
- realised savings.

It is a panel engagement measure.

### Matched Quote Dispersion

```text
Highest Comparable Premium − Lowest Comparable Premium
```

This shows the market spread within the selected RFQ structure.

## 9. RFQ Comparison charts

### Best Execution Leaderboard

This is a horizontal bar chart because counterparty names are easier to read on the vertical axis.

With `Δ vs BBG`:

- zero is the Bloomberg reference;
- negative is cheaper than Bloomberg;
- positive is more expensive than Bloomberg.

With `Δ vs Best`:

- zero is the winning quote;
- a longer bar means a larger gap from the winner.

Green indicates favourable indicative pricing only. It must not be labelled as realised savings unless notional and executed trade data are available.

### Response Duration vs Price Delta

This scatter chart compares:

- X-axis: response duration in minutes;
- Y-axis: Δ vs BBG or Δ vs Best.

It helps identify whether fast responders are also price competitive. It shows association, not causality. Market movement during the RFQ can affect the result.

## 10. Counterparty Quote Details & Execution Matrix

The execution matrix is the detailed source-of-truth view for the selected structure.

It displays:

- counterparty;
- ISDA/Non-ISDA classification;
- upper and lower strikes;
- swap reference;
- net premium;
- Δ vs BBG or Δ vs Best;
- response duration;
- arrival time;
- participation and status.

Possible statuses include:

- `Matched strikes`;
- `Unmatched / missing benchmark`;
- `Calculated; excluded`;
- `No approved response`;
- `Explicit decline`;
- `Not invited`.

The table deliberately displays non-comparable rows for transparency, even though they are excluded from official pricing charts.

## 11. Historical CP Performance

Historical view contains four summary cards:

| Card | Meaning |
|---|---|
| RFQs in Scope | RFQs in the selected period with the selected tenor and width. |
| Matched Observations | Direct quotes with matching Bloomberg strikes. |
| Compared Counterparties | CPs with at least one matched observation. |
| Equal RFQ Weighting | Each selected RFQ contributes one comparable observation for the selected structure. |

### Historical average chart

The chart shows either:

- mean difference versus Bloomberg; or
- mean spread to the best quote.

The sample count must always be read with the average. For example, `−0.020, n=2` is less reliable than `−0.015, n=15`.

### Historical performance table

The table includes:

- counterparty;
- ISDA/Non-ISDA class;
- mean delta;
- matched RFQ count;
- direct response count;
- median response time;
- P90 response time.

Median represents typical response behaviour. P90 identifies the slower tail of the response distribution.

### Multi-series trend

Each line represents one counterparty across RFQ dates. The chart includes:

- zero Bloomberg or winning-quote baseline;
- counterparty selector;
- All, ISDA, and Non-ISDA filters;
- individual counterparty highlighting;
- observation-point table.

It is useful for identifying pricing consistency, deterioration, improvement, and outliers.

## 12. ATM and OTM terminology

The preferred structure name is:

```text
ATM Put Spread — USD5/bbl wide
ATM Put Spread — USD10/bbl wide
```

Reason:

- the purchased upper put is ATM-based;
- the lower put is below the upper strike;
- the requested premium is the net spread premium.

`OTM` can describe the lower put leg, but it should not be used as the name of the entire structure when the request is for an ATM-based spread.

## 13. Eligibility and comparison logic

The official comparable pricing subset requires:

1. direct counterparty quote;
2. positive premium;
3. available positive Bloomberg premium;
4. matching upper/ATM strike;
5. matching lower strike.

The current comparison displays the swap reference, but the primary matching gate is the upper and lower strike equality. Contract convention and valuation-time differences still require review.

Missing observations are not converted to zero. Calculated/synthetic quotes are displayed for audit but excluded from strict direct-quote comparison.

## 14. What the current dashboard can answer

- Which CP is cheapest for one comparable tenor and width?
- Which CP is closest to or cheaper than Bloomberg?
- How wide is the quote dispersion?
- Which CP responds quickly or slowly?
- Which CP is consistent over historical RFQs?
- Which rows are matched, unmatched, calculated, declined, or unavailable?

## 15. What it cannot yet answer completely

The current dashboard does not yet provide a complete exposure or execution view for:

- hedge notional;
- covered barrels;
- executed trade value;
- realised savings;
- P&L;
- hedge coverage ratio;
- final counterparty allocation;
- combined-tenor package analysis directly from the Executive Analytics selector.

Without notional and executed trade data, `Δ vs BBG` is an indicative price advantage in USD/bbl, not a realised dollar saving.

## 16. Professional interpretation

The current dashboard is strongest as a **comparable indicative pricing and counterparty performance dashboard**.

It should be used in this order:

1. select the correct RFQ session;
2. confirm Bloomberg benchmark and valuation context;
3. select one tenor and one spread width;
4. review matched quote ranking;
5. check response timing and status;
6. review the detailed matrix;
7. use historical view to assess consistency;
8. use Live Comparison cumulative view for broader operational ranking.

The dashboard should not silently blend different tenors or USD5/USD10 widths because doing so would create a mathematically convenient but economically misleading average.

## 17. Related implementation references

- [Current Executive Analytics UI](../web/treasury_dashboard.js)
- [Dashboard calculation logic](../dashboard_metrics.py)
- [Main application shell and tabs](../web/index.html)
- [Dashboard design and governance notes](treasury-dashboard-design.md)
- [Treasury dashboard blueprint](treasury-dashboard-blueprint.md)
