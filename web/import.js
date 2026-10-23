/* Phase 2 source/staging UI. All workbook strings are inserted as text, never HTML. */
(() => {
  document.querySelectorAll('[data-footer-year]').forEach(el => { el.textContent = String(new Date().getFullYear()); });
  'use strict';
  const byId = id => document.getElementById(id);
  let busy = false;
  let uploadLimit = 25 * 1024 * 1024;
  let currentPreview;
  let decisionReaders = [];
  let exclusions = [];
  const labels = { daily_rfq: 'RFQ worksheet', reference: 'Reference only', unknown: 'Unsupported layout', review: 'Needs review', blocked: 'Needs correction', ready: 'Stored', failed: 'Failed', receiving: 'Receiving', archived: 'Archived' };
  function setWorkflowStep(activeStep) {
    document.querySelectorAll('[data-import-step]').forEach(step => {
      const number = Number(step.dataset.importStep);
      step.classList.toggle('is-active', number === activeStep);
      step.classList.toggle('is-complete', number < activeStep);
    });
  }
  function formatFileSize(bytes) {
    if (!Number.isFinite(bytes) || bytes < 0) return '';
    if (bytes < 1024 * 1024) return `${Math.max(1, Math.round(bytes / 1024))} KiB`;
    return `${(bytes / (1024 * 1024)).toFixed(1)} MiB`;
  }
  function formatMarketValue(value, digits = 3) {
    if (value === null || value === undefined || value === '') return null;
    const number = Number(value);
    return Number.isFinite(number) ? number.toFixed(digits) : value;
  }
  function updateSelectedFile() {
    const input = byId('workbookFile');
    const name = byId('selectedFileName');
    if (!input || !name) return;
    const file = input.files?.[0];
    name.textContent = file ? `${file.name} · ${formatFileSize(file.size)}` : 'No workbook selected';
    name.classList.toggle('is-selected', Boolean(file));
  }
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
    catch (error) { byId('importError').textContent = globalThis.RFQUI?.errorMessage(error) || error.message; byId('importError').hidden = false; byId('importStatus').textContent = 'Check the batch status before retrying an import.'; }
    finally { setBusy(false); }
  }
  async function renderPreview(preview) {
    currentPreview = preview;
    setWorkflowStep(preview.state === 'committed' || preview.ready_for_import ? 3 : 2);
    history.replaceState(null, '', `?preview=${encodeURIComponent(preview.preview_id)}`);
    decisionReaders = []; exclusions = [];
    byId('previewPanel').hidden = false;
    byId('previewSummary').textContent = `${preview.candidates.length} RFQ candidate(s) across ${preview.sheets.length} worksheet(s). Preview expires ${RFQDates.dateTime(preview.expires_at)}.`;
    const sheets = byId('sheetResults'); sheets.replaceChildren(table(['Worksheet', 'Classification', 'Layout Adapter', 'Explanation'], preview.sheets.map(sheet => [
      sheet.sheet_name,
      labels[sheet.type] || sheet.type,
      sheet.adapter_id ? `${sheet.adapter_id} (v${sheet.adapter_version || '1.0'})` : 'None',
      [...sheet.evidence, ...sheet.findings.map(f => f.message)].join(' ')
    ])));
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
      const rfqLabel = candidate.source_rfq_label || (candidate.candidate_id && candidate.candidate_id.includes(':rfq') ? candidate.candidate_id.split(':').pop().toUpperCase() : '');
      const summaryParts = [
        candidate.sheet_name,
        rfqLabel,
        RFQDates.date(payload.date, 'Date unresolved'),
        labels[candidate.status] || candidate.status,
        `${candidate.findings.length} finding(s)`
      ].filter(Boolean);
      details.append(element('summary', summaryParts.join(' · ')));
      const adapterMeta = candidate.adapter_id ? `Adapter: ${candidate.adapter_id} (v${candidate.adapter_version || '1.0'}) · ` : '';
      details.append(element('p', `${adapterMeta}${payload.structures.length} structure(s), ${payload.responses.length} responding CP(s). Sent time: ${RFQDates.dateTime(payload.sent_at.value)}.`));
      details.append(table(
        ['Tenor', 'Band', 'Upper / lower strike', 'BBG premium', 'BBG swap ref', 'Benchmark time'],
        payload.benchmarks.map(b => [
          b.tenor,
          b.band,
          `${formatMarketValue(b.atm_strike) ?? 'Missing'} / ${formatMarketValue(b.lower_strike) ?? 'Missing'}`,
          formatMarketValue(b.premium),
          formatMarketValue(b.swap_ref),
          RFQDates.dateTime(b.valuation_at)
        ])
      ));
      const quotes = payload.responses.flatMap(cp => cp.quotes.map(q => [
        cp.cp,
        q.tenor,
        q.band,
        formatMarketValue(q.premium),
        formatMarketValue(q.swap_ref),
        RFQDates.dateTime(cp.arrival_at.value),
        q.is_synthetic ? 'Synthetic' : 'Supplied'
      ]));
      details.append(table(['CP', 'Tenor', 'Band', 'Premium', 'Swap reference', 'Arrival', 'Origin'], quotes));
      const findings = element('details'); findings.append(element('summary', 'Validation and review findings'));
      findings.append(table(['Severity', 'Field / cell', 'Finding'], candidate.findings.map(f => [f.severity, f.range || 'Worksheet', f.message])));
      details.append(findings);
      const provenance = element('details'); provenance.append(element('summary', 'Original cell values and formula evidence'));
      provenance.append(table(
        ['Cell', 'Original XML value (audit only)', 'Normalized import value', 'Formula', 'Value origin', 'Corrected value', 'Reason'],
        Object.values(candidate.provenance).map(p => [
          p.range,
          p.raw_value,
          typeof p.normalized_value === 'object' ? JSON.stringify(p.normalized_value) : p.normalized_value,
          p.formula || 'Literal',
          p.kind,
          p.corrected_value,
          p.correction?.reason
        ])
      ));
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
    actionButton(confirmation, 'Reload saved preview', async () => await renderPreview(await request(`/api/import-previews/${currentPreview.preview_id}`)));
    const commit = actionButton(confirmation, 'Import confirmed RFQs', async () => {
      const key = `preview-${preview.preview_id}-v${preview.version}`;
      const batch = await request('/api/import-batches', {method:'POST',headers:{'Content-Type':'application/json','Idempotency-Key':key},body:JSON.stringify({preview_id:preview.preview_id,expected_version:preview.version})});
      const updated = await request(`/api/import-previews/${preview.preview_id}`);
      await renderPreview(updated);
      renderBatchResults(batch);
      await refreshBatches();
      byId('importStatus').textContent = `Import committed. ${batch.counts.create} created, ${batch.counts.revision} revised, ${batch.counts.no_change} unchanged, ${batch.counts.skip} skipped.`;
    }); commit.dataset.unavailable = String(!preview.can_commit || preview.state === 'committed'); commit.disabled = commit.dataset.unavailable === 'true';
    if (preview.state === 'committed') {
      confirmation.append(element('p', `Committed batch: ${preview.batch_id}. Re-extract the stored source to start another review.`));
      if (preview.batch_id) {
        try {
          const batch = await request(`/api/import-batches/${preview.batch_id}`);
          renderBatchResults(batch);
        } catch (_) {}
      }
    } else {
      byId('batchResults').replaceChildren();
    }
    byId('previewTitle').focus();
  }
  function renderBatchResults(batch) {
    const root = byId('batchResults');
    root.replaceChildren();
    const panel = element('div', undefined, 'batch-panel');
    const header = element('div', undefined, 'batch-header');
    header.append(element('h3', 'Import Batch Results'));
    const isRolledBack = batch.state === 'rolled_back';
    const statusBadge = element('span', isRolledBack ? 'Rolled Back' : batch.replayed ? 'Replayed' : 'Committed', `batch-badge ${isRolledBack ? 'badge-rolledback' : 'badge-success'}`);
    header.append(statusBadge);
    panel.append(header);

    const meta = element('div', undefined, 'batch-meta');
    meta.append(element('p', `Batch ID: ${batch.batch_id}`));
    meta.append(element('p', `Counts: ${batch.counts.create} created · ${batch.counts.revision} revised · ${batch.counts.no_change} unchanged · ${batch.counts.skip} skipped`));
    meta.append(element('p', `Database: ${batch.state || batch.database_status} · Output status: ${batch.output_status}`));
    if (isRolledBack) meta.append(element('p', 'This batch was rolled back. Its Excel reports describe the historical imported revisions and are marked stale.', 'review-error'));
    panel.append(meta);

    if (batch.items && batch.items.length) {
      const rows = batch.items.map(item => [
        RFQDates.sessionId(item.session_id, 'None'),
        item.action.replace('_', ' '),
        item.prior_revision_id ? item.prior_revision_id.slice(0, 8) + '…' : 'None',
        item.new_revision_id ? item.new_revision_id.slice(0, 8) + '…' : 'None',
        item.action === 'skip' ? 'Unchanged' : item.before_row_version != null ? `v${item.before_row_version} → v${item.after_row_version}` : 'New (v1)',
        item.reason || 'None'
      ]);
      panel.append(element('h4', 'Committed RFQ Items'));
      panel.append(table(['Session ID', 'Action', 'Prior Revision', 'New Revision', 'Row Version', 'Reason'], rows));
    }

    const exportSection = element('div', undefined, 'batch-export-section');
    if (batch.outputs && batch.outputs.length) {
      exportSection.append(element('h4', 'Generated Excel Reports'));
      batch.outputs.forEach(o => {
        const row = element('div', undefined, 'batch-output-row');
        row.append(element('p', `${o.month}: ${o.path}`));
        if (o.sha256) row.append(element('code', `SHA-256: ${o.sha256}`));
        exportSection.append(row);
      });
    }
    if (batch.output_error) {
      exportSection.append(element('p', `Excel output failed: ${batch.output_error}`, 'review-error'));
    }

    actionButton(exportSection, batch.output_status === 'succeeded' ? 'Verify or retry Excel output' : 'Generate Excel output from frozen revisions', async () => {
      const result = await post(`/api/import-batches/${batch.batch_id}/export`, {});
      renderBatchResults(result);
      byId('importStatus').textContent = result.output_status === 'failed'
        ? `Excel output failed: ${result.output_error}`
        : `Excel output generated: ${(result.outputs || []).map(o => o.path).join(' · ')}`;
    });

    panel.append(exportSection);
    root.append(panel);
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
    await renderPreview(preview);
    byId('importStatus').textContent = preview.ready_for_import ? 'Review complete and saved. Check the summary, then import the confirmed RFQs.' : 'Review saved. Resolve the displayed findings before confirmation.';
  }
  function renderCorrections(preview) {
    const root = byId('correctionResults'); root.replaceChildren();
    const panel = element('details'); panel.append(element('summary', 'Correct extracted values (with a reason)')); root.append(panel);
    panel.append(element('p', 'Use the source cell shown in the evidence, for example N17 for premium or Q17 for sent time. Use @rfq_date with DD/MM/YYYY to confirm the intended RFQ date, for example 06/09/2026 for 6 September 2026. Each saved correction resets candidate decisions and acknowledgements.'));
    const sheet = control(panel, 'Worksheet', 'select');
    Array.from(new Set(preview.candidates.map(c => c.sheet_name))).forEach(name => option(sheet, name, name));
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
      const row = element('div'); row.append(element('p', `${c.sheet_name} / ${c.cell}: ${c.value === null ? 'Missing' : c.value === '' ? 'Blank' : c.cell === '@rfq_date' ? RFQDates.date(c.value) : c.value} — ${c.reason}`));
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
    candidate.target_options.forEach(t => option(target, t.session_id, `${RFQDates.date(t.date)} · RFQ ${t.exercise_sequence} · ${RFQDates.sessionId(t.session_id)}${t.deleted ? ' (deleted)' : ''}`, t.deleted));
    target.value = saved.target_session_id || '';
    const reason = control(panel, 'Decision reason'); reason.value = saved.reason || ''; reason.maxLength = 2000;
    const distinct = checkbox(panel, 'This is a separate exercise, even if the date or content matches', saved.distinct_exercise);
    const removals = checkbox(panel, 'I reviewed and accept all removed values in the saved comparison', saved.acknowledge_removals);
    panel.append(element('p', `Saved result: ${(candidate.effective_action || 'undecided').replace('_', ' ')}. Insight policy: ${(candidate.insight_policy || '').replaceAll('_', ' ')}.`));
    if (candidate.proposed_snapshot.insights.length) panel.append(table(['CP', 'Frozen Insight score', 'Source'], candidate.proposed_snapshot.insights.map(i => [i.cp, i.score, RFQDates.sessionId(i.source_session_id, i.source_kind)])));
    if (candidate.diff.length) {
      const display = (present, value) => !present ? 'Absent' : value === null ? 'Missing (null)' : value === '' ? 'Blank' : String(value);
      const comparison = table(['Field', 'Change', 'Existing RFQ', 'Incoming workbook'], candidate.diff.map(d => [d.path, d.change, display(d.existing_present, RFQDates.comparison(d.path, d.existing)), display(d.incoming_present, RFQDates.comparison(d.path, d.incoming))]));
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
    decisionReaders.push(() => action.value ? {candidate_id: candidate.candidate_id, action: action.value, target_session_id: target.value || null, expected_target_token: candidate.target_options.find(t => t.session_id === target.value)?.target_token || null, expected_revision_id:candidate.target_options.find(t => t.session_id === target.value)?.active_revision_id || null, expected_row_version:candidate.target_options.find(t => t.session_id === target.value)?.row_version ?? null, reason: reason.value.trim(), distinct_exercise: distinct.checked, acknowledge_removals: removals.checked, acknowledged_findings: acknowledgements.flatMap(read => read())} : null);
    parent.append(panel);
  }
  async function extract(sourceId) {
    byId('importStatus').textContent = 'Reading the stored source and preparing extraction results…';
    const preview = await post('/api/import-previews', { source_id: sourceId });
    await renderPreview(preview);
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
      entry.append(element('p', `${labels[source.state] || source.state} · ${RFQDates.dateTime(source.created_at)} · Local operator`));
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
  byId('workbookFile').addEventListener('change', updateSelectedFile);
  updateSelectedFile();
  setWorkflowStep(1);
  byId('registerCurrent').addEventListener('click', () => perform(async () => {
    byId('previewPanel').hidden = true;
    byId('importStatus').textContent = 'Snapshotting the configured master workbook…';
    const source = await post('/api/workbook-sources/register-current', {});
    await refresh(); await extract(source.source_id);
  }));
  byId('refreshSources').addEventListener('click', () => perform(refresh));

  async function refreshBatches() {
    const data = await request('/api/import-batches');
    const list = byId('batchHistoryList');
    if (!list) return;
    list.replaceChildren();
    if (!data.batches || !data.batches.length) {
      list.append(element('p', 'No import batches recorded yet.'));
      return;
    }
    data.batches.forEach(batch => {
      const entry = element('div', undefined, 'batch-entry');
      const header = element('div', undefined, 'batch-entry-header');
      const title = element('h3', `Batch ${batch.batch_id.slice(0, 8)}…`);
      title.title = `Full Batch ID: ${batch.batch_id}`;
      header.append(title);
      const isRolledBack = batch.state === 'rolled_back';
      const badge = element('span', isRolledBack ? 'Rolled Back' : 'Committed', `batch-badge ${isRolledBack ? 'badge-rolledback' : 'badge-committed'}`);
      header.append(badge);
      entry.append(header);

      const meta = element('div', undefined, 'batch-entry-meta');
      const createdStr = RFQDates.dateTime(batch.committed_at, 'Unknown date');
      meta.append(element('p', `Source: ${batch.original_filename || 'Unknown source'} · Created: ${createdStr}`));
      if (batch.counts) {
        meta.append(element('p', `Counts: ${batch.counts.create || 0} created · ${batch.counts.revision || 0} revised · ${batch.counts.no_change || 0} unchanged · ${batch.counts.skip || 0} skipped`));
      }
      if (isRolledBack && batch.rollback_info) {
        const rb = batch.rollback_info;
        const rbDate = RFQDates.dateTime(rb.rolled_back_at, 'Unknown');
        meta.append(element('p', `Rolled back: ${rbDate} — Reason: ${rb.reason || 'No reason specified'}`, 'review-error'));
      }
      entry.append(meta);

      const actions = element('div', undefined, 'batch-actions');
      const btn = element('button', isRolledBack ? 'View Rollback Details' : 'Inspect & Rollback', 'btn btn-secondary');
      btn.type = 'button';
      btn.addEventListener('click', () => perform(() => openRollbackPreview(batch.batch_id)));
      actions.append(btn);
      entry.append(actions);
      list.append(entry);
    });
  }

  async function openRollbackPreview(batchId) {
    const preview = await request(`/api/import-batches/${batchId}/rollback-preview`);
    const modal = byId('rollbackModal');
    const body = byId('rollbackModalBody');
    body.replaceChildren();

    const titleEl = byId('rollbackModalTitle');
    titleEl.textContent = `Batch Rollback: ${batchId.slice(0, 8)}…`;

    const summary = element('p', `Batch Status: ${(preview.state || 'unknown').toUpperCase()} · Target Batch: ${batchId}`);
    body.append(summary);

    if (preview.state === 'rolled_back') {
      const banner = element('div', undefined, 'rollback-banner rollback-banner-warning');
      banner.textContent = 'This batch has already been rolled back. Below is the historical compensating record.';
      body.append(banner);
      if (preview.rollback_info) {
        const record = preview.rollback_info;
        body.append(element('p', `Rolled back: ${RFQDates.dateTime(record.rolled_back_at)} · Reason: ${record.reason}`));
        body.append(table(['Session ID', 'Recorded Action', 'Row Version'], record.items.map(item => [RFQDates.sessionId(item.session_id), item.action.replaceAll('_', ' '), `v${item.before_row_version} → v${item.after_row_version}`])));
      }
    } else if (preview.can_rollback) {
      const banner = element('div', undefined, 'rollback-banner rollback-banner-success');
      banner.textContent = 'Safe to roll back. No downstream edits, newer batch revisions, or active dependent Insight sessions exist for this batch.';
      body.append(banner);
    } else {
      const banner = element('div', undefined, 'rollback-banner rollback-banner-danger');
      banner.append(element('strong', 'Rollback is BLOCKED by dependency safeguards.'));
      banner.append(element('p', 'Cascading rollbacks are not permitted. The following conflict(s) must be resolved first:'));
      const list = element('ul', undefined, 'rollback-conflicts-list');
      (preview.blocking_reasons || []).forEach(reason => {
        const li = element('li');
        li.textContent = reason;
        list.append(li);
      });
      banner.append(list);
      body.append(banner);
    }

    if (preview.effects && preview.effects.length) {
      body.append(element('h4', 'Compensating Session Actions'));
      const effectLabels = {deactivate: 'Deactivate (mark deleted)', restore_prior: 'Restore prior revision', none: 'No change'};
      const rows = preview.effects.map(s => [
        RFQDates.sessionId(s.session_id),
        s.status === 'blocked' ? 'Blocked' : effectLabels[s.action] || s.action,
        s.target_revision_id ? s.target_revision_id.slice(0, 8) + '…' : 'None',
        s.current_revision_id ? s.current_revision_id.slice(0, 8) + '…' : 'None',
        s.current_row_version != null ? `v${s.current_row_version}${s.expected_row_version != null ? ` (expected v${s.expected_row_version})` : ''}` : 'Unchanged'
      ]);
      body.append(table(['Session ID', 'Compensating Action', 'Target Revision', 'Active Revision', 'Row Version'], rows));
    }

    if (preview.affected_reports && preview.affected_reports.length) {
      const reportNotice = element('div', undefined, 'rollback-banner rollback-banner-warning');
      reportNotice.append(element('strong', 'Impacted Excel Report Manifests:'));
      const rptList = element('ul', undefined, 'rollback-conflicts-list');
      preview.affected_reports.forEach(r => {
        const li = element('li');
        li.textContent = `${r.report_id}: ${r.output_status}. If rollback completes, this report will be marked stale. Physical file on disk is preserved.`;
        rptList.append(li);
      });
      reportNotice.append(rptList);
      body.append(reportNotice);
    }

    const footer = element('div', undefined, 'rollback-modal-actions');
    const closeBtn = element('button', 'Close', 'btn btn-secondary');
    closeBtn.type = 'button';
    closeBtn.addEventListener('click', () => modal.classList.remove('visible'));
    footer.append(closeBtn);

    if (preview.can_rollback && preview.state !== 'rolled_back') {
      const reasonBox = element('div', undefined, 'rollback-reason-box');
      const reasonLabel = element('label', 'Rollback reason (required, minimum 3 characters):');
      reasonLabel.htmlFor = 'rollbackReasonInput';
      reasonBox.append(reasonLabel);
      const reasonInput = element('textarea');
      reasonInput.id = 'rollbackReasonInput';
      reasonInput.placeholder = 'e.g. Corrected source workbook required due to incorrect benchmark strike inputs...';
      reasonBox.append(reasonInput);
      body.append(reasonBox);

      const reasonError = element('p', '', 'text-danger');
      reasonError.id = 'rollbackReasonError';
      reasonError.setAttribute('role', 'alert');
      reasonInput.setAttribute('aria-describedby', reasonError.id);
      reasonBox.append(reasonError);
      body.append(element('p', 'Undoing this import restores the previous versions of changed RFQs and deactivates RFQs created by this batch. Review the affected RFQs above before confirming.'));
      const confirmBtn = element('button', 'Undo this import', 'btn btn-danger');
      confirmBtn.type = 'button';
      confirmBtn.addEventListener('click', async () => {
        const reason = reasonInput.value.trim();
        if (!reason || reason.length < 3) {
          reasonError.textContent = 'Enter a reason with at least 3 characters.';
          reasonInput.setAttribute('aria-invalid', 'true');
          reasonInput.focus();
          return;
        }
        reasonError.textContent = '';
        reasonInput.removeAttribute('aria-invalid');
        await perform(async () => {
          const idempotencyKey = `rollback-${batchId}-${Date.now()}`;
          const res = await request(`/api/import-batches/${batchId}/rollback`, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json', 'Idempotency-Key': idempotencyKey },
            body: JSON.stringify({ rollback_token: preview.rollback_token, reason })
          });
          modal.classList.remove('visible');
          const deactivated = res.items.filter(item => item.action === 'deactivated').length;
          const restored = res.items.filter(item => item.action === 'restored_prior').length;
          byId('importStatus').textContent = `Batch rolled back. ${deactivated} session(s) deactivated, ${restored} session(s) restored to prior revisions.`;
          if (currentPreview?.batch_id === batchId) renderBatchResults(await request(`/api/import-batches/${batchId}`));
          await refreshBatches();
        });
      });
      footer.append(confirmBtn);
    }

    body.append(footer);
    modal.classList.add('visible');
  }

  byId('refreshBatches')?.addEventListener('click', () => perform(refreshBatches));
  byId('closeRollbackModal')?.addEventListener('click', () => {
    byId('rollbackModal')?.classList.remove('visible');
  });
  byId('rollbackModal')?.addEventListener('click', (e) => {
    if (e.target === byId('rollbackModal')) byId('rollbackModal').classList.remove('visible');
  });

  perform(async () => {
    await refresh();
    await refreshBatches();
    const previewId = new URLSearchParams(location.search).get('preview');
    if (previewId) await renderPreview(await request(`/api/import-previews/${encodeURIComponent(previewId)}`));
  });
})();
