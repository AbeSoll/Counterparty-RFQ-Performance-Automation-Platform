"""Workbook adapter for immutable, filtered cumulative report snapshots."""
from copy import deepcopy
from datetime import date
from pathlib import Path
import os
import re
import tempfile
from uuid import uuid4

from rfq_platform.application.analysis_scope import project_payload


def project_report(snapshot):
    """Project detail inputs, not financial results. Metrics remain report-owned."""
    scope, metrics = snapshot['scope'], deepcopy(snapshot['metrics'])
    payloads = snapshot['sessions']
    selection = snapshot['revision_selection']
    if not payloads or set(payloads) != set(selection) or set(metrics['selected_session_ids']) != set(selection):
        raise ValueError('No RFQs in this report; select RFQs and refresh the summary')
    if scope.get('reconcile_source'):
        raise ValueError('Export the system calculation basis, not an external audit reference')
    mode = scope.get('analysis_mode')
    if mode not in ('standard', 'flexible') or (metrics.get('structure_schema_version') == 2) != (mode == 'flexible'):
        raise ValueError('Report RFQ mode does not match its calculation scope')
    start, end = date.fromisoformat(scope['date_from']), date.fromisoformat(scope['date_to'])
    if start > end:
        raise ValueError('Invalid report date range')
    scoped = {}
    structure_key = scope.get('structure_key', '')
    entries = {}
    if structure_key:
        if mode != 'flexible':
            raise ValueError('This structure filter requires Flexible RFQs')
        from rfq_platform.application.flexible_history import _catalogue
        choices, entries = _catalogue(payloads)
        if structure_key not in {c['key'] for c in choices}:
            raise ValueError('Report structure is unavailable; refresh the summary')
    for sid, source in sorted(payloads.items(), key=lambda item: (
            item[1]['session']['date'], int(item[1]['session'].get('exercise_sequence') or 1), item[0])):
        payload = deepcopy(project_payload(source, scope.get('excluded_cps', ())))
        session = payload['session']
        if (session.get('session_id') != sid or
                (session.get('structure_schema_version') == 2) != (mode == 'flexible') or
                not start <= date.fromisoformat(session['date']) <= end):
            raise ValueError('Report revisions do not match its RFQ/date scope')
        if structure_key:
            ids = {s.structure_id for s, _, key, _ in entries[sid] if key == structure_key}
            if not ids:
                raise ValueError('Report includes an RFQ outside its structure filter')
            session['requested_structures'] = [s for s in session['requested_structures'] if s['structure_id'] in ids]
            periods = {s['period_id'] for s in session['requested_structures']}
            session['delivery_periods'] = [p for p in session['delivery_periods'] if p['period_id'] in periods]
            session['benchmarks'] = [b for b in session.get('benchmarks', []) if b.get('structure_id') in ids]
            for response in payload['approved_cps'].values():
                response['quotes'] = [q for q in response.get('quotes', []) if q.get('structure_id') in ids]
        # The flexible exporter uses this explicit panel, including nonresponders.
        session['counterparties'] = list(session['counterparty_snapshot'])
        payload['insight_ratings'] = {cp: value for cp, value in payload.get('insight_ratings', {}).items()
                                     if cp in session['counterparty_snapshot']}
        scoped[sid] = payload
    if not any(p['session']['counterparty_snapshot'] for p in scoped.values()):
        raise ValueError('No counterparties selected; choose counterparties and refresh the summary')
    return scoped, metrics


def export_cumulative_report(repository, report_id, *, output_dir=None):
    """No active-session fallback, current-head reread, or recalculated averages."""
    if not isinstance(report_id, str) or not re.fullmatch(r'[a-f0-9]{32}', report_id):
        raise ValueError('Refresh the cumulative summary before exporting')
    snapshot = repository.load_report_snapshot(report_id)
    if snapshot is None:
        raise LookupError('This report is unavailable; refresh the cumulative summary')
    payloads, metrics = project_report(snapshot)
    if output_dir is None:
        from excel_writer import get_export_dir
        output_dir = get_export_dir()
    mode = 'Flexible' if metrics.get('structure_schema_version') == 2 else 'ATM'
    start, end = snapshot['scope']['date_from'], snapshot['scope']['date_to']
    path = Path(output_dir) / f'RFQ_{mode}_{start}_{end}_{uuid4().hex[:12]}.xlsx'
    path.parent.mkdir(parents=True, exist_ok=True)
    # The consolidated view and individual sheets are one publication unit.
    # A failed attachment must not leave a partially completed public export.
    with tempfile.TemporaryDirectory(prefix='rfq-cumulative-', dir=path.parent) as scratch:
        staged = Path(scratch) / 'report.xlsx'
        if mode == 'Flexible':
            from rfq_platform.application.flexible_excel import export_flexible_cumulative_to_excel
            export_flexible_cumulative_to_excel(payloads, report_metrics=metrics, output_path=staged)
        else:
            from excel_writer import RFQExcelWriter
            RFQExcelWriter().export_cumulative_master(payloads, metrics, staged)
        from rfq_platform.infrastructure.combined_excel import attach_combined_sheet
        from workbook_import.extractor import validate_package
        attach_combined_sheet(staged, payloads, metrics)
        validate_package(staged)
        os.replace(staged, path)
    return path
