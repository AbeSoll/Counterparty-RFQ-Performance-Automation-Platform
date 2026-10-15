# Calculation regression checklist

- [ ] ATM and Flexible selected-RFQ Overview/table/chart/KPI agree before formatting.
- [ ] Historical pooled means, selected RFQs/date range/structures and hidden CP filters recompute correctly.
- [ ] Box Plot median, linear quartiles, whiskers, exact fence boundaries and missing/nonfinite samples.
- [ ] Pairwise common structures only; wins/ties denominators; exact mean/median; actual arrival gaps across distinct requests and midnight.
- [ ] Missing quote clocks, partial timing, legacy response fallback and fractional seconds.
- [ ] ATM strike eligibility, exact self-difference and stable unrounded financial ranks.
- [ ] Package eligibility, official scores, duplicate/unrequested rows and coverage bounds.
- [ ] Parser and Bloomberg source workflows regressions; do not run live capture.
- [ ] Overall/ISDA/Non-ISDA filters, error/empty states, navigation and browser refresh.
- [ ] Synthetic exports and controlled Live Summary/template preservation.
- [ ] Full regression suite in disposable databases; no publishing or external internet.
- [ ] Desktop/mobile, light/dark synthetic browser verification.
- [ ] Original production source snapshot fingerprints unchanged.
- [ ] Approved restart, correct Operator database, version, localhost binding and active RFQ preserved.
