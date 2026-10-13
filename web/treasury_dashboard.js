/* Presentation only: financial aggregates are supplied by /api/dashboard. */
(function () {
  let charts = [], sequence = 0, mounted = false, lastData = null, lastView = 'daily', activeMetric = 'bbg', activeHighlightedCp = null, initialParamsApplied = false, activeHistorySubView = 'rankings', activePairwiseMode = 'winrate';
  const RECONCILIATION_WARNING = 'Matches recorded workbook population; includes unverified Order-basis records for reconciliation only. RFQ performance/approvals unchanged.';
  const RECONCILIATION_DEFAULT = '<option value="" title="RFQ performance · equal per RFQ">RFQ performance</option>';
  const esc = v => String(v ?? '—').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
  const roundHalfUp = (v, digits=2) => {
    if (v == null || !Number.isFinite(Number(v))) return null;
    const n = Number(v);
    const sign = n < 0 ? -1 : 1;
    const factor = Math.pow(10, digits);
    const rounded = Math.round((Math.abs(n) + 1e-12) * factor) / factor;
    return sign * rounded;
  };
  const num = (v, digits=2) => {
    if (v == null || !Number.isFinite(Number(v))) return '—';
    const r = roundHalfUp(v, digits);
    if (r === null) return '—';
    const fixed = r.toFixed(digits);
    // Trim trailing zeros but keep at least 2 decimal places
    const minDp = Math.min(digits, 2);
    const parts = fixed.split('.');
    if (!parts[1]) return fixed;
    let dec = parts[1].replace(/0+$/, '');
    while (dec.length < minDp) dec += '0';
    return parts[0] + '.' + dec;
  };
  const signed = (v, digits=2) => {
    if (v == null || !Number.isFinite(Number(v))) return '—';
    const r = roundHalfUp(v, digits);
    if (r === null) return '—';
    return `${r > 0 ? '+' : ''}${num(r, digits)}`;
  };
  const minutes = v => v == null ? '—' : `${num(v/60,1)} min`;
  // A missing comparison is not zero. Use the same eligibility in all views.
  function metricValue(row, metric, aggregate = false) {
    if (!row) return null;
    const value = metric === 'premium'
      ? (aggregate ? row.raw_mean_premium ?? row.mean_premium : row.raw_premium ?? row.premium)
      : metric === 'best' ? row.raw_delta_best ?? row.delta_best : row.raw_delta ?? row.delta;
    return value == null || String(value).trim() === '' || !Number.isFinite(Number(value)) ? null : Number(value);
  }
  function metricSamples(row, metric) {
    return metric === 'premium' ? row.premium_samples ?? 0
      : metric === 'best' ? row.best_samples ?? row.distribution_best?.n ?? 0 : row.samples ?? 0;
  }
  function deltaClass(value, metric) {
    return metric === 'best'
      ? (value <= 0.0001 ? 'pbi-delta--best-win' : value <= 0.02 ? 'pbi-delta--tight' : 'pbi-delta--worse')
      : value < 0 ? 'pbi-delta--better' : 'pbi-delta--worse';
  }
  const formatValuationTime = v => {
    if (!v || v === 'Active') return 'Active';
    const formatted = RFQDates.dateTime(v, '—');
    return formatted.replace(/:00 MYT$/, ' MYT');
  };
  const formatGapMinSec = (sec, withSign = false) => {
    if (sec == null || !Number.isFinite(Number(sec))) return '—';
    const n = Number(sec);
    const sign = n < 0 ? '-' : (withSign && n > 0 ? '+' : '');
    const abs = Math.abs(Math.round(n));
    const m = Math.floor(abs / 60);
    const s = abs % 60;
    if (m === 0) return `${sign}${s}s`;
    return `${sign}${m}m ${s.toString().padStart(2, '0')}s`;
  };
  const el = id => document.getElementById(id);
  const brandPrimary = () => getComputedStyle(document.documentElement).getPropertyValue('--brand-primary').trim();
  const formatDate = v => {
    if (!v) return '—';
    const s = String(v).trim();
    const mIso = s.match(/^(\d{4})-(\d{2})-(\d{2})/);
    if (mIso) return `${mIso[3]}-${mIso[2]}-${mIso[1]}`;
    const mRaw = s.match(/^(\d{4})(\d{2})(\d{2})/);
    if (mRaw) return `${mRaw[3]}-${mRaw[2]}-${mRaw[1]}`;
    return s;
  };
  let distributionObserver = null;
  function destroy() { distributionObserver?.disconnect(); distributionObserver = null; charts.forEach(c=>c.destroy()); charts=[]; }

  const CP_PALETTE = [
    brandPrimary(), '#2563eb', '#d97706', '#7c3aed', '#db2777',
    '#0891b2', '#ea580c', '#0f766e', '#4f46e5', '#9333ea',
    '#e11d48', '#ca8a04', '#0284c7', '#c026d3', '#9f1239'
  ];
  const CP_COLOR_ORDER = [
    'ANZ', 'BNP', 'CIMB/I', 'CITI', 'ENGIE', 'ICBC', 'JPM', 'MACQ',
    'MERC', 'MLIL', 'MSCG', 'NATIXIS', 'SCBB/S', 'SUMI', 'TOTSA'
  ];
  function cpColor(cp) {
    const name = String(cp || '').trim().toUpperCase();
    const knownIndex = CP_COLOR_ORDER.indexOf(name);
    if (knownIndex >= 0) return CP_PALETTE[knownIndex % CP_PALETTE.length];
    const hash = [...name].reduce((total, char) => ((total * 31) + char.charCodeAt(0)) >>> 0, 0);
    return CP_PALETTE[hash % CP_PALETTE.length];
  }
  const cpLabel = cp => `<span class="pbi-cp-indicator" style="background-color:${cpColor(cp)}" aria-hidden="true"></span><span class="pbi-cp-name">${esc(cp)}</span>`;

  function getCpClassification(cp) {
    return lastData?.rows?.find(row => row.cp === cp)?.isda_category || 'Unclassified';
  }

  function isdaBadge(cp, mini = false, category = null) {
    const cat = category || getCpClassification(cp);
    const isIsda = cat === 'ISDA';
    const cls = isIsda ? 'pbi-isda--yes' : 'pbi-isda--no';
    const label = cat;
    return `<span class="pbi-isda-badge ${cls} ${mini ? 'pbi-isda-badge--mini' : ''}" title="${esc(cp)} classification: ${label}">${label}</span>`;
  }

  function readUrlParams() {
    try {
      const p = new URLSearchParams(window.location.search);
      return {
        tab: p.get('tab'),
        view: p.get('view') || p.get('scope'),
        metric: p.get('metric') || 'bbg',
        tenor: p.get('tenor') || p.get('tenor_scope'),
        band: p.get('band') || p.get('width') || p.get('bands'),
        structureId: p.get('structure_id'),
        structureKey: p.get('structure_key'),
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
      url.searchParams.set('metric', activeMetric);
      const tenor = el('tdTenor')?.value;
      const band = el('tdBand')?.value;
      if (tenor) url.searchParams.set('tenor', tenor);
      if (band) url.searchParams.set('band', band);
      const flexible = currentSession?.structure_schema_version === 2 || Array.isArray(currentSession?.delivery_periods);
      if (flexible) {
        url.searchParams.delete('tenor'); url.searchParams.delete('band');
        url.searchParams.delete('structure_id'); url.searchParams.delete('structure_key');
        if (!(view === 'history' && el('tdReconcileSource')?.value)) {
          url.searchParams.set(view === 'history' ? 'structure_key' : 'structure_id', el(view === 'history' ? 'tdExactScope' : 'tdDailyStructure')?.value || '');
        }
      } else {
        url.searchParams.delete('structure_id'); url.searchParams.delete('structure_key');
      }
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
        <span><strong>GROUP TREASURY &amp; TAX (GCEM)</strong> · Crude Oil Brent APO structures</span>
        <span>Classification: <strong>CONFIDENTIAL / RISK COMMITTEE</strong></span>
      </div>
      <h1>${esc(title || 'RFQ Executive Pricing &amp; Performance Report')}</h1>
      <div class="td-print-meta">
        <span><strong>RFQ Session:</strong> ${esc(RFQDates.sessionId(session?.session_id, 'Current'))} (Date: ${esc(formatDate(session?.date))} · Sent: ${esc(RFQDates.time(session?.rfq_t, '—'))} MYT)</span>
        <span><strong>Benchmark Valuation:</strong> ${esc(RFQDates.dateTime(data?.benchmark?.timestamp, '—'))} · <strong>Engine:</strong> ${esc(data?.calculation_version || '2026.09.07.1')}</span>
        <span><strong>Generated:</strong> ${esc(RFQDates.dateTime(new Date().toISOString()))}</span>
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
    el('analyticsTab').innerHTML = `<div data-analysis-scope></div><section class="pbi-dashboard">
      <!-- Power BI Slicer Bar -->
      <div class="pbi-slicer-bar">
        <div class="pbi-slicer-left">
          <div class="pbi-slicer-field">
            <label for="tdScope" class="pbi-slicer-label">View</label>
            <select id="tdScope" class="pbi-select">
              <option value="daily">Selected RFQ</option>
              <option value="history">History</option>
            </select>
          </div>
          <div class="pbi-slicer-field">
            <label for="tdTenor" class="pbi-slicer-label" id="tdTenorLabel">Tenor</label>
            <select id="tdTenor" class="pbi-select"></select>
          </div>
          <div class="pbi-slicer-field">
            <label for="tdBand" class="pbi-slicer-label" id="tdBandLabel">Width</label>
            <select id="tdBand" class="pbi-select"></select>
          </div>
          <div class="pbi-slicer-field" id="tdExactScopeField" hidden>
            <label for="tdExactScope" class="pbi-slicer-label">Structure</label>
            <select id="tdExactScope" class="pbi-select"><option value="">All structures</option></select>
          </div>
          <div class="pbi-slicer-field" id="tdDailyStructureField" hidden>
            <label for="tdDailyStructure" class="pbi-slicer-label">Structure</label>
            <select id="tdDailyStructure" class="pbi-select" aria-label="Exact product, tenor, strikes and quantity"></select>
          </div>
          <div class="pbi-slicer-field" id="tdMetricField">
            <label class="pbi-slicer-label">Metric</label>
            <div class="pbi-metric-slicer" id="tdMetricSlicer">
              <button type="button" class="pbi-metric-btn is-active" data-metric="bbg" id="tdMetricBbg" title="Compare against Bloomberg benchmark (negative = below benchmark; indicative)">Δ vs BBG</button>
              <button type="button" class="pbi-metric-btn" data-metric="best" id="tdMetricBest" title="Compare against the lowest eligible peer quote in the same RFQ">Δ vs Best</button>
              <button type="button" class="pbi-metric-btn" data-metric="premium" id="tdMetricPremium" aria-describedby="tdMetricHint" title="Show quoted premiums; historical prices require comparable explicit structures">Quoted Premium</button>
            </div>
            <span id="tdMetricHint" class="pbi-metric-hint" hidden></span>
          </div>
          <div class="pbi-slicer-field td-period" hidden>
            <label for="tdFrom" class="pbi-slicer-label">From</label>
            <input type="date" id="tdFrom" class="pbi-input">
          </div>
          <div class="pbi-slicer-field td-period" hidden>
            <label for="tdTo" class="pbi-slicer-label">To</label>
            <input type="date" id="tdTo" class="pbi-input">
          </div>
          <details id="tdMoreFilters" class="pbi-more-filters" hidden>
            <summary>Filters</summary>
            <div class="pbi-more-filters-body">
              <div class="pbi-slicer-field td-reconcile-source" id="tdReconcileSourceField" hidden>
                <label for="tdReconcileSource" class="pbi-slicer-label">Analysis basis</label>
                <select id="tdReconcileSource" class="pbi-select" aria-describedby="tdReconcileSourceHint">${RECONCILIATION_DEFAULT}</select>
                <span id="tdReconcileSourceHint" class="pbi-metric-hint" role="status" aria-live="polite" hidden></span>
              </div>
              <div class="pbi-slicer-field td-period" hidden>
                <label for="tdHistorySession" class="pbi-slicer-label">RFQ round</label>
                <select id="tdHistorySession" class="pbi-select" title="Session-date grouping; early-morning activity keeps its actual date" aria-label="Historical RFQ round">
                  <option value="">All RFQs</option>
                </select>
              </div>
            </div>
          </details>
        </div>

        <div class="pbi-slicer-right">
          <div class="pbi-chip" id="tdContextChip" title="Active RFQ details">
            <span class="pbi-chip-dot"></span>
            <span id="tdContext" class="pbi-chip-text">RFQ Active</span>
          </div>
          <span id="tdStatus" class="pbi-status-subtle" role="status" aria-live="polite"></span>
          <span id="tdAnalyticsWarning" class="pbi-status-subtle" role="status" aria-live="polite" hidden></span>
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
    if (urlParams.metric && ['bbg','best','premium'].includes(urlParams.metric)) {
      activeMetric = urlParams.metric;
    }
    updateMetricUI();

    el('tdMetricBbg')?.addEventListener('click', () => {
      if (activeMetric === 'bbg') return;
      activeMetric = 'bbg';
      updateMetricUI();
      if (lastData) {
        if (lastData.mode === 'manual_reconciliation') reconciliation(lastData);
        else if (lastView === 'history') historical(lastData);
        else daily(lastData);
        renderMethodDetails(lastData);
      }
    });

    el('tdMetricBest')?.addEventListener('click', () => {
      if (activeMetric === 'best') return;
      activeMetric = 'best';
      updateMetricUI();
      if (lastData) {
        if (lastData.mode === 'manual_reconciliation') reconciliation(lastData);
        else if (lastView === 'history') historical(lastData);
        else daily(lastData);
        renderMethodDetails(lastData);
      }
    });

    el('tdMetricPremium')?.addEventListener('click', () => {
      if (el('tdScope').value === 'history' || activeMetric === 'premium') return;
      activeMetric = 'premium';
      updateMetricUI();
      if (lastData) {
        if (lastData.mode === 'manual_reconciliation') reconciliation(lastData);
        else if (lastView === 'history') historical(lastData);
        else daily(lastData);
        renderMethodDetails(lastData);
      }
    });

    ['tdScope','tdTenor','tdBand','tdFrom','tdTo','tdExactScope','tdDailyStructure','tdHistorySession','tdReconcileSource'].forEach(id=>el(id).addEventListener('change',()=> {
      if (['tdScope','tdFrom','tdTo'].includes(id)) el('tdHistorySession').value = '';
      if (['tdScope','tdFrom','tdTo'].includes(id)) resetReconcileSource();
      if (id === 'tdReconcileSource') {
        el('tdExactScope').value = '';
        el('tdHistorySession').value = '';
      }
      if (['tdFrom','tdTo'].includes(id)) el('tdExactScope').value = '';
      window.TreasuryDashboard.render();
    }));
    el('tdRefresh').addEventListener('click',()=>window.TreasuryDashboard.render());
    el('tdExport')?.addEventListener('click', exportVisibleCsv);
    el('tdPrint')?.addEventListener('click', () => window.print());

    // Audit Modal Controls
    el('tdMethodBtn')?.addEventListener('click', () => {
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

  function updateMetricUI() {
    el('tdMetricBbg')?.classList.toggle('is-active', activeMetric === 'bbg');
    el('tdMetricBest')?.classList.toggle('is-active', activeMetric === 'best');
    el('tdMetricPremium')?.classList.toggle('is-active', activeMetric === 'premium');
    ['bbg', 'best', 'premium'].forEach(metric => el('tdMetric' + ({bbg:'Bbg',best:'Best',premium:'Premium'}[metric]))?.setAttribute('aria-pressed', String(activeMetric === metric)));
  }

  function updateMetricAvailability(data, view) {
    const reconciling = data?.mode === 'manual_reconciliation' || (view === 'history' && !!el('tdReconcileSource')?.value);
    const pairwise = view === 'history' && activeHistorySubView === 'pairwise' && !reconciling;
    el('tdMetricField').hidden = pairwise;
    const history = view === 'history';
    if (history && activeMetric === 'premium') activeMetric = 'bbg';
    el('tdMetricPremium').hidden = history;
    el('tdMetricPremium').disabled = history;
    el('tdMetricPremium').title = 'Direct quoted premiums in USD/bbl; indicative historical prices.';
    el('tdMetricHint').textContent = '';
    el('tdMetricHint').hidden = true;
    updateMetricUI();
  }

  function resetReconcileSource() {
    el('tdReconcileSource').innerHTML = RECONCILIATION_DEFAULT;
    el('tdReconcileSource').value = '';
    el('tdReconcileSourceField').hidden = true;
    el('tdReconcileSourceHint').textContent = '';
    el('tdReconcileSourceHint').hidden = true;
  }

  function populateReconcileSources(data) {
    // The normal-history catalogue owns choices; a valid empty result keeps its source.
    if (data.mode === 'manual_reconciliation') return;
    const node = el('tdReconcileSource'), selected = node.value;
    const sources = Array.isArray(data.manual_datasets) ? data.manual_datasets : [];
    node.innerHTML = RECONCILIATION_DEFAULT + sources.map(source =>
      `<option value="${esc(source.source_sha256)}" title="${esc(source.source_file)} · ${esc(source.sheet || 'Workbook')} · ${esc(source.records)} records · Excel reconciliation">Excel records · ${esc(source.sheet || 'Workbook')}</option>`).join('');
    node.value = sources.some(source => source.source_sha256 === selected) ? selected : '';
    el('tdReconcileSourceField').hidden = !sources.length && !node.value;
    el('tdReconcileSourceHint').textContent = '';
    el('tdReconcileSourceHint').hidden = true;
    const missingCatalogue = !Object.prototype.hasOwnProperty.call(data, 'manual_datasets');
    el('tdAnalyticsWarning').textContent = missingCatalogue ? 'Restart the RFQ server to update analytics.' : '';
    el('tdAnalyticsWarning').hidden = !missingCatalogue;
  }

  function selectOptions(id, values, preferVal) {
    const node = el(id);
    if (!node) return;
    const previous = preferVal && values.includes(preferVal) ? preferVal : (values.includes(node.value) ? node.value : (values[0] || ''));
    const label = v => id === 'tdBand'
      ? (v === 'both' ? 'Both widths · side-by-side' : String(v).endsWith(' Put') ? v : String(v).includes('/') ? `${v} Put Spread` : `USD${Math.abs(Number(v))}/bbl wide`)
      : v;
    node.innerHTML = values.map(v => `<option value="${esc(v)}">${esc(label(v))}</option>`).join('');
    if (values.includes(previous)) node.value = previous;
    else if (values.length) node.value = values[0];
  }

  function configureScopeControls(session, view, preferTenor, preferBand) {
    const isV2 = session.structure_schema_version === 2 || Array.isArray(session.delivery_periods);
    const exactHistory = isV2 && view === 'history';
    if (!exactHistory) resetReconcileSource();
    el('tdTenor').parentElement.hidden = isV2;
    el('tdBand').parentElement.hidden = isV2;
    el('tdExactScopeField').hidden = !exactHistory || !!el('tdReconcileSource').value;
    el('tdReconcileSourceField').hidden = !exactHistory || (!el('tdReconcileSource').value && el('tdReconcileSource').options.length <= 1);
    el('tdMoreFilters').hidden = view !== 'history';
    el('tdAnalyticsWarning').textContent = '';
    el('tdAnalyticsWarning').hidden = true;
    el('tdDailyStructureField').hidden = !isV2 || view === 'history';
    updateMetricAvailability(null, view);
    if (isV2) {
      const node = el('tdDailyStructure');
      const previous = node.value;
      const periods = Object.fromEntries((session.delivery_periods || []).map(p => [p.period_id, p]));
      node.innerHTML = RFQStructureSorting.sortExactStructuresForDisplay(session.requested_structures, session.delivery_periods).map(s => {
        const p = periods[s.period_id] || {};
        const quantities = p.monthly_quantities_bbl || [];
        const quantity = quantities.length && quantities.every(q => String(q) === String(quantities[0]))
          ? `${Number(quantities[0]).toLocaleString('en-US')} bbl/month` : 'Varied / unknown quantity';
        const schedule = RFQStructureSorting.isStandardPeriod(p) ? '' : ` · ${(p.delivery_months || []).join(', ')}`;
        const label = `${p.label || s.period_id} · ${RFQStructureSorting.strikeLabel(s)} · ${quantity}${schedule}`;
        const sameLabel = (session.requested_structures || []).filter(other => other.period_id === s.period_id && RFQStructureSorting.strikeLabel(other) === RFQStructureSorting.strikeLabel(s)).length > 1;
        const terms = `${s.quote_basis || 'basis unknown'} · ${s.settlement_convention || 'settlement unknown'}`;
        return `<option value="${esc(s.structure_id)}" title="${esc(label + ' · ' + terms)}">${esc(label + (sameLabel ? ' · ' + terms : ''))}</option>`;
      }).join('');
      if ([...node.options].some(o => o.value === previous)) node.value = previous;
    }
    updateMetricUI();
    const tenors = isV2
      ? RFQStructureSorting.sortPeriodsForDisplay(session.delivery_periods).map(p => p.label || p.period_id)
      : (session.tenors || []);
    const bands = isV2
      ? Array.from(new Set((session.requested_structures || []).map(s => RFQStructureSorting.strikeLabel(s))))
      : (session.bands || ['-5','-10']);
    el('tdTenorLabel').textContent = 'Tenor';
    el('tdBandLabel').textContent = isV2 ? 'Product / strikes' : 'Width';
    selectOptions('tdTenor', tenors, preferTenor);
    selectOptions('tdBand', bands, preferBand);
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

  function scopeCaption(data) {
    if (data?.mode === 'manual_reconciliation') return 'All source structures · quote-weighted reconciliation';
    if (data?.structure_schema_version === 2) {
      return lastView === 'history' ? el('tdExactScope').selectedOptions[0]?.textContent || 'All structures'
        : el('tdDailyStructure').selectedOptions[0]?.textContent || data.method?.scope || 'Exact structure';
    }
    return `${data?.scope?.tenor || data?.scope?.tenor_scope || el('tdTenor').value} · ${el('tdBand').selectedOptions[0]?.textContent || data?.scope?.band || ''}`;
  }

  function updateContextBadge(session, view, data = null) {
    const flexible = session.structure_schema_version === 2 || Array.isArray(session.delivery_periods);
    const chip = el('tdContextChip');
    if (view === 'history') {
      const label = flexible ? 'Flexible' : 'ATM';
      const reconciling = data?.mode === 'manual_reconciliation' || !!el('tdReconcileSource')?.value;
      const scope = reconciling ? 'Excel reconciliation · all source structures'
        : flexible
        ? el('tdExactScope').selectedOptions[0]?.textContent || 'All structures'
        : `${el('tdTenor').value} · ${el('tdBand').selectedOptions[0]?.textContent || el('tdBand').value}`;
      const excluded = data?.history_scope?.excluded_other_type_sessions;
      const context = `${label} · ${formatDate(el('tdFrom').value)} to ${formatDate(el('tdTo').value)} · ${scope}${excluded ? ` · ${excluded} RFQ(s) of the other type excluded` : ''}`;
      el('tdContext').textContent = reconciling ? 'Flexible · Excel reconciliation' : label;
      chip.title = context;
      chip.setAttribute('aria-label', context);
      chip.setAttribute('tabindex', '0');
    } else {
      el('tdContext').textContent = `${flexible ? 'Flexible' : 'Standard / ATM'} · RFQ ${RFQDates.sessionId(session.session_id, 'Active')} · ${formatDate(session.date)} (${RFQDates.time(session.rfq_t, '—')} MYT)`;
      chip.title = 'Active RFQ details';
      chip.removeAttribute('aria-label');
      chip.removeAttribute('tabindex');
    }
  }

  function renderMethodDetails(data) {
    const body=el('tdMethodBody');
    if(!body) return;
    if (data?.mode === 'manual_reconciliation') {
      body.innerHTML = `<div class="td-reconcile-warning"><strong>Excel reconciliation only</strong><p>${esc(RECONCILIATION_WARNING)}</p></div>
        <div class="pbi-audit-grid td-reconcile-audit">
          <div class="pbi-audit-item"><span>Analysis basis</span><strong>Equal per quote · quote-weighted means</strong></div>
          <div class="pbi-audit-item"><span>Workbook / sheet</span><strong>${esc(data.source_file)} · ${esc(data.sheet)}</strong></div>
          <div class="pbi-audit-item"><span>Source SHA-256</span><strong>${esc(data.source_sha256)}</strong></div>
          <div class="pbi-audit-item"><span>Records / RFQs</span><strong>${esc(data.record_count)} / ${esc(data.rfqs)}</strong></div>
          <div class="pbi-audit-item"><span>Order-basis records</span><strong>${esc(data.order_basis_records)} · unverified</strong></div>
          <div class="pbi-audit-item"><span>Scope</span><strong>${esc(scopeCaption(data))}</strong></div>
        </div><p class="pbi-audit-note">CP means and counts are supplied by the reconciliation response for the selected dates, RFQ round and CP filter. Missing prices remain unavailable; price rounding is for display only. RFQ.T and RFQ.A show the actual timestamps, including calendar dates. Recorded quote types and review statuses are shown without alteration.</p>`;
      return;
    }
    const method=data?.method && typeof data.method === 'object' ? data.method : {};
    const quality=data?.quality || {};
    const eligibility = activeMetric === 'premium'
      ? 'Direct positive quoted premium'
      : (method.eligibility || 'Direct panel quotes');
    const hasAuditRecords = (quality.explicit_declines > 0 || quality.uninvited_counterparties > 0);

    body.innerHTML=`
      <div class="pbi-audit-banner ${hasAuditRecords ? 'is-verified' : ''}">
        <strong>${hasAuditRecords ? 'Recorded panel governance' : 'RFQ data quality'}</strong>
        <p>Recorded panel engagement: <strong>${quality.official_response_rate != null ? Math.round(quality.official_response_rate * 100) + '%' : 'Unavailable'}</strong> (${quality.panel_participating ?? 'unknown'} participating / ${quality.panel_invited ?? 'unknown'} invited).</p>
      </div>
      <div class="pbi-audit-grid">
        <div class="pbi-audit-item"><span>Calculation Version</span><strong>${esc(data?.calculation_version || method.calculation_version || '2026.09.07.1')}</strong></div>
        <div class="pbi-audit-item"><span>Eligibility Rule</span><strong>${esc(eligibility)}</strong></div>
        <div class="pbi-audit-item"><span>Weighting Basis</span><strong>${esc(method.weighting || 'Equal per RFQ')}</strong></div>
        <div class="pbi-audit-item"><span>Explicit Declines (Pass)</span><strong>${quality.explicit_declines == null ? 'Not recorded' : quality.explicit_declines + ' CPs'}</strong></div>
        <div class="pbi-audit-item"><span>Uninvited / Excluded</span><strong>${quality.uninvited_counterparties == null ? 'Not recorded' : quality.uninvited_counterparties + ' CPs'}</strong></div>
        <div class="pbi-audit-item"><span>BBG-matched observations</span><strong>${quality.matched_observations ?? quality.matched_direct_quotes ?? 'Not recorded'}</strong></div>
      </div>
      <p class="pbi-audit-note">${esc(data?.method_note || methodText(data))}</p>
    `;
  }

  function csvCell(value) { const text=String(value ?? '').replace(/\r?\n/g,' '); return `"${text.replace(/"/g,'""')}"`; }
  function exportVisibleCsv() {
    const table=document.querySelector('#tdResults table');
    if(!lastData || (!table && lastData.mode !== 'manual_reconciliation')) return;
    const reconciling = lastData.mode === 'manual_reconciliation';
    const method=lastData.method && typeof lastData.method === 'object' ? lastData.method : {};
    const meta=[
      ['Dashboard','Treasury analytics'],
      ['Exported at',new Date().toISOString()],
      ['Mode',reconciling ? lastData.mode : lastView],
      ['Scope',lastData.scope ? JSON.stringify(lastData.scope) : ''],
      ['Counterparty analysis scope',JSON.stringify(lastData.analysis_scope || {})],
      ['Method',lastData.method_note || methodText(lastData)],
      ['Calculation version',lastData.calculation_version || method.calculation_version || ''],
      []
    ];
    if (reconciling) meta.splice(meta.length - 1, 0,
      ['Analysis basis','Equal per quote · quote-weighted reconciliation'],
      ['Weighting',method.weighting || 'equal_per_record'],
      ['Warning',RECONCILIATION_WARNING],
      ['Source file',lastData.source_file], ['Sheet',lastData.sheet], ['Source SHA-256',lastData.source_sha256],
      ['From',el('tdFrom').value], ['To',el('tdTo').value],
      ['Selected RFQs',(lastData.selected_session_ids || []).join('; ')],
      ['Record count',lastData.record_count], ['Order-basis records',lastData.order_basis_records]);
    const lines=meta.map(row=>row.map(csvCell).join(','));
    if (reconciling) {
      const append = row => lines.push(row.map(csvCell).join(','));
      const summaryFields = ['cp','rank_vs_best','quote_count','best_quote_count','mean_vs_bbg','mean_vs_best','mean_response_seconds'];
      const recordFields = ['session_id','date','clip','dealer','cp','tenor','strikes','quantity','product','premium_initial','premium_final','swap_ref','quote_type','review_status','requested_at','quoted_at','bbg_premium','bbg_swap','valuation_at','mandate_premium','delta_vs_bbg','delta_vs_best','delta_vs_mandate','elasticity','response_seconds','workbook_row'];
      append(['CP summary · prices in USD/bbl; duration in seconds']);
      append(summaryFields);
      (lastData.rows || []).forEach(row => append(summaryFields.map(field => row[field])));
      append([]); append(['Workbook records · full precision; recorded types and statuses']); append(recordFields);
      (lastData.records || []).forEach(row => append(recordFields.map(field => row[field])));
    } else {
      table.querySelectorAll('tr').forEach(row=>lines.push(Array.from(row.cells).map(cell=>csvCell(cell.innerText)).join(',')));
    }
    const blob=new Blob([lines.join('\r\n')+'\r\n'],{type:'text/csv;charset=utf-8'});
    const url=URL.createObjectURL(blob), anchor=document.createElement('a');
    anchor.href=url; anchor.download=`treasury-analytics-${reconciling ? 'excel-reconciliation' : lastView}-${new Date().toISOString().slice(0,10)}.csv`;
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

  function barOptions(metric = activeMetric) {
    const light=document.documentElement.getAttribute('data-theme')==='light';
    const color=light?'#475569':'#94a3b8';
    const gridColor=light?'#e2e8f0':'#1e293b';
    const axisTitle = metric === 'premium'
      ? 'Quoted Premium (USD/bbl)'
      : metric === 'best' ? 'Spread to Best (USD/bbl)' : 'Δ vs BBG (USD/bbl)';
    return {
      indexAxis:'y',
      plugins:{legend:{display:false}},
      scales:{
        x:{ticks:{color, font: { size: 11 }}, grid: { color: gridColor }, title:{display:true,text:axisTitle,color, font: { size: 11, weight: '600' }}},
        y:{ticks:{color, font: { size: 11, weight: '600' }, autoSkip: false}, grid:{display:false}}
      }
    };
  }

  function daily(data) {
    destroy();
    updateMetricAvailability(data, 'daily');
    const outright = data.product === 'BRENT_APO_PUT';
    const matched=data.rows.filter(r=>metricValue(r, 'bbg') !== null);
    const direct=data.rows.filter(r=>r.source==='Quoted');
    const quoted=direct.filter(r=>metricValue(r, 'premium') !== null && (data.structure_schema_version === 2 ? metricValue(r, 'premium') >= 0 : metricValue(r, 'premium') > 0));
    const isPremiumMetric = activeMetric === 'premium';
    const isBestMetric = activeMetric === 'best';
    const bestEligible = data.rows.filter(r => metricValue(r, 'best') !== null);
    const plotted = isPremiumMetric ? quoted : isBestMetric ? bestEligible : matched;
    const bestWinner = data.best_premium != null ? data.rows.find(r => r.is_best) : null;
    const eligible = isBestMetric ? bestEligible : matched;
    const best = eligible.length ? eligible.reduce((winner,row)=>Number(row.premium)<Number(winner.premium)?row:winner) : null;
    const lowestQuoted = quoted.length ? quoted.reduce((winner,row)=>Number(row.premium)<Number(winner.premium)?row:winner) : null;
    const spread = plotted.length > 1 ? Math.max(...plotted.map(r=>Number(r.premium))) - Math.min(...plotted.map(r=>Number(r.premium))) : null;
    const q = data.quality || {};
    const responseRateText = q.official_response_rate != null ? `${Math.round(q.official_response_rate*100)}% (${q.panel_participating}/${q.panel_invited})` : `${direct.length} / ${data.rows.length}`;

    const metricTitle = isPremiumMetric ? 'Direct Quoted Premiums by Counterparty' : isBestMetric ? 'Comparable Quote Leaderboard (Spread to Best)' : 'Comparable Quote Leaderboard (Δ vs BBG)';
      const metricSub = isPremiumMetric ? 'Imported direct premiums · Bar colours identify counterparties' : isBestMetric ? 'USD/bbl above lowest quote · 0.00 = Session Winner · Bar colours identify counterparties' : 'USD/bbl vs Bloomberg benchmark · Lower is cheaper · Bar colours identify counterparties';
    const metricColHeader = isPremiumMetric ? 'Quoted Premium' : isBestMetric ? 'Δ vs Best' : 'Δ vs BBG';

    const worstBestRow = bestEligible.length > 1 ? bestEligible.reduce((loser, row) => Number(row.delta_best) > Number(loser.delta_best) ? row : loser) : null;
    const spreadToWorst = worstBestRow != null ? Number(worstBestRow.delta_best) : null;
    const worst = matched.length > 1 ? matched[matched.length - 1] : null;
    const kpi2Title = isPremiumMetric ? 'Quoted Premium Range' : isBestMetric ? 'Best-to-Worst Spread' : 'Difference vs BBG';
    const kpi2Val = isPremiumMetric
      ? (spread != null ? `${num(spread)} USD/bbl` : 'Unavailable')
      : isBestMetric
      ? (spreadToWorst != null ? `${num(spreadToWorst)} USD/bbl` : 'Unavailable')
      : (best && best.delta != null ? `${signed(best.delta)} USD/bbl` : 'Unavailable');
    const kpi2Sub = isPremiumMetric
      ? `${quoted.length} quoted premium${quoted.length===1?'':'s'}`
      : isBestMetric
      ? (bestWinner && worstBestRow ? `${bestWinner.cp} → ${worstBestRow.cp} · Winner gap` : 'Need ≥2 quotes')
      : 'CP premium − benchmark; indicative';
    const kpi2Theme = 'cyan';

    el('tdResults').innerHTML=`
      ${printHeaderHtml(window.TreasuryDashboard.session, data, `Selected RFQ · ${scopeCaption(data)}`)}

      <!-- Power BI Uniform KPI Scorecards Row -->
      ${!isPremiumMetric && !plotted.length ? `<div class="deployment-warning" role="status"><span><strong>${quoted.length} direct premium${quoted.length===1?' was':'s were'} imported</strong>, but none are eligible for ${isBestMetric?'best-quote (needs matching peer quotes)':'Bloomberg (benchmark missing or terms unmatched)'} comparison.</span>${quoted.length?'<button type="button" class="btn btn-xs" data-switch-metric="premium">View quoted premiums</button>':''}</div>` : ''}
      <div class="pbi-kpi-row">
        ${isPremiumMetric
          ? card('Lowest Direct Premium', lowestQuoted?`${num(lowestQuoted.premium)} USD/bbl`:'Unavailable', lowestQuoted?`${lowestQuoted.cp} · comparison not implied`:'No direct premium imported', 'blue')
          : card('Lowest Comparable Premium', best?`${num(best.premium)} USD/bbl`:'Unavailable', best?`${best.cp} · Indicative quote`:'No eligible quotes', 'emerald')}
        ${card(kpi2Title, kpi2Val, kpi2Sub, kpi2Theme)}
        ${card(q.official_response_rate != null ? 'Recorded Panel Engagement' : 'Direct Quote Coverage', responseRateText, q.official_response_rate != null ? 'Quotes and explicit declines / known invitations' : 'Direct quotes / displayed panel; invitations incomplete', 'indigo')}
        ${isPremiumMetric
          ? card('Direct Premium Coverage', `${quoted.length} / ${q.panel_invited ?? data.rows.length}`, 'Imported direct prices / displayed panel', 'amber')
          : card('Quote Spread Dispersion', spread==null?'Unavailable':`${num(spread)} USD/bbl`, `${plotted.length} eligible panel quotes`, 'amber')}
      </div>

      <!-- Power BI 2-Column Cockpit Layout: Left Stacked Visuals, Right Execution Matrix Table -->
      <div class="pbi-cockpit-layout">
        <div class="pbi-cockpit-charts">
          ${panel(metricTitle, 'tdPrices', metricSub)}
          ${panel(isPremiumMetric?'Response Duration vs Quoted Premium':'Response Duration vs Price Delta', 'tdLatency', isPremiumMetric?'Minutes from RFQ blast vs direct premium · Descriptive only':`Minutes from RFQ blast vs ${metricColHeader} · Timing can reflect market movement`)}
        </div>

        <!-- Power BI Quote Matrix Table Visual (Right-Hand Execution Matrix) -->
        <article class="pbi-card pbi-matrix-card pbi-cockpit-table">
          <div class="pbi-visual-header">
            <div>
              <h3 class="pbi-visual-title">Counterparty Quote Details</h3>
              <div class="pbi-benchmark-chips">
                <span class="pbi-chip"><strong>${esc(el('tdTenor').value)}</strong> · ${esc(el('tdBand').selectedOptions[0]?.textContent)}</span>
                <span class="pbi-chip" title="Bloomberg benchmark premium">${outright ? 'BBG Put' : 'BBG Net'}: <strong>${num(data.benchmark.premium)} USD/bbl</strong> <small class="text-muted">(${num(data.benchmark.atm_strike)}${outright ? ' Put' : ' / ' + num(data.benchmark.lower_strike)})</small></span>
                <span class="pbi-chip" title="Bloomberg Valuation Snapshot Time">🕒 Valued: <strong>${esc(formatValuationTime(data.benchmark.timestamp))}</strong></span>
              </div>
            </div>
            <div class="pbi-visual-actions">
              <span class="pbi-badge">${data.rows.filter(r => r.source === 'Quoted').length} Quotes</span>
            </div>
          </div>
          <div class="pbi-table-wrap">
            <table class="pbi-table">
              <thead>
                <tr>
                  <th>Counterparty</th>
                  <th>Upper / Lower Strike</th>
                  <th>Swap Ref</th>
                  <th>${outright ? 'Put Premium' : 'Net Premium'}</th>
                  <th>${metricColHeader}</th>
                  <th>Response</th>
                  <th>Arrival</th>
                </tr>
              </thead>
              <tbody>
                ${data.rows.map(r=>{
                   const isNonQuoted = ['Unavailable', 'Declined', 'Uninvited'].includes(r.source);
                   let metricPill = '—';
                   if (isPremiumMetric) {
                     if (r.source === 'Quoted' && Number.isFinite(Number(r.premium)) && Number(r.premium) > 0) {
                       metricPill = `<span class="pbi-pill pbi-premium-value">${num(r.premium)}</span>`;
                     }
                   } else if (isBestMetric) {
                    if (r.delta_best != null) {
                      const isWin = r.delta_best <= 0.0001;
                      const isTight = r.delta_best <= 0.02;
                      const cls = isWin ? 'pbi-delta--best-win' : (isTight ? 'pbi-delta--tight' : 'pbi-delta--worse');
                    metricPill = `<span class="pbi-pill ${cls}">${isWin ? '0.00 (Best)' : `+${num(r.delta_best)}`}</span>`;
                    }
                  } else {
                    if (r.delta != null) {
                      const deltaClass = r.delta < 0 ? 'pbi-delta--better' : r.delta > 0 ? 'pbi-delta--worse' : 'pbi-delta--even';
                      metricPill = `<span class="pbi-pill ${deltaClass}">${signed(r.delta)}</span>`;
                    }
                  }
                  const dispSelect = isNonQuoted ? `
                    <select class="td-disposition-select pbi-disp-select" data-cp="${esc(r.cp)}" title="Set participation disposition">
                      <option value="" ${!r.disposition ? 'selected' : ''}>No response</option>
                      <option value="declined" ${r.disposition==='declined' ? 'selected' : ''}>Pass / Declined</option>
                      <option value="uninvited" ${r.disposition==='uninvited' ? 'selected' : ''}>Not invited</option>
                    </select>
                  ` : '';
                  let premiumCell = isNonQuoted
                    ? (dispSelect || '—')
                    : `<strong>${num(r.premium)}</strong>`;
                  if (!isNonQuoted && data.structure_schema_version === 2) {
                    const legNumber = v => {
                      if (v == null || v === '' || !Number.isFinite(Number(v))) return '—';
                      const rounded = roundHalfUp(v, 2);
                      return rounded !== null ? rounded.toFixed(2) : '—';
                    };
                    const netVal = r.quoted_net != null && r.quoted_net !== ''
                      ? r.quoted_net
                      : (r.calculated_net != null && r.calculated_net !== '' ? r.calculated_net : r.premium);
                    const netLabel = outright ? 'Bought put premium' : r.net_basis === 'derived_from_legs' ? 'Calculated net' : 'Quoted net';
                    premiumCell = `<strong>${legNumber(r.premium)}</strong>`;
                    premiumCell += `<details class="analytics-legs"><summary>Leg prices</summary>
                      <dl class="quote-legs">
                        <div><dt>Buy / Upper</dt><dd>${legNumber(r.buy_leg_premium)}</dd></div>
                        ${outright ? '<div><dt>Sell leg</dt><dd>Not applicable</dd></div>' : `<div><dt>Sell / Lower</dt><dd>${legNumber(r.sell_leg_premium)}</dd></div>`}
                        <div class="quote-legs__net"><dt>${netLabel}</dt><dd>${legNumber(netVal)}</dd></div>
                      </dl>
                      ${!outright && (r.buy_leg_premium == null || r.sell_leg_premium == null) ? '<span class="quote-basis">Leg breakdown not supplied</span>' : ''}
                      ${r.arithmetic_status === 'mismatch' ? `<span class="quote-basis quote-net--warning">Leg math differs: ${legNumber(r.calculated_net)}</span>` : ''}
                      </details>`;
                    if (r.net_basis === 'derived_from_legs') premiumCell += '<span class="quote-basis">Calculated</span>';
                  }
                  const cpException = r.comparison_basis === 'assumed'
                    ? `<span class="pbi-pill pbi-pill--warning" title="Strikes inferred from RFQ: verify Bloomberg / CP explicit strikes if needed.">Assumed strikes</span>`
                    : (!r.comparable && r.status && !['Quoted', 'Declined', 'Uninvited'].includes(r.status)
                        ? `<span class="pbi-pill pbi-pill--muted">${esc(r.status)}</span>`
                        : '');
                  return `<tr data-cp="${esc(r.cp)}">
                    <th scope="row" class="pbi-cp-cell">${cpLabel(r.cp)} ${isdaBadge(r.cp, true, r.isda_category)} ${cpException}</th>
                    <td>${num(r.upper)}${outright ? ' Put' : ' / ' + num(r.lower)}</td>
                    <td>${num(r.swap)}</td>
                    <td class="pbi-val-cell">${premiumCell}</td>
                    <td>${metricPill}</td>
                    <td>${minutes(r.seconds)}</td>
                    <td>${esc(RFQDates.dateTime(r.arrival, '—'))}</td>
                  </tr>`;
                }).join('')}
              </tbody>
            </table>
          </div>
        </article>
      </div>

      ${signoffHtml()}
    `;

    const barData = plotted.map(r => metricValue(r, activeMetric));
    const barColors = plotted.map(r => cpColor(r.cp));

    chart('tdPrices','bar',plotted.map(r=>r.cp),[{label:isPremiumMetric?'Quoted Premium (USD/bbl)':isBestMetric?'Spread to Best (USD/bbl)':'Δ vs BBG (USD/bbl)',data:barData,backgroundColor:barColors,borderColor:barColors,borderWidth:1,borderRadius:3}],barOptions(activeMetric));
    const points=plotted.filter(r=>r.seconds!=null).map(r=>({x:r.seconds/60,y:metricValue(r, activeMetric),cp:r.cp}));
    chart('tdLatency','scatter',[],[{label:`Response minutes / ${metricColHeader}`,data:points,backgroundColor:points.map(p=>cpColor(p.cp)),pointRadius:5,pointHoverRadius:7}],{plugins:{legend:{display:false},tooltip:{callbacks:{label:c=>`${c.raw.cp}: ${num(c.raw.x,1)} min · ${isPremiumMetric?num(c.raw.y):isBestMetric?'+'+num(c.raw.y):signed(c.raw.y)} USD/bbl`}}},scales:{x:{title:{display:true,text:'Response duration (minutes)', font:{size:11, weight:'600'}},beginAtZero:true},y:{title:{display:true,text:`${metricColHeader} (USD/bbl)`, font:{size:11, weight:'600'}}}}});
    if(!plotted.length) el('tdPrices').parentElement.insertAdjacentHTML('beforeend',`<p class="td-empty">${isPremiumMetric?'No direct premiums were imported.':isBestMetric?'No quotes available for spread to best.':'No comparable quotes available.'}</p>`);
    if(!points.length) el('tdLatency').parentElement.insertAdjacentHTML('beforeend',`<p class="td-empty">No ${isPremiumMetric||isBestMetric?'direct':'comparable'} quotes with valid response times.</p>`);
    el('tdResults').querySelector('[data-switch-metric="premium"]')?.addEventListener('click',()=>el('tdMetricPremium')?.click());
    bindTableEvents();
    syncUrlParams('daily', window.TreasuryDashboard.session);
  }

  function renderBoxPlotCanvas(canvasId, items, isPremiumMetric, isBestMetric) {
    const canvas = el(canvasId);
    if (!canvas) return;
    const ctx = canvas.getContext('2d');
    if (!ctx) return;

    // Use layout pixels; bounding rectangles include the workspace's CSS zoom.
    const width = Math.max(canvas.parentElement.clientWidth || 800, 640);
    const height = 400;
    const dpr = window.devicePixelRatio || 1;
    canvas.width = width * dpr;
    canvas.height = height * dpr;
    canvas.style.width = width + 'px';
    canvas.style.height = height + 'px';
    ctx.scale(dpr, dpr);

    const light = document.documentElement.getAttribute('data-theme') === 'light';
    const textColor = light ? '#475569' : '#94a3b8';
    const gridColor = light ? '#e2e8f0' : '#1e293b';

    let allPoints = [];
    const validItems = items.filter(r => {
      const dist = isPremiumMetric ? r.distribution_premium : (isBestMetric ? r.distribution_best : r.distribution_bbg);
      return dist && dist.points && dist.points.length;
    });

    if (!validItems.length) {
      ctx.fillStyle = textColor;
      ctx.font = '13px JetBrains Mono, monospace';
      ctx.textAlign = 'center';
      ctx.fillText('No distribution data available for selected scope', width / 2, height / 2);
      return;
    }

    validItems.forEach(r => {
      const dist = isPremiumMetric ? r.distribution_premium : (isBestMetric ? r.distribution_best : r.distribution_bbg);
      allPoints.push(...dist.points);
      allPoints.push(dist.min, dist.max, dist.lower_whisker, dist.upper_whisker);
    });
    if (!isPremiumMetric) allPoints.push(0);

    const padY = 0.05 * (Math.max(...allPoints) - Math.min(...allPoints) || 0.1);
    const yMin = Math.min(...allPoints) - padY;
    const yMax = Math.max(...allPoints) + padY;

    const pad = { top: 32, right: 28, bottom: validItems.length > 8 ? 85 : 60, left: 62 };
    const plotW = width - pad.left - pad.right;
    const plotH = height - pad.top - pad.bottom;
    const yToPx = v => pad.top + ((yMax - v) / (yMax - yMin)) * plotH;

    if (!isPremiumMetric && yMin < 0 && yMax > 0) {
      const zeroY = yToPx(0);
      ctx.fillStyle = light ? 'rgba(16, 185, 129, 0.06)' : 'rgba(16, 185, 129, 0.08)';
      ctx.fillRect(pad.left, zeroY, plotW, pad.top + plotH - zeroY);
      ctx.fillStyle = light ? 'rgba(239, 68, 68, 0.03)' : 'rgba(239, 68, 68, 0.05)';
      ctx.fillRect(pad.left, pad.top, plotW, zeroY - pad.top);
    }

    ctx.strokeStyle = gridColor;
    ctx.lineWidth = 1;
    ctx.fillStyle = textColor;
    ctx.font = '12px JetBrains Mono, monospace';
    ctx.textAlign = 'right';
    ctx.textBaseline = 'middle';

    const tickCount = 6;
    for (let i = 0; i <= tickCount; i++) {
      const val = yMin + (i / tickCount) * (yMax - yMin);
      const y = yToPx(val);
      ctx.beginPath();
      ctx.moveTo(pad.left, y);
      ctx.lineTo(pad.left + plotW, y);
      ctx.stroke();
      const label = isPremiumMetric ? val.toFixed(2) : (val > 0 ? '+' : '') + val.toFixed(2);
      ctx.fillText(label, pad.left - 8, y);
    }

    if (!isPremiumMetric) {
      const zeroY = yToPx(0);
      ctx.save();
      ctx.strokeStyle = '#64748b';
      ctx.lineWidth = 1.5;
      ctx.setLineDash([4, 4]);
      ctx.beginPath();
      ctx.moveTo(pad.left, zeroY);
      ctx.lineTo(pad.left + plotW, zeroY);
      ctx.stroke();
      ctx.fillStyle = '#64748b';
      ctx.textAlign = 'left';
      ctx.fillText(isBestMetric ? 'Lowest comparable quote (0.00)' : 'BBG Benchmark (0.00)', pad.left + 6, zeroY - 7);
      ctx.restore();
    }

    const colCount = validItems.length;
    const colWidth = plotW / colCount;
    const columnHitBoxes = [];

    validItems.forEach((r, idx) => {
      const dist = isPremiumMetric ? r.distribution_premium : (isBestMetric ? r.distribution_best : r.distribution_bbg);
      const cx = pad.left + (idx + 0.5) * colWidth;
      const color = cpColor(r.cp);
      const isEligible = dist.is_box_eligible;

      columnHitBoxes.push({
        x: pad.left + idx * colWidth,
        width: colWidth,
        item: r,
        dist,
        color
      });

      if (isEligible) {
        const boxW = Math.min(colWidth * 0.55, 34);
        const yQ1 = yToPx(dist.q1);
        const yQ3 = yToPx(dist.q3);
        const yMed = yToPx(dist.median);
        const yLowWhisk = yToPx(dist.lower_whisker);
        const yUpWhisk = yToPx(dist.upper_whisker);

        ctx.strokeStyle = color;
        ctx.lineWidth = 1.5;
        ctx.beginPath();
        ctx.moveTo(cx, yUpWhisk);
        ctx.lineTo(cx, Math.min(yQ1, yQ3));
        ctx.moveTo(cx, Math.max(yQ1, yQ3));
        ctx.lineTo(cx, yLowWhisk);
        ctx.moveTo(cx - boxW * 0.35, yUpWhisk);
        ctx.lineTo(cx + boxW * 0.35, yUpWhisk);
        ctx.moveTo(cx - boxW * 0.35, yLowWhisk);
        ctx.lineTo(cx + boxW * 0.35, yLowWhisk);
        ctx.stroke();

        const boxTop = Math.min(yQ1, yQ3);
        const boxHeight = Math.max(Math.abs(yQ1 - yQ3), 2);
        ctx.fillStyle = color + '44';
        ctx.fillRect(cx - boxW / 2, boxTop, boxW, boxHeight);
        ctx.strokeStyle = color;
        ctx.lineWidth = 1.5;
        ctx.strokeRect(cx - boxW / 2, boxTop, boxW, boxHeight);

        ctx.strokeStyle = light ? '#0f172a' : '#ffffff';
        ctx.lineWidth = 2.5;
        ctx.beginPath();
        ctx.moveTo(cx - boxW / 2, yMed);
        ctx.lineTo(cx + boxW / 2, yMed);
        ctx.stroke();

        if (dist.outliers && dist.outliers.length) {
          ctx.fillStyle = '#f59e0b';
          ctx.strokeStyle = '#d97706';
          ctx.lineWidth = 1;
          dist.outliers.forEach(outVal => {
            const oy = yToPx(outVal);
            ctx.beginPath();
            ctx.arc(cx, oy, 3.5, 0, Math.PI * 2);
            ctx.fill();
            ctx.stroke();
          });
        }

        ctx.fillStyle = color + '99';
        dist.points.forEach((pt, pIdx) => {
          const jitter = ((pIdx % 5) - 2) * (boxW * 0.16);
          const py = yToPx(pt);
          ctx.beginPath();
          ctx.arc(cx + jitter, py, 2.5, 0, Math.PI * 2);
          ctx.fill();
        });

      } else {
        ctx.save();
        ctx.strokeStyle = color + '66';
        ctx.lineWidth = 1;
        ctx.setLineDash([3, 3]);
        ctx.beginPath();
        ctx.moveTo(cx, pad.top);
        ctx.lineTo(cx, pad.top + plotH);
        ctx.stroke();
        ctx.restore();

        const yMed = yToPx(dist.median);
        ctx.strokeStyle = color;
        ctx.lineWidth = 2;
        ctx.beginPath();
        ctx.moveTo(cx - 12, yMed);
        ctx.lineTo(cx + 12, yMed);
        ctx.stroke();

        dist.points.forEach((pt, pIdx) => {
          const py = yToPx(pt);
          const jitter = ((pIdx % 3) - 1) * 6;
          ctx.fillStyle = color;
          ctx.beginPath();
          ctx.arc(cx + jitter, py, 4.5, 0, Math.PI * 2);
          ctx.fill();
          ctx.strokeStyle = '#ffffff';
          ctx.lineWidth = 1.2;
          ctx.stroke();
        });
      }

      ctx.save();
      ctx.fillStyle = textColor;
      ctx.font = '12px JetBrains Mono, monospace';
      if (validItems.length > 8) {
        ctx.translate(cx, height - pad.bottom + 10);
        ctx.rotate(-Math.PI / 4);
        ctx.textAlign = 'right';
        ctx.textBaseline = 'middle';
        ctx.fillText(r.cp, 0, 0);

        ctx.font = '11px JetBrains Mono, monospace';
        ctx.fillStyle = isEligible ? '#64748b' : '#f59e0b';
        ctx.fillText(isEligible ? `n=${dist.n}` : `n=${dist.n}·Strip`, 0, 11);
      } else {
        ctx.textAlign = 'center';
        ctx.textBaseline = 'alphabetic';
        ctx.fillText(r.cp, cx, height - pad.bottom + 16);

        ctx.font = '11px JetBrains Mono, monospace';
        ctx.fillStyle = isEligible ? '#64748b' : '#f59e0b';
        const nText = isEligible ? `n=${dist.n}` : `n=${dist.n} (Strip)`;
        ctx.fillText(nText, cx, height - pad.bottom + 30);
      }
      ctx.restore();
    });

    let tooltip = canvas.parentElement.querySelector('.pbi-canvas-tooltip');
    if (!tooltip) {
      tooltip = document.createElement('div');
      tooltip.className = 'pbi-canvas-tooltip';
      tooltip.style.display = 'none';
      canvas.parentElement.style.position = 'relative';
      canvas.parentElement.appendChild(tooltip);
    }

    canvas.onmousemove = e => {
      const cRect = canvas.getBoundingClientRect();
      const mouseX = (e.clientX - cRect.left) * width / cRect.width;
      const mouseY = (e.clientY - cRect.top) * height / cRect.height;

      const hit = columnHitBoxes.find(b => mouseX >= b.x && mouseX <= b.x + b.width);
      if (hit) {
        const d = hit.dist;
        tooltip.style.display = 'block';
        tooltip.style.left = Math.min(mouseX + 15, width - 240) + 'px';
        tooltip.style.top = Math.max(10, mouseY - 50) + 'px';
        tooltip.innerHTML = `
          <div style="font-weight:700;color:${hit.color};margin-bottom:4px;display:flex;justify-content:space-between;">
            <span>${esc(hit.item.cp)}</span>
            <span style="font-size:9.5px;color:#94a3b8;">${d.is_box_eligible ? 'Box Plot' : 'Strip Plot (n<5)'}</span>
          </div>
          <div style="display:grid;grid-template-columns:1fr 1fr;gap:2px 8px;font-size:10px;">
            <span>Samples (n):</span><strong style="text-align:right;">${d.n}</strong>
            <span>Median:</span><strong style="text-align:right;">${signed(d.median)}</strong>
            <span>Q1 (25%):</span><strong style="text-align:right;">${signed(d.q1)}</strong>
            <span>Q3 (75%):</span><strong style="text-align:right;">${signed(d.q3)}</strong>
            <span>IQR Spread:</span><strong style="text-align:right;">${num(d.iqr)}</strong>
            <span>Range:</span><strong style="text-align:right;">[${signed(d.min)}, ${signed(d.max)}]</strong>
            ${d.outliers.length ? `<span>Outliers:</span><strong style="text-align:right;color:#f59e0b;">${d.outliers.length} pt(s)</strong>` : ''}
          </div>
          ${!d.is_box_eligible ? '<div style="margin-top:4px;font-size:9px;color:#f59e0b;">Display policy: n &lt; 5 uses points and median; this is not a confidence threshold.</div>' : ''}
        `;
      } else {
        tooltip.style.display = 'none';
      }
    };

    canvas.onmouseleave = () => {
      tooltip.style.display = 'none';
    };
  }

  function winRateColour(rate) {
    const isLight = document.documentElement.getAttribute('data-theme') === 'light';
    const r = Math.max(0, Math.min(100, Number(rate) || 0));

    let rgb;
    if (isLight) {
      // Light Mode: 0% = Crimson Red [190, 24, 24], 50% = Off-White Slate [241, 245, 249], 100% = Royal Blue [29, 78, 216]
      if (r <= 50) {
        const t = r / 50;
        rgb = [
          Math.round(190 + (241 - 190) * t),
          Math.round(24 + (245 - 24) * t),
          Math.round(24 + (249 - 24) * t)
        ];
      } else {
        const t = (r - 50) / 50;
        rgb = [
          Math.round(241 + (29 - 241) * t),
          Math.round(245 + (78 - 245) * t),
          Math.round(249 + (216 - 249) * t)
        ];
      }
    } else {
      // Dark Mode: 0% = Deep Crimson [153, 27, 27], 50% = Slate Surface [30, 41, 59], 100% = Royal Blue [29, 78, 216]
      if (r <= 50) {
        const t = r / 50;
        rgb = [
          Math.round(153 + (30 - 153) * t),
          Math.round(27 + (41 - 27) * t),
          Math.round(27 + (59 - 27) * t)
        ];
      } else {
        const t = (r - 50) / 50;
        rgb = [
          Math.round(30 + (29 - 30) * t),
          Math.round(41 + (78 - 41) * t),
          Math.round(59 + (216 - 59) * t)
        ];
      }
    }

    const linear = rgb.map(v => {
      const s = v / 255;
      return s <= 0.04045 ? s / 12.92 : Math.pow((s + 0.055) / 1.055, 2.4);
    });
    const luminance = linear[0] * 0.2126 + linear[1] * 0.7152 + linear[2] * 0.0722;
    const isDarkBg = !isLight || luminance < 0.42;
    const textColor = isDarkBg ? '#ffffff' : '#0f172a';
    const subtextColor = isDarkBg ? 'rgba(255, 255, 255, 0.82)' : 'rgba(15, 23, 42, 0.75)';

    return `--win-bg:rgb(${rgb.join(',')});--win-text:${textColor};--win-subtext:${subtextColor};`;
  }

  const pairMetrics = {
    winrate: {title: 'Cheaper Win Rate', unit: '%', hint: 'Higher % / blue = row CP cheaper more often.', note: 'Session wins ÷ (wins + losses + ties) × 100. One outcome per shared RFQ; ties remain in the denominator.'},
    count: {title: 'Matched Quote Count', unit: 'RFQ × structure observations', hint: 'Darker blue = more matched quotes, not cheaper prices.', note: 'Common exact structures counted once per shared RFQ. Not messages, not both counterparties’ combined quote count.'},
    median: {title: 'Median Price Difference', unit: 'USD/bbl', hint: 'Negative / blue = row CP cheaper. Positive / red = more expensive.', note: 'Median of RFQ mean differences (A − B). Each eligible RFQ contributes once.'},
    mean: {title: 'Mean Price Difference', unit: 'USD/bbl', hint: 'Negative / blue = row CP cheaper. Positive / red = more expensive.', note: 'Average of RFQ mean differences (A − B). Equal weight per eligible RFQ, regardless of basket size.'}
  };
  function pairMetricValue(pair, mode) {
    if (!pair?.shared_sessions) return null;
    if (mode === 'count') return pair.matched_quote_count ?? (pair.structure_wins + pair.structure_losses + pair.structure_ties);
    if ((mode === 'median' || mode === 'mean') && pair.price_difference_convention !== 'A_MINUS_B') return null;
    if (mode === 'median') return pair.median_advantage;
    if (mode === 'mean') return pair.mean_advantage;
    return pair.win_rate_pct;
  }
  function pairMetricScale(pairwise, cps, mode) {
    const values = cps.flatMap(a => cps.filter(b => b !== a).map(b => pairMetricValue(pairwise[a]?.[b], mode))).filter(Number.isFinite);
    return mode === 'winrate' ? 100 : Math.max(mode === 'count' ? 1 : 0.001, ...values.map(Math.abs));
  }
  function pairMetricColour(value, mode, limit) {
    if (mode === 'winrate') return winRateColour(value);
    if (mode === 'count') return winRateColour(50 + 50 * value / limit);
    return winRateColour(Math.abs(value) <= 0.001 ? 50 : 50 - 50 * value / limit);
  }
  function pairMetricText(value, mode) {
    return mode === 'count' ? String(value) : mode === 'winrate' ? Number(value).toFixed(1) + '%' : signed(value);
  }
  function pairwiseTableHtml(pairwise, activeCps) {
    if (!pairwise || !activeCps?.length) return '<p class="td-empty">No pairwise comparison data available for selected scope.</p>';
    const mode = pairMetrics[activePairwiseMode] ? activePairwiseMode : 'winrate';
    const metric = pairMetrics[mode], cols = activeCps, limit = pairMetricScale(pairwise, cols, mode);
    const ticks = mode === 'winrate' ? ['0% · Rarely cheaper', '50%', '100% · More often cheaper']
      : mode === 'count' ? ['0 · No depth', 'Sample depth only', limit + ' observations']
      : [signed(-limit) + ' · A cheaper', '0 · Neutral / tie', signed(limit) + ' · A dearer'];
    const early = cols.some(a => cols.some(b => a !== b && pairwise[a]?.[b]?.shared_sessions > 0 && pairwise[a][b].shared_sessions < 5));
    const outdated = cols.some(a => cols.some(b => a !== b && pairwise[a]?.[b]?.shared_sessions > 0 && pairwise[a][b].price_difference_convention !== 'A_MINUS_B'));
    return `${outdated ? '<p class="deployment-warning" role="alert">Backend update required. Restart the application and refresh this page. Price differences are hidden until the server confirms A − B.</p>' : ''}<div class="pbi-win-legend" aria-label="${esc(metric.title)} colour scale">
      <div class="pbi-win-legend-main"><div class="pbi-win-legend-title-wrap">
        <strong>${esc(metric.title)} · ${esc(metric.unit)}</strong>
      </div><div class="pbi-win-scale-wrap"><div class="pbi-win-gradient ${mode === 'count' ? 'pbi-count-gradient' : mode === 'winrate' ? '' : 'pbi-price-difference-gradient'}" aria-hidden="true"></div>
        <div class="pbi-win-ticks">${ticks.map(t => `<span>${esc(t)}</span>`).join('')}</div></div></div>
      <div class="pbi-pairwise-guide"><p>Read across: left CP (A) vs top CP (B). ${esc(metric.hint)}</p>
        <div class="pbi-pairwise-notes"><span>Indicative prices · Quote times may differ · Select a cell for details</span>
          ${early ? '<span class="pbi-badge pbi-pairwise-early" title="Some pairs have fewer than 5 shared RFQs. Descriptive evidence only.">Early sample (&lt;5 RFQs)</span>' : ''}
          <details class="pbi-pairwise-help"><summary>How to read</summary><div>
            <p>${esc(metric.note)}</p>
            <p>Compare only matching structures within the same RFQ. Price difference = A − B; negative means A is cheaper. A is the left CP; B is the top CP.</p>
            <p>— means no overlap; the diagonal compares a CP with itself and is not evaluated. Click a populated cell or focus it and press Enter for prices, sample depth and timing.</p>
            <p>Indicative quotes are not simultaneous executable prices. Values display rounded prices; calculations keep full precision. Price differences within ±0.001 USD/bbl use a neutral colour. Small samples are descriptive evidence only.</p>
          </div></details>
        </div>
      </div>
    </div><div class="pbi-table-wrap pbi-pairwise-wrap" tabindex="0" role="region" aria-label="Scrollable pairwise matrix">
      <table class="pbi-pairwise-table"><thead><tr><th class="pbi-th-sticky" scope="col">Row (A) ↓ / Col (B) →</th>${cols.map(cp => `<th scope="col">${cpLabel(cp)}</th>`).join('')}</tr></thead><tbody>
      ${cols.map(a => `<tr><th class="pbi-th-sticky" scope="row">${cpLabel(a)}</th>${cols.map(b => {
        if (a === b) return '<td class="pbi-matrix-cell pbi-cell--diagonal" title="Not compared: same counterparty">—</td>';
        const pair = pairwise[a]?.[b], value = pairMetricValue(pair, mode);
        if (!Number.isFinite(value)) return `<td class="pbi-matrix-cell pbi-cell--empty" title="${pair?.shared_sessions ? 'Price difference unavailable: backend update required' : 'No common exact structure within a shared RFQ'}">—</td>`;
        const text = pairMetricText(value, mode);
        const title = `${a} versus ${b}: ${metric.title} ${text} ${metric.unit}; ${pair.shared_sessions} shared RFQs; ${pair.matched_quote_count ?? pair.structure_wins + pair.structure_losses + pair.structure_ties} matched structure comparisons. ${pair.shared_sessions < 5 ? 'Early sample. ' : ''}Open quote evidence.`;
        return `<td class="pbi-matrix-cell pbi-win-heat" style="${pairMetricColour(value, mode, limit)}" title="${esc(title)}"><button type="button" class="pbi-pair-detail" data-pair-a="${esc(a)}" data-pair-b="${esc(b)}" aria-label="${esc(title)}"><span class="pbi-matrix-win-val">${esc(text)}</span></button></td>`;
      }).join('')}</tr>`).join('')}</tbody></table></div>`;
  }

  function pairwiseEvidenceHtml(pair, a, b) {
    const heading = `<div class="pbi-evidence-heading"><div><h3>${esc(a)} vs ${esc(b)}</h3><span>Quote evidence · ${pair.shared_sessions} shared RFQ${pair.shared_sessions === 1 ? '' : 's'}</span></div></div>`;
    if (pair.price_difference_convention !== 'A_MINUS_B') return heading + '<p class="deployment-warning" role="alert">Backend update required. Restart the application and refresh this page before viewing price evidence.</p>';
    const evidence = [...(pair.evidence || [])].sort((x, y) => String(x.session_id).localeCompare(String(y.session_id)));
    const finiteTime = value => value != null && String(value).trim() !== '' && Number.isFinite(Number(value));
    const timingReady = pair.quote_time_difference_convention === 'A_MINUS_B';
    const hasTiming = evidence.some(r => finiteTime(r.quote_time_difference_seconds) || finiteTime(r.time_gap_seconds));
    const quoteTimingText = value => {
      // Do not interpret an older server's B - A timing field as A - B.
      if (!timingReady || !finiteTime(value)) return '—';
      const seconds = Number(value);
      // Opposite per-structure gaps can cancel; zero does not imply that
      // every quote arrived simultaneously.
      if (seconds === 0) return 'No average timing difference';
      const duration = Math.abs(seconds) < 1 ? 'less than 1s' : formatGapMinSec(Math.abs(seconds));
      return `${a} quoted ${duration} ${seconds > 0 ? 'later' : 'earlier'} on average`;
    };
    const columns = hasTiming ? 5 : 4;
    const count = pair.matched_quote_count ?? (pair.structure_wins + pair.structure_losses + pair.structure_ties);
    const finitePrice = value => value != null && String(value).trim() !== '' && Number.isFinite(Number(value));
    const differenceText = value => finitePrice(value) ? signed(value) : '—';
    const differenceAttributes = value => {
      const tone = !finitePrice(value) ? 'unavailable' : Number(value) < -0.001 ? 'cheaper' : Number(value) > 0.001 ? 'dearer' : 'tie';
      const state = tone === 'cheaper' ? `${a} is cheaper than ${b}` : tone === 'dearer' ? `${a} is more expensive than ${b}`
        : tone === 'tie' ? `${a} and ${b} are within 0.001 USD/bbl` : `Price difference between ${a} and ${b} is unavailable`;
      const label = `${a} − ${b}: ${finitePrice(value) ? signed(value) : 'Unavailable'} USD/bbl; ${state}`;
      return `class="pbi-price-difference" data-tone="${tone}" title="${esc(label)}" aria-label="${esc(label)}"`;
    };
    const quoteValue = (cp, value, tone, peer) => {
      const state = tone === 'cheaper' ? `${cp} has a lower premium than ${peer}` : tone === 'dearer' ? `${cp} has a higher premium than ${peer}`
        : tone === 'tie' ? `${cp} and ${peer} are within 0.001 USD/bbl` : 'Comparison unavailable';
      const label = `${cp}: ${finitePrice(value?.premium) ? num(value.premium) + ' USD/bbl' : 'Price unavailable in USD/bbl'}; ${state}`;
      return `<div class="pbi-quote-cp"><strong>${esc(cp)}</strong><span class="pbi-quote-price"${tone ? ` data-tone="${tone}"` : ''} title="${esc(label)}" aria-label="${esc(label)}">${finitePrice(value?.premium) ? num(value.premium) + ' USD/bbl' : 'Price unavailable'}</span>
        ${value?.rfq_t ? `<span>RFQ.T: ${esc(RFQDates.dateTime(value.rfq_t))}</span>` : ''}
        ${value?.quoted_at ? `<span>RFQ.A: ${esc(RFQDates.dateTime(value.quoted_at))}</span>` : '<span class="pbi-evidence-unavailable">Quote time unavailable</span>'}
        </div>`;
    };
    const rows = evidence.map(r => {
      const structures = r.structure_labels || r.structure_keys || [];
      const groups = r.structure_details?.length ? RFQStructureSorting.groupPairwiseEvidenceDetails(r.structure_details)
        : RFQStructureSorting.groupPairwiseEvidenceLabels(structures);
      const structureRows = groups.map(group => `<div class="pbi-evidence-tenor-row" title="${esc(group.title || '')}"><strong>${esc(group.heading)}${group.quantity ? `<small class="pbi-evidence-quantity">${esc(group.quantity)}</small>` : ''}</strong><span class="pbi-evidence-strikes">${group.details.map(detail => `<span class="pbi-evidence-tag">${esc(detail)}</span>`).join('')}</span></div>`).join('');
      const quotes = [...(r.matched_quotes || [])].sort((x, y) => RFQStructureSorting.compareTenors(String(x.label).split(' · ')[0], String(y.label).split(' · ')[0]) || String(x.label).localeCompare(String(y.label), undefined, {numeric: true}));
      const hasPrices = quotes.some(q => q.a?.premium != null || q.b?.premium != null);
      const terms = quotes.flatMap(q => [q.a, q.b]).find(value => value?.rfq_t);
      const blast = terms ? (String(terms.rfq_t).includes('T') ? RFQDates.dateTime(terms.rfq_t) : (terms.date ? RFQDates.date(terms.date) + ' ' : '') + terms.rfq_t + ' MYT') : null;
      const timing = timingReady && finiteTime(r.quote_time_difference_seconds) ? `<p class="pbi-evidence-note">Timed structures: ${r.timestamp_coverage?.matched ?? '—'} / ${r.shared_count ?? r.timestamp_coverage?.total ?? '—'} · Largest arrival gap: ${formatGapMinSec(r.max_abs_gap_seconds)}. Timing is an average over matched structures; individual quote orders may differ.</p>` : '<p class="pbi-evidence-note">No matched arrival gap: both counterparties’ quote times and the updated timing formula are required.</p>';
      const details = hasPrices ? `<details class="pbi-quote-observations"><summary>View prices &amp; quote times · ${esc(RFQDates.sessionId(r.session_id))}</summary>
        ${blast ? `<p class="pbi-evidence-note">RFQ.T: ${esc(blast)}</p>` : ''}${timing}
        <div class="pbi-quote-grid">${quotes.map(q => {
          // Use the backend's exact Decimal difference. Subtracting JavaScript
          // floats again can turn a 0.001 boundary tie into a coloured win/loss.
          const comparable = finitePrice(q.a?.premium) && finitePrice(q.b?.premium) && finitePrice(q.advantage);
          const difference = comparable ? Number(q.advantage) : null;
          const aTone = !comparable ? null : difference < -0.001 ? 'cheaper' : difference > 0.001 ? 'dearer' : 'tie';
          const bTone = aTone === 'cheaper' ? 'dearer' : aTone === 'dearer' ? 'cheaper' : aTone;
          return `<article class="pbi-quote-observation"><header><strong class="pbi-quote-structure">${esc(q.label)}</strong><span ${differenceAttributes(q.advantage)}>A − B: ${differenceText(q.advantage)} USD/bbl</span></header><div class="pbi-quote-cps">${quoteValue(a, q.a, aTone, b)}${quoteValue(b, q.b, bTone, a)}</div></article>`;
        }).join('')}</div></details>`
        : '<p class="pbi-evidence-note">Underlying prices were not supplied by this server. Refresh after restarting the updated backend.</p>';
      return `<tr><td data-label="RFQ session">${esc(RFQDates.sessionId(r.session_id))}</td><td data-label="Common structures"><div class="pbi-evidence-structures">${structureRows || '—'}</div></td><td data-label="Matched quotes">${r.shared_count ?? '—'}</td><td data-label="Price difference: A − B"><span ${differenceAttributes(r.advantage)}>${differenceText(r.advantage)}</span></td>${hasTiming ? `<td data-label="Quote timing">${esc(quoteTimingText(r.quote_time_difference_seconds))}</td>` : ''}</tr>
        <tr class="pbi-evidence-detail-row"><td colspan="${columns}">${details}</td></tr>`;
    }).join('');
    return `${heading}<div class="pbi-evidence-summary"><div><span>Session results</span><strong>${pair.wins} won · ${pair.losses} lost · ${pair.ties} tied</strong></div>
      <div><span>Matched quote count</span><strong>${count} RFQ × structures</strong></div><div><span>Median price difference</span><strong ${differenceAttributes(pair.median_advantage)}>${differenceText(pair.median_advantage)} USD/bbl</strong></div><div><span>Mean price difference</span><strong ${differenceAttributes(pair.mean_advantage)}>${differenceText(pair.mean_advantage)} USD/bbl</strong></div></div>
      <p class="pbi-evidence-note">A = ${esc(a)}; B = ${esc(b)}. Negative = A cheaper; positive = A more expensive. Indicative quotes; times may differ.${pair.shared_sessions < 5 ? ' Early sample: fewer than 5 shared RFQs.' : ''}</p>
      <details class="pbi-evidence-counts"><summary>Structure results</summary>${pair.structure_wins ?? '—'} won · ${pair.structure_losses ?? '—'} lost · ${pair.structure_ties ?? '—'} tied. RFQ × structure observations, not independent samples.</details>
      ${hasTiming && !timingReady ? '<p class="deployment-warning" role="alert">Quote timing unavailable. Restart the updated application and refresh this page; the server must confirm A − B. Recorded prices and quote times remain available.</p>' : ''}
      ${!hasTiming && evidence.length ? '<p class="pbi-evidence-note">Matched quote times are unavailable. Quote timing column is omitted.</p>' : ''}
      ${evidence.length ? `<div class="pbi-table-wrap pbi-evidence-wrap"><table class="pbi-table pbi-evidence-table${hasTiming ? ' pbi-evidence-table--timed' : ''}"><thead><tr><th>RFQ session (DDMMYYYY-NN)</th><th>Common structures</th><th>Matched quotes</th><th title="Mean premium difference over common exact structures. Negative means A is cheaper.">Price difference: A − B (USD/bbl)</th>${hasTiming ? '<th title="Mean quote time difference relative to B, over matched structures with both timestamps. A − B; positive means A later, negative means A earlier. Individual quote orders may differ.">Quote timing</th>' : ''}</tr></thead><tbody>${rows}</tbody></table></div>` : '<p class="pbi-evidence-note">Session details unavailable from this server. Restart the updated application.</p>'}`;
  }

  function reconciliation(data) {
    updateMetricAvailability(data, 'history');
    destroy();
    const rows = Array.isArray(data.rows) ? data.rows : [];
    const records = Array.isArray(data.records) ? data.records : [];
    const price = value => esc(num(value, 2));
    const delta = value => esc(signed(value, 2));
    const stamp = value => esc(RFQDates.dateTime(value, '—'));
    const metricClass = metric => activeMetric === metric ? ' class="td-reconcile-metric"' : '';
    const evidence = record => `<details class="td-reconcile-disclosure"><summary>Benchmark &amp; provenance</summary>
      <dl class="td-reconcile-evidence">
        <div><dt>BBG premium (USD/bbl)</dt><dd>${price(record.bbg_premium)}</dd></div>
        <div><dt>BBG swap (USD/bbl)</dt><dd>${price(record.bbg_swap)}</dd></div>
        <div><dt>Valuation at</dt><dd>${stamp(record.valuation_at)}</dd></div>
        <div><dt>Mandate premium (USD/bbl)</dt><dd>${price(record.mandate_premium)}</dd></div>
        <div><dt>Δ vs mandate (USD/bbl)</dt><dd>${delta(record.delta_vs_mandate)}</dd></div>
        <div><dt>Elasticity (recorded)</dt><dd>${price(record.elasticity)}</dd></div>
        <div><dt>Clip / dealer</dt><dd>${esc(record.clip)} / ${esc(record.dealer)}</dd></div>
        <div><dt>Workbook row</dt><dd>${esc(record.workbook_row)}</dd></div>
      </dl></details>`;
    el('tdResults').innerHTML = `<div class="td-reconcile-view">
      <div class="td-reconcile-warning" role="note"><strong>Excel reconciliation only</strong><p>${esc(RECONCILIATION_WARNING)}</p></div>
      <article class="pbi-card pbi-matrix-card">
        <div class="pbi-visual-header td-reconcile-header"><div><h3 class="pbi-visual-title">Workbook reconciliation · CP summary</h3>
          <span class="pbi-visual-sub">Quote-weighted means · prices in USD/bbl · mean response in seconds / minutes</span></div>
          <div class="pbi-visual-actions"><button id="tdReconcileExport" class="btn btn-xs pbi-action-btn" type="button">Export CSV</button>
            <button id="tdReconcileMethod" class="btn btn-xs pbi-action-btn" type="button">Method &amp; source</button></div></div>
        <p class="pbi-method-note td-reconcile-source-note">${esc(data.source_file)} · ${esc(data.sheet)} · ${esc(data.record_count)} records · ${esc(data.rfqs)} RFQs · ${esc(data.order_basis_records)} unverified Order-basis records</p>
        <div class="pbi-table-wrap td-reconcile-table-wrap" role="region" tabindex="0" aria-label="Reconciliation CP summary; scroll for all columns">
          <table class="pbi-table td-reconcile-summary"><thead><tr><th scope="col">CP</th><th scope="col" title="Excel RANK: lowest mean difference versus best ranks first; ties share rank">Rank vs Best</th><th scope="col">Quote count</th><th scope="col">Best count</th>
            <th scope="col"${metricClass('bbg')}>Mean Δ vs BBG</th><th scope="col"${metricClass('best')}>Mean Δ vs Best</th><th scope="col">Mean response</th></tr></thead>
            <tbody>${rows.map(row => `<tr data-cp="${esc(row.cp)}"><th scope="row" class="pbi-cp-cell">${cpLabel(row.cp)}</th>
              <td>${esc(row.rank_vs_best)}</td><td>${esc(row.quote_count)}</td><td>${esc(row.best_quote_count)}</td><td${metricClass('bbg')}>${delta(row.mean_vs_bbg)}</td>
              <td${metricClass('best')}>${delta(row.mean_vs_best)}</td><td>${esc(formatGapMinSec(row.mean_response_seconds))}</td></tr>`).join('')}</tbody></table>
          ${rows.length ? '' : '<p class="td-reconcile-state">No CP summary for this source and the selected dates, RFQ round and CP filter.</p>'}</div>
      </article>
      <article class="pbi-card pbi-matrix-card"><div class="pbi-visual-header"><div><h3 class="pbi-visual-title">Recorded workbook quotes</h3>
        <span class="pbi-visual-sub">All source structures · prices in USD/bbl · session date kept separately from actual RFQ.T / RFQ.A dates</span></div></div>
        <div class="pbi-table-wrap td-reconcile-table-wrap" role="region" tabindex="0" aria-label="Recorded workbook quotes; scroll for all columns">
          <table class="pbi-table td-reconcile-records"><thead><tr><th scope="col">RFQ / session date</th><th scope="col">Tenor / strikes / product</th><th scope="col">Size (bbl/month)</th>
            <th scope="col">CP</th><th scope="col">Type / review status</th><th scope="col">Initial</th><th scope="col">Final</th>
            <th scope="col"${metricClass('bbg')}>Δ vs BBG</th><th scope="col"${metricClass('best')}>Δ vs Best</th><th scope="col">Swap ref</th>
            <th scope="col">RFQ.T · actual date</th><th scope="col">RFQ.A · actual date</th><th scope="col">Response</th><th scope="col">Details</th></tr></thead>
          <tbody>${records.map(record => {
            const order = String(record.quote_type || '').trim().toLowerCase() === 'order';
            const strikes = Array.isArray(record.strikes) ? record.strikes.join(' / ') : record.strikes;
            const product = record.product === 'BRENT_APO_PUT' ? 'Buy put' : record.product === 'BRENT_APO_PUT_SPREAD' ? 'Put spread' : record.product;
            return `<tr data-cp="${esc(record.cp)}"><th scope="row" class="td-reconcile-text">${esc(RFQDates.sessionId(record.session_id))}<span class="td-reconcile-secondary">${esc(formatDate(record.date))}</span></th>
              <td class="td-reconcile-text">${esc(record.tenor)}<span class="td-reconcile-secondary">${esc(strikes)} · ${esc(product)}</span></td><td>${esc(record.quantity)}</td>
              <td class="pbi-cp-cell">${cpLabel(record.cp)}</td><td class="td-reconcile-text"><span>${esc(record.quote_type)}</span>
                <span class="td-reconcile-status${order ? ' td-reconcile-status--unverified' : ''}">${esc(record.review_status || 'Not recorded')}</span>
                ${order ? '<span class="td-reconcile-secondary">Unverified Order-basis record</span>' : ''}</td>
              <td>${price(record.premium_initial)}</td><td>${price(record.premium_final)}</td><td${metricClass('bbg')}>${delta(record.delta_vs_bbg)}</td>
              <td${metricClass('best')}>${delta(record.delta_vs_best)}</td><td>${price(record.swap_ref)}</td>
              <td class="td-reconcile-timestamp">${stamp(record.requested_at)}</td><td class="td-reconcile-timestamp">${stamp(record.quoted_at)}</td>
              <td>${esc(formatGapMinSec(record.response_seconds))}</td><td class="td-reconcile-text">${evidence(record)}</td></tr>`;
          }).join('')}</tbody></table>
          ${records.length ? '' : '<p class="td-reconcile-state">No workbook records match the selected dates, RFQ round and CP filter.</p>'}</div>
      </article></div>`;
    el('tdReconcileExport').addEventListener('click', exportVisibleCsv);
    el('tdReconcileMethod').addEventListener('click', () => { el('tdMethodModal').style.display = 'flex'; });
    bindTableEvents();
  }

  function historical(data) {
    updateMetricAvailability(data, 'history');
    destroy();
    let isBestMetric = activeMetric === 'best';
    let isPremiumMetric = activeMetric === 'premium';
    const quotedObservations=data.observations.filter(r=>r.source==='Quoted');
    const premiumAllowed = !isPremiumMetric || data.premium_comparable === true;
    const observations = premiumAllowed ? data.observations.filter(r=>metricValue(r, activeMetric) !== null) : [];
    const matched = premiumAllowed ? data.rows.filter(r=>metricValue(r, activeMetric, true) !== null) : [];
    const sampleCount = r => metricSamples(r, activeMetric);
    const pairwiseView = activeHistorySubView === 'pairwise';
    const matchedComparisons = Object.entries(data.pairwise || {}).reduce((total, [a, peers]) =>
      total + Object.entries(peers).reduce((n, [b, pair]) => n + (a < b ? Number(pair.matched_quote_count || 0) : 0), 0), 0);
    const urlParams = readUrlParams();
    let activeCps = new Set(urlParams.cps && urlParams.cps.length ? urlParams.cps : matched.slice(0,4).map(r=>r.cp));

    // Use the classification carried by this historical result. Reading via
    // lastData here is unsafe during the first render because lastData is only
    // the previously completed response (or null while loading).
    const isdaMatched = matched.filter(r => r.isda_category === 'ISDA');
    const nonIsdaMatched = matched.filter(r => r.isda_category === 'Non-ISDA');

    const cpColorMap = {};
    matched.forEach(r => {
      cpColorMap[r.cp] = cpColor(r.cp);
    });

    const metricTitle = isPremiumMetric ? 'Mean Direct Quoted Premium (USD/bbl)' : isBestMetric ? 'Mean Δ vs Best (USD/bbl)' : 'Mean Δ vs BBG (USD/bbl)';
    const metricSub = isPremiumMetric ? 'Direct imported premiums · Bar colours identify counterparties' : isBestMetric ? 'Distance from lowest comparable quote in session · 0.00 = Lowest comparable quote · Bar colours identify counterparties' : 'Each RFQ has equal weight · Sample count indicated · Bar colours identify counterparties';
    const metricColHeader = isPremiumMetric ? 'Mean Premium' : isBestMetric ? 'Mean Δ vs Best' : 'Mean Δ vs BBG';
    const obsColHeader = isPremiumMetric ? 'Quoted Premium (USD/bbl)' : isBestMetric ? 'Δ vs Best (USD/bbl)' : 'Δ vs BBG (USD/bbl)';
    const trendTitle = isPremiumMetric ? 'Direct Premium Trend by RFQ' : isBestMetric ? 'Δ vs Best by RFQ' : 'Δ vs BBG by RFQ';
    const trendSub = isPremiumMetric ? 'Imported direct prices · CP colours remain stable across views' : isBestMetric ? 'Dashed line is Lowest comparable quote (0.00) · Multi-line indicator filter on right' : 'Dashed line is BBG (0.00) · Multi-line indicator filter on right';
    const baselineLabel = isPremiumMetric ? null : isBestMetric ? 'Lowest comparable quote baseline (0.00)' : 'Bloomberg reference (0.00)';

    const sortedRows = !premiumAllowed ? [] : isPremiumMetric
      ? [...data.rows].sort((a,b) => (a.mean_premium ?? 999999) - (b.mean_premium ?? 999999))
      : isBestMetric
      ? [...data.rows].sort((a,b) => (a.delta_best ?? 999) - (b.delta_best ?? 999))
      : data.rows;
    const sortedMatched = isPremiumMetric
      ? [...matched].sort((a,b) => a.mean_premium - b.mean_premium)
      : isBestMetric
      ? [...matched].sort((a,b) => (a.delta_best ?? 999) - (b.delta_best ?? 999))
      : matched;

    const rankingsViewHtml = `
      <!-- Block 1: Bar Chart (Left) + Breakdown Table (Right) -->
      <div class="pbi-history-pair pbi-history-pair--overall">
        <article class="pbi-card pbi-visual-card">
          <div class="pbi-visual-header">
            <div>
              <h3 class="pbi-visual-title">${metricTitle}</h3>
              <span class="pbi-visual-sub">${metricSub}${data.rfqs < 5 ? ' · Early sample (&lt;5 RFQs); descriptive observations only' : ''}</span>
            </div>
          </div>
          <div class="pbi-chart-container" style="height: 390px;">
            <canvas id="tdPrices" role="img" aria-label="${metricTitle}"></canvas>
          </div>
        </article>

        <article class="pbi-card pbi-matrix-card">
          <div class="pbi-visual-header">
            <div>
              <h3 class="pbi-visual-title">Historical Counterparty Performance Breakdown</h3>
              <span class="pbi-visual-sub">Response time from RFQ blast · P90: 90th percentile (nearest-rank)</span>
            </div>
          </div>
          <div class="pbi-table-wrap" style="max-height: 390px;">
            <table class="pbi-table">
              <thead>
                <tr>
                  <th>Counterparty</th>
                  <th>Class</th>
                  <th>${metricColHeader}</th>
                  <th title="RFQs eligible for the selected price metric / RFQs in scope">Eligible RFQs</th>
                  <th>Median response (min)</th>
                  <th>P90 response (min)</th>
                </tr>
              </thead>
              <tbody>
                ${sortedRows.map(r=>{
                  let pill = '—';
                  if (isPremiumMetric) {
                    if (r.mean_premium != null) pill = `<span class="pbi-pill pbi-premium-value">${num(r.mean_premium)}</span>`;
                  } else if (isBestMetric) {
                    if (r.delta_best != null) {
                      const isWin = r.delta_best <= 0.0001;
                      const isTight = r.delta_best <= 0.02;
                      const cls = isWin ? 'pbi-delta--best-win' : (isTight ? 'pbi-delta--tight' : 'pbi-delta--worse');
                      pill = `<span class="pbi-pill ${cls}">${isWin ? '0.00 (Best)' : `+${num(r.delta_best)}`}</span>`;
                    }
                  } else {
                    if (r.delta != null) {
                      const cls = r.delta < 0 ? 'pbi-delta--better' : 'pbi-delta--worse';
                      pill = `<span class="pbi-pill ${cls}">${signed(r.delta)}</span>`;
                    }
                  }
                  return `<tr data-cp="${esc(r.cp)}">
                    <th scope="row" class="pbi-cp-cell">${cpLabel(r.cp)}</th>
                    <td>${isdaBadge(r.cp, false, r.isda_category)}</td>
                    <td>${pill}</td>
                    <td><strong>${sampleCount(r)}</strong> / ${data.rfqs}</td>
                    <td>${minutes(r.median_seconds)}</td>
                    <td>${minutes(r.p90_seconds)}</td>
                  </tr>`;
                }).join('')}
              </tbody>
            </table>
          </div>
        </article>
      </div>

      <!-- Block 2: Δ vs BBG by RFQ Multi-Line Chart (Left) + Observation Points Table (Right) -->
      <div class="pbi-history-pair pbi-history-pair--trend">
        <article class="pbi-card pbi-visual-card pbi-trend-card">
          <div class="pbi-visual-header">
            <div>
              <h3 class="pbi-visual-title">${trendTitle}</h3>
              <span class="pbi-visual-sub">${trendSub}</span>
            </div>
          </div>
          <div class="pbi-trend-container">
            <div class="pbi-chart-container pbi-chart-container--trend">
              <canvas id="tdTrend" role="img" aria-label="${trendTitle}"></canvas>
            </div>
            <div class="pbi-trend-filter-rail">
              <div class="pbi-rail-header">
                <div class="pbi-rail-header-top">
                  <span class="pbi-rail-title">Counterparties</span>
                  <span class="pbi-badge" id="tdTrendActiveBadge">${activeCps.size} / ${matched.length} Active</span>
                </div>
                <div class="pbi-rail-category-bar">
                  <button type="button" class="pbi-rail-cat-btn" data-cat="all" id="tdCatBtnAll" title="Show all counterparties">All (${matched.length})</button>
                  <button type="button" class="pbi-rail-cat-btn" data-cat="isda" id="tdCatBtnIsda" title="Filter ISDA counterparties only">ISDA (${isdaMatched.length})</button>
                  <button type="button" class="pbi-rail-cat-btn" data-cat="non-isda" id="tdCatBtnNonIsda" title="Filter Non-ISDA counterparties only">Non-ISDA (${nonIsdaMatched.length})</button>
                </div>
              </div>
              <div class="pbi-rail-list" id="tdTrendRailList"></div>
            </div>
          </div>
        </article>

        <article class="pbi-card pbi-matrix-card">
          <div class="pbi-visual-header">
            <div>
              <h3 class="pbi-visual-title">Trend Observation Points</h3>
              <span class="pbi-visual-sub">Observation points for active counterparties</span>
            </div>
          </div>
          <div id="tdObservations" class="pbi-table-wrap" style="max-height: 290px;"></div>
        </article>
      </div>
    `;

    const distributionViewHtml = `
      <div class="pbi-distribution-layout">
        <article class="pbi-card pbi-visual-card">
          <div class="pbi-visual-header">
            <div>
              <h3 class="pbi-visual-title">Quote distribution · ${obsColHeader}</h3>
              <span class="pbi-visual-sub">${data.structure_schema_version === 2 ? 'Min · Q1 · Median · Q3 · Max. Each point is one CP’s RFQ mean across eligible structures; coverage may differ. Box: middle 50%; whiskers: observed RFQ means within 1.5 IQR.' : 'Min · Q1 · Median · Q3 · Max. Box: middle 50%; whiskers: observed values within 1.5 IQR. Points show individual observations.'}</span>
            </div>
            <div class="pbi-visual-actions">
              <span class="pbi-badge">USD/bbl · Linear quartiles</span>
            </div>
          </div>
          <div class="pbi-chart-container" style="height: 400px; position: relative;">
            <canvas id="tdBoxPlot" role="img" aria-label="Quote distribution in USD per barrel. Numeric summary follows in the table."></canvas>
          </div>
        </article>

        <article class="pbi-card pbi-matrix-card">
          <div class="pbi-visual-header">
            <div>
              <h3 class="pbi-visual-title">Five-Number Summary &amp; Outlier Breakdown</h3>
              <span class="pbi-visual-sub">Distribution metrics for all active counterparties</span>
            </div>
          </div>
          <div class="pbi-table-wrap" style="max-height: 400px;">
            <table class="pbi-table">
              <thead>
                <tr>
                  <th>Counterparty</th>
                  <th>Class</th>
                  <th>Obs (n)</th>
                  <th>Mode</th>
                  <th>Min</th>
                  <th>Q1</th>
                  <th>Median</th>
                  <th>Q3</th>
                  <th>Max</th>
                  <th>IQR</th>
                  <th>Outliers</th>
                </tr>
              </thead>
              <tbody>
                ${sortedRows.map(r => {
                  const dist = isPremiumMetric ? r.distribution_premium : (isBestMetric ? r.distribution_best : r.distribution_bbg);
                  if (!dist) {
                    return `<tr>
                      <th scope="row" class="pbi-cp-cell">${cpLabel(r.cp)}</th>
                      <td>${isdaBadge(r.cp, false, r.isda_category)}</td>
                      <td colspan="9" style="color:var(--text-muted);text-align:center;">No direct observations in scope</td>
                    </tr>`;
                  }
                  const isEligible = dist.is_box_eligible;
                  const modePill = isEligible
                    ? '<span class="pbi-pill pbi-isda--yes">Box Plot</span>'
                    : '<span class="pbi-pill pbi-delta--tight" title="Sample size n < 5; rendered as strip plot to prevent misleading quartile interpretation">Strip Plot (n&lt;5)</span>';
                  const medPill = isPremiumMetric
                    ? `<span class="pbi-pill pbi-premium-value">${num(dist.median)}</span>`
                    : `<span class="pbi-pill ${deltaClass(dist.median, activeMetric)}">${signed(dist.median)}</span>`;
                  return `<tr data-cp="${esc(r.cp)}">
                    <th scope="row" class="pbi-cp-cell">${cpLabel(r.cp)}</th>
                    <td>${isdaBadge(r.cp, false, r.isda_category)}</td>
                    <td><strong>${dist.n}</strong></td>
                    <td>${modePill}</td>
                    <td>${signed(dist.min)}</td>
                    <td>${signed(dist.q1)}</td>
                    <td>${medPill}</td>
                    <td>${signed(dist.q3)}</td>
                    <td>${signed(dist.max)}</td>
                    <td>${num(dist.iqr)}</td>
                    <td>${dist.outliers.length ? `<span class="pbi-pill pbi-delta--worse">${dist.outliers.length}</span>` : '0'}</td>
                  </tr>`;
                }).join('')}
              </tbody>
            </table>
          </div>
        </article>
      </div>
    `;

    const panelCps = data.active_pairwise_cps || sortedMatched.map(r=>r.cp);
    const activeCpsList = panelCps; // Server already applied the master counterparty scope.

    const metric = pairMetrics[activePairwiseMode] || pairMetrics.winrate;
    const metricCardHtml = `<article class="pbi-card pbi-matrix-card" aria-label="${esc(metric.title)}">
      ${pairwiseTableHtml(data.pairwise, activeCpsList)}</article>`;

    const pairwiseViewHtml = `
      <div class="pbi-pairwise-toolbar">
        <div class="pbi-pairwise-mode-selector" role="group" aria-label="Matrix Display Mode">
          ${Object.entries(pairMetrics).map(([key, value]) => `<button type="button" class="pbi-mode-btn ${activePairwiseMode === key ? 'is-active' : ''}" data-pwmode="${key}" aria-pressed="${activePairwiseMode === key}">${esc(value.title)}</button>`).join('')}
        </div>
        <div class="pbi-pairwise-toolbar-right">
          <span class="pbi-badge">${activeCpsList.length} CPs with quotes · Includes CPs with no overlap</span>
        </div>
      </div>

      <div class="pbi-pairwise-grid">
${metricCardHtml}
      </div>
      <section id="tdPairEvidence" class="pbi-card pbi-pair-evidence" tabindex="-1" aria-live="polite">
        <div class="pbi-evidence-placeholder">
          <span class="pbi-evidence-placeholder-icon">🔎</span>
          <div>
            <strong>Quote Evidence Inspector</strong>
            <p>Select any populated comparison cell in the matrix above to view detailed session-by-session price differences and arrival time gaps.</p>
          </div>
        </div>
      </section>
    `;

    el('tdResults').innerHTML=`
      ${printHeaderHtml(window.TreasuryDashboard.session, data, `Historical Performance · ${scopeCaption(data)}`)}

      <div class="pbi-kpi-row">
        ${card('RFQs in Scope', data.rfqs, data.structure_schema_version === 2 ? 'Selected Flexible structure scope' : 'Selected Standard / ATM tenor and width', 'cyan')}
        ${pairwiseView ? card('Pairwise structure comparisons', matchedComparisons.toLocaleString('en-US'), 'Each CP pair counted once per shared structure per RFQ. Not quote or trade count.', 'blue') : isPremiumMetric
          ? card('Direct Premium Observations', observations.length, 'Imported direct prices', 'blue')
          : card('Compared Observations', observations.length, 'Valid panel quotes', 'blue')}
        ${card(isPremiumMetric?'Quoted Counterparties':'Compared Counterparties', pairwiseView ? activeCpsList.length : matched.length, pairwiseView ? 'CPs with approved prices; overlap may differ' : 'At least 1 eligible observation', 'indigo')}
        ${card('Historical averaging', 'Equal per RFQ', 'Each eligible RFQ counts once per CP', 'amber')}
      </div>
      ${!pairwiseView && !observations.length ? `<div class="deployment-warning" role="status"><span>${quotedObservations.length ? `<strong>${quotedObservations.length} quoted CP/RFQ records are available</strong>, but none are eligible for ${isBestMetric ? 'peer' : 'Bloomberg'} comparison.` : 'No eligible price observations are available.'}</span></div>` : ''}

      <!-- Sub-view Navigation Bar -->
      <div class="pbi-subview-bar" role="group" aria-label="Historical Views">
        <button type="button" class="pbi-subview-btn ${activeHistorySubView === 'rankings' ? 'is-active' : ''}" data-subview="rankings">
          <span>📊</span> <span>Overview &amp; Rankings</span>
        </button>
        <button type="button" class="pbi-subview-btn ${activeHistorySubView === 'distribution' ? 'is-active' : ''}" data-subview="distribution">
          <span>📦</span> <span>Quote Distribution (Box Plot)</span>
        </button>
        <button type="button" class="pbi-subview-btn ${activeHistorySubView === 'pairwise' ? 'is-active' : ''}" data-subview="pairwise">
          <span>⚔️</span> <span>Head-to-Head Pairwise Matrix</span>
        </button>
      </div>

      ${activeHistorySubView === 'rankings' ? rankingsViewHtml : activeHistorySubView === 'distribution' ? distributionViewHtml : pairwiseViewHtml}

      ${signoffHtml()}
    `;
    el('tdResults').querySelectorAll('[data-subview], [data-pwmode]').forEach(btn => {
      btn.setAttribute('aria-pressed', String(btn.classList.contains('is-active')));
    });
    el('tdResults').querySelectorAll('.pbi-subview-btn').forEach(btn => {
      btn.addEventListener('click', () => {
        const sub = btn.dataset.subview;
        if (sub && sub !== activeHistorySubView) {
          activeHistorySubView = sub;
          historical(data);
          el('tdResults').querySelector('[data-subview="' + sub + '"]')?.focus();
        }
      });
    });

    if (activeHistorySubView === 'distribution') {
      renderBoxPlotCanvas('tdBoxPlot', sortedMatched, isPremiumMetric, isBestMetric);
      const canvas = el('tdBoxPlot');
      let previousWidth = canvas.parentElement.clientWidth;
      distributionObserver = new ResizeObserver(entries => {
        const width = canvas.parentElement.clientWidth;
        if (Math.abs(width - previousWidth) > 1) {
          previousWidth = width;
          renderBoxPlotCanvas('tdBoxPlot', sortedMatched, isPremiumMetric, isBestMetric);
        }
      });
      distributionObserver.observe(canvas.parentElement);
      bindTableEvents();
      return;
    }

    if (activeHistorySubView === 'pairwise') {
      el('tdResults').querySelectorAll('[data-pair-a]').forEach(button => {
        button.addEventListener('click', () => {
          const a = button.dataset.pairA, b = button.dataset.pairB;
          const pair = data.pairwise[a][b];
          const target = el('tdPairEvidence');
          target.innerHTML = pairwiseEvidenceHtml(pair, a, b);
          target.focus();
        });
      });
      el('tdResults').querySelectorAll('.pbi-mode-btn').forEach(btn => {
        btn.addEventListener('click', () => {
          const mode = btn.dataset.pwmode;
          if (mode && mode !== activePairwiseMode) {
            activePairwiseMode = mode;
            historical(data);
            el('tdResults').querySelector('[data-pwmode="' + mode + '"]')?.focus();
          }
        });
      });
      bindTableEvents();
      return;
    }

    const barData = sortedMatched.map(r => metricValue(r, activeMetric, true));
    const barColors = sortedMatched.map(r => cpColor(r.cp));

    chart('tdPrices','bar',sortedMatched.map(r=>`${r.cp} (n=${sampleCount(r)})`),[{label:metricColHeader,data:barData,backgroundColor:barColors,borderColor:barColors,borderWidth:1,borderRadius:3}],barOptions(activeMetric));

    function updateCatBtnState() {
      const allBtn = el('tdCatBtnAll');
      const isdaBtn = el('tdCatBtnIsda');
      const nonIsdaBtn = el('tdCatBtnNonIsda');
      if (!allBtn || !isdaBtn || !nonIsdaBtn) return;

      const isAll = activeCps.size === matched.length;
      const isIsdaOnly = isdaMatched.length > 0 && activeCps.size === isdaMatched.length && isdaMatched.every(r => activeCps.has(r.cp));
      const isNonIsdaOnly = nonIsdaMatched.length > 0 && activeCps.size === nonIsdaMatched.length && nonIsdaMatched.every(r => activeCps.has(r.cp));

      allBtn.classList.toggle('is-active', isAll);
      isdaBtn.classList.toggle('is-active', isIsdaOnly);
      nonIsdaBtn.classList.toggle('is-active', isNonIsdaOnly);
    }

    function renderRail() {
      const railList = el('tdTrendRailList');
      if (!railList) return;
      railList.innerHTML = matched.map(r => {
        const isActive = activeCps.has(r.cp);
        const col = cpColorMap[r.cp] || cpColor(r.cp);
        return `<button type="button" class="pbi-rail-item ${isActive ? 'is-active' : 'is-muted'}" data-cp="${esc(r.cp)}" title="Toggle ${esc(r.cp)} (${getCpClassification(r.cp)})">
          <span class="pbi-rail-dot" style="background-color: ${col};"></span>
          <span class="pbi-rail-name">${esc(r.cp)}</span>
          ${isdaBadge(r.cp, true, r.isda_category)}
          <span class="pbi-rail-n">n=${sampleCount(r)}</span>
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
      updateCatBtnState();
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
      const sessionIds = [...new Set(observations.map(r => r.session_id))].sort((a, b) => {
        const rowA = observations.find(r => r.session_id === a);
        const rowB = observations.find(r => r.session_id === b);
        return String(rowA?.date || a).localeCompare(String(rowB?.date || b)) || String(a).localeCompare(String(b));
      });

      // Construct clean DD-MM-YYYY labels for the x-axis with automatic same-day disambiguation
      const sessionMeta = sessionIds.map(sid => {
        const row = observations.find(r => r.session_id === sid);
        const dStr = row?.date || (sid.length >= 8 ? `${sid.slice(0,4)}-${sid.slice(4,6)}-${sid.slice(6,8)}` : sid);
        const formatted = formatDate(dStr);
        return { sid, date: dStr, formatted };
      });

      const dateCounts = {};
      sessionMeta.forEach(m => {
        dateCounts[m.formatted] = (dateCounts[m.formatted] || 0) + 1;
      });

      const dateOccurrences = {};
      const labels = sessionMeta.map(m => {
        if (dateCounts[m.formatted] > 1) {
          dateOccurrences[m.formatted] = (dateOccurrences[m.formatted] || 0) + 1;
          const seqMatch = m.sid.match(/-(\d+)$/);
          const seq = seqMatch ? `#${parseInt(seqMatch[1], 10)}` : `#${dateOccurrences[m.formatted]}`;
          return `${m.formatted} (${seq})`;
        }
        return m.formatted;
      });

      const datasets = activeList.map(cp => {
        const col = cpColorMap[cp] || '#64748b';
        return {
          label: cp,
          data: sessionIds.map(sid => {
            const row = observations.find(r => r.cp === cp && r.session_id === sid);
            if (!row) return null;
            return metricValue(row, activeMetric);
          }),
          borderColor: col,
          backgroundColor: col,
          pointRadius: 4,
          tension: 0.1,
          spanGaps: false
        };
      });
      if (baselineLabel) {
        datasets.push({
          label: baselineLabel,
          data: sessionIds.map(() => 0),
          borderColor: '#64748b',
          borderDash: [5, 4],
          pointRadius: 0,
          borderWidth: 1.5
        });
      }

      const light = document.documentElement.getAttribute('data-theme') === 'light';
      const textColor = light ? '#475569' : '#94a3b8';
      const gridColor = light ? '#e2e8f0' : '#1e293b';

      chart('tdTrend', 'line', labels, datasets, {
        plugins: {
          legend: { display: false },
          tooltip: {
            callbacks: {
              title: (items) => {
                if (!items.length) return '';
                const idx = items[0].dataIndex;
                const m = sessionMeta[idx];
                return m ? `${m.formatted} · RFQ ${RFQDates.sessionId(m.sid)}` : items[0].label;
              },
              label: (context) => {
                const val = context.parsed.y;
                if (val === null || val === undefined) return '';
                const cp = context.dataset.label;
                if (cp === baselineLabel) return `${baselineLabel}: 0.00 USD/bbl`;
                const sign = !isPremiumMetric && val > 0 ? '+' : '';
                return `${cp}: ${sign}${num(val)} USD/bbl`;
              }
            }
          }
        },
        scales: {
          x: {
            ticks: { color: textColor, font: { size: 11, weight: '600' } },
            grid: { color: gridColor },
            title: {
              display: true,
              text: 'RFQ Session Date (DD-MM-YYYY)',
              color: textColor,
              font: { size: 11, weight: '600' }
            }
          },
          y: {
            ticks: { color: textColor, font: { size: 11, weight: '600' } },
            grid: { color: gridColor },
            title: {
              display: true,
              text: isPremiumMetric ? 'Quoted Premium (USD/bbl)' : isBestMetric ? 'Spread to Best (USD/bbl)' : 'Δ vs BBG (USD/bbl)',
              color: textColor,
              font: { size: 11, weight: '600' }
            }
          }
        }
      });

      const obsContainer = el('tdObservations');
      if (obsContainer) {
        obsContainer.innerHTML = `<table class="pbi-table pbi-table--dense">
          <thead><tr><th>RFQ</th><th>Date</th><th>Counterparty</th><th>Class</th><th>${obsColHeader}</th></tr></thead>
          <tbody>
            ${selected.map(r => {
              let pill = '—';
              if (isPremiumMetric) {
                const val = r.raw_premium ?? r.premium;
                if (val != null) pill = `<span class="pbi-pill pbi-premium-value">${num(val)}</span>`;
              } else if (isBestMetric) {
                const val = r.raw_delta_best != null ? Number(r.raw_delta_best) : r.delta_best;
                if (val != null) {
                  const isWin = val <= 0.0001;
                  const isTight = val <= 0.02;
                  const cls = isWin ? 'pbi-delta--best-win' : (isTight ? 'pbi-delta--tight' : 'pbi-delta--worse');
                  pill = `<span class="pbi-pill ${cls}">${isWin ? '0.00 (Best)' : `+${num(val)}`}</span>`;
                }
              } else {
                const val = r.raw_delta ?? r.delta;
                if (val != null) {
                  const cls = Number(val) < 0 ? 'pbi-delta--better' : 'pbi-delta--worse';
                  pill = `<span class="pbi-pill ${cls}">${signed(val)}</span>`;
                }
              }
              return `<tr data-cp="${esc(r.cp)}">
                <td>${esc(RFQDates.sessionId(r.session_id))}</td>
                <td>${esc(formatDate(r.date))}</td>
                <th scope="row" class="pbi-cp-cell">${cpLabel(r.cp)}</th>
                <td>${isdaBadge(r.cp, true, r.isda_category)}</td>
                <td>${pill}</td>
              </tr>`;
            }).join('')}
          </tbody>
        </table>${selected.length ? '' : '<p class="td-empty" style="position:static;padding:12px;">No observations for selected counterparties.</p>'}`;
      }

      bindTableEvents();
      syncUrlParams('history', window.TreasuryDashboard.session, activeCps, matched.length);
    }

    el('tdCatBtnAll')?.addEventListener('click', () => {
      activeCps = new Set(matched.map(r => r.cp));
      updateTrend();
    });

    el('tdCatBtnIsda')?.addEventListener('click', () => {
      activeCps = new Set(isdaMatched.map(r => r.cp));
      updateTrend();
    });

    el('tdCatBtnNonIsda')?.addEventListener('click', () => {
      activeCps = new Set(nonIsdaMatched.map(r => r.cp));
      updateTrend();
    });

    updateTrend();
    bindTableEvents();
  }

  window.TreasuryDashboard={
    async render(session) {
      mount();
      window.RFQAnalysisScope?.mount();
      if(session) this.session=session;
      session=this.session || {};
      const urlParams = readUrlParams();

      if(session.session_id!==this.sessionId) {
        resetReconcileSource();
        el('tdHistorySession').value = '';
        el('tdExactScope').value = '';
        el('tdDailyStructure').value = '';
        this.sessionId=session.session_id;
        const initialView = (!initialParamsApplied && urlParams.view && ['daily','history'].includes(urlParams.view)) ? urlParams.view : el('tdScope').value;
        if (!initialParamsApplied && urlParams.view && ['daily','history'].includes(urlParams.view)) el('tdScope').value = urlParams.view;
        const validTenor = (!initialParamsApplied && urlParams.tenor && (session.tenors || []).includes(urlParams.tenor)) ? urlParams.tenor : ((session.tenors || [])[0] || null);
        configureScopeControls(session, initialView, validTenor, !initialParamsApplied ? urlParams.band : null);
        if (!initialParamsApplied && urlParams.structureId && [...el('tdDailyStructure').options].some(o => o.value === urlParams.structureId)) el('tdDailyStructure').value = urlParams.structureId;
        if (!initialParamsApplied && urlParams.structureKey) {
          el('tdExactScope').innerHTML = `<option value="${esc(urlParams.structureKey)}">Selected structure</option>`;
          el('tdExactScope').value = urlParams.structureKey;
        }
        el('tdFrom').value = (!initialParamsApplied && urlParams.from) ? urlParams.from : ((session.date || new Date().toISOString().slice(0,7)).slice(0,7)+'-01');
        el('tdTo').value = (!initialParamsApplied && urlParams.to) ? urlParams.to : (session.date || new Date().toISOString().slice(0,10));
        if (!initialParamsApplied && urlParams.metric && ['bbg', 'best', 'premium'].includes(urlParams.metric)) {
          activeMetric = urlParams.metric;
        }
        updateMetricUI();
        initialParamsApplied = true;
      }

      const view=el('tdScope').value;
      configureScopeControls(session, view);
      const history=view==='history';
      document.querySelectorAll('.td-period').forEach(n=>n.hidden=!history);
      const token=++sequence; lastView=history?'history':'daily'; lastData=null; destroy(); el('tdResults').replaceChildren();
      el('tdStatus').textContent='Loading…';

      const reconcileSource = history ? el('tdReconcileSource').value : '';
      if (!el('tdReconcileSourceField').hidden) {
        el('tdReconcileSourceHint').textContent = reconcileSource ? 'Loading reconciliation…' : 'Loading workbook sources…';
        el('tdReconcileSourceHint').hidden = false;
      }
      if (reconcileSource) el('tdResults').innerHTML = '<p class="td-reconcile-state" role="status">Loading Excel reconciliation…</p>';
      el('tdMethodBody').replaceChildren();

      updateContextBadge(session, view);

      const params=new URLSearchParams({scope:history?'history':'daily',tenor:el('tdTenor').value,band:el('tdBand').value,from:el('tdFrom').value,to:el('tdTo').value});
      if(history && el('tdHistorySession').value) params.set('session_ids', el('tdHistorySession').value);
      const isFlexible = session.structure_schema_version === 2 || Array.isArray(session.delivery_periods);
      const exactHistory = history && isFlexible;
      if (exactHistory) {
        params.delete('tenor'); params.delete('band');
        if (reconcileSource) params.set('reconcile_source', reconcileSource);
        else params.set('structure_key', el('tdExactScope').value);
      } else if (isFlexible) {
        params.delete('tenor'); params.delete('band');
        params.set('structure_id', el('tdDailyStructure').value);
      }

      try {
        const path = '/api/dashboard?'+params;
        const scopeVersion = window.RFQAnalysisScope?.revision();
        const res=await fetch(window.RFQAnalysisScope?.url(path) || path); const data=await res.json();
        if(scopeVersion !== window.RFQAnalysisScope?.revision()) return;
        if(token!==sequence) return;
        if(!res.ok || data.error) throw Error(data.error || 'Analytics request failed');
        if (reconcileSource && (data.mode !== 'manual_reconciliation' || data.source_sha256 !== reconcileSource)) {
          throw Error('Selected workbook source is unavailable for this scope. Refresh or select RFQ performance.');
        }
        if (data.mode === 'manual_reconciliation' && !reconcileSource) throw Error('Unexpected reconciliation response. Select a workbook source to reconcile.');
        window.RFQAnalysisScope?.learn(data.analysis_scope, 'analytics');
        // Make the current response authoritative before either renderer uses
        // helpers such as getCpClassification(). This also prevents first-load
        // category labels and tooltips from falling back to Unclassified.
        lastData=data;
        if (history) {
          const selected = el('tdHistorySession').value;
          el('tdHistorySession').innerHTML = '<option value="">All RFQs</option>' +
            (data.available_sessions || []).map(s => {
              const label = typeof rfqDropdownLabel === 'function' ? rfqDropdownLabel(s) : RFQDates.sessionId(s.session_id);
              const details = typeof rfqSessionDetails === 'function' ? rfqSessionDetails(s)
                : `${RFQDates.sessionId(s.session_id)} · Session date ${RFQDates.date(s.date)} · RFQ.T ${RFQDates.dateTime(s.rfq_t)}${s.activity_date_to ? ' · Activity to ' + RFQDates.date(s.activity_date_to) : ''}`;
              return `<option value="${esc(s.session_id)}" title="${esc(details)}">${esc(label)}</option>`;
            }).join('');
          el('tdHistorySession').value = selected;
          el('tdFrom').title = el('tdTo').title = 'Session / night-shift date, not the actual quote calendar date';
        }
        if (exactHistory) populateReconcileSources(data);
        if (exactHistory && data.mode !== 'manual_reconciliation') {
          el('tdExactScope').innerHTML = '<option value="">All structures</option>' +
            (data.structure_choices || []).map(c => `<option value="${esc(c.key)}">${esc(c.label)}</option>`).join('');
          el('tdExactScope').value = data.selected_structure_key || '';
        }
        updateContextBadge(session, view, data);
        if (data.mode === 'manual_reconciliation') {
          el('tdReconcileSourceHint').textContent = 'All source structures · quote-weighted reconciliation';
          el('tdReconcileSourceHint').hidden = false;
          reconciliation(data);
        } else if(history) {
          historical(data);
        } else {
          daily(data);
        }
        renderMethodDetails(data);
        el('tdStatus').textContent=`Updated ${new Date().toLocaleTimeString()} · USD/bbl`;
        syncUrlParams(view, session);
      } catch(error) {
        if(token===sequence) {
          lastData = null;
          el('tdStatus').textContent=`Error: ${error.message}`;
          if (!el('tdReconcileSourceField').hidden) {
            el('tdReconcileSourceHint').textContent = 'Source unavailable or request failed. Refresh to retry, or select RFQ performance.';
            el('tdReconcileSourceHint').hidden = false;
          }
          el('tdResults').innerHTML = `<p class="td-reconcile-state td-reconcile-state--error" role="alert">${esc(error.message)}</p>`;
        }
      }
    },
    highlightCp,
    clearHighlight
  };
})();
