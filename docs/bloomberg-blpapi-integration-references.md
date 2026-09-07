# Bloomberg BLPAPI integration references and recommendation

Researched: 7 September 2026. Scope: public reference implementations and a review of this project's existing connector. No live Bloomberg connection or valuation parity test was performed.

Implementation update, 8 September 2026: the adapter, diagnostics, review/save workflow and provenance support described below are now implemented. See [the setup and operating guide](bloomberg-integration-setup.md). Live Terminal field mapping and valuation parity remain unverified; the research findings below describe the original starting point.

## Recommended direction

Use the official Python BLPAPI package through a small adapter owned by this project. Strengthen the existing `BloombergBOPExtractor` rather than introduce a second backend stack. Start with the application and Bloomberg Terminal on the same Windows PC; Bloomberg's Desktop API architecture uses local Terminal connectivity. A shared server deployment needs a separate assessment of the applicable Bloomberg access arrangement. [Bloomberg developer guide](https://data.bloomberglp.com/professional/sites/4/blpapi-developers-guide-2.54.pdf)

Proposed flow:

```text
RFQ browser UI -> Python backend -> Bloomberg client adapter -> BLPAPI
                                                               |
                                              Local Bloomberg Terminal

Returned values -> validation and preview -> save benchmark revision
                                         -> existing analysis and reporting
```

The immediate objective is reliable, traceable benchmark retrieval for the commodity structures we already evaluate. Historical curves and streaming can follow once the saved-deal valuation path is verified.

## GitHub shortlist

| Repository | Relevant capabilities | Recommendation for this project |
| --- | --- | --- |
| [msitt/blpapi-python](https://github.com/msitt/blpapi-python) | SDK source and examples covering requests, overrides, fields, subscriptions and entitlements. This is a third-party-hosted repository, not the Bloomberg GitHub organization. | First reference for the transport adapter. Install the vendor package through Bloomberg's official distribution. Respect its Bloomberg SDK license when using source. |
| [xbbg-org/xbbg](https://github.com/xbbg-org/xbbg) | High-level Python market-data workflows, including reference and historical data, intraday data and streaming. Current mainline uses a Rust engine; the older pure-Python implementation is a separate release line. Apache-2.0. | Evaluate for future curves and research workflows. Its wider capabilities and packaging deserve a pilot before making it a core dependency. |
| [matthewgilbert/blp](https://github.com/matthewgilbert/blp) | Python wrapper separating session management, event parsing and result aggregation. Apache-2.0. | Useful architecture reference for separating Bloomberg transport from our commodity valuation mapping. |
| [ArturSepp/BloombergFetch](https://github.com/ArturSepp/BloombergFetch) | Pandas-oriented Desktop API requests, futures/volatility research examples and a Terminal diagnostic script. The maintainer labels it Beta; streaming is outside its stated scope. MIT. | Useful diagnostics and commodity research examples. Validate before adopting as a production dependency. |
| [matthewgilbert/pdblp](https://github.com/matthewgilbert/pdblp) | Earlier pandas interface. The maintainer says it is superseded by `blp` and no longer actively developed. | Legacy reference only; do not select for a new core integration. |
| [bloomberg/blpapi-http](https://github.com/bloomberg/blpapi-http) | Bloomberg-owned HTTP wrapper around BLPAPI. GitHub marks the repository archived since November 2017. | Architectural reading only; not a suitable new production gateway. |

These repositories illustrate data access; their presence does not establish API support for our exact saved OVML/BOP commodity structures.

### Examples to study first

The [SDK demo directory](https://github.com/msitt/blpapi-python/tree/master/examples/demoapps) describes these examples:

- [RequestResponseExample.py](https://github.com/msitt/blpapi-python/blob/master/examples/demoapps/RequestResponseExample.py): request/response access, including reference data.
- [ApiFieldsExample.py](https://github.com/msitt/blpapi-python/blob/master/examples/demoapps/ApiFieldsExample.py): field search and metadata discovery.
- [MultipleRequestsOverrideExample.py](https://github.com/msitt/blpapi-python/blob/master/examples/demoapps/MultipleRequestsOverrideExample.py): request overrides and response correlation.

BloombergFetch also provides [diagnose_terminal.py](https://github.com/ArturSepp/BloombergFetch/blob/main/examples/diagnose_terminal.py) as a practical diagnostic reference. Its offline examples use synthetic data and cannot prove that our Terminal connection works.

Use the current [Bloomberg API Library installation instructions](https://professional.bloomberg.com/support/api-library/) and [official SDK documentation](https://bloomberg.github.io/blpapi-docs/) as the authority for SDK setup and semantics.

## Current project findings

The repository already contains an initial integration in `bbg_extractor.py`:

- Optional `blpapi` import, a connection check, and local host/port settings (`127.0.0.1:8194`).
- A `//blp/refdata` `ReferenceDataRequest` for BOP identifiers.
- Requested fields including `FXOPT_PREMIUM`, `FXOPT_FORWARD`, `FXOPT_STRIKE` and valuation time.
- Clipboard/text parsing as a fallback.

`web_app.py` exposes connection and extraction routes. `bbg_ovml_bot.py` separately automates Terminal interaction; a market-data wrapper is not evidence that these screen-based deal-creation steps can be replaced by API calls.

The current extractor needs these corrections before its output can be trusted operationally:

1. Verify the security suffix and exact field/override mapping for saved commodity deals. Automatically appending `Comdty` and requesting `FXOPT_*` fields are assumptions in the code.
2. Add an overall request deadline. The current `nextEvent(5000)` limits one event wait, while the surrounding loop can continue indefinitely.
3. Handle top-level response errors, request/session failure events and field exceptions explicitly; always stop sessions in `finally`.
4. Preserve missing values. The current strike/forward substitutions and derived lower strike need explicit financial validation and provenance.
5. Separate valuation time from retrieval time. The current fallback to the local clock can make a missing valuation timestamp appear current.
6. Return meaningful partial/failure results and preserve diagnostics through the web route. A connected session alone does not prove field availability or access.

## Sequential implementation plan

Each phase below is proposed, not completed by this research.

### Phase 1: Prove data availability

- On an entitled Terminal PC, confirm SDK/session/service connectivity with one known commodity security and a simple reference-data request.
- Discover and test the full identifier, fields and overrides for one known saved BOP deal. Use field metadata, Terminal `FLDS`/`WAPI` resources and Bloomberg support where necessary. These Terminal resources are also described in the [blp documentation](https://matthewgilbert.github.io/blp/quickstart.html).
- Record the expected premium units, currency, notional basis, averaging period, strikes and valuation timestamp/timezone. Compare with the exact same Terminal valuation state.
- Verify whether deal creation/save has a supported API path separately from retrieval.

Acceptance: a documented field map and successful comparison against a known commodity deal. A futures `PX_LAST` query alone is only a connectivity check, not proof of an APO spread benchmark.

### Phase 2: Harden the Bloomberg adapter

- Separate session/request handling from domain interpretation.
- Implement deadlines, response correlation, partial responses, error classification and reliable cleanup.
- Keep source identifiers, field names, overrides, raw values and retrieval/valuation timestamps available for audit.
- Mark missing or derived values explicitly; never silently substitute a different measure.
- Keep slow Bloomberg requests from blocking unrelated application actions.

Acceptance: meaningful automated coverage of timeouts, session failure, field errors, partial responses, missing values and valid zero values. The app remains responsive when Bloomberg is unavailable.

### Phase 3: Integrate review and saved revisions

- Present connection status, requested structures, returned values and errors in the existing benchmark workflow.
- Require a review/save action to create the benchmark revision used for analysis.
- Keep previous report revisions tied to their saved values when newer Bloomberg data is fetched.
- Store canonical timestamps with timezone information; display dates consistently as `DD/MM/YYYY` using the existing date-format helper.

Acceptance: fetching does not silently change historical results; saved benchmarks have sufficient provenance to reproduce the comparison.

### Phase 4: Terminal parity and operating checks

- Compare a small representative set of tenors and bands with Terminal valuations using agreed precision and units.
- Exercise disconnected Terminal, unavailable fields, stale values and partial failures.
- Record deployment prerequisites and the supported local operating procedure.

Acceptance: live comparison evidence and predictable user-visible failures. Only then consider broader historical data, subscriptions or a shared deployment.

## Unresolved point

The public references reviewed did not establish that our exact OVML/BOP commodity premium, forward and strike fields are available through the current request. This remains a Terminal-side verification task. No wrapper can resolve an unsupported field or missing data access by itself.
