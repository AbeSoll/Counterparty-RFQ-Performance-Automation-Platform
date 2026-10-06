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

For the earlier Jan 2027 template (field headers I2/J2):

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

The updated `FO Daily Update Template (1).xlsx` layout uses field headers C2/D2.
The checker also recognizes this layout, checking the source month, strike
headers, BDP formulas, leg signs and displayed spread formula before preparing
the request. It supports the displayed 72/65 and 72/62 monthly spreads; it does
not infer uninspected formulas for the separate 79/69 or 87/77 blocks.

| Value | Updated January cells |
| --- | --- |
| Bought 72 put | AH5 identifier → AH19 security → D5 raw premium → N6 displayed buy |
| Sold 65 put | AI5 identifier → AI19 security → E5 raw premium → P6 = −E5 |
| Swap reference | C5; J6 = C5 |
| Displayed 72/65 spread | U6 = N6 − P6 |
| Displayed 72/62 spread | AJ5 identifier; F5 raw sell; Q6 = −F5; T6 = N6 − Q6 |

E3 `NOW()` is calculation time only. The source workbook is never saved or
modified. Reused BOP identifiers produce a warning, not an automatic correction.
In the supplied updated workbook, AJ11/AJ12 reuse a lower-62 identifier for July
and August. Verify those BOP delivery terms before activating those mappings.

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

Earlier workbook evidence included `#NAME?` price caches. The updated workbook
has numeric caches, but a saved cache alone does not verify the current API
valuation. The user's 5 October live diagnostics resolve both January BOP legs
and return premiums, strikes and forwards. Local tests here use simulated API
responses; no live Bloomberg connection is available on this development laptop.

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
| Fetch scope | All requested structures, an explicit All mapped structures subset when coverage is partial, or one mapped structure; at most 100 per request. Unmapped structures are never silently skipped. |
| Fetch Bloomberg | Reads the saved BOP legs through Desktop API. No cursor movement; does not refresh or modify Excel. |
| Check setup | Reloads the local mapping configuration and SDK availability. It does not prove that Bloomberg is connected or entitled. |
| Mapping & setup details | Shows the bought/sold BOP identifiers for each requested structure, or its mapping problem. |
| API badge | The saved values came from a reviewed Desktop API preview. A manual correction retains original evidence but is marked manual/review. |

### Configure on the Bloomberg laptop

`config/bloomberg-bop.json` is now tracked for sharing the user-verified monthly
mapping. It contains 46 active Jan-Dec 2027 mappings and a reference-only source
catalogue; catalogue entries do not enable additional fetches. Quarterly,
half-year and calendar mappings remain disabled. Publish saved BOP identifiers
only to an authorized private repository. Back up a workstation's existing
configuration before pulling a version that starts tracking this file.

Use `config/bloomberg-bop.example.json` as the format for a new mapping, not as
verified market configuration. `RFQ_BOP_API_CONFIG` can name an ignored local
JSON file for a workstation-specific mapping without overwriting the shared
file. Connection settings (`config/bloomberg.json`), calibration and harvest
caches remain Git-ignored. The mapping is read on each setup check/fetch. No
database schema change is required; a saved benchmark retains a snapshot of
the mapping in its SQLite revision evidence.

Set these fields using **live-verified** Bloomberg field definitions:

- `fields.premium`, `fields.strike`, `fields.swap_ref`, `fields.valuation_at`.
  The example now contains the field names returned by the user's 5 October
  discovery report: `FXOPT_PREMIUM`, `FXOPT_STRIKE`, `FXOPT_FORWARD`,
  `OPT_TRADE_TIME`, and `FXOPT_TRADE_DATE`. Successful field discovery is not
  verification of their units, source timezone or the exact requested payoff.
  Do not substitute Excel `NOW()` or retrieval time.
- `premium_unit: "USD/bbl"`, source `valuation_timezone`, `verified: true` and
  a meaningful `verification_note` **only after** live reconciliation.
- Each mapping: exact delivery months, monthly quantities where supplied,
  bought/sold strikes, product/unit, quote basis and settlement convention,
  saved bought/sold BOP identifiers, and independently verified +1/−1 premium
  multipliers. The example sold-leg −1 follows Excel but is not live-verified.

### Batch timeouts and whole-period APOs — 6 October 2026

The reported 20-structure January-May batch needs 35 unique BOP leg IDs. The
client's built-in request timeout is 10 seconds; a larger live batch may need
more time. On the Bloomberg laptop, create `config/bloomberg.json` with:

```json
{
  "request_timeout_ms": 60000,
  "total_timeout_ms": 90000
}
```

If that file already exists, merge only these timeout fields, preserving other
settings. These are connection settings, not fields in `bloomberg-bop.json`.
`RFQ_BLOOMBERG_CONFIG`, when set, overrides the default file path. Restart the
backend and retry a known working single structure before retrying the mapped
batch. A longer timeout is not proof that Bloomberg connectivity, entitlements
or saved BOP valuations are correct. Timeout/incomplete requests retain their
request-level errors and never stage prices or emit misleading missing-leg
errors for every structure. The local file is Git-ignored and must be copied
separately to another workstation; the tracked connection example uses these
same timeout values without verifying any mapping.

Hold update — 6 October 2026: the user has withdrawn the earlier whole-period
APO confirmation pending a second check with the desk. Further Q/H/Cal work is
on hold. Neither a whole-period APO nor independently settled monthly contracts
is now considered confirmed for these requests; do not activate or rewrite
aggregate-tenor mappings or historical RFQ terms on the earlier assumption.
The Excel
quarter/half/calendar `AVERAGEIF` outputs are monthly-price aggregates and are
not proof of the valuation of a whole-period payoff. Do not activate
`monthly_strip` mappings for these RFQs without desk confirmation. If the desk
confirms a whole-period APO, each period and strike pair needs verified
whole-period bought/sold BOP legs, with matching averaging/fixing
schedule, expiry, settlement, notional, premium units, signs and valuation time.
Use a direct mapping for those verified legs, matching the RFQ's quote basis
and settlement convention; do not fabricate IDs or rewrite historical RFQ
terms. Until the desk confirms the basis and matching IDs/terms, aggregate-tenor mappings
remain inactive and **All requested structures** cannot include them. The shared
Standard/Flexible panel now offers **All mapped structures (mapped/requested)**
when some rows are unmapped. Choosing it explicitly fetches the available rows
in one batch; the full RFQ remains unchanged and unmapped rows stay unsaved (or
keep existing reviewed values). Progress and completion state the selected and
unfetched counts. A failure in the selected batch still stages nothing. This is
not a substitute price for whole-period APOs. Deployment version is
`2026.10.06.1`; restart the backend and refresh the browser together.

Verification: the full offline suite passed (`1030 passed, 662 subtests passed`).
JavaScript syntax and `git diff --check` passed. The shared production capture
component was exercised in an isolated browser fixture: explicit 20/24 mapped
batch, all-requested with full mapping, no-mapping block, timeout preserving the
previous draft, and 760px light/dark layouts without horizontal overflow. The
fixture uses synthetic responses and does not call Bloomberg or save to SQLite.
Live fetch timing and whole-period BOPs still require the Bloomberg workstation.

### Saved option time and activation checklist — 5 October 2026

Bloomberg FieldInfo describes `OPT_TRADE_TIME` as the saved option's valuation
time, expressed as integer HHMM. The supplied response `"1521"` means 15:21;
`300` means 03:00 and `0` means midnight. This interpretation is enabled only
for that mapped field. Other timestamp sources retain their existing parsing.
The paired `FXOPT_TRADE_DATE` supplies the saved option valuation date.

Both legs must provide the date and clock, a configured source timezone, and
the same source instant. The normal RFQ date/overnight checks still apply.
No missing date is replaced with today or the RFQ date. Canonical ISO timestamps
include `:00` seconds for storage, while raw HHMM and
`valuation_time_precision: "minute"` remain in provenance. Seconds are not
independently supplied by this source. `retrieved_at` remains separate.

The discovery report rejects `FXOPT_VALUATION_TIME` as an invalid field. Do not
use it for this BOP mapping. FieldInfo describes `FXOPT_PREMIUM` as a nominal
premium in the price currency, calculated from price and notional. Confirm the
actual BOP terms and returned unit against Terminal/Excel before treating it as
USD/bbl. Do not automatically divide by the RFQ quantity.

Next steps on the Bloomberg laptop:

1. Copy the updated code and refresh/save a local workbook copy, then close it
   if Excel/OneDrive denies file access. Run `--excel-check ... --live` again.
2. Compare both leg values/signs, strikes, swap, units, notional and delivery
   terms against the same Terminal valuation. Small changes between requests
   do not prove a calculation error or exact parity.
3. Confirm the timezone of `OPT_TRADE_TIME`; proximity to retrieval time alone
   is insufficient. Read both `OPT_TRADE_TIME` and `FXOPT_TRADE_DATE` live.
4. Use the tracked mapping only where its verified economics match the RFQ and
   the workstation can access the saved BOPs. For a new workstation-specific
   mapping, copy the example to an ignored local JSON file and point
   `RFQ_BOP_API_CONFIG` to it; do not overwrite the shared mapping. Remove the
   unfinished Q1 example for an initial January-only test. Populate
   `premium_unit`, `valuation_timezone` and `verification_note` from verified
   evidence, and only then change `verified` to true. The checked-in example
   keeps unit/timezone blank and `verified: false`.
5. Use a test RFQ with the actual source valuation date and matching January
   72/65 economics. Check setup, fetch that one structure, review, save, and
   reload. Add further verified monthly mappings afterwards. Fixed strikes
   still cannot stand in for Standard ATM, or for an unconfirmed period payoff.

`--excel-check` remains diagnostic: `ready_to_save: false` is expected even
after a successful comparison. `--status` reports the older generic
`config/bloomberg.json` field-map defaults; it does not activate the direct BOP
mapping. Use the Bloomberg API panel's **Check setup** for
`config/bloomberg-bop.json` once the live verification above is complete.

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

### Updated Excel layout and saved-option time verification — 5 October 2026

- Final full `pytest -q`: **1,018 tests and 657 subtests passed**, no failures.
- Focused Excel/time/BOP/architecture gate: **66 tests and 134 subtests passed**.
- The actual supplied updated workbook prepared all 24 requested diagnostic
  combinations (January–December 2027, 72/65 and 72/62). Its SHA256 checksum
  was unchanged after checking. The July/August lower-62 duplicate warning
  remains visible; no workbook identifier was changed.
- Regression coverage includes the old layout, explicit formula/month/header
  checks, signed exact arithmetic, integer/string HHMM including midnight,
  missing source dates/timezones, stale or mixed source times, monthly strips,
  and reviewed HTTP save/reload in both Standard and Flexible schemas.
- `git diff --check` passed. API tests used synthetic responses and temporary
  databases. No live Terminal request, active mapping file, unit conversion,
  workbook rewrite or operational RFQ update was performed by this patch.

Live unit, timezone and economic-term verification still gate activation.
