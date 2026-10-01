# Parser reference examples

`contract-corpus.json` describes synthetic examples. `1-oct-expected.json`
contains hand-checked extraction expectations from the user-supplied collection
in `data/rfq-data-collection/1-Oct.txt`. Neither file is approved operational RFQ
data. No Front Office signoff is recorded.

The 1 October collection contains two diagnostic baskets: three periods and two
strike pairs for Natixis/MLI/MSCG/CIMB/SCB; four periods and four pairs for BNPP/JPM.
These are test scopes inferred from response headers. A live parser always needs
the actual session request; responses cannot define or expand that request.

The expected values are independent test inputs. They are never supplied to the
parser, which receives only the original response text and the request scope.
Tests compare exact decimal values, structure identity, swap references and
message clocks, rather than accepting a successful quote count alone.

Specific 1 October semantics:

- Natixis's explicit `2.9 instead` supersedes the earlier `1.43` for Q1 87/80.
  Both observations remain in source evidence. No correction clock was supplied.
- MLI's `.../3.78` is an unlabelled slash-side price, not an established net or
  leg premium. The parser shows the value for review and leaves Net empty.
  FO must confirm the meaning and enter the appropriate value before approval.
- MLI's later swap list binds only to identical, unique tenor orders in the
  preceding shorthand groups. Its clock does not replace the original quote clock.
- SCB's tenor and swap apply to priced spreads on the same prose line.
- BNPP supplies leg premiums; calculated net is retained separately from a
  CP-supplied net. JPM supplies net premiums without leg breakdowns or swaps.

`audit_flexible_responses` reports structural coverage, price-ready structure
count, review-only candidates and corrections. Coverage is not a probability
that the price is correct; every extracted quote still requires FO approval.

Add new collections with a source file and separate hand-checked expectations.
Include negative cases such as missing tenors, unresolved slash meanings,
changed column orders and repeated conflicting messages. Keep newer collection
days as unseen regression cases before adding rules for their formats.

Run the collection gate with:

```powershell
python -B -m unittest discover -s tests -p "test_flexible_rfq_1_oct.py" -v
python -B -m unittest discover -s tests -p "test_flexible_rfq_contextual_responses.py" -v
```

For disposable QA copies, `scripts/run_isolated_qa.py --response-corpus` includes
both Markdown and text collections. Without this option, the optional real-data
corpus test skips; synthetic contextual regression tests still run.
