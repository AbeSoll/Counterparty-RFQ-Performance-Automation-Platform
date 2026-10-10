# Pairwise metrics and outright-put audit

Audit scope: the four head-to-head metrics and the Flexible RFQ outright buy-put workflow. No Bloomberg identifiers or operational quote prices were fabricated.

## Requirement status

| Requirement | Before | Current status and code evidence |
| --- | --- | --- |
| Same-session, common exact structures | Supported | Product, delivery months, quantities, strikes and settlement terms remain in economic identity: `rfq_platform/domain/structures.py:202`. Flexible history supplies exact-key prices: `rfq_platform/application/flexible_history.py:144`. |
| Four head-to-head metrics | Partial: backend already supplied session win rate, mean and median; UI exposed win rate and coverage | Supported: matched structure count and full-precision decimal strings at `dashboard_metrics.py:250`; four mutually exclusive controls at `web/treasury_dashboard.js:1146` and `web/treasury_dashboard.js:1453`. |
| Evidence and readable structure ordering | Partial: timing and counts existed, but per-structure prices and source metadata were absent from pairwise details | Supported: source details at `rfq_platform/application/flexible_history.py:145`; prices, RFQ.T/RFQ.A and source references at `web/treasury_dashboard.js:1561`. Shared structures retain product identity and chronological/numeric grouping. |
| Explicit outright configuration | Missing: domain and storage required two strikes | Supported: one-strike product at `rfq_platform/domain/structures.py:221`; product selection at `web/index.html:392`; composer at `web/app.js:1723` and `web/app.js:1851`. No zero sold strike or synthetic spread width. |
| Outright parsing and manual approval | Partial: individual put prices could supplement spread legs, but were not a distinct requested product | Supported for explicit put statements and supported bought-leg tables; product-specific normalization at `rfq_platform/domain/structures.py:262`, parser at `rfq_platform/application/flexible_quotes.py:118`, approval at `rfq_platform/application/flexible_quotes.py:848`. Arbitrary ambiguous prose still requires manual review. |
| Storage, live/history analytics, pairwise, Excel | Missing for outright structures | Supported: nullable sold strike/width with product constraints at `rfq_platform/infrastructure/structure_storage.py:28`; product-aware live prices at `rfq_platform/application/flexible_comparison.py:102`; exact-key history at `rfq_platform/application/flexible_history.py:144`; Excel label at `rfq_platform/application/flexible_excel.py:223`. |
| Bloomberg outright benchmarks | Missing | Partial: reviewed manual benchmarks supported at `rfq_platform/application/flexible_benchmarks.py:224`. Direct API requires a separately verified outright mapping, which this task does not invent. Screen capture rejects uncalibrated outright requests at `rfq_platform/application/flexible_benchmarks.py:59`. Existing spread BOP mappings are never substituted. |

## Formula decisions

Following the executive's confirmed requirement, price differences use **A minus B**. A is the row counterparty; B is the column counterparty.

For each shared RFQ, calculate the mean of A's premium minus B's premium across common exact structures. Negative means A is cheaper; positive means A is more expensive. The UI uses “Price Difference” and maps negative to blue and positive to red. Existing `*_advantage` API keys retain their names for compatibility, but all their numeric and raw values use A minus B. Each pair explicitly reports `price_difference_convention: A_MINUS_B`.

* Cheaper Win Rate: session wins divided by wins plus losses plus ties. Ties remain in the denominator. One outcome per shared RFQ; tie tolerance is inclusive at 0.001 USD/bbl.
* Matched Quote Count: total common structures across eligible RFQs, measured as RFQ × structure observations. It is not a chat-message count, twice the shared count, or an independent statistical sample size.
* Median Price Difference: median of the RFQ-level means.
* Mean Price Difference: average of the RFQ-level means, with equal weight per RFQ. Larger baskets do not dominate.

Swapping A and B reverses mean/median signs, but does not change matched counts. No common structure yields no comparison, not a zero-percent win rate. A diagonal cell is not compared.

Mean and median do not determine the sign convention. CP-minus-Bloomberg also uses negative to mean cheaper than the reference. CP-minus-best is normally nonnegative, with zero indicating a best quote. These are different references, not inconsistent arithmetic. Session and structure wins still identify the cheaper counterparty; the subtraction reversal does not change win rates, ties, counts or prices.

Indicative quotes may arrive asynchronously. Neither the heatmap nor the evidence claims simultaneous executable prices. Arrival gaps use common structures with both recorded timestamps, never a difference between unrelated CP-level means. Arrival gaps intentionally remain B minus A: positive means B replied later. Price and arrival directions are explicitly labelled separately.

## Display and storage

Prices and advantages display two decimal places. Quote inputs retain exact source strings and expose all digits on focus. Display formatting does not alter source records, submitted decimals or backend arithmetic. Raw decimal advantage strings accompany numeric chart fields.

Outright premium represents the bought put only. Sell strike, sell leg and spread width are not applicable. Existing spread derivation and quoted-net mismatch semantics remain unchanged.

## Migration and rollback

Schema 10 permits null sold strike and width only for outright puts. Schema 9 structure rows are copied without rewriting snapshots, revision hashes, child evidence or seals. Migration creates and validates a SQLite backup before the table change. A failure rolls back the transaction; older readers reject schema 10.

Test startup also upgraded this checkout's local database. Backup: `data/migration-backups/schema-9-flexible-2e64d40856494afab6cee9dbac7b77c0.db`. A read-only comparison verified every data-table row against that backup; integrity checks returned `ok` and no foreign-key violations.

For rollback, stop all writers and preserve any newer schema-10 data before restoring a verified backup. Do not restore the old backup over subsequently entered outright quotes.

## Verification evidence

* Final full-suite run after the executive's price-sign change: **1,052 tests and 667 subtests passed**, 125.83 seconds. This includes the previous outright, precision, HTTP, migration and Excel regression tests.
* Latest focused regression run: **50 tests and 5 subtests passed**, including A-minus-B numeric/raw evidence, sign reversal, unchanged wins and arrival gaps, inclusive ties on both sides of 0.001 USD/bbl, and outright and Standard/Flexible comparison regressions.
* JavaScript syntax checks and `git diff --check` passed for the changed files.
* Headless Edge renderer fixtures passed after the final sign change at **1440×900** and **390×844**, in light and dark themes. Checks covered negative-blue and positive-red cells and the matching gradient, all four toggles, one value per cell, no-overlap cells, keyboard evidence activation, chronological structure grouping, source/timestamp details and outright manual approval with exact submitted premium. No page or evidence horizontal overflow; no browser errors. Wide matrices intentionally keep an internal scroll region.
* The browser fixture is synthetic and does not establish live Bloomberg parity or a complete deployed application end-to-end result.
* Restart the backend and hard-refresh the browser together so cached old assets cannot apply the previous B-minus-A colour convention to the new API values. No quote-data migration is required for the price-sign change.

## Changed files

Backend: `dashboard_metrics.py`; application modules `bop_benchmarks.py`, `flexible_benchmarks.py`, `flexible_comparison.py`, `flexible_excel.py`, `flexible_history.py`, `flexible_quotes.py`, `structure_composer.py`; domain modules `structures.py`, `structure_snapshot.py`; infrastructure modules `schema.py`, `structure_storage.py`.

Frontend: `web/index.html`, `web/app.js`, `web/flexible_benchmarks.js`, `web/flexible_comparison.js`, `web/flexible_quotes.js`, `web/structure_sorting.js`, `web/styles.css`, `web/treasury_dashboard.js`.

Tests: `tests/test_pairwise_analytics.py`, `tests/test_pairwise_metrics_ui.py`, `tests/test_outright_put.py`, `tests/test_flexible_rfq_quote_http.py`, `tests/test_flexible_quote_ui.py`.

Limits: unverified Bloomberg outright automation remains unavailable; ambiguous source formats and unknown contractual terms require review. Original requested RFQ terms and the existing Standard/Flexible put-spread workflows remain authoritative.
