# Bloomberg BOP benchmark integration

Use the existing FO `Option Refresh` workbook as evidence for retrieving prices
from saved BOP identifiers. The first check is Jan 2027, bought put 72 and sold
put 65. SQLite remains the operational source of truth.

## Phase 1: Two-leg API and Excel comparison

Implemented in `bbg_excel_check.py`, exposed through `bbg_diagnostics.py`.
The checker reads the workbook's identifiers and formulas, prepares a bounded
Desktop API request, and saves local JSON evidence. Run it from the project folder.

Prepare the request without contacting Bloomberg:

```powershell
python bbg_diagnostics.py --excel-check "C:\Users\soleh\Downloads\FO Daily Update Template.xlsx" --month 2027-01 --buy-strike 72 --sell-strike 65
```

On the Bloomberg laptop, refresh and save a local copy of the workbook, then use
that copy for the same check with `--live`:

```powershell
python bbg_diagnostics.py --excel-check "C:\Users\soleh\Downloads\FO Daily Update Template.xlsx" --month 2027-01 --buy-strike 72 --sell-strike 65 --live
```

The runtime needs Bloomberg's optional Python SDK from the existing
`requirements-bloomberg.txt`. The SDK is provided by
[Bloomberg's API library](https://professional.bloomberg.com/support/api-library/).
The command uses the existing localhost Desktop API client. It never saves a
Bloomberg deal or an RFQ benchmark. JSON reports go to the ignored
`data/bloomberg-diagnostics` folder; `--output` can name a new file. Existing
reports are never overwritten. Exit code 2 identifies a failed request or report.

Inspect the report's `api_response`, `api_raw_values`, `excel_formula_results`,
and `cache_comparison`. Differences are API value minus saved Excel value.
Cached `#NAME?`, missing values and legitimate numeric zero remain distinct.
Neither `request_complete` nor agreement with cached values verifies valuation
terms or authorizes a benchmark save. `ready_to_save` remains false in this phase.

For the supplied Jan 2027 template:

| Value | BOP / field | Excel cells |
| --- | --- | --- |
| Bought 72 put | C5 identifier, `FXOPT_PREMIUM` | J5; Q6 = J5 |
| Sold 65 put | D5 identifier, `FXOPT_PREMIUM` | K5; R6 = −K5 |
| Swap reference | C5 identifier, `FXOPT_FORWARD` | I5; P6 = I5 |
| Displayed spread | Q6 − R6 | U6 |

The checker follows the inspected Excel formulas exactly, including the minus
sign on the sold leg. It does not convert negative values to absolute values.
Returned monetary values and formula arithmetic retain their precision as
decimal strings. A layout or formula change fails explicitly instead of guessing.
This template only contains spread output formulas buying the first strike in
C4; a different bought strike requires a separately verified mapping.

Confirm all of the following from one live run before proceeding:

- The BOP identifiers resolve to the requested Brent APO monthly schedule,
  strikes, put type, settlement terms, currency and notional.
- `FXOPT_PREMIUM` units and position signs explain J5/K5 and Q6/R6. A signed
  position premium must be distinguished from an unsigned per-barrel leg price.
- API values reconcile with refreshed Excel under the same valuation inputs.
  Saved workbook caches and a later API response can refer to different times.
- The source valuation date and time can be obtained and interpreted correctly.
  K3 `NOW()` is Excel calculation time, and `retrieved_at` is API retrieval time.
  Neither is automatically the source valuation time.

Current local evidence: Jan 2027 IDs were resolved from the supplied workbook.
The workbook's saved price caches are `#NAME?`; the Python runtime used for this
check has no `blpapi`. Live prices and entitlements remain unverified.

## Phase 2: RFQ mapping and capture preview

Implemented for both Standard and Flexible RFQs. The shared Bloomberg panel now
contains **Direct Bloomberg prices**. This is optional: manual entry, attended
screen capture and remote job import remain available.

Workflow: **choose fetch scope → Fetch Bloomberg → review → Save Benchmark**.
Standard uses its existing preview/apply control; Flexible stages the returned
values in its editable review table. Neither fetch creates a database revision.
Saving uses the existing concurrency-protected benchmark endpoint. A changed
RFQ revision or edited input rejects late API results. A partially failed batch
does not apply any values.

| Control / status | Meaning |
| --- | --- |
| Fetch scope | All requested structures, or one explicitly selected mapped structure; at most 100 per request. Unmapped structures are never silently skipped. |
| Fetch Bloomberg | Reads the saved BOP legs through Desktop API. No cursor movement; does not refresh or modify Excel. |
| Check setup | Reloads the local mapping configuration and SDK availability. It does not prove that Bloomberg is connected or entitled. |
| Mapping & setup details | Shows the bought/sold BOP identifiers for each requested structure, or its mapping problem. |
| API badge | The saved values came from a reviewed Desktop API preview. A manual correction retains original evidence but is marked manual/review. |

### Configure on the Bloomberg laptop

Use `config/bloomberg-bop.example.json` as the shape of the local settings file,
not as verified market configuration. Create `config/bloomberg-bop.json` only
after the live check resolves its placeholders. This local file is Git-ignored;
`RFQ_BOP_API_CONFIG` can name another local JSON file. It is read on each setup
check/fetch. No database schema change is required; a saved benchmark retains a
snapshot of the mapping in its SQLite revision evidence.

Set these fields using **live-verified** Bloomberg field definitions:

- `fields.premium`, `fields.strike`, `fields.swap_ref`, `fields.valuation_at`.
  The example premium/forward names come from Excel; strike and valuation-time
  fields are intentionally blank. A clock-only source also needs
  `fields.valuation_date`. Do not substitute Excel `NOW()` or retrieval time.
- `premium_unit: "USD/bbl"`, source `valuation_timezone`, `verified: true` and
  a meaningful `verification_note` **only after** live reconciliation.
- Each mapping: exact delivery months, monthly quantities where supplied,
  bought/sold strikes, product/unit, quote basis and settlement convention,
  saved bought/sold BOP identifiers, and independently verified +1/−1 premium
  multipliers. The example sold-leg −1 follows Excel but is not live-verified.

Mapping labels and structure IDs do not establish economic equivalence. Mapping
uses the requested months, quantities, strikes and conventions; duplicate
matching mappings are rejected. Standard ATM additionally requires its bought
strike to match the returned swap reference (within the existing 0.001 strike
tolerance). A fixed-strike mapping is not automatically a Standard ATM quote.

The API must return both exact strikes, both premiums, matching swap references
and a common source valuation instant. Wrong strikes, missing fields, invalid
units/sign configuration, security/entitlement errors, unequal leg source times
or the wrong RFQ valuation date prevent staging. Next-morning source timestamps
are accepted only with the existing evening-blast rollover rule. Decimal strings
retain supported domain precision (up to 28 digits); zero is a valid premium.
All returned raw leg values, mapping/field snapshots, signs, source time and API
retrieval time are retained for audit. Fetching itself never edits the workbook.

Implementation: `bbg_bop_api.py` owns local I/O and the existing Desktop API
client; `rfq_platform/application/bop_benchmarks.py` owns pure matching/validation;
`POST /api/bbg-api-prices` plans/fetches revision-bound previews;
`web/bop_benchmarks.js` is the shared UI. The retired `/api/bbg-bop-extract` route
remains retired. Regression tests use synthetic API values and temporary SQLite,
not a real Terminal connection.

New strikes or periods without suitable BOP IDs need a supported valuation
mechanism or explicit mapping. Changing a strike label cannot reprice a saved ID.

## Phase 3: Monthly strips and other tenors

Implemented as an opt-in extension of Phase 2. Production activation still
requires live reconciliation of **every monthly BOP leg**, not just January.
The same endpoint, Desktop API client, revision-bound preview and Save Benchmark
flow are reused. No migration or operational-data rewrite is performed.

### Confirm the requested payoff

For newly added Flexible structures, open **RFQ Structures → Settlement basis for
new structures**. Choose **Monthly strip — each month settles independently**
only when FO's requested contract actually has that settlement basis. It saves
`quote_basis: "MONTHLY_STRIP"` and
`settlement_convention: "INDEPENDENT_MONTHLY"` on new structures. An unspecified
or whole-period option is never automatically converted to a monthly strip.
Saved structure terms and quote evidence are preserved. A uniformly confirmed
existing basis prefills the choice for future additions, without changing old
structures. Mixed/unknown terms remain unspecified.

Monthly, Q1–Q4, 1H/2H, Cal and explicit custom schedules use the saved delivery
months, not guessed label dates. Non-contiguous and cross-year custom schedules
are supported with explicit monthly quantities. No missing quantity is replaced
by 500,000 or by equal weights.

Standard ATM capture retains the Phase 2 direct-mapping/ATM validation path.
Standard has no independently verified monthly strike/quantity schedule, so this
phase deliberately does **not** average fixed-strike monthly BOPs into its ATM
benchmark. A directly valued whole-period option still needs its own exact
mapping. A monthly strip and one APO on the entire period average are different
payoffs; their prices must not be interchanged.

### Monthly mapping

The existing schema-1 local configuration accepts a mapping with:

- `valuation_method: "monthly_strip"` (omitted remains the Phase 2 direct path).
- Exact product/unit, schedule, monthly quantities and both fixed strikes.
- `quote_basis: "MONTHLY_STRIP"`,
  `settlement_convention: "INDEPENDENT_MONTHLY"` and
  `monthly_settlement_verified: true` after verifying monthly settlement terms.
- `monthly_legs`: exactly one chronological entry per requested month, each
  containing `month`, bought/sold BOP IDs and verified premium sign multipliers.
  Do not also supply top-level direct leg IDs on this mapping.

The disabled Q1 example in `config/bloomberg-bop.example.json` illustrates the
shape; its BOP IDs are intentionally blank and settlement remains unverified.
Remove unfinished example mappings from an active local configuration or finish
verification: invalid mappings block setup, even if another mapping is valid.
Existing Phase 2 configurations remain compatible without adding new fields.
Do not reuse a single BOP ID for different months/strikes/notionals or settings.
Overlapping Q1/1H/Cal strips can reuse identical verified monthly legs; retrieval
is deduplicated, but each requested strip uses its own complete quantity schedule.

### Calculation and evidence

For each month: `net = bought put premium − sold put premium`.
For each strip: `sum(quantity_bbl × monthly_value) / sum(quantity_bbl)` for
Buy, Sell, Net and Swap Ref, all using the same requested weights. The strip net
is consequently the weighted Buy minus weighted Sell. Equal quantities give an
arithmetic mean. A numeric zero stays in both the evidence and denominator.

Example: 100,000 / 200,000 / 100,000 barrels and monthly net premiums
0.86 / 1.12 / 1.38 give **1.12 USD/bbl**, not a sum of premiums.
The displayed swap is a quantity-weighted monthly reference, not a separate
whole-period Bloomberg deal valuation. This aggregation does not infer missing
leg volume percentages or confirm those allocations.

Every month's two strikes, premiums, swap and source valuation time must pass
the Phase 2 validation. All required months must share a source valuation
instant. Missing months/fields, stale/mixed times, entitlement errors,
wrong strikes/signs or ambiguous mappings reject the entire selected batch.
Nothing is staged or saved from a partly failed batch. Limits are 100 selected
structures and 2,400 distinct BOP legs per API request; choose a smaller explicit
fetch scope for a larger request.

Open **Monthly calculation** in the shared API panel to review chronological
months, barrels, Buy/Sell/Net and Swap Ref. This remains available after an
unchanged reviewed API benchmark is saved/reloaded. The SQLite revision retains
all raw monthly leg values, source times, quantities, mappings, exact weighted
totals and numerator/denominator ratios. Editing a saved API value is still a
manual correction, with original evidence retained; it is not relabelled API.
Benchmark editing/sorting/cursor jobs only select benchmark rows, never the
read-only monthly evidence table.

**Precision limit:** intermediate sums/products use exact rational arithmetic;
no backend rounding or float conversion occurs. A final weighted mean must be
an exactly representable Decimal within the existing 28-digit contract.
Repeating means (for example `1/3`) or oversized results fail with a review
message rather than silently rounding. This can affect premiums **or Swap Ref**.
Use reviewed manual entry until FO approves a separately specified rounding
policy; no such policy is assumed in Phase 3. Two decimals are display-only.

Implementation: `rfq_platform/domain/monthly_strip.py` owns exact aggregation;
`bop_benchmarks.py` owns monthly mapping/source validation; the existing shared
API component owns review presentation. Manual entry, cursor capture, Standard
direct API, analytics and Excel paths remain in place.

## Phase gates

### Verification — 4 October 2026

- Full `pytest -q`: 979 tests and 565 subtests passed, no failures.
- Final affected Bloomberg/UI/architecture gate: 66 tests and 50 subtests passed.
- JavaScript syntax checks and `git diff --check` passed.
- Browser checks at 1366×768, using synthetic API values and disposable SQLite:
  Flexible fetch/stage/save/reload and Standard fetch/review/apply/save/reload
  both passed. Exact premiums, BOP source evidence and fractional source times
  survived persistence. No page-level horizontal overflow or console errors.

These checks prove integration behaviour, not live Bloomberg pricing or
entitlements. They did not modify operational RFQs or the original workbook.

Phase 1 diagnostic and Phase 2 integration code are implemented. Live
reconciliation is still pending, so the example configuration deliberately
cannot enable fetch. Production activation requires verified units, signs,
economic terms, field mappings and source valuation time on the Bloomberg
laptop. Phase 3 monthly-strip code is now implemented with those same production
gates; a direct whole-period BOP must still represent its exact requested payoff.

### Phase 3 verification — 4 October 2026

- Full `pytest -q`: **995 tests and 590 subtests passed**, no failures.
- Focused BOP/composer/UI gate: **52 tests and 63 subtests passed**.
- `node --check` passed for the changed JavaScript modules;
  `git diff --check` passed.
- Synthetic tests cover quarters, half-years, calendars, custom/non-contiguous
  schedules, unequal quantities, zero premiums, recurring/oversized means,
  duplicate mappings/IDs, missing months, source timestamps and midnight rollover.
- HTTP tests prove fetch does not write SQLite, reviewed save/reload preserves
  monthly evidence, and failed retrieval cannot create a partial preview.
- UI contracts protect existing settlement terms and isolate monthly evidence
  from benchmark row operations. Browser tests use disposable SQLite and fake
  API prices; they do not verify Bloomberg entitlements or real valuations.
- At 1366×768, Flexible fetch/review/save/reload retained the monthly calculation
  and source evidence; sorting the benchmark table left evidence months in
  chronological order. No page-level horizontal overflow. Standard direct BOP
  fetch/review/apply/save/reload remained operational with exact source premiums.

Stop after Phase 3. Live reconciliation/production activation remain pending.

### Benchmark method selector — 4 October 2026

Standard and Flexible now share one native radio selector with three choices:
**Bloomberg API**, **Screen capture · This laptop**, and **Other laptop · Import**.
Only the selected panel is visible; hidden controls are excluded from keyboard
navigation. The initial default preserves screen capture; subsequent choices are
remembered locally, including between RFQ types. If browser storage is denied,
the selector still works.

Method changes neither rebuild benchmark rows nor fetch, apply or save prices.
The review table and single Save Benchmark remain available for all methods,
including manual entry. Switching is locked during fetch, capture, import or
save, keeping the active operation and Stop visible. Completion/error releases
the lock; an uncertain capture failure stays locked until capture is stopped.
Cloned Flexible controls, radio groups, panel IDs and label references are
isolated from Standard controls. Existing backend validation, source evidence,
revision tokens, precision and explicit-save contracts are unchanged.

Deployment version is **2026.10.04.3** for both frontend and backend. Restart the
backend and refresh the browser together. This UI change does not enable an
unverified BOP configuration or replace live Bloomberg reconciliation.

Verification: the affected benchmark/UI/HTTP gate passed **83 tests and 81
subtests**. Browser checks use disposable SQLite and simulated API prices, not
operational RFQs, live Bloomberg capture or workbook synchronization.

The final full suite passed **1,003 tests and 590 subtests** with no failures.
JavaScript syntax checks and `git diff --check` passed. Browser verification
covered all three choices, keyboard arrows, draft retention, remembered choice
across both schemas, Standard/Flexible reviewed save/reload, and light/dark
layouts at 1366px and 760px. No page-level horizontal overflow or console errors.
Regression tests cover unique clone-root IDs and selector unlock after save
success/error. The disposable test server was stopped; operational data and the
user's server were not modified by these checks.
