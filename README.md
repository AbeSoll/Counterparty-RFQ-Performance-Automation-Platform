# Counterparty RFQ Performance Automation Platform

Local-first RFQ review platform for commodity-option indicative pricing. It parses counterparty responses, records Bloomberg benchmarks, calculates daily and selected-date monthly rankings, and exports a validated master Excel workbook.

The application boundaries and migration rules are documented in [Clean architecture](docs/clean-architecture.md). Domain policy is isolated from HTTP, SQLite, Excel, and the optional Bloomberg SDK; compatibility facades preserve existing integrations while each workflow is migrated.

## Recommended stack and why

The current stack is intentionally small:

- Python standard library HTTP API and calculation engine
- Vanilla HTML/CSS/JavaScript dashboard
- SQLite as the transactional source of truth
- JSON files as compatibility backups only
- OOXML-based `.xlsx` sync/export, with Microsoft Excel used for final workbook recalculation

SQLite is recommended for the present single-workstation/local-team workflow because it provides transactions, constraints, normalized querying, soft deletion, and audit records without operating a database server. It is not a permanent requirement: move the repository layer to PostgreSQL when the platform becomes a simultaneous multi-user or centrally hosted service. Excel should remain an input/output and review artefact—not the application database.

## Canonical calculation rules

All API and Excel reporting uses [analytics_engine.py](analytics_engine.py) and [business_rules.py](business_rules.py):

- Live-session price delta vs BBG = CP premium minus BBG premium for the selected `tenor|band` structure; this is an operational indicative metric.
- Executive historical price delta vs BBG = CP premium minus BBG premium only when the direct quote has confirmed matching upper/lower strikes. Unmatched strikes remain visible as quoted premiums but are excluded from the historical delta.
- Price delta vs best = CP premium minus the minimum eligible CP premium for the same `tenor|band` structure.
- Quotes within `0.0001` of the minimum are shared winners.
- Synthetic/derived quotes are retained and counted explicitly; the current live-summary default includes them in the operational scoring input, while strict historical BBG-relative comparison remains direct-quote and strike-match based.
- Responsiveness = `RFQ.A - RFQ.T`, once per CP per RFQ date; midnight rollover is supported.
- Monthly aggregation is quote-weighted for pricing and pricing-day-weighted for response times.
- Monthly rank weights are 25% vs BBG, 25% vs best, 40% responsiveness, and 10% FO Insight.
- Until every active CP has an FO Insight score, the ranking is labelled provisional and the measurable 90% is proportionally normalized. Partial ratings are excluded to avoid favouring unrated CPs.
- Parser confidence is quality-control information and is not a commercial ranking tie-breaker.

Current classifications are 10 ISDA (`ANZ`, `BNP`, `CITI`, `CIMB/I`, `JPM`, `MACQ`, `MLIL`, `MSCG`, `SCBB/S`, `TOTSA`) and 5 Non-ISDA (`NATIXIS`, `ENGIE`, `SUMI`, `MERC`, `ICBC`). Business-approved changes belong in one place: `business_rules.py`.

## Quick Start (For Users & Operators)

Double-click **`start.bat`** (or run `.\start.bat` in PowerShell/Command Prompt).

For a Windows desktop shortcut, run this once from the extracted project folder:

```powershell
.\start.bat --create-shortcut
```

Then double-click **RFQ Performance System** on your desktop each day. Select the
operating mode when prompted; the browser opens automatically. Keep the server
window open (it may be minimized); use Ctrl+C there to stop it. Opening the shortcut
again reuses the running dashboard without changing its operating mode. Stop the
server first when changing mode or deploying a new release.

Create the shortcut separately on each laptop after placing the project in its
permanent folder. Recreate it if you move or replace that folder. The shortcut
stores no RFQ data and does not change OneDrive ownership or handover rules.
Corporate PowerShell policies may require IT approval; this launcher does not
change system execution policies. Bloomberg calibration remains unchanged.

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
revisions feed the dashboards and Excel sync/export. Existing team data is handed
over through the checksum-verified OneDrive snapshot, not by re-importing Excel.

Launch the platform with `start.bat`. For OneDrive deployments, it automatically
detects your OneDrive environment, keeps the live SQLite database in `%LOCALAPPDATA%`,
publishes checksum-verified snapshots, and provides an interactive prompt for
Read-Only Viewer Mode or Operator Takeover. Do not open a live SQLite database directly
from a synchronized folder. Follow the [OneDrive local operating guide](docs/onedrive-local-mode.md).

### Bloomberg benchmark capture

Standard and Flexible RFQs share a **Price source** selector: **Bloomberg API**,
**Screen capture · This laptop**, or **Other laptop · Import**. Only the chosen
panel is shown. The last choice is remembered locally; the initial default is
screen capture. Switching keeps draft prices and does not fetch or save anything.
During fetch/capture/import the selector is locked, keeping progress and Stop
visible. The common review table and Save Benchmark remain outside the selector;
manual entry is always available.

The Bloomberg tab uses **desktop capture → review preview → save benchmark**. The web interface starts a bounded, attended run on the Bloomberg laptop after the operator confirms that the terminal is ready. A five-second countdown, progress status, Stop control and Esc kill-switch protect the desktop. Nothing is saved to SQLite until the operator reviews the captured values and applies the preview.

The fallback for a different Bloomberg laptop is still **Download job → run the bot there → Import result**. Result folders use `RFQ_YYYY-MM-DD_NN_BBG_YYYYMMDDTHHMMSSMYT/result.json`; screenshots are not generated or imported. The old Desktop API and pasted BOP extraction endpoints are retired.

Calibration remains a one-time per-screen-layout task. Follow the [Bloomberg screen automation guide](docs/bloomberg-screen-automation-guide.md).

The optional **Direct Bloomberg prices** panel reads verified saved BOP legs
through Desktop API for Standard and Flexible RFQs. Fetch stages a preview;
the existing Save Benchmark control persists it after review. It does not read
live values from Excel. The supplied mapping example stays disabled until a live
Excel/API comparison verifies the terms, units, signs and source-time fields.
See [BOP integration and local setup](docs/bloomberg-bop-integration-phased-plan.md).
The old extraction endpoints remain retired.
Confirmed Flexible monthly strips can now build Q/H/Cal/custom benchmarks from
all requested monthly BOP legs, weighted by their barrel quantities. The shared
panel exposes the monthly calculation for review. Unknown settlement, missing
months or a mean requiring backend rounding block automatic staging; whole-period
options and Standard ATM are not silently converted to fixed-strike strips.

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

- SQLite revisions are the operational source of truth; Excel remains a sync/export and review artifact.
- Dealer/Column B is outside the platform data model; export leaves Column B untouched.
- The original sheet names, styles, number formats, formulas, merges, widths and validations are preserved during round-trip writes.
- The workbook is marked for full formula recalculation when opened in Excel.
- Monthly export uses the RFQ dates selected in the dashboard.

The data ownership, snapshot handover, and maintenance rules are in
[Database architecture and maintenance](docs/database-architecture-and-maintenance.md).

See the [documentation map](docs/README.md) for the small set of current guides.

## Security and operations

- The server binds to localhost by default and CORS is disabled unless `RFQ_ALLOWED_ORIGIN` is explicitly set.
- The Power Automate signed URL must be supplied through `RFQ_POWER_AUTOMATE_WEBHOOK_URL`; it must never be committed.
- HTTPS certificate validation remains enabled and webhook requests have a timeout.
- Rotate the previously exposed Power Automate URL before enabling Teams notifications. Removing it from the current files does not revoke the old signed URL or erase Git history.
- Back up `data/rfq_platform.db` and the master workbook before production use. SQLite WAL sidecar files are ignored by Git.
