# Calculation architecture — scoped handover

The local Python HTTP application (`web_app.py`) serves `web/index.html` and browser modules. `session_manager.py` loads immutable active SQLite revision snapshots; SQLite remains the operational source of truth. Export code creates workbook artifacts without changing controlled templates.

ATM calculations: `analytics_engine.py` supplies daily/cumulative ranking; `dashboard_metrics.py` supplies selected-RFQ, historical, package, distribution and Pairwise metrics. Flexible calculations: `rfq_platform/application/flexible_comparison.py` and `flexible_history.py`, with economic terms in `rfq_platform/domain/structures.py`. `rfq_platform/domain/time.py` owns actual date/time interpretation. `web/treasury_dashboard.js` renders Executive Analytics; `web/app.js` renders Live Comparison/Cumulative Summary.

Flow: stored source snapshot → CP/date/session/structure projection → eligible original quotes → exact per-structure delta and duration → explicitly defined aggregation/ranking → API values with raw evidence → display-only formatting. Bloomberg capture and parsing are upstream; this remediation does not run capture, import new production data or change deployment architecture.

Invariants: separate ATM/Flexible schemas; compare only compatible structures; preserve supplied quoted net; never compare time-to-respond as if it were an absolute quote arrival; no rounding before financial ordering; no invented timestamp or invitation data. Security, deployment and infrastructure compliance require independent review.
