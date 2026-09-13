# Workbook pricing import and analytics eligibility

The workbook importer preserves the source file as evidence and creates normalized operational values for review and commit. These two representations can look different without changing the financial meaning:

- **Original XML value** is the exact cached value stored inside the `.xlsx` package. Formula caches can contain floating-point tails such as `2.5499999999999998`.
- **Normalized import value** removes only precision beyond Excel's 15-significant-digit numeric contract. A supplied value such as `2.45001` remains `2.45001`.
- Main preview and dashboard market values are displayed to three decimal places. Calculations continue to use the normalized stored value.

## Why Live Comparison can show a premium while Executive Analytics shows no delta

Live Comparison can display a direct CP premium even when that quote is not eligible for benchmark comparison. `Delta vs BBG` and `Delta vs Best` require all of the following:

1. a positive direct, non-synthetic CP premium;
2. a positive Bloomberg premium for the exact `tenor|band` pair;
3. supplied CP upper and lower strikes matching the Bloomberg strikes, allowing only negligible representation noise.

The importer does not copy Bloomberg strikes into a CP quote. If the workbook provides a CP ATM/swap reference that differs from the Bloomberg strike, the premium remains visible but the comparison status is `Different strikes; comparison excluded`.

## Executive Analytics modes

- **Quoted Premium** shows imported direct premiums without implying strike comparability or best execution.
- **Delta vs BBG** shows `CP premium - Bloomberg premium` only for eligible matched quotes.
- **Delta vs Best** shows the spread to the lowest eligible quote in the same RFQ and exact structure.

Counterparty colour indicators are stable across the dashboard. The CP name remains visible because colour is an identifier, not a financial outcome or eligibility signal.
