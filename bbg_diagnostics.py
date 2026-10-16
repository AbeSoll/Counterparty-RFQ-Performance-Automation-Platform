"""Read-only Terminal connectivity and field-mapping diagnostics.

Run with --help. Does not import the web server or write to RFQ storage.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

from bbg_client import BloombergClient, load_bloomberg_config
from bbg_extractor import BloombergBOPExtractor
from rfq_platform.application.benchmark_discovery import BenchmarkDiscovery
from runtime_paths import runtime_default


def save_report(result, destination=None):
    """Write local evidence exclusively; never replace configuration or an old report."""
    path = Path(destination) if destination else (
        runtime_default('bloomberg-diagnostics', Path(__file__).resolve().parent / 'data' / 'bloomberg-diagnostics') /
        ('discovery-' + datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ') + '.json')
    )
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open('x', encoding='utf-8') as stream:
        json.dump(result, stream, indent=2, ensure_ascii=False, allow_nan=False, default=str)
        stream.write('\n')
    return path.resolve()


def assignments(values, parser, label):
    result = {}
    for value in values:
        key, separator, text = value.partition('=')
        if not separator or not key.strip() or not text.strip() or key.strip() in result:
            parser.error(f'{label} requires unique KEY=VALUE entries.')
        result[key.strip()] = text.strip()
    return result


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--config', help='Local Bloomberg JSON configuration path.')
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument('--status', action='store_true', help='Check SDK, session, service and mapping configuration.')
    action.add_argument('--security', action='append', help='Exact Bloomberg security; repeat for multiple securities.')
    action.add_argument('--bop', action='append', help='Quoted TENOR|BAND=SECURITY mapping; repeat for multiple structures.')
    action.add_argument('--discover', metavar='BOP', help='Search and probe candidates, saving a local diagnostic report. Does not verify mappings.')
    action.add_argument('--search-fields', metavar='TEXT', help='Search Bloomberg field catalogue, including definitions.')
    action.add_argument('--field-info', action='append', metavar='FIELD', help='Read metadata for a field ID or mnemonic; repeat as needed.')
    action.add_argument('--excel-check', metavar='WORKBOOK', help='Prepare a two-leg BOP comparison from the FO Option Refresh template.')
    parser.add_argument('--month', default='2027-01', help='Source delivery month for --excel-check, YYYY-MM (default 2027-01).')
    parser.add_argument('--buy-strike', default='72', help='Bought strike for --excel-check (default 72).')
    parser.add_argument('--sell-strike', default='65', help='Sold strike for --excel-check (default 65).')
    parser.add_argument('--live', action='store_true', help='With --excel-check, fetch existing BOP IDs through the local Desktop API.')
    parser.add_argument('--field', action='append', default=[], help='Requested field for --security, or additional candidate for --discover.')
    parser.add_argument('--override', action='append', default=[], help='FIELD=VALUE override for --security or --discover.')
    parser.add_argument('--leg', action='append', default=[], help='Additional supplied leg ID for --discover (max four); relationship is unverified.')
    parser.add_argument('--search', action='append', help='Replace default discovery searches; repeat up to ten times.')
    parser.add_argument('--max-fields', type=int, default=60, help='Discovery probe cap, 5-100 (default 60).')
    parser.add_argument('--budget-seconds', type=int, default=120, help='Discovery time budget, 1-300 (default 120).')
    parser.add_argument('--output', help='New JSON report path for --discover or --excel-check; existing files are never overwritten.')
    args = parser.parse_args(argv)
    for name in ('discover', 'search_fields'):
        value = getattr(args, name)
        if value is not None and not value.strip():
            parser.error(f'--{name.replace("_", "-")} requires nonempty text.')
    if args.config:
        os.environ['RFQ_BLOOMBERG_CONFIG'] = args.config
    if not args.discover and (args.leg or args.search is not None or args.max_fields != 60 or args.budget_seconds != 120):
        parser.error('--leg, --search, --max-fields and --budget-seconds apply only to --discover.')
    if args.output and not (args.discover or args.excel_check):
        parser.error('--output applies only to --discover or --excel-check.')
    if not args.excel_check and (args.live or args.month != '2027-01' or args.buy_strike != '72' or args.sell_strike != '65'):
        parser.error('--live, --month, --buy-strike and --sell-strike apply only to --excel-check.')
    if args.excel_check:
        if args.field or args.override:
            parser.error('--excel-check uses the workbook fields without overrides.')
        from bbg_excel_check import fetch_excel_check, prepare_excel_check
        try:
            result = prepare_excel_check(args.excel_check, args.month, args.buy_strike, args.sell_strike)
        except (OSError, ValueError, KeyError) as exc:
            print(json.dumps({'request_prepared': False, 'ready_to_save': False, 'errors': [str(exc)]}, indent=2))
            return 2
        if args.live:
            config, errors = load_bloomberg_config()
            if config.get('overrides'):
                errors.append('Excel comparison requires no overrides; remove configured overrides for this check.')
            if errors:
                result['errors'].extend(errors)
            else:
                result = fetch_excel_check(result, BloombergClient(config))
        successful = result['request_complete'] if args.live else result['request_prepared']
        try:
            result['report_path'] = str(save_report(result, args.output))
        except OSError as exc:
            result['errors'].append(f'Could not save report: {exc}')
            successful = False
        print(json.dumps(result, indent=2, ensure_ascii=False, allow_nan=False, default=str))
        return 0 if successful else 2
    if args.discover or args.search_fields or args.field_info:
        if not args.discover and (args.field or args.override):
            parser.error('Catalogue queries do not accept --field or --override; use --field-info FIELD.')
        config, errors = load_bloomberg_config()
        if errors:
            result = {'complete': False, 'errors': errors}
            successful = False
        else:
            client = BloombergClient(config)
            if args.discover:
                overrides = assignments(args.override, parser, '--override')
                try:
                    result = BenchmarkDiscovery(client).inspect(
                        args.discover, legs=args.leg, suffix=config['security_suffix'],
                        searches=args.search, configured_fields=list(config['field_map'].values()),
                        extra_fields=args.field, overrides=overrides or config['overrides'],
                        max_fields=args.max_fields, budget_seconds=args.budget_seconds,
                        progress=lambda message: print(message, file=sys.stderr, flush=True),
                    )
                except ValueError as exc:
                    parser.error(str(exc))
                result['generated_at'] = datetime.now(timezone.utc).isoformat()
                result['python_executable'] = sys.executable
                result['config_source'] = config['config_source']
                result['requested_overrides'] = overrides or config['overrides']
                result['configured_fields'] = config['field_map']
                successful = result['scan_finished']
                try:
                    path = save_report(result, args.output)
                except OSError as exc:
                    print(f'Could not save report: {exc}. Full evidence follows on stdout.', file=sys.stderr)
                    successful = False
                else:
                    requests = [result.get('baseline', {}), *result['catalogue_searches'],
                                result.get('field_metadata', {}), result.get('probe', {})]
                    findings = [finding for row in result['observations'].values() for finding in row.values()]
                    result = {
                        'scan_finished': successful, 'mapping_verified': False, 'ready_to_save': False,
                        'catalogue_complete': result.get('catalogue_complete', False),
                        'report_path': str(path), 'securities': result['supplied_securities'],
                        'probe_field_count': len(result['probe_fields']), 'errors': result['errors'],
                        'returned_value_count': sum(f['status'] == 'returned_unverified' for f in findings),
                        'field_error_count': sum(f['status'] == 'field_error' for f in findings),
                        'requests_with_errors': sum(bool(r.get('errors')) for r in requests),
                        'warning_count': sum(len(r.get('warnings', [])) for r in requests),
                        'next_step': 'Inspect the report locally. Candidate fields still require comparison with the same Terminal valuation.',
                    }
            elif args.search_fields:
                result = client.field_search(args.search_fields)
                successful = result['complete']
            else:
                result = client.field_info(args.field_info)
                successful = result['complete']
        print(json.dumps(result, indent=2, ensure_ascii=False, allow_nan=False, default=str))
        return 0 if successful else 2
    if args.security:
        if not args.field:
            parser.error('--security requires at least one --field.')
        overrides = assignments(args.override, parser, '--override')
        config, errors = load_bloomberg_config()
        result = {'complete': False, 'errors': errors} if errors else BloombergClient(config).reference_data(
            args.security, args.field, overrides or config['overrides'])
        rows = {key.upper(): value for key, value in result.get('securities', {}).items()}
        successful = result.get('complete', False) and not result.get('errors') and all(
            security.upper() in rows and not rows[security.upper()].get('security_error')
            and not rows[security.upper()].get('field_errors')
            and all(field in rows[security.upper()].get('fields', {})
                    and rows[security.upper()]['fields'][field] is not None for field in args.field)
            for security in args.security)
    else:
        if args.field or args.override:
            parser.error('--field and --override apply only to --security; configure BOP fields in the JSON file.')
        extractor = BloombergBOPExtractor()
        if args.status:
            result = extractor.check_connection()
            successful = result.get('connected', False)
        else:
            mapping = assignments(args.bop, parser, '--bop')
            if any(key.count('|') != 1 for key in mapping):
                parser.error('--bop keys must be TENOR|BAND.')
            result = extractor.extract_from_api(mapping, expected_keys=list(mapping))
            successful = result.get('complete', False)
    print(json.dumps(result, indent=2, ensure_ascii=False, allow_nan=False, default=str))
    return 0 if successful else 2


if __name__ == '__main__':
    raise SystemExit(main())
