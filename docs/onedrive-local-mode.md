# OneDrive local single-writer mode

This is the temporary operating model for teams that do not yet have an approved
central server or PostgreSQL instance.

## Data ownership

- The designated operator's live SQLite database is stored on local disk at
  `%LOCALAPPDATA%\PETRONAS\RFQPlatform\rfq_platform.db`.
- OneDrive stores immutable SQLite snapshots and `latest.json` under
  `Counterparty RFQ Platform\Shared State`.
- Excel is a sync, review, and export artifact. JSON session files remain
  compatibility material and are not restored automatically.
- The SQLite file in OneDrive is never opened as the live application database.

This mode supports one writer. It is not a multi-user merge mechanism.

## Current Front Office workflow

Workbook upload and historical ingestion are not supported in normal operation.
The operator creates the current RFQ in the application, records reviewed
Bloomberg benchmarks, parses and approves counterparty responses, and then uses
Excel sync/export as the reporting output. OneDrive carries the revision database
to the next designated laptop, so a workbook is not re-imported during startup.

If an existing laptop needs its data restored, use the checksum-verified OneDrive
snapshot described below. Do not re-import the workbook to reconstruct the
database. Legacy importer code may remain as a migration compatibility boundary,
but it is not an operating step and is not exposed in the normal UI.

## First setup on the designated operator laptop

1. Confirm OneDrive has finished syncing and the approved shared folder is
   available locally.
2. Stop any RFQ server already running.
3. Double-click `start.bat`.
4. On first run, the bootstrap chooses one source without silently merging:
   - restore the checksum-verified OneDrive snapshot when one exists;
   - otherwise migrate the existing project `data\rfq_platform.db` through the
     SQLite backup API;
   - otherwise initialize a new local database.
5. All users and operating modes now launch via `start.bat`. It automatically
   handles Operator Mode, Viewer Mode, and Handover.

Before opening the browser, the start script validates the designated writer and
publishes a startup snapshot. If another laptop owns the writer role, `start.bat`
presents an interactive menu to choose between Read-Only Viewer Mode (option 1),
Operator Takeover (option 2), or Local Offline Mode (option 3).

The server publishes a consistent snapshot every 30 seconds when the database
changes and publishes one final snapshot during a normal Ctrl+C shutdown.

## Recover an existing database on a new laptop

Use this only when the new laptop does not already have the current local state.
The shared directory must contain `latest.json` and the snapshot it references.

1. Wait for OneDrive to finish syncing the shared state directory.
2. Stop any local RFQ server.
3. From the project directory, preview the snapshot:

   ```powershell
   python recover_rfq_snapshot.py --shared-dir "<shared-state-directory>"
   ```

4. Check the printed snapshot path, checksum, schema version, and writer before
   restoring it:

   ```powershell
   python recover_rfq_snapshot.py --shared-dir "<shared-state-directory>" --restore
   ```

5. Start the platform with `start.bat`. The replaced local database is backed up
   under `%LOCALAPPDATA%\PETRONAS\RFQPlatform\handover-backups`.

The GitHub project files alone do not contain the current operational history.
The snapshot is the handover source for an existing team state; a fresh empty
installation is expected when no approved snapshot is available.

## Move writer responsibility to another laptop

1. On the current writer laptop, stop the server with Ctrl+C and confirm the
   terminal reports a successful final snapshot.
2. Wait until OneDrive reports that `latest.json` and its referenced snapshot are
   fully synced.
3. On the new laptop, wait for the same files to be locally available.
4. Double-click `start.bat` and select `2` (Takeover as Operator).

The manifest records the new writer machine. A second laptop cannot publish over
another designated writer without this explicit handover.

If that laptop was used previously, handover does not trust its possibly stale
local database. The current checksum-verified OneDrive snapshot becomes active,
and the replaced local state is retained under
`%LOCALAPPDATA%\PETRONAS\RFQPlatform\handover-backups` for recovery or audit.

## Status and manual snapshot commands

Run these commands from the project directory after setting
`RFQ_ONEDRIVE_STATE_DIR` and `RFQ_DB_PATH`, or use the paths printed by the start
script:

```powershell
python onedrive_state.py status
python onedrive_state.py publish
```

`status` verifies the local database, manifest, snapshot checksum, and SQLite
integrity. `publish` creates a snapshot only through the SQLite backup API.

## Operational limits

- Do not run writer mode on two laptops simultaneously.
- Do not place `%LOCALAPPDATA%\PETRONAS\RFQPlatform` inside OneDrive.
- Do not edit, rename, or replace `latest.json` manually.
- Do not use a personal OneDrive location for counterparty pricing unless the
  organization has explicitly approved it.
- Restrict OneDrive permissions because snapshots contain the operational RFQ
  database in readable SQLite form.
- A crash or power loss can prevent the final shutdown snapshot. The periodic
  snapshots bound the expected recovery gap, but this is not real-time sharing.

When a central service becomes available, retire this mode and migrate the
revision database through a controlled parity-checked migration.
