"""Read-only Terminal connectivity and field-mapping diagnostics.

Run with --help. Does not import the web server or write to RFQ storage.
"""
from __future__ import annotations

import argparse
import json
import os

from bbg_client import BloombergClient, load_bloomberg_config
from bbg_extractor import BloombergBOPExtractor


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
    parser.add_argument('--field', action='append', default=[], help='Field mnemonic for --security; repeat as needed.')
    parser.add_argument('--override', action='append', default=[], help='FIELD=VALUE override for --security.')
    args = parser.parse_args(argv)
    if args.config:
        os.environ['RFQ_BLOOMBERG_CONFIG'] = args.config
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
