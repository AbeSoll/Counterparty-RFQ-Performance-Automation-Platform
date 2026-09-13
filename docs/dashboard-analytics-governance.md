# Dashboard analytics: definitions and review guide

Updated 13 September 2026.

## Purpose

The dashboard describes indicative counterparty quotes. It does not establish
executed trades, realised savings, or a statistically adjusted best-execution
ranking. Benchmark-relative price differences remain subject to timing,
quote-side, size and contract-convention review. Rotation and non-response can
introduce selection bias even after subtracting the benchmark.

## Comparison contract

- Benchmark and best-quote comparisons require a positive direct CP premium,
  a positive benchmark premium, and matching upper and lower strikes for the
  selected explicit tenor-band pair. Synthetic values are excluded.
- Best means lowest quoted premium in this eligible cohort. If no eligible
  cohort exists, the result is unavailable; raw quotes remain available in
  Quoted Premium mode, without assigning a comparative winner.
- Pairwise comparisons use the same RFQ session and common eligible structures.
  Combined comparisons take the equal-weight mean of the pair's differences on
  their common structures, then give each shared RFQ equal weight. A CP quoting
  only January and another quoting only February have zero comparable overlap.
- The overall combined summary remains an equal-per-RFQ descriptive average of
  each CP's available eligible structures. Its basket may differ by CP; it is
  not the head-to-head result. Monthly and quarterly families and widths remain
  separate. No exposure-weighted hedge cost is inferred.
- Advantage = column CP delta minus row CP delta. Positive means the row CP is
  cheaper. This subtraction is valid because each matched structure shares the
  session benchmark.
- An absolute session-average advantage <= 0.001 USD/bbl is a tie. Decimal
  arithmetic is used before display rounding. Strict win rate = wins / all
  shared sessions, including ties. W + L + T must equal shared sessions.
- Quote evidence below the matrix lists session IDs, common structures and
  advantages. It can be opened with a mouse or keyboard.
- CPs with quotes but no overlaps remain selectable. Blank matrix cells mean
  no shared comparable structure, not a loss, decline or uninvited status.
- Invitation counts and response percentages are unavailable when invitation
  status is incomplete. Displayed-panel quote coverage is labelled separately.

## Distribution contract

Quantiles use linear interpolation on sorted observations. The five-number
summary is minimum, Q1, median, Q3 and maximum. IQR = Q3 - Q1. Outlier fences
are Q1 - 1.5 IQR and Q3 + 1.5 IQR; whiskers end at observed values inside those
fences. Outliers remain in the data, means and individual-point plot.

Outlier classification occurs before display rounding. Non-finite values are
excluded. For fewer than five observations the chart shows points and a median
marker. This is a product display policy, not a NIST sample-size requirement or
evidence of statistical confidence. Small samples and changing session mixes
limit conclusions about consistency.

## UI conventions

- Distribution has a full-width chart with numeric summary underneath.
- Matrix cells use a fixed pale-to-dark blue scale from 0 to 100 percent,
  independent of sample size. They show wins, losses, ties and n (shared sessions).
  A separate Small sample label marks n < 5; it is not a confidence threshold.
  The legend explains direction and reminds users that 0 percent may include
  ties. Text switches between black and white for contrast. Coverage colours
  represent counts, not confidence.
- CP selection, sticky matrix headers and scrolling preserve readable cells.
- View switches are native toggle buttons with pressed state and preserved
  keyboard focus. Canvas has a descriptive label and an accompanying table.
- Chart sizing observes its container and uses layout pixels to respect the
  application's CSS zoom. Trend defaults to four CPs; users can select more.
- ATM/ITM/OTM describe option moneyness. Below benchmark does not mean ITM.
  A missing quote is not a recorded decline. Existing skill wording that says
  otherwise should not be used as a financial definition.

## Verification and activation

Regression cases cover disjoint/partial baskets, exact common-structure evidence,
ties, isolated CPs, observed whiskers, constant samples, non-finite values,
different-strike best-price exclusions and unknown invitations.

Full repository test run on 13 September: 402 tests and 227 subtests passed,
using Python 3.14 and pytest with cache disabled. JavaScript syntax validation
also passed. Visual checks use a separate local server in read-only mode and a
SQLite backup, without restarting the user's operating server.

Browser verification covered 1366x768 and 720x900 layouts, light and dark
presentation, keyboard opening of pair evidence, and container resizing.
No JavaScript errors were recorded during those checks. This is targeted
interaction testing, not a certification of every accessibility requirement.

Restart the normal application to load Python changes, then hard refresh the
browser to load the versioned frontend assets. Refresh alone cannot reload the
running backend. No production-data migration is required.

## Boundaries still requiring operational data

The current eligibility rule is strike matching; it does not independently
certify quote simultaneity, firm validity, quote side, volume or all contract
terms. Those remain explicit review items. Model-adjusted CP effects,
confidence intervals, invitation scheduling and automated market-movement
adjustments are not implemented or claimed by this remediation.
