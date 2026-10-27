/* Exact-structure Bloomberg review; saved state changes only after explicit save.
   Shares the single-method capture selector with the standard ATM tab. */
window.RFQFlexibleBenchmarks = (() => {
  const esc = v => String(v ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
  const strikeLabel = s => typeof RFQStructureSorting !== 'undefined' && RFQStructureSorting.strikeLabel
    ? RFQStructureSorting.strikeLabel(s) : s.product === 'BRENT_APO_PUT' ? s.buy_put_strike + ' Put' : s.buy_put_strike + '/' + s.sell_put_strike;
  const tableFields = ['net_premium', 'buy_leg_premium', 'sell_leg_premium', 'swap_ref', 'upper_avg_vol', 'lower_avg_vol', 'valuation_at'];
  const allocationFields = ['upper_volume_pct', 'lower_volume_pct'];
  const fields = [...tableFields, ...allocationFields];
  const displayPlaces = new Map([['net_premium', 2], ['buy_leg_premium', 2], ['sell_leg_premium', 2], ['swap_ref', 3]]);
  const labels = ['BBG net', 'Buy leg (optional)', 'Sell leg (optional)', 'Swap ref', 'Buy volatility (%)', 'Sell volatility (%)', 'Valuation time (MYT)'];
  const clock = value => String(value ?? '').match(/(?:T|^)(\d{2}:\d{2}:\d{2})/)?.[1] || String(value ?? '');
  const priceDisplay = (value, places) => {
    const text = String(value ?? '').trim();
    return /^[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:e[+-]?\d+)?$/i.test(text) && Number.isFinite(Number(text))
      ? Number(text).toFixed(places) : text;
  };
  const monthVolNote = (quote, field) => {
    const evidence = quote?.provenance?.original_capture?.provenance || quote?.provenance;
    const months = evidence?.monthly_values;
    if (!Array.isArray(months)) return '';
    return months.map(month => {
      const value = month?.[field];
      if (value == null || value === '') return '';
      const shown = Number(value);
      return Number.isFinite(shown) ? `${String(month.month || '').slice(0, 7)} ${shown.toFixed(3)}` : '';
    }).filter(Boolean).join(' · ');
  };
  // Rounded text is presentation only. Submit the original decimal spelling unless edited.
  const fieldValue = input => {
    if (!input) return '';
    return displayPlaces.has(input.dataset.field) && input.value === input.dataset.displayValue
      ? input.dataset.exactValue : input.value;
  };
  const setFieldValue = (input, value) => {
    if (!input) return;
    const text = String(value ?? '');
    if (displayPlaces.has(input.dataset.field)) {
      input.dataset.exactValue = text;
      input.dataset.displayValue = priceDisplay(text, displayPlaces.get(input.dataset.field));
      input.value = input.dataset.displayValue;
      input.title = text ? `Full precision: ${text}. Focus to edit.` : '';
    } else if (String(input.dataset.field || '').endsWith('_avg_vol') && !text.trim()) {
      input.value = '';
      input.title = 'Avg Vol comes from each saved BOP leg. Run the launcher with --setup-avg-vol on the Bloomberg workstation, then fetch again.';
    } else {
      input.title = '';
      input.value = input.dataset.field === 'valuation_at' ? clock(text) : text;
    }
  };
  const focusPrice = event => {
    if (displayPlaces.has(event.target.dataset?.field)) event.target.value = fieldValue(event.target);
  };
  const blurPrice = event => {
    if (displayPlaces.has(event.target.dataset?.field)) setFieldValue(event.target, fieldValue(event.target));
  };
  const formatClock = value => {
    const raw = String(value ?? '').trim();
    const digits = /^\d{3}$/.test(raw) ? `0${raw.slice(0, 1)}:${raw.slice(1)}:00`
      : /^\d{4}$/.test(raw) ? `${raw.slice(0, 2)}:${raw.slice(2)}:00`
      : /^\d{6}$/.test(raw) ? `${raw.slice(0, 2)}:${raw.slice(2, 4)}:${raw.slice(4)}`
      : /^\d{1,2}:\d{2}$/.test(raw) ? `${raw}:00` : raw;
    const match = /^(\d{1,2}):([0-5]\d):([0-5]\d)$/.exec(digits);
    return match && Number(match[1]) < 24 ? `${match[1].padStart(2, '0')}:${match[2]}:${match[3]}` : raw;
  };
  let root, options, contextKey, preview = null, version = 0, busy = false, run = null;
  let pollTimer = null, pollInFlight = false;
  let periods = new Map(), saved = new Map();

  const statusCellHTML = (structureId, label, isSaved, source) => {
    const badge = isSaved
      ? `<span class="badge bbg-status-badge bbg-status-badge--saved">${esc(source === 'SCREEN_AUTOMATION' ? 'CAPTURED' : source === 'BOP_API' ? 'API' : 'MANUAL')}</span>`
      : source === 'CAPTURED_PREVIEW'
      ? `<span class="badge badge--planning" style="font-size:10px;">Captured (Review)</span>`
      : `<span class="badge bbg-status-badge">Not saved</span>`;
    const title = isSaved ? 'Delete saved benchmark from database' : 'Clear row';
    const ariaLabel = isSaved ? `Delete saved benchmark for ${esc(structureId)}` : `Clear row for ${esc(structureId)}`;
    return `
      <div class="bbg-status-cell">
        ${badge}
        <button type="button" class="btn-icon-delete" data-delete-id="${esc(structureId)}" data-label="${esc(label)}" title="${title}" aria-label="${ariaLabel}">✕</button>
      </div>
    `;
  };

  async function deleteBenchmark(structureId, label) {
    if (options.readOnly || busy || run?.active) return;
    const isSaved = saved.has(structureId);
    const row = root.querySelector(`.flex-review-table tbody tr[data-id="${structureId}"]`);
    const structLabel = label || structureId;

    if (!isSaved) {
      if (row) {
        fields.forEach(f => {
          const inp = row.querySelector(`[data-field="${f}"]`);
          if (inp) { setFieldValue(inp, ''); inp.classList.remove('modified'); }
        });
        const statusCell = row.querySelector('[data-status-cell]');
        if (statusCell) {
          statusCell.innerHTML = statusCellHTML(structureId, structLabel, false);
        }
        version++;
        counts();
      }
      return;
    }

    const confirmMsg = `Delete saved Bloomberg benchmark for ${structLabel}?\n\nThis will remove the benchmark reading from the database so this structure can be modified or unchecked in RFQ Configuration.`;
    if (typeof options.confirm !== 'function') {
      message('The confirmation dialog is unavailable. Reload the page before deleting a benchmark.');
      return;
    }
    const ok = await options.confirm({
          title: 'Delete Benchmark',
          message: confirmMsg,
          actionText: 'Delete Benchmark',
          isDanger: true,
        });
    if (!ok) return;

    busy = true; counts();
    try {
      const ctx = { ...options.context };
      const data = await request('/api/bbg-benchmark', {
        ...ctx,
        action: 'delete',
        delete_structure_id: structureId,
      });

      saved.delete(structureId);
      if (data.revision_tokens) {
        options.context = { ...options.context, ...data.revision_tokens };
        contextKey = JSON.stringify(options.context);
      }
      if (options.session) {
        options.session.benchmarks = data.benchmarks;
      }
      if (row) {
        fields.forEach(f => {
          const inp = row.querySelector(`[data-field="${f}"]`);
          if (inp) { setFieldValue(inp, ''); inp.classList.remove('modified'); }
        });
        const statusCell = row.querySelector('[data-status-cell]');
        if (statusCell) {
          statusCell.innerHTML = statusCellHTML(structureId, structLabel, false);
        }
      }
      version++;
      counts();
      message(`Deleted benchmark for ${structLabel}. ${data.benchmark_count} total saved in this RFQ.`, 'save');
      options.toast?.(`Deleted benchmark for ${structLabel}.`, 'success');
      if (typeof options.saved === 'function') options.saved(data);
      window.dispatchEvent(new CustomEvent('rfq:session-updated', { detail: { source: 'flexible-benchmarks', data } }));
    } catch (e) {
      message(e.message, 'save');
      options.toast?.(`Failed to delete benchmark: ${e.message}`, 'error');
    } finally {
      busy = false;
      counts();
    }
  }

  const same = ctx => JSON.stringify(ctx) === contextKey;
  const rows = () => [...root.querySelectorAll('.flex-review-table tbody tr[data-id]')];
  const readyRows = () => rows().filter(r => {
    const values = rowValues(r);
    return values.net_premium !== null && values.valuation_at !== null;
  });
  const message = (text, target = 'capture') => {
    if (text) text = globalThis.RFQUI?.errorMessage(text) || text;
    if (root) {
      const el = root.querySelector('[data-status]');
      if (el) el.textContent = text;
      const captureStatus = root.querySelector(`[data-${target}-status]`);
      if (captureStatus) captureStatus.textContent = text;
    }
  };
  const ids = () => rows().map(r => r.dataset.id);
  const rowValues = row => {
    const vals = Object.fromEntries(fields.map(f => {
      let v = fieldValue(row.querySelector(`[data-field="${f}"]`))?.trim() || null;
      if (f === 'valuation_at' && v) v = formatClock(v);
      return [f, v];
    }));
    const original = preview?.benchmarks?.[row.dataset.id] || saved.get(row.dataset.id);
    if (original?.valuation_at && vals.valuation_at === clock(original.valuation_at)) vals.valuation_at = original.valuation_at;
    if (vals.upper_volume_pct != null) vals.upper_volume_allocation_pct = vals.upper_volume_pct;
    if (vals.lower_volume_pct != null) vals.lower_volume_allocation_pct = vals.lower_volume_pct;
    return vals;
  };

  function counts() {
    if (!root || !options) return;
    const count = readyRows().length;
    const total = options.session?.requested_structures?.length || 0;
    const hasInput = rows().some(r => ['net_premium', 'buy_leg_premium', 'sell_leg_premium']
      .some(f => r.querySelector(`[data-field="${f}"]`)?.value?.trim()));
    const countEl = root.querySelector('[data-count]');
    if (countEl) countEl.textContent = `${count} ready / ${total} requested${total > 100 ? ' · capture limit: 100 structures' : ''}`;

    const saveBtn = root.querySelector('[data-save]');
    if (saveBtn) saveBtn.disabled = options.readOnly || busy || !!run?.active || !hasInput;
    const restoreBtn = root.querySelector('[data-restore]');
    if (restoreBtn) restoreBtn.disabled = options.readOnly || busy || !!run?.active;

    const runBtn = root.querySelector('[data-run]');
    if (runBtn) runBtn.disabled = options.readOnly || busy || !total || total > 100 || !!run?.active || !root.querySelector('[data-ready]')?.checked;

    const stopBtn = root.querySelector('[data-stop]');
    if (stopBtn) stopBtn.disabled = !run?.active;

    const dlBtn = root.querySelector('[data-download]');
    if (dlBtn) dlBtn.disabled = options.readOnly || busy || !total || total > 100;
    const importBtn = root.querySelector('[data-import-trigger]');
    if (importBtn) importBtn.disabled = options.readOnly || busy || !!run?.active;
    const reviewBtn = root.querySelector('[data-review]');
    if (reviewBtn) { reviewBtn.hidden = !preview; reviewBtn.disabled = busy; }

    root.querySelectorAll('.btn-icon-delete').forEach(btn => {
      btn.disabled = options.readOnly || busy || !!run?.active;
    });
    RFQBloombergCapturePanel.mount(root.querySelector('.bbg-capture-panel'))?.refresh();
  }

  async function request(path, body, capture = false) {
    const fetchFn = options.fetch || window.fetch;
    const response = await fetchFn(path, {
      method: body === undefined ? 'GET' : 'POST',
      headers: {
        ...(capture ? {'X-RFQ-Capture':'1'} : {}),
        ...(body !== undefined ? {'Content-Type':'application/json'} : {})
      },
      ...(body !== undefined ? {body:JSON.stringify(body)} : {})
    });
    const data = await response.json();
    if (!response.ok || data.error) throw Error(data.error || `Request failed (${response.status})`);
    return data;
  }

  function applyPreview(data, ctx, startVersion) {
    if (!same(ctx) || version !== startVersion) throw Error('RFQ or inputs changed. Capture again; no values were applied.');
    if (data.structure_schema_version !== 2 || !data.complete || !data.preview_id) throw Error('Complete exact-structure preview required.');
    preview = data;
    const remoteStatus = root.querySelector('[data-remote-status]');
    if (remoteStatus) remoteStatus.textContent = 'Result loaded for review. No values saved automatically.';
    rows().forEach(row => {
      const q = data.benchmarks[row.dataset.id];
      if (!q) return;
      fields.forEach(f => {
        const inp = row.querySelector(`[data-field="${f}"]`);
        if (inp) {
          // Allocation is a quantity setting, not captured market volatility.
          if (allocationFields.includes(f) && q[f] == null && q[f.replace('_pct', '_allocation_pct')] == null) return;
          const val = q[f] ?? (f === 'upper_volume_pct' ? q.upper_volume_allocation_pct : f === 'lower_volume_pct' ? q.lower_volume_allocation_pct : '');
          setFieldValue(inp, val);
        }
      });
      for (const field of ['upper_avg_vol', 'lower_avg_vol']) {
        const input = row.querySelector(`[data-field="${field}"]`);
        const note = monthVolNote(q, field);
        const existing = input?.parentElement?.querySelector?.('.bbg-month-vol');
        if (!note) { existing?.remove?.(); continue; }
        const node = existing || document.createElement('div');
        node.className = 'bbg-month-vol';
        node.textContent = note;
        if (!existing) input?.parentElement?.append?.(node);
      }
      const statusCell = row.querySelector('[data-status-cell]');
      if (statusCell) {
        const pId = row.dataset.periodId;
        const p = periods.get(pId) || {label: pId};
        const pair = row.dataset.pair || '';
        const lbl = `${p.label} · ${pair}`;
        statusCell.innerHTML = statusCellHTML(row.dataset.id, lbl, false, 'CAPTURED_PREVIEW');
      }
    });
    version++;
    message(`${data.count} captured values staged for review. Nothing saved yet.`);
    counts();
  }

  async function download() {
    const ctx = {...options.context}, startVersion = version;
    busy = true; counts();
    try {
      const data = await request('/api/bbg-screen-job', {...ctx, structure_ids:ids()});
      if (!same(ctx) || version !== startVersion) throw Error('Selection or RFQ changed. Download a fresh job.');
      const a = document.createElement('a');
      a.href = URL.createObjectURL(new Blob([JSON.stringify(data.job, null, 2)], {type:'application/json'}));
      a.download = data.filename;
      document.body.append(a);
      a.click();
      a.remove();
      URL.revokeObjectURL(a.href);
      message(`Job downloaded for ${data.job.structures.length} structures. Run on Bloomberg laptop then import result.`, 'remote');
    } catch (e) {
      message(e.message, 'remote');
    } finally {
      busy = false; counts();
    }
  }

  async function importResult(event) {
    const file = event.target.files[0];
    if (!file) return;
    const ctx = {...options.context}, startVersion = version;
    busy = true; counts();
    try {
      if (file.size > 1024 * 1024) throw Error('Result file exceeds 1 MB.');
      const form = new FormData();
      form.append('file', file, file.name);
      const response = await fetch('/api/bbg-screen-result', {method:'POST', body:form});
      const data = await response.json();
      if (!response.ok || data.error) throw Error(data.error || 'Result rejected');
      applyPreview(data, ctx, startVersion);
    } catch (e) {
      message(e.message, 'remote');
    } finally {
      event.target.value = '';
      busy = false;
      counts();
    }
  }

  async function save() {
    if (options.readOnly || busy || run?.active) return;
    const ctx = {...options.context};
    for (const row of readyRows()) {
      for (const field of ['upper_avg_vol', 'lower_avg_vol']) {
        const input = row.querySelector(`[data-field="${field}"]`);
        const value = input?.value.trim().replace(/%$/, '').trim();
        if (value && (!/^[+]?(?:\d+(?:\.\d*)?|\.\d+)(?:e[+-]?\d+)?$/i.test(value) || !Number.isFinite(Number(value)) || Number(value) <= 0)) {
          input.setAttribute?.('aria-invalid', 'true');
          message(`${field === 'upper_avg_vol' ? 'Buy' : 'Sell'} volatility must be a positive percentage, or left blank.`, 'save');
          input.focus?.();
          return;
        }
        input?.removeAttribute?.('aria-invalid');
      }
    }
    const incomplete = rows().filter(r => {
      const values = rowValues(r);
      return ['net_premium', 'buy_leg_premium', 'sell_leg_premium'].some(f => values[f] !== null)
        && (values.net_premium === null || values.valuation_at === null);
    });
    if (incomplete.length) {
      const error = `${incomplete.length} row(s) have values but need both BBG net and valuation time.`;
      message(error, 'save');
      options.toast?.(error, 'error');
      return;
    }
    const toSave = readyRows().map(r => ({structure_id:r.dataset.id, ...rowValues(r)}));
    if (!toSave.length) return;
    busy = true; counts();
    try {
      const data = await request('/api/bbg-benchmark', {
        ...ctx,
        preview_id: preview?.preview_id,
        benchmarks: toSave
      });
      if (!same(ctx)) throw Error('Saved for the original RFQ; current session was not changed.');
      if (typeof options.saved === 'function') options.saved(data);
      window.dispatchEvent(new CustomEvent('rfq:session-updated', { detail: { source: 'flexible-benchmarks', data } }));
      message(`Saved ${toSave.length} reviewed benchmarks. ${data.benchmark_count} total saved in this RFQ.`, 'save');
      options.toast?.(`Saved ${toSave.length} Bloomberg benchmarks.`, 'success');
      if (data.revision_tokens) {
        options.context = { ...options.context, ...data.revision_tokens };
        contextKey = JSON.stringify(options.context);
      }
      if (options.session) {
        options.session.benchmarks = data.benchmarks;
      }
      rows().forEach(row => {
        if (toSave.some(q => q.structure_id === row.dataset.id)) {
          const item = (data.benchmarks || []).find(q => q.structure_id === row.dataset.id) || toSave.find(q => q.structure_id === row.dataset.id);
          saved.set(row.dataset.id, item);
          displayPlaces.forEach((_, f) => setFieldValue(row.querySelector(`[data-field="${f}"]`), item[f]));
          const statusCell = row.querySelector('[data-status-cell]');
          if (statusCell) {
            const pId = row.dataset.periodId;
            const p = periods.get(pId) || {label: pId};
            const pair = row.dataset.pair || '';
            const lbl = `${p.label} · ${pair}`;
            statusCell.innerHTML = statusCellHTML(row.dataset.id, lbl, true, item.source);
          }
        }
      });
    } catch (e) {
      message(e.message, 'save');
      options.toast?.(`Benchmark save failed: ${e.message}`, 'error');
    } finally {
      busy = false;
      counts();
    }
  }

  async function start() {
    if (options.readOnly || busy || !root.querySelector('[data-ready]')?.checked || run?.active) return;
    const ctx = {...options.context}, startVersion = version;
    busy = true; counts();
    try {
      const data = await request('/api/bbg-capture/start', {...ctx, structure_ids:ids(), desktop_confirmed:true}, true);
      run = {...data, active:true, ctx, startVersion};
      message('Switch to Bloomberg now. Do not use the mouse or keyboard. Esc stops capture.');
      poll();
    } catch (e) {
      message(e.message);
    } finally {
      busy = false; counts();
    }
  }

  async function poll() {
    if (!run || pollInFlight) return;
    const captureRun = run;
    pollInFlight = true;
    try {
      const {capture} = await request('/api/bbg-capture', undefined, true);
      if (run !== captureRun) return;
      if (capture.run_id !== run.run_id) {
        run.active = false;
        throw Error('Capture changed or server restarted. No values saved.');
      }
      run.active = ['countdown','running','stopping'].includes(capture.state);
      const progress = root.querySelector('[data-capture-progress]');
      if (progress) {
        progress.hidden = false;
        progress.max = capture.total || 1;
        progress.value = capture.completed || 0;
      }
      message(`${capture.completed || 0}/${capture.total || 0} · ${capture.state} · ${capture.message || ''}`);
      counts();
      if (run.active) {
        return;
      }
      if (capture.state === 'completed') {
        if (!same(run.ctx)) {
          message('Capture finished for a previous RFQ. No values applied to this RFQ.');
          return;
        }
        const data = await request('/api/bbg-capture/preview', {...run.ctx, run_id:run.run_id}, true);
        applyPreview(data, run.ctx, run.startVersion);
      }
    } catch (e) {
      message(e.message + (run?.active ? ' Retrying status. Stop capture or press Esc if needed.' : ' No values saved.'));
    } finally {
      pollInFlight = false;
      counts();
      if (run === captureRun && run.active) {
        clearTimeout(pollTimer);
        pollTimer = setTimeout(() => { pollTimer = null; poll(); }, 1000);
      }
    }
  }

  function mount(container, config) {
    root = container;
    options = config;
    const key = JSON.stringify(config.context);
    if (contextKey === key && root.querySelector('[data-count]')) {
      RFQBloombergCapturePanel.mount(root.querySelector('.bbg-capture-panel'), {
        canSwitch: () => !busy && !run?.active,
      });
      return;
    }
    contextKey = key;
    preview = null;
    version++;

    periods = new Map((config.session.delivery_periods || []).map(p => [p.period_id, p]));
    saved = new Map((config.session.benchmarks || []).map(q => [q.structure_id, q]));
    const structures = RFQStructureSorting.sortExactStructuresForDisplay(config.session.requested_structures || [], config.session.delivery_periods || []);
    const sortedPeriods = RFQStructureSorting.sortPeriodsForDisplay(config.session.delivery_periods || []);
    const distinctPairs = [...new Set((structures || []).map(s => strikeLabel(s)))];

    root.innerHTML = `
      <section class="flex-quote-review flex-benchmark-review bbg-panel-wrapper bbg-benchmark-page" aria-label="Exact-strike Bloomberg benchmarks">
        <!-- ═══ Title & Top Controls ═══ -->
        <div class="card-header bbg-benchmark-header">
          <div>
            <div class="card-title" style="display:flex; align-items:center; gap:8px;">
              <span>Bloomberg benchmark</span>
            </div>
            <div class="card-subtitle">
              Capture or enter benchmark values, review and save.
            </div>
          </div>
          <div class="card-actions" style="display:flex; align-items:center; gap:12px;">
            <button class="btn btn-primary btn-sm" type="button" data-save style="display:inline-flex; align-items:center; gap:6px;">
              Save benchmark
            </button>
          </div>
        </div>

        ${RFQBloombergCapturePanel.flexibleHTML()}

        <!-- ═══ Status Live Poller ═══ -->
        <div class="bbg-review-status">
          <div style="display:flex; align-items:center; gap:8px;">
            <span style="font-size:12px; font-weight:500; color:var(--text-primary);">Status:</span>
            <span id="flexBenchmarkStatus" data-status style="font-size:12px; color:var(--text-secondary);" role="status" aria-live="polite">
              Enter or capture values. Review prices and source valuation time (MYT) before saving.
            </span>
          </div>
          <span data-count class="font-mono text-muted" style="font-size:11.5px;" role="status"></span>
        </div>

        <!-- ═══ Table Toolbar & Filters ═══ -->
        <div class="bbg-benchmark-toolbar">
          <div class="bbg-benchmark-filters">
            <label style="font-size:12px; color:var(--text-secondary); display:flex; align-items:center; gap:6px; margin:0;">
              Tenor:
              <select class="input-field" data-filter-tenor style="padding:4px 8px; font-size:12px;">
                <option value="">All tenors</option>
                ${sortedPeriods.map(p => `<option value="${esc(p.period_id)}">${esc(p.label)}</option>`).join('')}
              </select>
            </label>
            <label style="font-size:12px; color:var(--text-secondary); display:flex; align-items:center; gap:6px; margin:0;">
              Strike pair:
              <select class="input-field" data-filter-pair style="padding:4px 8px; font-size:12px;">
                <option value="">All strike pairs</option>
                ${distinctPairs.map(pr => `<option value="${esc(pr)}">${esc(pr)}</option>`).join('')}
              </select>
            </label>
            <span data-filter-count class="text-muted font-mono" style="font-size:11.5px;"></span>
          </div>
          <div class="bbg-benchmark-toolbar-actions">
            <span>Blank rows remain unsaved.</span>
            <button class="btn btn-secondary btn-sm" type="button" data-restore>Restore saved values</button>
          </div>
        </div>

        <!-- ═══ Table ═══ -->
        <div class="matrix-table-wrap flex-review-table bbg-benchmark-table" tabindex="0" role="region" aria-label="Exact benchmark values">
          <table class="perf-summary-table" style="width:100%;">
            <thead>
              <tr>
                <th style="text-align:left; cursor:pointer; user-select:none;" data-sort-header title="Click to sort by Tenor & Strikes">TENOR · STRIKES <span data-sort-indicator style="font-size:10px; margin-left:4px;">▲</span></th>
                <th style="text-align:center;">BBG PREMIUM ($/BBL)</th>
                <th style="text-align:center;">BUY LEG (OPTIONAL)</th>
                <th style="text-align:center;">SELL LEG (OPTIONAL)</th>
                <th style="text-align:center;">SWAP REF ($/BBL)</th>
                <th style="text-align:center;">BUY VOL (%)</th>
                <th style="text-align:center;">SELL VOL (%)</th>
                <th style="text-align:center;">VALUATION TIME (MYT)</th>
                <th style="text-align:center;">STATUS</th>
              </tr>
            </thead>
            <tbody>
              ${structures.map((s, idx) => {
                const p = periods.get(s.period_id) || {label: s.period_id, delivery_months: []};
                const q = saved.get(s.structure_id) || {};
                const schedule = RFQStructureSorting.isStandardPeriod(p) ? '' : `<details class="benchmark-schedule" style="margin-top:2px; font-size:10px; color:var(--text-muted);"><summary>Custom schedule</summary><small>${esc(p.delivery_months.join(', '))}</small></details>`;
                const isSaved = q.net_premium != null || !!q.source;
                const rowLabel = `${p.label} · ${strikeLabel(s)}`;

                return `
                  <tr data-id="${esc(s.structure_id)}" data-period-id="${esc(s.period_id)}" data-pair="${esc(strikeLabel(s))}" data-sort-index="${idx}">
                    <td>
                      <div style="font-weight:500; color:var(--text-primary); font-size:12.5px;">${esc(rowLabel)}</div>
                      ${schedule}
                      <details class="bbg-allocation"><summary>Allocation</summary>
                        ${allocationFields.map((f, i) => `<label>${i ? 'Sell' : 'Buy'} allocation (%)
                          <input type="text" class="input-field bbg-cell font-mono" data-field="${f}" inputmode="decimal"
                            aria-label="${i ? 'Sell' : 'Buy'} volume allocation (%) for ${esc(s.structure_id)}"
                            value="${esc(q[f] ?? q[f.replace('_pct', '_allocation_pct')] ?? '')}"
                            ${s.product === 'BRENT_APO_PUT' && i ? 'disabled aria-disabled="true" placeholder="N/A"' : 'placeholder="—"'}></label>`).join('')}
                      </details>
                    </td>
                    ${tableFields.map((f, i) => {
                      const val = f === 'valuation_at' ? clock(q[f]) : q[f] ?? (f === 'upper_volume_pct' ? q.upper_volume_allocation_pct : f === 'lower_volume_pct' ? q.lower_volume_allocation_pct : '');
                      return `
                        <td style="text-align:center;">
                          <input type="text"
                            class="input-field bbg-cell font-mono"
                            data-field="${f}"
                            ${(s.product === 'BRENT_APO_PUT' && (f === 'sell_leg_premium' || f === 'lower_avg_vol')) ? 'disabled aria-disabled="true"' : ''}
                            aria-label="${labels[i]} for ${esc(s.structure_id)}"
                            ${f.endsWith('_avg_vol') ? 'aria-describedby="flexBenchmarkStatus"' : ''}
                            value="${esc(displayPlaces.has(f) ? priceDisplay(val, displayPlaces.get(f)) : val)}"
                            placeholder="${s.product === 'BRENT_APO_PUT' && (f === 'sell_leg_premium' || f === 'lower_avg_vol') ? 'N/A' : f === 'valuation_at' ? 'HH:MM:SS' : '—'}"
                            ${f === 'valuation_at' ? '' : 'inputmode="decimal"'}>
                          ${f.endsWith('_avg_vol') && monthVolNote(q, f) ? `<div class="bbg-month-vol">${esc(monthVolNote(q, f))}</div>` : ''}
                        </td>
                      `;
                    }).join('')}
                    <td style="text-align:center;">
                      <div data-status-cell>${statusCellHTML(s.structure_id, rowLabel, isSaved, q.source)}</div>
                    </td>
                  </tr>
                `;
              }).join('')}
            </tbody>
          </table>
        </div>

        <p class="flex-review-footnote">Prices display 2 decimals. Swap ref displays 3 decimals. Full precision is saved. Saving does not execute a trade.</p>
      </section>
    `;

    rows().forEach(row => {
      const q = saved.get(row.dataset.id) || {};
      displayPlaces.forEach((_, f) => setFieldValue(row.querySelector(`[data-field="${f}"]`), q[f]));
      for (const field of ['upper_avg_vol', 'lower_avg_vol']) {
        const input = row.querySelector(`[data-field="${field}"]`);
        if (input && !String(q[field] ?? '').trim()) setFieldValue(input, '');
      }
    });

    const applyTimeFormat = (input, updatePeers = true) => {
      if (!input || input.dataset.field !== 'valuation_at') return;
      const formatted = formatClock(input.value);
      if (formatted !== input.value) {
        input.value = formatted;
        version++;
      }
      if (/^\d{2}:\d{2}:\d{2}$/.test(formatted) && updatePeers) {
        rows().forEach(row => {
          const peer = row.querySelector('[data-field="valuation_at"]');
          if (peer && peer !== input && !peer.value.trim()) peer.value = formatted;
        });
      }
      counts();
    };

    root.oninput = event => {
      if (event.target.matches('[data-field]')) {
        event.target.removeAttribute?.('aria-invalid');
        if (displayPlaces.has(event.target.dataset.field)) {
          // Even typing the displayed rounded price explicitly is a real manual edit.
          delete event.target.dataset.exactValue;
          delete event.target.dataset.displayValue;
          event.target.title = '';
        }
        if (event.target.dataset.field === 'swap_ref') {
          const period = event.target.closest('tr')?.dataset.periodId;
          rows().filter(row => row.dataset.periodId === period).forEach(row => {
            const peer = row.querySelector('[data-field="swap_ref"]');
            if (peer && peer !== event.target) {
              setFieldValue(peer, event.target.value);
              peer.removeAttribute?.('aria-invalid');
              peer.classList.add('modified');
            }
          });
        }
        if (event.target.dataset.field === 'valuation_at') {
          const raw = event.target.value.trim();
          if (/^\d{4}$/.test(raw) || /^\d{6}$/.test(raw)) {
            applyTimeFormat(event.target, true);
          }
        }
        version++;
        event.target.classList.add('modified');
        counts();
      }
    };
    // focusin/focusout are bubbling events, not portable onfocusin/out properties.
    // Stable listener identities also prevent duplicate bindings after Restore.
    if (typeof root.addEventListener === 'function') {
      root.addEventListener('focusin', focusPrice);
      root.addEventListener('focusout', blurPrice);
    } else {
      root.onfocusin = focusPrice;
    }
    root.onfocusout = event => {
      if (typeof root.addEventListener !== 'function') blurPrice(event);
      if (event.target.dataset.field === 'valuation_at') {
        applyTimeFormat(event.target, true);
      }
    };
    root.onchange = event => {
      if (event?.target?.dataset?.field === 'valuation_at') {
        applyTimeFormat(event.target, true);
      }
      counts();
    };
    root.onkeydown = event => {
      if (event.key === 'Enter' && event.target?.dataset?.field === 'valuation_at') {
        applyTimeFormat(event.target, true);
      }
    };

    let currentFilterTenor = '';
    let currentFilterPair = '';
    let sortDirection = 'asc';

    function applyFilters() {
      const allRows = rows();
      let visibleCount = 0;
      allRows.forEach(row => {
        const matchTenor = !currentFilterTenor || row.dataset.periodId === currentFilterTenor;
        const matchPair = !currentFilterPair || row.dataset.pair === currentFilterPair;
        const show = matchTenor && matchPair;
        row.hidden = !show;
        if (show) visibleCount++;
      });
      const filterCountEl = root.querySelector('[data-filter-count]');
      if (filterCountEl) {
        if (currentFilterTenor || currentFilterPair) {
          filterCountEl.textContent = `Showing ${visibleCount} of ${allRows.length} structures`;
        } else {
          filterCountEl.textContent = '';
        }
      }
    }

    const tenorFilterSelect = root.querySelector('[data-filter-tenor]');
    if (tenorFilterSelect) {
      tenorFilterSelect.onchange = e => {
        currentFilterTenor = e.target.value;
        applyFilters();
      };
    }

    const pairFilterSelect = root.querySelector('[data-filter-pair]');
    if (pairFilterSelect) {
      pairFilterSelect.onchange = e => {
        currentFilterPair = e.target.value;
        applyFilters();
      };
    }

    const sortHeader = root.querySelector('[data-sort-header]');
    if (sortHeader) {
      sortHeader.onclick = () => {
        sortDirection = sortDirection === 'asc' ? 'desc' : 'asc';
        const indicator = root.querySelector('[data-sort-indicator]');
        if (indicator) indicator.textContent = sortDirection === 'asc' ? '▲' : '▼';
        const tbody = root.querySelector('.flex-review-table tbody');
        if (tbody) {
          const allRows = rows();
          allRows.sort((a, b) => {
            const idxA = Number(a.dataset.sortIndex || 0);
            const idxB = Number(b.dataset.sortIndex || 0);
            return sortDirection === 'asc' ? idxA - idxB : idxB - idxA;
          });
          allRows.forEach(r => tbody.appendChild(r));
        }
      };
    }

    const restoreBtn = root.querySelector('[data-restore]');
    if (restoreBtn) {
      restoreBtn.onclick = () => { if (!busy && !run?.active) { contextKey = null; mount(root, options); } };
    }
    const dlBtn = root.querySelector('[data-download]');
    if (dlBtn) dlBtn.onclick = download;
    const importInput = root.querySelector('[data-import]');
    if (importInput) importInput.onchange = importResult;
    const importTrigger = root.querySelector('[data-import-trigger]');
    if (importTrigger) importTrigger.onclick = () => importInput?.click();
    const reviewBtn = root.querySelector('[data-review]');
    if (reviewBtn) reviewBtn.onclick = () => root.querySelector('.flex-review-table')?.focus();
    root.querySelectorAll('[data-save]').forEach(btn => btn.onclick = save);
    const runBtn = root.querySelector('[data-run]');
    if (runBtn) runBtn.onclick = start;
    const stopBtn = root.querySelector('[data-stop]');
    if (stopBtn) {
      stopBtn.onclick = async () => {
        try {
          await request('/api/bbg-capture/stop', {run_id:run?.run_id}, true);
          message('Stopping. No values saved.');
          if (!pollTimer && !pollInFlight) poll();
        } catch(e) {
          message(e.message + ' Press Esc to stop on the desktop.');
        }
      };
    }
    const handleRootClick = event => {
      const delBtn = event?.target?.closest ? event.target.closest('[data-delete-id]') : null;
      if (delBtn) {
        event.preventDefault?.();
        event.stopPropagation?.();
        deleteBenchmark(delBtn.dataset?.deleteId, delBtn.dataset?.label);
      }
    };
    if (typeof root.addEventListener === 'function') {
      root.addEventListener('click', handleRootClick);
    } else {
      root.onclick = handleRootClick;
    }

    if (config.readOnly) root.querySelectorAll('input,textarea,button').forEach(e => e.disabled = true);
    const methodPicker = RFQBloombergCapturePanel.mount(root.querySelector('.bbg-capture-panel'), {
      canSwitch: () => !busy && !run?.active,
    });
    counts();
    RFQBopBenchmarks.mount(root.querySelector('[data-api-panel]'), {
      context: () => options.context, fetch: config.fetch || window.fetch, readOnly: config.readOnly, toast: config.toast,
      reviewed: () => Object.fromEntries(saved),
      canFetch: () => !busy && !preview && !run?.active,
      onBusy: value => methodPicker.setBusy('api', value),
      ticket: () => ({context:{...options.context}, version}),
      valid: ticket => !busy && !run?.active && version === ticket.version,
      preview: (data, ticket) => { applyPreview(data, ticket.context, ticket.version); config.toast?.('Bloomberg prices staged. Review the table, then Save Benchmark.', 'info'); }
    });
  }

  return {mount, reset:()=>{contextKey=null; preview=null; version++; periods=new Map(); saved=new Map();}};
})();
