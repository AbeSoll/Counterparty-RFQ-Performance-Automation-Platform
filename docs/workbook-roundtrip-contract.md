# Workbook round-trip contract

The original workbook at the repository root is the layout authority:

`FY2027 PCHP CP P&R Analysis.xlsx`

The application database remains the operational source of truth. Excel is an
import/export artifact and a review surface. A sync writes a separate working
copy under `data/workbooks/` by default, or the path in
`RFQ_MASTER_WORKBOOK_PATH`. The original reference and immutable uploaded
sources are never sync destinations.

## Value mapping

The writer owns only the cells that represent imported RFQ inputs:

- `C`: Excel date serial
- `E`: tenor label
- `H`: Bloomberg upper/lower strike pair
- `I/J/K`: Bloomberg premium, swap reference and valuation time
- `L`: counterparty identifier
- `M/N/O`: CP initial premium, final premium and ATM swap reference
- `P/Q/R`: quote type, RFQ sent time and CP arrival time

Dates, prices and times are stored as typed OOXML values. A time is an Excel
day fraction using the workbook date system, with the existing cell style left
untouched. A fully dated timestamp retains its calendar date. A clock-only
arrival that is earlier than the sent clock is treated as a next-day rollover
and remains reviewable in the import provenance.

## Strike policy

The original layout has two different concepts:

- `H` is the Bloomberg benchmark strike pair.
- `O` is the CP ATM/Swap reference.

The importer derives CP lower strike only when the source header explicitly
labels `O` as `ATM`. It uses `lower = ATM + negative band`. It never copies
Bloomberg strikes into a CP quote. A generic workbook without that labelled
header keeps CP strikes missing and requires review.

Quarterly cells that are formula-backed remain formulas. A stored three-decimal
legacy cache is retained when it is within the workbook's rounding tolerance;
Excel recalculates the formula from the monthly legs on open. Larger conflicts
are rejected instead of silently overwriting a formula.

## Write safety

Every export is staged to a temporary workbook, package-validated, and then
atomically published. Sync also takes a same-directory lock, checks that the
source did not change while it was being processed, and stores a timestamped
backup before replacing an existing working workbook. Failed operations leave
the destination unchanged.

The writer patches XML cells surgically. It does not rebuild styles,
shared-string tables, drawings, merges, column widths, validations or formulas
outside the owned inputs. Formula result caches are invalidated only for
updated calculated cells so Excel can recalculate them.

## Scope and review boundaries

The current template supports eight structures and fifteen counterparties per
RFQ block. An RFQ exceeding that bounded layout is rejected with an explicit
message; it is not truncated. The importer records synthetic/averaged quotes
separately from direct quotes, and direct-price analytics continue to require
comparable strikes.

The root workbook contains legacy `#REF!` content in its existing Live Summary
area. The round-trip writer does not invent replacement values for it. This is
a pre-existing workbook defect and should be repaired as a separately reviewed
summary redesign, not hidden during data import/export.
