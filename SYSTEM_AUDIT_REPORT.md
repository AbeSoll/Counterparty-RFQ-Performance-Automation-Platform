# Calculation integrity audit — completed 16 October 2026

Scope: the user-authorised ATM/Flexible calculation remediation across Executive Analytics, shared ranking engines, cumulative reporting and exports. This is not a security/compliance certification or a deployment redesign. The previous skill's report references were absent from this checkout; this document records the verified current findings.

## Priority and verified findings

| ID | Confirmed issue | Severity | Owner | Status |
|---|---|---|---|---|
| EA01 | Pairwise subtracts response durations instead of actual arrivals when requests differ | High | Shared dashboard | Fixed / verified |
| EA02 | Missing quote clocks inherit another response and inflate timing counts | High | ATM/Flexible timing | Fixed / verified |
| EA03 | ATM best-price pool can include different contractual strikes | High | ATM engine/dashboard | Fixed / verified |
| EA04 | Daily tables/KPIs consume rounded values and may select the wrong CP | High | Executive UI | Fixed / verified |
| EA05 | Float quartile/fence arithmetic can create a false outlier | Medium | Shared distribution | Fixed / verified |
| EA06 | Distribution values are rounded before final presentation | Medium | Shared distribution | Fixed / verified |
| EA07 | Fractional seconds are truncated before ranking/statistics | Medium | Shared timing | Fixed / verified |
| EA08 | Historical/package sorting and package averages consume rounded values | Medium | Backend/UI | Fixed / verified |
| EA09 | Flexible package eligibility/ranking can disagree with official scores | High | Flexible backend | Fixed / verified |
| EA10 | ATM best-price float round-trip can create nonzero self-difference | Medium | ATM engine | Fixed / verified |
| EA11 | Historical mean performance remains RFQ-weighted rather than the approved pooled observation basis | Medium | Historical backend | Implemented / verified |

Synthetic reproductions, not confidential quotations: daily raw delta .00496 displays .01 after intermediate rounding; Box Plot [.00,.01,.02,.04,.085] incorrectly calls .085 an outlier; arrivals 10:10 and 10:11 after requests 10:00 and 10:09 give +480s instead of -60s. Previous focused tests passed 151 cases and 18 subtests but did not cover these boundaries.

## Remediation constraints

Preserve immutable RFQ snapshots, prices, swap references, timestamps, session dates, CP classifications, parser behavior and controlled Excel templates. Keep R4 pillar weights and Pairwise one-outcome-per-shared-RFQ semantics. Historical mean performance will use pooled original eligible deltas; RFQ trend points, distribution sample basis and Pairwise remain explicitly labelled statistical views. Round only at display boundaries. Missing evidence is not zero and must not be manufactured.

## Evidence and verification

Completed verification:

- Final complete isolated suite: **1,242 passed; 713 subtests passed; 0 failures** (151.85 seconds). Disposable SQLite databases and synthetic templates were used; publishing was disabled. Existing parser, Bloomberg adapter, import/export and controlled Live Summary contracts passed.
- New focused proofs: `tests/test_atm_calculation_integrity.py`, `tests/test_flexible_calculation_integrity.py`, `tests/test_executive_calculation_integrity.py` and `tests/test_executive_calculation_integrity_ui.py`. Tests cover raw sorting, exact self-deltas, pooled means, exact quartile fence boundaries, partial/invalid clocks, fractional seconds, distinct requests, midnight, package eligibility and original-value frontend/CSV rendering.
- Both schemas' synthetic browser views passed at 1440px and 390px in light/dark themes: cumulative selection and display, selected RFQ, historical Overview, Distribution and Pairwise navigation/evidence; no page errors or page-level horizontal overflow. External requests were blocked. Artifacts: `outputs/qa-tmp/cumulative-precision-xRjpIB/`.
- JavaScript syntax checks and `git diff --check` passed. Financial ordering does not consume display-rounded prices; prices display two decimals and response tables display HH:MM:SS. R4 weights and established tie policies remain intact.
- User-approved local integrity check: all **40 active source snapshots** retained the exact same before/after SHA-256 fingerprint, `b72405ea9865e0aa16f4e24e9c2d9ec2d53f5c61d33e8c0e0f1784f1c15db612`. No quotation values were printed, uploaded, re-imported or changed by this work.
- Approved activation completed: Operator server **2026.10.16.1**, PID 23492 at verification, bound only to **127.0.0.1:8080**, existing AppData database, publishing disabled, active RFQ **20261009-02**. Static frontend version/cache references match the backend. The server had already been stopped before activation; no unrelated process was terminated.

Boundary: this proves the audited calculation paths and regression contracts, not universal absence of bugs or security/compliance certification. No live Bloomberg cursor capture was performed. Production record-by-record price reconciliation was not repeated: the separately approved production inspection was limited to local counts/hashes. No external network, production import, dependency installation or credential inspection was performed.
