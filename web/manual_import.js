/* ATM worksheets and Flexible logs. Source text is never executable markup. */
(() => {
  'use strict';
  const byId = id => document.getElementById(id);
  const API = '/api/manual-import';
  const ROUND_PAGE_SIZE = 20;
  const ROW_PAGE_SIZE = 50;
  const state = {
    preview: null, batch: null, batchId: null, sourceId: null,
    decisions: new Map(), page: 0, dirty: false, saved: false, stale: false,
    busy: false, operation: '', controller: null, cancelled: false,
    commitAttempt: null, rollbackAttempt: null, rollbackPreview: null,
    maxBytes: 25 * 1024 * 1024, discard: null
  };
  const actions = [['', 'Choose action'], ['create', 'Create RFQ'], ['revision', 'Revise RFQ'],
    ['no_change', 'No change'], ['skip', 'Skip']];
  const rawColumns = [
    ['A · Clip', 'clip'], ['B · Dealer', 'dealer'], ['C · Session date', 'session_date'],
    ['D · Mandate strike', 'mandate_strike'], ['E · Tenor', 'tenor'],
    ['F · Volume/month', 'volume_per_month'], ['G · Mandate premium', 'mandate_premium'],
    ['H · Strikes', 'strikes'], ['I · BBG premium', 'bbg_premium'], ['J · BBG swap', 'bbg_swap'],
    ['K · BBG time', 'bbg_time'], ['L · CP', 'cp'], ['M · Initial premium', 'premium_initial'],
    ['N · Final premium', 'premium_final'], ['O · CP swap', 'swap_ref'],
    ['P · Type', 'quote_type'], ['Q · Request time', 'rfq_t'], ['R · Quote time', 'rfq_a']
  ];

  function el(tag, text, className) {
    const node = document.createElement(tag);
    if (text !== undefined) node.textContent = String(text);
    if (className) node.className = className;
    return node;
  }
  function showStatus(message) { byId('importStatus').textContent = message; }
  function showError(error) {
    const box = byId('importError');
    box.textContent = globalThis.RFQUI?.errorMessage(error) || error.message || String(error); box.hidden = false; box.focus();
  }
  function clearError() { byId('importError').hidden = true; }
  function text(value) {
    if (value === undefined) return 'Absent';
    if (value === null) return 'Missing';
    if (value === '') return 'Blank';
    return typeof value === 'object' ? JSON.stringify(value) : String(value);
  }
  function date(value) { return RFQDates.date(value, 'Missing'); }
  function instant(value) {
    const source = value && typeof value === 'object' ? value.value : value;
    // A source timestamp without an offset is explicitly MYT, never the browser timezone.
    const canonical = /^\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}:\d{2}(?:\.\d+)?$/.test(String(source))
      ? `${source}+08:00` : source;
    return RFQDates.dateTime(canonical, 'Missing');
  }
  function price(value) {
    const cell = el('span');
    if (value === null || value === undefined || value === '') { cell.textContent = text(value); return cell; }
    const raw = String(value);
    const numeric = Number(raw);
    cell.append(el('span', Number.isFinite(numeric) ? numeric.toFixed(2) : raw));
    const exact = el('small', `Original: ${raw}`, 'import-note');
    cell.append(el('br'), exact); cell.title = raw;
    return cell;
  }
  function table(headers, rows, label) {
    const wrap = el('div', undefined, 'import-table-wrap comparison-table');
    wrap.tabIndex = 0; wrap.setAttribute('role', 'region'); wrap.setAttribute('aria-label', label);
    const grid = el('table'); grid.append(el('caption', label));
    const head = el('thead'), heading = el('tr');
    headers.forEach(name => { const cell = el('th', name); cell.scope = 'col'; heading.append(cell); });
    head.append(heading); grid.append(head);
    const body = el('tbody');
    rows.forEach(values => {
      const row = el('tr');
      values.forEach(value => { const cell = el('td'); cell.append(value instanceof Node ? value : document.createTextNode(text(value))); row.append(cell); });
      body.append(row);
    });
    grid.append(body); wrap.append(grid); return wrap;
  }
  function list(parent, values) {
    if (!Array.isArray(values) || !values.length) return;
    const items = el('ul', undefined, 'rollback-conflicts-list');
    values.forEach(value => items.append(el('li', typeof value === 'object' ? (value.message || text(value)) : value)));
    parent.append(items);
  }
  function option(select, value, label, disabled = false) {
    const item = el('option', label); item.value = value; item.disabled = disabled; select.append(item);
  }
  function button(parent, label, handler) {
    const node = el('button', label, 'btn btn-secondary'); node.type = 'button';
    node.addEventListener('click', handler); parent.append(node); return node;
  }
  function field(parent, labelText, id, type = 'text') {
    const label = el('label', labelText, 'review-control'); label.htmlFor = id;
    const input = el(type === 'select' ? 'select' : 'input'); input.id = id;
    if (type !== 'select') input.type = type;
    input.dataset.review = 'true'; input.setAttribute('aria-describedby', `${id}-error`);
    label.append(input); parent.append(label);
    const error = el('p', undefined, 'review-error'); error.id = `${id}-error`; error.hidden = true; parent.append(error);
    return input;
  }
  function invalid(input, errorId, message) {
    const error = byId(errorId); error.textContent = message; error.hidden = !message;
    input.setAttribute('aria-invalid', String(Boolean(message)));
  }
  function clearValidation() {
    document.querySelectorAll('[aria-invalid="true"]').forEach(input => {
      input.setAttribute('aria-invalid', 'false');
      const error = byId(input.getAttribute('aria-describedby'));
      if (error) error.hidden = true;
    });
    ['fileError', 'sheetError', 'termsError'].forEach(id => { byId(id).hidden = true; });
  }
  function selectedTarget(candidate, decision) {
    return (candidate.target_options || []).find(target => String(target.session_id) === decision.target_session_id);
  }
  function hasMatch(candidate) {
    return (candidate.target_options || []).some(target => Number(target.match_count) >= 1);
  }
  function committed() { return Boolean(state.batchId || state.preview?.batch_id || state.preview?.state === 'committed'); }
  function isAtm() { return state.preview?.mode === 'atm_sheet'; }
  function locked() { return !state.preview || committed() || state.stale || Boolean(state.commitAttempt); }
  function needsTerms() {
    return !state.preview || state.preview.candidates.some(candidate => state.decisions.get(candidate.candidate_id)?.action !== 'skip');
  }
  function updateControls() {
    document.querySelectorAll('button, input, select, textarea').forEach(input => {
      if (input.matches('[data-theme-toggle]')) return;
      input.disabled = state.busy || input.dataset.unavailable === 'true' || (input.dataset.review === 'true' && locked());
    });
    const hasPreview = Boolean(state.preview);
    ['workbookFile', 'sheetName', 'previewButton'].forEach(id => { byId(id).disabled = state.busy || hasPreview || Boolean(state.commitAttempt) || Boolean(state.batchId); });
    byId('cancelUpload').disabled = state.busy ? state.operation !== 'upload' : hasPreview || Boolean(state.batchId);
    byId('resetButton').hidden = !hasPreview && !state.batchId;
    byId('resetButton').disabled = state.busy || Boolean(state.commitAttempt || state.rollbackAttempt);
    byId('saveReview').disabled = state.busy || locked();
    byId('refreshMatches').disabled = state.busy || !hasPreview || committed() || Boolean(state.commitAttempt);
    byId('reloadPreview').disabled = state.busy || !hasPreview;
    byId('checkPreview').disabled = state.busy || !hasPreview;
    byId('previousRounds').disabled = state.busy || state.page === 0;
    byId('nextRounds').disabled = state.busy || !hasPreview || (state.page + 1) * ROUND_PAGE_SIZE >= state.preview.candidates.length;
    const canCommit = hasPreview && state.saved && !state.dirty && !state.stale && !committed()
      && state.preview.ready_for_import === true && state.preview.can_commit === true
      && (!needsTerms() || byId('manualTerms').checked);
    byId('commitButton').disabled = state.busy || (!state.commitAttempt && !canCommit);
    byId('commitButton').textContent = state.commitAttempt ? 'Retry same import' : 'Import reviewed changes';
    const count = state.preview?.automatic_summary?.importable || 0;
    const formulaPending = isAtm() && state.preview?.automatic_summary?.formula_results > 0 && !byId('confirmFormulaResults').checked;
    byId('quickImport').disabled = state.busy || committed() || (!state.commitAttempt && !state.stale && (state.dirty || !count || formulaPending));
    byId('confirmFormulaResults').disabled = state.busy || committed() || Boolean(state.commitAttempt);
    byId('quickImport').textContent = state.commitAttempt ? 'Retry same import' : state.stale ? 'Recheck matches'
      : state.dirty ? 'Use reviewed changes below' : count ? `Import new data (${count} ${count === 1 ? 'RFQ' : 'RFQs'})` : 'No new data to import';
    ['chooseAnother', 'importAnother'].forEach(id => { byId(id).disabled = state.busy || Boolean(state.commitAttempt || state.rollbackAttempt); });
    byId('staleNotice').hidden = !state.stale;
    byId('commitRecovery').hidden = !state.commitAttempt;
    if (state.commitAttempt) byId('commitRecovery').textContent = 'Import outcome is not yet confirmed. Check the saved preview or retry the same import. The retry uses the same key.';
    byId('commitHelp').textContent = committed() ? 'A batch is recorded for this review. Check its state below.'
      : state.commitAttempt ? 'Keep this preview open until the import outcome is confirmed.'
      : state.dirty ? 'Unsaved choices. Save & compare before importing.'
      : canCommit ? 'Review saved. Check the counts and differences, then import explicitly.'
      : 'Save your choices and resolve any review errors before importing.';
    byId('reloadBatch').disabled = state.busy || !state.batchId;
    byId('inspectRollback').disabled = state.busy || !state.batchId || state.batch?.state === 'rolled_back' || Boolean(state.rollbackAttempt);
    ['rollbackReason', 'rollbackConfirm'].forEach(id => { byId(id).disabled = state.busy || Boolean(state.rollbackAttempt); });
    byId('rollbackButton').disabled = state.busy || (!state.rollbackAttempt && (!state.rollbackPreview?.can_rollback || !state.rollbackPreview.rollback_token));
    byId('rollbackButton').textContent = state.rollbackAttempt ? 'Retry same rollback' : 'Roll back batch';
    byId('cancelRollback').disabled = state.busy || Boolean(state.rollbackAttempt);
    byId('manualImport').setAttribute('aria-busy', String(state.busy));
  }
  function markDirty() { state.dirty = true; updateControls(); }
  function previewUrl() { return `${API}/previews/${encodeURIComponent(state.preview.preview_id)}`; }
  function batchUrl() { return `${API}/batches/${encodeURIComponent(state.batchId)}`; }
  function syncUrl() {
    const url = new URL(location.href);
    ['preview', 'batch', 'commit_version'].forEach(key => url.searchParams.delete(key));
    if (state.preview) url.searchParams.set('preview', state.preview.preview_id);
    if (state.batchId) url.searchParams.set('batch', state.batchId);
    if (state.commitAttempt) url.searchParams.set('commit_version', state.commitAttempt.body.expected_version);
    history.replaceState(null, '', url.pathname + url.search + url.hash);
    if (state.preview) byId('previewRecovery').href = `${url.pathname}?preview=${encodeURIComponent(state.preview.preview_id)}`;
    if (state.batchId) byId('batchRecovery').href = `${url.pathname}?batch=${encodeURIComponent(state.batchId)}`;
  }
  async function request(url, options = {}) {
    const controller = new AbortController();
    const abort = () => controller.abort();
    const outer = state.controller?.signal;
    if (outer?.aborted) controller.abort();
    outer?.addEventListener('abort', abort, { once: true });
    const timer = setTimeout(abort, 45000);
    try {
      const response = await fetch(url, { ...options, signal: controller.signal, credentials: 'same-origin' });
      let data;
      try { data = await response.json(); }
      catch (_) { const error = new Error('The server response could not be read. Check the saved state before retrying.'); error.status = response.status; throw error; }
      if (!response.ok) {
        const error = new Error(data.message || data.error?.message || (typeof data.error === 'string' ? data.error : `Request failed (${response.status}).`));
        error.status = response.status; error.code = data.code || data.error?.code; throw error;
      }
      if (controller.signal.aborted) throw new Error('The request ended before its outcome was confirmed.');
      return data;
    } catch (error) {
      if (error.name === 'AbortError') throw new Error('The request timed out. Check the saved state before retrying.');
      throw error;
    } finally {
      clearTimeout(timer); outer?.removeEventListener('abort', abort);
    }
  }
  function post(url, body, key) {
    const headers = { 'Content-Type': 'application/json' };
    if (key) headers['Idempotency-Key'] = key;
    return request(url, { method: 'POST', headers, body: JSON.stringify(body) });
  }
  async function perform(operation, work) {
    if (state.busy) return;
    state.busy = true; state.operation = operation; state.cancelled = false;
    state.controller = new AbortController(); clearError(); updateControls();
    let failure;
    try { await work(); }
    catch (error) {
      if (!state.cancelled) {
        failure = error;
        if (error.status === 409 && !state.commitAttempt && !committed()) { state.stale = true; state.saved = false; }
        if (!state.commitAttempt && operation !== 'commit' && operation !== 'rollback') showStatus('The request did not complete. Review the error and try again.');
      }
    } finally {
      state.busy = false; state.operation = ''; state.controller = null; updateControls();
      if (failure) showError(failure);
    }
  }
  function guarded(work, trigger) {
    if (state.busy) return;
    if (!state.dirty) { work(); return; }
    state.discard = { work, trigger }; byId('discardPanel').hidden = false; byId('keepEditing').focus();
  }
  function newDecision(candidate) {
    const saved = candidate.decision || candidate.automatic_import?.decision || {};
    return { candidate_id: candidate.candidate_id, action: saved.action || '',
      target_session_id: saved.target_session_id == null ? '' : String(saved.target_session_id),
      reason: saved.reason || '', distinct_exercise: saved.distinct_exercise === true,
      confirmed_order_rows: new Set((saved.confirmed_order_rows || []).filter(Number.isInteger)) };
  }
  function acceptPreview(preview, fromSave = false) {
    if (!['manual_log', 'atm_sheet'].includes(preview.mode) || !Array.isArray(preview.candidates) || !preview.preview_id || !Number.isInteger(preview.version))
      throw new Error('This upload preview is not supported. Check the file again.');
    state.preview = preview; state.page = 0; state.stale = !preview.automatic_summary; state.dirty = false;
    byId('sourcePanel').open = false;
    byId('sourcePanel').querySelector('summary').textContent = preview.source_name || 'Workbook';
    state.saved = fromSave || (preview.ready_for_import === true && preview.can_commit === true);
    state.decisions = new Map(preview.candidates.map(candidate => [candidate.candidate_id, newDecision(candidate)]));
    byId('manualTerms').checked = fromSave ? byId('manualTerms').checked : preview.confirm_manual_terms === true;
    byId('confirmFormulaResults').checked = preview.confirm_formula_results === true;
    byId('manualReviewControls').hidden = isAtm();
    byId('confirmationResults').hidden = isAtm();
    byId('advancedTitle').textContent = isAtm() ? 'View RFQ details' : 'Details & corrections';
    byId('advancedHelp').textContent = isAtm() ? 'Saved prices stay unchanged. Correct a flagged value in Excel and upload the worksheet again.'
      : 'Optional. Use this only to inspect records, approve an Order price, or make a reasoned correction.';
    if (preview.batch_id) rememberBatch(preview.batch_id);
    byId('previewPanel').hidden = committed();
    renderAutomaticSummary();
    byId('decisionCounts').textContent = countText(preview.decision_counts);
    const errors = byId('reviewErrors'); errors.replaceChildren(); list(errors, preview.review_errors);
    renderRounds(); syncUrl(); updateControls();
  }
  function renderAutomaticSummary() {
    const summary = state.preview.automatic_summary || {};
    const count = summary.importable || 0;
    byId('previewTitle').textContent = count ? 'Ready to import' : summary.attention ? 'Some RFQs need attention' : 'Already up to date';
    const countRfqs = state.preview.candidates.length;
    byId('previewSummary').textContent = `${isAtm() ? 'ATM' : 'Flexible'} · ${countRfqs} ${countRfqs === 1 ? 'RFQ' : 'RFQs'} · ${summary.records || 0} records checked`;
    byId('updateOption').hidden = isAtm() || Boolean(state.commitAttempt) || committed();
    byId('allowUpdates').checked = Boolean(state.preview.allow_updates);
    byId('quickImportHelp').textContent = state.preview.allow_updates
      ? 'Changed values on saved RFQs will be saved as new revisions (previous revisions are kept). New RFQs and missing records are added.'
      : 'Saved prices stay unchanged. Only new RFQs and missing records will be added.';
    byId('formulaConfirmation').hidden = !isAtm() || !summary.formula_results;
    byId('formulaHelp').textContent = `${summary.formula_results || 0} saved formula results will be used. ${summary.synthetic_quotes || 0} calculated quotes remain labelled synthetic. Excel formulas are not recalculated during upload.`;
    const root = byId('automaticSummary'); root.replaceChildren();
    for (const [label, value] of [['New RFQs', summary.create], ['Add to existing', summary.append], ...(isAtm() ? [] : [['Update changed values', summary.update]]), ['Already saved', summary.duplicate]]) {
      const item = el('div'); item.append(el('dt', label), el('dd', value || 0)); root.append(item);
    }
    const warnings = [];
    if (summary.duplicate) warnings.push(`${summary.duplicate} duplicate ${summary.duplicate === 1 ? 'RFQ' : 'RFQs'} will be skipped.`);
    if (summary.duplicate_rows) {
      const shown = (summary.duplicate_row_details || []).slice(0, 6).join(', ');
      const more = summary.duplicate_rows > 6 ? ` and ${summary.duplicate_rows - 6} more` : '';
      warnings.push(`${summary.duplicate_rows} repeated worksheet ${summary.duplicate_rows === 1 ? 'row was' : 'rows were'} ignored${shown ? `: row ${shown}${more}` : ''}. Check the sheet if this was not intended.`);
    }
    if (summary.update) {
      const shown = (summary.update_details || []).slice(0, 4).map(c => `${c.cp} ${c.structure} ${c.field}: ${text(c.old)} → ${text(c.new)}`).join('; ');
      warnings.push(`${summary.update} ${summary.update === 1 ? 'RFQ has' : 'RFQs have'} changed values that will be saved as a new revision${shown ? ` (${shown}${(summary.update_details || []).length > 4 ? '; …' : ''})` : ''}. Previous values are kept and can be rolled back.`);
    }
    if (summary.attention) warnings.push(`${summary.attention} ${summary.attention === 1 ? 'RFQ needs' : 'RFQs need'} attention and will not be imported. Other new data can still be added.${!isAtm() && !state.preview.allow_updates && state.preview.candidates.some(c => c.changes?.length) ? ' Some of them only have changed values: tick “Update changed values” below if these are corrections.' : ''}`);
    if (summary.blank_volume_rows) warnings.push(`${summary.blank_volume_rows} ${summary.blank_volume_rows === 1 ? 'record has' : 'records have'} no Volume/Mo in the sheet and will be saved without a quantity.`);
    if (summary.initial_from_final_rows) warnings.push(`${summary.initial_from_final_rows} ${summary.initial_from_final_rows === 1 ? 'record has' : 'records have'} no Prem.Init; Prem.Fin will be used.`);
    if (summary.untimed_rows) warnings.push(`${summary.untimed_rows} ${summary.untimed_rows === 1 ? 'record has' : 'records have'} no RFQ.T or RFQ.A in the sheet and will be saved without ${summary.untimed_rows === 1 ? 'that time' : 'those times'}; no response time is calculated for ${summary.untimed_rows === 1 ? 'it' : 'them'}.`);
    if (summary.bbg_untimed_rows) warnings.push(`${summary.bbg_untimed_rows} ${summary.bbg_untimed_rows === 1 ? 'record has' : 'records have'} a BBG premium but no BBG Time. The premium is saved but held for review and not used in rankings until a time is added.`);
    if (summary.second_dealer_rows) warnings.push(`${summary.second_dealer_rows} ${summary.second_dealer_rows === 1 ? 'row lists' : 'rows list'} a second dealer on a clip. The extra dealer is kept in the import evidence.`);
    if (summary.separate_round_rows) warnings.push(`${summary.separate_round_rows} ${summary.separate_round_rows === 1 ? 'record repeats' : 'records repeat'} quotes already logged under another clip. Each of those clips is recorded as its own request (RFQ), not skipped as a duplicate.`);
    byId('automaticWarning').hidden = !warnings.length;
    byId('automaticWarning').textContent = warnings.join(' ');
    byId('orderNotice').hidden = !summary.order_rows;
    byId('orderNotice').textContent = `${summary.order_rows || 0} Order ${summary.order_rows === 1 ? 'record' : 'records'} will be stored for review, not included in comparisons until confirmed as CP prices.`;
    const attention = byId('attentionResults'); attention.replaceChildren();
    if (summary.attention) button(attention, 'Review flagged RFQs', () => {
      const index = state.preview.candidates.findIndex(c => c.automatic_import?.status === 'attention');
      if (index < 0) return;
      byId('advancedReview').open = true; state.page = Math.floor(index / ROUND_PAGE_SIZE); renderRounds();
      const details = byId('candidateResults').children[index % ROUND_PAGE_SIZE];
      details.open = true; details.dispatchEvent(new Event('toggle')); details.querySelector('summary').focus();
    });
  }
  function countText(counts) {
    return Object.entries(counts || {}).map(([key, value]) => `${key.replaceAll('_', ' ')}: ${text(value)}`).join(' · ') || 'No saved counts yet.';
  }
  function renderRounds() {
    const root = byId('candidateResults'); root.replaceChildren();
    const candidates = state.preview.candidates;
    const start = state.page * ROUND_PAGE_SIZE;
    byId('roundRange').textContent = candidates.length ? `Rounds ${start + 1}–${Math.min(start + ROUND_PAGE_SIZE, candidates.length)} of ${candidates.length}` : 'No rounds found.';
    if (!candidates.length) root.append(el('p', 'No rounds are available. Choose another workbook.'));
    candidates.slice(start, start + ROUND_PAGE_SIZE).forEach((candidate, index) => {
      const decision = state.decisions.get(candidate.candidate_id);
      const details = el('details');
      const status = {new:'New', append:'Add missing records', update:'Update changed values', duplicate:'Already saved', attention:'Needs attention'}[candidate.automatic_import?.status] || 'Review';
      details.append(el('summary', `${date(candidate.snapshot?.date)} · ${candidate.records ?? candidate.manual_records?.length ?? 0} records · ${status}`));
      let built = false;
      details.addEventListener('toggle', () => {
        if (details.open && !built) { built = true; (isAtm() ? renderAtmRound : renderRound)(candidate, decision, details, start + index); updateControls(); }
      });
      root.append(details);
    });
  }
  function renderAtmRound(candidate, decision, parent) {
    parent.classList.add('atm-import-details');
    const snapshot = candidate.snapshot;
    parent.append(el('p', candidate.automatic_import?.reason || 'Review the source worksheet.'));
    parent.append(el('p', `${candidate.sheet_name} · Request: ${instant(snapshot.sent_at)} · ${snapshot.structures.length} structures`, 'import-note'));
    parent.append(el('p', 'ATM strikes use each counterparty’s swap reference and the quoted protection width.', 'import-note'));
    const issues = candidate.findings.filter(f => !['TWO_DIGIT_YEAR', 'ASSUMED_CONTEXT', 'CP_STRIKES_DERIVED_FROM_ATM', 'PARTIAL_COVERAGE', 'SYNTHETIC_QUOTE', 'FORMULA_CACHE_UNVERIFIED'].includes(f.code));
    list(parent, issues.map(f => `${f.range || 'Worksheet'}: ${f.message}`));
    const rows = snapshot.responses.flatMap(r => r.quotes.map(q => ({cp:r.cp, arrival:r.arrival_at, ...q})));
    pagedTable(parent, rows, ['Counterparty', 'Tenor', 'Upper / lower strike', 'Premium (USD/bbl)', 'Response time', 'Source'],
      row => [row.cp, row.tenor, `${row.atm_strike ?? '—'} / ${row.lower_strike ?? '—'}`, price(row.premium), instant(row.arrival), row.is_synthetic ? 'Calculated / synthetic' : 'CP quote'], 'ATM quote records');
  }
  function renderRound(candidate, decision, parent, index) {
    const prefix = `round-${index}`;
    parent.append(el('p', `Session date: ${date(candidate.snapshot?.date)} · First request: ${instant(candidate.snapshot?.sent_at)}`));
    parent.append(el('p', `Worksheet: ${candidate.sheet_name} · Physical rows: ${(candidate.source_rows || []).join(', ')}`, 'import-note'));
    if (candidate.automatic_import?.reason) parent.append(el('p', candidate.automatic_import.reason, 'import-note'));
    if (candidate.changes?.length) list(parent, candidate.changes.map(c => `${c.cp} · ${c.structure} · ${c.field}: ${text(c.old)} → ${text(c.new)}`));
    const controls = el('fieldset'); controls.append(el('legend', 'Round decision'));
    const action = field(controls, 'Action', `${prefix}-action`, 'select');
    actions.forEach(([value, label]) => option(action, value, label, value === 'create' && hasMatch(candidate)));
    action.value = decision.action;
    if (hasMatch(candidate)) controls.append(el('p', 'A matching RFQ exists. Choose a target or Skip.', 'import-note'));
    const target = field(controls, 'Target RFQ', `${prefix}-target`, 'select'); option(target, '', 'Choose target');
    (candidate.target_options || []).forEach(item => option(target, String(item.session_id),
      `${date(item.date)} · RFQ ${item.exercise_sequence ?? '—'}${item.match_count ? ' · matches' : ''}${item.deleted ? ' · deleted' : ''}`, item.deleted));
    target.value = decision.target_session_id;
    const reason = field(controls, 'Reason', `${prefix}-reason`); reason.value = decision.reason; reason.maxLength = 2000;
    const distinct = field(controls, 'This is a distinct exercise on the same date', `${prefix}-distinct`, 'checkbox'); distinct.checked = decision.distinct_exercise;
    controls.append(el('p', 'Give a reason for a revision or a distinct exercise on the same date.', 'import-note'));
    function setTargetAvailability() {
      target.dataset.unavailable = String(!['revision', 'no_change'].includes(decision.action));
    }
    action.addEventListener('change', () => {
      decision.action = action.value;
      if (!['revision', 'no_change'].includes(action.value)) { decision.target_session_id = ''; target.value = ''; }
      setTargetAvailability(); markDirty();
    });
    target.addEventListener('change', () => { decision.target_session_id = target.value; markDirty(); });
    reason.addEventListener('input', () => { decision.reason = reason.value; markDirty(); });
    distinct.addEventListener('change', () => { decision.distinct_exercise = distinct.checked; markDirty(); });
    setTargetAvailability(); parent.append(controls);
    const reviewErrors = candidate.decision ? candidate.review_errors || [] : [];
    const errors = el('div'); list(errors, reviewErrors); list(errors, candidate.acknowledgements_required); parent.append(errors);
    if (reviewErrors.length) {
      errors.id = `${prefix}-review-errors`; action.setAttribute('aria-invalid', 'true');
      action.setAttribute('aria-describedby', `${prefix}-action-error ${errors.id}`);
    }
    if (candidate.diff?.length) {
      const diff = el('details'); diff.append(el('summary', `${candidate.diff.length} saved differences`));
      let shown = false;
      diff.addEventListener('toggle', () => {
        if (diff.open && !shown) { shown = true; pagedTable(diff, candidate.diff, ['Field', 'Existing', 'Incoming'],
          item => [item.path, RFQDates.comparison(item.path || '', item.existing), RFQDates.comparison(item.path || '', item.incoming)], 'Saved comparison'); }
      }); parent.append(diff);
    } else parent.append(el('p', 'No saved field differences.', 'import-note'));
    renderRecords(candidate, decision, parent, prefix);
  }
  function pagedTable(parent, records, headers, row, label) {
    let page = 0;
    const nav = el('div', undefined, 'import-actions'), range = el('span'), content = el('div');
    const previous = button(nav, 'Previous rows', () => { page--; draw(); }); nav.append(range);
    const next = button(nav, 'Next rows', () => { page++; draw(); });
    parent.append(nav, content);
    function draw() {
      const start = page * ROW_PAGE_SIZE;
      range.textContent = records.length ? `${start + 1}–${Math.min(start + ROW_PAGE_SIZE, records.length)} of ${records.length} rows` : 'No rows';
      previous.dataset.unavailable = String(page === 0);
      next.dataset.unavailable = String((page + 1) * ROW_PAGE_SIZE >= records.length);
      content.replaceChildren(table(headers, records.slice(start, start + ROW_PAGE_SIZE).map(row), label)); updateControls();
    }
    draw();
  }
  function renderRecords(candidate, decision, parent, prefix) {
    const records = candidate.manual_records || [];
    parent.append(el('p', 'Scroll the table to review every field. Order confirmation applies only to the physical row shown.', 'import-note'));
    const headers = ['Row', 'CP', 'Tenor', 'Bought strike', 'Sold strike', 'Quantity', 'Initial premium', 'Final premium', 'CP swap', 'Type', 'Request (MYT)', 'Quote (MYT)', 'BBG premium', 'BBG swap', 'Valuation (MYT)', 'CP price review'];
    pagedTable(parent, records, headers, record => {
      const physical = record.workbook_row;
      let confirmation = el('span', record.quote_type === 'Order' ? 'Pending' : 'Included');
      if (record.quote_type === 'Order') {
        confirmation = el('label', 'Confirmed CP price', 'review-control');
        const check = el('input'); check.type = 'checkbox'; check.id = `${prefix}-order-${physical}`;
        check.dataset.review = 'true'; check.checked = decision.confirmed_order_rows.has(physical);
        check.dataset.unavailable = String(!Number.isInteger(physical));
        check.setAttribute('aria-label', `Confirmed CP price · ${candidate.sheet_name} row ${physical} · ${record.cp}`);
        confirmation.htmlFor = check.id; confirmation.prepend(check);
        check.addEventListener('change', () => {
          if (check.checked) decision.confirmed_order_rows.add(physical); else decision.confirmed_order_rows.delete(physical);
          markDirty();
        });
      }
      return [physical, record.cp, record.original_record?.tenor, price(record.buy), price(record.sell), record.quantity,
        price(record.premium_initial), price(record.premium_final), price(record.swap_ref), record.quote_type,
        instant(record.requested_at), instant(record.quoted_at), price(record.bbg_premium), price(record.bbg_swap), instant(record.valuation_at), confirmation];
    }, 'Manual quote records');
    const raw = el('details'); raw.append(el('summary', 'Original A:R values'));
    let shown = false;
    raw.addEventListener('toggle', () => {
      if (raw.open && !shown) {
        shown = true;
        pagedTable(raw, records, ['Row', ...rawColumns.map(([label]) => label)], record =>
          [record.workbook_row, ...rawColumns.map(([, key]) => record.original_record?.[key])], 'Original workbook values (exact precision)');
      }
    }); parent.append(raw);
  }
  function decisionPayload(candidate) {
    const decision = state.decisions.get(candidate.candidate_id), target = selectedTarget(candidate, decision);
    const targetsExisting = ['revision', 'no_change'].includes(decision.action);
    return { candidate_id: candidate.candidate_id, action: decision.action,
      target_session_id: targetsExisting ? decision.target_session_id || null : null,
      expected_target_token: targetsExisting ? target?.target_token ?? null : null,
      expected_revision_id: targetsExisting ? target?.active_revision_id ?? null : null,
      expected_row_version: targetsExisting ? target?.row_version ?? null : null,
      reason: decision.reason.trim(), distinct_exercise: decision.distinct_exercise,
      confirmed_order_rows: [...decision.confirmed_order_rows].sort((a, b) => a - b) };
  }
  function validateReview() {
    clearValidation();
    const candidates = state.preview.candidates;
    let problem;
    for (let index = 0; index < candidates.length; index++) {
      const candidate = candidates[index], decision = state.decisions.get(candidate.candidate_id);
      const target = selectedTarget(candidate, decision);
      const sameDate = (candidate.target_options || []).some(item => item.date === candidate.snapshot?.date);
      if (!decision.action) problem = ['action', 'Choose an action for this round.'];
      else if (decision.action === 'create' && hasMatch(candidate)) problem = ['action', 'A matching RFQ exists. Choose a target or Skip.'];
      else if (['revision', 'no_change'].includes(decision.action) && (!target || target.deleted)) problem = ['target', 'Choose an active target RFQ.'];
      else if (decision.action === 'create' && sameDate && !decision.distinct_exercise) problem = ['distinct', 'Confirm this is a distinct exercise on the same date.'];
      else if ((decision.action === 'revision' || (decision.action === 'create' && (sameDate || decision.distinct_exercise))) && !decision.reason.trim()) problem = ['reason', 'Enter a reason for this decision.'];
      if (problem) {
        state.page = Math.floor(index / ROUND_PAGE_SIZE); renderRounds();
        const details = byId('candidateResults').children[index % ROUND_PAGE_SIZE]; details.open = true;
        // toggle is asynchronous; build now so validation can focus its actual field.
        details.dispatchEvent(new Event('toggle'));
        updateControls(); const input = byId(`round-${index}-${problem[0]}`);
        invalid(input, `${input.id}-error`, problem[1]); input.focus(); return false;
      }
    }
    if (needsTerms() && !byId('manualTerms').checked) {
      invalid(byId('manualTerms'), 'termsError', 'Confirm the date policy and CP price review before saving.'); byId('manualTerms').focus(); return false;
    }
    return true;
  }
  async function saveReview() {
    if (locked() || state.busy || !validateReview()) return;
    await perform('save', async () => {
      showStatus('Saving review and comparing rounds…');
      const preview = await post(`${previewUrl()}/decisions`, { expected_version: state.preview.version,
        decisions: state.preview.candidates.map(decisionPayload), confirm_manual_terms: byId('manualTerms').checked });
      acceptPreview(preview, true);
      showStatus(preview.ready_for_import ? 'Review saved. Check the comparison, then import reviewed RFQs.' : 'Review saved. Resolve the displayed errors before importing.');
      byId('previewTitle').focus();
    });
  }
  async function loadPreview() {
    const preview = await request(previewUrl()); acceptPreview(preview);
    if (preview.batch_id) await loadBatch();
    return preview;
  }
  function makeAttempt(id, version) {
    return { key: `manual-preview-${id}-v${version}`, body: { preview_id: id, expected_version: version } };
  }
  function rememberBatch(id) {
    state.batchId = String(id); state.commitAttempt = null; state.saved = false; state.dirty = false;
    byId('sourcePanel').open = false;
    byId('previewPanel').hidden = true;
    byId('batchPanel').hidden = false; byId('batchIdentity').textContent = `Batch ID: ${state.batchId}`; syncUrl();
  }
  async function loadBatch() {
    const batch = await request(batchUrl()); state.batch = batch; renderBatch(batch);
    if (batch.state === 'rolled_back') {
      state.rollbackAttempt = null; state.rollbackPreview = null; byId('rollbackPanel').hidden = true;
      showStatus('Batch rolled back. Check the recorded items below.');
    }
    return batch;
  }
  function renderBatch(batch) {
    const root = byId('batchResults'); root.replaceChildren();
    const counts = batch.counts || {}, summary = batch.automatic_summary;
    const added = summary?.create ?? counts.create ?? 0, appended = summary?.append ?? counts.revision ?? 0;
    const duplicates = summary?.duplicate ?? counts.no_change ?? 0, held = summary?.attention ?? counts.skip ?? 0;
    byId('batchTitle').textContent = batch.state === 'rolled_back' ? 'Import undone' : 'Import complete';
    root.append(el('p', `${added} new ${added === 1 ? 'RFQ' : 'RFQs'} added · ${appended} updated with missing records · ${duplicates} ${duplicates === 1 ? 'duplicate' : 'duplicates'} skipped${held ? ` · ${held} held for review` : ''}`));
    if (batch.committed_at) root.append(el('p', `Recorded: ${instant(batch.committed_at)}`));
    list(root, batch.errors);
    if (batch.items?.length) {
      const results = el('details'); results.append(el('summary', 'View imported RFQs')); root.append(results);
      pagedTable(results, batch.items, ['RFQ', 'Result'],
        item => [RFQDates.sessionId(item.session_id), item.action.replaceAll('_', ' ')], 'Import results');
      const audit = el('details'); audit.append(el('summary', 'Revision details'));
      let shown = false;
      audit.addEventListener('toggle', () => {
        if (audit.open && !shown) { shown = true; pagedTable(audit, batch.items,
          ['RFQ', 'Prior revision', 'New revision', 'Before version', 'After version', 'Reason'],
          item => [RFQDates.sessionId(item.session_id), item.prior_revision_id, item.new_revision_id,
            item.before_row_version, item.after_row_version, item.reason], 'Revision audit'); }
      }); results.append(audit);
    }
  }
  async function commit(automatic = false) {
    if (state.busy) return;
    if (automatic && state.stale && !state.commitAttempt) { await refreshMatches(); return; }
    if (!state.commitAttempt && byId(automatic ? 'quickImport' : 'commitButton').disabled) return;
    await perform('commit', async () => {
      if (automatic && !state.commitAttempt) {
        showStatus('Checking new records and skipping duplicates…');
        try {
          const preview = await post(`${previewUrl()}/decisions`, {expected_version:state.preview.version,
            automatic:true, confirm_manual_terms:true, confirm_formula_results:byId('confirmFormulaResults').checked,
            allow_updates:!isAtm() && byId('allowUpdates').checked});
          acceptPreview(preview, true);
          if (!preview.can_commit || !preview.ready_for_import) throw new Error('The new records could not pass validation. No RFQs were imported.');
        } catch (error) {
          showStatus('No RFQs were imported. Recheck matches or review the error.'); throw error;
        }
      }
      if (state.commitAttempt) {
        try { await loadPreview(); } catch (_) { /* Same-key retry remains safe if the status check is unavailable. */ }
        if (state.batchId) { showStatus('A batch is recorded for this import. Check its state below.'); return; }
      }
      state.commitAttempt ||= makeAttempt(state.preview.preview_id, state.preview.version);
      const attempt = state.commitAttempt; syncUrl(); updateControls();
      showStatus('Importing RFQs…');
      try {
        const batch = await post(`${API}/batches`, attempt.body, attempt.key);
        if (!batch.batch_id) throw new Error('The response did not include a batch ID. Check the saved preview.');
        rememberBatch(batch.batch_id); state.batch = batch; renderBatch(batch);
        showStatus(automatic ? (state.preview?.allow_updates ? 'Import complete. Changed values were saved as new revisions; previous values are kept.' : 'Import complete. Saved prices were not overwritten.') : 'Reviewed changes imported.');
        try { await loadPreview(); } catch (error) { showError(new Error(`Batch ${state.batchId} is recorded, but its preview could not be refreshed. ${error.message}`)); }
        byId('batchTitle').focus();
      } catch (error) {
        showStatus('Import outcome is not yet confirmed. Checking the saved preview…');
        try {
          await loadPreview();
          if (state.batchId) { showStatus('A batch is recorded for this import. Check its state below.'); return; }
        } catch (checkError) {
          if (state.batchId) throw new Error(`Batch ${state.batchId} is recorded. Its details could not be loaded: ${checkError.message}`);
        }
        if (error.status >= 400 && error.status < 500 && ![408, 429].includes(error.status)) {
          state.commitAttempt = null; state.saved = false;
          if (error.status === 409) state.stale = true;
          showStatus('The server rejected this import. Review the error before trying again.'); syncUrl();
        } else showStatus('Import outcome is not yet confirmed. Check the saved preview or retry the same import.');
        throw error;
      }
    });
  }
  async function inspectRollback() {
    await perform('inspect rollback', async () => {
      const preview = await post(`${batchUrl()}/rollback-preview`, {}); state.rollbackPreview = preview;
      const root = byId('rollbackResults'); root.replaceChildren();
      root.append(el('p', `Batch ${state.batchId} · ${preview.state || 'Unknown state'}`));
      root.append(el('p', preview.can_rollback ? 'Review the effects and enter a reason before confirming rollback.' : 'Rollback is unavailable. Review the conflicts below.', preview.can_rollback ? 'import-note' : 'review-error'));
      list(root, preview.conflicts); list(root, preview.blocking_reasons);
      if (preview.effects?.length) pagedTable(root, preview.effects, ['Session', 'Effect', 'Status', 'Target revision', 'Active revision', 'Row version'],
        effect => [RFQDates.sessionId(effect.session_id), effect.action, effect.status, effect.target_revision_id, effect.current_revision_id, effect.current_row_version], 'Rollback effects');
      list(root, preview.affected_reports);
      byId('rollbackPanel').hidden = false; byId('rollbackForm').hidden = !preview.can_rollback || !preview.rollback_token;
      byId('rollbackReason').value = ''; byId('rollbackConfirm').checked = false;
      byId('rollbackTitle').focus(); showStatus('Rollback preview loaded. No rollback has been requested.');
    });
  }
  async function rollback() {
    if (state.busy) return;
    if (!state.rollbackAttempt) {
      if (!state.rollbackPreview?.can_rollback || !state.rollbackPreview.rollback_token) return;
      const reason = byId('rollbackReason').value.trim();
      invalid(byId('rollbackReason'), 'rollbackReasonError', reason.length < 3 ? 'Enter a reason of at least 3 characters.' : '');
      invalid(byId('rollbackConfirm'), 'rollbackConfirmError', !byId('rollbackConfirm').checked ? 'Confirm the rollback effects for this batch.' : '');
      if (reason.length < 3) { byId('rollbackReason').focus(); return; }
      if (!byId('rollbackConfirm').checked) { byId('rollbackConfirm').focus(); return; }
      state.rollbackAttempt = { key: `manual-rollback-${state.batchId}-${state.rollbackPreview.rollback_token}`,
        body: { reason, rollback_token: state.rollbackPreview.rollback_token } };
    }
    await perform('rollback', async () => {
      const attempt = state.rollbackAttempt; showStatus('Requesting rollback…');
      try {
        await post(`${batchUrl()}/rollback`, attempt.body, attempt.key);
        state.rollbackAttempt = null; state.rollbackPreview = null; byId('rollbackPanel').hidden = true;
        showStatus('Rollback recorded. Refreshing the batch…'); await loadBatch();
      } catch (error) {
        try { if ((await loadBatch()).state === 'rolled_back') return; } catch (_) { /* Keep the batch ID and frozen retry request. */ }
        if (error.status >= 400 && error.status < 500 && ![408, 429].includes(error.status)) {
          state.rollbackAttempt = null; state.rollbackPreview = null; byId('rollbackForm').hidden = true;
          showStatus('The server rejected the rollback. Review rollback again for a fresh check.');
        } else showStatus('Rollback outcome is not yet confirmed. Refresh the batch or retry the same rollback.');
        throw error;
      }
    });
  }
  function updateFileName() {
    const file = byId('workbookFile').files?.[0], label = byId('selectedFileName');
    label.textContent = file ? `${file.name} · ${(file.size / 1024 / 1024).toFixed(2)} MiB` : 'No workbook selected';
    label.classList.toggle('is-selected', Boolean(file));
  }
  async function upload(event) {
    event.preventDefault(); if (state.busy || state.preview || state.batchId) return;
    clearValidation();
    const file = byId('workbookFile').files?.[0];
    const problem = !file || !/\.xlsx$/i.test(file.name) ? 'Choose an .xlsx workbook.'
      : !file.size ? 'The workbook is empty. Choose another file.'
      : file.size > state.maxBytes ? `Choose a workbook no larger than ${(state.maxBytes / 1024 / 1024).toFixed(0)} MiB.` : '';
    invalid(byId('workbookFile'), 'fileError', problem);
    if (problem) { byId('workbookFile').focus(); return; }
    await perform('upload', async () => {
      showStatus('Uploading workbook…');
      if (!state.sourceId) {
        const body = new FormData(); body.append('file', file);
        const source = await request(`${API}/sources`, { method: 'POST', body });
        if (!source.source_id) throw new Error('The upload response did not include a source ID.');
        state.sourceId = source.source_id;
        const names = Array.isArray(source.sheet_names) ? source.sheet_names : [];
        byId('sheetName').replaceChildren(); option(byId('sheetName'), '', 'Choose a worksheet');
        names.forEach(name => option(byId('sheetName'), name, name));
        byId('sheetControl').hidden = names.length < 2; byId('sheetHelp').hidden = names.length < 2;
        if (names.length === 1) byId('sheetName').value = names[0];
        if (names.length > 1) { showStatus('Choose the worksheet containing your RFQs.'); byId('sheetName').focus(); return; }
      }
      if (state.cancelled) return;
      showStatus('Checking worksheet format and saved RFQs…');
      const payload = { source_id: state.sourceId };
      if (byId('sheetName').value !== '') payload.sheet_name = byId('sheetName').value;
      try {
        const preview = await post(`${API}/previews`, payload);
        if (state.cancelled) return;
        acceptPreview(preview); showStatus('File checked. No RFQs have been imported yet.'); byId('previewTitle').focus();
      } catch (error) {
        if (['SHEET_SELECTION_REQUIRED', 'INVALID_SHEET_SELECTION'].includes(error.code)) invalid(byId('sheetName'), 'sheetError', 'Choose the worksheet containing your RFQs.');
        throw error;
      }
    });
  }
  function reset() {
    state.preview = null; state.batch = null; state.batchId = null; state.sourceId = null;
    state.decisions.clear(); state.dirty = false; state.saved = false; state.stale = false;
    state.rollbackPreview = null; state.page = 0;
    byId('uploadForm').reset(); byId('manualTerms').checked = false; byId('confirmFormulaResults').checked = false;
    byId('sourcePanel').open = true;
    byId('advancedReview').open = false; byId('sheetControl').hidden = true; byId('sheetHelp').hidden = true;
    byId('sheetName').replaceChildren(); option(byId('sheetName'), '', 'Choose a worksheet');
    ['previewPanel', 'batchPanel', 'rollbackPanel'].forEach(id => { byId(id).hidden = true; });
    byId('candidateResults').replaceChildren(); byId('batchResults').replaceChildren();
    clearError(); clearValidation(); updateFileName(); syncUrl(); updateControls();
    showStatus('Choose a workbook to start.'); byId('workbookFile').focus();
  }
  byId('uploadForm').addEventListener('submit', upload);
  byId('workbookFile').addEventListener('change', () => {
    state.sourceId = null; byId('sheetControl').hidden = true; byId('sheetHelp').hidden = true;
    clearValidation(); updateFileName();
  });
  byId('sheetName').addEventListener('change', () => {
    invalid(byId('sheetName'), 'sheetError', '');
    if (state.sourceId && byId('sheetName').value && !state.busy) byId('uploadForm').requestSubmit();
  });
  byId('cancelUpload').addEventListener('click', () => {
    if (state.busy && state.operation === 'upload') { state.cancelled = true; state.controller.abort(); }
    state.sourceId = null; byId('uploadForm').reset(); updateFileName(); clearValidation(); showStatus('Upload cancelled. Choose a workbook to start.');
  });
  byId('resetButton').addEventListener('click', () => guarded(reset, byId('resetButton')));
  ['chooseAnother', 'importAnother'].forEach(id => byId(id).addEventListener('click', () => guarded(reset, byId(id))));
  byId('keepEditing').addEventListener('click', () => {
    const trigger = state.discard?.trigger; state.discard = null; byId('discardPanel').hidden = true; trigger?.focus();
  });
  byId('discardChanges').addEventListener('click', () => {
    const work = state.discard?.work; state.discard = null; byId('discardPanel').hidden = true;
    if (work) { state.dirty = false; work(); }
  });
  byId('reviewForm').addEventListener('submit', event => { event.preventDefault(); if (!event.isComposing) saveReview(); });
  byId('manualTerms').addEventListener('change', markDirty);
  byId('confirmFormulaResults').addEventListener('change', updateControls);
  function changePage(delta) { state.page += delta; renderRounds(); updateControls(); byId('previewTitle').focus(); }
  byId('previousRounds').addEventListener('click', () => changePage(-1));
  byId('nextRounds').addEventListener('click', () => changePage(1));
  byId('reloadPreview').addEventListener('click', () => guarded(() => perform('reload', async () => { await loadPreview(); showStatus(state.commitAttempt ? 'Import outcome is not yet confirmed. Retry the same import or check again.' : 'Saved preview loaded.'); }), byId('reloadPreview')));
  byId('checkPreview').addEventListener('click', () => guarded(() => perform('check', async () => {
    await loadPreview(); showStatus(state.batchId ? 'A batch is recorded. Check its state below.' : state.commitAttempt ? 'No batch is recorded in the preview yet. The import outcome remains unconfirmed; retry the same import or check again.' : 'Saved preview loaded.');
  }), byId('checkPreview')));
  async function refreshMatches() {
    await perform('refresh', async () => {
    const latest = await request(previewUrl());
    const preview = await post(`${previewUrl()}/decisions`, { expected_version: latest.version, refresh_matches: true });
    acceptPreview(preview); state.saved = false; byId('manualTerms').checked = false;
    showStatus('Matches rechecked. Only clear new records are ready to import.');
    });
  }
  byId('refreshMatches').addEventListener('click', () => guarded(refreshMatches, byId('refreshMatches')));
  byId('allowUpdates').addEventListener('change', () => guarded(async () => {
    await perform('refresh', async () => {
      const latest = await request(previewUrl());
      const preview = await post(`${previewUrl()}/decisions`, { expected_version: latest.version, refresh_matches: true, allow_updates: byId('allowUpdates').checked });
      acceptPreview(preview); state.saved = false; byId('manualTerms').checked = false;
      showStatus(preview.allow_updates ? 'Changed values will be updated. Review the summary, then import.' : 'Saved prices stay unchanged.');
    });
  }, byId('allowUpdates')));
  byId('commitButton').addEventListener('click', () => commit(false));
  byId('quickImport').addEventListener('click', () => commit(true));
  byId('reloadBatch').addEventListener('click', () => perform('batch', loadBatch));
  byId('inspectRollback').addEventListener('click', inspectRollback);
  byId('rollbackForm').addEventListener('submit', event => { event.preventDefault(); if (!event.isComposing) rollback(); });
  byId('cancelRollback').addEventListener('click', () => { byId('rollbackPanel').hidden = true; state.rollbackPreview = null; byId('inspectRollback').focus(); });
  document.querySelectorAll('a').forEach(link => link.addEventListener('click', event => {
    if (state.dirty && !event.ctrlKey && !event.metaKey && !event.shiftKey && event.button === 0) {
      event.preventDefault(); guarded(() => location.assign(link.href), link);
    }
  }));
  window.addEventListener('beforeunload', event => {
    if (state.dirty || state.commitAttempt || state.rollbackAttempt || (state.busy && ['save', 'commit', 'rollback'].includes(state.operation))) {
      event.preventDefault(); event.returnValue = '';
    }
  });
  updateFileName(); updateControls();
  perform('load', async () => {
    const params = new URLSearchParams(location.search), id = params.get('preview'), batchId = params.get('batch');
    if (id) {
      // Only IDs and a version enter the URL. Raw workbook data never enters browser storage.
      const version = Number(params.get('commit_version'));
      if (params.has('commit_version') && Number.isSafeInteger(version) && version > 0) state.commitAttempt = makeAttempt(id, version);
      const preview = await request(`${API}/previews/${encodeURIComponent(id)}`); acceptPreview(preview);
      showStatus(state.commitAttempt ? 'Import outcome is not yet confirmed. Check the preview or retry the same import.' : 'Saved upload preview loaded.');
      if (state.batchId) await loadBatch();
    } else if (batchId) { rememberBatch(batchId); await loadBatch(); }
    else {
      const sourceInfo = await request(`${API}/sources`);
      if (Number.isSafeInteger(sourceInfo.max_upload_bytes) && sourceInfo.max_upload_bytes > 0) state.maxBytes = Math.min(state.maxBytes, sourceInfo.max_upload_bytes);
      byId('fileHelp').textContent = `.xlsx · up to ${state.maxBytes / 1024 / 1024} MiB · original ATM worksheet or Flexible quote log.`;
    }
  });
})();
