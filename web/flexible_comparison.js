/* Exact-structure prices in the shared ATM/Flexible comparison screen.
   Filters affect only this table. Rankings and arithmetic come from the server. */
window.RFQFlexibleComparison = (() => {
  const esc = v => String(v ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
  const strikeLabel = s => typeof RFQStructureSorting !== 'undefined' && RFQStructureSorting.strikeLabel
    ? RFQStructureSorting.strikeLabel(s) : s.product === 'BRENT_APO_PUT' ? s.buy_put_strike + ' Put' : s.buy_put_strike + '/' + s.sell_put_strike;
  const present = v => v !== null && v !== undefined && v !== '';
  const roundHalfUp = (v, digits = 2) => {
    if (v == null || !Number.isFinite(Number(v))) return null;
    const n = Number(v);
    const sign = n < 0 ? -1 : 1;
    const factor = Math.pow(10, digits);
    return sign * (Math.round((Math.abs(n) + 1e-12) * factor) / factor);
  };
  const money = v => {
    if (!present(v)) return '—';
    const r = roundHalfUp(v, 2);
    return r !== null ? r.toFixed(2) : '—';
  };
  let sessionId = null, periodId = '', pair = '', showLegs = false;
  let options = null;

  function priceCell(row, benchmark = false, product = '') {
    if (!row) return '<span class="text-muted">—</span>';
    const net = benchmark ? row.net_premium : row.effective_net;
    const supplied = benchmark ? row.net_premium : row.quoted_net;
    const buyLeg = row.buy_leg_premium;
    const sellLeg = row.sell_leg_premium;
    const upperVol = row.upper_volume_pct ?? row.upper_volume_allocation_pct;
    const lowerVol = row.lower_volume_pct ?? row.lower_volume_allocation_pct;
    const upperBbl = row.upper_leg_barrels;
    const lowerBbl = row.lower_leg_barrels;
    const derived = !present(supplied) && present(net);
    const mismatch = row.arithmetic_status === 'mismatch';
    const deltaBbg = row.delta_vs_bbg ? ` | Δ vs BBG: ${row.delta_vs_bbg}` : '';
    const deltaBest = row.delta_vs_best ? ` | Δ vs Best: ${row.delta_vs_best}` : '';
    const volText = (present(upperVol) || present(lowerVol))
      ? ` | Vol: Upper ${upperVol ?? 50}%${upperBbl ? ` (${Number(upperBbl).toLocaleString()} bbl)` : ''} / Lower ${lowerVol ?? 50}%${lowerBbl ? ` (${Number(lowerBbl).toLocaleString()} bbl)` : ''}`
      : '';
    const outright = product === 'BRENT_APO_PUT';
    const tooltip = outright ? `Outright bought put premium: $${money(net)} USD/bbl${deltaBbg}${deltaBest}` : `Net Off: $${money(net)}${present(buyLeg) ? ` (Upper: $${money(buyLeg)} − Lower: $${money(sellLeg)})` : ''}${volText}${deltaBbg}${deltaBest}`;

    let html = `<div class="quote-cell-wrap" title="${esc(tooltip)}" style="display:flex; flex-direction:column; align-items:center; justify-content:center;">`;
    html += `<div><span class="matrix-net-val font-mono${mismatch ? ' quote-net--warning' : ''}">${money(net)}</span>`;
    if (row.is_best) html += '<span class="matrix-best-star" title="Lowest premium for this exact structure (Rank 1)"> ★</span>';
    html += '</div>';

    if (derived && !outright) html += '<span class="quote-basis" title="Net calculated from leg prices" aria-label="Net calculated from leg prices">≈</span>';
    if (mismatch) html += '<span class="quote-basis quote-net--warning" style="font-size:9px; margin-top:1px;">Net differs</span>';

    if (showLegs) {
      if (outright) {
        html += '<div class="quote-legs text-muted">Bought put · sell leg N/A</div>';
      } else if (present(buyLeg) && present(sellLeg)) {
        html += `<div class="matrix-leg-math font-mono" style="display:flex; align-items:center; justify-content:center; gap:2px; margin-top:3px; font-size:10px;" title="Buy − Sell">
          <span class="leg-pill leg-buy" title="Upper Put (Bought)">Buy ${money(buyLeg)}</span>
          <span class="leg-minus" style="font-weight:500; color:var(--text-muted);" title="Buy − Sell">−</span>
          <span class="leg-pill leg-sell" title="Lower Put (Sold)">Sell ${money(sellLeg)}</span>
          <span style="position:absolute; width:1px; height:1px; overflow:hidden; clip:rect(0,0,0,0);">Buy − Sell</span>
        </div>`;
      } else {
        html += `<div class="quote-legs text-muted" title="${present(buyLeg) || present(sellLeg) ? 'Partial leg prices' : 'Net only; leg prices unavailable'}">Buy ${money(buyLeg)} · Sell ${money(sellLeg)}</div>`;
      }
      if (!outright && benchmark && (present(upperVol) || present(lowerVol))) {
        html += `<div class="matrix-vol-alloc font-mono" style="display:flex; align-items:center; justify-content:center; gap:4px; margin-top:2px; font-size:9.5px; color:var(--text-secondary);" title="Volume Allocation %">
          <span title="Upper Put Volume %">Vol: ${upperVol ?? 50}%${upperBbl ? ` (${Number(upperBbl).toLocaleString()} bbl)` : ''}</span>
          <span>/</span>
          <span title="Lower Put Volume %">${lowerVol ?? 50}%${lowerBbl ? ` (${Number(lowerBbl).toLocaleString()} bbl)` : ''}</span>
        </div>`;
      }
      if (mismatch) html += `<span class="quote-basis quote-net--warning">Calculated ${money(row.calculated_net)} · Quoted ${money(supplied)}</span>`;
    }
    html += '</div>';
    return html;
  }

  function filteredStructures(data) {
    return RFQStructureSorting.sortExactStructuresForDisplay(data.structures, data.periods).filter(s => (!periodId || s.period_id === periodId) &&
      (!pair || strikeLabel(s) === pair));
  }

  function renderRows() {
    if (!options) return;
    const {data, summaries, grouped, head, body, table, controls} = options;
    const rows = filteredStructures(data);
    const isda = summaries.filter(c => c.isda_category === 'ISDA').length;
    const non = summaries.length - isda;
    const boundary = index => grouped && index === isda && non ? ' isda-group-boundary' : '';
    let headers = '';
    if (grouped && summaries.length) headers = `<tr><th colspan="3"></th>${isda ? `<th colspan="${isda}" class="group-header-isda">ISDA CP</th>` : ''}${non ? `<th colspan="${non}" class="group-header-nonisda">NON-ISDA CP</th>` : ''}</tr>`;
    head.innerHTML = headers + `<tr><th scope="col">Tenor</th><th scope="col">Product / strikes</th><th scope="col" class="matrix-bbg-cell">BBG premium</th>${summaries.map((c, i) => `<th scope="col" class="${boundary(i)}">${esc(c.cp_name)}${!grouped ? `<span class="quote-basis">${esc(c.isda_category)}</span>` : ''}</th>`).join('')}</tr>`;
    body.innerHTML = rows.map(s => `<tr data-structure-id="${esc(s.structure_id)}"><th scope="row" title="${esc(s.delivery_months.join(', '))}">${esc(s.period_label)}</th>
      <td class="quote-strikes"><span class="quote-strike">${esc(strikeLabel(s))}</span>${s.default_monthly_quantity_bbl ? `<span class="quote-qty">${Number(s.default_monthly_quantity_bbl).toLocaleString()} bbl/m</span>` : ''}</td>
      <td class="matrix-bbg-cell">${s.bbg_benchmark?.available ? priceCell(s.bbg_benchmark, true, s.product) : '<span class="text-muted">—</span>'}</td>
      ${summaries.map((cp, i) => { const q = s.leaderboard.find(r => r.cp_name === cp.cp_name); return `<td class="${q?.is_best ? 'matrix-best-cell' : ''}${boundary(i)}">${priceCell(q, false, s.product)}</td>`; }).join('')}</tr>`).join('') || `<tr><td colspan="${3 + summaries.length}" class="empty-hint">No requested structures match these filters.</td></tr>`;
    if (typeof table.querySelector === 'function' && typeof table.insertAdjacentHTML === 'function') {
      table.querySelector('colgroup')?.remove();
      table.insertAdjacentHTML('afterbegin', `<colgroup><col class="matrix-col-tenor"><col class="matrix-col-strikes"><col class="matrix-col-bbg">${summaries.map(() => '<col class="matrix-col-cp">').join('')}</colgroup>`);
    }
    table.classList.add('exact-price-matrix');
    table.classList.toggle('exact-price-matrix--legs', showLegs);
    const countEl = controls.querySelector('[data-count]');
    if (countEl) countEl.textContent = `${rows.length} / ${(data.structures || []).length} structures`;
    const legsCheckbox = controls.querySelector('#liveExactLegs');
    if (legsCheckbox) legsCheckbox.checked = showLegs;
    const btnNet = controls.querySelector('#btnModeNetOnly');
    const btnLegs = controls.querySelector('#btnModeShowLegs');
    if (btnNet && btnLegs) {
      btnNet.classList.toggle('active', !showLegs);
      btnLegs.classList.toggle('active', showLegs);
      btnNet.setAttribute('aria-pressed', String(!showLegs));
      btnLegs.setAttribute('aria-pressed', String(showLegs));
    }
  }

  function mount(config) {
    options = config;
    const {data, controls} = config;
    const hasOutright = data.structures.some(s => s.product === 'BRENT_APO_PUT');
    if (sessionId !== data.session_id) { sessionId = data.session_id; periodId = ''; pair = ''; showLegs = false; }
    const periods = RFQStructureSorting.sortPeriodsForDisplay(data.periods);
    const pairs = [...new Set((data.structures || []).map(s => strikeLabel(s)))];
    if (!periods.some(p => p.period_id === periodId)) periodId = '';
    if (!pairs.includes(pair)) pair = '';
    controls.hidden = false;
    controls.innerHTML = `
      <div class="exact-comparison-toolbar">
        <div style="display:flex; align-items:center; gap:12px; flex-wrap:wrap;">
          <label style="font-size:12px; color:var(--text-secondary); display:flex; align-items:center; gap:6px;">
            Tenor:
            <select id="liveExactTenor" class="input-field" style="padding:4px 8px; font-size:12px;">
              <option value="">All tenors</option>
              ${periods.map(p => `<option value="${esc(p.period_id)}" ${p.period_id === periodId ? 'selected' : ''}>${esc(p.label)}</option>`).join('')}
            </select>
          </label>
          <label style="font-size:12px; color:var(--text-secondary); display:flex; align-items:center; gap:6px;">
            Strike pair:
            <select id="liveExactPair" class="input-field" style="padding:4px 8px; font-size:12px;">
              <option value="">All strike pairs</option>
              ${pairs.map(p => `<option value="${esc(p)}" ${p === pair ? 'selected' : ''}>${esc(p)}</option>`).join('')}
            </select>
          </label>
          <div class="pill-group" role="group" aria-label="Price display">
            <button type="button" class="pill-btn ${!showLegs ? 'active' : ''}" id="btnModeNetOnly" aria-pressed="${!showLegs}">${hasOutright ? 'Premium only' : 'Net only'}</button>
            <button type="button" class="pill-btn ${showLegs ? 'active' : ''}" id="btnModeShowLegs" aria-pressed="${showLegs}">${hasOutright ? 'Premium' : 'Net'} &amp; legs</button>
          </div>
        </div>
        <div style="display:flex; align-items:center; gap:10px;">
          <span data-count class="text-muted font-mono" style="font-size:11.5px;" role="status"></span>
          <span class="exact-price-help">USD/bbl · Buy / Sell leg prices · — unavailable · ≈ calculated net. Filters affect this table only.</span>
        </div>
      </div>
    `;
    const tenorSelect = controls.querySelector('#liveExactTenor');
    if (tenorSelect) tenorSelect.onchange = e => { periodId = e.target.value; renderRows(); };
    const pairSelect = controls.querySelector('#liveExactPair');
    if (pairSelect) pairSelect.onchange = e => { pair = e.target.value; renderRows(); };
    const legsCheckbox = controls.querySelector('#liveExactLegs');
    if (legsCheckbox) {
      legsCheckbox.onchange = e => {
        showLegs = !!(e.target && e.target.checked);
        renderRows();
      };
    }
    const btnNet = controls.querySelector('#btnModeNetOnly');
    const btnLegs = controls.querySelector('#btnModeShowLegs');
    if (btnNet && btnLegs) {
      btnNet.onclick = () => { showLegs = false; renderRows(); };
      btnLegs.onclick = () => { showLegs = true; renderRows(); };
    }
    renderRows();
  }

  function reset() { sessionId = null; options = null; periodId = ''; pair = ''; showLegs = false; }
  return {mount, reset, priceCell};
})();
