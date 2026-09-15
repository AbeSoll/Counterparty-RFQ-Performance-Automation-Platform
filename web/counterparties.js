/* Counterparty settings. Server owns categories, history and permissions. */
(() => {
  const formatDate = value => {
    const match = String(value || '').match(/^(\d{4})-(\d{2})-(\d{2})$/);
    return match ? `${match[3]}/${match[2]}/${match[1]}` : String(value || '—');
  };
  const dialog = document.createElement('dialog');
  dialog.className = 'cp-directory';
  dialog.setAttribute('aria-labelledby', 'cpDirectoryTitle');
  dialog.innerHTML = `
    <header class="cp-directory__header"><h2 id="cpDirectoryTitle">Manage Counterparties</h2>
      <button type="button" class="btn btn-secondary" data-close>Close</button></header>
    <p>Changes apply to newly created RFQs from the effective date. Existing RFQs and Excel history keep their recorded categories.</p>
    <p class="cp-directory__history-help">The history below shows which category and status applied at each effective date. The starting record is the status found when this directory was first introduced; it does not change old RFQs.</p>
    <p>Deactivate removes a CP from future panels. You can reactivate it later using the same code.</p>
    <div role="status" aria-live="polite" data-message></div>
    <div class="cp-directory__layout">
      <section aria-label="Counterparty directory">
        <div class="cp-directory__toolbar"><label>Find CP <input type="search" class="input-field" data-search></label>
          <button class="btn btn-primary" type="button" data-add>Add CP</button>
          <button class="btn btn-secondary" type="button" data-refresh>Refresh</button></div>
        <div class="cp-directory__table"><table><thead><tr><th>Code / Name</th><th>Current category</th><th>Status</th><th></th></tr></thead><tbody></tbody></table></div>
      </section>
      <section><h3 data-form-title>Add counterparty</h3>
        <form>
          <label>Stable CP code<input name="code" class="input-field" required maxlength="24" title="Letters, numbers, slash, underscore or hyphen. The code cannot be renamed."></label>
          <label>Display name<input name="name" class="input-field" required maxlength="100"></label>
          <label>Category<select name="classification" class="input-field" required><option value="">Select category</option><option>ISDA</option><option>Non-ISDA</option></select></label>
          <label>Status<select name="active" class="input-field"><option value="true">Active</option><option value="false">Inactive</option></select></label>
          <label>Effective from<input name="effective_from" type="date" class="input-field" required></label>
          <label>Reason<textarea name="reason" class="input-field" required maxlength="500" rows="3" placeholder="e.g. ISDA onboarding completed"></textarea></label>
          <p>New CPs use the adaptive parser. Review all parsed values before approval.</p>
          <button class="btn btn-primary" type="submit">Save change</button>
        </form>
        <details><summary>Category and status history</summary><ol data-history></ol></details>
      </section>
    </div>`;
  document.body.append(dialog);
  const form = dialog.querySelector('form');
  const message = dialog.querySelector('[data-message]');
  let data = null, editing = null, saving = false;
  const field = name => form.elements.namedItem(name);
  function edit(code = null) {
    editing = code;
    form.reset();
    const row = code ? data.latest[code] : null;
    dialog.querySelector('[data-form-title]').textContent = row ? `Edit ${code}` : 'Add counterparty';
    field('code').value = row?.code || '';
    field('code').readOnly = !!row;
    field('name').value = row?.name || '';
    field('classification').value = row?.classification || '';
    field('active').value = row ? String(!!row.active) : 'true';
    field('effective_from').min = data.today;
    field('effective_from').value = row?.effective_from > data.today ? row.effective_from : data.today;
    for (const element of form.elements) element.disabled = data.read_only;
    const history = dialog.querySelector('[data-history]');
    history.replaceChildren();
    for (const change of data.history.filter(r => r.code === code)) {
      const li = document.createElement('li');
      const isStartingRecord = change.effective_from === '0001-01-01';
      const dateLabel = isStartingRecord ? 'Starting record' : formatDate(change.effective_from);
      const reason = isStartingRecord
        ? 'Status recorded when counterparty history was introduced; earlier changes are not available'
        : change.reason === 'Confirmed Front Office panel removal'
          ? 'Removed from new RFQ panel'
          : change.reason;
      li.textContent = `${dateLabel}: ${change.classification} · ${change.active ? 'Active' : 'Inactive'} — ${reason}`;
      history.append(li);
    }
  }
  function render() {
    const body = dialog.querySelector('tbody');
    body.replaceChildren();
    const search = dialog.querySelector('[data-search]').value.trim().toLowerCase();
    const current = new Map(data.counterparties.map(r => [r.code, r]));
    for (const [code, latest] of Object.entries(data.latest).sort(([a], [b]) => a.localeCompare(b))) {
      const row = current.get(code);
      if (!`${code} ${latest.name}`.toLowerCase().includes(search)) continue;
      const tr = document.createElement('tr');
      for (const value of [`${code} / ${row?.name || latest.name}`, row?.classification || 'Not effective yet',
        `${row?.active ? 'Active' : 'Inactive'}${latest.effective_from > data.today ? ' · Change scheduled ' + formatDate(latest.effective_from) : ''}`]) {
        const td = document.createElement('td'); td.textContent = value; tr.append(td);
      }
      const td = document.createElement('td');
      const button = document.createElement('button');
      button.type = 'button'; button.className = 'btn btn-secondary btn-xs';
      button.textContent = data.read_only ? 'View' : 'Edit';
      button.setAttribute('aria-label', `${button.textContent} ${code}`);
      button.addEventListener('click', () => edit(code)); td.append(button); tr.append(td); body.append(tr);
    }
    dialog.querySelector('[data-add]').disabled = data.read_only;
  }
  async function load() {
    const response = await rfqFetch('/api/counterparties');
    const result = await response.json();
    if (!response.ok) throw new Error(result.error || 'Unable to load directory');
    data = result; render(); edit(editing);
  }
  document.getElementById('manageCounterpartiesBtn').addEventListener('click', async () => {
    dialog.showModal(); message.textContent = 'Loading counterparties…';
    try { await load(); message.textContent = data.read_only ? 'Viewer mode: changes are disabled.' : ''; }
    catch (error) { message.textContent = error.message; }
  });
  dialog.querySelector('[data-close]').addEventListener('click', () => dialog.close());
  dialog.querySelector('[data-refresh]').addEventListener('click', async () => {
    try { await load(); message.textContent = 'Directory refreshed.'; }
    catch (error) { message.textContent = error.message; }
  });
  dialog.querySelector('[data-search]').addEventListener('input', () => { if (data) render(); });
  dialog.querySelector('[data-add]').addEventListener('click', () => { edit(); field('code').focus(); });
  form.addEventListener('submit', async event => {
    event.preventDefault(); if (saving || !data || data.read_only) return;
    saving = true; form.querySelector('[type=submit]').disabled = true;
    try {
      const payload = Object.fromEntries(new FormData(form));
      payload.active = payload.active === 'true';
      payload.expected_version = editing ? data.latest[editing].id : null;
      const response = await rfqFetch('/api/counterparties', { method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(payload) });
      const result = await response.json();
      if (!response.ok) throw new Error(result.error || 'Change could not be saved');
      editing = result.code; await load();
      message.textContent = 'Saved. The change applies to new RFQs on or after the effective date. Existing RFQs retain their panel and category.';
    } catch (error) { message.textContent = error.message; }
    finally { saving = false; form.querySelector('[type=submit]').disabled = !!data?.read_only; }
  });
})();
