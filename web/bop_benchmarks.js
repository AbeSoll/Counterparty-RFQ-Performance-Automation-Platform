/* Shared, read-only Desktop API capture. Existing review/save owns persistence. */
(function (root, factory) {
  const api = factory();
  if (typeof module !== 'undefined' && module.exports) module.exports = api;
  root.RFQBopBenchmarks = api;
})(typeof globalThis !== 'undefined' ? globalThis : this, function () {
  'use strict';
  const mounts = new WeakMap();
  const esc = value => String(value ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;', '<':'&lt;', '>':'&gt;', '"':'&quot;', "'":'&#39;'}[c]));
  const sameContext = (a, b) => Boolean(a && b && a.session_id &&
    ['session_id', 'expected_revision_id', 'expected_row_version'].every(k => a[k] === b[k]));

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
      <div class="bbg-api-heading"><div><h3>Direct Bloomberg prices</h3>
        <p>Desktop API · Saved BOP legs · No cursor automation or Excel refresh.</p></div></div>
      <div class="bbg-api-controls"><label>Fetch scope <select class="input-field" data-api-scope aria-label="Direct Bloomberg fetch scope" disabled><option>Checking setup…</option></select></label>
        <button class="btn btn-sm btn-primary" data-api-fetch type="button" disabled>Fetch Bloomberg</button>
        <button class="btn btn-sm btn-secondary" data-api-refresh type="button">Check setup</button></div>
      <p data-api-status role="status" aria-live="polite">Checking exact BOP mappings for this RFQ…</p>
      <details class="bbg-capture-help"><summary>Mapping &amp; setup details</summary>
        <p>Only verified IDs matching the requested months, strikes and quantities are used. Unmapped structures stay unchanged. Review returned prices, then use Save Benchmark above.</p>
        <div class="bbg-api-mappings" data-api-mappings></div>
      </details>`;
    const select = container.querySelector('[data-api-scope]');
    const button = container.querySelector('[data-api-fetch]');
    const refresh = container.querySelector('[data-api-refresh]');
    const status = container.querySelector('[data-api-status]');
    let plan = null, loading = false;
    const current = () => mounts.get(container) === instance && sameContext(JSON.parse(binding), options.context());
    const keys = () => select.value === '__all__' ? (plan?.rows || []).map(r => r.key) : [select.value];
    const eligible = () => plan && plan.available && !plan.errors?.length && keys().length > 0 && keys().length <= 100 &&
      keys().every(k => plan.rows.some(r => r.key === k && r.mapping));
    function controls() {
      button.disabled = loading || options.readOnly || !eligible();
      select.disabled = loading || options.readOnly || !plan;
      refresh.disabled = loading || options.readOnly;
    }
    async function check() {
      if (!current() || options.readOnly) {
        status.textContent = 'Read-only view. Fetch prices on the operator’s Bloomberg laptop.';
        controls(); return;
      }
      loading = true; controls();
      try {
        const response = await options.fetch('/api/bbg-api-prices', {
          method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify({...options.context(), action:'plan'})
        });
        const data = await response.json();
        if (!current()) return;
        if (!response.ok || data.error) throw Error(data.error || 'Bloomberg setup check failed.');
        plan = data;
        select.innerHTML = '<option value="__all__">All requested structures</option>' + plan.rows.map(r =>
          `<option value="${esc(r.key)}" ${r.mapping ? '' : 'disabled'}>${esc(r.label)}${r.mapping ? '' : ' — no exact mapping'}</option>`).join('');
        const mapped = plan.rows.filter(r => r.mapping).length;
        status.textContent = plan.errors.length ? plan.errors.join(' ') :
          `${mapped}/${plan.rows.length} structures mapped. Choose all requested structures or one mapped structure. Prices are not saved automatically.`;
        container.querySelector('[data-api-mappings]').innerHTML = plan.rows.map(r =>
          `<div><strong>${esc(r.label)}</strong><span>${r.mapping ? `Buy: ${esc(r.mapping.buy_bop_id)} · Sell: ${esc(r.mapping.sell_bop_id)}` : esc(r.issue)}</span></div>`).join('');
      } catch (error) {
        if (current()) { plan = null; status.textContent = error.message; }
      } finally { loading = false; if (current()) controls(); }
    }
    select.onchange = controls;
    refresh.onclick = check;
    button.onclick = async () => {
      if (!current() || button.disabled) return;
      if (options.canFetch?.() === false) {
        status.textContent = 'Finish the current capture or save/restore the reviewed draft before fetching again.';
        return;
      }
      const ticket = options.ticket();
      loading = true; controls();
      status.textContent = 'Fetching saved BOP legs. The mouse remains available; nothing is being saved.';
      try {
        const data = await fetchPreview({...options, valid:t => current() && options.valid(t)}, keys(), ticket);
        if (current()) status.textContent = `${data.count} structures returned for review. Use Save Benchmark only after checking values and source time.`;
      } catch (error) { if (current()) status.textContent = error.message; options.toast?.(error.message, 'error'); }
      finally { loading = false; if (current()) controls(); }
    };
    check();
  }
  return {mount, fetchPreview, sameContext};
});
