# Calculation remediation backlog

See `SYSTEM_AUDIT_REPORT.md` for scope, reproduced findings and verification evidence. Completed 16 October 2026; final full suite and approved local activation passed.

| ID | Type | Severity | Proposed fix | Status |
|---|---|---|---|---|
| EA01 | Confirmed bug | High | Actual matched arrival A minus B; retain precision | Fixed / verified |
| EA02 | Confirmed bug | High | ATM/Flexible quote-specific clocks; a legacy response fallback counts at most once | Fixed / verified |
| EA03 | Confirmed bug | High | Compatible strike pool; peer comparison independent of BBG price availability | Fixed / verified |
| EA04 | Confirmed bug | High | Original values and backend winners in every display | Fixed / verified |
| EA05–06 | Confirmed bugs | Medium | Decimal quartiles/fences; no output quantisation | Fixed / verified |
| EA07 | Confirmed bug | Medium | Exact durations until final display | Fixed / verified |
| EA08 | Confirmed bug | Medium | Exact sorting and original package observations | Fixed / verified |
| EA09 | Confirmed bug | High | Canonical eligible package metrics and ranking | Fixed / verified |
| EA10 | Confirmed bug | Medium | Retain Decimal best price throughout calculations | Fixed / verified |
| EA11 | Approved consistency change | Medium | Pooled original historical means with truthful sample units | Implemented / verified |
