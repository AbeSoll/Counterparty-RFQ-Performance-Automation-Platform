"""One-transaction staged import. Output generation is a separate operation."""
import json
import re
import uuid
from copy import deepcopy
from datetime import datetime, timezone

from revision_store import imported_payload
from .models import ImportFailure
from .review import evaluate_review, load_catalogue, token
from .storage import encode, now


def commit_preview(service, preview_id, expected_version, idempotency_key):
    if not isinstance(idempotency_key,str) or not re.fullmatch(r'[A-Za-z0-9_-]{8,128}', idempotency_key):
        raise ImportFailure('INVALID_REQUEST','Send an Idempotency-Key of 8–128 letters, digits, underscores or hyphens.',400)
    if not isinstance(preview_id,str) or not re.fullmatch(r'[a-f0-9]{32}',preview_id) or type(expected_version) is not int:
        raise ImportFailure('INVALID_REQUEST','A valid preview ID and integer expected_version are required.',400)
    request_hash=token([preview_id,expected_version])
    # Import dynamically to avoid database/reviewer bootstrap cycles.
    from database import SQLiteSessionRepository, SCHEMA_VERSION
    with service.store.connection() as db:
        version = db.execute("SELECT value FROM schema_metadata WHERE key='schema_version'").fetchone()
        # Retained legacy import/recovery compatibility; this does not re-enable
        # workbook-upload UI or allow imports into explicit-structure sessions.
        if not version or version[0] not in ('8', str(SCHEMA_VERSION)): raise ImportFailure('REVISION_SCHEMA_REQUIRED','Start the updated application to migrate RFQ revisions.',409)
        previous=db.execute('SELECT * FROM import_batches WHERE idempotency_key=? OR preview_id=?',(idempotency_key,preview_id)).fetchone()
        if previous:
            if previous['request_hash']!=request_hash: raise ImportFailure('IDEMPOTENCY_CONFLICT','The key or preview already identifies a different commit request.',409)
            return {**json.loads(previous['result_json']),'replayed':True}
    preview=service.get_preview(preview_id)
    service.store.ready_path(preview['source_id'])
    repository=SQLiteSessionRepository(service.store.db_path, enable_flexible_structures=preview.get('mode') in ('manual_log', 'atm_sheet'))
    try:
        with service.store.connection() as db:
            db.execute('BEGIN IMMEDIATE')
            previous=db.execute('SELECT * FROM import_batches WHERE idempotency_key=? OR preview_id=?',(idempotency_key,preview_id)).fetchone()
            if previous:
                if previous['request_hash']!=request_hash: raise ImportFailure('IDEMPOTENCY_CONFLICT','The key or preview identifies a different request.',409)
                return {**json.loads(previous['result_json']),'replayed':True}
            row=db.execute('SELECT * FROM import_previews WHERE preview_id=?',(preview_id,)).fetchone()
            if row['version']!=expected_version or row['state']!='ready': raise ImportFailure('PREVIEW_CONFLICT','Save a complete current review before importing.',409)
            if datetime.fromisoformat(row['expires_at'])<=datetime.now(timezone.utc): raise ImportFailure('PREVIEW_EXPIRED','The preview expired; extract again.',410)
            preview=json.loads(row['payload_json'])
            catalogue=load_catalogue(service.store.db_path.resolve())
            if preview['catalogue_token']!=token([(e['session_id'],e['target_token']) for e in catalogue]): raise ImportFailure('TARGETS_CHANGED','RFQs changed after review. Refresh matches before importing.',409)
            evaluate_review(preview,catalogue,preview['decisions'],preview['excluded_sheets'])
            if not preview['ready_for_import']: raise ImportFailure('REVIEW_REQUIRED','The saved decisions do not pass current review validation.',422)
            batch_id=uuid.uuid4().hex
            db.execute("INSERT INTO import_batches VALUES(?,?,?,?,?,'committed','{}',?)",(batch_id,preview_id,preview['source_id'],idempotency_key,request_hash,now()))
            items=[]
            for candidate in preview['candidates']:
                decision=candidate['decision']; action=candidate['effective_action']
                sid=decision.get('target_session_id') if action in ('revision','no_change') else None
                target=db.execute('SELECT * FROM rfq_sessions WHERE session_id=?',(sid,)).fetchone() if sid else None
                before=target['row_version'] if target else None
                prior=target['active_revision_id'] if target else None
                rid=prior
                if action=='create':
                    day=(candidate['manual_payload']['session']['date'] if preview.get('mode') == 'manual_log'
                         else candidate['proposed_snapshot']['date'])
                    sequence=db.execute('SELECT coalesce(max(exercise_sequence),0)+1 FROM rfq_sessions WHERE exercise_date=?',(day,)).fetchone()[0]
                    sid=day.replace('-','')+f'-{sequence:02d}'
                    repository._new_identity(db,{'session_id':sid,'date':day,'exercise_sequence':sequence,
                                                'commodity':candidate['snapshot']['context']['commodity']})
                elif target:
                    sequence=target['exercise_sequence']
                if action in ('create','revision'):
                    if preview.get('mode') == 'manual_log':
                        from rfq_platform.domain.structure_snapshot import flexible_payload
                        from counterparty_store import directory, frozen_directory
                        draft = candidate['manual_payload']
                        session = dict(draft['session'], session_id=sid, exercise_sequence=sequence)
                        if action == 'create':
                            panel = directory(db, session['date'], active_only=True)
                            if set(draft['approved_cps']) - set(panel):
                                raise ImportFailure('COUNTERPARTY_UNAVAILABLE', 'A source CP is not active on the session date. Review the counterparty directory.', 409)
                            session['counterparty_snapshot'] = {cp: panel[cp] for cp in sorted(draft['approved_cps'])}
                        else:
                            panel = deepcopy(frozen_directory(db, session))
                            additions = set(draft['approved_cps']) - set(panel)
                            available = directory(db, session['date'], active_only=True)
                            if additions - set(available):
                                raise ImportFailure('COUNTERPARTY_UNAVAILABLE', 'A new source CP is not active on the session date. Review the counterparty directory.', 409)
                            # A reasoned revision may add newly recorded CPs,
                            # never reclassify counterparties already frozen.
                            panel.update({cp: available[cp] for cp in sorted(additions)})
                            session['counterparty_snapshot'] = panel
                        ratings = draft['insight_ratings']
                        if action == 'create':
                            # Use the same frozen, prior-RFQ inheritance as
                            # dashboard creation for both ATM and Flexible.
                            sources = {e['session_id']:e['active_revision_id'] for e in catalogue
                                       if not e['deleted'] and e.get('active_revision_id')}
                            ratings = {**repository._inherit_ratings(db, session, revision_selection=sources), **ratings}
                        payload = flexible_payload(session, draft['approved_cps'], ratings)
                    else:
                        payload=imported_payload(deepcopy(candidate['proposed_snapshot']),sid,sequence,preview['source_id'],candidate['sheet_name'])
                        if preview.get('mode') == 'atm_sheet':
                            from counterparty_store import directory, frozen_directory
                            if action == 'revision':
                                from .atm_review import append_payload
                                previous = json.loads(db.execute('SELECT snapshot_json FROM rfq_revisions WHERE revision_id=?', (prior,)).fetchone()[0])
                                payload = append_payload(previous, payload)
                                panel = deepcopy(frozen_directory(db, previous['session']))
                            else:
                                from revision_store import business_payload
                                panel = directory(db, payload['session']['date'], active_only=True)
                                sources = {e['session_id']:e['active_revision_id'] for e in catalogue if not e['deleted'] and e.get('active_revision_id')}
                                payload['insight_ratings'] = repository._inherit_ratings(db, payload['session'], revision_selection=sources)
                                payload['business']['insights'] = business_payload(payload['session'], payload['approved_cps'], payload['insight_ratings'])['insights']
                            additions = set(payload['approved_cps']) - set(panel)
                            available = directory(db, payload['session']['date'], active_only=True)
                            if additions - set(available):
                                raise ImportFailure('COUNTERPARTY_UNAVAILABLE', 'A source counterparty is not active on the RFQ date. Review the counterparty directory.', 409)
                            panel.update({cp: available[cp] for cp in sorted(additions)})
                            payload['session']['counterparty_snapshot'] = panel
                    payload['source_evidence']={'source_id':preview['source_id'],'candidate_id':candidate['candidate_id'],'provenance':candidate['provenance'],'corrections':preview['corrections'],'acknowledged_findings':decision.get('acknowledged_findings',[])}
                    rid=repository._append_revision(db,sid,payload,origin='import',reason=decision.get('reason') or 'Reviewed new workbook RFQ',source_id=preview['source_id'],candidate_id=candidate['candidate_id'],batch_id=batch_id)
                after=db.execute('SELECT row_version FROM rfq_sessions WHERE session_id=?',(sid,)).fetchone()[0] if sid else None
                item={'candidate_id':candidate['candidate_id'],'action':action,'session_id':sid,'prior_revision_id':prior,'new_revision_id':rid,'before_row_version':before,'after_row_version':after,'reason':decision.get('reason')}
                db.execute('INSERT INTO import_batch_items VALUES(?,?,?,?,?,?,?,?,?)',(batch_id,*item.values()))
                items.append(item)
            result={'batch_id':batch_id,'preview_id':preview_id,'database_status':'committed','output_status':'not_requested','counts':preview['decision_counts'],'items':items,'replayed':False}
            if preview.get('mode') in ('manual_log', 'atm_sheet'):
                result['mode'] = preview['mode']
                if preview.get('automatic'):
                    result['automatic_summary'] = preview['automatic_summary']
            db.execute('UPDATE import_batches SET result_json=? WHERE batch_id=?',(encode(result),batch_id))
            preview.update(state='committed',can_commit=False,batch_id=batch_id)
            db.execute("UPDATE import_previews SET state='committed',payload_json=?,updated_at=? WHERE preview_id=?",(encode(preview),now(),preview_id))
            service.store.audit(db,'workbook_batch_committed',batch_id,result,'import_batch')
            return result
    except Exception as exc:
        with service.store.connection() as db:
            service.store.audit(db,'workbook_batch_failed',preview_id,{'code':getattr(exc,'code','COMMIT_FAILED')},'import_preview')
        raise


def get_batch(service, batch_id):
    with service.store.connection() as db:
        row=db.execute('SELECT result_json FROM import_batches WHERE batch_id=?',(batch_id,)).fetchone()
        if not row: raise ImportFailure('BATCH_NOT_FOUND','Import batch not found.',404)
        return json.loads(row[0])


def export_batch(service, batch_id):
    """Retry frozen outputs without replacing artifacts referenced by prior manifests."""
    with service.store.lock:
        return _export_batch(service, batch_id)


def _reusable_output(service, batch_id, month, chosen):
    from .storage import file_hash
    with service.store.connection() as db:
        manifests = db.execute(
            "SELECT * FROM report_manifests WHERE output_status IN ('succeeded','stale_due_to_rollback') ORDER BY created_at DESC, report_id"
        ).fetchall()
    for manifest in manifests:
        scope = json.loads(manifest['scope_json'])
        if scope.get('batch_id') != batch_id or scope.get('month') != month:
            continue
        if json.loads(manifest['revision_selection_json']) != chosen:
            continue
        if not manifest['output_path'] or not manifest['output_hash']:
            continue
        try:
            if file_hash(manifest['output_path']) != manifest['output_hash']:
                continue
        except OSError:
            continue
        return {'report_id': manifest['report_id'], 'month': month,
                'sha256': manifest['output_hash'], 'path': manifest['output_path']}
    return None


def _export_batch(service, batch_id):
    from database import SQLiteSessionRepository
    from analytics_engine import calculate_monthly_summary
    from excel_writer import export_monthly_to_excel
    from .storage import file_hash
    result=get_batch(service,batch_id)
    if result.get('mode') == 'manual_log':
        raise ImportFailure('USE_DASHBOARD_EXPORT', 'Export imported Flexible RFQs from Live Comparison using the normal daily or cumulative filters.', 409)
    groups={}; selection={}
    with service.store.connection() as db:
        for item in result['items']:
            rid=item['new_revision_id']; sid=item['session_id']
            if not rid: continue
            payload=json.loads(db.execute('SELECT snapshot_json FROM rfq_revisions WHERE revision_id=? AND session_id=?',(rid,sid)).fetchone()[0])
            selection[sid]=rid
            groups.setdefault(payload['session']['date'][:7],{})[sid]=payload
    repository=SQLiteSessionRepository(service.store.db_path)
    root=service.store.db_path.parent/'generated_reports'/batch_id
    outputs=[]
    report_id = None
    output_error = None
    try:
        root.mkdir(parents=True,exist_ok=True)
        for month,sessions in groups.items():
            report_id = None
            chosen={sid:selection[sid] for sid in sessions}
            reusable = _reusable_output(service, batch_id, month, chosen)
            if reusable:
                outputs.append(reusable)
                continue
            scores={}
            for payload in sessions.values():
                for cp,r in payload['insight_ratings'].items(): scores.setdefault(cp,[]).append(float(r['score']))
            scores={cp:sum(values)/len(values) for cp,values in scores.items()}
            metrics=calculate_monthly_summary(month,sessions,insight_scores=scores)
            report_id=repository.record_report(chosen,{'month':month,'batch_id':batch_id,'include_synthetic':True},metrics)
            output=root/(month+'-'+report_id+'.xlsx')
            export_monthly_to_excel(month,sessions,output_path=output,insight_scores=scores)
            checksum=file_hash(output)
            with service.store.connection() as db:
                db.execute("UPDATE report_manifests SET output_status=CASE WHEN output_status='stale_due_to_rollback' THEN output_status ELSE 'succeeded' END,output_path=?,output_hash=? WHERE report_id=?",(str(output),checksum,report_id))
            outputs.append({'report_id':report_id,'month':month,'sha256':checksum,'path':str(output)})
    except Exception as exc:
        output_error = str(exc)
        if report_id:
            with service.store.connection() as db:
                db.execute("UPDATE report_manifests SET output_status='failed' WHERE report_id=?", (report_id,))
    with service.store.connection() as db:
        db.execute('BEGIN IMMEDIATE')
        # Preserve rollback metadata if the batch changed while writing files.
        result = json.loads(db.execute('SELECT result_json FROM import_batches WHERE batch_id=?', (batch_id,)).fetchone()[0])
        result.update(output_status='failed' if output_error is not None else ('succeeded' if groups else 'not_applicable'), outputs=outputs)
        if output_error is not None:
            result['output_error'] = output_error
        else:
            result.pop('output_error', None)
        if result.get('state') == 'rolled_back':
            for output in outputs:
                db.execute("UPDATE report_manifests SET output_status='stale_due_to_rollback' WHERE report_id=?", (output['report_id'],))
        db.execute('UPDATE import_batches SET result_json=? WHERE batch_id=?',(encode(result),batch_id))
        service.store.audit(db,'workbook_batch_output',batch_id,{'status':result['output_status']},'import_batch')
    return result
