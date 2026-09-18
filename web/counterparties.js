/* Counterparty settings. Server owns categories, history and permissions. */
(() => {
  const formatDate = value => {
    const match = String(value || '').match(/^(\d{4})-(\d{2})-(\d{2})$/);
    return match ? `${match[3]}/${match[2]}/${match[1]}` : String(value || '—');
  };

  const dialog = document.createElement('dialog');
  dialog.className = 'cp-dialog';
  dialog.setAttribute('aria-labelledby', 'cpDirectoryTitle');
  dialog.innerHTML = `
    <header class="cp-header">
      <div class="cp-header__title-group">
        <div class="cp-header__icon" aria-hidden="true">👥</div>
        <div>
          <h2 id="cpDirectoryTitle" class="cp-header__title">Manage Counterparties</h2>
          <div class="cp-header__meta">
            <span class="cp-header__count" data-count>Loading…</span>
            <span aria-hidden="true">•</span>
            <span>GCEM Front Office Directory</span>
          </div>
        </div>
      </div>
      <button type="button" class="cp-close-btn" data-close aria-label="Close dialog" title="Close (Esc)">✕</button>
    </header>

    <div class="cp-notice-banner">
      <span aria-hidden="true">ℹ️</span>
      <div class="cp-notice-banner__text">
        <strong>Governance:</strong> Category & status changes apply to <em>newly created RFQs</em> from the effective date. Historical RFQs and Excel history remain sealed and immutable.
      </div>
    </div>

    <div class="cp-alert-wrapper">
      <div role="status" aria-live="polite" data-message style="display:none;"></div>
    </div>

    <div class="cp-layout">
      <!-- Left Panel: Counterparty Directory List -->
      <section class="cp-panel--list" aria-label="Counterparty directory">
        <div class="cp-toolbar">
          <div class="cp-toolbar__row">
            <div class="cp-search-wrap">
              <span class="cp-search-icon" aria-hidden="true">🔍</span>
              <input type="search" class="input-field" data-search placeholder="Filter by code or name…" aria-label="Search counterparties">
            </div>
            <div class="cp-toolbar__actions">
              <button class="btn btn-secondary btn-sm" type="button" data-refresh title="Refresh directory from database">
                Refresh
              </button>
              <button class="btn btn-primary btn-sm" type="button" data-add title="Register a new counterparty">
                + Add CP
              </button>
            </div>
          </div>
          <div class="cp-filter-pills" role="tablist" aria-label="Filter directory">
            <button type="button" class="cp-filter-pill active" data-filter="all">All (<span data-count-all>0</span>)</button>
            <button type="button" class="cp-filter-pill" data-filter="isda">ISDA</button>
            <button type="button" class="cp-filter-pill" data-filter="non-isda">Non-ISDA</button>
            <button type="button" class="cp-filter-pill" data-filter="active">Active</button>
            <button type="button" class="cp-filter-pill" data-filter="inactive">Inactive</button>
          </div>
        </div>

        <div class="cp-table-container">
          <table class="cp-table">
            <thead>
              <tr>
                <th style="width: 44%;">Counterparty</th>
                <th style="width: 24%;">Category</th>
                <th style="width: 20%;">Status</th>
                <th style="width: 12%; text-align: right;">Action</th>
              </tr>
            </thead>
            <tbody data-tbody></tbody>
          </table>
        </div>
      </section>

      <!-- Right Panel: Add / Edit Form & Audit History -->
      <section class="cp-panel--detail" aria-label="Counterparty configuration">
        <!-- Sticky header — never scrolls away -->
        <div class="cp-detail-header">
          <div class="cp-form-header">
            <div>
              <span class="cp-form-eyebrow" data-form-mode>CONFIGURATION</span>
              <h3 data-form-title class="cp-form-title">Add Counterparty</h3>
            </div>
            <button type="button" class="btn btn-secondary btn-xs" data-btn-new style="display:none;" title="Switch to add new counterparty">
              + New CP
            </button>
          </div>

          <!-- Tab bar -->
          <div class="cp-detail-tabs" role="tablist" aria-label="Detail panel tabs">
            <button type="button" class="cp-detail-tab active" data-detail-tab="form" role="tab" aria-selected="true" aria-controls="cpTabForm">Configuration</button>
            <button type="button" class="cp-detail-tab" data-detail-tab="history" role="tab" aria-selected="false" aria-controls="cpTabHistory">
              Audit History <span class="cp-tab-count" data-history-count-tab>0</span>
            </button>
          </div>
        </div>

        <!-- Scrollable tab content -->
        <div class="cp-detail-body">
          <!-- Tab: Configuration Form -->
          <div class="cp-tab-panel active" id="cpTabForm" data-tab-panel="form" role="tabpanel">
            <form class="cp-form">
              <label class="cp-field">
                <span class="cp-label-text">
                  Stable CP Code
                  <span class="cp-field-tip">(Primary Key)</span>
                </span>
                <div class="cp-input-wrap">
                  <input name="code" class="input-field mono" required maxlength="24" placeholder="e.g. MORGAN" title="Letters, numbers, slash, underscore or hyphen.">
                  <span class="cp-lock-badge" data-lock-badge style="display:none;" title="Code cannot be renamed once created">🔒 Immutable</span>
                </div>
                <span class="cp-help-text" data-code-help>Uppercase letters, numbers, _, - or /. Cannot be renamed once created.</span>
              </label>

              <label class="cp-field">
                <span class="cp-label-text">Display Name</span>
                <input name="name" class="input-field" required maxlength="100" placeholder="e.g. Morgan Stanley & Co.">
              </label>

              <div class="cp-field-row">
                <label class="cp-field">
                  <span class="cp-label-text">Legal Category</span>
                  <select name="classification" class="input-field" required>
                    <option value="">Select category</option>
                    <option value="ISDA">ISDA</option>
                    <option value="Non-ISDA">Non-ISDA</option>
                  </select>
                </label>

                <label class="cp-field">
                  <span class="cp-label-text">Panel Status</span>
                  <select name="active" class="input-field">
                    <option value="true">Active (In Panel)</option>
                    <option value="false">Inactive (Excluded)</option>
                  </select>
                </label>
              </div>

              <label class="cp-field">
                <span class="cp-label-text">
                  Effective From
                  <span class="cp-field-tip">(Today or future)</span>
                </span>
                <input name="effective_from" type="date" class="input-field" required>
                <span class="cp-help-text">Takes effect on or after this date. Historical RFQs are sealed.</span>
              </label>

              <label class="cp-field">
                <span class="cp-label-text">
                  Reason for Change
                  <span style="color:var(--red); font-weight:bold;">*</span>
                </span>
                <textarea name="reason" class="input-field" required maxlength="500" rows="2" placeholder="e.g. Annual ISDA credit review completed / Onboarding approved"></textarea>
              </label>

              <div class="cp-parser-notice">
                <span aria-hidden="true">⚡</span>
                <span>New CPs use adaptive parsing. Always verify extracted quotes before final approval.</span>
              </div>

              <div class="cp-form-actions">
                <button class="btn btn-primary" type="submit" data-btn-save>Save Change</button>
                <button class="btn btn-secondary" type="button" data-btn-cancel style="display:none;">Cancel</button>
              </div>
            </form>
          </div>

          <!-- Tab: Audit History -->
          <div class="cp-tab-panel" id="cpTabHistory" data-tab-panel="history" role="tabpanel" hidden>
            <div class="cp-history-section">
              <div class="cp-history-header">
                <span class="cp-history-title">📜 Audit History & Governance</span>
                <span class="cp-history-count" data-history-count>0 records</span>
              </div>
              <div class="cp-timeline" data-history-timeline>
                <div class="cp-empty-state">Select a counterparty from the directory to view its change history.</div>
              </div>
            </div>
          </div>
        </div>
      </section>
    </div>`;

  document.body.append(dialog);

  const form = dialog.querySelector('form');
  const messageEl = dialog.querySelector('[data-message]');
  const tbody = dialog.querySelector('[data-tbody]');
  const searchInput = dialog.querySelector('[data-search]');
  const filterPills = dialog.querySelectorAll('[data-filter]');
  const countEl = dialog.querySelector('[data-count]');
  const countAllEl = dialog.querySelector('[data-count-all]');
  const formModeEl = dialog.querySelector('[data-form-mode]');
  const formTitleEl = dialog.querySelector('[data-form-title]');
  const lockBadge = dialog.querySelector('[data-lock-badge]');
  const codeHelp = dialog.querySelector('[data-code-help]');
  const btnNew = dialog.querySelector('[data-btn-new]');
  const btnCancel = dialog.querySelector('[data-btn-cancel]');
  const historyTimeline = dialog.querySelector('[data-history-timeline]');
  const historyCountEl = dialog.querySelector('[data-history-count]');
  const historyCountTabEl = dialog.querySelector('[data-history-count-tab]');
  const detailTabs = dialog.querySelectorAll('[data-detail-tab]');
  const tabPanels = dialog.querySelectorAll('[data-tab-panel]');

  let data = null;
  let editing = null;
  let saving = false;
  let currentFilter = 'all';
  let messageTimeout = null;
  let activeTab = 'form';

  const field = name => form.elements.namedItem(name);

  function showMessage(text, type = 'info') {
    if (messageTimeout) clearTimeout(messageTimeout);
    if (!text) {
      messageEl.style.display = 'none';
      messageEl.textContent = '';
      return;
    }
    messageEl.className = `cp-alert cp-alert--${type}`;
    const icon = type === 'success' ? '✅' : type === 'error' ? '⚠️' : 'ℹ️';
    messageEl.innerHTML = `<span aria-hidden="true">${icon}</span> <span>${text}</span>`;
    messageEl.style.display = 'flex';
    if (type === 'success') {
      messageTimeout = setTimeout(() => { messageEl.style.display = 'none'; }, 4500);
    }
  }

  function edit(code = null) {
    editing = code;
    form.reset();
    const row = code && data?.latest ? data.latest[code] : null;

    if (row) {
      formModeEl.textContent = 'EDITING MODE';
      formTitleEl.textContent = `Edit ${code}`;
      field('code').value = row.code;
      field('code').readOnly = true;
      lockBadge.style.display = 'flex';
      codeHelp.style.display = 'none';
      field('name').value = row.name || '';
      field('classification').value = row.classification || '';
      field('active').value = String(!!row.active);
      field('effective_from').min = data.today;
      field('effective_from').value = row.effective_from > data.today ? row.effective_from : data.today;
      field('reason').value = '';
      btnNew.style.display = 'inline-flex';
      btnCancel.style.display = 'inline-flex';

      // Render audit history timeline
      renderHistory(code);
    } else {
      formModeEl.textContent = 'NEW REGISTRATION';
      formTitleEl.textContent = 'Add Counterparty';
      field('code').value = '';
      field('code').readOnly = false;
      lockBadge.style.display = 'none';
      codeHelp.style.display = 'block';
      field('name').value = '';
      field('classification').value = '';
      field('active').value = 'true';
      field('effective_from').min = data ? data.today : '';
      field('effective_from').value = data ? data.today : '';
      field('reason').value = '';
      btnNew.style.display = 'none';
      btnCancel.style.display = 'none';

      historyTimeline.replaceChildren();
      const empty = document.createElement('div');
      empty.className = 'cp-empty-state';
      empty.textContent = 'Select a counterparty from the directory to inspect its immutable audit history.';
      historyTimeline.append(empty);
      historyCountEl.textContent = '0 records';
      historyCountTabEl.textContent = '0';

      // Reset to form tab when clearing selection
      switchTab('form');
    }

    if (data) {
      for (const element of form.elements) element.disabled = !!data.read_only;
    }

    // Highlight selected row in table
    highlightSelectedRow();
  }

  function renderHistory(code) {
    historyTimeline.replaceChildren();
    const records = data && data.history ? data.history.filter(r => r.code === code) : [];
    const countText = `${records.length} record${records.length === 1 ? '' : 's'}`;
    historyCountEl.textContent = countText;
    historyCountTabEl.textContent = String(records.length);

    if (!records.length) {
      const empty = document.createElement('div');
      empty.className = 'cp-empty-state';
      empty.textContent = 'No recorded changes for this counterparty.';
      historyTimeline.append(empty);
      return;
    }

    for (const change of records) {
      const item = document.createElement('div');
      item.className = 'cp-timeline-item';

      const isStarting = change.effective_from === '0001-01-01';
      const dateLabel = isStarting ? 'Starting Baseline' : formatDate(change.effective_from);
      const isISDA = change.classification === 'ISDA';
      const isActive = !!change.active;
      const reasonText = isStarting
        ? 'Status recorded when counterparty directory was first initialized; prior changes unavailable.'
        : change.reason === 'Confirmed Front Office panel removal'
          ? 'Removed from active RFQ panel by Front Office.'
          : change.reason;

      item.innerHTML = `
        <div class="cp-timeline-top">
          <span class="cp-timeline-date">${dateLabel}</span>
          <span class="cp-badge cp-badge--xs ${isISDA ? 'cp-badge--isda' : 'cp-badge--non-isda'}">${change.classification}</span>
          <span class="cp-badge cp-badge--xs ${isActive ? 'cp-badge--active' : 'cp-badge--inactive'}">
            <span class="cp-status-dot"></span>${isActive ? 'Active' : 'Inactive'}
          </span>
        </div>
        <div class="cp-timeline-reason">${reasonText}</div>
        ${change.actor ? `<div class="cp-timeline-actor">Logged by: ${change.actor}</div>` : ''}
      `;
      historyTimeline.append(item);
    }
  }

  function highlightSelectedRow() {
    for (const tr of tbody.querySelectorAll('tr')) {
      const trCode = tr.getAttribute('data-code');
      if (trCode && trCode === editing) {
        tr.classList.add('cp-row--selected');
      } else {
        tr.classList.remove('cp-row--selected');
      }
    }
  }

  function render() {
    tbody.replaceChildren();
    if (!data || !data.latest) return;

    const search = searchInput.value.trim().toLowerCase();
    const current = new Map(data.counterparties.map(r => [r.code, r]));
    const entries = Object.entries(data.latest).sort(([a], [b]) => a.localeCompare(b));

    // Calculate aggregate metrics
    let totalCount = entries.length;
    let isdaCount = 0;
    let nonIsdaCount = 0;
    let activeCount = 0;

    for (const [code, latest] of entries) {
      const row = current.get(code);
      const category = row?.classification || latest.classification;
      const isActive = row ? !!row.active : !!latest.active;
      if (category === 'ISDA') isdaCount++;
      else if (category === 'Non-ISDA') nonIsdaCount++;
      if (isActive) activeCount++;
    }

    countEl.textContent = `${totalCount} registered (${isdaCount} ISDA · ${nonIsdaCount} Non-ISDA)`;
    countAllEl.textContent = String(totalCount);

    let matchCount = 0;

    for (const [code, latest] of entries) {
      const row = current.get(code);
      const category = row?.classification || latest.classification || 'Unclassified';
      const isActive = row ? !!row.active : !!latest.active;
      const isScheduled = latest.effective_from > data.today;

      // Filter pill logic
      if (currentFilter === 'isda' && category !== 'ISDA') continue;
      if (currentFilter === 'non-isda' && category !== 'Non-ISDA') continue;
      if (currentFilter === 'active' && !isActive) continue;
      if (currentFilter === 'inactive' && isActive) continue;

      // Search filter logic
      const searchTarget = `${code} ${latest.name || ''} ${row?.name || ''}`.toLowerCase();
      if (search && !searchTarget.includes(search)) continue;

      matchCount++;

      const tr = document.createElement('tr');
      tr.setAttribute('data-code', code);
      tr.setAttribute('tabindex', '0');
      tr.setAttribute('role', 'row');
      if (code === editing) tr.classList.add('cp-row--selected');

      const isISDA = category === 'ISDA';
      const displayName = latest.name && latest.name !== code ? latest.name : (row?.name && row.name !== code ? row.name : '');

      tr.innerHTML = `
        <td>
          <div class="cp-cell-name">
            <span class="cp-code">${code}</span>
            ${displayName ? `<span class="cp-display-name">${displayName}</span>` : ''}
          </div>
        </td>
        <td>
          <span class="cp-badge ${isISDA ? 'cp-badge--isda' : 'cp-badge--non-isda'}">${category}</span>
        </td>
        <td>
          <div class="cp-status-cell">
            <span class="cp-badge ${isActive ? 'cp-badge--active' : 'cp-badge--inactive'}">
              <span class="cp-status-dot"></span>${isActive ? 'Active' : 'Inactive'}
            </span>
            ${isScheduled ? `<span class="cp-badge cp-badge--scheduled cp-badge--xs" title="Scheduled change from ${formatDate(latest.effective_from)}">🗓️ From ${formatDate(latest.effective_from)}</span>` : ''}
          </div>
        </td>
        <td style="text-align: right;">
          <button type="button" class="btn btn-secondary btn-xs" data-edit="${code}" tabindex="-1">
            ${data.read_only ? 'View' : 'Edit'}
          </button>
        </td>
      `;

      tr.addEventListener('click', () => {
        edit(code);
      });

      // Keyboard: Enter or Space to select row
      tr.addEventListener('keydown', (e) => {
        if (e.key === 'Enter' || e.key === ' ') {
          e.preventDefault();
          edit(code);
        } else if (e.key === 'ArrowDown') {
          e.preventDefault();
          const next = tr.nextElementSibling;
          if (next && next.hasAttribute('tabindex')) next.focus();
        } else if (e.key === 'ArrowUp') {
          e.preventDefault();
          const prev = tr.previousElementSibling;
          if (prev && prev.hasAttribute('tabindex')) prev.focus();
        }
      });

      tbody.append(tr);
    }

    if (matchCount === 0) {
      const tr = document.createElement('tr');
      tr.innerHTML = `<td colspan="4" style="text-align:center; padding: 28px 16px; color: var(--text-muted); font-size: 12.5px;">
        No counterparties matching current search and filter criteria.
      </td>`;
      tbody.append(tr);
    }

    dialog.querySelector('[data-add]').disabled = !!data.read_only;
  }

  async function load() {
    const response = await rfqFetch('/api/counterparties');
    const result = await response.json();
    if (!response.ok) throw new Error(result.error || 'Unable to load counterparty directory');
    data = result;
    render();
    edit(editing);
  }

  // Bind Open Dialog
  const triggerBtn = document.getElementById('manageCounterpartiesBtn');
  if (triggerBtn) {
    triggerBtn.addEventListener('click', async () => {
      dialog.showModal();
      showMessage('Loading counterparty directory…', 'info');
      try {
        await load();
        if (data.read_only) {
          showMessage('Viewer Mode: counterparty changes are disabled.', 'info');
        } else {
          showMessage('', 'info');
        }
      } catch (error) {
        showMessage(error.message, 'error');
      }
    });
  }

  // Bind Close Dialog
  dialog.querySelector('[data-close]').addEventListener('click', () => dialog.close());
  dialog.addEventListener('cancel', () => dialog.close()); // Handle Esc key

  // Backdrop click to close
  dialog.addEventListener('click', (event) => {
    const rect = dialog.getBoundingClientRect();
    const isInDialog = (rect.top <= event.clientY && event.clientY <= rect.top + rect.height
      && rect.left <= event.clientX && event.clientX <= rect.left + rect.width);
    if (!isInDialog) {
      dialog.close();
    }
  });

  // Bind Refresh
  dialog.querySelector('[data-refresh]').addEventListener('click', async () => {
    try {
      showMessage('Refreshing directory…', 'info');
      await load();
      showMessage('Directory refreshed from database.', 'success');
    } catch (error) {
      showMessage(error.message, 'error');
    }
  });

  // Bind Search & Filters
  searchInput.addEventListener('input', () => { if (data) render(); });

  filterPills.forEach(pill => {
    pill.addEventListener('click', () => {
      filterPills.forEach(p => p.classList.remove('active'));
      pill.classList.add('active');
      currentFilter = pill.getAttribute('data-filter');
      if (data) render();
    });
  });

  // Bind Add & Cancel Buttons
  const handleAdd = () => {
    edit(null);
    field('code').focus();
  };
  dialog.querySelector('[data-add]').addEventListener('click', handleAdd);
  btnNew.addEventListener('click', handleAdd);
  btnCancel.addEventListener('click', () => edit(null));

  // Tab switching
  function switchTab(tabId) {
    activeTab = tabId;
    detailTabs.forEach(t => {
      const isActive = t.getAttribute('data-detail-tab') === tabId;
      t.classList.toggle('active', isActive);
      t.setAttribute('aria-selected', String(isActive));
    });
    tabPanels.forEach(p => {
      const isActive = p.getAttribute('data-tab-panel') === tabId;
      p.classList.toggle('active', isActive);
      p.hidden = !isActive;
    });
  }
  detailTabs.forEach(tab => {
    tab.addEventListener('click', () => switchTab(tab.getAttribute('data-detail-tab')));
  });

  // Deactivation confirmation
  function isDeactivation() {
    if (!editing || !data?.latest?.[editing]) return false;
    const currentlyActive = !!data.latest[editing].active;
    const formActive = field('active').value === 'true';
    return currentlyActive && !formActive;
  }

  // Bind Form Submit
  form.addEventListener('submit', async event => {
    event.preventDefault();
    if (saving || !data || data.read_only) return;

    // Guard: confirm deactivation
    if (isDeactivation()) {
      const cpCode = editing;
      const confirmed = confirm(
        `⚠️ Deactivate ${cpCode}?\n\nThis will remove ${cpCode} from future RFQ panels. Existing RFQs and historical data remain sealed.\n\nYou can reactivate later using the same code.`
      );
      if (!confirmed) return;
    }

    saving = true;
    const submitBtn = form.querySelector('[type=submit]');
    submitBtn.disabled = true;

    try {
      const payload = Object.fromEntries(new FormData(form));
      payload.active = payload.active === 'true';
      payload.expected_version = editing ? data.latest[editing].id : null;

      const response = await rfqFetch('/api/counterparties', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload)
      });
      const result = await response.json();
      if (!response.ok) throw new Error(result.error || 'Change could not be saved');

      editing = result.code;
      await load();
      showMessage(`Saved changes for ${result.code}. Takes effect on future RFQs from ${formatDate(payload.effective_from)}.`, 'success');
    } catch (error) {
      showMessage(error.message, 'error');
    } finally {
      saving = false;
      submitBtn.disabled = !!data?.read_only;
    }
  });
})();
