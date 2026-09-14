# UAT data seed: 15 RFQs

This fixed snapshot is intentionally included for the private repository's UAT
branch. It contains 15 RFQs and 344 quote rows from the selected operator database.
It is not the live operational database or a destination for ongoing backups.

After extracting the UAT project, stop the RFQ server and run from the project folder:

```powershell
python recover_rfq_snapshot.py --shared-dir "uat-seed"
python recover_rfq_snapshot.py --shared-dir "uat-seed" --restore
```

Recovery preserves the previous local database in `handover-backups`. Configure
the actual team OneDrive Shared State directory separately before starting
Operator mode. Do not set the ongoing snapshot destination to this seed folder.
Do not repeatedly restore this seed after entering new data: it restores this
fixed starting state, not the latest team data.

This snapshot contains RFQ pricing and audit data. UAT is a branch convention,
not a separate access boundary: repository users can access its branch history.
