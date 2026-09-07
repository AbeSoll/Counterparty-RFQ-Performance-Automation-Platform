# Treasury Dashboard Blueprint

## 1. Purpose and planning decision

This document is the design baseline for the Brent APO put-spread analytics
dashboard. It is deliberately written before adding more visuals so every
metric, filter, chart, and API response has a decision it supports.

The dashboard is an **indicative RFQ analysis and governance tool**. It is not
an execution system, a realised-P&L report, or a hedge-exposure engine unless
notional, final traded premium, execution status, and hedge accounting data are
added later.

The recommended product shape is three decision views:

1. **Current RFQ** — select one tenor and one protection width to decide which
   comparable quote is most competitive now.
2. **Package analysis** — combine several explicitly selected structures to
   assess complete package coverage and average performance, while keeping
   monthly versus quarterly and USD5 versus USD10 separate.
3. **Historical performance** — compare counterparties over a date range using
   equal-weight-per-RFQ metrics and an optional combined scope.

This resolves the original tension between the Live Comparison tab and
Analytics: a single-structure view answers an execution question; a combined
view answers a consistency/package question. They must not share an ambiguous
label such as “price” or “savings”.

## 2. Domain definitions that must not change in the UI

### 2.1 Instrument terminology

Use:

- **ATM put spread — USD5/bbl wide**
- **ATM put spread — USD10/bbl wide**
- **Net spread premium (USD/bbl)**

The bought upper put is ATM-based. The sold lower put is below the ATM
reference and can be described as the lower or OTM leg. The complete structure
must not be labelled “USD5 OTM” or “USD10 OTM”, because that describes the
whole structure incorrectly.

### 2.2 Comparison eligibility

A quote is **comparable to Bloomberg** only when all of the following are true:

- it is a positive direct quote, not a calculated/synthetic quote;
- the quote premium and Bloomberg premium are positive;
- the upper/ATM strike matches the Bloomberg upper strike;
- the lower strike matches the Bloomberg lower strike.

Strike matching is necessary, not sufficient, for execution. Valuation time,
fixing convention, settlement, credit terms, and firm/indicative status still
require review.

### 2.3 Meaning of a combined value

For a selected set of comparable structures:

```text
delta_i       = CP net premium_i - Bloomberg net premium_i
average_delta = sum(delta_i) / number of comparable structures
coverage      = comparable structures / requested structures
```

`Average Δ vs BBG` is a benchmark-relative performance statistic. It is not a
blended executable price, total savings, or realised hedge cost.

Raw premium may be displayed as supporting context, but it must not be the
primary combined ranking metric because premiums differ by tenor and width.

The following combinations are forbidden in one financial value:

- USD5/bbl and USD10/bbl widths;
- monthly tenors and their overlapping quarterly tenor;
- direct and calculated quotes;
- comparable and unmatched strikes;
- indicative quotes and executed final premiums.

## 3. Users and decisions

| User | Primary question | Required output |
|---|---|---|
| Hedging dealer / trader | Which quote is tightest for this structure and is it comparable? | Sorted delta-vs-BBG bar, exact quote table, strike/time/source flags |
| Treasury analyst | Can one counterparty cover the requested package and how consistent is it? | Package scope, coverage matrix, complete-package ranking, average delta |
| Head of Treasury / market risk | Which counterparties provide reliable liquidity and competitive pricing? | Historical delta trend, sample/coverage denominators, response-time evidence |
| CFO / treasury committee | What was the cost of protection versus budget or benchmark? | Only after notional and execution data exist: volume-weighted final cost and USD impact |
| Data reviewer / auditor | Where did this number come from and why was a quote excluded? | Provenance, calculation version, exclusion reason, source and timestamps |

## 4. Use cases

### UC-01 — Triage the current RFQ

**Input:** active RFQ session, one tenor, one width.

**Question:** who is cheapest among comparable direct quotes?

**Output:** lowest matched net premium, delta versus BBG, quote dispersion,
arrival time, exact strike/swap/premium table, and missing/unmatched statuses.

**Decision:** shortlist or contact the counterparty. This is the only view that
should use language such as “lowest matched quote”.

### UC-02 — Validate a package quote

**Input:** a package scope such as Jan–Mar monthly USD5/bbl, or Q1 USD10/bbl.

**Question:** which counterparty quoted every requested structure with
matching strikes?

**Output:** complete/partial status, structure coverage, average delta versus
BBG, average premium as supporting context, and the structure-level detail.

**Decision:** determine whether a package is complete enough for a dealer to
review. Partial rows remain visible but are not ranked as complete packages.

### UC-03 — Review combined cumulative performance

**Input:** date range, scope family, width, and optional counterparty set.

**Question:** over several RFQs, which counterparties are consistently above or
below Bloomberg on the same comparable scope?

**Output:** per-RFQ delta trend, equal-weight cumulative average delta, sample
count, RFQ coverage, median/P90 response time, and a data-quality note.

**Decision:** panel review, allocation discussion, and follow-up with a bank.

This is the combined view the current Analytics flow needs to expose clearly;
it should not be hidden behind repeated single-tenor selections.

### UC-04 — Investigate timing versus price

**Input:** current RFQ or historical scope.

**Question:** is a wide price related to late response or to the quote itself?

**Output:** scatter plot of response minutes against delta versus BBG, with
tooltips for counterparty, RFQ date, and valuation time.

**Decision:** distinguish a possible market-movement effect from persistent
counterparty pricing behaviour.

### UC-05 — Review data quality and provenance

**Input:** any dashboard scope.

**Question:** can a reviewer trust and reproduce the displayed result?

**Output:** source type, benchmark availability, strike-match result, calculated
or synthetic flag, response timestamp, calculation version, and exclusion
reason.

### UC-06 — Produce an auditable report

**Input:** frozen session or date range and selected scope.

**Output:** exportable exact-value table containing scope, filters, metric
definitions, as-of time, row-level source status, and calculation version.

The existing Excel workflow remains an input/output and review artefact. The
dashboard database remains the application source of truth.

## 5. Functional requirements

### FR-01 — Scope is always visible

Every analytics result must show:

- RFQ session or date range;
- commodity and underlying;
- selected tenor/structure scope;
- selected width;
- number of requested structures;
- as-of/update time;
- calculation and comparison policy.

The user must never see an unexplained “average” after changing a filter.

### FR-02 — Three explicit analysis modes

The mode selector should contain:

1. **Current RFQ**
2. **Package analysis**
3. **Historical performance**

Mode changes must update labels and control options. A “tenor” selector must
not silently mean “package scope”.

### FR-03 — Current RFQ controls

Controls:

- tenor: Jan27, Feb27, Mar27, Q1'27, or configured values;
- protection width: USD5/bbl, USD10/bbl, or configured width;
- refresh/reset.

Cards:

- lowest matched net premium;
- delta versus BBG;
- direct response coverage, labelled as coverage rather than participation;
- matched quote dispersion.

Required table columns:

`Counterparty | Upper/lower strike | Swap reference | Net premium | Δ vs BBG | Response | Arrival | Source/comparison`.

### FR-04 — Package analysis controls

Controls:

- scope family: **Monthly package**, **Quarterly package**, or **All requested — separate sections**;
- width: one width or **Both widths — side by side**;
- optional structure inclusion for non-standard sessions.

The result must show, per separate section:

- requested structures;
- matched structures;
- coverage percentage and count;
- complete package availability;
- average delta versus BBG;
- supporting average premium;
- structure-level inclusion/exclusion detail.

### FR-05 — Combined historical performance

Historical performance needs two scope levels:

- **Single structure:** one tenor and one width;
- **Combined scope:** a selected monthly set or quarterly set, one width at a time.

For combined scope, calculate first within each RFQ, then across RFQs:

```text
RFQ average delta       = mean of comparable structure deltas in that RFQ
period cumulative delta = mean of RFQ average deltas in the date range
```

This prevents a date with more quote rows from automatically receiving more
weight. The table must show both `matched structures / requested structures`
and `RFQs with comparable data / RFQs in scope`.

### FR-06 — Explicit data states

Use labelled states, not blank cells or misleading zeroes:

- `Matched direct quote`;
- `Quoted — strike mismatch`;
- `Calculated — excluded from comparison`;
- `Benchmark unavailable`;
- `No approved response`;
- `No invitation record` when the system cannot prove a pass.

### FR-07 — No unsupported participation claims

The current data contains approved responses, not confirmed invitation and
decline records. Therefore the dashboard may show `13 / 15 listed panelists`
or `13 direct responses`, but must not call the other two “passed” or claim an
official participation rate until invitations are persisted.

### FR-08 — Optional exposure layer, only with required data

When notional and execution data become available, add a separate exposure
view with:

- barrels by tenor and structure;
- hedge ratio and unhedged volume;
- volume-weighted premium;
- indicative versus executed premium;
- benchmark delta in USD = delta USD/bbl × barrels;
- counterparty and credit concentration.

Until then, do not display total USD “savings” from an indicative average.

## 6. Metric catalogue and governance

| Metric | Definition | Ranking use | Display rule |
|---|---|---:|---|
| Net premium | Quoted put-spread premium in USD/bbl | Yes, within same structure | 3 decimals |
| Δ vs BBG | CP premium minus comparable BBG premium | Yes | Signed, 3 decimals; zero line |
| Lowest matched premium | Minimum eligible direct quote for one structure | Decision KPI | State “matched” |
| Dispersion | Maximum minus minimum eligible premium | Diagnostic | 3 decimals |
| Coverage | Matched structures / requested structures | Gate | Count and percentage |
| Complete package | All displayed structures are comparable | Gate | Boolean status, not a score |
| Average package delta | Equal-weight average of comparable deltas | Combined comparison | Never call total savings |
| Response duration | RFQ.A minus RFQ.T with midnight rollover | Diagnostic/ranking input | Minutes, 1 decimal |
| Median/P90 response | Distribution of valid response durations | Historical panel review | Show sample count |
| Volume-weighted premium | Sum(premium × barrels)/sum(barrels) | Future exposure view | Only with volumes |
| Indicative USD impact | Δ USD/bbl × planned barrels | Future scenario only | Label as indicative |

All backend calculations use Decimal until presentation. Financial values are
not recomputed in the browser.

### Weighting rules

The dashboard must expose the weighting method beside every aggregate:

- current structure: one structure, no aggregation;
- package: equal weight per comparable structure, with completeness gate;
- history: equal weight per RFQ after any within-RFQ structure average;
- exposure: volume-weighted only when explicit barrels exist.

Do not blend monthly and Q1 structures. Q1 represents an overlapping average
of Jan–Mar, so adding it to Jan–Mar would double-count economic exposure.

## 7. Data architecture

### 7.1 Existing stack to preserve

The current local-first stack is appropriate for the present operating model:

```text
CP parser / Excel import / Bloomberg capture
                 ↓
        SQLite canonical store + audit events
                 ↓
 analytics_engine.py + dashboard_metrics.py
                 ↓
              /api/dashboard
                 ↓
       treasury_dashboard.js + Chart.js
                 ↓
         visual + exact-value tables
```

Excel remains an import/export boundary. It must not become a second competing
calculation engine.

### 7.2 Logical data model

The stable analytical grain is:

```text
RFQ session × counterparty × tenor × protection width
```

Core entities:

- `RFQSession`: date, RFQ.T, commodity, requested structure pairs, revision;
- `Structure`: tenor, width, upper/lower strike convention;
- `BenchmarkObservation`: BBG premium, strikes, swap reference, valuation time, source;
- `CounterpartyResponse`: canonical CP, RFQ.A, raw text, parser confidence;
- `QuoteObservation`: premium, strikes, swap, quote type, synthetic flag, source;
- `InsightRating`: human FO score and provenance;
- `AuditEvent`: mutation, import, approval, revision, and calculation lineage.

Recommended analytical fields, whether stored or calculated in a read model:

```text
quote_status       = direct | calculated | unavailable
comparison_status  = matched | strike_mismatch | benchmark_missing | invalid
coverage_status    = complete | partial | no_response
timing_gap_seconds = quote arrival minus benchmark valuation time
calculation_version
source_revision_id
```

### 7.3 Read-model/API design

The dashboard API should eventually expose metadata and metric definitions with
the result, not only arrays of rows:

```json
{
  "scope": {"mode": "package", "structures": ["Jan27|-5", "Feb27|-5"]},
  "method": {
    "weighting": "equal_per_structure",
    "eligibility": "direct_positive_matching_strikes",
    "calculation_version": "..."
  },
  "summary": {},
  "rows": [],
  "quality": {"matched": 12, "excluded": 3, "reasons": {}},
  "as_of": "..."
}
```

The current `/api/dashboard` route can remain backward compatible while new
combined historical/package fields are added. Frontend presentation code must
consume the read model and not reproduce the financial formulas.

## 8. UI/UX architecture

### 8.1 Global shell

Keep the existing application shell and workflows. The analytics page should
use a restrained institutional layout:

1. page title and one-line purpose;
2. context strip with RFQ/date/as-of/data status;
3. small number of scope controls;
4. four decision cards at most;
5. two charts per mode;
6. exact-value table and data-quality explanation.

Use whitespace to separate decision sections. Do not place every possible
metric on the first screen.

### 8.2 Current RFQ wireframe

```text
[Current RFQ] [Tenor] [ATM put spread width] [Refresh]
RFQ date · sent time · as-of · 1 structure · benchmark status

[Lowest matched] [Δ vs BBG] [Direct responses] [Dispersion]

[Horizontal Δ vs BBG bar chart] [Latency vs Δ scatter]

[Exact quote table with strike, swap, premium, time, source/status]
```

### 8.3 Package wireframe

```text
[Package analysis] [Monthly / Quarterly / All separate] [Width]
Included structures: Jan27 · Feb27 · Mar27
Method: equal weight per structure · not an executable blended premium

[Sections] [Structures] [Complete packages] [Best complete package]

Section: Monthly · USD5/bbl
  [Avg Δ vs BBG bar, zero line] [Coverage matrix / compact status table]

  [CP × structure detail with matched, mismatch, missing, calculated states]
```

The primary package chart should be delta versus BBG, not raw premium. Raw
premium can be a table column or tooltip. This avoids ranking a CP merely
because its tenors happen to have a lower market premium level.

### 8.4 Historical wireframe

```text
[Historical performance] [From] [To] [Scope] [Width]
Scope summary · RFQs in scope · weighting method

[RFQs] [Matched observations] [Cumulative avg Δ] [Median/P90 response]

[Multi-series Δ trend by RFQ, max 4 CPs] [Mean Δ ranking bar]

[Performance table with matched/requested and RFQ denominators]
```

The multi-series trend is recommended here because there is a real time axis.
It should chart `Δ vs BBG`, not raw net premium, and include a dashed zero
Bloomberg reference. Limit the user to four selected counterparties so the
trend remains interpretable.

## 9. Visualization selection and reasons

| Business question | Recommended visual | Why it fits | What not to use |
|---|---|---|---|
| Who is cheapest now? | Sorted horizontal bar of Δ vs BBG | Supports many CP labels and zero benchmark | Pie, gauge, 3D |
| Is the quote comparable? | Exact table with status badges | Strike/source detail cannot be safely compressed | Colour-only chart |
| Can a CP cover the package? | CP × structure status matrix | Missingness and completeness are the decision | One average bar alone |
| Which complete package is best? | Horizontal bar of average Δ vs BBG | Same benchmark-relative unit across structures | Raw premium-only rank |
| Does performance persist? | Multi-series line by RFQ date | Line is appropriate for time | Line for unrelated tenors without dates |
| Is response speed related to price? | Scatter: minutes vs Δ | Shows relationship and outliers | Speedometer/gauge |
| What is the exact source value? | Table with aligned tabular numbers | Finance users need auditability | Decorative KPI only |
| What is actual exposure? | Stacked bars or area by tenor | Only after volumes exist | Invented exposure chart |

### Colour semantics

- blue/slate: neutral benchmark or ordinary data;
- green: delta below BBG / favourable relative comparison;
- amber: near benchmark or requires review;
- red: data error, stale/missing critical input, or control breach;
- grey: excluded, calculated, or unavailable.

Colour must always be accompanied by text, icon, or status label. Red/green
must not be the only distinction.

## 10. Non-functional requirements

### Accuracy and financial safety

- Decimal arithmetic in backend;
- no missing benchmark represented as zero;
- no calculated/synthetic quote in official comparable ranking;
- no total USD claim without explicit barrel volume;
- every aggregate shows denominator and weighting;
- every result is reproducible from a session revision.

### Performance

- local dashboard should render the first meaningful result within 2 seconds on
  the target trading laptop;
- chart rendering must be bounded for large CP/session sets;
- use the vendored Chart.js bundle and avoid network-critical dependencies;
- cancel or ignore stale requests when users change filters rapidly.

### Availability and recoverability

- analytics remains read-only when an import is in progress;
- loading, empty, partial, and error states are explicit;
- SQLite and workbook backups remain recoverable;
- server/frontend version mismatch is visible.

### Security and governance

- keep localhost-first binding and CORS restrictions;
- never expose webhook credentials in UI or source;
- preserve audit events and revision conflict protection;
- if hosted for multiple users, add authentication, authorization, PostgreSQL,
  and server-side audit identity before deployment.

### Accessibility and usability

- keyboard-visible focus;
- labels linked to controls;
- charts have an exact-value table fallback;
- minimum readable text size and contrast;
- responsive layout for 1366×768 trading screens and narrower widths;
- respect reduced-motion preferences;
- use tabular numerals for premiums, strikes, and times.

## 11. Validation and acceptance criteria

### Calculation tests

- matching and mismatching upper/lower strikes;
- missing Bloomberg benchmark;
- synthetic/calculated quote exclusion;
- midnight response time;
- dynamic custom tenor and width;
- partial package coverage;
- monthly and quarterly separation;
- USD5 and USD10 separation;
- equal-weight-per-RFQ history;
- volume-weighted exposure only when volumes exist.

### UI tests

- switching mode changes the labels and filter semantics;
- changing session resets invalid scope selections;
- current RFQ shows all counterparties, including no response;
- package view shows complete and partial rows separately;
- historical combined view shows scope and denominators;
- no stale chart remains after refresh or mode change;
- tables remain available when Chart.js is unavailable;
- keyboard focus and dark/light themes remain usable.

### UAT questions

1. Can a dealer identify the best comparable quote in under 10 seconds?
2. Can an analyst explain why a CP is not ranked?
3. Can a reviewer reproduce the combined average from the table?
4. Does every displayed “favourable” result have a benchmark and a unit?
5. Does the user understand that indicative delta is not realised savings?

## 12. Delivery plan

### P0 — Definition and safety

- approve glossary and metric catalogue;
- remove whole-structure OTM labels;
- label indicative versus executed data;
- preserve direct/calculated/unavailable states;
- add calculation-version and scope metadata to API responses.

### P1 — Core decision dashboard

- finalise Current RFQ view;
- change package primary visual to average delta versus BBG;
- add coverage matrix and complete-package gate;
- keep exact quote table as the source of truth.

### P2 — Combined historical analytics

- add combined monthly/quarterly scope;
- keep width selection separate;
- compute within-RFQ average, then equal-weight period average;
- show cumulative average delta, coverage, and sample denominators;
- retain four-series trend with zero benchmark line.

### P3 — Data quality and governance

- add provenance drawer and exclusion reason counts;
- add invitation/decline records before participation-rate analytics;
- add export with filters, method, and as-of timestamp.

### P4 — Exposure and execution extension

- add notional by tenor/structure;
- add firm/final trade state;
- add volume-weighted cost and USD impact;
- add hedge ratio, credit concentration, and execution audit.

## 13. Current implementation judgement

The current dashboard implementation is a reasonable foundation, but it should
be treated as **P1 diagnostic analytics**, not the final exposure dashboard.

The highest-value corrections are:

1. make combined cumulative performance a first-class historical scope;
2. use average delta versus BBG as the primary combined comparison;
3. add a coverage/completeness matrix;
4. show denominator, weighting, and provenance beside every aggregate;
5. reserve total USD exposure/savings for a later notional and execution layer.

This plan preserves the existing local-first architecture and workflow while
making the dashboard more defensible for trading, treasury governance, and
audit review.
