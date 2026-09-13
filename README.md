# Counterparty RFQ Performance Automation Platform

Local-first RFQ review platform for commodity-option indicative pricing. It parses counterparty responses, records Bloomberg benchmarks, calculates daily and selected-date monthly rankings, and exports a validated master Excel workbook.

The application boundaries and migration rules are documented in [Clean architecture](docs/clean-architecture.md). Domain policy is isolated from HTTP, SQLite, Excel, and the optional Bloomberg SDK; compatibility facades preserve existing integrations while each workflow is migrated.

## Recommended stack and why

The current stack is intentionally small:

- Python standard library HTTP API and calculation engine
- Vanilla HTML/CSS/JavaScript dashboard
- SQLite as the transactional source of truth
- JSON files as compatibility backups only
- OOXML-based `.xlsx` import/export, with Microsoft Excel used for final workbook recalculation

SQLite is recommended for the present single-workstation/local-team workflow because it provides transactions, constraints, normalized querying, soft deletion, and audit records without operating a database server. It is not a permanent requirement: move the repository layer to PostgreSQL when the platform becomes a simultaneous multi-user or centrally hosted service. Excel should remain an input/output and review artefact—not the application database.

## Canonical calculation rules

All API and Excel reporting uses [analytics_engine.py](analytics_engine.py) and [business_rules.py](business_rules.py):

- Price delta vs BBG = CP premium minus BBG premium, averaged over valid quote observations.
- Price delta vs best = CP premium minus the minimum eligible CP premium for the same structure.
- Quotes within `0.0001` of the minimum are shared winners.
- Synthetic/derived quotes are excluded from official results by default.
- Responsiveness = `RFQ.A - RFQ.T`, once per CP per RFQ date; midnight rollover is supported.
- Monthly aggregation is quote-weighted for pricing and pricing-day-weighted for response times.
- Monthly rank weights are 25% vs BBG, 25% vs best, 40% responsiveness, and 10% FO Insight.
- Until every active CP has an FO Insight score, the ranking is labelled provisional and the measurable 90% is proportionally normalized. Partial ratings are excluded to avoid favouring unrated CPs.
- Parser confidence is quality-control information and is not a commercial ranking tie-breaker.

Current classifications are 10 ISDA (`ANZ`, `BNP`, `CITI`, `CIMB/I`, `JPM`, `MACQ`, `MLIL`, `MSCG`, `SCBB/S`, `TOTSA`) and 5 Non-ISDA (`NATIXIS`, `ENGIE`, `SUMI`, `MERC`, `ICBC`). Business-approved changes belong in one place: `business_rules.py`.

## Quick Start (For Users & Operators)

Double-click **`start.bat`** (or run `.\start.bat` in PowerShell/Command Prompt).

The script automatically:
1. Verifies Python 3.10+ installation.
2. Silently installs required packages (`pip install -r requirements.txt`).
3. Launches your default web browser at `http://localhost:8080`.
4. Starts the local server.

### Manual Run

```powershell
pip install -r requirements.txt
python web_app.py
```

Open `http://localhost:8080`. The application does not modify the original reference workbook. Master sync is an explicit operation that stages a separate working workbook, validates it, creates a backup when replacing an existing copy, and then publishes it atomically.

The current Front Office workflow does not expose workbook upload or historical
ingestion. New RFQs are created and reviewed in the application, while SQLite
revisions feed the dashboards and Excel sync/export. The review-first importer
is retained only for controlled recovery; an administrator must temporarily set
`RFQ_ENABLE_WORKBOOK_IMPORT=1`, restart the server, and open `/import.html`
directly.

For the temporary OneDrive deployment, use `start-onedrive-local.bat`. It keeps
the live SQLite database in `%LOCALAPPDATA%` and publishes checksum-verified,
immutable snapshots to OneDrive for one designated writer. Do not open a live
SQLite database directly from a synchronized folder. Follow the
[OneDrive local operating guide](docs/onedrive-local-mode.md), including the
explicit writer-handover procedure for moving to another laptop.

### Bloomberg Desktop API

The Bloomberg tab supports **fetch → preview → review → save**, with explicit paste input as a separate workflow. Install the optional SDK on the Terminal PC, validate the local BOP field map, and run the read-only diagnostic CLI before using live benchmarks. Follow the [Bloomberg setup and operating guide](docs/bloomberg-integration-setup.md). The example field map remains unverified until compared with your Terminal valuations.

For missing or rejected BOP fields, use the [self-service field discovery command](docs/bloomberg-field-discovery.md). It searches the field catalogue, probes candidates and saves a local evidence report without changing the mapping or approved benchmarks.

## Deployment Procedure

The frontend and backend must be deployed and restarted together. The dashboard checks `/api/version` at startup and shows a warning banner when the browser and loaded server are not from the same deployment.

1. Stop the running `web_app.py` server.
2. Deploy the complete release, including `web/` assets and Python source files.
3. Restart the server with `start.bat` or `python web_app.py`.
4. Refresh the browser page. Use a hard refresh if the deployment warning remains.

Do not replace frontend files while an older backend process is still running. That mismatch can prevent legacy sessions from rendering Bloomberg benchmark rows.

## Test

```powershell
python -m unittest discover -s tests -v
node --check web/app.js
```

Tests cover golden daily results, selected monthly combinations, synthetic quote policy, ties, midnight response times, classifications, SQLite normalized records/audit/soft deletion, one-RFQ-per-date enforcement, idempotent Excel ingestion, and dashboard-to-`Live_Summary` parity.

## Excel behaviour

- SQLite revisions are the operational source of truth; Excel remains an import/export and review artifact.
- Dealer/Column B is outside the platform data model. Excel ingest uses Bloomberg benchmark fields and CP quote/arrival fields only, while export leaves Column B untouched.
- The disabled-by-default recovery importer is immutable and review-first. When explicitly enabled, the source file is stored by content hash and decisions are committed as revisions.
- The original sheet names, styles, number formats, formulas, merges, widths and validations are preserved during round-trip writes.
- The workbook is marked for full formula recalculation when opened in Excel.
- Monthly export uses the RFQ dates selected in the dashboard.

The detailed value, timestamp, strike and write-safety contract is in
[Workbook round-trip contract](docs/workbook-roundtrip-contract.md).

## Security and operations

- The server binds to localhost by default and CORS is disabled unless `RFQ_ALLOWED_ORIGIN` is explicitly set.
- The Power Automate signed URL must be supplied through `RFQ_POWER_AUTOMATE_WEBHOOK_URL`; it must never be committed.
- HTTPS certificate validation remains enabled and webhook requests have a timeout.
- Rotate the previously exposed Power Automate URL before enabling Teams notifications. Removing it from the current files does not revoke the old signed URL or erase Git history.
- Back up `data/rfq_platform.db` and the master workbook before production use. SQLite WAL sidecar files are ignored by Git.
