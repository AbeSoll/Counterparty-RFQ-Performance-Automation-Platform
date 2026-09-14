"""Explicit, backed-up recovery from a verified OneDrive snapshot.

Stop the local RFQ server before running. Recovery does not publish or claim
writer ownership; the regular launcher performs the subsequent handover.
"""
import argparse
import json
import socket
from pathlib import Path

from onedrive_state import (
    OneDriveStateError, _load_manifest, _manifest_snapshot,
    bootstrap_local_database, default_local_database,
)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--shared-dir', type=Path, required=True)
    parser.add_argument('--db', type=Path, default=default_local_database())
    parser.add_argument('--restore', action='store_true', help='Restore after stopping all local RFQ servers')
    args = parser.parse_args()
    manifest = _load_manifest(args.shared_dir)
    if manifest is None:
        raise OneDriveStateError('No latest.json found. Select the folder containing the intended snapshot.')
    source = _manifest_snapshot(args.shared_dir, manifest)
    print(json.dumps({'snapshot': str(source), 'destination': str(args.db),
                      'writer_machine': manifest.get('writer_id'),
                      'sha256': manifest['sha256']}, indent=2))
    if not args.restore:
        print('Preview only. Stop all RFQ servers, then repeat with --restore to recover.')
        return
    with socket.socket() as probe:
        probe.settimeout(1)
        if probe.connect_ex(('127.0.0.1', 8080)) == 0:
            raise OneDriveStateError('Port 8080 is running. Stop the RFQ server before recovery.')
    result = bootstrap_local_database(args.db, args.shared_dir, restore_snapshot=True)
    print(json.dumps(result, indent=2))


if __name__ == '__main__':
    try:
        main()
    except (OneDriveStateError, OSError) as exc:
        raise SystemExit(str(exc))
