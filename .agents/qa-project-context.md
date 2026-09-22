# RFQ QA context

## Product
Internal Front Office RFQ Performance System. Critical journeys: create/select RFQ;
parse/review/approve quotes; review/save Bloomberg benchmarks; compare quotes;
review historical analytics; change CP category/status without rewriting history;
export Excel; restore snapshots and operate in read-only Viewer mode.

## Tech Stack
Python standard-library HTTP server, vanilla JavaScript/CSS, raw SQLite with custom
versioned migrations, openpyxl, Windows desktop Bloomberg automation. Localhost:8080
is the normal user endpoint. OneDrive carries snapshots, not concurrent live DB writes.

## Test Stack
Python unittest tests and pytest functions under tests/test_*.py. Node executes JS
assertions and syntax checks. No committed browser E2E configuration detected.
QA runner installs pytest in a temporary environment; actual versions are in its logs.

## CI/CD
No tracked GitHub Actions workflow detected during 22 September 2026 inspection.
Release gating and cadence have not been confirmed.

## Environments
QA uses a disposable source copy and temporary SQLite/JSON/output directories.
Exclude operational data, UAT snapshots, local environment settings and calibration.
Use synthetic fixtures; no actual Bloomberg cursor movements or OneDrive publishing.
Corporate-device policy and live Terminal behavior require separate attended UAT.

## Quality Goals
For this audit: execute all discoverable tests, record every failure/skip, zero writes
to operational data, and zero unexplained high-impact findings before release sign-off.
Coverage is measured as a baseline, not an agreed target. Flake rate is unmeasured.

## Risk Areas
Scores are audit prioritization estimates, not measured incident frequencies.

| Area | Impact (1–5) | Likelihood (1–5) | Score | Business impact |
|---|---:|---:|---:|---|
| Analytics and quote validation | 5 | 4 | 20 | Incorrect comparison/ranking |
| Revision and CP category history | 5 | 3 | 15 | Historical evidence changed |
| Viewer, snapshot and operator boundaries | 5 | 3 | 15 | Unauthorized writes or lost work |
| Bloomberg result provenance | 5 | 3 | 15 | Wrong RFQ or partial values saved |
| Desktop launcher | 3 | 3 | 9 | Duplicate startup or deployment confusion |

## Team
User is the project developer working with Front Office. Formal QA headcount,
dev-to-QA ratio and ownership are unconfirmed; no invented staffing assumptions.

## Conventions
Preserve existing tests and classify failures before changing expectations. Prefer
temporary per-test databases and real local HTTP requests. Mock external desktop
automation only. Browser assertions should use roles/labels or stable element IDs.
Do not run maintenance cleanup, mutate operational sessions, or stop existing servers.
