# Calculation architecture — scoped handover

The local Python HTTP application (`web_app.py`) serves `web/index.html` and browser modules. `session_manager.py` loads immutable active SQLite revision snapshots; SQLite remains the operational source of truth. Export code creates workbook artifacts without changing controlled templates.

ATM calculations: `analytics_engine.py` supplies daily/cumulative ranking; `dashboard_metrics.py` supplies selected-RFQ, historical, package, distribution and Pairwise metrics. Flexible calculations: `rfq_platform/application/flexible_comparison.py` and `flexible_history.py`, with economic terms in `rfq_platform/domain/structures.py`. `rfq_platform/domain/time.py` owns actual date/time interpretation. `web/treasury_dashboard.js` renders Executive Analytics; `web/app.js` renders Live Comparison/Cumulative Summary.

Flow: stored source snapshot → CP/date/session/structure projection → eligible original quotes → exact per-structure delta and duration → explicitly defined aggregation/ranking → API values with raw evidence → display-only formatting. Bloomberg capture and parsing are upstream; this remediation does not run capture, import new production data or change deployment architecture.

Invariants: separate ATM/Flexible schemas; compare only compatible structures; preserve supplied quoted net; never compare time-to-respond as if it were an absolute quote arrival; no rounding before financial ordering; no invented timestamp or invitation data. Security, deployment and infrastructure compliance require independent review.

## Calculation bases after remediation

| View / value | Original inputs and denominator |
|---|---|
| Selected RFQ price difference | Original CP premium minus the eligible BBG premium or compatible peer minimum; missing reference stays unavailable |
| Historical and cumulative mean performance | Sum of original eligible quote differences divided by that metric's eligible quote count, not the mean of RFQ means |
| Historical trend / Box Plot | One mean per CP/RFQ; linear quartiles and observed whiskers within exact 1.5 IQR fences; small samples show individual points |
| Pairwise price | A minus B over common exact structures in the same RFQ; one mean and one outcome per shared RFQ; existing 0.001 USD/bbl tie policy preserved |
| Pairwise timing | Actual arrival A minus actual arrival B for common structures with both quote clocks; never subtract response latencies from different request times |
| Response time | Actual quote arrival minus its CP-specific request/refresh. Partial missing clocks stay missing; wholly untimed legacy responses count at most once in response averaging |
| Historical median / P90 response | Median and nearest-rank P90 of available RFQ mean response durations; not a pooled price mean or a confidence interval |
| Package scoring | Canonical eligible requested quotes and the existing R4 score; incomplete/missing observations do not become zero or inflate coverage |

Each metric has its own eligibility/count. Frozen panels, date/session selections, economic-term compatibility and hidden-CP filters apply before calculation. Original values determine financial ordering; two-decimal price and whole-second HH:MM:SS formatting are presentation boundaries, not calculation inputs. Chart coordinates are numeric representations, not sources for recomputing financial results.
