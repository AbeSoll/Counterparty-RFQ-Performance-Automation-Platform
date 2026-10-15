# Calculation integrity audit — 15 October 2026

Scope: the user-authorised ATM/Flexible calculation remediation across Executive Analytics, shared ranking engines, cumulative reporting and exports. This is not a security/compliance certification or a deployment redesign. The previous skill's report references were absent from this checkout; this document records the verified current findings.

## Priority and verified findings

| ID | Confirmed issue | Severity | Owner | Status |
|---|---|---|---|---|
| EA01 | Pairwise subtracts response durations instead of actual arrivals when requests differ | High | Shared dashboard | Not started |
| EA02 | Missing Flexible quote clocks inherit the first response and inflate timing counts | High | Flexible backend | Not started |
| EA03 | ATM best-price pool can include different contractual strikes | High | ATM engine | Not started |
| EA04 | Daily tables/KPIs consume rounded values and may select the wrong CP | High | Executive UI | Not started |
| EA05 | Float quartile/fence arithmetic can create a false outlier | Medium | Shared distribution | Not started |
| EA06 | Distribution values are rounded before final presentation | Medium | Shared distribution | Not started |
| EA07 | Fractional seconds are truncated before ranking/statistics | Medium | Shared timing | Not started |
| EA08 | Historical/package sorting and package averages consume rounded values | Medium | Backend/UI | Not started |
| EA09 | Flexible package eligibility/ranking can disagree with official scores | High | Flexible backend | Not started |
| EA10 | ATM best-price float round-trip can create nonzero self-difference | Medium | ATM engine | Not started |
| EA11 | Historical mean performance remains RFQ-weighted rather than the approved pooled observation basis | Medium | Historical backend | Not started |

Synthetic reproductions, not confidential quotations: daily raw delta .00496 displays .01 after intermediate rounding; Box Plot [.00,.01,.02,.04,.085] incorrectly calls .085 an outlier; arrivals 10:10 and 10:11 after requests 10:00 and 10:09 give +480s instead of -60s. Previous focused tests passed 151 cases and 18 subtests but did not cover these boundaries.

## Remediation constraints

Preserve immutable RFQ snapshots, prices, swap references, timestamps, session dates, CP classifications, parser behavior and controlled Excel templates. Keep R4 pillar weights and Pairwise one-outcome-per-shared-RFQ semantics. Historical mean performance will use pooled original eligible deltas; RFQ trend points, distribution sample basis and Pairwise remain explicitly labelled statistical views. Round only at display boundaries. Missing evidence is not zero and must not be manufactured.

## Evidence and verification

Implementation and final results will be recorded only after focused regression, full isolated regression, synthetic browser checks, read-only source-snapshot integrity verification and approved server activation. External network, production imports, publishing, dependency installation and credential inspection are outside this work.
