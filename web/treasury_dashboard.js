/* Presentation only: financial aggregates are supplied by /api/dashboard. */
(function () {
  let charts = [], sequence = 0, mounted = false, lastData = null, lastView = 'daily', activeHighlightedCp = null, initialParamsApplied = false;
  const esc = v => String(v ?? '—').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
  const num = (v, digits=3) => v == null || !Number.isFinite(Number(v)) ? '—' : Number(v).toFixed(digits);
  const signed = v => v == null ? '—' : `${v > 0 ? '+' : ''}${num(v)}`;
  const minutes = v => v == null ? '—' : `${num(v/60,1)} min`;
  const el = id => document.getElementById(id);
  function destroy() { charts.forEach(c=>c.destroy()); charts=[]; }

  const CP_PALETTE = [
    '#0284c7', '#10b981', '#f59e0b', '#8b5cf6', '#ec4899',
    '#06b6d4', '#f97316', '#14b8a6', '#6366f1', '#a855f7',
    '#ef4444', '#84cc16', '#3b82f6', '#d946ef', '#64748b'
  ];

  function readUrlParams() {
    try {
      const p = new URLSearchParams(window.location.search);
      return {
        tab: p.get('tab'),
        view: p.get('view') || p.get('scope'),
        tenor: p.get('tenor') || p.get('tenor_scope'),
        band: p.get('band') || p.get('width') || p.get('bands'),
        from: p.get('from'),
        to: p.get('to'),
        rfq: p.get('rfq') || p.get('session'),
        cps: p.get('cps') ? p.get('cps').split(',').map(s=>s.trim()).filter(Boolean) : null
      };
    } catch (e) {
      return {};
    }
  }

  function syncUrlParams(view, currentSession, activeCps = null, totalCps = 0) {
    try {
      const url = new URL(window.location.href);
      url.searchParams.set('tab', 'analytics');
      url.searchParams.set('view', view);
      const tenor = el('tdTenor')?.value;
      const band = el('tdBand')?.value;
      if (tenor) url.searchParams.set('tenor', tenor);
      if (band) url.searchParams.set('band', band);
      if (view === 'history') {
        const fromVal = el('tdFrom')?.value;
        const toVal = el('tdTo')?.value;
        if (fromVal) url.searchParams.set('from', fromVal);
        if (toVal) url.searchParams.set('to', toVal);
        if (activeCps && totalCps > 0 && activeCps.size < totalCps) {
          url.searchParams.set('cps', Array.from(activeCps).join(','));
        } else if (activeCps && activeCps.size === totalCps) {
          url.searchParams.delete('cps');
        }
      } else {
        url.searchParams.delete('from');
        url.searchParams.delete('to');
        url.searchParams.delete('cps');
      }
      const rfqId = currentSession?.session_id || window.TreasuryDashboard.sessionId;
      if (rfqId) url.searchParams.set('rfq', rfqId);
      window.history.replaceState({ tab: 'analytics', view, rfq: rfqId }, '', url.pathname + url.search);
    } catch (e) {}
  }

  function printHeaderHtml(session, data, title) {
    return `<div class="td-print-header">
      <div class="td-print-meta">
        <span><strong>GROUP TREASURY &amp; TAX (GCEM)</strong> · Crude Oil Brent APO Put Spread</span>
        <span>Classification: <strong>CONFIDENTIAL / RISK COMMITTEE</strong></span>
      </div>
      <h1>${esc(title || 'RFQ Executive Pricing &amp; Performance Report')}</h1>
      <div class="td-print-meta">
        <span><strong>RFQ Session:</strong> ${esc(session?.session_id || 'Current')} (Date: ${esc(session?.date || '—')} · Sent: ${esc(session?.rfq_t || '—')})</span>
        <span><strong>Benchmark Valuation:</strong> ${esc(data?.benchmark?.timestamp || '—')} · <strong>Engine:</strong> ${esc(data?.calculation_version || '2026.09.07.1')}</span>
        <span><strong>Generated:</strong> ${new Date().toLocaleString()}</span>
      </div>
    </div>`;
  }

  function signoffHtml() {
    return `<div class="td-signoff-grid">
      <div class="td-signoff-box">
        <span class="td-signoff-role">Prepared by (Hedging Dealer)</span>
        <div class="td-signoff-line"></div>
        <span class="td-signoff-date">Signature / Date: _________________________</span>
      </div>
      <div class="td-signoff-box">
        <span class="td-signoff-role">Verified by (Middle Office / Market Risk)</span>
        <div class="td-signoff-line"></div>
        <span class="td-signoff-date">Signature / Date: _________________________</span>
      </div>
      <div class="td-signoff-box">
        <span class="td-signoff-role">Approved by (Head of Treasury / Committee)</span>
        <div class="td-signoff-line"></div>
        <span class="td-signoff-date">Signature / Date: _________________________</span>
      </div>
    </div>`;
  }

  function highlightCp(cp, skipChart = null) {
    if (!cp || cp === activeHighlightedCp) return;
    activeHighlightedCp = cp;

    // 1. Highlight rows across all tables in #tdResults
    const tables = document.querySelectorAll('#tdResults table');
    tables.forEach(table => {
      let hasMatch = false;
      table.querySelectorAll('tbody tr').forEach(row => {
        if (row.dataset.cp === cp) {
          row.classList.add('td-row-highlight');
          hasMatch = true;
        } else {
          row.classList.remove('td-row-highlight');
        }
      });
      if (hasMatch) table.classList.add('td-table-dimmed');
      else table.classList.remove('td-table-dimmed');
    });

    // 2. Synchronize active state on Chart.js instances
    charts.forEach(c => {
      if (!c || c === skipChart || !c.data) return;
      try {
        if (c.config.type === 'bar') {
          const labels = c.data.labels || [];
          const idx = labels.findIndex(l => String(l).startsWith(cp));
          if (idx !== -1) {
            c.setActiveElements([{ datasetIndex: 0, index: idx }]);
            if (c.tooltip) c.tooltip.setActiveElements([{ datasetIndex: 0, index: idx }]);
            c.update('none');
          } else {
            c.setActiveElements([]);
            if (c.tooltip) c.tooltip.setActiveElements([]);
            c.update('none');
          }
        } else if (c.config.type === 'scatter') {
          const data = c.data.datasets[0]?.data || [];
          const idx = data.findIndex(p => p.cp === cp);
          if (idx !== -1) {
            c.setActiveElements([{ datasetIndex: 0, index: idx }]);
            if (c.tooltip) c.tooltip.setActiveElements([{ datasetIndex: 0, index: idx }]);
            c.update('none');
          } else {
            c.setActiveElements([]);
            if (c.tooltip) c.tooltip.setActiveElements([]);
            c.update('none');
          }
        } else if (c.config.type === 'line') {
          const dsIdx = c.data.datasets.findIndex(d => d.label === cp);
          c.data.datasets.forEach((ds, i) => {
            if (ds.label === 'Bloomberg reference') return;
            if (i === dsIdx) {
              ds.borderWidth = 3.5;
              ds.pointRadius = 6;
            } else {
              ds.borderWidth = dsIdx !== -1 ? 1 : 2;
              ds.pointRadius = dsIdx !== -1 ? 2 : 4;
            }
          });
          c.update('none');
        }
      } catch (e) {}
    });
  }

  function clearHighlight(skipChart = null) {
    if (!activeHighlightedCp) return;
    activeHighlightedCp = null;

    document.querySelectorAll('#tdResults table').forEach(t => t.classList.remove('td-table-dimmed'));
    document.querySelectorAll('#tdResults tr.td-row-highlight').forEach(r => r.classList.remove('td-row-highlight'));

    charts.forEach(c => {
      if (!c || c === skipChart || !c.data) return;
      try {
        c.setActiveElements([]);
        if (c.tooltip) c.tooltip.setActiveElements([]);
        if (c.config.type === 'line') {
          c.data.datasets.forEach(ds => {
            if (ds.label === 'Bloomberg reference') return;
            ds.borderWidth = 2;
            ds.pointRadius = 4;
          });
        }
        c.update('none');
      } catch (e) {}
    });
  }

  function bindTableEvents() {
    document.querySelectorAll('#tdResults table tbody tr').forEach(row => {
      const cp = row.dataset.cp;
      if (!cp) return;
      row.classList.add('td-row-interactive');
      row.addEventListener('mouseenter', () => highlightCp(cp));
      row.addEventListener('mouseleave', () => clearHighlight());
    });

    document.querySelectorAll('.td-disposition-select').forEach(sel => {
      sel.addEventListener('change', async (e) => {
        e.stopPropagation();
        const cp = sel.dataset.cp;
        const status = sel.value;
        try {
          const res = await fetch('/api/cp-disposition', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ cp, status })
          });
          const d = await res.json();
          if (d.status === 'updated') {
            if (window.TreasuryDashboard.session) {
              window.TreasuryDashboard.session.cp_dispositions = d.cp_dispositions;
            }
            window.TreasuryDashboard.render();
          }
        } catch (err) {
          console.error('Failed to update counterparty disposition:', err);
        }
      });
    });
  }

  function mount() {
    if (mounted) return;
    mounted = true;
    el('analyticsTab').innerHTML = `<section class="pbi-dashboard">
      <!-- Power BI Slicer Bar -->
      <div class="pbi-slicer-bar">
        <div class="pbi-slicer-left">
          <div class="pbi-slicer-field">
            <label for="tdScope" class="pbi-slicer-label">View Mode</label>
            <select id="tdScope" class="pbi-select">
              <option value="daily">RFQ Comparison</option>
              <option value="history">Historical CP Performance</option>
            </select>
          </div>
          <div class="pbi-slicer-field">
            <label for="tdTenor" class="pbi-slicer-label" id="tdTenorLabel">Tenor Scope</label>
            <select id="tdTenor" class="pbi-select"></select>
          </div>
          <div class="pbi-slicer-field">
            <label for="tdBand" class="pbi-slicer-label" id="tdBandLabel">ATM Spread Width</label>
            <select id="tdBand" class="pbi-select"></select>
          </div>
          <div class="pbi-slicer-field td-period" hidden>
            <label for="tdFrom" class="pbi-slicer-label">From</label>
            <input type="date" id="tdFrom" class="pbi-input">
          </div>
          <div class="pbi-slicer-field td-period" hidden>
            <label for="tdTo" class="pbi-slicer-label">To</label>
            <input type="date" id="tdTo" class="pbi-input">
          </div>
        </div>

        <div class="pbi-slicer-right">
          <div class="pbi-chip" id="tdContextChip" title="Active RFQ details">
            <span class="pbi-chip-dot"></span>
            <span id="tdContext" class="pbi-chip-text">RFQ Active</span>
          </div>
          <span id="tdStatus" class="pbi-status-subtle" role="status" aria-live="polite"></span>
          <button class="btn btn-xs pbi-action-btn" id="tdMethodBtn" type="button" title="Audit Governance &amp; Calculation Rules">
            🛡️ <span id="tdMethodBtnLabel">Audit &amp; Spec</span>
          </button>
          <button class="btn btn-xs pbi-action-btn" id="tdPrint" type="button" title="Print Executive Snapshot">
            📄 PDF Snapshot
          </button>
          <button class="btn btn-xs pbi-action-btn" id="tdExport" type="button" disabled title="Export Visible CSV">
            📥 CSV
          </button>
          <button class="btn btn-xs pbi-action-btn pbi-refresh-btn" id="tdRefresh" type="button" title="Refresh Dashboard">
            🔄
          </button>
        </div>
      </div>

      <!-- Audit Governance Modal (Clean & Out of Way) -->
      <div id="tdMethodModal" class="pbi-modal-backdrop" style="display:none;" role="dialog" aria-modal="true" aria-labelledby="tdAuditModalTitle">
        <div class="pbi-modal-card">
          <div class="pbi-modal-header">
            <div class="pbi-modal-title" id="tdAuditModalTitle">
              <span>🛡️</span>
              <span>Audit Governance &amp; Calculation Specification</span>
            </div>
            <button type="button" class="pbi-modal-close" id="tdMethodModalClose">✕</button>
          </div>
          <div class="pbi-modal-body" id="tdMethodBody"></div>
        </div>
      </div>
      <details id="tdMethodDetails" hidden style="display:none;"><summary>Method &amp; data quality</summary></details>

      <!-- Main Visual Results Canvas -->
      <div id="tdResults" class="pbi-canvas"></div>
    </section>`;

    const urlParams = readUrlParams();
    if (urlParams.view && ['daily','history'].includes(urlParams.view)) {
      el('tdScope').value = urlParams.view;
    }
    ['tdScope','tdTenor','tdBand','tdFrom','tdTo'].forEach(id=>el(id).addEventListener('change',()=>window.TreasuryDashboard.render()));
    el('tdRefresh').addEventListener('click',()=>window.TreasuryDashboard.render());
    el('tdExport').addEventListener('click', exportVisibleCsv);
    el('tdPrint').addEventListener('click', () => window.print());

    // Audit Modal Controls
    el('tdMethodBtn').addEventListener('click', () => {
      const modal = el('tdMethodModal');
      if (modal) modal.style.display = 'flex';
    });
    el('tdMethodModalClose').addEventListener('click', () => {
      const modal = el('tdMethodModal');
      if (modal) modal.style.display = 'none';
    });
    el('tdMethodModal').addEventListener('click', (e) => {
      if (e.target === el('tdMethodModal')) el('tdMethodModal').style.display = 'none';
    });
  }

  function selectOptions(id, values, preferVal) {
    const node=el(id), previous = preferVal && values.includes(preferVal) ? preferVal : node.value;
    const label = v => id==='tdBand'
      ? (v==='both' ? 'Both widths · side-by-side' : `USD${Math.abs(Number(v))}/bbl wide`)
      : id==='tdTenor' && v==='monthly' ? 'Monthly package'
      : id==='tdTenor' && v==='quarterly' ? 'Quarterly package'
      : id==='tdTenor' && v==='all' ? 'All requested · separate sections' : v;
    node.innerHTML=values.map(v=>`<option value="${esc(v)}">${esc(label(v))}</option>`).join('');
    if(values.includes(previous)) node.value=previous;
  }

  function configureScopeControls(session, view, preferTenor, preferBand) {
    const bands=session.bands || ['-5','-10'];
    if(view==='history') {
      el('tdTenorLabel').textContent='Historical Scope';
      el('tdBandLabel').textContent='Spread Width';
      selectOptions('tdTenor',['monthly','quarterly',...(session.tenors || [])], preferTenor);
      selectOptions('tdBand',bands, preferBand);
    } else {
      el('tdTenorLabel').textContent='Tenor Scope';
      el('tdBandLabel').textContent='Spread Width';
      selectOptions('tdTenor',session.tenors || [], preferTenor);
      selectOptions('tdBand',bands, preferBand);
    }
  }

  function card(title, value, sub, accent = 'blue') {
    return `<article class="pbi-card pbi-kpi-card pbi-kpi--${accent}">
      <div class="pbi-kpi-header">
        <span class="pbi-kpi-label">${esc(title)}</span>
      </div>
      <div class="pbi-kpi-value">${esc(value)}</div>
      <div class="pbi-kpi-sub">${esc(sub)}</div>
    </article>`;
  }

  function panel(title, id, subtitle = '', actionBadge = '') {
    return `<article class="pbi-card pbi-visual-card">
      <div class="pbi-visual-header">
        <div>
          <h3 class="pbi-visual-title">${esc(title)}</h3>
          ${subtitle ? `<span class="pbi-visual-sub">${esc(subtitle)}</span>` : ''}
        </div>
        ${actionBadge ? `<div class="pbi-visual-actions">${actionBadge}</div>` : ''}
      </div>
      <div class="pbi-chart-container">
        <canvas id="${id}" role="img" aria-label="${esc(title)}"></canvas>
      </div>
    </article>`;
  }

  function methodText(data) {
    const method = data?.method && typeof data.method === 'object' ? data.method : {};
    return [method.mode, method.weighting, method.eligibility, method.scope].filter(Boolean).join(' · ') || data?.method_note || 'Not available';
  }

  function renderMethodDetails(data) {
    const body=el('tdMethodBody');
    if(!body) return;
    const method=data?.method && typeof data.method === 'object' ? data.method : {};
    const quality=data?.quality || {};
    const hasAuditRecords = (quality.explicit_declines > 0 || quality.uninvited_counterparties > 0);

    body.innerHTML=`
      <div class="pbi-audit-banner ${hasAuditRecords ? 'is-verified' : ''}">
        <strong>${hasAuditRecords ? '✅ Audit Governance Verified' : 'ℹ️ Standard RFQ Governance State'}</strong>
        <p>Official Panel Engagement Rate: <strong>${quality.official_response_rate != null ? Math.round(quality.official_response_rate * 100) + '%' : '100%'}</strong> (${quality.panel_participating ?? quality.direct_quotes} participating / ${quality.panel_invited ?? quality.rows} invited).</p>
      </div>
      <div class="pbi-audit-grid">
        <div class="pbi-audit-item"><span>Calculation Version</span><strong>${esc(data?.calculation_version || method.calculation_version || '2026.09.07.1')}</strong></div>
        <div class="pbi-audit-item"><span>Eligibility Rule</span><strong>${esc(method.eligibility || 'Direct BBG-matched')}</strong></div>
        <div class="pbi-audit-item"><span>Weighting Basis</span><strong>${esc(method.weighting || 'Equal per RFQ')}</strong></div>
        <div class="pbi-audit-item"><span>Explicit Declines (Pass)</span><strong>${quality.explicit_declines ?? 0} CPs</strong></div>
        <div class="pbi-audit-item"><span>Uninvited / Excluded</span><strong>${quality.uninvited_counterparties ?? 0} CPs</strong></div>
        <div class="pbi-audit-item"><span>Direct Approved Quotes</span><strong>${quality.matched_direct_quotes ?? quality.direct_quotes ?? 0} CPs</strong></div>
      </div>
      <p class="pbi-audit-note">${esc(data?.method_note || methodText(data))}</p>
    `;
  }

  function csvCell(value) { const text=String(value ?? '').replace(/\r?\n/g,' '); return `"${text.replace(/"/g,'""')}"`; }
  function exportVisibleCsv() {
    const table=document.querySelector('#tdResults table');
    if(!table || !lastData) return;
    const method=lastData.method && typeof lastData.method === 'object' ? lastData.method : {};
    const meta=[
      ['Dashboard','Treasury analytics'],
      ['Exported at',new Date().toISOString()],
      ['Mode',lastView],
      ['Scope',lastData.scope ? JSON.stringify(lastData.scope) : ''],
      ['Method',lastData.method_note || methodText(lastData)],
      ['Calculation version',lastData.calculation_version || method.calculation_version || ''],
      []
    ];
    const lines=meta.map(row=>row.map(csvCell).join(','));
    table.querySelectorAll('tr').forEach(row=>lines.push(Array.from(row.cells).map(cell=>csvCell(cell.innerText)).join(',')));
    const blob=new Blob([lines.join('\r\n')+'\r\n'],{type:'text/csv;charset=utf-8'});
    const url=URL.createObjectURL(blob), anchor=document.createElement('a');
    anchor.href=url; anchor.download=`treasury-analytics-${lastView}-${new Date().toISOString().slice(0,10)}.csv`;
    document.body.appendChild(anchor); anchor.click(); anchor.remove(); setTimeout(()=>URL.revokeObjectURL(url),1000);
  }

  function chart(id,type,labels,datasets,options={}) {
    const canvas = el(id);
    if (!canvas) return;
    if(!window.Chart) { canvas.parentElement.textContent='Chart unavailable. Exact values are listed below.'; return; }
    const light=document.documentElement.getAttribute('data-theme')==='light';
    const color=light?'#475569':'#94a3b8';
    const gridColor=light?'#e2e8f0':'#1e293b';
    const defaultOptions = {
      responsive: true,
      maintainAspectRatio: false,
      animation: false,
      onHover: (event, elements, chartInstance) => {
        if (!elements || !elements.length) {
          clearHighlight(chartInstance);
          return;
        }
        const elem = elements[0];
        let cp = null;
        if (type === 'bar') {
          const rawLabel = labels[elem.index];
          cp = String(rawLabel).replace(/\s*\(n=\d+\).*/, '').trim();
        } else if (type === 'scatter') {
          cp = datasets[elem.datasetIndex]?.data?.[elem.index]?.cp;
        } else if (type === 'line') {
          cp = datasets[elem.datasetIndex]?.label;
        }
        if (cp && cp !== 'Bloomberg reference') {
          highlightCp(cp, chartInstance);
        }
      },
      plugins: {
        legend: { display: datasets.length > 1, labels: { color, boxWidth: 12, font: { size: 11 } } },
        tooltip: {
          backgroundColor: light ? '#0f172a' : '#1e293b',
          titleFont: { size: 12, weight: 'bold' },
          bodyFont: { size: 11 },
          padding: 8,
          cornerRadius: 4
        }
      },
      scales: {
        x: { ticks: { color, font: { size: 11 } }, grid: { color: gridColor } },
        y: { ticks: { color, font: { size: 11 } }, grid: { display: false } }
      }
    };
    const mergedOptions = { ...defaultOptions, ...options };
    if (options.scales) {
      mergedOptions.scales = {
        x: { ...defaultOptions.scales.x, ...options.scales.x },
        y: { ...defaultOptions.scales.y, ...options.scales.y }
      };
    }
    if (options.plugins) {
      mergedOptions.plugins = {
        ...defaultOptions.plugins,
        ...options.plugins
      };
    }
    const chartInstance = new Chart(canvas, { type, data: { labels, datasets }, options: mergedOptions });
    charts.push(chartInstance);
    return chartInstance;
  }

  function barOptions() {
    const light=document.documentElement.getAttribute('data-theme')==='light';
    const color=light?'#475569':'#94a3b8';
    const gridColor=light?'#e2e8f0':'#1e293b';
    return {
      indexAxis:'y',
      plugins:{legend:{display:false}},
      scales:{
        x:{ticks:{color, font: { size: 11 }}, grid: { color: gridColor }, title:{display:true,text:'Δ vs BBG (USD/bbl)',color, font: { size: 11, weight: '600' }}},
        y:{ticks:{color, font: { size: 11, weight: '600' }}, grid:{display:false}}
      }
    };
  }

  function daily(data) {
    const matched=data.rows.filter(r=>r.comparable), direct=data.rows.filter(r=>r.source==='Quoted'), best=matched[0];
    const spread=matched.length>1?Math.max(...matched.map(r=>Number(r.premium)))-Math.min(...matched.map(r=>Number(r.premium))):null;
    const q=data.quality || {};
    const responseRateText = q.official_response_rate != null ? `${Math.round(q.official_response_rate*100)}% (${q.panel_participating}/${q.panel_invited})` : `${direct.length} / ${data.rows.length}`;

    el('tdResults').innerHTML=`
      ${printHeaderHtml(window.TreasuryDashboard.session, data, `RFQ Comparison · ${esc(el('tdTenor').value)} · ${esc(el('tdBand').selectedOptions[0]?.textContent)}`)}
      
      <!-- Power BI Uniform KPI Scorecards Row -->
      <div class="pbi-kpi-row">
        ${card('Lowest Matched Premium', best?`${num(best.premium)} USD/bbl`:'Unavailable', best?`${best.cp} (Best execution)`:'Matching strikes required', 'emerald')}
        ${card('Difference vs BBG', best?`${signed(best.delta)} USD/bbl`:'Unavailable', 'CP premium − benchmark; indicative', 'cyan')}
        ${card('Panel Response Rate', responseRateText, q.explicit_declines ? `${q.explicit_declines} explicit pass recorded` : 'Direct quotes / invited panel', 'indigo')}
        ${card('Matched Quote Dispersion', spread==null?'Unavailable':`${num(spread)} USD/bbl`, `${matched.length} quotes with BBG strikes`, 'amber')}
      </div>

      <!-- Power BI 2-Column Cockpit Layout: Left Stacked Visuals, Right Execution Matrix Table -->
      <div class="pbi-cockpit-layout">
        <div class="pbi-cockpit-charts">
          ${panel('Best Execution Leaderboard (Δ vs BBG)', 'tdPrices', 'USD/bbl vs Bloomberg benchmark · Lower is cheaper (green = savings)')}
          ${panel('Response Duration vs Price Delta', 'tdLatency', 'Minutes from RFQ blast vs Δ vs BBG · Fast & aggressive execution')}
        </div>

        <!-- Power BI Quote Matrix Table Visual (Right-Hand Execution Matrix) -->
        <article class="pbi-card pbi-matrix-card pbi-cockpit-table">
          <div class="pbi-visual-header">
            <div>
              <h3 class="pbi-visual-title">Counterparty Quote Details &amp; Execution Matrix</h3>
              <span class="pbi-visual-sub">Tenor: <strong>${esc(el('tdTenor').value)}</strong> · Spread: <strong>${esc(el('tdBand').selectedOptions[0]?.textContent)}</strong> · BBG Net: <strong>${num(data.benchmark.premium)} USD/bbl</strong> (Strikes: ${num(data.benchmark.atm_strike)} / ${num(data.benchmark.lower_strike)} · Valuation: ${esc(data.benchmark.timestamp || 'Active')})</span>
            </div>
            <div class="pbi-visual-actions">
              <span class="pbi-badge">Strict Strike Matching</span>
            </div>
          </div>
          <div class="pbi-table-wrap">
            <table class="pbi-table">
              <thead>
                <tr>
                  <th>Counterparty</th>
                  <th>Upper / Lower Strike</th>
                  <th>Swap Ref</th>
                  <th>Net Premium</th>
                  <th>Δ vs BBG</th>
                  <th>Response</th>
                  <th>Arrival</th>
                  <th>Participation &amp; Status</th>
                </tr>
              </thead>
              <tbody>
                ${data.rows.map(r=>{
                  const isNonQuoted = ['Unavailable', 'Declined', 'Uninvited'].includes(r.source);
                  const deltaClass = r.delta != null ? (r.delta < 0 ? 'pbi-delta--better' : r.delta > 0 ? 'pbi-delta--worse' : 'pbi-delta--even') : '';
                  const dispSelect = isNonQuoted ? `
                    <select class="td-disposition-select pbi-disp-select" data-cp="${esc(r.cp)}" title="Set participation disposition">
                      <option value="" ${!r.disposition ? 'selected' : ''}>No response</option>
                      <option value="declined" ${r.disposition==='declined' ? 'selected' : ''}>Pass / Declined</option>
                      <option value="uninvited" ${r.disposition==='uninvited' ? 'selected' : ''}>Not invited</option>
                    </select>
                  ` : '';
                  return `<tr data-cp="${esc(r.cp)}">
                    <th scope="row" class="pbi-cp-cell"><span class="pbi-cp-name">${esc(r.cp)}</span></th>
                    <td>${num(r.upper)} / ${num(r.lower)}</td>
                    <td>${num(r.swap)}</td>
                    <td class="pbi-val-cell"><strong>${num(r.premium)}</strong></td>
                    <td><span class="pbi-pill ${deltaClass}">${signed(r.delta)}</span></td>
                    <td>${minutes(r.seconds)}</td>
                    <td>${esc(r.arrival)}</td>
                    <td><span class="pbi-status-tag pbi-status--${(r.source||'').toLowerCase()}">${esc(r.status)}</span>${dispSelect}</td>
                  </tr>`;
                }).join('')}
              </tbody>
            </table>
          </div>
        </article>
      </div>

      ${signoffHtml()}
    `;

    chart('tdPrices','bar',matched.map(r=>r.cp),[{label:'Δ vs BBG (USD/bbl)',data:matched.map(r=>r.delta),backgroundColor:matched.map(r=>r.delta<0?'#10b981':'#64748b'),borderRadius:3}],barOptions());
    const points=matched.filter(r=>r.seconds!=null).map(r=>({x:r.seconds/60,y:r.delta,cp:r.cp}));
    chart('tdLatency','scatter',[],[{label:'Response minutes / Δ USD/bbl',data:points,backgroundColor:'#0284c7',pointRadius:5,pointHoverRadius:7}],{plugins:{legend:{display:false},tooltip:{callbacks:{label:c=>`${c.raw.cp}: ${num(c.raw.x,1)} min · ${signed(c.raw.y)} USD/bbl`}}},scales:{x:{title:{display:true,text:'Response duration (minutes)', font:{size:11, weight:'600'}},beginAtZero:true},y:{title:{display:true,text:'Δ vs BBG (USD/bbl)', font:{size:11, weight:'600'}}}}});
    if(!matched.length) el('tdPrices').parentElement.insertAdjacentHTML('beforeend','<p class="td-empty">No quotes with matching benchmark strikes.</p>');
    if(!points.length) el('tdLatency').parentElement.insertAdjacentHTML('beforeend','<p class="td-empty">No comparable quotes with valid response times.</p>');
    bindTableEvents();
  }

  function historical(data) {
    const matched=data.rows.filter(r=>r.delta!=null), observations=data.observations.filter(r=>r.comparable);
    const urlParams = readUrlParams();
    let activeCps = new Set(urlParams.cps && urlParams.cps.length ? urlParams.cps : matched.map(r=>r.cp));

    const cpColorMap = {};
    matched.forEach((r, i) => {
      cpColorMap[r.cp] = CP_PALETTE[i % CP_PALETTE.length];
    });

    el('tdResults').innerHTML=`
      ${printHeaderHtml(window.TreasuryDashboard.session, data, `Historical Performance · ${esc(el('tdTenor').value)} · ${esc(el('tdBand').selectedOptions[0]?.textContent)}`)}
      
      <div class="pbi-kpi-row">
        ${card('RFQs in Scope', data.rfqs, 'Selected tenor and width', 'cyan')}
        ${card('Matched Observations', observations.length, 'BBG-matched strikes', 'blue')}
        ${card('Compared Counterparties', matched.length, 'At least 1 observation', 'indigo')}
        ${card('Equal RFQ Weighting', '1.0 / RFQ', 'Tenors kept unblended', 'amber')}
      </div>

      <!-- Power BI Historical Visuals: Bar Chart on Left, Multi-Trend Chart with Right Indicator Filter Rail on Right -->
      <div class="pbi-grid-historical-visuals">
        <article class="pbi-card pbi-visual-card">
          <div class="pbi-visual-header">
            <div>
              <h3 class="pbi-visual-title">Mean Difference vs BBG (USD/bbl)</h3>
              <span class="pbi-visual-sub">Each RFQ has equal weight · Sample count indicated</span>
            </div>
          </div>
          <div class="pbi-chart-container" style="height: 250px;">
            <canvas id="tdPrices" role="img" aria-label="Mean Difference vs BBG"></canvas>
          </div>
        </article>

        <article class="pbi-card pbi-visual-card pbi-trend-card">
          <div class="pbi-visual-header">
            <div>
              <h3 class="pbi-visual-title">Pricing Difference Trend by RFQ</h3>
              <span class="pbi-visual-sub">Dashed line is BBG · Toggle line indicators on right</span>
            </div>
            <div class="pbi-visual-actions">
              <span class="pbi-badge" id="tdTrendActiveBadge">${activeCps.size} / ${matched.length} Active</span>
            </div>
          </div>
          <div class="pbi-trend-container">
            <div class="pbi-chart-container pbi-chart-container--trend">
              <canvas id="tdTrend" role="img" aria-label="Pricing Difference Trend by RFQ"></canvas>
            </div>
            <div class="pbi-trend-filter-rail">
              <div class="pbi-rail-header">
                <span class="pbi-rail-title">Counterparties</span>
                <button type="button" id="tdTrendToggleAll" class="pbi-rail-toggle-btn" title="Toggle all counterparties">Toggle All</button>
              </div>
              <div class="pbi-rail-list" id="tdTrendRailList"></div>
            </div>
          </div>
        </article>
      </div>

      <!-- Side-by-Side Historical Tables (Image 4) -->
      <div class="pbi-history-tables-grid">
        <article class="pbi-card pbi-matrix-card">
          <div class="pbi-visual-header">
            <div>
              <h3 class="pbi-visual-title">Historical Counterparty Performance Breakdown</h3>
              <span class="pbi-visual-sub">P90 calculated via nearest-rank method across in-scope RFQ sessions</span>
            </div>
          </div>
          <div class="pbi-table-wrap">
            <table class="pbi-table">
              <thead>
                <tr><th>Counterparty</th><th>Mean Δ vs BBG</th><th>Matched RFQs</th><th>Direct Responses</th><th>Median</th><th>P90</th></tr>
              </thead>
              <tbody>
                ${data.rows.map(r=>`<tr data-cp="${esc(r.cp)}">
                  <th scope="row" class="pbi-cp-cell"><span class="pbi-cp-name">${esc(r.cp)}</span></th>
                  <td><span class="pbi-pill ${r.delta < 0 ? 'pbi-delta--better' : 'pbi-delta--worse'}">${signed(r.delta)}</span></td>
                  <td>${r.samples} / ${data.rfqs}</td>
                  <td>${r.responses}</td>
                  <td>${minutes(r.median_seconds)}</td>
                  <td>${minutes(r.p90_seconds)}</td>
                </tr>`).join('')}
              </tbody>
            </table>
          </div>
        </article>

        <article class="pbi-card pbi-matrix-card">
          <div class="pbi-visual-header">
            <div>
              <h3 class="pbi-visual-title">Trend Observation Points</h3>
              <span class="pbi-visual-sub">Observation data points for active counterparties</span>
            </div>
          </div>
          <div id="tdObservations" class="pbi-table-wrap"></div>
        </article>
      </div>

      ${signoffHtml()}
    `;

    chart('tdPrices','bar',matched.map(r=>`${r.cp} (n=${r.samples})`),[{label:'Mean Δ (USD/bbl)',data:matched.map(r=>r.delta),backgroundColor:matched.map(r=>r.delta<0?'#10b981':'#64748b'),borderRadius:3}],barOptions());

    function renderRail() {
      const railList = el('tdTrendRailList');
      if (!railList) return;
      railList.innerHTML = matched.map(r => {
        const isActive = activeCps.has(r.cp);
        const col = cpColorMap[r.cp] || '#64748b';
        return `<button type="button" class="pbi-rail-item ${isActive ? 'is-active' : 'is-muted'}" data-cp="${esc(r.cp)}" title="Click to show/hide ${esc(r.cp)}">
          <span class="pbi-rail-dot" style="background-color: ${col};"></span>
          <span class="pbi-rail-name">${esc(r.cp)}</span>
          <span class="pbi-rail-n">n=${r.samples}</span>
          <span class="pbi-rail-check">${isActive ? '●' : '○'}</span>
        </button>`;
      }).join('');

      railList.querySelectorAll('.pbi-rail-item').forEach(btn => {
        const cp = btn.dataset.cp;
        btn.addEventListener('click', () => {
          if (activeCps.has(cp)) {
            activeCps.delete(cp);
          } else {
            activeCps.add(cp);
          }
          updateTrend();
        });
        btn.addEventListener('mouseenter', () => highlightCp(cp));
        btn.addEventListener('mouseleave', () => clearHighlight());
      });

      const badge = el('tdTrendActiveBadge');
      if (badge) badge.textContent = `${activeCps.size} / ${matched.length} Active`;
    }

    function updateTrend() {
      renderRail();
      const existingTrendChart = charts.find(c => c.canvas?.id === 'tdTrend');
      if (existingTrendChart) {
        charts = charts.filter(c => c !== existingTrendChart);
        existingTrendChart.destroy();
      }

      const activeList = Array.from(activeCps);
      const selected = observations.filter(r => activeList.includes(r.cp)).sort((a,b)=>String(a.date).localeCompare(String(b.date)) || String(a.session_id).localeCompare(String(b.session_id)));
      const labels = [...new Set(observations.map(r => r.session_id))];
      
      const datasets = activeList.map(cp => {
        const col = cpColorMap[cp] || '#64748b';
        return {
          label: cp,
          data: labels.map(sid => {
            const row = observations.find(r => r.cp === cp && r.session_id === sid);
            return row ? Number(row.raw_delta ?? row.delta) : null;
          }),
          borderColor: col,
          backgroundColor: col,
          pointRadius: 4,
          tension: 0.1,
          spanGaps: false
        };
      });
      datasets.push({
        label: 'Bloomberg reference',
        data: labels.map(() => 0),
        borderColor: '#64748b',
        borderDash: [5, 4],
        pointRadius: 0,
        borderWidth: 1.5
      });

      chart('tdTrend', 'line', labels, datasets, {
        plugins: {
          legend: { display: false }
        }
      });

      const obsContainer = el('tdObservations');
      if (obsContainer) {
        obsContainer.innerHTML = `<table class="pbi-table pbi-table--dense">
          <thead><tr><th>RFQ</th><th>Date</th><th>Counterparty</th><th>Δ vs BBG (USD/bbl)</th></tr></thead>
          <tbody>
            ${selected.map(r => `<tr data-cp="${esc(r.cp)}">
              <td>${esc(r.session_id)}</td>
              <td>${esc(r.date)}</td>
              <th scope="row" class="pbi-cp-cell"><span class="pbi-cp-name">${esc(r.cp)}</span></th>
              <td><span class="pbi-pill ${Number(r.raw_delta ?? r.delta) < 0 ? 'pbi-delta--better' : 'pbi-delta--worse'}">${signed(r.raw_delta ?? r.delta)}</span></td>
            </tr>`).join('')}
          </tbody>
        </table>${selected.length ? '' : '<p class="td-empty" style="position:static;padding:12px;">No observations for selected counterparties.</p>'}`;
      }

      bindTableEvents();
      syncUrlParams('history', window.TreasuryDashboard.session, activeCps, matched.length);
    }

    el('tdTrendToggleAll').addEventListener('click', () => {
      if (activeCps.size === matched.length) {
        activeCps.clear();
      } else {
        activeCps = new Set(matched.map(r => r.cp));
      }
      updateTrend();
    });

    updateTrend();
    bindTableEvents();
  }

  function historicalCombined(data) {
    const matched=data.rows.filter(r=>r.delta!=null), observations=data.observations || [], quality=data.quality || {}, best=matched[0];
    const urlParams = readUrlParams();
    let activeCps = new Set(urlParams.cps && urlParams.cps.length ? urlParams.cps : matched.map(r=>r.cp));

    const cpColorMap = {};
    matched.forEach((r, i) => {
      cpColorMap[r.cp] = CP_PALETTE[i % CP_PALETTE.length];
    });

    el('tdResults').innerHTML=`
      ${printHeaderHtml(window.TreasuryDashboard.session, data, `Combined Historical Performance · ${esc(el('tdTenor').value)} · ${esc(el('tdBand').selectedOptions[0]?.textContent)}`)}
      
      <div class="pbi-kpi-row">
        ${card('RFQs in Scope', data.rfqs, 'Selected date range', 'cyan')}
        ${card('Matched RFQs', quality.rfqs_with_matched_data ?? 0, 'Comparable structures', 'blue')}
        ${card('Best Cumulative Δ', best?signed(best.delta)+' USD/bbl':'Unavailable', best?`${best.cp} (Best)`:'Comparable data required', 'emerald')}
        ${card('Matched Observations', quality.matched_observations ?? 0, `${quality.requested_observations ?? 0} requested obs`, 'indigo')}
      </div>

      <!-- Power BI Historical Visuals: Bar Chart on Left, Multi-Trend Chart with Right Indicator Filter Rail on Right -->
      <div class="pbi-grid-historical-visuals">
        <article class="pbi-card pbi-visual-card">
          <div class="pbi-visual-header">
            <div>
              <h3 class="pbi-visual-title">Cumulative Average Δ vs BBG (USD/bbl)</h3>
              <span class="pbi-visual-sub">Equal RFQ weight after within-RFQ structure average</span>
            </div>
          </div>
          <div class="pbi-chart-container" style="height: 250px;">
            <canvas id="tdPrices" role="img" aria-label="Cumulative Average Δ vs BBG"></canvas>
          </div>
        </article>

        <article class="pbi-card pbi-visual-card pbi-trend-card">
          <div class="pbi-visual-header">
            <div>
              <h3 class="pbi-visual-title">Cumulative Δ Trend by RFQ</h3>
              <span class="pbi-visual-sub">Dashed line is BBG · Toggle line indicators on right</span>
            </div>
            <div class="pbi-visual-actions">
              <span class="pbi-badge" id="tdTrendActiveBadge">${activeCps.size} / ${matched.length} Active</span>
            </div>
          </div>
          <div class="pbi-trend-container">
            <div class="pbi-chart-container pbi-chart-container--trend">
              <canvas id="tdTrend" role="img" aria-label="Cumulative Δ Trend by RFQ"></canvas>
            </div>
            <div class="pbi-trend-filter-rail">
              <div class="pbi-rail-header">
                <span class="pbi-rail-title">Counterparties</span>
                <button type="button" id="tdTrendToggleAll" class="pbi-rail-toggle-btn" title="Toggle all counterparties">Toggle All</button>
              </div>
              <div class="pbi-rail-list" id="tdTrendRailList"></div>
            </div>
          </div>
        </article>
      </div>

      <!-- Side-by-Side Historical Tables (Image 4) -->
      <div class="pbi-history-tables-grid">
        <article class="pbi-card pbi-matrix-card">
          <div class="pbi-visual-header">
            <div>
              <h3 class="pbi-visual-title">Combined Counterparty Performance</h3>
              <span class="pbi-visual-sub">Structure coverage and response denominators visible</span>
            </div>
          </div>
          <div class="pbi-table-wrap">
            <table class="pbi-table">
              <thead>
                <tr><th>Counterparty</th><th>Cumulative Avg Δ</th><th>Matched RFQs</th><th>Structure Coverage</th><th>Responses</th><th>Median</th><th>P90</th></tr>
              </thead>
              <tbody>
                ${data.rows.map(r=>`<tr data-cp="${esc(r.cp)}">
                  <th scope="row" class="pbi-cp-cell"><span class="pbi-cp-name">${esc(r.cp)}</span></th>
                  <td><span class="pbi-pill ${r.delta < 0 ? 'pbi-delta--better' : 'pbi-delta--worse'}">${signed(r.delta)}</span></td>
                  <td>${r.samples} / ${data.rfqs}</td>
                  <td>${r.matched_observations} / ${r.requested_observations}${r.coverage == null ? '' : ` (${Math.round(r.coverage*100)}%)`}</td>
                  <td>${r.rfqs_with_response}</td>
                  <td>${minutes(r.median_seconds)}</td>
                  <td>${minutes(r.p90_seconds)}</td>
                </tr>`).join('')}
              </tbody>
            </table>
          </div>
        </article>

        <article class="pbi-card pbi-matrix-card">
          <div class="pbi-visual-header">
            <div>
              <h3 class="pbi-visual-title">RFQ-Level Observations</h3>
              <span class="pbi-visual-sub">Observations for active trend counterparties</span>
            </div>
          </div>
          <div id="tdObservations" class="pbi-table-wrap"></div>
        </article>
      </div>

      ${signoffHtml()}
    `;

    chart('tdPrices','bar',matched.map(r=>`${r.cp} (n=${r.samples})`),[{label:'Cumulative average Δ (USD/bbl)',data:matched.map(r=>r.delta),backgroundColor:matched.map(r=>r.delta<0?'#10b981':'#64748b'),borderRadius:3}],barOptions());

    function renderRail() {
      const railList = el('tdTrendRailList');
      if (!railList) return;
      railList.innerHTML = matched.map(r => {
        const isActive = activeCps.has(r.cp);
        const col = cpColorMap[r.cp] || '#64748b';
        return `<button type="button" class="pbi-rail-item ${isActive ? 'is-active' : 'is-muted'}" data-cp="${esc(r.cp)}" title="Click to show/hide ${esc(r.cp)}">
          <span class="pbi-rail-dot" style="background-color: ${col};"></span>
          <span class="pbi-rail-name">${esc(r.cp)}</span>
          <span class="pbi-rail-n">n=${r.samples}</span>
          <span class="pbi-rail-check">${isActive ? '●' : '○'}</span>
        </button>`;
      }).join('');

      railList.querySelectorAll('.pbi-rail-item').forEach(btn => {
        const cp = btn.dataset.cp;
        btn.addEventListener('click', () => {
          if (activeCps.has(cp)) {
            activeCps.delete(cp);
          } else {
            activeCps.add(cp);
          }
          updateTrend();
        });
        btn.addEventListener('mouseenter', () => highlightCp(cp));
        btn.addEventListener('mouseleave', () => clearHighlight());
      });

      const badge = el('tdTrendActiveBadge');
      if (badge) badge.textContent = `${activeCps.size} / ${matched.length} Active`;
    }

    function updateTrend() {
      renderRail();
      const existingTrendChart = charts.find(c => c.canvas?.id === 'tdTrend');
      if (existingTrendChart) {
        charts = charts.filter(c => c !== existingTrendChart);
        existingTrendChart.destroy();
      }

      const activeList = Array.from(activeCps);
      const selected = observations.filter(r => activeList.includes(r.cp)).sort((a,b)=>String(a.date).localeCompare(String(b.date)) || String(a.session_id).localeCompare(String(b.session_id)));
      const labels = [...new Set(observations.map(r => r.session_id))];
      
      const datasets = activeList.map(cp => {
        const col = cpColorMap[cp] || '#64748b';
        return {
          label: cp,
          data: labels.map(sid => {
            const row = observations.find(r => r.cp === cp && r.session_id === sid);
            return row ? Number(row.raw_delta ?? row.delta) : null;
          }),
          borderColor: col,
          backgroundColor: col,
          pointRadius: 4,
          tension: 0.1,
          spanGaps: false
        };
      });
      datasets.push({
        label: 'Bloomberg reference',
        data: labels.map(() => 0),
        borderColor: '#64748b',
        borderDash: [5, 4],
        pointRadius: 0,
        borderWidth: 1.5
      });

      chart('tdTrend', 'line', labels, datasets, {
        plugins: {
          legend: { display: false }
        }
      });

      const obsContainer = el('tdObservations');
      if (obsContainer) {
        obsContainer.innerHTML = `<table class="pbi-table pbi-table--dense">
          <thead><tr><th>RFQ</th><th>Date</th><th>Counterparty</th><th>RFQ Avg Δ vs BBG</th><th>Coverage</th></tr></thead>
          <tbody>
            ${selected.map(r => `<tr data-cp="${esc(r.cp)}">
              <td>${esc(r.session_id)}</td>
              <td>${esc(r.date)}</td>
              <th scope="row" class="pbi-cp-cell"><span class="pbi-cp-name">${esc(r.cp)}</span></th>
              <td><span class="pbi-pill ${Number(r.raw_delta ?? r.delta) < 0 ? 'pbi-delta--better' : 'pbi-delta--worse'}">${signed(r.raw_delta ?? r.delta)}</span></td>
              <td>${r.matched_count} / ${r.requested_count}</td>
            </tr>`).join('')}
          </tbody>
        </table>${selected.length ? '' : '<p class="td-empty" style="position:static;padding:12px;">No observations for selected counterparties.</p>'}`;
      }

      bindTableEvents();
      syncUrlParams('history', window.TreasuryDashboard.session, activeCps, matched.length);
    }

    el('tdTrendToggleAll').addEventListener('click', () => {
      if (activeCps.size === matched.length) {
        activeCps.clear();
      } else {
        activeCps = new Set(matched.map(r => r.cp));
      }
      updateTrend();
    });

    updateTrend();
    bindTableEvents();
  }

  window.TreasuryDashboard={
    async render(session) {
      mount();
      if(session) this.session=session;
      session=this.session || {};
      const urlParams = readUrlParams();

      if(session.session_id!==this.sessionId) {
        this.sessionId=session.session_id;
        const initialView = (!initialParamsApplied && urlParams.view && ['daily','history'].includes(urlParams.view)) ? urlParams.view : el('tdScope').value;
        if (!initialParamsApplied && urlParams.view && ['daily','history'].includes(urlParams.view)) el('tdScope').value = urlParams.view;
        configureScopeControls(session, initialView, !initialParamsApplied ? urlParams.tenor : null, !initialParamsApplied ? urlParams.band : null);
        el('tdFrom').value = (!initialParamsApplied && urlParams.from) ? urlParams.from : ((session.date || new Date().toISOString().slice(0,10)).slice(0,7)+'-01');
        el('tdTo').value = (!initialParamsApplied && urlParams.to) ? urlParams.to : (session.date || new Date().toISOString().slice(0,10));
        initialParamsApplied = true;
      }

      const view=el('tdScope').value;
      configureScopeControls(session, view);
      const history=view==='history';
      document.querySelectorAll('.td-period').forEach(n=>n.hidden=!history);
      const token=++sequence; lastView=history?'history':'daily'; lastData=null; destroy(); el('tdResults').replaceChildren(); el('tdExport').disabled=true;
      el('tdStatus').textContent='Loading…';
      
      const contextText = history
        ? `${el('tdFrom').value} to ${el('tdTo').value} · ${el('tdTenor').value}`
        : `RFQ ${session.session_id || 'Active'} · ${session.date || ''} (${session.rfq_t || 'Active'})`;
      
      el('tdContext').textContent = contextText;

      const params=new URLSearchParams({scope:history?'history':'daily',tenor:el('tdTenor').value,band:el('tdBand').value,from:el('tdFrom').value,to:el('tdTo').value});

      try {
        const res=await fetch('/api/dashboard?'+params); const data=await res.json();
        if(token!==sequence) return;
        if(!res.ok || data.error) throw Error(data.error || 'Analytics request failed');
        if(history) {
          ['monthly','quarterly'].includes(el('tdTenor').value) ? historicalCombined(data) : historical(data);
        } else {
          daily(data);
        }
        lastData=data; renderMethodDetails(data); el('tdExport').disabled=!document.querySelector('#tdResults table');
        el('tdStatus').textContent=`Updated ${new Date().toLocaleTimeString()} · USD/bbl`;
        syncUrlParams(view, session);
      } catch(error) {
        if(token===sequence) el('tdStatus').textContent=`Error: ${error.message}`;
      }
    },
    highlightCp,
    clearHighlight
  };
})();
