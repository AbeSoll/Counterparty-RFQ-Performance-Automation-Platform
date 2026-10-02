# RFQ parser corpus audit — 2 October 2026

This document records the pre-fix audit. The user subsequently confirmed the MLI single slash price as net premium and authorized implementation. See `parser-corpus-improvements-2026-10-02.md` for the resulting behavior and verification. The original counts below are retained as the baseline.

## Outcome and scope

Audit-only phase completed. No product algorithm, approvals, database records, or frontend were changed. Existing Excel-related working-tree edits were preserved.

The current parser is deterministic: rules, context, headers, layouts, and validation. Collecting responses does not train it automatically. This audit does not establish a probability of correctness or certify fitness for execution.

Standard parser version: `2.2.0`. Flexible parser version: `exact-quotes-v5`. Per-response source hashes, counts, warnings, and source lines are recorded in `parser-corpus-audit-2026-10-02.json` alongside this report.

## Corpus covered

| Source in data/rfq-data-collection | Response blocks | Diagnostic scope | Result |
| --- | ---: | --- | --- |
| 6-Aug.md | 15 | Standard ATM | 120 candidates; 4 response blocks have interpretation warnings |
| 11-Aug.md | 15 | Standard ATM | 120 candidates; 5 response blocks have interpretation warnings |
| 24-Aug.md | 13 | Standard ATM | 96 candidates from 12 named blocks; 1 anonymous sender cannot be attributed; 6 named blocks have interpretation warnings |
| 23-Sept.md | 12 | Flexible, 16 structures | 192 matched, price-ready candidates; 3 arithmetic mismatches |
| 24-Sept.md | 13 | Flexible, 16 structures | 206 matched, price-ready candidates; 30 arithmetic mismatches; ENGIE supplied 14 structures |
| 1-Oct.txt | 7 | Flexible, 19-structure union | 62 matched candidates; 56 price-ready; 2 arithmetic mismatches |

Total: 75 response blocks, 74 with named senders. Standard named blocks yield 336 candidates: 308 classified direct, 24 derived, 4 synthetic. These are parser classifications, not independently verified field-level accuracy scores. Synthetic and derived values must not be presented as CP-supplied direct observations.

Flexible totals: 460 matched candidates, 454 price-ready. No mapped conflicts, ambiguous mappings, or out-of-scope candidates were reported against the diagnostic scopes. This is coverage evidence, not proof that every value is correct.

## Findings

### 1. Standard alternative strategies generate avoidable review warnings

Fifteen Standard response blocks report `Conflicting parser interpretations require review`.

- Nine blocks differ only in provenance/classification fields among candidate interpretations: CIMB, NATIXIS, SUMITOMO on 6 August; CIMB, NATIXIS, SCBB on 11 August; CIMB, SCB, Natixis on 24 August. The compared premium, swap ref, upper strike, and lower strike agree. This distinction should be investigated before changing warning severity; provenance still matters.
- Six blocks contain economic-value disagreement or internal conflicts in alternative strategies: MS on 6 August; BNP and MACQ on 11 August; MACQ, BNPP, ANZ on 24 August. The selected strategy is CP-specific in these inspected cases; an incorrect alternative does not prove the selected quote is incorrect.
- Concrete ANZ example, 24 August: source `jan27 82.50/77.50 & 72.50 2.63 & 4.52`. The selected ANZ strategy reads upper 82.50, lower 77.50, net 2.63. The alternative dynamic-table strategy incorrectly takes 72.50 as upper/swap reference, then derives lower 67.50. The source contains strikes, not an explicitly labelled swap ref; even the selected swap-ref assumption needs confirmation from the original FO request.
- Concrete MS example, 6 August: alternative dynamic-table candidates contain swap/upper `127.0`, demonstrating that a tenor token can be misread as a price in that alternative path. Candidate conflicts are recorded rather than silently certified as correct.
- BNP/MACQ alternatives can assign premiums for different protection bands to the same tenor/band key. Preserve the review warning until regression cases prove a narrower interpretation rule.

Recommended next patch: isolate these alternatives, add field-level regressions, and distinguish provenance-only differences from materially different values. Do not remove all conflict protection globally.

### 2. MLI 1 October remains genuinely ambiguous

All six MLI structures map to requested strikes/tenors, but their slash-separated prices are unlabelled. They are not price-ready. Obtain FO/dealer clarification: bid/offer, legs, or another convention? Do not guess, choose a side automatically, or rank these as a verified net.

### 3. Missing source information must remain missing

- One 24 August block has no identifiable sender. Do not infer identity from collection order.
- Sixteen BNP and sixteen JPM 1 October quotes lack swap refs in the supplied source. Do not manufacture 32 missing refs.
- One Natixis correction on 1 October lacks its own timestamp. Keep its correction history; do not assert a precise correction time from an earlier message without explicit attribution.
- Partial baskets on 1 October are legitimate: five CPs supplied six structures, BNP/JPM sixteen, while the union contains nineteen. Missing coverage against this union is not automatically a parser failure.

### 4. Arithmetic disagreement is an audit flag, not permission to rewrite CP net

Thirty-five Flexible candidates have supplied net different from Buy minus Sell: 3 on 23 September, 30 on 24 September, 2 on 1 October.

Examples for MSCG on 1 October: 2H 72/62 supplies 2.90 while 5.71 minus 2.82 is 2.89; 2H 87/80 supplies 3.82 while 12.75 minus 8.94 is 3.81. Preserve the original CP net and flag the discrepancy. Counts alone do not identify whether the cause is rounding, transcription, or a dealer revision.

### 5. Existing audit CLI excludes TXT collections

`scripts/audit_rfq_corpus.py` discovers only `*.md`. Its underlying response reader supports TXT, but the CLI misses `1-Oct.txt`, even when explicitly named. This audit bypassed that discovery limitation using the existing reader directly, covering all six files.

Recommended next patch: support both extensions with a regression proving the full corpus inventory. No CLI code was changed during this audit.

## Verification performed

- Flexible focused gate: `test_flexible_rfq_23_sept.py`, `test_flexible_rfq_24_sept.py`, `test_flexible_rfq_1_oct.py`, `test_flexible_rfq_contextual_responses.py`, `test_flexible_rfq_parser.py`: **41 passed, 81 subtests passed**.
- Standard/corpus contract gate: `test_rfq_response_corpus.py`, `test_cp_parsers.py`, `test_parser_contract.py`, `test_parser_mixed_band_blocks.py`, `test_qa_parser_matrix.py`, `test_normalizer.py`, `test_tenor_presets.py`: **53 passed, 2 subtests passed**.
- Total across these two gates: **94 tests and 83 subtests passed**. No failures. The full repository suite and browser UI were not rerun for this read-only parser audit.
- All real response blocks were separately exercised through the current parsers; known-sender Standard interpretations were inspected for economic versus provenance disagreements.

## Limits of this evidence

The original FO request and independently signed expected values were not available for every collection. September scope came from existing test fixtures. The 1 October nineteen-structure scope is an inferred union of response headers. Standard scope used configured Jan/Feb/Mar/Q1 and widths 5/10. Diagnostic blast time was 16:00:00 for timestamp dating only: this audit does not certify responsiveness or Excel latency calculations.

The 1 October expected fixture explicitly records no FO sign-off. Existing tests verify selected source values and negative cases, not an independent gold label for every field of every response. Real collections also do not exercise all month/Q2/Q3/Q4/custom schedule permutations. Therefore no claim of 100% accuracy, learning, or exhaustive future-format coverage is justified.

## Recommended next phases

1. Obtain FO clarification for MLI slash prices and original request context; define reviewed expected fields per response: sender, tenor/schedule, strikes, supplied net, legs, swap ref, clock, and corrections. Missing data should be explicitly labelled missing.
2. Apply narrowly scoped fixes to Standard strategy arbitration and TXT audit discovery, with regression cases for all fifteen warnings. Preserve CP net and uncertainty safeguards.
3. Add property-based and mutation tests for tenor combinations, header order, whitespace, sparse tables, corrections, and conflicting clocks. Properties should test invariants and safe rejection, not pretend generated data proves real-market accuracy.
4. Consider model-assisted extraction only if measured, reviewed failures justify it. Any model output remains a candidate subject to exact request mapping, arithmetic checks, source evidence, and human approval; never autonomous execution.

Stop after this audit phase. No training, parser rewrite, or feature expansion was performed.
