/* Presentation only: financial aggregates are supplied by /api/dashboard. */
(function () {
  let charts = [], sequence = 0, mounted = false, lastData = null, lastView = 'daily', activeMetric = 'bbg', activeHighlightedCp = null, initialParamsApplied = false, activeHistorySubView = 'rankings', activePairwiseMode = 'winrate', activePairSelection = null, paintedKey = '';
  // null follows every RFQ in the period; an empty Set is an explicit empty selection.
  let historySessionIds = null, historySessions = [], historySessionsReady = false, historyMode = null, historySelectionKey = null, legacyHistoryRange = false;
  const esc = v => String(v ?? '—').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
  const num = (v, digits=2) => {
    const decimal = decimalParts(v);
    if (!decimal) return '—';
    const magnitude = decimal.units < 0n ? -decimal.units : decimal.units;
    const divisor = 10n ** BigInt(Math.max(0, decimal.scale - digits));
    const rounded = decimal.scale > digits
      ? magnitude / divisor + (magnitude % divisor * 2n >= divisor ? 1n : 0n)
      : magnitude * 10n ** BigInt(digits - decimal.scale);
    return decimalText(decimal.units < 0n ? -rounded : rounded, digits);
  };
  const signed = (v, digits=2) => {
    const text = num(v, digits);
    return `${text !== '—' && compareDecimals(text, '0') > 0 ? '+' : ''}${text}`;
  };
  const financialFont = size => {
    const raw = getComputedStyle(document.documentElement).getPropertyValue('--font-mono');
    const first = raw.split(',')[0].replace(/['"]/g, '').trim() || 'sans-serif';
    return `${size}px ${first}`;
  };
  const duration = value => {
    if (value == null || String(value).trim() === '' || !Number.isFinite(Number(value))) return '—';
    const seconds = Math.round(Math.abs(Number(value)));
    return `${Number(value) < 0 && seconds ? '-' : ''}${[Math.floor(seconds / 3600), Math.floor(seconds / 60) % 60, seconds % 60].map(n => String(n).padStart(2, '0')).join(':')}`;
  };
  // A missing comparison is not zero. Use the same eligibility in all views.
  function metricValue(row, metric, aggregate = false) {
    const value = metricRaw(row, metric, aggregate);
    return value == null ? null : Number(value);
  }
  function metricRaw(row, metric, aggregate = false) {
    if (!row) return null;
    const value = metric === 'premium'
      ? (aggregate ? row.raw_mean_premium ?? row.mean_premium : row.raw_premium ?? row.premium)
      : metric === 'best' ? row.raw_delta_best ?? row.delta_best : row.raw_delta ?? row.raw_delta_bbg ?? row.delta ?? row.delta_bbg;
    return value == null || String(value).trim() === '' || !Number.isFinite(Number(value)) ? null : value;
  }
  // Decimal strings remain exact until the chart needs numeric coordinates.
  function decimalParts(value) {
    if (value == null) return null;
    const match = /^([+-]?)(\d*)(?:\.(\d*))?(?:e([+-]?\d+))?$/i.exec(String(value).trim());
    if (!match || !(match[2] || match[3])) return null;
    const exponent = Number(match[4] || 0);
    if (!Number.isSafeInteger(exponent) || Math.abs(exponent) > 1000) return null;
    const scale = (match[3] || '').length - exponent;
    let units = BigInt((match[2] || '0') + (match[3] || ''));
    if (scale < 0) units *= 10n ** BigInt(-scale);
    return {units: match[1] === '-' ? -units : units, scale: Math.max(0, scale)};
  }
  function decimalText(units, scale) {
    const text = (units < 0n ? -units : units).toString().padStart(scale + 1, '0');
    return `${units < 0n ? '-' : ''}${scale ? text.slice(0, -scale) + '.' + text.slice(-scale) : text}`;
  }
  function compareDecimals(a, b) {
    const left = decimalParts(a), right = decimalParts(b);
    if (!left || !right) return left ? -1 : right ? 1 : 0;
    const scale = Math.max(left.scale, right.scale);
    const difference = left.units * 10n ** BigInt(scale - left.scale) - right.units * 10n ** BigInt(scale - right.scale);
    return difference < 0n ? -1 : difference > 0n ? 1 : 0;
  }
  function decimalDifference(a, b) {
    const left = decimalParts(a), right = decimalParts(b);
    if (!left || !right) return null;
    const scale = Math.max(left.scale, right.scale);
    return decimalText(left.units * 10n ** BigInt(scale - left.scale) - right.units * 10n ** BigInt(scale - right.scale), scale);
  }
  function compareMetric(a, b, metric, aggregate = false) {
    return compareDecimals(metricRaw(a, metric, aggregate), metricRaw(b, metric, aggregate)) || String(a.cp).localeCompare(String(b.cp));
  }
  function dailyWinner(row, data) {
    if (typeof row.is_best === 'boolean') return row.is_best;
    if (Array.isArray(data.best_cps)) return data.best_cps.includes(row.cp);
    return row.rank != null && Number(row.rank) === 1;
  }
  function distributionValue(row, metric) {
    const key = metric === 'premium' ? 'distribution_premium' : metric === 'best' ? 'distribution_best' : 'distribution_bbg';
    const dist = row[key];
    if (!dist) return null;
    const original = {...dist, ...row['raw_' + key]};
    ['min', 'q1', 'median', 'q3', 'max', 'iqr', 'lower_whisker', 'upper_whisker', 'points', 'outliers'].forEach(field => {
      original[field] = original['raw_' + field] ?? original[field];
    });
    return original;
  }
  function metricSamples(row, metric) {
    return metric === 'premium' ? row.premium_samples ?? 0
      : metric === 'best' ? row.best_samples ?? row.distribution_best?.n ?? 0 : row.samples ?? 0;
  }
  function deltaClass(value, metric, winner = false) {
    return metric === 'best'
      ? (winner ? 'pbi-delta--best-win' : compareDecimals(value, '0.02') <= 0 ? 'pbi-delta--tight' : 'pbi-delta--worse')
      : compareDecimals(value, '0') < 0 ? 'pbi-delta--better' : compareDecimals(value, '0') > 0 ? 'pbi-delta--worse' : 'pbi-delta--even';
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
    const abs = Math.round(Math.abs(n));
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
  let distributionObserver = null, redrawDistribution = null, dataRevision = 0;
  function destroy() { distributionObserver?.disconnect(); distributionObserver = null; redrawDistribution = null; charts.forEach(c=>c.destroy()); charts=[]; }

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
        period: p.get('period'),
        month: p.get('month'),
        dateTo: p.get('date_to'),
        sessionIds: p.has('session_ids') ? p.get('session_ids').split(',').map(s=>s.trim()).filter(Boolean) : null,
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
        url.searchParams.set(view === 'history' ? 'structure_key' : 'structure_id', el(view === 'history' ? 'tdExactScope' : 'tdDailyStructure')?.value || '');
      } else {
        url.searchParams.delete('structure_id'); url.searchParams.delete('structure_key');
      }
      if (view === 'history') {
        ['period', 'month', 'date_to', 'from', 'to', 'session_ids'].forEach(key => url.searchParams.delete(key));
        historyPeriodParams().forEach((value, key) => url.searchParams.set(key, value));
        if (historySessionIds !== null) url.searchParams.set('session_ids', [...historySessionIds].join(','));
        if (activeCps && totalCps > 0 && activeCps.size < totalCps) {
          url.searchParams.set('cps', Array.from(activeCps).join(','));
        } else if (activeCps && activeCps.size === totalCps) {
          url.searchParams.delete('cps');
        }
      } else {
        ['period', 'month', 'date_to', 'from', 'to', 'session_ids'].forEach(key => url.searchParams.delete(key));
        url.searchParams.delete('cps');
      }
      const rfqId = currentSession?.session_id || window.TreasuryDashboard.sessionId;
      if (rfqId) url.searchParams.set('rfq', rfqId);
      window.history.replaceState({ tab: 'analytics', view, rfq: rfqId }, '', url.pathname + url.search);
    } catch (e) {}
  }

  function businessDate(session) {
    if (/^\d{4}-\d{2}-\d{2}$/.test(session?.date || '')) return session.date;
    const parts = new Intl.DateTimeFormat('en-CA', {
      timeZone: 'Asia/Kuala_Lumpur', year: 'numeric', month: '2-digit', day: '2-digit'
    }).formatToParts(new Date());
    const value = type => parts.find(part => part.type === type).value;
    return `${value('year')}-${value('month')}-${value('day')}`;
  }

  function historyPeriodParams() {
    const scope = el('tdPeriodScope').value;
    const params = new URLSearchParams();
    if (!(legacyHistoryRange && scope === 'custom')) params.set('period', scope);
    if (scope === 'monthly') params.set('month', el('tdPeriodMonth').value);
    else if (scope === 'mtd' || scope === 'ytd') {
      params.set('month', el('tdPeriodAsOf').value.slice(0,7));
      params.set('date_to', el('tdPeriodAsOf').value);
    }
    else {
      if (el('tdFrom').value) params.set('from', el('tdFrom').value);
      if (el('tdTo').value) params.set('to', el('tdTo').value);
    }
    return params;
  }

  function syncHistoryPeriodControls() {
    const history = el('tdScope').value === 'history', scope = el('tdPeriodScope').value;
    el('tdPeriodPanel').hidden = !history;
    el('tdPeriodMonthField').hidden = scope !== 'monthly';
    el('tdPeriodAsOfField').hidden = scope !== 'mtd' && scope !== 'ytd';
    el('tdFromField').hidden = el('tdToField').hidden = scope !== 'custom';
    el('tdFrom').title = el('tdTo').title = 'Session / night-shift date, not the actual quote calendar date';
  }

  function resetHistorySelection() {
    historySessionIds = null;
    historySessions = [];
    historySessionsReady = false;
    el('tdExactScope').value = '';
    renderHistorySessions();
  }

  function renderHistorySessions() {
    const container = el('tdHistoryRfqList');
    const selected = historySessions.filter(s => historySessionIds === null || historySessionIds.has(s.session_id)).length;
    el('tdHistorySelectionLabel').textContent = historySessionIds?.size === 0 ? 'No RFQs selected' : !historySessionsReady ? 'Choose a period'
      : selected === historySessions.length ? `All ${selected} RFQs` : `${selected} of ${historySessions.length} RFQs`;
    el('tdHistorySelectAll').disabled = historySessionIds?.size === 0 ? false : !historySessionsReady || !historySessions.length;
    const focused = document.activeElement;
    const focusedId = container.contains?.(focused) ? focused?.dataset?.historySessionId : null;
    const scrollTop = container.scrollTop;
    const content = historySessions.map(s => {
      const label = typeof rfqDropdownLabel === 'function' ? rfqDropdownLabel(s) : RFQDates.sessionId(s.session_id);
      const details = typeof rfqSessionDetails === 'function' ? rfqSessionDetails(s)
        : `${RFQDates.sessionId(s.session_id)} · Session date ${RFQDates.date(s.date)} · RFQ.T ${RFQDates.dateTime(s.rfq_t)}${s.activity_date_to ? ' · Activity to ' + RFQDates.date(s.activity_date_to) : ''}`;
      return {id: s.session_id, label, details};
    });
    // Leave the checklist nodes in place when only their selection has changed.
    const markup = content.map(s => `<label class="rfq-selection__option" title="${esc(s.details)}"><input type="checkbox" data-history-session-id="${esc(s.id)}"><span>${esc(s.label)}</span></label>`).join('')
      || `<span class="td-history-empty">${historySessionsReady ? 'No saved RFQs in this period.' : historySessionIds?.size === 0 ? 'Select all to load RFQs in this period.' : 'RFQs will appear after the period loads.'}</span>`;
    if (container.dataset.content !== markup) {
      container.innerHTML = markup;
      container.dataset.content = markup;
    }
    container.querySelectorAll('[data-history-session-id]').forEach(input => {
      input.checked = historySessionIds === null || historySessionIds.has(input.dataset.historySessionId);
      if (input.dataset.historySessionId === focusedId) input.focus({preventScroll: true});
    });
    container.scrollTop = scrollTop;
  }

  function historyPeriodProblem() {
    const scope = el('tdPeriodScope').value;
    if (scope === 'monthly' && !/^\d{4}-\d{2}$/.test(el('tdPeriodMonth').value)) return 'Choose a month for History.';
    if ((scope === 'mtd' || scope === 'ytd') && !/^\d{4}-\d{2}-\d{2}$/.test(el('tdPeriodAsOf').value)) return 'Choose an As of date (MYT) for History.';
    if (scope === 'custom' && !legacyHistoryRange && (!el('tdFrom').value || !el('tdTo').value || el('tdFrom').value > el('tdTo').value)) return 'Choose an inclusive date range with From on or before To.';
    return '';
  }

  function dashboardFingerprint() {
    return JSON.stringify([
      window.TreasuryDashboard.session?.session_id, historyMode, dataRevision,
      ...['tdScope', 'tdTenor', 'tdBand', 'tdDailyStructure', 'tdExactScope', 'tdPeriodScope', 'tdPeriodMonth', 'tdPeriodAsOf', 'tdFrom', 'tdTo'].map(id => el(id).value),
      historySessionIds === null ? null : [...historySessionIds].sort(), window.RFQAnalysisScope?.revision()
    ]);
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
            window.dispatchEvent(new CustomEvent('rfq:session-updated', {detail: {source: 'cp-disposition'}}));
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
          <section id="tdPeriodPanel" class="td-history-period" aria-labelledby="tdPeriodTitle" hidden>
            <div class="td-history-period__fields">
              <span id="tdPeriodTitle" class="pbi-slicer-label">Period</span>
              <div class="pbi-slicer-field">
                <label for="tdPeriodScope" class="pbi-slicer-label">Scope</label>
                <select id="tdPeriodScope" class="pbi-select">
                  <option value="monthly">Monthly</option><option value="mtd">MTD</option>
                  <option value="ytd">YTD</option><option value="custom">Date range</option>
                </select>
              </div>
              <div id="tdPeriodMonthField" class="pbi-slicer-field">
                <label for="tdPeriodMonth" class="pbi-slicer-label">Month</label>
                <input type="month" id="tdPeriodMonth" class="pbi-input">
              </div>
              <div id="tdPeriodAsOfField" class="pbi-slicer-field" hidden>
                <label for="tdPeriodAsOf" class="pbi-slicer-label">As of (MYT)</label>
                <input type="date" id="tdPeriodAsOf" class="pbi-input">
              </div>
              <div id="tdFromField" class="pbi-slicer-field" hidden>
                <label for="tdFrom" class="pbi-slicer-label">From</label>
                <input type="date" id="tdFrom" class="pbi-input">
              </div>
              <div id="tdToField" class="pbi-slicer-field" hidden>
                <label for="tdTo" class="pbi-slicer-label">To</label>
                <input type="date" id="tdTo" class="pbi-input">
              </div>
              <span id="tdPeriodLabel" class="td-history-period__label" aria-live="polite"></span>
            </div>
            <details id="tdMoreFilters" class="rfq-selection td-history-rfqs">
              <summary><span>Choose RFQs</span><span id="tdHistorySelectionLabel" class="rfq-selection__hint">Choose a period</span></summary>
              <div class="td-history-rfqs__panel">
                <div class="rfq-selection__actions"><button id="tdHistorySelectAll" type="button" class="btn btn-xs btn-secondary" disabled>Select all</button></div>
                <div id="tdHistoryRfqList" class="rfq-selection__list"></div>
              </div>
            </details>
          </section>
        </div>

        <div class="pbi-slicer-right">
          <div class="pbi-chip" id="tdContextChip" title="Active RFQ details">
            <span class="pbi-chip-dot"></span>
            <span id="tdContext" class="pbi-chip-text">RFQ Active</span>
          </div>
          <span id="tdStatus" class="pbi-status-subtle" role="status" aria-live="polite"></span>
          <button class="btn btn-xs pbi-action-btn pbi-refresh-btn" id="tdRefresh" type="button" aria-label="Refresh dashboard" title="Refresh dashboard">
            <svg class="ui-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M3 11a9 9 0 1 1 2.6 7M3 4v7h7"/></svg>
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
        if (lastView === 'history') historical(lastData);
        else daily(lastData);
        renderMethodDetails(lastData);
        paintedKey = dashboardFingerprint() + '|' + activeMetric;
      }
    });

    el('tdMetricBest')?.addEventListener('click', () => {
      if (activeMetric === 'best') return;
      activeMetric = 'best';
      updateMetricUI();
      if (lastData) {
        if (lastView === 'history') historical(lastData);
        else daily(lastData);
        renderMethodDetails(lastData);
        paintedKey = dashboardFingerprint() + '|' + activeMetric;
      }
    });

    el('tdMetricPremium')?.addEventListener('click', () => {
      if (el('tdScope').value === 'history' || activeMetric === 'premium') return;
      activeMetric = 'premium';
      updateMetricUI();
      if (lastData) {
        if (lastView === 'history') historical(lastData);
        else daily(lastData);
        renderMethodDetails(lastData);
        paintedKey = dashboardFingerprint() + '|' + activeMetric;
      }
    });

    const periodIds = ['tdPeriodScope', 'tdPeriodMonth', 'tdPeriodAsOf', 'tdFrom', 'tdTo'];
    ['tdScope','tdTenor','tdBand','tdExactScope','tdDailyStructure', ...periodIds].forEach(id=>el(id).addEventListener('change',()=> {
      if (periodIds.includes(id)) {
        legacyHistoryRange = false;
        resetHistorySelection();
        syncHistoryPeriodControls();
      }
      window.TreasuryDashboard.render();
    }));
    // Invalidate on input, before a date/month edit is committed by change or blur.
    ['tdScope','tdTenor','tdBand','tdExactScope','tdDailyStructure', ...periodIds].forEach(id=>el(id).addEventListener('input',()=> {
      ++sequence; lastData = null; destroy();
      el('tdResults').replaceChildren(); el('tdMethodBody').replaceChildren();
      el('tdStatus').textContent = 'Apply filters to update History.';
      el('tdPeriodLabel').textContent = '';
    }));
    el('tdHistoryRfqList').addEventListener('change', e => {
      const id = e.target.dataset.historySessionId;
      if (!id) return;
      if (historySessionIds === null) historySessionIds = new Set(historySessions.map(s => s.session_id));
      if (e.target.checked) historySessionIds.add(id); else historySessionIds.delete(id);
      renderHistorySessions();
      window.TreasuryDashboard.render();
    });
    el('tdHistorySelectAll').addEventListener('click', () => {
      historySessionIds = null;
      renderHistorySessions();
      window.TreasuryDashboard.render();
    });
    el('tdRefresh').addEventListener('click',()=>window.TreasuryDashboard.render(window.TreasuryDashboard.session,{force:true}));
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
    const pairwise = view === 'history' && activeHistorySubView === 'pairwise';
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

  function selectOptions(id, values, preferVal) {
    const node = el(id);
    if (!node) return;
    const previous = preferVal && values.includes(preferVal) ? preferVal : (values.includes(node.value) ? node.value : (values[0] || ''));
    const label = v => id === 'tdBand'
      ? (v === 'both' ? 'Both widths · side-by-side' : String(v).endsWith(' Put') ? v : String(v).includes('/') ? `${v} Put Spread` : `USD${Math.abs(Number(v))}/bbl wide`)
      : v;
    const options = values.map(v => `<option value="${esc(v)}">${esc(label(v))}</option>`).join('');
    if (node.innerHTML !== options) node.innerHTML = options;
    if (values.includes(previous)) node.value = previous;
    else if (values.length) node.value = values[0];
  }

  function configureScopeControls(session, view, preferTenor, preferBand) {
    const isV2 = session.structure_schema_version === 2 || Array.isArray(session.delivery_periods);
    const exactHistory = isV2 && view === 'history';
    el('tdTenor').parentElement.hidden = isV2;
    el('tdBand').parentElement.hidden = isV2;
    el('tdExactScopeField').hidden = !exactHistory;
    el('tdMoreFilters').hidden = view !== 'history';
    el('tdDailyStructureField').hidden = !isV2 || view === 'history';
    updateMetricAvailability(null, view);
    if (isV2) {
      const node = el('tdDailyStructure');
      const previous = node.value;
      const periods = Object.fromEntries((session.delivery_periods || []).map(p => [p.period_id, p]));
      const options = RFQStructureSorting.sortExactStructuresForDisplay(session.requested_structures, session.delivery_periods).map(s => {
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
      if (node.innerHTML !== options) node.innerHTML = options;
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
      const scope = flexible
        ? el('tdExactScope').selectedOptions[0]?.textContent || 'All structures'
        : `${el('tdTenor').value} · ${el('tdBand').selectedOptions[0]?.textContent || el('tdBand').value}`;
      const excluded = data?.history_scope?.excluded_other_type_sessions;
      const period = data?.report_period;
      const periodScope = el('tdPeriodScope').value;
      const dates = period ? `${formatDate(period.date_from)} to ${formatDate(period.date_to)}`
        : periodScope === 'monthly' ? `Monthly · ${el('tdPeriodMonth').value}`
        : periodScope === 'mtd' || periodScope === 'ytd' ? `${periodScope.toUpperCase()} · As of ${formatDate(el('tdPeriodAsOf').value)} MYT`
        : `${formatDate(el('tdFrom').value)} to ${formatDate(el('tdTo').value)}`;
      const context = `${label} · ${dates} · ${scope}${excluded ? ` · ${excluded} RFQ(s) of the other type excluded` : ''}`;
      el('tdContext').textContent = label;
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
    if(!lastData || !table) return;
    const method=lastData.method && typeof lastData.method === 'object' ? lastData.method : {};
    const meta=[
      ['Dashboard','Treasury analytics'],
      ['Exported at',new Date().toISOString()],
      ['Mode',lastView],
      ['Scope',lastData.scope ? JSON.stringify(lastData.scope) : ''],
      ['Counterparty analysis scope',JSON.stringify(lastData.analysis_scope || {})],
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

  function honestAxis(values, floor) {
    const nums = values.map(Number).filter(Number.isFinite);
    if (!nums.length) return {};
    const lo = Math.min(...nums);
    const hi = Math.max(...nums);
    const span = hi - lo;
    const padFloor = Math.max(floor, Math.max(Math.abs(lo), Math.abs(hi)) * 0.2);
    if (span >= padFloor) return { grace: '12%' };
    const pad = (padFloor - span) / 2;
    return { min: lo - pad, max: hi + pad };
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
    const plotted = [...(isPremiumMetric ? quoted : isBestMetric ? bestEligible : matched)].sort((a,b) => compareMetric(a, b, activeMetric));
    const eligible = isBestMetric ? bestEligible : matched;
    const byPremium = [...eligible].sort((a,b) => compareMetric(a, b, 'premium'));
    const best = byPremium[0] || null;
    const bestWinner = byPremium.find(r => dailyWinner(r, data));
    const lowestQuoted = [...quoted].sort((a,b) => compareMetric(a, b, 'premium'))[0] || null;
    const premiumRange = [...plotted].sort((a,b) => compareMetric(a, b, 'premium'));
    const spread = premiumRange.length > 1 ? decimalDifference(metricRaw(premiumRange.at(-1), 'premium'), metricRaw(premiumRange[0], 'premium')) : null;
    const sortedRows = [...data.rows].sort((a,b) => compareMetric(a, b, activeMetric) || compareMetric(a, b, 'premium'));
    const q = data.quality || {};
    const responseRateText = q.official_response_rate != null ? `${Math.round(q.official_response_rate*100)}% (${q.panel_participating}/${q.panel_invited})` : `${direct.length} / ${data.rows.length}`;

    const metricTitle = isPremiumMetric ? 'Direct Quoted Premiums by Counterparty' : isBestMetric ? 'Comparable Quote Leaderboard (Spread to Best)' : 'Comparable Quote Leaderboard (Δ vs BBG)';
    const metricSub = isPremiumMetric ? 'Imported direct premiums · Bar colours identify counterparties' : isBestMetric ? 'USD/bbl above lowest quote · Best marks backend winners, including ties · Bar colours identify counterparties' : 'USD/bbl vs Bloomberg benchmark · Lower is cheaper · Bar colours identify counterparties';
    const metricColHeader = isPremiumMetric ? 'Quoted Premium' : isBestMetric ? 'Δ vs Best' : 'Δ vs BBG';

    const worstBestRow = bestEligible.length > 1 ? [...bestEligible].sort((a,b) => compareMetric(a, b, 'best')).at(-1) : null;
    const spreadToWorst = metricRaw(worstBestRow, 'best');
    const kpi2Title = isPremiumMetric ? 'Quoted Premium Range' : isBestMetric ? 'Best-to-Worst Spread' : 'Difference vs BBG';
    const kpi2Val = isPremiumMetric
      ? (spread != null ? `${num(spread)} USD/bbl` : 'Unavailable')
      : isBestMetric
      ? (spreadToWorst != null ? `${num(spreadToWorst)} USD/bbl` : 'Unavailable')
      : (best && metricRaw(best, 'bbg') != null ? `${signed(metricRaw(best, 'bbg'))} USD/bbl` : 'Unavailable');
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
          ? card('Lowest Direct Premium', lowestQuoted?`${num(metricRaw(lowestQuoted, 'premium'))} USD/bbl`:'Unavailable', lowestQuoted?`${lowestQuoted.cp} · comparison not implied`:'No direct premium imported', 'blue')
          : card('Lowest Comparable Premium', best?`${num(metricRaw(best, 'premium'))} USD/bbl`:'Unavailable', best?`${best.cp} · Indicative quote`:'No eligible quotes', 'emerald')}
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
                <span class="pbi-chip" title="Bloomberg benchmark premium">${outright ? 'BBG Put' : 'BBG Net'}: <strong>${num(data.benchmark.raw_premium ?? data.benchmark.premium)} USD/bbl</strong> <small class="text-muted">(${num(data.benchmark.atm_strike)}${outright ? ' Put' : ' / ' + num(data.benchmark.lower_strike)})</small></span>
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
                  <th>Response (HH:MM:SS)</th>
                  <th>Arrival</th>
                </tr>
              </thead>
              <tbody>
                ${sortedRows.map(r=>{
                   const isNonQuoted = ['Unavailable', 'Declined', 'Uninvited'].includes(r.source);
                   let metricPill = '—';
                   if (isPremiumMetric) {
                     if (quoted.includes(r)) {
                       metricPill = `<span class="pbi-pill pbi-premium-value">${num(metricRaw(r, 'premium'))}</span>`;
                     }
                   } else if (isBestMetric) {
                    const value = metricRaw(r, 'best');
                    if (value != null) {
                      const isWin = dailyWinner(r, data);
                      const cls = deltaClass(value, 'best', isWin);
                      metricPill = `<span class="pbi-pill ${cls}">${signed(value)}${isWin ? ' (Best)' : ''}</span>`;
                    }
                  } else {
                    const value = metricRaw(r, 'bbg');
                    if (value != null) {
                      metricPill = `<span class="pbi-pill ${deltaClass(value, 'bbg')}">${signed(value)}</span>`;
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
                    : `<strong>${num(metricRaw(r, 'premium'))}</strong>`;
                  if (!isNonQuoted && data.structure_schema_version === 2) {
                    const legNumber = v => num(v);
                    const netVal = r.quoted_net != null && r.quoted_net !== ''
                      ? r.quoted_net
                      : (r.calculated_net != null && r.calculated_net !== '' ? r.calculated_net : metricRaw(r, 'premium'));
                    const netLabel = outright ? 'Bought put premium' : r.net_basis === 'derived_from_legs' ? 'Calculated net' : 'Quoted net';
                    premiumCell = `<strong>${legNumber(metricRaw(r, 'premium'))}</strong>`;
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
                    <td>${duration(r.raw_seconds ?? r.seconds)}</td>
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
    const latencyY = honestAxis(points.map(p => p.y), isPremiumMetric ? 0.2 : 0.05);
    chart('tdLatency','scatter',[],[{label:`Response minutes / ${metricColHeader}`,data:points,backgroundColor:points.map(p=>cpColor(p.cp)),pointRadius:5,pointHoverRadius:7}],{plugins:{legend:{display:false},tooltip:{callbacks:{label:c=>`${c.raw.cp}: ${num(c.raw.x,1)} min · ${isPremiumMetric?num(c.raw.y):isBestMetric?'+'+num(c.raw.y):signed(c.raw.y)} USD/bbl`}}},scales:{x:{title:{display:true,text:'Response duration (minutes)', font:{size:11, weight:'600'}},beginAtZero:true},y:{...latencyY,title:{display:true,text:`${metricColHeader} (USD/bbl)`, font:{size:11, weight:'600'}}}}});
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
      const dist = distributionValue(r, isPremiumMetric ? 'premium' : isBestMetric ? 'best' : 'bbg');
      return dist && dist.points && dist.points.length;
    });

    if (!validItems.length) {
      ctx.fillStyle = textColor;
      ctx.font = financialFont(13);
      ctx.textAlign = 'center';
      ctx.fillText('No distribution data available for selected scope', width / 2, height / 2);
      return;
    }

    validItems.forEach(r => {
      const dist = distributionValue(r, isPremiumMetric ? 'premium' : isBestMetric ? 'best' : 'bbg');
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
    ctx.font = financialFont(12);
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
      const label = isPremiumMetric ? num(val) : signed(val);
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
      const dist = distributionValue(r, isPremiumMetric ? 'premium' : isBestMetric ? 'best' : 'bbg');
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
      ctx.font = financialFont(12);
      if (validItems.length > 8) {
        ctx.translate(cx, height - pad.bottom + 10);
        ctx.rotate(-Math.PI / 4);
        ctx.textAlign = 'right';
        ctx.textBaseline = 'middle';
        ctx.fillText(r.cp, 0, 0);

        ctx.font = financialFont(11);
        ctx.fillStyle = isEligible ? '#64748b' : '#f59e0b';
        ctx.fillText(isEligible ? `n=${dist.n}` : `n=${dist.n}·Strip`, 0, 11);
      } else {
        ctx.textAlign = 'center';
        ctx.textBaseline = 'alphabetic';
        ctx.fillText(r.cp, cx, height - pad.bottom + 16);

        ctx.font = financialFont(11);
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
          <div style="font-weight:500;color:${hit.color};margin-bottom:4px;display:flex;justify-content:space-between;">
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
    if (mode === 'median') return pair.raw_median_advantage ?? pair.median_advantage;
    if (mode === 'mean') return pair.raw_mean_advantage ?? pair.mean_advantage;
    return pair.win_rate_pct;
  }
  function pairMetricScale(pairwise, cps, mode) {
    const values = cps.flatMap(a => cps.filter(b => b !== a).map(b => pairMetricValue(pairwise[a]?.[b], mode))).filter(v => v != null && Number.isFinite(Number(v))).map(Number);
    return mode === 'winrate' ? 100 : Math.max(mode === 'count' ? 1 : 0.001, ...values.map(Math.abs));
  }
  function pairMetricColour(value, mode, limit) {
    if (mode === 'winrate') return winRateColour(value);
    if (mode === 'count') return winRateColour(50 + 50 * value / limit);
    return winRateColour(compareDecimals(value, '-0.001') >= 0 && compareDecimals(value, '0.001') <= 0 ? 50 : 50 - 50 * Number(value) / limit);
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
        if (value == null || !Number.isFinite(Number(value))) return `<td class="pbi-matrix-cell pbi-cell--empty" title="${pair?.shared_sessions ? 'Price difference unavailable: backend update required' : 'No common exact structure within a shared RFQ'}">—</td>`;
        const text = pairMetricText(value, mode);
        const title = `${a} versus ${b}: ${metric.title} ${text} ${metric.unit}; ${pair.shared_sessions} shared RFQs; ${pair.matched_quote_count ?? pair.structure_wins + pair.structure_losses + pair.structure_ties} matched structure comparisons. ${pair.shared_sessions < 5 ? 'Early sample. ' : ''}Open quote evidence.`;
        return `<td class="pbi-matrix-cell pbi-win-heat" data-heat-value="${esc(value)}" data-heat-mode="${mode}" data-heat-limit="${limit}" style="${pairMetricColour(value, mode, limit)}" title="${esc(title)}"><button type="button" class="pbi-pair-detail" data-pair-a="${esc(a)}" data-pair-b="${esc(b)}" aria-pressed="false" aria-label="${esc(title)}"><span class="pbi-matrix-win-val">${esc(text)}</span></button></td>`;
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
      const tone = !finitePrice(value) ? 'unavailable' : compareDecimals(value, '-0.001') < 0 ? 'cheaper' : compareDecimals(value, '0.001') > 0 ? 'dearer' : 'tie';
      const state = tone === 'cheaper' ? `${a} is cheaper than ${b}` : tone === 'dearer' ? `${a} is more expensive than ${b}`
        : tone === 'tie' ? `${a} and ${b} are within 0.001 USD/bbl` : `Price difference between ${a} and ${b} is unavailable`;
      const label = `${a} − ${b}: ${finitePrice(value) ? signed(value) : 'Unavailable'} USD/bbl; ${state}`;
      return `class="pbi-price-difference" data-tone="${tone}" title="${esc(label)}" aria-label="${esc(label)}"`;
    };
    const quoteCells = (cp, value, tone, peer, peerStart) => {
      const state = tone === 'cheaper' ? `${cp} has a lower premium than ${peer}` : tone === 'dearer' ? `${cp} has a higher premium than ${peer}`
        : tone === 'tie' ? `${cp} and ${peer} are within 0.001 USD/bbl` : 'Comparison unavailable';
      const premium = value?.raw_premium ?? value?.premium;
      const label = `${cp}: ${finitePrice(premium) ? num(premium) + ' USD/bbl' : 'Price unavailable in USD/bbl'}; ${state}`;
      const price = `<span class="pbi-quote-price"${tone ? ` data-tone="${tone}"` : ''} title="${esc(label)}" aria-label="${esc(label)}">${finitePrice(premium) ? num(premium) + ' USD/bbl' : 'Price unavailable'}</span>`;
      const arrival = value?.quoted_at ? RFQDates.dateTime(value.quoted_at) : '';
      const time = arrival ? `<span>RFQ.A: ${esc(arrival)}</span>` : '<span class="pbi-evidence-unavailable">Quote time unavailable</span>';
      return `<td class="pbi-quote-premium${peerStart ? ' pbi-quote-peer' : ''}">${price}</td><td class="pbi-quote-time">${time}</td>`;
    };
    const rows = evidence.map(r => {
      const structures = r.structure_labels || r.structure_keys || [];
      const groups = r.structure_details?.length ? RFQStructureSorting.groupPairwiseEvidenceDetails(r.structure_details)
        : RFQStructureSorting.groupPairwiseEvidenceLabels(structures);
      const structureRows = groups.map(group => `<div class="pbi-evidence-tenor-row" title="${esc(group.title || '')}"><strong>${esc(group.heading)}${group.quantity ? `<small class="pbi-evidence-quantity">${esc(group.quantity)}</small>` : ''}</strong><span class="pbi-evidence-strikes">${group.details.map(detail => `<span class="pbi-evidence-tag">${esc(detail)}</span>`).join('')}</span></div>`).join('');
      const quotes = [...(r.matched_quotes || [])].sort((x, y) => RFQStructureSorting.compareTenors(String(x.label).split(' · ')[0], String(y.label).split(' · ')[0]) || String(x.label).localeCompare(String(y.label), undefined, {numeric: true}));
      const hasPrices = quotes.some(q => (q.a?.raw_premium ?? q.a?.premium) != null || (q.b?.raw_premium ?? q.b?.premium) != null);
      const terms = quotes.flatMap(q => [q.a, q.b]).find(value => value?.rfq_t);
      const blast = terms ? (String(terms.rfq_t).includes('T') ? RFQDates.dateTime(terms.rfq_t) : (terms.date ? RFQDates.date(terms.date) + ' ' : '') + terms.rfq_t + ' MYT') : null;
      const timing = timingReady && finiteTime(r.quote_time_difference_seconds) ? `<p class="pbi-evidence-note">Timed structures: ${r.timestamp_coverage?.matched ?? '—'} / ${r.shared_count ?? r.timestamp_coverage?.total ?? '—'} · Largest arrival gap: ${formatGapMinSec(r.max_abs_gap_seconds)}. Timing is an average over matched structures; individual quote orders may differ.</p>` : '<p class="pbi-evidence-note">No matched arrival gap: both counterparties’ quote times and the updated timing formula are required.</p>';
      const details = hasPrices ? `<details class="pbi-quote-observations"><summary>View prices &amp; quote times · ${esc(RFQDates.sessionId(r.session_id))}</summary>
        ${blast ? `<p class="pbi-evidence-note">RFQ.T: ${esc(blast)}</p>` : ''}${timing}
        <div class="pbi-table-wrap pbi-quote-table-wrap"><table class="pbi-quote-table"><thead><tr><th scope="col">Structure</th><th scope="col">${esc(a)} (USD/bbl)</th><th scope="col">${esc(a)} RFQ.A</th><th scope="col" class="pbi-quote-peer">${esc(b)} (USD/bbl)</th><th scope="col">${esc(b)} RFQ.A</th><th scope="col" title="Premium difference A − B in USD/bbl. Negative means A is cheaper.">A − B</th></tr></thead><tbody>${quotes.map(q => {
          // Use the backend's exact Decimal difference. Subtracting JavaScript
          // floats again can turn a 0.001 boundary tie into a coloured win/loss.
          const difference = q.raw_advantage ?? q.advantage;
          const comparable = finitePrice(q.a?.raw_premium ?? q.a?.premium) && finitePrice(q.b?.raw_premium ?? q.b?.premium) && finitePrice(difference);
          const aTone = !comparable ? null : compareDecimals(difference, '-0.001') < 0 ? 'cheaper' : compareDecimals(difference, '0.001') > 0 ? 'dearer' : 'tie';
          const bTone = aTone === 'cheaper' ? 'dearer' : aTone === 'dearer' ? 'cheaper' : aTone;
          return `<tr class="pbi-quote-observation"><th scope="row"><strong class="pbi-quote-structure">${esc(q.label)}</strong></th>${quoteCells(a, q.a, aTone, b, false)}${quoteCells(b, q.b, bTone, a, true)}<td class="pbi-quote-diff"><span ${differenceAttributes(difference)}>${differenceText(difference)}</span></td></tr>`;
        }).join('')}</tbody></table></div></details>`
        : '<p class="pbi-evidence-note">Underlying prices were not supplied by this server. Refresh after restarting the updated backend.</p>';
      return `<tr><td data-label="RFQ session">${esc(RFQDates.sessionId(r.session_id))}</td><td data-label="Common structures"><div class="pbi-evidence-structures">${structureRows || '—'}</div></td><td data-label="Matched quotes">${r.shared_count ?? '—'}</td><td data-label="Price difference: A − B"><span ${differenceAttributes(r.raw_advantage ?? r.advantage)}>${differenceText(r.raw_advantage ?? r.advantage)}</span></td>${hasTiming ? `<td data-label="Quote timing">${esc(quoteTimingText(r.quote_time_difference_seconds))}</td>` : ''}</tr>
        <tr class="pbi-evidence-detail-row"><td colspan="${columns}">${details}</td></tr>`;
    }).join('');
    return `${heading}<div class="pbi-evidence-summary"><div><span>Session results</span><strong>${pair.wins} won · ${pair.losses} lost · ${pair.ties} tied</strong></div>
      <div><span>Matched quote count</span><strong>${count} RFQ × structures</strong></div><div><span>Median price difference</span><strong ${differenceAttributes(pair.raw_median_advantage ?? pair.median_advantage)}>${differenceText(pair.raw_median_advantage ?? pair.median_advantage)} USD/bbl</strong></div><div><span>Mean price difference</span><strong ${differenceAttributes(pair.raw_mean_advantage ?? pair.mean_advantage)}>${differenceText(pair.raw_mean_advantage ?? pair.mean_advantage)} USD/bbl</strong></div></div>
      <p class="pbi-evidence-note">A = ${esc(a)}; B = ${esc(b)}. Negative = A cheaper; positive = A more expensive. Indicative quotes; times may differ.${pair.shared_sessions < 5 ? ' Early sample: fewer than 5 shared RFQs.' : ''}</p>
      <details class="pbi-evidence-counts"><summary>Structure results</summary>${pair.structure_wins ?? '—'} won · ${pair.structure_losses ?? '—'} lost · ${pair.structure_ties ?? '—'} tied. RFQ × structure observations, not independent samples.</details>
      ${hasTiming && !timingReady ? '<p class="deployment-warning" role="alert">Quote timing unavailable. Restart the updated application and refresh this page; the server must confirm A − B. Recorded prices and quote times remain available.</p>' : ''}
      ${!hasTiming && evidence.length ? '<p class="pbi-evidence-note">Matched quote times are unavailable. Quote timing column is omitted.</p>' : ''}
      ${evidence.length ? `<div class="pbi-table-wrap pbi-evidence-wrap"><table class="pbi-table pbi-evidence-table${hasTiming ? ' pbi-evidence-table--timed' : ''}"><thead><tr><th>RFQ session (DDMMYYYY-NN)</th><th>Common structures</th><th>Matched quotes</th><th title="Mean premium difference over common exact structures. Negative means A is cheaper.">Price difference: A − B (USD/bbl)</th>${hasTiming ? '<th title="Mean quote time difference relative to B, over matched structures with both timestamps. A − B; positive means A later, negative means A earlier. Individual quote orders may differ.">Quote timing</th>' : ''}</tr></thead><tbody>${rows}</tbody></table></div>` : '<p class="pbi-evidence-note">Session details unavailable from this server. Restart the updated application.</p>'}`;
  }

  function historical(data) {
    updateMetricAvailability(data, 'history');
    destroy();
    const historyRows = [...data.rows].sort((a,b) => compareMetric(a, b, activeMetric, true));
    let isBestMetric = activeMetric === 'best';
    let isPremiumMetric = activeMetric === 'premium';
    const quotedObservations=data.observations.filter(r=>r.source==='Quoted');
    const premiumAllowed = !isPremiumMetric || data.premium_comparable === true;
    const observations = premiumAllowed ? data.observations.filter(r=>metricValue(r, activeMetric) !== null) : [];
    const matched = premiumAllowed ? historyRows.filter(r=>metricValue(r, activeMetric, true) !== null) : [];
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
    const pooledQuotes = data.method?.weighting === 'equal_per_eligible_quote';
    const meanWeighting = pooledQuotes ? 'Each eligible quote has equal weight' : 'Each RFQ has equal weight';
    const metricSub = `${meanWeighting} · ${isBestMetric ? 'Mean distance from the session best; rounded zero does not imply a win' : 'Sample count indicated'} · Bar colours identify counterparties`;
    const metricColHeader = isPremiumMetric ? 'Mean Premium' : isBestMetric ? 'Mean Δ vs Best' : 'Mean Δ vs BBG';
    const obsColHeader = isPremiumMetric ? 'Quoted Premium (USD/bbl)' : isBestMetric ? 'Δ vs Best (USD/bbl)' : 'Δ vs BBG (USD/bbl)';
    const trendTitle = isPremiumMetric ? 'Direct Premium Trend by RFQ' : isBestMetric ? 'Δ vs Best by RFQ' : 'Δ vs BBG by RFQ';
    const trendSub = isPremiumMetric ? 'Imported direct prices · CP colours remain stable across views' : isBestMetric ? 'Dashed line is Lowest comparable quote (0.00) · Multi-line indicator filter on right' : 'Dashed line is BBG (0.00) · Multi-line indicator filter on right';
    const baselineLabel = isPremiumMetric ? null : isBestMetric ? 'Lowest comparable quote baseline (0.00)' : 'Bloomberg reference (0.00)';

    const sortedRows = premiumAllowed ? historyRows : [];
    const sortedMatched = matched;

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
                  <th>Median response (HH:MM:SS)</th>
                  <th>P90 response (HH:MM:SS)</th>
                </tr>
              </thead>
              <tbody>
                ${sortedRows.map(r=>{
                  let pill = '—';
                  const value = metricRaw(r, activeMetric, true);
                  if (value != null) {
                    pill = isPremiumMetric ? `<span class="pbi-pill pbi-premium-value">${num(value)}</span>`
                      : `<span class="pbi-pill ${deltaClass(value, activeMetric)}">${signed(value)}</span>`;
                  }
                  return `<tr data-cp="${esc(r.cp)}">
                    <th scope="row" class="pbi-cp-cell">${cpLabel(r.cp)}</th>
                    <td>${isdaBadge(r.cp, false, r.isda_category)}</td>
                    <td>${pill}</td>
                    <td><strong>${sampleCount(r)}</strong> / ${data.rfqs}</td>
                    <td>${duration(r.raw_median_seconds ?? r.median_seconds)}</td>
                    <td>${duration(r.raw_p90_seconds ?? r.p90_seconds)}</td>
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
                  const dist = distributionValue(r, activeMetric);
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
          <p class="pbi-pairwise-selection" data-pair-selection hidden></p>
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
        ${card('Historical averaging', pairwiseView ? 'Equal per RFQ' : pooledQuotes ? 'Equal per quote' : 'Equal per RFQ', pairwiseView ? 'One outcome per shared RFQ; tie tolerance applies' : pooledQuotes ? 'Pooled eligible quotes; trends and box samples remain per RFQ' : 'Each eligible RFQ counts once per CP', 'amber')}
      </div>
      ${!pairwiseView && !observations.length ? `<div class="deployment-warning" role="status"><span>${quotedObservations.length ? `<strong>${quotedObservations.length} quoted CP/RFQ records are available</strong>, but none are eligible for ${isBestMetric ? 'peer' : 'Bloomberg'} comparison.` : 'No eligible price observations are available.'}</span></div>` : ''}

      <!-- Sub-view Navigation Bar -->
      <div class="pbi-subview-bar" role="group" aria-label="Historical Views">
        <button type="button" class="pbi-subview-btn ${activeHistorySubView === 'rankings' ? 'is-active' : ''}" data-subview="rankings">
          <span>Rankings</span>
        </button>
        <button type="button" class="pbi-subview-btn ${activeHistorySubView === 'distribution' ? 'is-active' : ''}" data-subview="distribution">
          <span>Distribution</span>
        </button>
        <button type="button" class="pbi-subview-btn ${activeHistorySubView === 'pairwise' ? 'is-active' : ''}" data-subview="pairwise">
          <span>Head-to-head</span>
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
      redrawDistribution = () => renderBoxPlotCanvas('tdBoxPlot', sortedMatched, isPremiumMetric, isBestMetric);
      redrawDistribution();
      const canvas = el('tdBoxPlot');
      let previousWidth = canvas.parentElement.clientWidth;
      distributionObserver = new ResizeObserver(entries => {
        const width = canvas.parentElement.clientWidth;
        if (Math.abs(width - previousWidth) > 1) {
          previousWidth = width;
          redrawDistribution?.();
        }
      });
      distributionObserver.observe(canvas.parentElement);
      bindTableEvents();
      return;
    }

    if (activeHistorySubView === 'pairwise') {
      const markPair = (a, b, scrollEvidence) => {
        const pair = data.pairwise?.[a]?.[b];
        const buttons = [...el('tdResults').querySelectorAll('[data-pair-a]')];
        const chosen = buttons.find(node => node.dataset.pairA === a && node.dataset.pairB === b);
        buttons.forEach(node => {
          const on = node === chosen && !!pair;
          node.classList.toggle('is-selected', on);
          node.setAttribute('aria-pressed', String(on));
          node.closest('td')?.classList.toggle('is-selected', on);
        });
        el('tdResults').querySelectorAll('.is-selected-axis').forEach(node => node.classList.remove('is-selected-axis'));
        const chip = el('tdResults').querySelector('[data-pair-selection]');
        if (!pair || !chosen) {
          activePairSelection = null;
          if (chip) { chip.hidden = true; chip.textContent = ''; }
          return;
        }
        activePairSelection = {a, b};
        const cell = chosen.closest('td');
        chosen.closest('tr')?.querySelector('th')?.classList.add('is-selected-axis');
        const headers = chosen.closest('table')?.querySelectorAll('thead th');
        if (headers && cell) headers[cell.cellIndex]?.classList.add('is-selected-axis');
        const value = chosen.querySelector('.pbi-matrix-win-val')?.textContent || '';
        if (chip) {
          chip.hidden = false;
          chip.textContent = `Selected ${a} vs ${b}${value ? ' · ' + value : ''}`;
        }
        const target = el('tdPairEvidence');
        target.innerHTML = pairwiseEvidenceHtml(pair, a, b);
        if (scrollEvidence) {
          target.focus({preventScroll: true});
          target.scrollIntoView({block: 'nearest'});
        }
      };
      el('tdResults').querySelectorAll('[data-pair-a]').forEach(button => {
        button.addEventListener('click', () => markPair(button.dataset.pairA, button.dataset.pairB, true));
      });
      if (activePairSelection) markPair(activePairSelection.a, activePairSelection.b, false);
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
              const value = metricRaw(r, activeMetric);
              if (value != null) {
                pill = isPremiumMetric ? `<span class="pbi-pill pbi-premium-value">${num(value)}</span>`
                  : `<span class="pbi-pill ${deltaClass(value, activeMetric)}">${signed(value)}</span>`;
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

  function recolor() {
    const light = document.documentElement.getAttribute('data-theme') === 'light';
    const color = light ? '#475569' : '#94a3b8';
    const grid = light ? '#e2e8f0' : '#1e293b';
    const tooltip = light ? '#0f172a' : '#1e293b';
    charts.forEach(chart => {
      try {
        const plugins = chart.options.plugins || {};
        if (plugins.legend?.labels) plugins.legend.labels.color = color;
        if (plugins.tooltip) plugins.tooltip.backgroundColor = tooltip;
        Object.values(chart.options.scales || {}).forEach(scale => {
          if (scale.ticks) scale.ticks.color = color;
          if (scale.grid && scale.grid.display !== false) scale.grid.color = grid;
          if (scale.title) scale.title.color = color;
        });
        chart.update('none');
      } catch (_) {}
    });
    redrawDistribution?.();
    el('tdResults')?.querySelectorAll('[data-heat-value]').forEach(cell => {
      cell.style.cssText = pairMetricColour(cell.dataset.heatValue, cell.dataset.heatMode, Number(cell.dataset.heatLimit));
    });
  }

  window.TreasuryDashboard={
    recolor,
    invalidate() { dataRevision++; paintedKey = ''; sequence++; },
    async render(session, options = {}) {
      mount();
      window.RFQAnalysisScope?.mount();
      if(session) this.session=session;
      session=this.session || {};
      const urlParams = readUrlParams();
      const mode = session.structure_schema_version === 2 || Array.isArray(session.delivery_periods) ? 'flexible' : 'atm';
      if (historyMode !== null && historyMode !== mode) resetHistorySelection();
      historyMode = mode;

      if(!initialParamsApplied || session.session_id!==this.sessionId) {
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
        if (!initialParamsApplied) {
          const date = businessDate(session);
          legacyHistoryRange = !urlParams.period && (urlParams.from !== null || urlParams.to !== null);
          el('tdPeriodScope').value = urlParams.from !== null || urlParams.to !== null ? 'custom'
            : ['monthly', 'mtd', 'ytd', 'custom'].includes(urlParams.period) ? urlParams.period : 'monthly';
          el('tdPeriodMonth').value = urlParams.month || date.slice(0,7);
          el('tdPeriodAsOf').value = urlParams.dateTo ?? date;
          el('tdFrom').value = urlParams.from ?? (legacyHistoryRange ? '' : date.slice(0,7) + '-01');
          el('tdTo').value = urlParams.to ?? (legacyHistoryRange ? '' : date);
          historySessionIds = urlParams.sessionIds === null ? null : new Set(urlParams.sessionIds);
          renderHistorySessions();
        }
        if (!initialParamsApplied && urlParams.metric && ['bbg', 'best', 'premium'].includes(urlParams.metric)) {
          activeMetric = urlParams.metric;
        }
        updateMetricUI();
        initialParamsApplied = true;
      }

      const view=el('tdScope').value;
      configureScopeControls(session, view);
      const history=view==='history';
      syncHistoryPeriodControls();
      const selectionKey = JSON.stringify([historyMode, historyPeriodParams().toString()]);
      if (historySelectionKey !== null && historySelectionKey !== selectionKey) resetHistorySelection();
      historySelectionKey = selectionKey;
      const paintKey = dashboardFingerprint() + '|' + activeMetric;
      if (!options.force && lastData && paintedKey === paintKey && el('tdResults')?.childElementCount) {
        return;
      }
      paintedKey = '';
      const token=++sequence; lastView=history?'history':'daily'; lastData=null; destroy(); el('tdResults').replaceChildren();
      el('tdStatus').textContent='Loading…';

      el('tdMethodBody').replaceChildren();

      updateContextBadge(session, view);
      el('tdPeriodLabel').textContent = '';

      const problem = history ? historyPeriodProblem() : '';
      if (problem || (history && historySessionIds !== null && !historySessionIds.size)) {
        const message = problem || 'No RFQs selected. Choose at least one RFQ to see History.';
        el('tdStatus').textContent = message;
        el('tdResults').innerHTML = `<p class="td-history-empty" role="status">${esc(message)}</p>`;
        renderHistorySessions();
        syncUrlParams(view, session);
        return;
      }

      const params=new URLSearchParams({scope:history?'history':'daily',tenor:el('tdTenor').value,band:el('tdBand').value,from:el('tdFrom').value,to:el('tdTo').value});
      if (history) {
        params.delete('from'); params.delete('to');
        historyPeriodParams().forEach((value, key) => params.set(key, value));
        if (historySessionIds !== null) params.set('session_ids', [...historySessionIds].join(','));
      }
      const isFlexible = session.structure_schema_version === 2 || Array.isArray(session.delivery_periods);
      const exactHistory = history && isFlexible;
      if (exactHistory) {
        params.delete('tenor'); params.delete('band');
        params.set('structure_key', el('tdExactScope').value);
      } else if (isFlexible) {
        params.delete('tenor'); params.delete('band');
        params.set('structure_id', el('tdDailyStructure').value);
      }

      let fingerprint = dashboardFingerprint();
      const isCurrent = () => token === sequence && fingerprint === dashboardFingerprint();
      try {
        const path = '/api/dashboard?'+params;
        const res=await fetch(window.RFQAnalysisScope?.url(path) || path); const data=await res.json();
        if (!isCurrent()) return;
        if(!res.ok || data.error) throw Error(data.error || 'Analytics request failed');
        window.RFQAnalysisScope?.learn(data.analysis_scope, 'analytics');
        // Make the current response authoritative before either renderer uses
        // helpers such as getCpClassification(). This also prevents first-load
        // category labels and tooltips from falling back to Unclassified.
        lastData=data;
        if (history) {
          const sessions = data.available_sessions || [];
          // Labels resolve against the full session picker; filtering the
          // catalogue must not renumber an RFQ that the user already knows.
          historySessions = [...sessions].sort((a, b) => String(b.date).localeCompare(String(a.date))
            || Number(b.exercise_sequence || 1) - Number(a.exercise_sequence || 1));
          historySessionsReady = true;
          renderHistorySessions();
            if (data.report_period) {
            const periodLabel = data.report_period.period_label || '';
            el('tdPeriodLabel').textContent = el('tdPeriodScope')?.value === 'monthly' ? '' : periodLabel;
            if (el('tdPeriodScope').value !== 'custom') {
              el('tdFrom').value = data.report_period.date_from || '';
              el('tdTo').value = data.report_period.date_to || '';
            }
          }
        }
        if (exactHistory) {
          const options = '<option value="">All structures</option>' +
            (data.structure_choices || []).map(c => `<option value="${esc(c.key)}">${esc(c.label)}</option>`).join('');
          if (el('tdExactScope').innerHTML !== options) el('tdExactScope').innerHTML = options;
          el('tdExactScope').value = data.selected_structure_key || '';
        }
        fingerprint = dashboardFingerprint();
        updateContextBadge(session, view, data);
        if(history) {
          historical(data);
        } else {
          daily(data);
        }
        renderMethodDetails(data);
        el('tdStatus').textContent=`Updated ${new Date().toLocaleTimeString()} · USD/bbl`;
        paintedKey = dashboardFingerprint() + '|' + activeMetric;
        syncUrlParams(view, session);
      } catch(error) {
        if(isCurrent()) {
          lastData = null;
          const notice = globalThis.RFQUI?.errorMessage(error) || error.message;
          el('tdStatus').textContent = `Error: ${notice}`;
          el('tdResults').innerHTML = `<p class="deployment-warning" role="alert">${esc(notice)}</p>`;
        }
      }
    },
    highlightCp,
    clearHighlight
  };
  window.addEventListener('rfq:themechange', recolor);
  window.addEventListener('rfq:session-updated', () => window.TreasuryDashboard.invalidate());
})();
