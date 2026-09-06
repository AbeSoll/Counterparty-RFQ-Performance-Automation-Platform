/* Phase 2 source/staging UI. All workbook strings are inserted as text, never HTML. */
(() => {
  'use strict';
  const byId = id => document.getElementById(id);
  let busy = false;
  let uploadLimit = 25 * 1024 * 1024;
  let currentPreview;
  let decisionReaders = [];
  let exclusions = [];
  const labels = { daily_rfq: 'RFQ worksheet', reference: 'Reference only', unknown: 'Unsupported layout', review: 'Needs review', blocked: 'Needs correction', ready: 'Stored', failed: 'Failed', receiving: 'Receiving', archived: 'Archived' };
  const element = (tag, value, className) => {
    const node = document.createElement(tag);
    if (value !== undefined) node.textContent = String(value);
    if (className) node.className = className;
    return node;
  };
  function table(headers, rows) {
    const wrap = element('div', undefined, 'import-table-wrap');
    wrap.tabIndex = 0;
    const grid = element('table');
    const head = element('thead'); const heading = element('tr');
    headers.forEach(label => { const cell = element('th', label); cell.scope = 'col'; heading.append(cell); });
    head.append(heading); grid.append(head);
    const body = element('tbody');
    rows.forEach(values => { const row = element('tr'); values.forEach(value => row.append(element('td', value ?? 'Missing'))); body.append(row); });
    grid.append(body); wrap.append(grid); return wrap;
  }
  async function request(url, options = {}) {
    const response = await fetch(url, options);
    let data;
    try { data = await response.json(); } catch (_) { throw new Error('The server returned an unreadable response.'); }
    if (!response.ok) throw new Error(data.message || data.error || 'The request failed.');
    return data;
  }
  const post = (url, body) => request(url, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });
  function setBusy(value) {
    busy = value;
    document.querySelectorAll('button').forEach(button => { button.disabled = value || button.dataset.unavailable === 'true'; });
    byId('workbookFile').disabled = value;
    byId('uploadForm').setAttribute('aria-busy', String(value));
  }
  async function perform(work) {
    if (busy) return;
    setBusy(true); byId('importError').hidden = true;
    try { await work(); }
    catch (error) { byId('importError').textContent = error.message; byId('importError').hidden = false; byId('importStatus').textContent = 'No RFQ records were imported.'; }
    finally { setBusy(false); }
  }
  function renderPreview(preview) {
    currentPreview = preview;
    history.replaceState(null, '', `?preview=${encodeURIComponent(preview.preview_id)}`);
    decisionReaders = []; exclusions = [];
    byId('previewPanel').hidden = false;
    byId('previewSummary').textContent = `${preview.candidates.length} RFQ candidate(s) across ${preview.sheets.length} worksheet(s). Preview expires ${new Date(preview.expires_at).toLocaleString()}.`;
    const sheets = byId('sheetResults'); sheets.replaceChildren(table(['Worksheet', 'Classification', 'Explanation'], preview.sheets.map(sheet => [sheet.sheet_name, labels[sheet.type] || sheet.type, [...sheet.evidence, ...sheet.findings.map(f => f.message)].join(' ')])));
    preview.sheets.filter(s => s.type === 'unknown').forEach(sheet => {
      const input = checkbox(sheets, `Exclude unsupported worksheet: ${sheet.sheet_name}`, preview.excluded_sheets.includes(sheet.sheet_name));
      exclusions.push(() => input.checked ? sheet.sheet_name : null);
    });
    renderCorrections(preview);
    const results = byId('candidateResults'); results.replaceChildren();
    preview.candidates.forEach(candidate => {
      const details = element('details');
      details.open = preview.candidates.length === 1;
      const payload = candidate.snapshot;
      details.append(element('summary', `${candidate.sheet_name} · ${payload.date || 'Date unresolved'} · ${labels[candidate.status] || candidate.status} · ${candidate.findings.length} finding(s)`));
      details.append(element('p', `${payload.structures.length} structure(s), ${payload.responses.length} responding CP(s). Sent time: ${payload.sent_at.value || 'Missing'}.`));
      details.append(table(['Tenor', 'Band', 'Benchmark premium', 'Benchmark time'], payload.benchmarks.map(b => [b.tenor, b.band, b.premium, b.valuation_at])));
      const quotes = payload.responses.flatMap(cp => cp.quotes.map(q => [cp.cp, q.tenor, q.band, q.premium, q.swap_ref, cp.arrival_at.value, q.is_synthetic ? 'Synthetic' : 'Supplied']));
      details.append(table(['CP', 'Tenor', 'Band', 'Premium', 'Swap reference', 'Arrival', 'Origin'], quotes));
      const findings = element('details'); findings.append(element('summary', 'Validation and review findings'));
      findings.append(table(['Severity', 'Field / cell', 'Finding'], candidate.findings.map(f => [f.severity, f.range || 'Worksheet', f.message])));
      details.append(findings);
      const provenance = element('details'); provenance.append(element('summary', 'Original cell values and formula evidence'));
      provenance.append(table(['Cell', 'Original value', 'Formula', 'Value origin', 'Corrected value', 'Reason'], Object.values(candidate.provenance).map(p => [p.range, p.raw_value, p.formula || 'Literal', p.kind, p.corrected_value, p.correction?.reason])));
      details.append(provenance);
      renderDecision(candidate, details);
      results.append(details);
    });
    const confirmation = byId('confirmationResults'); confirmation.replaceChildren(element('h3', 'Confirm staged review'));
    confirmation.append(element('p', Object.entries(preview.decision_counts).map(([key, value]) => `${key.replace('_', ' ')}: ${value}`).join(' · ')));
    preview.review_errors.forEach(message => confirmation.append(element('p', message, 'review-error')));
    confirmation.append(element('p', preview.ready_for_import ? 'Review complete. Decisions are saved in staging.' : 'Review is incomplete. Save your choices to check outstanding findings.'));
    actionButton(confirmation, 'Compare and save review', () => saveReview({decisions: decisionReaders.map(read => read()).filter(Boolean), excluded_sheets: exclusions.map(read => read()).filter(Boolean)}));
    actionButton(confirmation, 'Refresh matches and clear decisions', () => saveReview({refresh_matches: true}));
    actionButton(confirmation, 'Reload saved preview', async () => renderPreview(await request(`/api/import-previews/${currentPreview.preview_id}`)));
    const commit = actionButton(confirmation, 'Import available in Phase 4', () => {}); commit.dataset.unavailable = 'true'; commit.disabled = true;
    byId('previewTitle').focus();
  }
  function actionButton(parent, text, work) {
    const button = element('button', text, 'btn btn-secondary'); button.type = 'button';
    button.addEventListener('click', () => perform(work)); parent.append(button); return button;
  }
  function control(parent, labelText, type = 'text') {
    const label = element('label', labelText, 'review-control');
    const input = element(type === 'select' ? 'select' : 'input');
    if (type !== 'select') input.type = type;
    label.append(input); parent.append(label); return input;
  }
  function checkbox(parent, text, checked = false) {
    const input = control(parent, text, 'checkbox'); input.checked = checked; return input;
  }
  function option(select, value, text, disabled = false) {
    const node = element('option', text); node.value = value; node.disabled = disabled; select.append(node);
  }
  async function saveReview(changes) {
    const preview = await post(`/api/import-previews/${currentPreview.preview_id}/decisions`, {expected_version: currentPreview.version, ...changes});
    renderPreview(preview);
    byId('importStatus').textContent = preview.ready_for_import ? 'Review complete and saved. Import will be enabled in Phase 4.' : 'Review saved. Resolve the displayed findings before confirmation.';
  }
  function renderCorrections(preview) {
    const root = byId('correctionResults'); root.replaceChildren();
    const panel = element('details'); panel.append(element('summary', 'Correct extracted values (with a reason)')); root.append(panel);
    panel.append(element('p', 'Use the source cell shown in the evidence, for example N17 for premium or Q17 for sent time. Use @rfq_date with YYYY-MM-DD to resolve an ambiguous date. Each saved correction resets candidate decisions and acknowledgements.'));
    const sheet = control(panel, 'Worksheet', 'select');
    preview.candidates.forEach(c => option(sheet, c.sheet_name, c.sheet_name));
    const cell = control(panel, 'Cell or @rfq_date'); cell.placeholder = 'N17';
    const value = control(panel, 'Corrected literal value');
    const clear = checkbox(panel, 'Clear this value (missing)');
    const reason = control(panel, 'Reason for correction'); reason.maxLength = 2000;
    actionButton(panel, 'Save correction and re-extract', async () => {
      if (!reason.value.trim() || !cell.value.trim()) throw new Error('Enter a source cell and a reason for the correction.');
      const change = {sheet_name: sheet.value, cell: cell.value.trim() === '@rfq_date' ? '@rfq_date' : cell.value.trim().toUpperCase(), value: clear.checked ? null : value.value, reason: reason.value.trim()};
      await saveReview({corrections: [...preview.corrections.filter(c => c.sheet_name !== change.sheet_name || c.cell !== change.cell), change]});
    });
    preview.corrections.forEach(c => {
      const row = element('div'); row.append(element('p', `${c.sheet_name} / ${c.cell}: ${c.value === null ? 'Missing' : c.value === '' ? 'Blank' : c.value} — ${c.reason}`));
      actionButton(row, `Remove correction ${c.sheet_name} ${c.cell}`, () => saveReview({corrections: preview.corrections.filter(item => item !== c)})); panel.append(row);
    });
  }
  function renderDecision(candidate, parent) {
    const panel = element('fieldset'); panel.append(element('legend', 'Resolve this RFQ'));
    const saved = candidate.decision || {};
    const action = control(panel, 'Action', 'select');
    [['', 'Choose an action'], ['create', 'Create distinct RFQ'], ['revision', 'Create revision of existing RFQ'], ['no_change', 'Verify no change'], ['skip', 'Skip this candidate']].forEach(([v, t]) => option(action, v, t));
    action.value = saved.action || '';
    const target = control(panel, 'Existing RFQ to compare', 'select'); option(target, '', 'Choose existing RFQ');
    candidate.target_options.forEach(t => option(target, t.session_id, `${t.date} · RFQ ${t.exercise_sequence} · ${t.session_id}${t.deleted ? ' (deleted)' : ''}`, t.deleted));
    target.value = saved.target_session_id || '';
    const reason = control(panel, 'Decision reason'); reason.value = saved.reason || ''; reason.maxLength = 2000;
    const distinct = checkbox(panel, 'This is a separate exercise, even if the date or content matches', saved.distinct_exercise);
    const removals = checkbox(panel, 'I reviewed and accept all removed values in the saved comparison', saved.acknowledge_removals);
    panel.append(element('p', `Saved result: ${(candidate.effective_action || 'undecided').replace('_', ' ')}. Insight policy: ${(candidate.insight_policy || '').replaceAll('_', ' ')}.`));
    if (candidate.proposed_snapshot.insights.length) panel.append(table(['CP', 'Frozen Insight score', 'Source'], candidate.proposed_snapshot.insights.map(i => [i.cp, i.score, i.source_session_id || i.source_kind])));
    if (candidate.diff.length) {
      const display = (present, value) => !present ? 'Absent' : value === null ? 'Missing (null)' : value === '' ? 'Blank' : String(value);
      const comparison = table(['Field', 'Change', 'Existing RFQ', 'Incoming workbook'], candidate.diff.map(d => [d.path, d.change, display(d.existing_present, d.existing), display(d.incoming_present, d.incoming)]));
      comparison.classList.add('comparison-table'); comparison.setAttribute('aria-label', 'Complete comparison with existing RFQ');
      panel.append(element('p', `${candidate.diff.length} field difference(s). Scroll the comparison to review every change.`), comparison);
    }
    const acknowledgements = [];
    const acknowledgementInputs = [];
    const groups = new Map();
    candidate.findings.filter(f => f.requires_acknowledgement).forEach(f => { if (!groups.has(f.code)) groups.set(f.code, []); groups.get(f.code).push(f); });
    groups.forEach(findings => {
      const group = element('details'); group.append(element('summary', `${findings[0].code.replaceAll('_', ' ')} · ${findings.length} finding(s)`));
      group.append(table(['Cell', 'Review finding'], findings.map(f => [f.range, f.message])));
      const ids = findings.map(f => f.id);
      const check = checkbox(group, `I reviewed all ${findings.length} ${findings[0].code.replaceAll('_', ' ').toLowerCase()} finding(s)`, ids.every(id => (saved.acknowledged_findings || []).includes(id)));
      acknowledgementInputs.push(check);
      acknowledgements.push(() => check.checked ? ids : []); panel.append(group);
    });
    target.addEventListener('change', () => {removals.checked = false; acknowledgementInputs.forEach(input => {input.checked = false;});});
    candidate.review_errors.forEach(message => panel.append(element('p', message, 'review-error')));
    decisionReaders.push(() => action.value ? {candidate_id: candidate.candidate_id, action: action.value, target_session_id: target.value || null, expected_target_token: candidate.target_options.find(t => t.session_id === target.value)?.target_token || null, reason: reason.value.trim(), distinct_exercise: distinct.checked, acknowledge_removals: removals.checked, acknowledged_findings: acknowledgements.flatMap(read => read())} : null);
    parent.append(panel);
  }
  async function extract(sourceId) {
    byId('importStatus').textContent = 'Reading the stored source and preparing extraction results…';
    const preview = await post('/api/import-previews', { source_id: sourceId });
    renderPreview(preview);
    byId('importStatus').textContent = 'Extraction saved for review. Active RFQs and the master workbook are unchanged.';
  }
  async function refresh() {
    const data = await request('/api/workbook-sources');
    uploadLimit = data.max_upload_bytes;
    byId('uploadLimit').textContent = `${Math.round(uploadLimit / 1024 / 1024)} MiB`;
    const list = byId('sourceList'); list.replaceChildren();
    if (!data.sources.length) list.append(element('p', 'No workbook sources stored yet.'));
    data.sources.forEach(source => {
      const entry = element('div', undefined, 'source-entry');
      entry.append(element('h3', source.original_filename));
      entry.append(element('p', `${labels[source.state] || source.state} · ${new Date(source.created_at).toLocaleString()} · Local operator`));
      if (source.error) entry.append(element('p', source.error.message));
      if (source.sha256) entry.append(element('code', `SHA-256: ${source.sha256}`));
      const actions = element('div', undefined, 'import-actions');
      const button = element('button', 'Inspect stored source', 'btn btn-secondary'); button.type = 'button';
      button.dataset.unavailable = String(source.state !== 'ready'); button.disabled = busy || source.state !== 'ready';
      button.addEventListener('click', () => perform(() => extract(source.source_id)));
      actions.append(button); entry.append(actions); list.append(entry);
    });
  }
  byId('uploadForm').addEventListener('submit', event => {
    event.preventDefault();
    perform(async () => {
      const file = byId('workbookFile').files[0];
      if (!file || !file.name.toLowerCase().endsWith('.xlsx')) throw new Error('Choose an .xlsx workbook.');
      if (file.size > uploadLimit) throw new Error('The workbook exceeds the displayed upload size limit.');
      byId('previewPanel').hidden = true;
      byId('importStatus').textContent = 'Uploading and validating workbook…';
      const body = new FormData(); body.append('file', file);
      const source = await request('/api/workbook-sources', { method: 'POST', body });
      byId('importStatus').textContent = source.duplicate ? 'Identical content already stored; reusing that source.' : 'Immutable source copy stored.';
      await refresh(); await extract(source.source_id);
    });
  });
  byId('registerCurrent').addEventListener('click', () => perform(async () => {
    byId('previewPanel').hidden = true;
    byId('importStatus').textContent = 'Snapshotting the configured master workbook…';
    const source = await post('/api/workbook-sources/register-current', {});
    await refresh(); await extract(source.source_id);
  }));
  byId('refreshSources').addEventListener('click', () => perform(refresh));
  perform(async () => {
    await refresh();
    const previewId = new URLSearchParams(location.search).get('preview');
    if (previewId) renderPreview(await request(`/api/import-previews/${encodeURIComponent(previewId)}`));
  });
})();
