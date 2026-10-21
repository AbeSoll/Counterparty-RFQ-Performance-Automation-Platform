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

  function scopeKeys(plan, scope) {
    const rows = plan?.rows || [];
    if (scope === '__all__') return rows.map(r => r.key);
    if (scope === '__mapped__') return rows.filter(r => r.mapping).map(r => r.key);
    return scope ? [scope] : [];
  }

  function scopeOptionsHTML(plan) {
    const rows = plan.rows, mapped = rows.filter(r => r.mapping).length;
    const mappedOption = mapped > 0 && mapped < rows.length ?
      `<option value="__mapped__">All mapped structures (${mapped}/${rows.length})</option>` : '';
    return '<option value="__all__">All requested structures</option>' + mappedOption + rows.map(r =>
      `<option value="${esc(r.key)}" ${r.mapping ? '' : 'disabled'}>${esc(r.label)}${r.mapping ? '' : ' — no exact mapping'}</option>`).join('');
  }

  function mappingHTML(row) {
    const mapping = row.mapping;
    if (!mapping) return `<div><strong>${esc(row.label)}</strong><span>${esc(row.issue)}</span></div>`;
    if (mapping.valuation_method !== 'monthly_strip') {
      return `<div><strong>${esc(row.label)}</strong><span>Direct BOP · Buy: ${esc(mapping.buy_bop_id)} · Sell: ${esc(mapping.sell_bop_id)}</span></div>`;
    }
    return `<details><summary>${esc(row.label)} · Monthly strip · ${mapping.monthly_legs.length} months</summary>
      <p>Independently settled months, weighted by requested barrels. Every month is required.</p>
      ${mapping.monthly_legs.map(leg => `<div>${esc(leg.month)} · Buy: ${esc(leg.buy_bop_id)} · Sell: ${esc(leg.sell_bop_id)}</div>`).join('')}</details>`;
  }

  function reviewHTML(data) {
    const money = v => Number(v).toFixed(2); // presentation only; no payload changes
    return Object.values(data.benchmarks || {}).filter(q => q.source === 'BOP_API' || q.provenance?.valuation_method === 'monthly_strip').map(q => {
      const evidence = q.provenance?.original_capture?.provenance || q.provenance;
      if (evidence?.valuation_method !== 'monthly_strip') return '';
      return `<details class="bbg-strip-evidence"><summary>Monthly calculation · ${esc(evidence.requested_label || q.structure_id)} · ${evidence.monthly_values.length} months</summary>
        <p>Each month settles independently. Net = Buy − Sell. Strip price = Σ(barrels × monthly price) ÷ Σ(barrels). Zero premiums are included.</p>
        <div class="bbg-strip-table"><table><thead><tr><th>Month</th><th>Barrels</th><th>Buy ($/bbl)</th><th>Sell ($/bbl)</th><th>Net ($/bbl)</th><th>Swap ($/bbl)</th><th>Buy vol (%)</th><th>Sell vol (%)</th></tr></thead><tbody>
          ${evidence.monthly_values.map(r => `<tr><td>${esc(r.month)}</td><td>${esc(r.quantity_bbl)}</td><td>${money(r.buy_leg_premium)}</td><td>${money(r.sell_leg_premium)}</td><td>${money(r.net_premium)}</td><td>${money(r.swap_ref)}</td><td>${r.upper_avg_vol == null ? '—' : esc(r.upper_avg_vol)}</td><td>${r.lower_avg_vol == null ? '—' : esc(r.lower_avg_vol)}</td></tr>`).join('')}
        </tbody></table></div><p>Total: ${esc(evidence.aggregation.total_quantity_bbl)} bbl · Weighted net: ${money(q.net_premium ?? q.premium)} USD/bbl · Source: ${esc(RFQDates.dateTime(q.valuation_at))}. Display: 2 decimals. ${evidence.aggregation.decimal_projection ? 'Calculated from original monthly values; up to 28 significant digits and 28 decimal places are stored. Exact fractions are retained.' : 'Finite averages retain their original precision.'} Volatility is retained per month, not averaged into a strip volatility.</p></details>`;
    }).join('');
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
      <div class="bbg-api-heading"><div><h3>Direct Bloomberg prices</h3>
        <p>Desktop API · Saved BOP legs · No cursor automation or Excel refresh.</p></div></div>
      <div class="bbg-api-controls"><label>Fetch scope <select class="input-field" data-api-scope aria-label="Direct Bloomberg fetch scope" disabled><option>Checking setup…</option></select></label>
        <button class="btn btn-sm btn-primary" data-api-fetch type="button" disabled>Fetch Bloomberg</button>
        <button class="btn btn-sm btn-secondary" data-api-refresh type="button">Check setup</button></div>
      <p data-api-status role="status" aria-live="polite">Checking exact BOP mappings for this RFQ…</p>
      <details class="bbg-capture-help"><summary>Mapping &amp; setup details</summary>
        <p>Only verified IDs matching the requested months, strikes and quantities are used. Unmapped structures stay unchanged. Review returned prices, then use Save Benchmark above.</p>
        <p data-api-volatility></p><div data-api-diagnostic></div>
        <div class="bbg-api-mappings" data-api-mappings></div>
      </details><div data-api-result aria-live="polite"></div>`;
    const select = container.querySelector('[data-api-scope]');
    const button = container.querySelector('[data-api-fetch]');
    const refresh = container.querySelector('[data-api-refresh]');
    const status = container.querySelector('[data-api-status]');
    container.querySelector('[data-api-result]').innerHTML = reviewHTML({benchmarks:options.reviewed?.() || {}});
    let plan = null, loading = false;
    const current = () => mounts.get(container) === instance && sameContext(JSON.parse(binding), options.context());
    const keys = () => scopeKeys(plan, select.value);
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
        select.innerHTML = scopeOptionsHTML(plan);
        const mapped = plan.rows.filter(r => r.mapping).length;
        const scopeHelp = !mapped ? 'No exact mappings are available. Configure verified BOP IDs before fetching.' :
          mapped < plan.rows.length ? 'All requested is unavailable. Choose All mapped structures to fetch the available rows together; unmapped rows stay unchanged.' :
          'Choose all requested structures or one mapped structure.';
        if (plan.errors.length) {
          const isConfigErr = plan.errors.some(e => e.includes('No such file') || e.includes('bloomberg-bop') || e.includes('Errno 2'));
          if (isConfigErr) {
            status.innerHTML = `<div class="bbg-warning-callout">
              <div class="bbg-warning-callout__title">Bloomberg Desktop API is not configured on this workstation.</div>
              <div class="bbg-warning-callout__desc">Complete the live Excel check or switch to &lsquo;Other laptop &middot; Import&rsquo; above.</div>
            </div>`;
          } else {
            status.textContent = plan.errors.join(' ');
          }
        } else {
          status.textContent = `${mapped}/${plan.rows.length} structures mapped. ${scopeHelp} Prices are not saved automatically.`;
        }
        container.querySelector('[data-api-mappings]').innerHTML = plan.rows.map(mappingHTML).join('');
        container.querySelector('[data-api-volatility]').textContent = plan.volatility_mapped
          ? 'Volatility is mapped in percent. Monthly strips retain each month’s leg vols separately.'
          : 'Volatility is not mapped. Configure a verified volatility field to retrieve it; premium retrieval is unchanged.';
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
      options.onBusy?.(true);
      const selectedKeys = keys();
      status.textContent = `Fetching ${selectedKeys.length}/${plan.rows.length} requested structures. The mouse remains available; nothing is being saved.`;
      try {
        const data = await fetchPreview({...options, valid:t => current() && options.valid(t)}, selectedKeys, ticket);
        if (current()) {
          const remaining = plan.rows.length - selectedKeys.length;
          status.textContent = `${data.count} structures returned for review.${remaining ? ` ${remaining} requested structures were outside this fetch and stay unchanged.` : ''} Use Save Benchmark only after checking values and source time.`;
          container.querySelector('[data-api-result]').innerHTML = reviewHTML(data);
        }
      } catch (error) { if (current()) status.textContent = error.message; options.toast?.(error.message, 'error'); }
      finally { loading = false; options.onBusy?.(false); if (current()) controls(); }
    };
    check();
  }
  return {mount, fetchPreview, sameContext, scopeKeys, scopeOptionsHTML, mappingHTML, reviewHTML};
});
