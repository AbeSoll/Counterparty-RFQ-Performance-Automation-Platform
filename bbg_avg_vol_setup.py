"""One-time local OVML Avg Vol setup; no RFQ storage or quotation output.

Run start.bat --setup-avg-vol on the logged-in Bloomberg workstation.
Catalogue matches remain candidates until the operator confirms the definition.
"""
from __future__ import annotations

import sys
sys.dont_write_bytecode = True

from datetime import datetime, timezone
from getpass import getpass
import hashlib
import json
import os
from pathlib import Path
import re
import uuid

from bbg_bop_api import bop_config_path
from bbg_client import BloombergClient, load_bloomberg_config
from rfq_platform.application.benchmark_discovery import BenchmarkDiscovery, qualify_security
from rfq_platform.application.bop_benchmarks import validate_config
from rfq_platform.domain.structures import decimal_value
from runtime_launcher import _reject_links, verify_release


SEARCHES = ('option average volatility', 'commodity option volatility', 'fxopt volatility')


class SetupError(ValueError):
    """Actionable operator message containing no sampled business values."""


def percentage(raw):
    text = str(raw).strip()
    if text.endswith('%'):
        text = text[:-1].strip()
    return decimal_value(text, 'Avg Vol (%)', positive=True)


def configured_pair(config, buy, sell):
    """Accept an existing pair only; never assign arbitrary legs to one RFQ."""
    if any(not re.fullmatch(r'BOP[A-Za-z0-9]+(?: Comdty)?', value.strip(), re.I) for value in (buy, sell)):
        raise SetupError('Enter the two saved BOP leg IDs from Mapping & setup details.')
    pair = tuple(qualify_security(value.strip(), 'Comdty').upper() for value in (buy, sell))
    if pair[0] == pair[1]:
        raise SetupError('Buy and Sell must use different saved BOP leg IDs.')
    for mapping in config['mappings']:
        legs = mapping['monthly_legs'] if mapping.get('valuation_method') == 'monthly_strip' else [mapping]
        for leg in legs:
            if pair == tuple(qualify_security(leg[side + '_bop_id'], 'Comdty').upper() for side in ('buy', 'sell')):
                return tuple(qualify_security(value.strip(), 'Comdty') for value in (buy, sell))
    raise SetupError('That Buy/Sell pair is not present in the current BOP setup.')


def find_candidates(client, pair, buy_reference, sell_reference):
    """Compare unrounded clipboard values; never print or persist sampled vols."""
    references = (percentage(buy_reference), percentage(sell_reference))
    report = BenchmarkDiscovery(client).inspect(pair[0], legs=[pair[1]], searches=SEARCHES,
        max_fields=60, budget_seconds=120)
    if not report.get('scan_finished'):
        raise SetupError('Bloomberg field discovery did not finish. Check the local Desktop API and retry.')
    metadata = {}
    for row in report.get('field_metadata', {}).get('fields', []):
        info = row.get('fieldInfo') or {}
        if not row.get('fieldError') and info.get('mnemonic'):
            metadata[info['mnemonic']] = info
    candidates = []
    for field in report.get('probe_fields', []):
        info = metadata.get(field)
        if not info:
            continue
        description = str(info.get('description') or '')
        documentation = str(info.get('documentation') or '')
        words = (field + ' ' + description + ' ' + documentation).lower()
        if 'volatility' not in words and not re.search(r'(?:avg|average)[_ ]+vol\b', words):
            continue
        matches = True
        for security, reference in zip(pair, references):
            observations = report.get('observations', {})
            observed = next((values.get(field, {}) for name, values in observations.items()
                             if name.upper() == security.upper()), {})
            try:
                matches &= observed.get('status') == 'returned_unverified' and percentage(observed.get('value')) == reference
            except (ValueError, TypeError):
                matches = False
        if matches:
            candidates.append(dict(field=field, description=description, documentation=documentation))
    return candidates


def save_mapping(path, expected_bytes, field):
    """Change only the field/unit, with an exclusive backup and stale-file check."""
    if not re.fullmatch(r'[A-Za-z0-9_]+', field):
        raise SetupError('Invalid Bloomberg field mnemonic.')
    path = Path(path).absolute()
    if str(path).replace('\\', '/').startswith('//'):
        raise SetupError('Use the private local BOP configuration, not a network path.')
    _reject_links(path)
    release = Path(__file__).absolute().parent
    if (release / 'runtime-release.json').is_file() and path.is_relative_to(release):
        raise SetupError('Actual BOP settings must stay in the local RFQ data folder, outside the release.')
    if any(re.fullmatch(r'(?i)OneDrive(?:[ _-].*)?', part) for part in path.parts):
        raise SetupError('Actual BOP settings must stay outside OneDrive.')
    original = json.loads(expected_bytes.decode('utf-8-sig'))
    validate_config(original)
    updated = json.loads(expected_bytes.decode('utf-8-sig'))
    updated['fields']['volatility'] = field
    updated['volatility_unit'] = 'percent'
    updated['avg_vol_verification'] = dict(field=field, source='operator_confirmed_OVML_Buy_Sell_Avg_Vol',
        verified_at=datetime.now(timezone.utc).isoformat(), source_config_sha256=hashlib.sha256(expected_bytes).hexdigest())
    validate_config(updated)
    token = uuid.uuid4().hex
    lock = path.with_name(path.name + '.avg-vol.lock')
    backup = path.with_name(path.stem + '.avg-vol-backup-' + token + '.json')
    temporary = path.with_name('.' + path.name + '.avg-vol-' + token + '.tmp')
    try:
        handle = lock.open('x', encoding='ascii')
    except FileExistsError:
        raise SetupError('Another Avg Vol setup is saving settings. Retry after it finishes.') from None
    try:
        with handle:
            if path.read_bytes() != expected_bytes:
                raise SetupError('BOP settings changed during verification. Run setup again.')
            with backup.open('xb') as stream:
                stream.write(expected_bytes)
            with temporary.open('x', encoding='utf-8') as stream:
                json.dump(updated, stream, indent=2, ensure_ascii=False, allow_nan=False)
                stream.write('\n')
                stream.flush()
                os.fsync(stream.fileno())
            _reject_links(path)
            if path.read_bytes() != expected_bytes:
                raise SetupError('BOP settings changed during verification. Run setup again.')
            os.replace(temporary, path)
    finally:
        if temporary.exists():
            temporary.unlink()
        lock.unlink()
    return backup


def main(argv=None):
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    parser.parse_args(argv)
    try:
        release = Path(__file__).absolute().parent
        if (release / 'runtime-release.json').is_file():
            verify_release(release)
        client_config, errors = load_bloomberg_config()
        if errors or client_config.get('overrides'):
            raise SetupError('Check the local Bloomberg connection settings; Avg Vol setup requires no overrides.')
        client = BloombergClient(client_config)
        if not client.available:
            raise SetupError('Bloomberg Python SDK is unavailable. Run this on the logged-in Bloomberg workstation.')
        if not sys.stdin.isatty():
            raise SetupError('Run setup in an interactive Windows console so reference inputs can stay hidden.')
        path = bop_config_path()
        _reject_links(path)
        expected = path.read_bytes()
        config = json.loads(expected.decode('utf-8-sig'))
        validate_config(config)
        print('Use one configured Buy/Sell BOP pair from Mapping & setup details.')
        print('Open those saved legs in OVML, calculate them, and copy each Avg Vol at full precision.')
        print('Inputs are hidden and are not printed or included in logs.')
        pair = configured_pair(config, getpass('Buy leg BOP ID: '), getpass('Sell leg BOP ID: '))
        buy_reference, sell_reference = getpass('Buy Avg Vol (%): '), getpass('Sell Avg Vol (%): ')
        print('Checking Bloomberg field definitions and both leg values...')
        candidates = find_candidates(client, pair, buy_reference, sell_reference)
        if not candidates:
            raise SetupError('No API volatility field matched both OVML Avg Vol values exactly. '
                             'Check full-precision clipboard values, or ask Bloomberg support for the OVML Avg Vol field. '
                             'The existing OVML screen-capture route remains available.')
        for index, candidate in enumerate(candidates, 1):
            print(f"{index}. {candidate['field']}: {candidate['description']}")
            print(candidate['documentation'][:2000])
        choice = input('Choose the field whose Bloomberg definition matches OVML leg Avg Vol (blank cancels): ').strip()
        if not choice:
            print('Cancelled. No settings changed.')
            return 0
        if not choice.isdigit() or not 1 <= int(choice) <= len(candidates):
            raise SetupError('Invalid selection. No settings changed.')
        candidate = candidates[int(choice) - 1]
        confirm = input('Confirm this field is OVML Buy/Sell Avg Vol, expressed in percent. Save mapping? [yes/NO]: ').strip().lower()
        if confirm != 'yes':
            print('Cancelled. No settings changed.')
            return 0
        save_mapping(path, expected, candidate['field'])
        print('Avg Vol mapping saved with a local backup. Click Check setup, then Fetch Bloomberg again.')
        print('Monthly Buy/Sell Avg Vol will enter the existing review columns. Review before saving benchmarks.')
        return 0
    except SetupError as exc:
        print(str(exc))
        return 2
    except (OSError, ValueError, RuntimeError, EOFError, KeyboardInterrupt):
        # Never echo reference values, raw Bloomberg responses or config contents.
        print('Avg Vol setup did not complete. Check the local setup and Terminal values; no RFQ records were changed.')
        return 2


if __name__ == '__main__':
    raise SystemExit(main())
