# Treasury analytics implementation

The Executive Analytics tab contains Current RFQ, Package Analysis, and Historical
Performance modes. Current RFQ compares one tenor and one width. Package Analysis
aggregates explicitly comparable structures while keeping monthly/quarterly and
USD5/USD10 sections separate. Historical Performance supports both one structure
and combined monthly/quarterly scopes. The existing session selector chooses the
daily RFQ; historical date filters read active SQLite revisions in the selected
interval and do not change sessions.

## Terminology

Use ATM put spread — USD5/bbl wide (or the configured width). The purchased upper
put is ATM-based; the sold lower put is below it. Premium means net spread premium.
Preserve OTM in original counterparty evidence and parser aliases: it can correctly
describe the lower leg. No approved response does not establish an explicit pass.

## Comparison policy

Select one tenor and width. Display all approved quotes, including calculated
quotes, with strikes and references. Include only positive, directly quoted
premiums with matching positive upper/lower Bloomberg strikes in pricing charts.
Matching strikes is a necessary check, not confirmation that all pricing conventions
or valuation times coincide. These remain indicative comparisons, not execution savings.

Historical differences are computed per matched quote, then averaged equally per
RFQ for a selected tenor and width. Combined history first averages comparable
structures within each RFQ, then averages those RFQ results equally across the
period. Missing observations are not zero. Calculated quarterly quotes are excluded.
The mean retains Decimal precision until presentation. Response counts do not claim
invitation-based participation. Median and nearest-rank P90 use available response
timestamps, including midnight rollover.

## Presentation

Two purposeful charts per view, four compact cards, exact-value tables, visible
scope, accessible labelled filters, responsive stacking, light/dark themes and
explicit loading, missing-data and request-error states. Package Analysis adds a
structure-coverage matrix. Method and data-quality details, calculation version,
and visible CSV export are available beside the result. Values use USD/bbl and
response durations use minutes. This approved design supersedes the older dashboard
skill's rigid four-chart layout and ambiguous whole-structure OTM labels.

## Verification

Run `python -m pytest tests -q` (restrict discovery to project tests; scratch contains
third-party dependency tests). Browser verification uses the local web app.
Restart the Python server after backend changes; asset versions refresh the frontend.
