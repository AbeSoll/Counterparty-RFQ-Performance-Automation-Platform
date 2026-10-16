# Calculation regression checklist

- [x] ATM and Flexible selected-RFQ Overview/table/chart/KPI agree before formatting.
- [x] Historical pooled means, selected RFQs/date range/structures and hidden CP filters recompute correctly.
- [x] Box Plot median, linear quartiles, whiskers, exact fence boundaries and missing/nonfinite samples.
- [x] Pairwise common structures only; wins/ties denominators; exact mean/median; actual arrival gaps across distinct requests and midnight.
- [x] Missing quote clocks, partial timing, legacy response fallback and fractional seconds.
- [x] ATM strike eligibility, exact self-difference and stable unrounded financial ranks.
- [x] Package eligibility, official scores, duplicate/unrequested rows and coverage bounds.
- [x] Parser and Bloomberg source workflows regression tests; live capture not performed.
- [x] Overall/ISDA/Non-ISDA filters, error/empty states, navigation and browser refresh regression tests.
- [x] Synthetic exports and controlled Live Summary/template preservation.
- [x] Full regression suite in disposable databases; no publishing or external internet: 1,242 tests and 713 subtests passed.
- [x] Desktop/mobile, light/dark synthetic browser verification.
- [x] User-approved local count/hash verification: all 40 original source snapshots unchanged.
- [x] Approved activation, correct Operator database, matching 2026.10.16.1 assets, localhost-only binding and active RFQ 20261009-02.

Completed 16 October 2026. See `SYSTEM_AUDIT_REPORT.md` for evidence and verification limits. No claim of universal bug-free operation or security/compliance certification.
