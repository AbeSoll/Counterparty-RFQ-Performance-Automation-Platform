"""Import a reviewed manual TSV price record. Dry-run unless --apply is supplied."""
import argparse
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from rfq_platform.infrastructure.manual_price_import import import_manual_file


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source', type=Path, required=True)
    parser.add_argument('--db', type=Path, required=True)
    parser.add_argument('--year', type=int, required=True)
    parser.add_argument('--backup-dir', type=Path, required=True)
    parser.add_argument('--apply', action='store_true')
    parser.add_argument('--allow-price-revisions', action='store_true')
    args = parser.parse_args()
    try:
        report = import_manual_file(args.source, args.db, args.backup_dir, year=args.year,
            apply=args.apply, allow_price_revisions=args.allow_price_revisions)
    except (ValueError, OSError) as exc:
        print(json.dumps({'status': 'not_imported', 'error': str(exc)}))
        return 1
    print(json.dumps(report, indent=2))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
