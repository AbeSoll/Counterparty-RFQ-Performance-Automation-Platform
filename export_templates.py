"""Resolve only the reviewed, data-free templates for new RFQ downloads.

Original/working workbooks remain available to explicit legacy sync workflows,
but are never implicit sources for a new downloadable report.
"""
from __future__ import annotations

import hashlib
import os
from pathlib import Path


_FILES = {
    False: ('export_template_v1.xlsx',
            'd21f7b57a0afa973b6581f416f430224f85ca70916d4bbea846371ff99d87bb0'),
    True: ('FY2027 PCHP CP P&R Analysis.xlsx',
           '26f33b6c79f42140cefe729e5b9b93c48ff19eddf6240fff9ac36a67eebd370d'),
}


def validate_clean_export_template(path: Path, *, flexible: bool = False) -> Path:
    """Validate an exact public, data-free baseline and return its resolved path."""
    candidate = Path(path)
    if not candidate.is_file() or candidate.suffix.lower() != '.xlsx':
        raise ValueError('RFQ downloads require the approved clean Excel template, not a working workbook.')
    digest = hashlib.sha256()
    with candidate.open('rb') as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b''):
            digest.update(block)
    if digest.hexdigest() != _FILES[flexible][1]:
        raise ValueError('The export template is not the approved data-free baseline. '
                         'Restore the clean template; historical workbooks cannot be used for downloads.')
    return candidate.resolve()


def find_clean_export_template(root: Path, *, flexible: bool = False) -> Path:
    """Use an exact reviewed baseline; never fall back to a populated workbook.

    The private checkout keeps cleared templates beside unchanged originals.
    The allowlisted runtime packages the same bytes in its templates folder.
    An explicit configuration override must contain the same reviewed baseline,
    so a working report cannot accidentally become a future export template.
    """
    filename = _FILES[flexible][0]
    variable = 'RFQ_FLEXIBLE_EXPORT_TEMPLATE' if flexible else 'RFQ_EXPORT_TEMPLATE'
    configured = os.environ.get(variable, '').strip()
    candidates = ([Path(configured)] if configured else
                  [Path(root) / 'templates' / 'clean_v2' / filename,
                   Path(root) / 'templates' / filename])
    for candidate in candidates:
        if not candidate.exists():
            if configured:
                break
            continue
        return validate_clean_export_template(candidate, flexible=flexible)
    raise FileNotFoundError('The clean RFQ export template is missing. Restore the complete application release.')
