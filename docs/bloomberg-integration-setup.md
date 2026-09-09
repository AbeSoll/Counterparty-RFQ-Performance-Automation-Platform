# Bloomberg integration: setup and operating guide

Updated: 9 September 2026.

The application now supports bounded Bloomberg Desktop API retrieval, configurable BOP field mappings, a reviewable preview, and an explicit benchmark save into the existing immutable revision workflow. Pasted OVML data remains a separate input method.

The integration code is implemented. Live validation against the desk's saved OVML/BOP deals is still required: the example field map is diagnostic configuration, not a confirmed commodity valuation mapping.

## 1. Install on the Terminal workstation

Use the same Python environment that starts `web_app.py`, on the PC with the entitled Bloomberg Terminal session. In the project directory:

```powershell
python -m pip install -r requirements.txt
python -m pip install -r requirements-bloomberg.txt
python bbg_diagnostics.py --status
```

The optional requirements file uses [Bloomberg's official Python package distribution](https://professional.bloomberg.com/support/api-library/). The application uses local Desktop API connectivity at `127.0.0.1:8194`; a successful session/service check does not prove entitlement to every security or field.

If the app reports SDK unavailable after installation, check that the `python` used for installation is the same interpreter used to launch the app. Restart the server after installing the SDK.

## 2. Verify and configure the BOP fields

Copy `config/bloomberg.example.json` to `config/bloomberg.json`. The local file is ignored by Git. Alternatively, set `RFQ_BLOOMBERG_CONFIG` to a local JSON path; for the diagnostic CLI, pass `--config` explicitly or set the process environment variable.

Use the exact security identity and available fields shown by the Terminal's field/developer resources. For the saved BOP field failures from the corporate laptop, start with the [self-service field discovery guide](bloomberg-field-discovery.md). The new diagnostic searches Bloomberg's field catalogue, retrieves definitions and probes candidates on supplied securities; it does not change the active mapping.

| Setting | Required interpretation |
| --- | --- |
| `security_suffix` | Confirm the security's market sector; use an empty string when supplying complete identifiers. Existing recognized suffixes are retained. |
| `field_map.premium` | Net premium of the intended spread, confirmed in USD/bbl. |
| `field_map.atm_strike` | Actual upper strike of the intended structure. |
| `field_map.lower_strike` | Actual lower strike; the adapter does not infer it from the forward. |
| `field_map.swap_ref` | The applicable forward/swap reference, retained separately from the strike. |
| `field_map.valuation_at` | Source valuation datetime, or source time when paired with a source date field. |
| `field_map.valuation_date` | Optional source date field, required when the time field contains only a clock reading. Leave empty if the timestamp already includes its date. |
| `overrides` | Exact Bloomberg request overrides established during field validation. |
| `premium_unit` | Set to `USD/bbl` only after checking the returned premium basis. Automatic unit conversion is not implemented. |
| `valuation_timezone` | Valid IANA timezone, such as `Asia/Kuala_Lumpur` or `America/New_York`, or an explicit UTC offset. |
| `verified` / `verification_note` | Set to `true` only after a Terminal comparison, with a note identifying the checked structures, units, fields and valuation state. This is operator attestation, not automatic Bloomberg certification. |

The sample `FXOPT_*` fields and `Comdty` suffix are assumptions retained for investigation. The lower-strike field is deliberately blank. No public reference reviewed establishes that these defaults describe our exact commodity deals.

First test simple connectivity with a security and field available to your account, for example:

```powershell
python bbg_diagnostics.py --security "CO1 Comdty" --field PX_LAST
```

This tests market-data access only; a futures price is not an option-spread benchmark. Then use `--security` with the complete BOP identifier and repeat `--field` for the fields being investigated. `--override FIELD=VALUE` can be repeated when required.

After configuring the verified map, request one real structure, replacing the example identifier:

```powershell
python bbg_diagnostics.py --config config/bloomberg.json --bop "Jan27|-5=BOP_REPLACE_WITH_REAL_ID Comdty"
```

The CLI prints JSON and never saves RFQ data. `--discover` also saves a local evidence report. Exit code `0` means the selected diagnostic succeeded; `2` means a configuration, connection, request or readiness issue remains. A successful `--status` checks connectivity; `--bop` additionally requires complete validated values. For `--discover`, success means every diagnostic request received a final response, which can include rejected fields; it does not mean a valid mapping was found.

## 3. Fetch, review and save

1. Select the correct RFQ date and structures in the dashboard.
2. Enter each BOP identifier in its matching row. For bulk entry, paste IDs, select **Parse pasted text**, review the assignments, and select **Apply ID mapping**. Assignment clears the mapped rows' draft prices and times so old values cannot appear under new IDs.
3. Select **Fetch from Terminal**. Review the returned structures, values, source time and diagnostics. Fetching does not change saved benchmarks.
4. Select **I reviewed these values — apply to draft** when the complete preview is ready. Unverified mappings, missing data and failed requests cannot be applied as API benchmarks.
5. Select **Save Benchmark**. The server validates the final values and saves a revision with source evidence. Manual edits retain the original evidence and are identified separately. The existing Excel synchronization follows the save.

Changing the RFQ or its revision invalidates an old preview. Editing the table while a request is running causes its late response to be discarded. Previews expire after 15 minutes; fetch and review again if a preview has expired.

**Restore saved values** discards the browser's benchmark draft without creating a new revision.

## 4. Paste data when Terminal retrieval is unavailable

Choose **Parse pasted text** explicitly. API failures do not silently switch to pasted values.

Tab-separated table columns must be in this order:

```text
Tenor  Band  Upper strike  Lower strike  Premium  Swap reference  Valuation time  BOP ID
```

Empty cells keep their positions and remain missing. Use complete rows for the selected RFQ structures. A single-row RFQ is supported. Bare IDs do not supply prices or a valuation timestamp.

Manual and pasted clock-only times use MYT on the selected RFQ date. Slash dates use `DD/MM/YYYY`; full ISO timestamps with offsets are also accepted. API clock-only times require an actual Bloomberg source date and never borrow the retrieval date or RFQ date.

Valuation instants are normalized to ISO timestamps with a timezone for storage. Preview date formatting uses `DD/MM/YYYY` in MYT. Raw source values, source timezone and retrieval time remain separate in provenance. A valuation whose MYT date differs from the selected RFQ cannot be saved for that RFQ.

## Failure handling

- SDK/session/service unavailable: check the interpreter, Terminal login and local Desktop API connection.
- Mapping unverified: complete the field and unit comparison; then update the local configuration.
- Missing date: map a source valuation date or use a field returning a complete datetime.
- Security/field/entitlement error: verify the exact identifier, fields, overrides and account access.
- Timeout: the request ends within configured limits; unrelated dashboard requests remain usable. Inspect diagnostics before retrying.
- Partial or missing values: the preview displays the problem and blocks API approval. No zero, forward, strike or valuation clock is invented to fill a missing value.
- Wrong spread width: confirm that the BOP maps to the correct band. The upper/lower strike difference must agree within `0.001`.
- Ambiguous daylight-saving time: supply a source timestamp with an explicit offset.

## Verification and remaining live acceptance

Automated coverage includes SDK absence, bounded startup/service/request waits, partial responses, correlation IDs, security/field failures, valid zero values, missing fields, source dates/timezones, immutable evidence, invalid manual edits, stale previews and responsive HTTP access during a slow Bloomberg request. Browser checks cover the paste/preview/apply/save workflow separately from live Terminal access.

Validation on 8 September 2026: the current combined project passed **268 tests and 84 subtests** in an isolated copy. JavaScript syntax checks passed. Browser verification confirmed preview/apply/save/reload, preservation of zero and four-decimal premiums, day-first source dates, missing-SDK diagnostics and disabled approval for incomplete input. Browser Excel synchronization was stubbed in that isolated fixture; actual workbook export behavior is covered by the automated suite. The local diagnostic environment reported SDK unavailable, so no live Bloomberg valuation comparison is claimed.

Before operational use, compare representative tenors and bands against the same saved Terminal valuation state, including premium units, strike precision, averaging period and source date/time. Record those checks in the configuration's verification note. Creating/saving deals through OVML remains a separate workflow; this integration does not establish a replacement API for every Terminal screen action.
