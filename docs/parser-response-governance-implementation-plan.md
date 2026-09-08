# Counterparty Parser Response Governance — Implementation Plan

**Status:** Proposed implementation plan  
**Scope:** Counterparty response parsing, tenor/band filtering, duplicate handling, synthetic tenor handling, approval governance, and downstream analytics safety.  
**Business context:** GCEM · Crude Oil Brent APO Put Spread  
**Last reviewed:** 9 September 2026

## 1. Objective

Make the parser safe and auditable when a counterparty response contains:

- more tenors than the active RFQ configuration;
- fewer tenors than the active RFQ configuration;
- duplicate tenor/band rows;
- conflicting repeated values;
- explicit quarterly averages;
- automatically derived quarterly averages;
- implicit strike layouts such as `Swap ref +5 OTM +10 OTM`;
- additional or unsupported protection widths;
- ambiguous tenor or year labels.

The parser must accept only the active RFQ structures into approval and analytics, while retaining every original response and every excluded interpretation for audit.

## 2. Recommended policy

| Response condition | Parser status | Approval behaviour | Analytics behaviour |
|---|---|---|---|
| Active, direct, complete, valid quote | `accepted_direct` | Ready if no other warning exists | Eligible subject to benchmark/strike matching |
| Active quote derived from explicit layout convention | `accepted_derived` | Review acknowledgement required | Exclude from strict direct comparison until approved policy allows it |
| Active quote generated from monthly constituents | `accepted_synthetic` | Review acknowledgement required | Keep separate from direct quote ranking |
| Valid tenor/band not selected in RFQ | `out_of_scope` | Never approve into active RFQ | Exclude from all active RFQ metrics; retain as evidence |
| Active structure not received | `missing_active` | Review required | Missing, never zero |
| Same key and same economic values | `duplicate_identical` | Consolidate; informational notice | Count once |
| Same key but different economic values | `duplicate_conflict` | Block affected key until resolved | Exclude affected key |
| Ambiguous tenor, year, band, or layout | `ambiguous` | Block or require explicit user resolution | Exclude until resolved |
| Financially invalid value | `invalid` | Block | Exclude |

## 3. Important key-space rule

The active RFQ must be represented by an explicit set of keys:

```text
tenor|band
```

For example:

```text
Jan27|-7
Jan27|-10
Feb27|-7
Feb27|-10
Mar27|-7
Mar27|-10
Q127|-7
Q127|-10
```

All parser decisions must be made against this active key set. A valid row outside this set is not a parser failure; it is a valid response that is out of scope for the current RFQ.

## 4. Phase 0 — Freeze the data contract

### Tasks

1. Define the canonical response status values listed above.
2. Define the canonical evidence fields:

   ```text
   tenor
   band
   premium
   atm_strike
   lower_strike
   swap_ref
   quote_type
   source_line
   source_strategy
   strike_source
   derived_from
   occurrence_index
   ```

3. Keep `raw_text` immutable and preserve the original parser output.
4. Define `active_keys` as the only approval and active analytics key space.
5. Make all new fields optional when reading legacy stored sessions.

### Acceptance criteria

- Existing sessions can still load.
- Existing approved quotes remain readable.
- Active quote count is based on active keys, never raw parsed row count.

## 5. Phase 1 — Separate extraction from classification

### Current risk

The current parser audits parsed rows and places out-of-scope rows into the invalid bucket. This safely prevents them from entering analytics, but it lowers confidence and presents a valid extra tenor as a semantic error.

### Implementation

Refactor the audit result into separate collections:

```python
{
    "accepted": [...],
    "out_of_scope": [...],
    "invalid": [...],
    "duplicates_identical": [...],
    "duplicate_conflicts": [...],
    "ambiguous": [...],
}
```

The parser should extract broadly first. Classification against `ParseContext.expected_keys` happens afterwards.

### Behaviour change

An extra valid tenor such as `Apr27` should:

- be excluded from the active quote list;
- be stored under `diagnostics.out_of_scope_quotes`;
- produce an informational message;
- not reduce parser confidence;
- not force review when all active structures are valid.

## 6. Phase 2 — Duplicate tenor/band governance

### Identical duplicate

For the following response:

```text
Feb-27 81.46 2.64 4.58
Feb-27 81.46 2.64 4.58
```

the parser creates two economic keys:

```text
Feb27|-7
Feb27|-10
```

The result must retain one value per key and record the duplicate occurrences.

Identical duplicates are informational and must not reduce confidence.

### Conflicting duplicate

For example:

```text
Feb27|-7 = 2.64
Feb27|-7 = 2.65
```

the parser must not choose the first or last row silently. It must:

- preserve both occurrences;
- mark the key as `duplicate_conflict`;
- exclude the key from active analytics;
- require review or explicit revision selection.

### Revision handling

If a response clearly states `updated`, `revised`, or `final`, the system may select the latest explicit revision, but it must retain the previous value and revision reason. If no revision order is available, the key remains in conflict.

### Additional safeguard

Duplicate equivalence must consider more than numeric values. It should also consider:

- quote type (`Indic`, `Bid`, `Offer`, `Final`);
- source strategy;
- revision or timestamp where available.

Two rows with the same numbers but different quote semantics must not be silently treated as identical without review.

## 7. Phase 3 — MS implicit strike layout

The MS response format may be:

```text
Swap ref +5 OTM +10 OTM
Jan-27 82.61 2.66 4.61
Feb-27 81.46 2.64 4.58
```

The parser currently uses a universal table fallback and derives the lower strikes from the configured widths. This is useful, but the provenance must be explicit.

### Required fields

```text
strike_source = derived_from_configured_width
structure_source = header_column_mapping
requires_review = true
```

### Recommended approval treatment

- Accept the premium rows into the review table.
- Display a `Derived strike` badge.
- Require acknowledgement before approval.
- Do not classify the row as fully direct evidence.
- Do not include it in strict benchmark comparison unless the MS format convention is approved as an official source rule.

If the business confirms that `Swap ref` is always the ATM strike for this MS format, that convention should be stored as a versioned parser rule and tested explicitly.

## 8. Phase 4 — Missing tenor and quarterly synthesis

### Direct quarterly quote wins

If the counterparty provides direct `Q127`, keep it as the direct quarterly quote. Do not overwrite it with an average of Jan, Feb, and Mar.

### Synthetic quarterly quote

If `Q127` is absent and all three monthly rows exist for the same band:

```text
Q127 = average(Jan27, Feb27, Mar27)
```

The generated row must be marked:

```text
is_synthetic = true
quote_type = Avg (Jan-Feb-Mar)
derived_from = [Jan27|band, Feb27|band, Mar27|band]
```

If one constituent month is missing, do not synthesize Q1.

### Explicit CP average

If the raw response says `Q1 average`, `Q1 implied`, or equivalent, mark the CP-provided row as synthetic/derived even if it appears as a direct Q1 row.

### Domain control

An arithmetic monthly average is an indicative proxy, not necessarily a true quarterly option valuation. A future implementation may support equal-month, volume-weighted, or approved treasury weighting, but the method must be explicit and versioned.

## 9. Phase 5 — Protection-band and tenor normalisation

### Protection band

The configured width must remain the source of truth. For example:

```text
ATM 80.00 / lower 73.00 = 7 wide
ATM 80.00 / lower 70.00 = 10 wide
```

Do not silently map an 8-wide quote to a 7-wide quote. If a width can match more than one configured band within tolerance, classify it as ambiguous.

Tolerance should handle normal CP rounding, not convert one economic width into another.

### Tenor

Normalise aliases such as:

```text
Q1'27
Q1-27
Q127
1Q27
Jan27-Mar27
```

However, a bare `Jan` or `Q1` must be rejected as ambiguous when more than one active year could match.

## 10. Phase 6 — Approval and parser UI

The parser result should expose four clear sections:

1. `Accepted Active Quotes`
2. `Synthetic / Derived Quotes`
3. `Out-of-Scope Quotes`
4. `Needs Review`

### Example summary

```text
8 active structures captured
2 identical duplicate occurrences consolidated
2 out-of-scope structures ignored
0 conflicting structures
```

The approval button must use only accepted active quotes. Out-of-scope rows must never be added to the active RFQ by the approval request.

### Review messages

Use different severity levels:

- Information: identical duplicate, out-of-scope valid tenor.
- Warning: synthetic quote, derived strike, partial response.
- Error: conflicting duplicate, invalid numeric value, ambiguous tenor, invalid width.

## 11. Phase 7 — Analytics protection

Downstream analytics must consume classified records rather than raw parser rows.

### Official comparable pricing

Use only rows that are:

- active;
- direct or explicitly approved under the source policy;
- positive premium;
- benchmark available;
- upper/lower strikes matched;
- not conflicting;
- not out-of-scope.

### Synthetic and derived data

Display them separately with clear labels. Do not blend them into direct quote ranking without an explicit policy switch.

### Coverage

Coverage denominator is the active RFQ key count. Extra CP rows must not inflate coverage above 100%.

## 12. Phase 8 — Test plan

### Unit tests

Add tests for:

- extra month tenor is out-of-scope and excluded from active quotes;
- extra quarter tenor is out-of-scope and excluded from active quotes;
- extra protection band is out-of-scope and excluded;
- identical duplicate rows collapse once;
- one duplicate line with two bands records two duplicate keys;
- conflicting duplicate values exclude only the affected key;
- identical numeric values with different quote types are not silently conflated;
- direct Q1 takes precedence over synthetic Q1;
- Q1 synthesis requires all three monthly constituents for the same band;
- explicit CP-labelled Q1 average is synthetic;
- MS implicit strike layout records derived-strike provenance;
- ambiguous bare tenor with multiple active years is rejected;
- ambiguous width does not auto-map;
- out-of-scope rows do not lower confidence;
- missing active rows remain missing and are not converted to zero.

### API tests

Test `/api/parse` and `/api/approve` for:

- accepted rows only;
- server-side protection against adding an out-of-scope row during approval;
- review acknowledgement for synthetic/derived/conflicting cases;
- stale parse draft and RFQ revision protection;
- diagnostics and raw text preservation.

### Browser tests

Verify that the parser screen shows:

- accepted active rows;
- duplicate summary;
- out-of-scope rows;
- synthetic/derived badges;
- correct review state;
- no extra tenor in the saved active session;
- no console errors.

### Regression

Run the complete project test suite after each phase. Existing parser, explicit-pair, dynamic-band, analytics, and workbook tests must continue to pass.

## 13. Non-functional requirements

- Raw response must remain immutable.
- Parsing must be deterministic for the same input and RFQ configuration.
- No extra tenor may affect ranking, response coverage, or benchmark comparison.
- No conflicting quote may be silently overwritten.
- All derived values require provenance.
- Legacy sessions must remain readable.
- Parser diagnostics must be exportable for audit.
- New classification must not materially slow the local-first parser workflow.

## 14. Recommended implementation order

```text
Phase 0  Data contract and statuses
   ↓
Phase 1  Extraction/classification separation
   ↓
Phase 2  Duplicate and revision handling
   ↓
Phase 3  MS implicit strike provenance
   ↓
Phase 4  Missing tenor and Q1 synthesis governance
   ↓
Phase 5  Normalisation and ambiguity controls
   ↓
Phase 6  Parser UI and approval gate
   ↓
Phase 7  Analytics filtering
   ↓
Phase 8  Full regression and browser verification
```

## 15. Definition of done

### Mixed band headers within a response

The adaptive table parser now reads width headers in message order. Each header
sets the premium column order for its following rows; headers may contain one,
two, or more distinct widths, including decimal widths. For example:

```text
Swap ref +7 OTM +10 OTM
Jan-27 82 2.7 4.6
Swap ref +10 OTM +5 OTM
Feb-27 81 4.5 2.5
Swap ref +8 OTM
Mar-27 80 3.8
```

Feb's first premium belongs to width 10, and its second to width 5. RFQ
configuration still controls acceptance through exact tenor-band pairs; it
does not relabel the counterparty's columns. A tenor-labelled header such as
`Jan-27: +7 OTM +10 OTM` applies only to that tenor. Repeat the tenor on data
rows. The next header replaces the previous column mapping. A header is not
applied retrospectively to earlier rows.

The table strategy skips rows whose premium count differs from the header or
whose reference is absent, and skips duplicate width columns because their
meaning is ambiguous. Other parser strategies still undergo the factory's
normal candidate audit. Lower strikes calculated from a single reference
retain derived-strike provenance and the existing review requirement. Supported
header markers here are `OTM` and `wide`; arbitrary prose or inline header/data
combinations are not a guaranteed input format.

Regression coverage: `tests/test_parser_mixed_band_blocks.py` exercises mixed
headers through the factory, reversed columns, three widths, a single width,
explicit RFQ pair filtering, duplicate consolidation and tenor header scope.

Implementation is complete when:

1. Extra valid tenor/band rows are visibly classified as out-of-scope and do not block a complete active response.
2. Identical duplicates are consolidated without double counting or confidence penalty.
3. Conflicting duplicates cannot be approved silently.
4. Missing and synthetic quarterly values are clearly distinguished.
5. MS implicit strikes have visible provenance and an approved review policy.
6. Active coverage, ranking, and dashboard analytics use only the configured RFQ key set.
7. Raw response evidence and parser diagnostics remain available.
8. Unit, API, and browser tests cover the new response cases.
