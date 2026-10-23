/* Counterparty settings. Server owns effective dates, history and permissions. */
(() => {
  const formatDate = value => {
    const match = String(value || '').match(/^(\d{4})-(\d{2})-(\d{2})$/);
    return match ? match[3] + '-' + match[2] + '-' + match[1] : String(value || '—');
  };
  const esc = value => String(value ?? '').replace(/[&<>"']/g, char =>
    ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' })[char]);
  const paths = {
    people: '<circle cx="9" cy="7" r="4"/><path d="M16 21v-2a4 4 0 0 0-4-4H6a4 4 0 0 0-4 4v2m20 0v-2a4 4 0 0 0-3-3.87M15 3.13a4 4 0 0 1 0 7.75"/>',
    close: '<path d="m18 6-12 12M6 6l12 12"/>',
    search: '<circle cx="10.5" cy="10.5" r="7.5"/><path d="m16 16 5 5"/>',
    plus: '<path d="M12 5v14M5 12h14"/>',
    back: '<path d="m12 19-7-7 7-7M5 12h14"/>',
    refresh: '<path d="M20 7v5h-5M4 17v-5h5M6 7a7 7 0 0 1 12-2l2 3M4 16l2 3a7 7 0 0 0 12-2"/>',
    lock: '<rect x="4" y="10" width="16" height="11" rx="2"/><path d="M8 10V6a4 4 0 0 1 8 0v4"/>',
    info: '<circle cx="12" cy="12" r="9"/><path d="M12 11v6M12 7h.01"/>',
    success: '<circle cx="12" cy="12" r="9"/><path d="m8 12 3 3 5-6"/>',
    error: '<path d="m10.3 3.9-8 14a2 2 0 0 0 1.7 3h16a2 2 0 0 0 1.7-3l-8-14a2 2 0 0 0-3.4 0ZM12 9v4m0 4h.01"/>',
    history: '<path d="M3 3v5h5M3 8a9 9 0 1 1-1 7M12 7v5l3 2"/>'
  };
  const icon = name => '<svg class="cp-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true" focusable="false">' + paths[name] + '</svg>';
  const names = ['code', 'name', 'classification', 'active', 'effective_from', 'reason'];
  const fieldMarkup = (name, label, control, help = '') =>
    '<label class="cp-field"><span class="cp-label-text">' + label + '</span>' + control +
    (help ? '<span class="cp-help-text" id="cpHelp-' + name + '">' + help + '</span>' : '') +
    '<span class="cp-field-error" id="cpError-' + name + '" data-error="' + name + '" hidden></span></label>';
  const described = name => ' aria-describedby="cpHelp-' + name + ' cpError-' + name + '"';
  const dialog = document.createElement('dialog');
  dialog.className = 'cp-dialog';
  dialog.setAttribute('aria-labelledby', 'cpDirectoryTitle');
  dialog.setAttribute('aria-describedby', 'cpDirectoryNotice');
  dialog.innerHTML = [
    '<header class="cp-header"><div class="cp-header__title-group"><span class="cp-header__icon">' + icon('people') + '</span>',
    '<div><h2 id="cpDirectoryTitle" class="cp-header__title">Counterparties</h2><p class="cp-header__meta" data-count>Loading directory…</p></div></div>',
    '<button type="button" class="cp-close-btn" data-close aria-label="Close counterparties" title="Close (Esc)">' + icon('close') + '</button></header>',
    '<p class="cp-notice-banner" id="cpDirectoryNotice">' + icon('info') + '<span>Changes apply to new RFQs from the effective date. Existing RFQs keep their saved details.</span></p>',
    '<div class="cp-alert-wrapper"><div data-message role="status" aria-live="polite" hidden></div></div>',
    '<div class="cp-layout"><section class="cp-panel--list" aria-label="Counterparty directory"><div class="cp-toolbar"><div class="cp-toolbar__row">',
    '<div class="cp-search-wrap">' + icon('search') + '<input type="search" class="input-field" data-search placeholder="Search code or name" aria-label="Search counterparties" autocomplete="off" autofocus>',
    '<button type="button" class="cp-search-clear" data-clear-search aria-label="Clear search" title="Clear search" hidden>' + icon('close') + '</button></div>',
    '<div class="cp-toolbar__actions"><button class="btn btn-secondary btn-sm" type="button" data-refresh>' + icon('refresh') + '<span>Refresh</span></button>',
    '<button class="btn btn-primary btn-sm" type="button" data-add disabled>' + icon('plus') + '<span>Add counterparty</span></button></div></div>',
    '<div class="cp-filter-pills" role="group" aria-label="Filter counterparties">',
    [['all', 'All <span data-count-all>0</span>'], ['isda', 'ISDA'], ['non-isda', 'Non-ISDA'], ['active', 'Active'], ['inactive', 'Inactive']]
      .map(([value, label]) => '<button type="button" class="cp-filter-pill' + (value === 'all' ? ' active' : '') + '" data-filter="' + value + '" aria-pressed="' + (value === 'all') + '">' + label + '</button>').join(''),
    '</div></div><div class="cp-table-container" tabindex="0" aria-label="Counterparty list"><table class="cp-table">',
    '<thead><tr><th scope="col">Counterparty</th><th scope="col">Category</th><th scope="col">Status</th><th scope="col"><span class="cp-sr-only">Actions</span></th></tr></thead>',
    '<tbody data-tbody><tr><td colspan="4" class="cp-empty-state">Loading directory…</td></tr></tbody></table></div>',
    '<div class="cp-list-footer"><span data-results role="status" aria-live="polite"></span><button type="button" class="btn btn-secondary btn-sm" data-more hidden>Show more</button></div></section>',
    '<section class="cp-panel--detail" aria-labelledby="cpDetailTitle" hidden><header class="cp-detail-header">',
    '<button type="button" class="cp-back-btn" data-back>' + icon('back') + '<span>Back to counterparties</span></button>',
    '<h3 id="cpDetailTitle" class="cp-form-title" data-form-title tabindex="-1">Add counterparty</h3><p class="cp-detail-description" data-detail-description></p>',
    '<button type="button" class="btn btn-secondary btn-sm cp-detail-refresh" data-refresh-detail hidden>Refresh directory</button>',
    '<div class="cp-detail-tabs" role="tablist" aria-label="Counterparty details">',
    '<button type="button" class="cp-detail-tab active" id="cpDetailsTab" data-detail-tab="form" role="tab" aria-selected="true" aria-controls="cpTabForm">Details</button>',
    '<button type="button" class="cp-detail-tab" id="cpHistoryTab" data-detail-tab="history" role="tab" aria-selected="false" aria-controls="cpTabHistory" tabindex="-1">' + icon('history') + '<span>Change history</span><span class="cp-tab-count" data-history-count-tab>0</span></button></div></header>',
    '<div class="cp-detail-body"><div class="cp-tab-panel active" id="cpTabForm" data-tab-panel="form" role="tabpanel" aria-labelledby="cpDetailsTab"><form class="cp-form" novalidate>',
    fieldMarkup('code', 'Counterparty code <span class="cp-lock-badge" data-lock-badge hidden>' + icon('lock') + 'Fixed</span>',
      '<input name="code" class="input-field" required maxlength="24" autocomplete="off" spellcheck="false" placeholder="e.g. CP_A"' + described('code') + '>',
      '1–24 letters, numbers, /, _ or -. The code cannot be renamed.'),
    fieldMarkup('name', 'Display name', '<input name="name" class="input-field" required maxlength="100" autocomplete="off" placeholder="Counterparty name" aria-describedby="cpError-name">'),
    '<div class="cp-field-row">',
    fieldMarkup('classification', 'Legal category', '<select name="classification" class="input-field" required aria-describedby="cpError-classification"><option value="">Select category</option><option value="ISDA">ISDA</option><option value="Non-ISDA">Non-ISDA</option></select>'),
    fieldMarkup('active', 'Panel status', '<select name="active" class="input-field" required aria-describedby="cpError-active"><option value="true">Active</option><option value="false">Inactive</option></select>'),
    '</div>',
    fieldMarkup('effective_from', 'Effective date', '<input name="effective_from" type="date" class="input-field" required' + described('effective_from') + '>', 'Today or later. Applies to newly created RFQs.'),
    fieldMarkup('reason', 'Reason for change', '<textarea name="reason" class="input-field" required maxlength="500" rows="4" placeholder="Why is this change needed?"' + described('reason') + '></textarea>', 'Required. Saved in the change history.'),
    '<p class="cp-parser-notice" data-parser-notice>' + icon('info') + '<span>New counterparties use adaptive parsing. Review extracted quotes before approval.</span></p>',
    '<div class="cp-form-actions"><button class="btn btn-primary" type="submit" data-btn-save>Save changes</button><button class="btn btn-secondary" type="button" data-btn-cancel>Cancel</button></div></form></div>',
    '<div class="cp-tab-panel" id="cpTabHistory" data-tab-panel="history" role="tabpanel" aria-labelledby="cpHistoryTab" hidden>',
    '<div class="cp-history-header"><h4 class="cp-history-title">Change history</h4><span class="cp-history-count" data-history-count></span></div><div class="cp-timeline" data-history-timeline></div></div></div></section></div>'
  ].join('');
  document.body.append(dialog);
  const q = selector => dialog.querySelector(selector);
  const form = q('form');
  const field = name => form.elements.namedItem(name);
  const searchInput = q('[data-search]');
  const clearSearch = q('[data-clear-search]');
  const tbody = q('[data-tbody]');
  const table = q('.cp-table-container');
  const detail = q('.cp-panel--detail');
  const detailBody = q('.cp-detail-body');
  const message = q('[data-message]');
  const trigger = document.getElementById('manageCounterpartiesBtn');
  const tabs = [...dialog.querySelectorAll('[data-detail-tab]')];
  let data = null, editing = null, saving = false, loading = false, confirming = false;
  let requestSequence = 0, baseline = '', currentFilter = 'all', rowLimit = 50;
  let listScroll = 0, returnCode = null, messageTimeout = null, composition = false, requiresRefresh = false;
  // Native selects/date picker keep platform-owned popup behavior. Search/filter
  // state is transient within this dialog, with no URL or persistent storage.
  const draft = () => JSON.stringify(names.map(name => field(name).value));
  const isDirty = () => !detail.hidden && !data?.read_only && draft() !== baseline;
  const blocked = () => saving || confirming || loading;

  function showMessage(text, type = 'info') {
    if (type === 'error') text = globalThis.RFQUI?.errorMessage(text) || text;
    clearTimeout(messageTimeout);
    message.hidden = !text;
    message.className = 'cp-alert cp-alert--' + type;
    message.setAttribute('role', type === 'error' ? 'alert' : 'status');
    message.innerHTML = text ? icon(type === 'success' ? 'success' : type === 'error' ? 'error' : 'info') + '<span>' + esc(text) + '</span>' : '';
    if (text && type === 'success') messageTimeout = setTimeout(() => { message.hidden = true; }, 6500);
  }
  function updateControls() {
    q('[data-add]').disabled = blocked() || !data || !!data.read_only || requiresRefresh;
    q('[data-refresh]').disabled = blocked();
    q('[data-refresh]').setAttribute('aria-busy', String(loading));
    q('[data-refresh-detail]').hidden = !requiresRefresh;
    q('[data-refresh-detail]').disabled = blocked();
    for (const selector of ['[data-close]', '[data-back]', '[data-btn-cancel]']) q(selector).disabled = saving || confirming;
    names.forEach(name => { field(name).disabled = saving || confirming || !!data?.read_only; });
    const save = q('[data-btn-save]');
    save.disabled = blocked() || !data || !!data.read_only || requiresRefresh;
    save.setAttribute('aria-busy', String(saving));
    save.textContent = saving ? 'Saving…' : editing ? 'Save changes' : 'Add counterparty';
    save.hidden = !!data?.read_only;
    q('[data-btn-cancel]').textContent = data?.read_only ? 'Back to counterparties' : 'Cancel';
    form.setAttribute('aria-busy', String(saving));
    tbody.querySelectorAll('[data-edit]').forEach(button => { button.disabled = blocked() || requiresRefresh; });
  }
  // Reuse the app's confirmation. A legacy div overlay must enter this native
  // dialog's top layer; all directory siblings are inert until it resolves.
  async function ask(options) {
    const modal = document.getElementById('confirmModal');
    if (typeof showConfirmDialog !== 'function' || !modal) {
      showMessage('Confirmation is unavailable. Your changes are still here. Try reopening the page.', 'error');
      return false;
    }
    const restoreFocus = document.activeElement;
    const marker = document.createComment('counterparty confirmation return');
    const native = modal.tagName === 'DIALOG';
    const siblings = [...dialog.children].map(element => [element, element.inert]);
    let cancel = null;
    const onKey = event => {
      if (native) return;
      if (event.key === 'Escape') {
        event.preventDefault();
        event.stopImmediatePropagation();
        cancel?.click();
      } else if (event.key === 'Tab') {
        const controls = [...modal.querySelectorAll('button, input, select, textarea, a[href], [tabindex]')]
          .filter(element => !element.disabled && element.tabIndex >= 0 && element.getClientRects().length);
        const index = controls.indexOf(document.activeElement);
        if (controls.length && (index < 0 || (event.shiftKey ? index === 0 : index === controls.length - 1))) {
          event.preventDefault();
          (event.shiftKey ? controls[controls.length - 1] : controls[0]).focus();
        }
      }
    };
    confirming = true;
    updateControls();
    try {
      if (!native) {
        modal.before(marker);
        siblings.forEach(([element]) => { element.inert = true; });
        dialog.append(modal);
        dialog.addEventListener('keydown', onKey, true);
      }
      const answer = showConfirmDialog(options);
      cancel = document.getElementById('confirmModalCancelBtn');
      cancel?.focus();
      return await answer;
    } finally {
      dialog.removeEventListener('keydown', onKey, true);
      if (!native) {
        marker.replaceWith(modal);
        siblings.forEach(([element, inert]) => { element.inert = inert; });
      }
      confirming = false;
      updateControls();
      if (dialog.open && restoreFocus?.isConnected) restoreFocus.focus();
    }
  }
  async function discardChanges() {
    return !isDirty() || await ask({ title: 'Discard unsaved changes?',
      message: 'Your counterparty changes have not been saved.', actionText: 'Discard changes', isDanger: true });
  }
  function clearErrors() {
    names.forEach(name => {
      field(name).removeAttribute('aria-invalid');
      q('[data-error="' + name + '"]').hidden = true;
    });
  }
  function validate() {
    clearErrors();
    const values = Object.fromEntries(names.map(name => [name, field(name).value.trim()]));
    const errors = {};
    if (!/^[A-Z0-9][A-Z0-9/_-]{0,23}$/.test(values.code.toUpperCase())) errors.code = 'Enter 1–24 letters or numbers; /, _ and - are allowed after the first character.';
    if (!values.name || values.name.length > 100) errors.name = 'Enter a display name, up to 100 characters.';
    if (!['ISDA', 'Non-ISDA'].includes(values.classification)) errors.classification = 'Select ISDA or Non-ISDA.';
    if (!['true', 'false'].includes(values.active)) errors.active = 'Select Active or Inactive.';
    const date = /^\d{4}-\d{2}-\d{2}$/.test(values.effective_from) ? new Date(values.effective_from + 'T00:00:00Z') : null;
    if (!date || !Number.isFinite(date.getTime()) || date.toISOString().slice(0, 10) !== values.effective_from) errors.effective_from = 'Enter a valid effective date.';
    else if (values.effective_from < field('effective_from').min) errors.effective_from = 'Choose ' + formatDate(field('effective_from').min) + ' or later.';
    if (!values.reason || values.reason.length > 500) errors.reason = 'Enter a reason for this change, up to 500 characters.';
    Object.entries(errors).forEach(([name, text]) => {
      field(name).setAttribute('aria-invalid', 'true');
      const error = q('[data-error="' + name + '"]');
      error.textContent = text;
      error.hidden = false;
    });
    const first = names.find(name => errors[name]);
    if (first) {
      switchTab('form');
      showMessage('Check the highlighted fields.', 'error');
      field(first).focus();
      return null;
    }
    return { ...values, active: values.active === 'true', expected_version: editing ? data.latest[editing].id : null };
  }
  function switchTab(tabId, focus = false) {
    tabs.forEach(tab => {
      const selected = tab.dataset.detailTab === tabId;
      tab.classList.toggle('active', selected);
      tab.setAttribute('aria-selected', String(selected));
      tab.tabIndex = selected ? 0 : -1;
      if (selected && focus) tab.focus();
    });
    dialog.querySelectorAll('[data-tab-panel]').forEach(panel => {
      panel.hidden = panel.dataset.tabPanel !== tabId;
      panel.classList.toggle('active', !panel.hidden);
    });
    detailBody.scrollTop = 0;
  }
  const badge = category => '<span class="cp-badge cp-badge--' +
    (category === 'ISDA' ? 'isda' : category === 'Non-ISDA' ? 'non-isda' : 'neutral') + '">' + esc(category || 'Unclassified') + '</span>';
  function renderHistory(code) {
    const history = q('[data-history-timeline]');
    const records = (data.history || []).filter(row => row.code === code);
    q('[data-history-count]').textContent = records.length + (records.length === 1 ? ' record' : ' records');
    q('[data-history-count-tab]').textContent = String(records.length);
    history.replaceChildren();
    if (!records.length) history.innerHTML = '<p class="cp-empty-state">No saved changes yet.</p>';
    for (const change of records) {
      const item = document.createElement('article');
      item.className = 'cp-timeline-item';
      const starting = change.effective_from === '0001-01-01';
      const recorded = window.RFQDates?.dateTime ? window.RFQDates.dateTime(change.recorded_at) : String(change.recorded_at || 'Not recorded');
      item.innerHTML = '<div class="cp-timeline-top"><span class="cp-timeline-date">' +
        (starting ? 'Starting record' : 'Effective ' + esc(formatDate(change.effective_from))) + '</span>' +
        badge(change.classification) + '<span class="cp-badge cp-badge--' + (change.active ? 'active' : 'inactive') + '">' + (change.active ? 'Active' : 'Inactive') + '</span></div>' +
        '<p class="cp-timeline-name">' + esc(change.name || change.code) + '</p><p class="cp-timeline-reason">' + esc(change.reason || 'No reason recorded.') + '</p>' +
        (starting ? '<p class="cp-help-text">Initial directory record; earlier changes are unavailable.</p>' : '') +
        '<dl class="cp-history-evidence"><div><dt>Recorded by</dt><dd>' + esc(change.actor || 'Not recorded') + '</dd></div>' +
        '<div><dt>Recorded at</dt><dd>' + esc(recorded) + '</dd></div><div><dt>Change ID</dt><dd>' + esc(change.id ?? 'Not recorded') + '</dd></div></dl>';
      history.append(item);
    }
  }
  function restoreListFocus() {
    const previous = [...tbody.querySelectorAll('[data-edit]')].find(button => button.dataset.edit === returnCode);
    (previous || searchInput).focus({ preventScroll: true });
    table.scrollTop = listScroll;
  }
  function showDirectory(focus = true) {
    editing = null;
    detail.hidden = true;
    dialog.classList.remove('cp-dialog--detail');
    clearErrors();
    render();
    if (focus) restoreListFocus();
  }
  async function edit(code = null) {
    if (blocked() || !data || requiresRefresh || (!code && data.read_only)) return;
    if (!detail.hidden && editing === code) return;
    if (!await discardChanges()) return;
    if (detail.hidden) listScroll = table.scrollTop;
    const row = code ? data.latest[code] : null;
    if (code && !row) return;
    returnCode = code;
    editing = code;
    form.reset();
    clearErrors();
    showMessage(data.read_only ? 'View only. Counterparty changes are disabled.' : '');
    q('[data-form-title]').textContent = row ? (data.read_only ? 'View ' : 'Edit ') + code : 'Add counterparty';
    q('[data-detail-description]').textContent = row?.effective_from > data.today
      ? 'Showing the latest scheduled details, effective ' + formatDate(row.effective_from) + '.'
      : data.read_only ? 'Saved details and complete change history.' : 'All fields are required. Changes are saved to the history.';
    field('code').value = row?.code || '';
    field('code').readOnly = !!row;
    q('[data-lock-badge]').hidden = !row;
    field('name').value = row?.name || '';
    field('classification').value = row?.classification || '';
    field('active').value = row ? String(!!row.active) : 'true';
    field('effective_from').min = row?.effective_from > data.today ? row.effective_from : data.today;
    field('effective_from').value = data.read_only && row ? row.effective_from : field('effective_from').min;
    field('reason').value = data.read_only && row ? row.reason || '' : '';
    q('#cpHelp-effective_from').textContent = row?.effective_from > data.today
      ? 'Choose ' + formatDate(row.effective_from) + ' or later, after the latest scheduled change.' : 'Today or later. Applies to newly created RFQs.';
    q('[data-parser-notice]').hidden = !!row;
    tabs[1].hidden = !row;
    renderHistory(code);
    switchTab('form');
    baseline = draft();
    detail.hidden = false;
    dialog.classList.add('cp-dialog--detail');
    render();
    q('[data-form-title]').focus();
  }
  function render() {
    clearSearch.hidden = !searchInput.value;
    tbody.replaceChildren();
    if (!data) {
      tbody.innerHTML = '<tr><td colspan="4" class="cp-empty-state">' + (loading ? 'Loading directory…' : 'Directory unavailable. Select Refresh to try again.') + '</td></tr>';
      q('[data-results]').textContent = '';
      q('[data-more]').hidden = true;
      updateControls();
      return;
    }
    const entries = Object.entries(data.latest || {}).sort(([a], [b]) => a.localeCompare(b));
    const current = new Map((data.counterparties || []).map(row => [row.code, row]));
    const search = searchInput.value.trim().toLowerCase();
    const isda = entries.filter(([code, latest]) => (current.get(code) || latest).classification === 'ISDA').length;
    const nonIsda = entries.filter(([code, latest]) => (current.get(code) || latest).classification === 'Non-ISDA').length;
    q('[data-count]').textContent = entries.length + ' counterparties · ' + isda + ' ISDA · ' + nonIsda + ' Non-ISDA';
    q('[data-count-all]').textContent = String(entries.length);
    const matched = entries.filter(([code, latest]) => {
      const row = current.get(code) || latest;
      if (currentFilter === 'isda' && row.classification !== 'ISDA') return false;
      if (currentFilter === 'non-isda' && row.classification !== 'Non-ISDA') return false;
      if (currentFilter === 'active' && !row.active) return false;
      if (currentFilter === 'inactive' && row.active) return false;
      return !search || (code + ' ' + (row.name || '') + ' ' + (latest.name || '')).toLowerCase().includes(search);
    });
    for (const [code, latest] of matched.slice(0, rowLimit)) {
      const row = current.get(code) || latest;
      const tr = document.createElement('tr');
      tr.dataset.code = code;
      tr.classList.toggle('cp-row--selected', !detail.hidden && code === editing);
      tr.innerHTML = '<td><div class="cp-cell-name"><span class="cp-code">' + esc(code) + '</span>' +
        (row.name && row.name !== code ? '<span class="cp-display-name">' + esc(row.name) + '</span>' : '') + '</div></td><td>' + badge(row.classification) + '</td>' +
        '<td><div class="cp-status-cell"><span class="cp-badge cp-badge--' + (row.active ? 'active' : 'inactive') + '">' + (row.active ? 'Active' : 'Inactive') + '</span>' +
        (latest.effective_from > data.today ? '<span class="cp-scheduled">Change on ' + esc(formatDate(latest.effective_from)) + '</span>' : '') + '</div></td>' +
        '<td class="cp-row-action"><button type="button" class="btn btn-secondary btn-xs" data-edit="' + esc(code) + '" aria-label="' + (data.read_only ? 'View ' : 'Edit ') + esc(code) + '">' + (data.read_only ? 'View' : 'Edit') + '</button></td>';
      tr.querySelector('[data-edit]').addEventListener('click', () => { void edit(code); });
      tbody.append(tr);
    }
    if (!matched.length) tbody.innerHTML = '<tr><td colspan="4" class="cp-empty-state">' +
      (entries.length ? 'No counterparties match. Clear the search or choose another filter.' : 'No counterparties yet. Add a counterparty to get started.') + '</td></tr>';
    q('[data-results]').textContent = Math.min(rowLimit, matched.length) + ' of ' + matched.length + ' shown' +
      (search || currentFilter !== 'all' ? ' · ' + entries.length + ' total' : '');
    q('[data-more]').hidden = matched.length <= rowLimit;
    updateControls();
  }
  async function load() {
    const sequence = ++requestSequence;
    loading = true;
    updateControls();
    try {
      const response = await rfqFetch('/api/counterparties');
      const result = await response.json();
      if (sequence !== requestSequence) return false;
      if (!response.ok) throw new Error(result.error || 'Unable to load the directory. Select Refresh to try again.');
      data = result;
      requiresRefresh = false;
      render();
      return true;
    } catch (error) {
      if (sequence !== requestSequence) return false;
      throw error;
    } finally {
      if (sequence === requestSequence) { loading = false; updateControls(); }
    }
  }
  async function closeDialog() {
    if (saving || confirming || !await discardChanges()) return;
    ++requestSequence;
    loading = false;
    listScroll = table.scrollTop;
    showDirectory(false);
    dialog.close();
    trigger?.focus();
  }
  trigger?.addEventListener('click', async () => {
    if (dialog.open) return;
    if (typeof closeMobileNavigation === 'function') closeMobileNavigation();
    showDirectory(false);
    dialog.showModal();
    searchInput.focus();
    showMessage('Loading directory…');
    try {
      if (await load() && dialog.open) {
        table.scrollTop = listScroll;
        showMessage(data.read_only ? 'View only. Counterparty changes are disabled.' : '');
      }
    } catch (error) { if (dialog.open) { showMessage(error.message, 'error'); render(); } }
  });
  q('[data-close]').addEventListener('click', () => { void closeDialog(); });
  dialog.addEventListener('cancel', event => { event.preventDefault(); void closeDialog(); });
  dialog.addEventListener('click', event => {
    if (event.target !== dialog) return;
    const rect = dialog.getBoundingClientRect();
    if (event.clientX < rect.left || event.clientX > rect.right || event.clientY < rect.top || event.clientY > rect.bottom) void closeDialog();
  });
  const refreshDirectory = async () => {
    if (blocked() || !await discardChanges()) return;
    showDirectory(false);
    showMessage('Refreshing directory…');
    try {
      if (await load() && dialog.open) showMessage(data.read_only ? 'Directory refreshed. View only.' : 'Directory refreshed.', 'success');
    }
    catch (error) { showMessage(error.message, 'error'); render(); }
  };
  q('[data-refresh]').addEventListener('click', refreshDirectory);
  q('[data-refresh-detail]').addEventListener('click', refreshDirectory);
  const search = () => { rowLimit = 50; render(); table.scrollTop = 0; };
  searchInput.addEventListener('compositionstart', () => { composition = true; });
  searchInput.addEventListener('compositionend', () => { composition = false; search(); });
  searchInput.addEventListener('input', event => { clearSearch.hidden = !searchInput.value; if (!composition && !event.isComposing) search(); });
  clearSearch.addEventListener('click', () => { searchInput.value = ''; composition = false; search(); searchInput.focus(); });
  dialog.querySelectorAll('[data-filter]').forEach(button => button.addEventListener('click', () => {
    currentFilter = button.dataset.filter;
    dialog.querySelectorAll('[data-filter]').forEach(pill => {
      pill.classList.toggle('active', pill === button);
      pill.setAttribute('aria-pressed', String(pill === button));
    });
    search();
  }));
  q('[data-more]').addEventListener('click', () => {
    const count = tbody.children.length;
    rowLimit += 50;
    render();
    tbody.children[count]?.querySelector('button')?.focus();
  });
  q('[data-add]').addEventListener('click', () => { void edit(); });
  const back = async () => {
    if (saving || confirming || !await discardChanges()) return;
    showDirectory();
    showMessage(data?.read_only ? 'View only. Counterparty changes are disabled.' : '');
  };
  q('[data-back]').addEventListener('click', () => { void back(); });
  q('[data-btn-cancel]').addEventListener('click', () => { void back(); });
  tabs.forEach(tab => {
    tab.addEventListener('click', () => switchTab(tab.dataset.detailTab));
    tab.addEventListener('keydown', event => {
      if (!['ArrowLeft', 'ArrowRight', 'Home', 'End'].includes(event.key) || event.isComposing) return;
      event.preventDefault();
      const visible = tabs.filter(item => !item.hidden);
      const index = visible.indexOf(tab);
      const next = event.key === 'Home' ? 0 : event.key === 'End' ? visible.length - 1 : (index + (event.key === 'ArrowRight' ? 1 : -1) + visible.length) % visible.length;
      switchTab(visible[next].dataset.detailTab, true);
    });
  });
  form.addEventListener('input', event => {
    if (!names.includes(event.target.name)) return;
    event.target.removeAttribute('aria-invalid');
    q('[data-error="' + event.target.name + '"]').hidden = true;
  });
  form.addEventListener('submit', async event => {
    event.preventDefault();
    if (blocked() || !data || data.read_only || requiresRefresh) return;
    const payload = validate();
    if (!payload) return;
    if (editing && data.latest[editing].active && !payload.active) {
      if (!await ask({ title: 'Deactivate ' + editing + '?',
        message: editing + ' will be excluded from new RFQ panels from ' + formatDate(payload.effective_from) + '. Existing RFQs keep their saved details. You can reactivate this code later.',
        actionText: 'Deactivate counterparty', isDanger: true })) return;
    }
    saving = true;
    updateControls();
    let committed = false, receivedResponse = false;
    try {
      const response = await rfqFetch('/api/counterparties', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(payload) });
      const result = await response.json();
      receivedResponse = true;
      if (!response.ok) {
        if (response.status === 409 || response.status >= 500) requiresRefresh = true;
        throw new Error(result.error || 'Unable to save. Review your entries and try again.');
      }
      committed = true;
      baseline = draft();
      returnCode = result.code;
      showDirectory(false);
      await load();
      showMessage('Saved ' + result.code + '. Effective ' + formatDate(payload.effective_from) + ' for new RFQs.', 'success');
    } catch (error) {
      if (committed) {
        requiresRefresh = true;
        showMessage('Change saved. Select Refresh to load the updated directory.', 'error');
      } else {
        // Lost POST responses may follow a commit; obtain a fresh version before retry.
        if (!receivedResponse) requiresRefresh = true;
        showMessage((error.message || 'Save could not be confirmed.') + (requiresRefresh ? ' Refresh the directory before saving again.' : ''), 'error');
      }
    } finally {
      saving = false;
      updateControls();
      if (committed) restoreListFocus();
    }
  });
})();
