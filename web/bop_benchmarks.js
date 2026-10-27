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
      `<option value="__mapped__">All mapped structures (${mapped}/${rows.length})</option>` : '';
    return '<option value="__all__">All requested structures</option>' + mappedOption + rows.map(r =>
      `<option value="${esc(r.key)}" ${r.mapping ? '' : 'disabled'}>${esc(r.label)}${r.mapping ? '' : ' — no exact mapping'}</option>`).join('');
  }

  function mappingHTML(row) {
    const mapping = row.mapping;
    if (!mapping) return `<div><strong>${esc(row.label)}</strong><span>${esc(row.issue)}</span></div>`;
    if (!['monthly_strip', 'monthly_reference_average'].includes(mapping.valuation_method)) {
      return `<div><strong>${esc(row.label)}</strong><span>Direct BOP · Buy: ${esc(mapping.buy_bop_id)} · Sell: ${esc(mapping.sell_bop_id)}</span></div>`;
    }
    return `<details><summary>${esc(row.label)} · ${mapping.valuation_method === 'monthly_reference_average' ? 'Monthly average' : 'Monthly strip'} · ${mapping.monthly_legs.length} months</summary>
      <p>${mapping.valuation_method === 'monthly_reference_average' ? 'Comparison benchmark: average of matching monthly prices. This is not a directly priced period option.' : 'Independently settled months, weighted by requested barrels.'} Every month is required.</p>
      ${mapping.monthly_legs.map(leg => `<div>${esc(leg.month)} · Buy: ${esc(leg.buy_bop_id)} · Sell: ${esc(leg.sell_bop_id)}</div>`).join('')}</details>`;
  }

  function reviewHTML(data) {
    const money = v => Number(v).toFixed(2); // presentation only; no payload changes
    const swap = v => Number(v).toFixed(3);
    const vol = v => v == null || v === '' ? '—' : Number(v).toFixed(3);
    return Object.values(data.benchmarks || {}).filter(q => q.source === 'BOP_API' || q.provenance?.valuation_method === 'monthly_strip').map(q => {
      const evidence = q.provenance?.original_capture?.provenance || q.provenance;
      if (!['monthly_strip', 'monthly_reference_average'].includes(evidence?.valuation_method)) return '';
      const reference = evidence.valuation_method === 'monthly_reference_average';
      return `<details class="bbg-strip-evidence"><summary>Monthly calculation · ${esc(evidence.requested_label || q.structure_id)} · ${evidence.monthly_values.length} months</summary>
        <p>${evidence.valuation_method === 'monthly_reference_average' ? 'Comparison benchmark = sum of monthly prices ÷ number of months. This is not a directly priced period option.' : 'Each month settles independently. Strip price = Σ(barrels × monthly price) ÷ Σ(barrels).'} Net = Buy − Sell. Zero premiums are included.</p>
        <div class="bbg-strip-table"><table><thead><tr><th>Month</th><th>${reference ? 'Month weight' : 'Barrels'}</th><th>Buy ($/bbl)</th><th>Sell ($/bbl)</th><th>Net ($/bbl)</th><th>Swap ($/bbl)</th><th>Buy vol (%)</th><th>Sell vol (%)</th></tr></thead><tbody>
          ${evidence.monthly_values.map(r => `<tr><td>${esc(r.month)}</td><td>${reference ? '1' : esc(r.quantity_bbl)}</td><td>${money(r.buy_leg_premium)}</td><td>${money(r.sell_leg_premium)}</td><td>${money(r.net_premium)}</td><td>${swap(r.swap_ref)}</td><td>${vol(r.upper_avg_vol)}</td><td>${vol(r.lower_avg_vol)}</td></tr>`).join('')}
        </tbody></table></div><p>${reference ? `Equal average: ${evidence.monthly_values.length} months · Net benchmark:` : `Total: ${esc(evidence.aggregation.total_quantity_bbl)} bbl · Weighted net:`} ${money(q.net_premium ?? q.premium)} USD/bbl · Source: ${esc(RFQDates.dateTime(q.valuation_at))}. Prices display 2 decimals. Swap ref displays 3 decimals. ${evidence.aggregation.decimal_projection ? 'Calculated from original monthly values; up to 28 significant digits and 28 decimal places are stored. Exact fractions are retained.' : 'Finite averages retain their original precision.'} Volatility is retained per month, not averaged into a strip volatility.</p></details>`;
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
      <p data-api-volatility></p>
      <details class="bbg-capture-help"><summary>Mapping &amp; setup details</summary>
        <p>Only verified IDs matching the requested months, strikes and quantities are used. Unmapped structures stay unchanged. Review returned prices, then use Save Benchmark above.</p>
        <div data-api-diagnostic></div>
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
        const scopeHelp = !mapped ? 'Bloomberg setup is required. Review the mapping details below.' :
          mapped < plan.rows.length ? 'Choose All mapped structures to fetch the available prices. See details below for the remaining structures.' :
          'Ready to fetch. Review the returned values before saving.';
        if (plan.errors.length) {
          const isConfigErr = plan.errors.some(e => e.includes('No such file') || e.includes('bloomberg-bop') || e.includes('Errno 2'));
          if (isConfigErr) {
            status.innerHTML = `<div class="bbg-warning-callout">
              <div class="bbg-warning-callout__title">Bloomberg Desktop API is not configured on this workstation.</div>
              <div class="bbg-warning-callout__desc">Install the approved Bloomberg configuration on this workstation, then select Check setup.</div>
            </div>`;
          } else {
            status.textContent = errorText(plan.errors.join(' '));
          }
        } else {
          status.textContent = `${mapped} of ${plan.rows.length} structures available. ${scopeHelp}`;
        }
        container.querySelector('[data-api-mappings]').innerHTML = plan.rows.map(mappingHTML).join('');
        container.querySelector('[data-api-volatility]').textContent = plan.volatility_mapped
          ? 'Volatility is mapped in percent. Monthly strips retain each month’s leg vols separately.'
          : 'Buy and Sell Avg Vol are not configured. Run the launcher with --setup-avg-vol on the Bloomberg workstation to verify the field against OVML, then select Check setup. Prices can still be fetched.';
      } catch (error) {
        if (current()) { plan = null; status.textContent = errorText(error); }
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
      status.textContent = `Fetching ${selectedKeys.length} structures from Bloomberg…`;
      try {
        const data = await fetchPreview({...options, valid:t => current() && options.valid(t)}, selectedKeys, ticket);
        if (current()) {
          const remaining = plan.rows.length - selectedKeys.length;
          status.textContent = `${data.count} structures returned for review.${remaining ? ` ${remaining} requested structures were outside this fetch and stay unchanged.` : ''} Use Save Benchmark only after checking values and source time.`;
          container.querySelector('[data-api-result]').innerHTML = reviewHTML(data);
        }
      } catch (error) { if (current()) status.textContent = errorText(error); options.toast?.(errorText(error), 'error'); }
      finally { loading = false; options.onBusy?.(false); if (current()) controls(); }
    };
    check();
  }
  return {mount, fetchPreview, sameContext, scopeKeys, scopeOptionsHTML, mappingHTML, reviewHTML};
});
