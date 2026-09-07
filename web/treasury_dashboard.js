/* Presentation only: financial aggregates are supplied by /api/dashboard. */
(function () {
  let charts = [], sequence = 0, mounted = false, lastData = null, lastView = 'daily', activeHighlightedCp = null, initialParamsApplied = false;
  const esc = v => String(v ?? '—').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
  const num = (v, digits=3) => v == null || !Number.isFinite(Number(v)) ? '—' : Number(v).toFixed(digits);
  const signed = v => v == null ? '—' : `${v > 0 ? '+' : ''}${num(v)}`;
  const minutes = v => v == null ? '—' : `${num(v/60,1)} min`;
  const el = id => document.getElementById(id);
  function destroy() { charts.forEach(c=>c.destroy()); charts=[]; }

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

  function syncUrlParams(view, currentSession) {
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
        const trendSelect = el('tdTrendCp');
        if (trendSelect) {
          const selected = Array.from(trendSelect.selectedOptions).map(o=>o.value);
          if (selected.length) url.searchParams.set('cps', selected.join(','));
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
    el('analyticsTab').innerHTML = `<section class="treasury-dashboard">
      <header class="td-heading"><div><span class="td-eyebrow">BRENT APO · INDICATIVE PRICING</span><h2>Treasury analytics</h2><p>Compare quotes. Review counterparty consistency.</p></div><div class="td-heading-actions"><button class="btn btn-outline" id="tdPrint">📄 Executive PDF Snapshot</button><button class="btn btn-outline" id="tdExport" disabled>Export visible CSV</button><button class="btn btn-outline" id="tdRefresh">Refresh data</button></div></header>
      <div class="td-controls">
        <label><span id="tdScopeLabel">View</span><select id="tdScope"><option value="daily">RFQ Comparison</option><option value="package">Package Overview</option><option value="history">Historical CP Performance</option></select></label>
        <label><span id="tdTenorLabel">Tenor</span><select id="tdTenor"></select></label>
        <label><span id="tdBandLabel">ATM put spread width</span><select id="tdBand"></select></label>
        <label class="td-period" hidden>From<input type="date" id="tdFrom"></label><label class="td-period" hidden>To<input type="date" id="tdTo"></label>
      </div>
      <p id="tdContext" class="td-context"></p><p id="tdStatus" role="status" aria-live="polite"></p>
      <details id="tdMethodDetails" class="td-method-details" hidden><summary>Method &amp; data quality</summary><div id="tdMethodBody"></div></details>
      <div id="tdResults"></div>
    </section>`;
    const urlParams = readUrlParams();
    if (urlParams.view && ['daily','package','history'].includes(urlParams.view)) {
      el('tdScope').value = urlParams.view;
    }
    ['tdScope','tdTenor','tdBand','tdFrom','tdTo'].forEach(id=>el(id).addEventListener('change',()=>window.TreasuryDashboard.render()));
    el('tdRefresh').addEventListener('click',()=>window.TreasuryDashboard.render());
    el('tdExport').addEventListener('click', exportVisibleCsv);
    el('tdPrint').addEventListener('click', () => window.print());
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
    if(view==='package') {
      el('tdTenorLabel').textContent='Package tenor scope';
      el('tdBandLabel').textContent='ATM put spread width';
      selectOptions('tdTenor',['monthly','quarterly','all'], preferTenor);
      selectOptions('tdBand',['both',...bands], preferBand);
    } else if(view==='history') {
      el('tdTenorLabel').textContent='Historical scope';
      el('tdBandLabel').textContent='ATM put spread width';
      selectOptions('tdTenor',['monthly','quarterly',...(session.tenors || [])], preferTenor);
      selectOptions('tdBand',bands, preferBand);
    } else {
      el('tdTenorLabel').textContent='Tenor';
      el('tdBandLabel').textContent='ATM put spread width';
      selectOptions('tdTenor',session.tenors || [], preferTenor);
      selectOptions('tdBand',bands, preferBand);
    }
  }

  function card(title,value,sub) { return `<article class="td-kpi"><span>${esc(title)}</span><strong>${esc(value)}</strong><small>${esc(sub)}</small></article>`; }
  function panel(title,id,description) { return `<article class="td-panel"><h3>${esc(title)}</h3><p>${esc(description)}</p><div class="td-chart"><canvas id="${id}" role="img" aria-label="${esc(title)}. Exact values in the table below."></canvas></div></article>`; }
  function methodText(data) {
    const method = data?.method && typeof data.method === 'object' ? data.method : {};
    return [method.mode, method.weighting, method.eligibility, method.scope].filter(Boolean).join(' · ') || data?.method_note || 'Not available';
  }

  function renderMethodDetails(data) {
    const details=el('tdMethodDetails'), body=el('tdMethodBody');
    if(!details || !body) return;
    const method=data?.method && typeof data.method === 'object' ? data.method : {};
    const quality=data?.quality || {};
    const rows=Object.entries(quality).map(([key,value])=>`<tr><th scope="row">${esc(key.replaceAll('_',' '))}</th><td>${esc(typeof value === 'object' ? JSON.stringify(value) : value)}</td></tr>`).join('');
    const hasAuditRecords = (quality.explicit_declines > 0 || quality.uninvited_counterparties > 0);
    const auditWarning = hasAuditRecords
      ? `<p class="td-method-warning" style="border-left-color:#059669;color:#047857;background:rgba(5,150,105,0.08);padding:8px 12px;border-radius:4px;"><strong>Audit Governance Verified:</strong> Formal passes and uninvited panel dispositions are stored in session audit history. Official Engagement Rate: <strong>${Math.round((quality.official_response_rate || 0)*100)}%</strong> (${quality.panel_participating} / ${quality.panel_invited} invited).</p>`
      : `<p class="td-method-warning">Participation dispositions (Pass / Declined or Not Invited) can be recorded directly using the dropdowns in the table.</p>`;

    body.innerHTML=`<p>${esc(data?.method_note || methodText(data))}</p>
      <div class="td-table-wrap"><table><tbody>
        <tr><th scope="row">Calculation version</th><td>${esc(data?.calculation_version || method.calculation_version || '2026.09.07.1')}</td></tr>
        <tr><th scope="row">Eligibility</th><td>${esc(method.eligibility || 'Unavailable')}</td></tr>
        <tr><th scope="row">Weighting</th><td>${esc(method.weighting || 'Not applicable')}</td></tr>
        <tr><th scope="row">Official Panel Engagement Rate</th><td><strong>${quality.official_response_rate != null ? Math.round(quality.official_response_rate * 100) + '%' : '100%'}</strong> (${quality.panel_participating ?? quality.direct_quotes} engaged / ${quality.panel_invited ?? quality.rows} invited)</td></tr>
        ${rows}
      </tbody></table></div>
      ${auditWarning}`;
    details.hidden=false;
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
    const color=light?'#334155':'#cbd5e1';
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
        legend: { display: datasets.length > 1, labels: { color } },
        tooltip: { enabled: true }
      },
      scales: {
        x: { ticks: { color }, grid: { color: light ? '#e2e8f0' : '#334155' } },
        y: { ticks: { color }, grid: { display: false } }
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
    const color=document.documentElement.getAttribute('data-theme')==='light'?'#334155':'#cbd5e1';
    return {
      indexAxis:'y',
      plugins:{legend:{display:false}},
      scales:{
        x:{ticks:{color},title:{display:true,text:'Δ vs BBG (USD/bbl)',color}},
        y:{ticks:{color},grid:{display:false}}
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
      <div class="td-kpis">
        ${card('Lowest matched premium',best?`${num(best.premium)} USD/bbl`:'Unavailable',best?best.cp:'Matching strikes required')}
        ${card('Difference vs BBG',best?`${signed(best.delta)} USD/bbl`:'Unavailable','CP premium − benchmark; indicative')}
        ${card('Panel response rate',responseRateText, q.explicit_declines ? `${q.explicit_declines} explicit pass recorded` : 'Direct responses / displayed panel')}
        ${card('Matched quote dispersion',spread==null?'Unavailable':`${num(spread)} USD/bbl`,`${matched.length} quotes with BBG-matched strikes`)}
      </div>
      <p class="td-note">Price rank is conditional on matching strikes. Review reference prices, valuation times and contract conventions before interpreting a pricing advantage. Calculated quotes are excluded.</p>
      <div class="td-charts">${panel('Premium difference vs BBG · USD/bbl','tdPrices','Matching strikes only · zero is the BBG reference · lower is cheaper')}${panel('Response duration vs premium difference','tdLatency','Minutes from RFQ · USD/bbl vs BBG · timing can reflect market movement')}</div>
      <article class="td-panel"><h3>Quote details · ${esc(el('tdTenor').value)} · ${esc(el('tdBand').selectedOptions[0]?.textContent)}</h3>
      <p>BBG net premium: ${num(data.benchmark.premium)} USD/bbl · Strikes: ${num(data.benchmark.atm_strike)} / ${num(data.benchmark.lower_strike)} · Valuation time: ${esc(data.benchmark.timestamp || 'Unavailable')}</p>
      <div class="td-table-wrap"><table><thead><tr>${['Counterparty','Upper / lower strike','Swap reference','Net premium','Δ vs BBG','Response','Arrival','Source / comparison'].map(t=>`<th>${t}</th>`).join('')}</tr></thead><tbody>${data.rows.map(r=>{
        const isNonQuoted = ['Unavailable', 'Declined', 'Uninvited'].includes(r.source);
        const dispSelect = isNonQuoted ? `
          <select class="td-disposition-select" data-cp="${esc(r.cp)}" title="Set participation disposition">
            <option value="" ${!r.disposition ? 'selected' : ''}>No response</option>
            <option value="declined" ${r.disposition==='declined' ? 'selected' : ''}>Pass / Declined</option>
            <option value="uninvited" ${r.disposition==='uninvited' ? 'selected' : ''}>Not invited</option>
          </select>
        ` : '';
        return `<tr data-cp="${esc(r.cp)}"><th scope="row">${esc(r.cp)}</th><td>${num(r.upper)} / ${num(r.lower)}</td><td>${num(r.swap)}</td><td>${num(r.premium)}</td><td>${signed(r.delta)}</td><td>${minutes(r.seconds)}</td><td>${esc(r.arrival)}</td><td>${esc(r.status)}${dispSelect}</td></tr>`;
      }).join('')}</tbody></table></div></article>
      ${signoffHtml()}`;
    chart('tdPrices','bar',matched.map(r=>r.cp),[{label:'Δ vs BBG (USD/bbl)',data:matched.map(r=>r.delta),backgroundColor:matched.map(r=>r.delta<0?'#059669':'#64748b')}],barOptions());
    const points=matched.filter(r=>r.seconds!=null).map(r=>({x:r.seconds/60,y:r.delta,cp:r.cp}));
    chart('tdLatency','scatter',[],[{label:'Response minutes / Δ USD/bbl',data:points,backgroundColor:'#0284c7'}],{plugins:{legend:{display:false},tooltip:{callbacks:{label:c=>`${c.raw.cp}: ${num(c.raw.x,1)} min · ${signed(c.raw.y)} USD/bbl`}}},scales:{x:{title:{display:true,text:'Response duration (minutes)'},beginAtZero:true},y:{title:{display:true,text:'Δ vs BBG (USD/bbl)'}}}});
    if(!matched.length) el('tdPrices').parentElement.insertAdjacentHTML('beforeend','<p class="td-empty">No quotes with matching benchmark strikes.</p>');
    if(!points.length) el('tdLatency').parentElement.insertAdjacentHTML('beforeend','<p class="td-empty">No comparable quotes with valid response times.</p>');
    bindTableEvents();
  }

  function historical(data) {
    const matched=data.rows.filter(r=>r.delta!=null), observations=data.observations.filter(r=>r.comparable);
    const urlParams = readUrlParams();
    const defaultCps = urlParams.cps || matched.slice(0,4).map(r=>r.cp);
    el('tdResults').innerHTML=`
      ${printHeaderHtml(window.TreasuryDashboard.session, data, `Historical Performance · ${esc(el('tdTenor').value)} · ${esc(el('tdBand').selectedOptions[0]?.textContent)}`)}
      <div class="td-kpis">${card('RFQs in scope',data.rfqs,'Selected tenor and width requested')}${card('Matched observations',observations.length,'Direct quotes with BBG-matched strikes')}${card('Counterparties compared',matched.length,'At least one matched observation')}${card('Weighting','Equal / RFQ','One tenor and width; no blended premiums')}</div>
      <p class="td-note">${esc(data.method_note || data.method)}</p>
      <div class="td-charts">${panel('Average premium difference vs BBG · USD/bbl','tdPrices','Each eligible RFQ has equal weight. Sample counts appear in the table.')}${panel('Pricing difference trend by RFQ · USD/bbl','tdTrend','Select up to four counterparties. Zero is the Bloomberg reference.')}</div>
      <label class="td-trend-select">Trend counterparties <small>Ctrl/Cmd-click to select up to 4</small><select id="tdTrendCp" multiple size="5">${matched.map((r)=>`<option value="${esc(r.cp)}" ${defaultCps.includes(r.cp)?'selected':''}>${esc(r.cp)} · n=${r.samples}</option>`).join('')}</select></label>
      <article class="td-panel"><h3>Counterparty performance</h3><p>Responses are counts across in-scope RFQs; invitation records are unavailable. P90 uses the nearest-rank method.</p><div class="td-table-wrap"><table><thead><tr>${['Counterparty','Mean Δ vs BBG','Matched RFQs','Direct responses','Median response','P90 response'].map(t=>`<th>${t}</th>`).join('')}</tr></thead><tbody>${data.rows.map(r=>`<tr data-cp="${esc(r.cp)}"><th scope="row">${esc(r.cp)}</th><td>${signed(r.delta)}</td><td>${r.samples} / ${data.rfqs}</td><td>${r.responses}</td><td>${minutes(r.median_seconds)}</td><td>${minutes(r.p90_seconds)}</td></tr>`).join('')}</tbody></table></div></article>
      <article class="td-panel"><h3>Trend observations</h3><div id="tdObservations" class="td-table-wrap"></div></article>
      ${signoffHtml()}`;
    chart('tdPrices','bar',matched.map(r=>`${r.cp} (n=${r.samples})`),[{label:'Mean Δ (USD/bbl)',data:matched.map(r=>r.delta),backgroundColor:matched.map(r=>r.delta<0?'#059669':'#64748b')}],barOptions());
    function trend() {
      const existingTrendChart = charts.find(c => c.canvas?.id === 'tdTrend');
      if(existingTrendChart) {
        charts = charts.filter(c => c !== existingTrendChart);
        existingTrendChart.destroy();
      }
      const select=el('tdTrendCp');
      const selectedCps=Array.from(select.selectedOptions).map(o=>o.value).slice(0,4);
      if (Array.from(select.selectedOptions).length > 4) Array.from(select.options).forEach(o=>{ if(!selectedCps.includes(o.value)) o.selected=false; });
      const selected=observations.filter(r=>selectedCps.includes(r.cp)).sort((a,b)=>String(a.date).localeCompare(String(b.date)) || String(a.session_id).localeCompare(String(b.session_id)));
      const labels=[...new Set(selected.map(r=>r.session_id))];
      const palette=['#0284c7','#d97706','#059669','#7c3aed'];
      const datasets=selectedCps.map((cp,i)=>({label:cp,data:labels.map(sid=>{const row=selected.find(r=>r.cp===cp&&r.session_id===sid);return row?Number(row.raw_delta ?? row.delta):null;}),borderColor:palette[i],backgroundColor:palette[i],pointRadius:4,tension:0,spanGaps:false}));
      datasets.push({label:'Bloomberg reference',data:labels.map(()=>0),borderColor:'#64748b',borderDash:[5,4],pointRadius:0,borderWidth:1.5});
      chart('tdTrend','line',labels,datasets);
      el('tdObservations').innerHTML=`<table><thead><tr><th>RFQ</th><th>Date</th><th>Counterparty</th><th>Δ vs BBG (USD/bbl)</th></tr></thead><tbody>${selected.map(r=>`<tr data-cp="${esc(r.cp)}"><td>${esc(r.session_id)}</td><td>${esc(r.date)}</td><td>${esc(r.cp)}</td><td>${signed(r.raw_delta ?? r.delta)}</td></tr>`).join('')}</tbody></table>${selected.length?'':'<p>No matched observations for this selection.</p>'}`;
      bindTableEvents();
      syncUrlParams('history', window.TreasuryDashboard.session);
    }
    el('tdTrendCp').addEventListener('change',trend); trend();
    bindTableEvents();
  }

  function historicalCombined(data) {
    const matched=data.rows.filter(r=>r.delta!=null), observations=data.observations || [], quality=data.quality || {}, best=matched[0];
    const urlParams = readUrlParams();
    const defaultCps = urlParams.cps || matched.slice(0,4).map(r=>r.cp);
    el('tdResults').innerHTML=`
      ${printHeaderHtml(window.TreasuryDashboard.session, data, `Combined Historical Performance · ${esc(el('tdTenor').value)} · ${esc(el('tdBand').selectedOptions[0]?.textContent)}`)}
      <div class="td-kpis">${card('RFQs in scope',data.rfqs,'Selected date range and package scope')}${card('Matched RFQs',quality.rfqs_with_matched_data ?? 0,'At least one comparable structure')}${card('Best cumulative Δ',best?signed(best.delta)+' USD/bbl':'Unavailable',best?best.cp:'Comparable data required')}${card('Matched observations',quality.matched_observations ?? 0,`${quality.requested_observations ?? 0} requested observations`)}</div>
      <p class="td-note">${esc(data.method_note || data.method)} Cumulative average is benchmark-relative performance, not total savings or an executable blended premium.</p>
      <div class="td-charts">${panel('Cumulative average Δ vs BBG · USD/bbl','tdPrices','Each RFQ contributes equal weight after the within-RFQ structure average. Negative is below Bloomberg.')}${panel('Cumulative Δ trend by RFQ · USD/bbl','tdTrend','Select up to four counterparties. Dashed zero is the Bloomberg reference.')}</div>
      <label class="td-trend-select">Trend counterparties <small>Ctrl/Cmd-click to select up to 4</small><select id="tdTrendCp" multiple size="5">${matched.map((r)=>`<option value="${esc(r.cp)}" ${defaultCps.includes(r.cp)?'selected':''}>${esc(r.cp)} · n=${r.samples}</option>`).join('')}</select></label>
      <article class="td-panel"><h3>Combined counterparty performance</h3><p>Each RFQ is one observation in the cumulative average. Coverage and response denominators remain visible.</p><div class="td-table-wrap"><table><thead><tr>${['Counterparty','Cumulative avg Δ vs BBG','Matched RFQs','Structure coverage','Direct response RFQs','Median response','P90 response'].map(t=>`<th>${t}</th>`).join('')}</tr></thead><tbody>${data.rows.map(r=>`<tr data-cp="${esc(r.cp)}"><th scope="row">${esc(r.cp)}</th><td>${signed(r.delta)}</td><td>${r.samples} / ${data.rfqs}</td><td>${r.matched_observations} / ${r.requested_observations}${r.coverage == null ? '' : ` (${Math.round(r.coverage*100)}%)`}</td><td>${r.rfqs_with_response}</td><td>${minutes(r.median_seconds)}</td><td>${minutes(r.p90_seconds)}</td></tr>`).join('')}</tbody></table></div></article>
      <article class="td-panel"><h3>RFQ-level observations</h3><div id="tdObservations" class="td-table-wrap"></div></article>
      ${signoffHtml()}`;
    chart('tdPrices','bar',matched.map(r=>`${r.cp} (n=${r.samples})`),[{label:'Cumulative average Δ (USD/bbl)',data:matched.map(r=>r.delta),backgroundColor:matched.map(r=>r.delta<0?'#059669':'#64748b')}],barOptions());
    function trend() {
      const existingTrendChart = charts.find(c => c.canvas?.id === 'tdTrend');
      if(existingTrendChart) {
        charts = charts.filter(c => c !== existingTrendChart);
        existingTrendChart.destroy();
      }
      const select=el('tdTrendCp');
      const selectedCps=Array.from(select.selectedOptions).map(o=>o.value).slice(0,4);
      if (Array.from(select.selectedOptions).length > 4) Array.from(select.options).forEach(o=>{ if(!selectedCps.includes(o.value)) o.selected=false; });
      const selected=observations.filter(r=>selectedCps.includes(r.cp)).sort((a,b)=>String(a.date).localeCompare(String(b.date)) || String(a.session_id).localeCompare(String(b.session_id)));
      const labels=[...new Set(selected.map(r=>r.session_id))];
      const palette=['#0284c7','#d97706','#059669','#7c3aed'];
      const datasets=selectedCps.map((cp,i)=>({label:cp,data:labels.map(sid=>{const row=selected.find(r=>r.cp===cp&&r.session_id===sid);return row?Number(row.raw_delta ?? row.delta):null;}),borderColor:palette[i],backgroundColor:palette[i],pointRadius:4,tension:0,spanGaps:false}));
      datasets.push({label:'Bloomberg reference',data:labels.map(()=>0),borderColor:'#64748b',borderDash:[5,4],pointRadius:0,borderWidth:1.5});
      chart('tdTrend','line',labels,datasets);
      el('tdObservations').innerHTML=`<table><thead><tr><th>RFQ</th><th>Date</th><th>Counterparty</th><th>RFQ average Δ vs BBG (USD/bbl)</th><th>Coverage</th></tr></thead><tbody>${selected.map(r=>`<tr data-cp="${esc(r.cp)}"><td>${esc(r.session_id)}</td><td>${esc(r.date)}</td><td>${esc(r.cp)}</td><td>${signed(r.raw_delta ?? r.delta)}</td><td>${r.matched_count} / ${r.requested_count}</td></tr>`).join('')}</tbody></table>${selected.length?'':'<p>No matched observations for this selection.</p>'}`;
      bindTableEvents();
      syncUrlParams('history', window.TreasuryDashboard.session);
    }
    el('tdTrendCp').addEventListener('change',trend); trend();
    bindTableEvents();
  }

  function packageView(data) {
    const sections=data.sections || [];
    const completeSections=sections.filter(s=>s.best).length;
    const bestComplete=sections.map(s=>s.best).filter(Boolean).sort((a,b)=>(a.avg_delta ?? Infinity)-(b.avg_delta ?? Infinity))[0];
    const cellLabel = status => ({matched:'Matched',quoted_unmatched:'Strike mismatch',declined:'Pass / Declined',uninvited:'Not invited',calculated:'Calculated',no_response:'No response'}[status] || status);
    const cellClass = status => status === 'matched' ? 'is-matched' : status === 'quoted_unmatched' ? 'is-mismatch' : status === 'declined' ? 'is-mismatch' : status === 'calculated' ? 'is-calculated' : 'is-missing';
    const coverageText = r => `${r.matched_count} / ${r.requested_count} (${r.coverage == null ? '—' : `${Math.round(r.coverage * 100)}%`})`;
    el('tdResults').innerHTML=`
      ${printHeaderHtml(window.TreasuryDashboard.session, data, 'Package Overview · Executive RFQ Report')}
      <div class="td-kpis">${card('Package sections',sections.length,'Monthly / quarterly and width sections')}${card('Structures in scope',data.structure_count,'Displayed structures kept separate')}${card('Complete packages',`${completeSections} / ${sections.length}`,'All displayed structures matched')}${card('Best complete Δ',bestComplete?signed(bestComplete.avg_delta)+' USD/bbl':'Unavailable',bestComplete?bestComplete.cp:'Complete coverage required')}</div>
      <p class="td-note">${esc(data.method_note || data.method)} Raw premium is supporting context; the primary combined comparison is average Δ vs BBG. A complete package is required before a counterparty is ranked as a package winner.</p>
      <div class="td-package-grid">${sections.map((s,i)=>`<article class="td-panel td-package-panel"><div class="td-package-header"><div><span class="td-eyebrow">${esc(s.label)}</span><h3>${esc(s.width_label)}</h3><p>${esc(s.tenors.join(' · '))} · ${s.structure_count} structures · ${s.matched_observation_count} / ${s.requested_observation_count} comparable observations</p></div><span class="td-status-pill ${s.best?'td-status-complete':'td-status-partial'}">${s.best?'Complete package available':'No complete package'}</span></div><div class="td-chart td-package-chart"><canvas id="tdPackage${i}" role="img" aria-label="${esc(s.label)} ${esc(s.width_label)} average delta versus Bloomberg"></canvas></div><div class="td-table-wrap"><table><thead><tr>${['Counterparty','Avg Δ vs BBG','Avg premium','Coverage','Status'].map(t=>`<th>${t}</th>`).join('')}</tr></thead><tbody>${s.rows.map(r=>`<tr data-cp="${esc(r.cp)}"><th scope="row">${esc(r.cp)}</th><td>${signed(r.avg_delta)}</td><td>${num(r.avg_premium)}</td><td>${coverageText(r)}</td><td><span class="td-status-text ${r.complete?'is-complete':'is-partial'}">${r.complete?'Complete':'Partial / unmatched'}</span></td></tr>`).join('')}</tbody></table></div><div class="td-coverage"><h4>Structure coverage</h4><div class="td-table-wrap"><table class="td-coverage-matrix"><thead><tr><th>Counterparty</th>${s.structure_keys.map(key=>`<th>${esc(key.replace('|',' · '))}</th>`).join('')}</tr></thead><tbody>${s.matrix.map(row=>`<tr data-cp="${esc(row.cp)}"><th scope="row">${esc(row.cp)}</th>${row.cells.map(cell=>`<td><span class="td-cell-status ${cellClass(cell.status)}" title="${esc(cell.detail || cellLabel(cell.status))}">${esc(cellLabel(cell.status))}</span></td>`).join('')}</tr>`).join('')}</tbody></table></div></div></article>`).join('')}</div>
      ${signoffHtml()}`;
    sections.forEach((s,i)=>{
      const rows=s.rows.filter(r=>r.avg_delta!=null);
      chart(`tdPackage${i}`,'bar',rows.map(r=>r.cp),[{label:'Equal-weight average Δ vs BBG (USD/bbl)',data:rows.map(r=>r.avg_delta),backgroundColor:rows.map(r=>r.complete?(r.avg_delta<0?'#059669':'#0284c7'):'#94a3b8')}],{scales:{x:{title:{display:true,text:'Average Δ vs BBG (USD/bbl)'}}}});
      if(!rows.length) el(`tdPackage${i}`).parentElement.insertAdjacentHTML('beforeend','<p class="td-empty">No positive direct premiums are available for this section.</p>');
    });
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
        const initialView = (!initialParamsApplied && urlParams.view) ? urlParams.view : el('tdScope').value;
        if (!initialParamsApplied && urlParams.view) el('tdScope').value = urlParams.view;
        configureScopeControls(session, initialView, !initialParamsApplied ? urlParams.tenor : null, !initialParamsApplied ? urlParams.band : null);
        el('tdFrom').value = (!initialParamsApplied && urlParams.from) ? urlParams.from : ((session.date || new Date().toISOString().slice(0,10)).slice(0,7)+'-01');
        el('tdTo').value = (!initialParamsApplied && urlParams.to) ? urlParams.to : (session.date || new Date().toISOString().slice(0,10));
        initialParamsApplied = true;
      }

      const view=el('tdScope').value;
      configureScopeControls(session, view);
      const history=view==='history', packageViewActive=view==='package';
      document.querySelectorAll('.td-period').forEach(n=>n.hidden=!history);
      const token=++sequence; lastView=history?'history':packageViewActive?'package':'daily'; lastData=null; destroy(); el('tdResults').replaceChildren(); el('tdMethodDetails').hidden=true; el('tdExport').disabled=true;
      el('tdStatus').textContent='Loading analytics…';
      el('tdContext').textContent=history?`${el('tdFrom').value} to ${el('tdTo').value} · ${el('tdTenor').value}`:packageViewActive?`RFQ ${session.session_id || 'unsaved'} · ${session.date || ''} · Package sections shown separately by tenor and width`:`RFQ ${session.session_id || 'unsaved'} · ${session.date || ''} · Sent ${session.rfq_t || 'Unavailable'} · Change RFQ using the session selector above`;
      const params=new URLSearchParams({scope:history?'history':packageViewActive?'package':'daily',tenor:el('tdTenor').value,band:el('tdBand').value,tenor_scope:packageViewActive?el('tdTenor').value:'',bands:packageViewActive?el('tdBand').value:'',from:el('tdFrom').value,to:el('tdTo').value});

      try {
        const res=await fetch('/api/dashboard?'+params); const data=await res.json();
        if(token!==sequence) return;
        if(!res.ok || data.error) throw Error(data.error || 'Analytics request failed');
        if(history) {
          ['monthly','quarterly'].includes(el('tdTenor').value) ? historicalCombined(data) : historical(data);
        } else if(packageViewActive) {
          packageView(data);
        } else {
          daily(data);
        }
        lastData=data; renderMethodDetails(data); el('tdExport').disabled=!document.querySelector('#tdResults table');
        el('tdStatus').textContent=`Updated ${new Date().toLocaleTimeString()} · Premiums and strikes in USD/bbl`;
        syncUrlParams(view, session);
      } catch(error) {
        if(token===sequence) el('tdStatus').textContent=`Unable to load analytics: ${error.message}. Check the filters and retry.`;
      }
    },
    highlightCp,
    clearHighlight
  };
})();
