# Bloomberg BOP field discovery on the Terminal laptop

Updated: 9 September 2026.

The project can investigate field availability directly through the logged-in Terminal API. Contacting Bloomberg support is not a prerequisite for this investigation. The diagnostic produces local evidence; finding usable strikes, valuation time and deal terms still depends on what Bloomberg exposes for the saved deal and this account.

## Run one command

Update the project files on the corporate laptop, keep Terminal logged in, and use the same Python environment as the application. From the project directory:

```powershell
python bbg_diagnostics.py --discover BOP002GNQJH --leg BOP002GNQXF --leg BOP002GNQXG
```

These are the parent and possible leg IDs supplied in the testing transcript. The relationship between them has **not** been verified. To investigate only the parent, omit both `--leg` arguments. The configured market-sector suffix is appended to bare IDs; a complete identifier such as `"BOP002GNQJH Comdty"` keeps its existing suffix.

The command uses `config/bloomberg.json` if present, otherwise the built-in diagnostic defaults. An unverified mapping is allowed for discovery. A malformed configuration is rejected. Use `--config path/to/local-config.json` to select another configuration explicitly.

Progress appears in the terminal. A JSON summary prints the absolute `report_path`, catalogue completion, returned-value and field-error counts, requests with errors, and warning count. Full evidence is saved under:

```text
data/bloomberg-diagnostics/discovery-<UTC timestamp>.json
```

That directory is ignored by Git. Existing reports are never overwritten. The command writes no RFQ rows, workbook data, approved benchmarks or configuration changes. Keep the report local: it includes saved-deal identifiers and returned Bloomberg values.

If the SDK is missing, the report records that failure and exits before catalogue requests. Install the optional SDK in the correct interpreter using the [setup guide](bloomberg-integration-setup.md). Reinstalling alone will not make an unsupported field available.

## What the diagnostic does

1. Requests the configured fields plus a small baseline (`NAME`, `SECURITY_DES`, `PX_LAST`, `FXOPT_PREMIUM`, `FXOPT_FORWARD`) from the parent and supplied securities. These seeds are investigation candidates, not an approved commodity mapping.
2. Searches `//blp/apiflds` for option strike, valuation time/date, leg, premium, forward and averaging fields. It retains up to 50 catalogue rows per search and records truncation and field errors.
3. Selects candidates across all searches, retrieves their metadata and available override definitions, and tests them through `//blp/refdata`. The default cap is 60 fields, including the baseline and configured fields. Selection order gives each search a turn so a broad strike search cannot consume every probe slot.
4. Retains raw values, bulk structures, field/security errors and partial replies. Every nonempty value remains `returned_unverified`. It never interprets a child price as a strike or automatically assigns a child to a parent leg.

The default overall API time budget is 120 seconds. The configured connection, service and per-request timeouts still apply. Partial evidence is saved when a request or the overall budget expires. This is a bounded search, not an exhaustive catalogue scan.

## Read the report

| Entry | Meaning |
| --- | --- |
| `baseline` | Initial values and errors for the known/configured fields. Available even when later discovery fails. |
| `catalogue_searches` | Search terms and returned metadata, including truncation, errors and completion state. |
| `field_metadata` | Definitions, datatypes, documentation and overrides returned for selected fields. |
| `probe_fields` / `unprobed_candidates` | Fields tested and remaining candidates omitted under the cap. |
| `probe` | Parsed reference-data response from the candidate request. Source values are retained, and `error_details` preserves returned Bloomberg error objects including codes and sources. |
| `observations` | Per-security, per-field statuses and values. Zero is retained as a value; missing, empty and failed fields are distinct. |
| `scan_finished` | Every diagnostic request received a final response. That response may contain field or security errors. |
| `catalogue_complete` | Search requests completed without recorded errors or local truncation. This does not mean every potentially relevant field was searched. |
| `mapping_verified` / `ready_to_save` | Always `false`. Discovery never approves a benchmark. |
| `leg_relationship` | Supplied leg relationships remain unverified; parent-only discovery does not claim to identify its constituents. |

Exit code `0` means the scan finished, including scans that received rejected candidate fields. Exit code `2` means invalid input, configuration problems, missing final responses or report-writing failure. Inspect the report before interpreting any values. If the report cannot be written, evidence is printed to stdout instead.

Each request has its own retrieval timestamp. Separate reference requests can describe different valuation states. Retrieval time and report generation time are **not** the source valuation time of the deal.

## Narrow a search or inspect a candidate

Search field descriptions directly:

```powershell
python bbg_diagnostics.py --search-fields "option strike"
```

Read definitions for particular candidates:

```powershell
python bbg_diagnostics.py --field-info FXOPT_PREMIUM --field-info FXOPT_STRIKE
```

Run a narrower investigation with a larger probe cap and time budget:

```powershell
python bbg_diagnostics.py --discover BOP002GNQJH --search "commodity option strike" --search "option valuation" --max-fields 80 --budget-seconds 180
```

Repeated `--search` arguments replace the default searches. `--field MNEMONIC` adds a candidate, and `--override FIELD=VALUE` supplies an override when its meaning has been established. Explicit CLI overrides replace the configured override dictionary. Metadata is retained for review; override values are not guessed. Use `--output path/to/new-report.json` to choose a new report file.

## What is established from the supplied test

The raw response in `bbg-testing-prompt.txt` shows the bare parent ID failing and `BOP002GNQJH Comdty` returning `PX_LAST`. Other field results are described by Copilot in the transcript, without the corresponding complete raw attachments: `FXOPT_STRIKE` was reported as not applicable to reference data, and `FXOPT_VALUATION_TIME` as invalid. The new report is intended to collect the evidence directly.

The child `PX_LAST` values mentioned in that transcript are prices, not strike evidence. A forward is also not proof of a saved upper strike. Parent or leg price differences cannot establish the missing strikes, premium basis, averaging period or source valuation time.

Before configuring a discovered field, compare it with the same saved Terminal valuation: actual upper/lower strikes, the intended USD5/bbl or USD10/bbl width, premium in USD/bbl, maturity/averaging terms, and source date/time. A parent labelled as a diagonal spread needs confirmation that it matches the intended RFQ structure. Do not choose a `-5` row for a confirmed USD10/bbl strike width.

If the required values exist only on separate leg securities, this report alone does not make the current one-security-per-structure extractor complete. A subsequent adapter change must explicitly establish the parent/leg relationship, field sources and common valuation context. If catalogue searches return no usable fields, that does not prove the information is unavailable through every Bloomberg service; the relevant service, request overrides or Terminal export path would need further investigation.

## API references and implementation boundary

Bloomberg documents field search and metadata requests in the [BLPAPI Developer Guide, section 7.6 and appendix A.3](https://data.bloomberglp.com/professional/sites/4/blpapi-developers-guide-2.54.pdf). The [Bloomberg-owned HTTP API guide](https://github.com/bloomberg/blpapi-http/blob/develop/doc/http-api-guide.md#api-field-service) also illustrates `fieldData` and `fieldInfo` metadata. Its archived HTTP wrapper is reference material only; the project calls the installed Python SDK directly.

`bbg_client.py` owns SDK requests, correlation handling and deadlines. `rfq_platform/application/benchmark_discovery.py` orchestrates discovery through a provider protocol without depending on the SDK, HTTP, SQLite or Excel. `bbg_diagnostics.py` supplies the CLI and local report output. The existing preview, explicit review and benchmark-save workflow remains the point where validated data becomes operational.

No live Terminal validation has been performed on the development workstation. Automated tests use simulated SDK responses to check contracts, evidence handling and failure behavior; they cannot establish live field entitlement or saved-deal valuation parity.
