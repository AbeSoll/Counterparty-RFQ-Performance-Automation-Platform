"""Local configuration and Desktop API adapters for direct saved-leg prices."""
from __future__ import annotations

import json
import os
from pathlib import Path

from bbg_client import BloombergClient, load_bloomberg_config
from runtime_paths import runtime_default


def bop_config_path():
    return Path(os.environ['RFQ_BOP_API_CONFIG']) if os.environ.get('RFQ_BOP_API_CONFIG') else runtime_default('config/bloomberg-bop.json', Path(__file__).parent / 'config' / 'bloomberg-bop.json')


def bop_api_resources():
    path = bop_config_path()
    try:
        mapping = json.loads(path.read_text(encoding='utf-8-sig'))
    except (OSError, ValueError) as exc:
        mapping = {'schema_version': 1, 'verified': False, 'configuration_error':
                   f'Direct Bloomberg setup is incomplete. Configure bloomberg-bop.json after the live Excel check. ({exc})'}
    config, errors = load_bloomberg_config()
    if config.get('overrides'):
        errors.append('Saved BOP leg retrieval requires no overrides.')
    return mapping, BloombergClient(config), errors
