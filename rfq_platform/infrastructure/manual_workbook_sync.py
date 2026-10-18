"""Read-only workbook extraction plus backed-up revision application."""
from contextlib import closing
from datetime import date, datetime, time, timedelta
import hashlib
from io import BytesIO
import json
from pathlib import Path
import sqlite3

from rfq_platform.application.manual_price_import import FIELDS, parse_manual_records
from rfq_platform.application.manual_workbook_sync import plan_workbook_sync, plan_cp_price_confirmation
from rfq_platform.domain.time import MYT
from rfq_platform.infrastructure.manual_price_import import apply_manual_plans


def _source_text(value, business_day):
    if value is None:
        return ''
    if isinstance(value, datetime):
        return value.replace(tzinfo=MYT).isoformat()
    if isinstance(value, time):
        actual_day = business_day + timedelta(days=int(value < time(5)))
        return datetime.combine(actual_day, value, MYT).isoformat()
    return str(value).strip()


def read_workbook_records(workbook_path, *, sheet, year, workbook_bytes=None):
    import openpyxl
    workbook = openpyxl.load_workbook(BytesIO(workbook_bytes) if workbook_bytes is not None else workbook_path, data_only=False)
    try:
        if sheet not in workbook.sheetnames:
            raise ValueError('Requested manual-record sheet is absent')
        ws = workbook[sheet]
        header = next((n for n in range(1, min(ws.max_row, 100)+1)
            if ws.cell(n, 1).value == 'Clip' and ws.cell(n, 12).value == 'CP'), None)
        if header is None or ws.max_row > 10000:
            raise ValueError('Unsupported manual-record workbook layout')
        context, lines, locations, notes = None, [], [], []
        for n in range(header+1, ws.max_row+1):
            if ws.cell(n, 12).value is None:
                continue
            if ws.cell(n, 1).value is not None:
                context = [ws.cell(n, c).value for c in range(1, 12)]
            if context is None:
                raise ValueError('Manual row lacks its request context')
            raw = context + [ws.cell(n, c).value for c in range(12, 19)]
            day = raw[2].date() if isinstance(raw[2], datetime) else raw[2]
            if not isinstance(day, date) or day.year != year:
                raise ValueError('Manual workbook session dates must be explicitly confirmed')
            raw[2] = day.isoformat()
            if any(isinstance(v, str) and v.startswith('=') for v in raw):
                raise ValueError('Raw input cells must not contain formulas')
            lines.append('\t'.join(_source_text(v, day) for v in raw))
            locations.append(n)
            notes.append(ws.cell(n, 25).value if isinstance(ws.cell(n, 25).value, str) else None)
        rows = parse_manual_records('Clip\t' + '\t'.join(FIELDS[1:]) + '\n' + '\n'.join(lines), year=year)
        for r, location, note in zip(rows, locations, notes):
            r.update(workbook_row=location, worksheet_note=note)
        return rows
    finally:
        workbook.close()


def sync_manual_workbook(workbook_path, database, backup_dir, *, dataset_id, sheet, year, apply=False, expected_sha256=None):
    workbook_path = Path(workbook_path).resolve(strict=True)
    database = Path(database).resolve(strict=True)
    raw = workbook_path.read_bytes()
    sha = hashlib.sha256(raw).hexdigest()
    if expected_sha256 and sha != expected_sha256:
        raise ValueError('Workbook changed after review; recheck it before applying')
    records = read_workbook_records(workbook_path, sheet=sheet, year=year, workbook_bytes=raw)
    with closing(sqlite3.connect(database.as_uri() + '?mode=ro', uri=True)) as db:
        version = db.execute("SELECT value FROM schema_metadata WHERE key='schema_version'").fetchone()
        if version != ('10',):
            raise ValueError('Selected database must already use the supported schema')
        existing = {sid: dict(json.loads(raw), active_revision_id=rid, row_version=version)
            for sid, rid, version, raw in db.execute('''SELECT s.session_id,s.active_revision_id,s.row_version,r.snapshot_json
            FROM rfq_sessions s JOIN rfq_revisions r ON r.revision_id=s.active_revision_id WHERE s.deleted_at IS NULL''')}
    plans = plan_workbook_sync(records, existing, dataset_id=dataset_id, workbook_sha256=sha,
        source_file=workbook_path.name, sheet=sheet, reviewed_at=datetime.now(MYT).isoformat())
    report = dict(records=len(records), rfqs=len(plans), workbook_sha256=sha,
        actions={action: sum(p['action'] == action for p in plans) for action in ('revision', 'no_change')},
        timestamp_records_corrected=sum(p['timestamp_records_corrected'] for p in plans),
        mandate_records_corrected=sum(p['mandate_records_corrected'] for p in plans), applied=False)
    if apply and report['actions']['revision']:
        backup = apply_manual_plans(plans, database, backup_dir,
            reason='User-authorized workbook reconciliation ' + sha[:16], backup_label='manual-workbook-reconciliation')
        report.update(applied=True, backup=str(backup))
    return report


def confirm_manual_cp_prices(workbook_path, database, backup_dir, *, dataset_id, sheet, year,
        confirmed_rows, reviewer, apply=False, expected_sha256=None):
    """Dry-run first, then an explicit backed-up review of exact source rows."""
    workbook_path = Path(workbook_path).resolve(strict=True)
    database = Path(database).resolve(strict=True)
    raw = workbook_path.read_bytes()
    sha = hashlib.sha256(raw).hexdigest()
    if expected_sha256 and sha != expected_sha256:
        raise ValueError('Workbook changed after review; recheck it before applying')
    records = read_workbook_records(workbook_path, sheet=sheet, year=year, workbook_bytes=raw)
    with closing(sqlite3.connect(database.as_uri() + '?mode=ro', uri=True)) as db:
        existing = {sid: dict(json.loads(snapshot), active_revision_id=rid, row_version=version)
            for sid, rid, version, snapshot in db.execute('''
            SELECT s.session_id,s.active_revision_id,s.row_version,r.snapshot_json
            FROM rfq_sessions s JOIN rfq_revisions r ON r.revision_id=s.active_revision_id
            WHERE s.deleted_at IS NULL
            AND json_extract(r.snapshot_json,'$.session.structure_schema_version')=2
            AND json_extract(r.snapshot_json,'$.session.manual_price_import.source_sha256')=?''', (dataset_id,))}
    plans = plan_cp_price_confirmation(records, existing, dataset_id=dataset_id,
        confirmed_rows=confirmed_rows, workbook_sha256=sha, source_file=workbook_path.name,
        sheet=sheet, reviewer=reviewer, reviewed_at=datetime.now(MYT).isoformat())
    report = dict(workbook_records=len(records), selected_records=len(confirmed_rows),
        reviewed_records=sum(p['records'] for p in plans), revised_rfqs=len(plans), workbook_sha256=sha, applied=False)
    if apply and plans:
        backup = apply_manual_plans(plans, database, backup_dir,
            reason='User-authorized CP price confirmation ' + sha[:16], backup_label='manual-workbook-reconciliation')
        report.update(applied=True, backup=str(backup))
    return report
