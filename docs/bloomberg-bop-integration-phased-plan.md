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

Expand only after the two-leg check passes. Retrieve every required delivery
month and distinguish independently settled monthly strips from directly priced
whole-period options. For a confirmed monthly-strip basis, calculate
`sum(monthly_quantity × monthly_premium) / sum(monthly_quantity)` using all
required months. Equal quantities reduce this to an arithmetic mean. Do not
exclude valid zero premiums or silently average an incomplete schedule.

Keep source/mapping failures visible per structure and preserve existing
Standard/Flexible manual entry, screen capture, analytics and Excel exports.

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
laptop. Phase 3 monthly aggregation is not implemented in this change; a mapped
whole-period BOP must already represent that exact economic schedule.
