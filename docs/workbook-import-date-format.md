# Workbook import date consistency

Verified on 7 September 2026.

## Cause

The import page used `new Date(timestamp).toLocaleString()` without specifying a locale or timezone. This made upload timestamps, preview expiry and batch/rollback history depend on the browser's regional settings. US settings produced MM/DD/YYYY, while the dashboard's RFQ date labels used explicit DD/MM/YYYY formatting. This was a presentation inconsistency, not evidence that stored RFQ dates had been converted to US order.

## Change

- Shared `web/date_format.js` formats calendar dates as DD/MM/YYYY and timestamps as DD/MM/YYYY HH:mm:ss MYT, explicitly using `en-GB` and `Asia/Kuala_Lumpur`.
- Import source history, preview expiry, candidate dates, RFQ sent/arrival times, benchmarks, target choices, date comparisons and rollback history use the shared formatter. Revision-history timestamps use it too.
- An explicit `@rfq_date` correction accepts DD/MM/YYYY and validates actual calendar dates. Existing ISO YYYY-MM-DD corrections remain compatible. Corrections are normalized to ISO for storage and comparisons.
- Raw workbook evidence, filenames, session IDs and API/database date representations retain their original or canonical values. Display formatting does not rewrite source files.
- Uploaded numeric text such as `06/09/2026` remains subject to the existing ambiguity safeguard when day and month cannot be distinguished. The operator can confirm 6 September using `@rfq_date = 06/09/2026`; the parser does not silently choose a different business date.

## Verification

- Added five tests in `tests/test_import_dates.py`, covering US/French/UK host locales, different host timezones, Malaysia midnight/year rollover, leap dates, missing values, date comparisons, DD/MM/YYYY correction persistence and ISO compatibility.
- Full isolated-copy suite: **179 unittest tests passed in 22.602 seconds**.
- JavaScript syntax checks passed for the formatter, import page and dashboard scripts.
- Browser checks verified source/batch/rollback timestamps, preview expiry, an explicit DD/MM/YYYY correction and the resulting RFQ/benchmark/arrival dates.
- Application and tests ran in a temporary project copy. The existing local changes to the master workbook were preserved.
