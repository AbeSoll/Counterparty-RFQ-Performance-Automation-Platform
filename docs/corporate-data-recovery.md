# Recover existing RFQs on a corporate laptop

GitHub distributes code, not the current operational database. Do not re-import
Excel to restore a database snapshot.

1. Obtain `latest.json` and its referenced `snapshots/*.db` from the chosen source
   laptop after a successful snapshot publication. Keep their folder structure.
2. Put these files in the actual team-shared data folder and wait for OneDrive
   to finish syncing. Keep this data folder outside release ZIP extraction paths.
3. Set `RFQ_ONEDRIVE_STATE_DIR` to that folder. Alternatively create
   `config/shared-state-path.txt` containing its path. Relative paths resolve from
   the project root, so `../RFQ Shared State` can work across different Windows
   usernames when the team uses the same folder layout.
4. Stop every local RFQ server, including any using a custom port.
5. Preview the recovery:

   `python recover_rfq_snapshot.py --shared-dir "FULL PATH TO SHARED STATE"`

6. Check the source, then restore:

   `python recover_rfq_snapshot.py --shared-dir "FULL PATH TO SHARED STATE" --restore`

Existing local data is backed up in `handover-backups` before replacement.
The checksum and database integrity are validated. Recovery does not publish
over the shared snapshot or change the registered writer. Start `start.bat`
afterward and select Viewer, or take over only after the old operator stops.

The displayed account name is separate from the machine ID used for handover.
