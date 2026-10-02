# Parser improvements — 2 October 2026

## Implemented behavior

The user confirmed that MLI's 1 October `tenor .../price` response supplies one net premium after the slash. That clarification is recorded in the expected-value fixture. It does not imply approval of every other value or original request scope in the collection.

- A row such as `cal27 .../3.78` following `87/80 p/s` now supplies net premium 3.78. Buy and sell leg prices remain absent. Quote time stays 16:37:47 when a later message supplies swap refs at 16:52:22.
- The rule requires an explicit p/s strike header, a resolvable tenor, and exactly one price after the placeholder slash. Two-sided prices, trailing bid labels, absent strike headers, and unrequested strikes are not treated as this confirmed format.
- The Standard table fallback retains slash-separated strikes, detects protection width regardless of buy/sell column order, and excludes multi-tenor prose from the single-row table strategy.
- The inline reference parser now splits comma-separated tenor blocks before attaching swap refs and premiums. MS's explicit `offer` label is retained as Offer.
- Economically equivalent interpretations with different provenance are recorded in `provenance_disagreements`. Actual quote conflicts continue to require review. Existing duplicate reconciliation rules remain in place.
- The corpus CLI discovers `.md` and `.txt` files, including uppercase extensions and explicit TXT selections.

Parser versions are Standard `2.2.1` and Flexible `exact-quotes-v6` so newly parsed evidence identifies these rules.

## Results on the real collections

The audit runner exercised all 75 response blocks across six files again using the same diagnostic scopes as the original audit.

| Check | Before | After |
| --- | ---: | ---: |
| Standard named response blocks | 42 | 42 |
| Standard blocks with interpretation errors | 15 | 0 |
| Flexible matched candidates | 460 | 460 |
| Flexible candidates with a usable net price | 454 | 460 |
| MLI 1 October supplied net prices | 0 | 6 |

The anonymous August block remains unattributed. Missing swap refs, absent correction timestamps, arithmetic mismatch flags, and partial quoting remain visible. Price availability is not automatic approval or a measured probability of correctness.

## Generated tests

The new regression module checks TXT inventory, explicit slash strikes, reversed strike columns, per-tenor inline references, provenance-only differences, real price conflicts, and all 42 named August responses.

Generated invariants exercise 19 tenors (12 months, four quarters, two halves, and Cal), three strike pairs, six column permutations, three whitespace separators, and forward/reverse row ordering with case variation. The 36 generated tables each contain 57 structures. Every mapping and exact decimal premium is checked against its generated expected value. Negative cases ensure slash ambiguity and unsupported strike mappings are not silently accepted.

These deterministic generated cases run with the existing test dependencies. They cover specific invariants; future formats still need real source examples and reviewed expected values.

## Applying the change

Verification completed: the full repository run (`python -m pytest -q`) passed **952 tests and 528 subtests** in 238.66 seconds. The focused new/affected gate passed 33 tests and 89 subtests. `git diff --check` found no whitespace errors. An explicit `--files 1-Oct.txt` CLI run returned all seven counterparties. No browser testing was required for these backend and audit-tool changes.

Restart the backend to load the updated parser. Previously saved or approved quotes are not automatically reparsed. Reparse the MLI source in its RFQ, review the six premiums and associated structures, then approve through the existing workflow.

Expected MLI premiums, in Q1 / 2H / Cal order:

- 87/80: 3.01 / 3.91 / 3.78 USD/bbl.
- 72/62: 1.49 / 2.92 / 2.43 USD/bbl.

## Remaining collection work

Keep the original FO request together with each response. Record independently reviewed expected fields and clarify genuinely missing values with the team. Current fixture sign-off remains scoped to the user's MLI price-meaning clarification. Further model integration should depend on measured remaining failures and separately approved requirements.
