from workbook_import.service import WorkbookImportService
from workbook_import.commit import commit_preview


def reviewed_import(manager, path, key):
    service=WorkbookImportService(manager.db_path,manager.db_path.parent/'sources')
    with path.open('rb') as stream: source=service.upload(stream,path.name)
    preview=service.create_preview(source['source_id'])
    decisions=[]
    for candidate in preview['candidates']:
        target=next((t for t in candidate['target_options'] if not t['deleted']),None)
        decision={'candidate_id':candidate['candidate_id'],'action':'skip' if candidate['status']=='blocked' else 'revision' if target else 'create',
                  'reason':'Reviewed integration test fixture','acknowledged_findings':candidate['acknowledgements_required'],'acknowledge_removals':True}
        if target: decision.update(target_session_id=target['session_id'],expected_target_token=target['target_token'],expected_revision_id=target['active_revision_id'],expected_row_version=target['row_version'])
        decisions.append(decision)
    preview=service.save_decisions(preview['preview_id'],{'expected_version':preview['version'],'decisions':decisions,'excluded_sheets':[s['sheet_name'] for s in preview['sheets'] if s['type']=='unknown']})
    return commit_preview(service,preview['preview_id'],preview['version'],key)
