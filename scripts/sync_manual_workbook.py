"""Preserve input precision and expose an explicit workbook reconciliation scope."""
import argparse
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from rfq_platform.infrastructure.manual_workbook_sync import sync_manual_workbook


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--workbook', type=Path, required=True)
    parser.add_argument('--db', type=Path, required=True)
    parser.add_argument('--backup-dir', type=Path, required=True)
    parser.add_argument('--dataset-id', required=True)
    parser.add_argument('--sheet', required=True)
    parser.add_argument('--year', type=int, required=True)
    parser.add_argument('--expected-workbook-sha')
    parser.add_argument('--apply', action='store_true')
    args = parser.parse_args()
    try:
        report = sync_manual_workbook(args.workbook, args.db, args.backup_dir,
            dataset_id=args.dataset_id, sheet=args.sheet, year=args.year, apply=args.apply,
            expected_sha256=args.expected_workbook_sha)
    except (ValueError, OSError) as exc:
        print(json.dumps(dict(status='not_applied', error=str(exc))))
        return 1
    print(json.dumps(report, indent=2))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
