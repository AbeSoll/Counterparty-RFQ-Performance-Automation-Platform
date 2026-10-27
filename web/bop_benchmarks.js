/* Shared, read-only Desktop API capture. Existing review/save owns persistence. */
(function (root, factory) {
  const api = factory();
  if (typeof module !== 'undefined' && module.exports) module.exports = api;
  root.RFQBopBenchmarks = api;
})(typeof globalThis !== 'undefined' ? globalThis : this, function () {
  'use strict';
  const mounts = new WeakMap();
  const errorText = error => globalThis.RFQUI?.errorMessage(error) || error.message || String(error);
  const esc = value => String(value ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;', '<':'&lt;', '>':'&gt;', '"':'&quot;', "'":'&#39;'}[c]));
  const sameContext = (a, b) => Boolean(a && b && a.session_id &&
    ['session_id', 'expected_revision_id', 'expected_row_version'].every(k => a[k] === b[k]));

  function scopeKeys(plan, scope) {
    const rows = plan?.rows || [];
    if (scope === '__all__') return rows.map(r => r.key);
    if (scope === '__mapped__') return rows.filter(r => r.mapping).map(r => r.key);
    return scope ? [scope] : [];
  }

  function scopeOptionsHTML(plan) {
    const rows = plan.rows, mapped = rows.filter(r => r.mapping).length;
    const mappedOption = mapped > 0 && mapped < rows.length ?
      `<option value="__mapped__">Available structures (${mapped}/${rows.length})</option>` : '';
    return `<option value="__all__" ${mapped < rows.length ? 'disabled' : ''}>All requested structures</option>` + mappedOption + rows.map(r =>
      `<option value="${esc(r.key)}" ${r.mapping ? '' : 'disabled'}>${esc(r.label)}${r.mapping ? '' : ' — unavailable'}</option>`).join('');
  }

  async function fetchPreview(options, keys, ticket) {
    const response = await options.fetch('/api/bbg-api-prices', {
      method: 'POST', headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({...ticket.context, action:'fetch', structure_ids:keys})
    });
    const data = await response.json();
    if (!response.ok || data.error) throw Error(data.error || `Bloomberg request failed (${response.status}).`);
    if (!sameContext(ticket.context, options.context()) || !sameContext(ticket.context, data.context) || !options.valid(ticket)) {
      throw Error('RFQ or benchmark inputs changed. No returned values were applied; fetch again.');
    }
    if (!data.complete || !data.preview_id || !Object.keys(data.benchmarks || {}).length) {
      throw Error('Bloomberg returned an incomplete preview. No values were applied.');
    }
    options.preview(data, ticket);
    return data;
  }

  function mount(container, options) {
    if (!container) return;
    const binding = JSON.stringify(options.context());
    if (mounts.get(container)?.binding === binding) return;
    const instance = {binding};
    mounts.set(container, instance);
    container.innerHTML = `
      <div class="bbg-api-controls"><label>Scope <select class="input-field" data-api-scope aria-label="Bloomberg fetch scope" disabled><option>Checking setup…</option></select></label>
        <button class="btn btn-sm btn-primary" data-api-fetch type="button" disabled>Fetch Bloomberg</button>
        <button class="btn btn-sm btn-secondary" data-api-refresh type="button">Refresh setup</button></div>
      <p data-api-status role="status" aria-live="polite">Checking setup…</p>
      <p data-api-volatility></p>`;
    const select = container.querySelector('[data-api-scope]');
    const button = container.querySelector('[data-api-fetch]');
    const refresh = container.querySelector('[data-api-refresh]');
    const status = container.querySelector('[data-api-status]');
    let plan = null, loading = false;
    const current = () => mounts.get(container) === instance && sameContext(JSON.parse(binding), options.context());
    const keys = () => scopeKeys(plan, select.value);
    const eligible = () => plan && plan.available && !plan.errors?.length && keys().length > 0 && keys().length <= 100 &&
      keys().every(k => plan.rows.some(r => r.key === k && r.mapping));
    function controls() {
      button.disabled = loading || options.readOnly || !eligible();
      select.disabled = loading || options.readOnly || !plan?.available || !plan.rows?.some(row => row.mapping);
      refresh.disabled = loading || options.readOnly;
    }
    async function check() {
      if (!current() || options.readOnly) {
        status.textContent = 'Read-only. Fetch on the Operator PC.';
        controls(); return;
      }
      loading = true; controls();
      status.dataset.tone = '';
      status.textContent = 'Checking setup…';
      try {
        const response = await options.fetch('/api/bbg-api-prices', {
          method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify({...options.context(), action:'plan'})
        });
        const data = await response.json();
        if (!current()) return;
        if (!response.ok || data.error) throw Error(data.error || 'Bloomberg setup check failed.');
        plan = data;
        const previousScope = select.value;
        select.innerHTML = scopeOptionsHTML(plan);
        const mapped = plan.rows.filter(r => r.mapping).length;
        const previousOption = [...select.options].find(option => option.value === previousScope && !option.disabled);
        select.value = previousOption ? previousScope : mapped < plan.rows.length && mapped ? '__mapped__' : '__all__';
        if (!plan.available) {
          status.textContent = 'Bloomberg API is unavailable on this PC.';
        } else if (plan.errors.length) {
          const isConfigErr = plan.errors.some(e => e.includes('No such file') || e.includes('bloomberg-bop') || e.includes('Errno 2'));
          status.textContent = isConfigErr ? 'Bloomberg setup is missing on this PC.' : errorText(plan.errors[0]);
          status.dataset.tone = 'error';
        } else {
          status.textContent = mapped ? `${mapped}/${plan.rows.length} structures available.` : 'No prices configured for this RFQ.';
        }
        container.querySelector('[data-api-volatility]').textContent = plan.available && !plan.errors.length && !plan.volatility_mapped
          ? 'Avg Vol not configured.' : '';
      } catch (error) {
        if (current()) { plan = null; status.textContent = errorText(error); status.dataset.tone = 'error'; }
      } finally { loading = false; if (current()) controls(); }
    }
    select.onchange = controls;
    refresh.onclick = check;
    button.onclick = async () => {
      if (!current() || button.disabled) return;
      if (options.canFetch?.() === false) {
        status.textContent = 'Save or restore the current draft first.';
        return;
      }
      const ticket = options.ticket();
      loading = true; controls();
      options.onBusy?.(true);
      const selectedKeys = keys();
      status.dataset.tone = '';
      status.textContent = `Fetching ${selectedKeys.length} structures…`;
      try {
        const data = await fetchPreview({...options, valid:t => current() && options.valid(t)}, selectedKeys, ticket);
        if (current()) {
          const remaining = plan.rows.length - selectedKeys.length;
          status.textContent = `Fetched ${data.count}. Review and save.${remaining ? ` ${remaining} unchanged.` : ''}`;
        }
      } catch (error) { if (current()) { status.textContent = errorText(error); status.dataset.tone = 'error'; } options.toast?.(errorText(error), 'error'); }
      finally { loading = false; options.onBusy?.(false); if (current()) controls(); }
    };
    check();
  }
  return {mount, fetchPreview, sameContext, scopeKeys, scopeOptionsHTML};
});
