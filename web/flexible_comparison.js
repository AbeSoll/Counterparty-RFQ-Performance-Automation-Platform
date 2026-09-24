/* Exact-structure prices in the shared ATM/Flexible comparison screen.
   Filters affect only this table. Rankings and arithmetic come from the server. */
window.RFQFlexibleComparison = (() => {
  const esc = v => String(v ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
  const present = v => v !== null && v !== undefined && v !== '';
  const money = v => present(v) && Number.isFinite(Number(v)) ? Number(v).toFixed(3) : '—';
  let sessionId = null, periodId = '', pair = '', showLegs = false;
  let options = null;

  function priceCell(row, benchmark = false) {
    if (!row) return '<span class="text-muted">—</span>';
    const net = benchmark ? row.net_premium : row.effective_net;
    const supplied = benchmark ? row.net_premium : row.quoted_net;
    const buyLeg = benchmark ? row.buy_leg_premium : row.buy_leg_premium;
    const sellLeg = benchmark ? row.sell_leg_premium : row.sell_leg_premium;
    const derived = !present(supplied) && present(net);
    const mismatch = row.arithmetic_status === 'mismatch';
    const deltaBbg = row.delta_vs_bbg ? ` | Δ vs BBG: ${row.delta_vs_bbg}` : '';
    const deltaBest = row.delta_vs_best ? ` | Δ vs Best: ${row.delta_vs_best}` : '';
    const tooltip = `Net Off: $${money(net)}${present(buyLeg) ? ` (Upper: $${money(buyLeg)} − Lower: $${money(sellLeg)})` : ''}${deltaBbg}${deltaBest}`;

    let html = `<div class="quote-cell-wrap" title="${esc(tooltip)}" style="display:flex; flex-direction:column; align-items:center; justify-content:center;">`;
    html += `<div><span class="matrix-net-val font-mono${mismatch ? ' quote-net--warning' : ''}">${money(net)}</span>`;
    if (row.is_best) html += '<span class="matrix-best-star" title="Lowest net spread (Rank 1)"> ★</span>';
    html += '</div>';

    if (derived) html += '<span class="quote-basis" style="font-size:9px; margin-top:1px;">Calculated</span>';
    if (mismatch) html += '<span class="quote-basis quote-net--warning" style="font-size:9px; margin-top:1px;">Net differs</span>';

    if (showLegs) {
      if (present(buyLeg) && present(sellLeg)) {
        html += `<div class="matrix-leg-math font-mono" style="display:flex; align-items:center; justify-content:center; gap:2px; margin-top:3px; font-size:10px;" title="Buy − Sell">
          <span class="leg-pill leg-buy" title="Upper Put (Bought)">${money(buyLeg)}</span>
          <span class="leg-minus" style="font-weight:bold; color:var(--text-muted);" title="Buy − Sell">−</span>
          <span class="leg-pill leg-sell" title="Lower Put (Sold)">${money(sellLeg)}</span>
          <span style="position:absolute; width:1px; height:1px; overflow:hidden; clip:rect(0,0,0,0);">Buy − Sell</span>
        </div>`;
        if (present(supplied)) {
          html += `<div class="matrix-quoted-note text-muted font-mono" style="font-size:9.5px; margin-top:1px;">Quoted net: ${money(supplied)}</div>`;
        }
      } else {
        html += `<div class="matrix-leg-math text-muted" style="font-size:9.5px; margin-top:3px;">Leg breakdown not supplied</div>`;
      }
    }
    html += '</div>';
    return html;
  }

  function filteredStructures(data) {
    return RFQStructureSorting.sortExactStructuresForDisplay(data.structures, data.periods).filter(s => (!periodId || s.period_id === periodId) &&
      (!pair || `${s.buy_put_strike}/${s.sell_put_strike}` === pair));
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
    head.innerHTML = headers + `<tr><th scope="col">Tenor</th><th scope="col">Upper / Lower strike</th><th scope="col" class="matrix-bbg-cell">BBG net</th>${summaries.map((c, i) => `<th scope="col" class="${boundary(i)}">${esc(c.cp_name)}${!grouped ? `<span class="quote-basis">${esc(c.isda_category)}</span>` : ''}</th>`).join('')}</tr>`;
    body.innerHTML = rows.map(s => `<tr data-structure-id="${esc(s.structure_id)}"><th scope="row" title="${esc(s.delivery_months.join(', '))}">${esc(s.period_label)}</th>
      <td class="quote-strikes">${esc(s.buy_put_strike)} / ${esc(s.sell_put_strike)}</td>
      <td class="matrix-bbg-cell">${s.bbg_benchmark?.available ? priceCell(s.bbg_benchmark, true) : '<span class="text-muted">—</span>'}</td>
      ${summaries.map((cp, i) => { const q = s.leaderboard.find(r => r.cp_name === cp.cp_name); return `<td class="${q?.is_best ? 'matrix-best-cell' : ''}${boundary(i)}">${priceCell(q)}</td>`; }).join('')}</tr>`).join('') || `<tr><td colspan="${3 + summaries.length}" class="empty-hint">No requested structures match these filters.</td></tr>`;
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
    }
  }

  function mount(config) {
    options = config;
    const {data, controls} = config;
    if (sessionId !== data.session_id) { sessionId = data.session_id; periodId = ''; pair = ''; showLegs = false; }
    const periods = RFQStructureSorting.sortPeriodsForDisplay(data.periods);
    const pairs = [...new Set((data.structures || []).map(s => `${s.buy_put_strike}/${s.sell_put_strike}`))];
    if (!periods.some(p => p.period_id === periodId)) periodId = '';
    if (!pairs.includes(pair)) pair = '';
    controls.hidden = false;
    controls.innerHTML = `
      <div style="display:flex; align-items:center; justify-content:space-between; flex-wrap:wrap; gap:12px; margin-bottom:12px; padding:8px 12px; background:var(--surface-sunken, rgba(0,0,0,0.15)); border-radius:8px; border:1px solid var(--border-subtle, rgba(255,255,255,0.06));">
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
          <label class="exact-price-toggle" style="display:inline-flex; align-items:center; gap:6px; font-size:12px; cursor:pointer;">
            <input type="checkbox" id="liveExactLegs" ${showLegs ? 'checked' : ''}>
            <span>Show leg prices (Upper − Lower)</span>
          </label>
          <div class="pill-group" style="display:inline-flex;">
            <button type="button" class="pill-btn ${!showLegs ? 'active' : ''}" id="btnModeNetOnly" style="font-size:11px; padding:3px 10px;">💵 Net Off Only</button>
            <button type="button" class="pill-btn ${showLegs ? 'active' : ''}" id="btnModeShowLegs" style="font-size:11px; padding:3px 10px;">📊 Net Off &amp; Legs</button>
          </div>
        </div>
        <div style="display:flex; align-items:center; gap:10px;">
          <span data-count class="text-muted font-mono" style="font-size:11.5px;" role="status"></span>
          <span style="font-size:11px; color:var(--text-muted);">USD/bbl · Net = Upper Put − Lower Put</span>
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
