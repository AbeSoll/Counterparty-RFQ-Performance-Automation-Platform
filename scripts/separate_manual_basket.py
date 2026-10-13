"""Dry-run by default: separate reviewed manual records from a pre-existing RFQ."""
import argparse
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from rfq_platform.infrastructure.manual_import_separation import separate_manual_basket


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--db', type=Path, required=True)
    parser.add_argument('--baseline-backup', type=Path, required=True)
    parser.add_argument('--backup-dir', type=Path, required=True)
    parser.add_argument('--source-session-id', required=True)
    parser.add_argument('--dataset-id', required=True)
    parser.add_argument('--apply', action='store_true')
    args = parser.parse_args()
    try:
        result = separate_manual_basket(args.db, args.baseline_backup, args.backup_dir,
            source_session_id=args.source_session_id, dataset_id=args.dataset_id, apply=args.apply)
    except (ValueError, OSError, KeyError) as exc:
        print(json.dumps(dict(status='not_applied', error=str(exc))))
        return 1
    print(json.dumps(result, indent=2))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
