/* Live Cross-Counterparty Comparison & Ranking for Flexible RFQ Structures (Phase 5).
   Senior Expert UI/UX & Financial Analytics implementation:
   - Scannable Overview Matrix (Period × Strike Pair with Best CP & BBG deltas)
   - Detailed Single-Structure Leaderboard (Rank 1 Best execution, exact deltas, leg breakdown)
   - CP Participation & Win-Rate summary
*/
window.RFQFlexibleComparison = (() => {
  const esc = v => String(v ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));

  let containerEl = null;
  let summaryData = null;
  let selectedStructureId = null;
  let activePeriodFilter = 'ALL';

  function formatMoney(val) {
    if (val === null || val === undefined || val === '') return '—';
    const n = Number(val);
    if (!Number.isFinite(n)) return String(val);
    return n.toFixed(2);
  }

  function deltaClass(deltaNum) {
    if (deltaNum === null || deltaNum === undefined) return 'delta-neutral';
    if (deltaNum < 0) return 'delta-favorable'; // cheaper than benchmark/best
    if (deltaNum > 0) return 'delta-unfavorable';
    return 'delta-zero';
  }

  function render(target, data) {
    containerEl = target;
    summaryData = data;

    if (!summaryData || !summaryData.structures || summaryData.structures.length === 0) {
      containerEl.innerHTML = `
        <div class="empty-state">
          <div class="empty-state__icon">📊</div>
          <div class="empty-state__title">No Structures Available</div>
          <div class="empty-state__desc">Configure requested structures and approve CP quotes to view live comparisons.</div>
        </div>
      `;
      return;
    }

    if (!selectedStructureId || !summaryData.structures.find(s => s.structure_id === selectedStructureId)) {
      selectedStructureId = summaryData.structures[0].structure_id;
    }

    const currentStructure = summaryData.structures.find(s => s.structure_id === selectedStructureId) || summaryData.structures[0];

    containerEl.innerHTML = `
      <div class="flex-comp-container">
        <!-- Top Summary Bar -->
        <div class="flex-comp-header">
          <div class="flex-comp-header__info">
            <h2 class="flex-comp-header__title">⚡ Live Cross-Counterparty Comparison</h2>
            <div class="flex-comp-header__meta">
              <span class="badge badge--planning" style="background:rgba(59,130,246,0.15); color:#60a5fa; border:1px solid rgba(59,130,246,0.3);">
                ${summaryData.structures_count} Structures Requested
              </span>
              <span class="badge" style="background:rgba(16,185,129,0.15); color:#34d399; border:1px solid rgba(16,185,129,0.3);">
                ${summaryData.quoted_structures_count} Quoted (${summaryData.total_quotes_count} quotes across ${summaryData.panel_cp_count} CPs)
              </span>
              <span class="badge" style="background:rgba(245,158,11,0.15); color:#fbbf24; border:1px solid rgba(245,158,11,0.3);">
                ${summaryData.benchmarked_structures_count} BBG Benchmarked
              </span>
            </div>
          </div>
          <div class="flex-comp-header__actions" style="display:flex; align-items:center; gap:8px;">
            <button type="button" class="btn btn-primary btn-sm" id="flexCompExportBtn" style="display:inline-flex; align-items:center; gap:6px;">📥 Export Master Excel (.xlsx)</button>
            <button type="button" class="btn btn-secondary btn-sm" id="flexCompRefreshBtn">🔄 Refresh Comparison</button>
          </div>
        </div>

        <!-- Scannable Matrix Grid (Overview) -->
        <div class="flex-comp-section">
          <div class="flex-comp-section__header">
            <div class="flex-comp-section__title">📐 Matrix Overview — Best Execution by Structure</div>
            <div class="flex-comp-section__hint">Click any cell to drill into that structure's detailed leaderboard.</div>
          </div>
          <div class="flex-comp-matrix-wrap">
            <table class="flex-comp-matrix">
              <thead>
                <tr>
                  <th style="min-width:110px;">Delivery Period</th>
                  ${getUniquePairs(summaryData).map(pair => `
                    <th class="text-center font-mono">
                      <div style="font-size:13px; font-weight:700;">${pair.buy}/${pair.sell}</div>
                      <div style="font-size:10px; color:var(--text-muted); font-weight:normal;">$${pair.width}w</div>
                    </th>
                  `).join('')}
                </tr>
              </thead>
              <tbody>
                ${summaryData.periods.map(period => {
                  const items = summaryData.matrix[period.period_id] || [];
                  return `
                    <tr>
                      <td class="font-medium" style="color:var(--text-main, #e2e8f0); white-space:nowrap;">
                        <strong>${esc(period.label)}</strong>
                        <div style="font-size:10.5px; color:var(--text-muted);">${period.delivery_months.length} mos</div>
                      </td>
                      ${getUniquePairs(summaryData).map(pair => {
                        const cell = items.find(i => i.buy_put_strike === pair.buy && i.sell_put_strike === pair.sell);
                        if (!cell) return `<td class="flex-comp-cell flex-comp-cell--empty">—</td>`;
                        const isSelected = cell.structure_id === selectedStructureId;
                        return `
                          <td class="flex-comp-cell ${isSelected ? 'is-selected' : ''}" data-sid="${cell.structure_id}">
                            ${cell.best_cp ? `
                              <div class="flex-comp-cell__best">
                                <span class="flex-comp-cell__cp">${esc(cell.best_cp)}</span>
                                <span class="flex-comp-cell__price font-mono">$${formatMoney(cell.best_net)}</span>
                              </div>
                              <div class="flex-comp-cell__sub font-mono">
                                ${cell.bbg_net ? `
                                  <span class="text-muted">BBG $${formatMoney(cell.bbg_net)}</span>
                                  <span class="flex-comp-delta ${deltaClass(cell.best_delta_vs_bbg ? parseFloat(cell.best_delta_vs_bbg) : null)}">${esc(cell.best_delta_vs_bbg || '—')}</span>
                                ` : `
                                  <span class="text-muted">${cell.quoted_count} CPs</span>
                                `}
                              </div>
                            ` : `
                              <div class="flex-comp-cell__unquoted">No quotes</div>
                            `}
                          </td>
                        `;
                      }).join('')}
                    </tr>
                  `;
                }).join('')}
              </tbody>
            </table>
          </div>
        </div>

        <!-- Selected Structure Leaderboard Drilldown -->
        <div class="flex-comp-section" id="flexStructureDrilldown">
          <div class="flex-comp-section__header flex-comp-section__header--detail">
            <div>
              <div class="flex-comp-section__title" style="display:flex; align-items:center; gap:8px;">
                <span>🏆 Leaderboard:</span>
                <span class="accent font-mono" style="font-size:16px;">${esc(currentStructure.period_label)} · ${esc(currentStructure.buy_put_strike)}/${esc(currentStructure.sell_put_strike)} Put Spread</span>
                <span class="badge badge--planning" style="font-size:11px;">$${esc(currentStructure.width)} width</span>
              </div>
              <div class="flex-comp-section__hint" style="margin-top:4px;">
                Months: ${esc(currentStructure.delivery_months.join(', '))} · Quoted: ${currentStructure.quoted_count} CPs · Rank sorted by lowest Net Premium ($/bbl).
              </div>
            </div>
            <!-- Period & Structure Quick Selector -->
            <div class="flex-comp-selector">
              <label for="flexStructureSelect" class="text-muted" style="font-size:11px; margin-right:6px;">Switch Structure:</label>
              <select id="flexStructureSelect" class="input-field font-mono" style="padding:4px 8px; font-size:12px;">
                ${summaryData.structures.map(s => `
                  <option value="${s.structure_id}" ${s.structure_id === selectedStructureId ? 'selected' : ''}>
                    ${esc(s.period_label)} ${esc(s.buy_put_strike)}/${esc(s.sell_put_strike)} (${s.quoted_count} CPs${s.best_cp ? ' · Best: ' + s.best_cp : ''})
                  </option>
                `).join('')}
              </select>
            </div>
          </div>

          <!-- Benchmark Header Card -->
          <div class="flex-comp-benchmark-card">
            <div class="flex-comp-benchmark-card__title">
              <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true"><circle cx="12" cy="12" r="10"></circle><polyline points="12 6 12 12 16 14"></polyline></svg>
              <span>Bloomberg Market Benchmark</span>
            </div>
            <div class="flex-comp-benchmark-card__body">
              ${currentStructure.bbg_benchmark.available ? `
                <div class="flex-comp-bm-item">
                  <span class="flex-comp-bm-item__label">BBG Net Premium:</span>
                  <span class="flex-comp-bm-item__value accent font-mono">$${formatMoney(currentStructure.bbg_benchmark.net_premium)}/bbl</span>
                </div>
                ${currentStructure.bbg_benchmark.buy_leg_premium ? `
                  <div class="flex-comp-bm-item">
                    <span class="flex-comp-bm-item__label">Buy Leg (${currentStructure.buy_put_strike}P):</span>
                    <span class="flex-comp-bm-item__value font-mono">$${formatMoney(currentStructure.bbg_benchmark.buy_leg_premium)}</span>
                  </div>
                ` : ''}
                ${currentStructure.bbg_benchmark.sell_leg_premium ? `
                  <div class="flex-comp-bm-item">
                    <span class="flex-comp-bm-item__label">Sell Leg (${currentStructure.sell_put_strike}P):</span>
                    <span class="flex-comp-bm-item__value font-mono">$${formatMoney(currentStructure.bbg_benchmark.sell_leg_premium)}</span>
                  </div>
                ` : ''}
                ${currentStructure.bbg_benchmark.swap_ref ? `
                  <div class="flex-comp-bm-item">
                    <span class="flex-comp-bm-item__label">Swap Ref:</span>
                    <span class="flex-comp-bm-item__value font-mono">$${formatMoney(currentStructure.bbg_benchmark.swap_ref)}</span>
                  </div>
                ` : ''}
                ${currentStructure.bbg_benchmark.valuation_at ? `
                  <div class="flex-comp-bm-item">
                    <span class="flex-comp-bm-item__label">Valuation Time:</span>
                    <span class="flex-comp-bm-item__value font-mono">${esc(currentStructure.bbg_benchmark.valuation_at.substring(11,19))} MYT</span>
                  </div>
                ` : ''}
              ` : `
                <div class="text-muted" style="font-size:12px; font-style:italic;">
                  ⚠️ No reviewed Bloomberg benchmark available for this structure. Delta vs BBG is disabled; CP-to-CP ranking remains valid.
                </div>
              `}
            </div>
          </div>

          <!-- Leaderboard Table -->
          ${currentStructure.leaderboard.length > 0 ? `
            <div class="table-container" style="margin-top:12px;">
              <table class="flex-leaderboard-table">
                <thead>
                  <tr>
                    <th style="width:60px;" class="text-center">Rank</th>
                    <th style="min-width:140px;">Counterparty</th>
                    <th class="text-right font-mono" style="min-width:110px;">Net Premium</th>
                    <th class="text-right font-mono" style="min-width:100px;">Δ vs Best</th>
                    <th class="text-right font-mono" style="min-width:100px;">Δ vs BBG</th>
                    <th class="text-right font-mono" style="min-width:90px;">Buy ${currentStructure.buy_put_strike}P</th>
                    <th class="text-right font-mono" style="min-width:90px;">Sell ${currentStructure.sell_put_strike}P</th>
                    <th class="text-right font-mono" style="min-width:90px;">Swap Ref</th>
                    <th class="text-center" style="min-width:90px;">Quote Time</th>
                    <th style="min-width:120px;">Price Basis</th>
                  </tr>
                </thead>
                <tbody>
                  ${currentStructure.leaderboard.map(c => `
                    <tr class="${c.is_best ? 'row-best-cp' : ''}">
                      <td class="text-center">
                        ${c.is_best ? `
                          <span class="rank-badge rank-badge--1">1</span>
                        ` : `
                          <span class="rank-badge">${c.rank}</span>
                        `}
                      </td>
                      <td>
                        <div class="font-medium" style="display:flex; align-items:center; gap:6px;">
                          <span>${esc(c.cp_name)}</span>
                          ${c.is_best ? `<span class="badge badge--success" style="font-size:9.5px; padding:1px 5px;">BEST</span>` : ''}
                          ${c.is_sole_quote ? `<span class="badge badge--planning" style="font-size:9px; padding:1px 4px;">Single</span>` : ''}
                        </div>
                        ${c.response_coverage === 'partial' ? `
                          <div style="font-size:10px; color:var(--text-muted);">Partial response</div>
                        ` : ''}
                      </td>
                      <td class="text-right font-mono font-bold" style="font-size:13.5px; ${c.is_best ? 'color:#10b981;' : ''}">
                        $${formatMoney(c.effective_net)}
                      </td>
                      <td class="text-right font-mono font-medium">
                        <span class="flex-comp-delta ${c.rank === 1 ? 'delta-zero' : 'delta-unfavorable'}">
                          ${esc(c.delta_vs_best)}
                        </span>
                      </td>
                      <td class="text-right font-mono font-medium">
                        ${c.delta_vs_bbg ? `
                          <span class="flex-comp-delta ${deltaClass(c.delta_vs_bbg_num)}">
                            ${esc(c.delta_vs_bbg)}
                          </span>
                        ` : `<span class="text-muted">—</span>`}
                      </td>
                      <td class="text-right font-mono text-muted">
                        ${c.buy_leg_premium ? `$${formatMoney(c.buy_leg_premium)}` : '—'}
                      </td>
                      <td class="text-right font-mono text-muted">
                        ${c.sell_leg_premium ? `$${formatMoney(c.sell_leg_premium)}` : '—'}
                      </td>
                      <td class="text-right font-mono text-muted">
                        ${c.swap_ref ? `$${formatMoney(c.swap_ref)}` : '—'}
                      </td>
                      <td class="text-center font-mono text-muted" style="font-size:11.5px;">
                        ${c.quoted_at ? esc(c.quoted_at.substring(11, 19)) : '—'}
                      </td>
                      <td style="font-size:11px;">
                        ${c.net_basis === 'derived_from_legs' ? `
                          <span class="basis-chip basis-chip--calc" title="Calculated from bought & sold leg prices">Calculated from legs</span>
                        ` : `
                          <span class="basis-chip basis-chip--quoted" title="Explicitly quoted by CP">Quoted net</span>
                        `}
                      </td>
                    </tr>
                  `).join('')}
                </tbody>
              </table>
            </div>
          ` : `
            <div class="empty-state" style="padding:24px; margin-top:12px;">
              <div class="empty-state__icon">📭</div>
              <div class="empty-state__title">No Approved Quotes for this Structure</div>
              <div class="empty-state__desc">Approved quotes from the CP Parser tab will automatically appear and rank here.</div>
            </div>
          `}
        </div>

        <!-- CP Panel Participation Summary -->
        <div class="flex-comp-section" style="margin-top:20px;">
          <div class="flex-comp-section__header">
            <div class="flex-comp-section__title">🏛️ Counterparty Participation &amp; Best Execution Summary</div>
          </div>
          <div class="flex-comp-cp-grid">
            ${summaryData.active_cps.map(cp => `
              <div class="flex-comp-cp-card">
                <div class="flex-comp-cp-card__name">${esc(cp.cp_name)}</div>
                <div class="flex-comp-cp-card__stats">
                  <div class="flex-comp-cp-card__stat">
                    <span class="label">Quotes:</span>
                    <span class="val font-mono">${cp.quoted_structures_count} / ${summaryData.structures_count}</span>
                  </div>
                  <div class="flex-comp-cp-card__stat">
                    <span class="label">Best Price (#1):</span>
                    <span class="val font-mono accent" style="font-weight:700;">${cp.best_execution_count}</span>
                  </div>
                </div>
              </div>
            `).join('')}
          </div>
        </div>
      </div>
    `;

    bindEvents();
  }

  function getUniquePairs(data) {
    const pairs = [];
    const seen = new Set();
    for (const s of data.structures) {
      const key = `${s.buy_put_strike}/${s.sell_put_strike}`;
      if (!seen.has(key)) {
        seen.add(key);
        pairs.push({ buy: s.buy_put_strike, sell: s.sell_put_strike, width: s.width });
      }
    }
    return pairs;
  }

  function bindEvents() {
    if (!containerEl) return;

    // Export Master Excel button
    const exportBtn = containerEl.querySelector('#flexCompExportBtn');
    if (exportBtn) {
      exportBtn.addEventListener('click', () => {
        const sid = summaryData?.session_id || '';
        window.location.href = `/api/export-excel?session_id=${encodeURIComponent(sid)}`;
      });
    }

    // Refresh button
    const refreshBtn = containerEl.querySelector('#flexCompRefreshBtn');
    if (refreshBtn) {
      refreshBtn.addEventListener('click', async () => {
        refreshBtn.disabled = true;
        refreshBtn.textContent = 'Refreshing…';
        try {
          const res = await fetch('/api/summary');
          const freshData = await res.json();
          render(containerEl, freshData);
        } catch (e) {
          console.error('Failed to refresh comparison:', e);
        } finally {
          refreshBtn.disabled = false;
          refreshBtn.textContent = '🔄 Refresh Comparison';
        }
      });
    }

    // Structure Dropdown Selector
    const sel = containerEl.querySelector('#flexStructureSelect');
    if (sel) {
      sel.addEventListener('change', (e) => {
        selectedStructureId = e.target.value;
        render(containerEl, summaryData);
        const drilldown = containerEl.querySelector('#flexStructureDrilldown');
        if (drilldown) drilldown.scrollIntoView({ behavior: 'smooth', block: 'start' });
      });
    }

    // Matrix cell clicks
    containerEl.querySelectorAll('.flex-comp-cell[data-sid]').forEach(cell => {
      cell.addEventListener('click', () => {
        selectedStructureId = cell.dataset.sid;
        render(containerEl, summaryData);
        const drilldown = containerEl.querySelector('#flexStructureDrilldown');
        if (drilldown) drilldown.scrollIntoView({ behavior: 'smooth', block: 'start' });
      });
    });
  }

  return {
    mount: (targetEl, data) => render(targetEl, data),
    render: (targetEl, data) => render(targetEl, data),
  };
})();
