# Clean architecture boundary

The platform now uses a dependency direction that keeps commodity-hedging
policy independent from delivery and storage technology:

```text
HTTP / browser (web_app.py)
        ↓
application use cases (rfq_platform/application)
        ↓
domain policy and ports (rfq_platform/domain)
        ↑
adapters (Bloomberg, SQLite, workbook import/export)
```

The dependency arrows point inward. Domain policy does not know that the
application is served over HTTP, that sessions are stored in SQLite, or that
Bloomberg's optional native SDK is installed. The application receives those
capabilities through protocols in `domain/ports.py`.

The first migrated vertical slice is the benchmark workflow. The application
service owns the fetch/parse decision, one-request-at-a-time Bloomberg access,
source timestamp normalization, diagnostic handling, and revision-bound
preview creation. `web_app.py` retains only HTTP parsing, active-RFQ context
checks, and response serialization. A late Bloomberg result is rejected by the
controller's context recheck before a preview is written.

`rfq_platform/domain/rules.py`, `domain/time.py`, and `domain/benchmark.py` are
the canonical sources for counterparty policy, valuation-time policy, and
benchmark review/provenance validation. The former top-level modules
`business_rules.py`, `bbg_time.py`, and `bbg_review.py` are deliberately thin
compatibility facades so existing scripts and tests do not break during the
migration. Core modules now import the domain package directly.

The remaining top-level persistence and workbook modules are infrastructure
adapters awaiting migration one use case at a time. They are not imported by
the inner domain/application packages. `tests/test_architecture.py` parses the
inner layers with the Python AST and fails if an HTTP, SQLite, Excel, or
Bloomberg adapter is imported there. This makes the boundary reviewable in CI
and prevents accidental coupling as more workflows move behind ports.

## Rules for the next migrations

1. Add a domain value object or rule only when it has business meaning and no
   I/O dependency.
2. Add an application service for one user-visible use case. Pass repositories,
   clocks, gateways, and providers as ports.
3. Keep SQLite, Excel, BLPAPI, filesystem, and HTTP code in adapters.
4. Map application errors to HTTP status codes only in the presentation layer.
5. Preserve provenance, units, timezone, and valuation date through every
   adapter boundary; missing values remain explicit instead of being coerced
   into zero.

