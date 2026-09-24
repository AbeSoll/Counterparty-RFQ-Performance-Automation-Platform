/* Exact-structure Bloomberg review; saved state changes only after explicit save.
   Matches the institutional 2-column pathway layout of the standard ATM tab. */
window.RFQFlexibleBenchmarks = (() => {
  const esc = v => String(v ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
  const fields = ['net_premium', 'buy_leg_premium', 'sell_leg_premium', 'swap_ref', 'valuation_at'];
  const labels = ['BBG net', 'Buy leg (optional)', 'Sell leg (optional)', 'Swap ref', 'Valuation date/time (MYT)'];
  let root, options, contextKey, preview = null, version = 0, busy = false, run = null;

  const same = ctx => JSON.stringify(ctx) === contextKey;
  const selected = () => [...root.querySelectorAll('tbody tr')].filter(r => r.querySelector('[data-use]')?.checked);
  const message = text => {
    if (root) {
      const el = root.querySelector('[data-status]');
      if (el) el.textContent = text;
    }
  };
  const ids = () => selected().map(r => r.dataset.id);
  const rowValues = row => Object.fromEntries(fields.map(f => [f, row.querySelector(`[data-field="${f}"]`)?.value?.trim() || null]));

  function counts() {
    if (!root || !options) return;
    const count = selected().length;
    const total = options.session?.requested_structures?.length || 0;
    const countEl = root.querySelector('[data-count]');
    if (countEl) countEl.textContent = `${count} selected / ${total} requested · max 100 per batch`;

    const confirmChecked = !!(root.querySelector('input[data-confirm]')?.checked || root.querySelector('input[data-confirm-bottom]')?.checked);
    const saveBtns = root.querySelectorAll('[data-save]');
    saveBtns.forEach(btn => {
      btn.disabled = options.readOnly || busy || !count || count > 100 || !confirmChecked;
    });

    const runBtn = root.querySelector('[data-run]');
    if (runBtn) runBtn.disabled = options.readOnly || busy || !!run?.active || !root.querySelector('[data-ready]')?.checked;

    const stopBtn = root.querySelector('[data-stop]');
    if (stopBtn) stopBtn.disabled = !run?.active;

    const dlBtn = root.querySelector('[data-download]');
    if (dlBtn) dlBtn.disabled = options.readOnly || busy || !count || count > 100;
  }

  async function request(path, body, capture = false) {
    const response = await fetch(path, {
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
    root.querySelectorAll('tbody tr').forEach(row => {
      const q = data.benchmarks[row.dataset.id];
      const useBox = row.querySelector('[data-use]');
      if (useBox) useBox.checked = !!q;
      if (!q) return;
      fields.forEach(f => {
        const inp = row.querySelector(`[data-field="${f}"]`);
        if (inp) inp.value = q[f] ?? '';
      });
      const statusCell = row.querySelector('[data-status-cell]');
      if (statusCell) {
        statusCell.innerHTML = `<span class="badge badge--planning" style="font-size:10px;">Captured (Review)</span>`;
      }
    });
    root.querySelectorAll('input[data-confirm], input[data-confirm-bottom]').forEach(c => c.checked = false);
    const noteEl = root.querySelector('[data-note]');
    if (noteEl) noteEl.value = '';
    version++;
    message(`${data.count} captured values staged for review. Nothing saved; unselected structures remain unchanged.`);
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
      message(`Job downloaded for ${data.job.structures.length} structures. Run on BBC laptop then import result.`);
    } catch (e) {
      message(e.message);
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
      message(e.message);
    } finally {
      event.target.value = '';
      busy = false;
      counts();
    }
  }

  async function save() {
    const ctx = {...options.context};
    busy = true; counts();
    root.querySelectorAll('input,textarea,select,button').forEach(e => e.disabled = true);
    try {
      const confirmChecked = !!(root.querySelector('input[data-confirm]')?.checked || root.querySelector('input[data-confirm-bottom]')?.checked);
      const data = await request('/api/bbg-benchmark', {
        ...ctx,
        preview_id: preview?.preview_id,
        terms_confirmed: confirmChecked,
        review_note: root.querySelector('[data-note]')?.value || '',
        benchmarks: selected().map(r => ({structure_id:r.dataset.id, ...rowValues(r)}))
      });
      if (!same(ctx)) throw Error('Saved for the original RFQ; current session was not changed.');
      if (typeof options.saved === 'function') options.saved(data);
      message(`Saved ${data.benchmark_count} total benchmarks successfully.`);
      root.querySelectorAll('tbody tr').forEach(row => {
        if (row.querySelector('[data-use]')?.checked) {
          const statusCell = row.querySelector('[data-status-cell]');
          if (statusCell) {
            statusCell.innerHTML = `<span class="badge" style="background:rgba(16,185,129,0.15); color:#34d399; border:1px solid rgba(16,185,129,0.3); font-size:10px;">Saved</span>`;
          }
        }
      });
    } catch (e) {
      message(e.message);
    } finally {
      busy = false;
      root.querySelectorAll('input,textarea,select,button').forEach(e => e.disabled = options.readOnly);
      counts();
    }
  }

  async function start() {
    if (!root.querySelector('[data-ready]')?.checked || run?.active) return;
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
    try {
      const {capture} = await request('/api/bbg-capture', undefined, true);
      if (capture.run_id !== run.run_id) throw Error('Capture changed or server restarted. No values saved.');
      run.active = ['countdown','running','stopping'].includes(capture.state);
      message(`${capture.completed || 0}/${capture.total || 0} · ${capture.state} · ${capture.message || ''}`);
      counts();
      if (run.active) {
        setTimeout(poll, 1000);
        return;
      }
      if (capture.state === 'completed') {
        const data = await request('/api/bbg-capture/preview', {...run.ctx, run_id:run.run_id}, true);
        applyPreview(data, run.ctx, run.startVersion);
      }
    } catch (e) {
      message(e.message + ' If the bot is still moving, press Esc.');
    }
  }

  function mount(container, config) {
    root = container;
    options = config;
    const key = JSON.stringify(config.context);
    if (contextKey === key && root.querySelector('[data-count]')) return;
    contextKey = key;
    preview = null;
    version++;

    const periods = new Map(config.session.delivery_periods.map(p => [p.period_id, p]));
    const saved = new Map((config.session.benchmarks || []).map(q => [q.structure_id, q]));
    const structures = RFQStructureSorting.sortExactStructuresForDisplay(config.session.requested_structures || [], config.session.delivery_periods || []);

    root.innerHTML = `
      <section class="flex-quote-review bbg-panel-wrapper" aria-label="Exact-strike Bloomberg benchmarks" style="padding:4px 0 20px 0;">
        <!-- ═══ Title & Top Controls ═══ -->
        <div class="card-header" style="padding-bottom:12px; margin-bottom:16px; border-bottom:1px solid var(--border-subtle, rgba(255,255,255,0.08));">
          <div>
            <div class="card-title" style="display:flex; align-items:center; gap:8px;">
              <span>📈 Bloomberg OVML Market Benchmark Entry</span>
            </div>
            <div class="card-subtitle">
              Exact structures · Capture or enter values, review and save.
            </div>
          </div>
          <div class="card-actions" style="display:flex; align-items:center; gap:12px;">
            <label class="flex-review-confirm" style="display:inline-flex; align-items:center; gap:6px; font-size:12px; cursor:pointer;">
              <input type="checkbox" data-confirm>
              <span>I verified selected strikes &amp; valuation time</span>
            </label>
            <button class="btn btn-primary btn-sm" type="button" data-save style="display:inline-flex; align-items:center; gap:6px;">
              💾 Save Benchmark
            </button>
          </div>
        </div>

        <!-- ═══ Section 1: Institutional 2-Column Pathway Cards ═══ -->
        <div class="bbg-pathway-section" style="margin-bottom:20px;">
          <div style="margin-bottom:10px;">
            <div style="font-weight:600; font-size:13px; color:var(--text-primary); display:flex; align-items:center; gap:6px;">
              <span>💻 Bloomberg valuation capture</span>
            </div>
            <div style="font-size:11.5px; color:var(--text-muted);">
              Choose how to capture OVML benchmark valuations based on your workstation setup.
            </div>
          </div>

          <div class="bbg-pathway-grid" style="display:grid; grid-template-columns:repeat(auto-fit, minmax(320px, 1fr)); gap:16px;">
            <!-- Pathway Card 1: Local Laptop -->
            <div class="bbg-pathway-card bbg-pathway-card--primary" style="padding:16px; border-radius:10px; background:var(--surface-raised, rgba(255,255,255,0.03)); border:1px solid var(--border-subtle, rgba(255,255,255,0.08)); position:relative;">
              <div style="display:flex; justify-content:space-between; align-items:center; margin-bottom:8px;">
                <div style="font-weight:700; font-size:13px; color:var(--text-primary); display:flex; align-items:center; gap:6px;">
                  <span>💻 Capture on this laptop</span>
                </div>
                <span class="badge badge--success" style="font-size:10px;">✦ Recommended</span>
              </div>
              <p style="font-size:11.5px; color:var(--text-secondary); margin-bottom:12px; line-height:1.4;">
                Bloomberg and this platform are running on the same machine. The bot drives the OVML screen directly.
              </p>
              <div style="margin-bottom:12px;">
                <label style="display:inline-flex; align-items:flex-start; gap:8px; font-size:12px; color:var(--text-primary); cursor:pointer;">
                  <input type="checkbox" data-ready style="margin-top:2px;">
                  <span>Bloomberg is logged in and its calibrated OVML screen is ready. I will not use the mouse during capture.</span>
                </label>
              </div>
              <div style="display:flex; align-items:center; gap:8px; flex-wrap:wrap;">
                <button class="btn btn-primary btn-sm" type="button" data-run style="display:inline-flex; align-items:center; gap:6px;">
                  ▶ Run Bloomberg Capture
                </button>
                <button class="btn btn-secondary btn-sm" type="button" data-stop>
                  ⏹ Stop capture
                </button>
              </div>
              <details style="margin-top:12px; font-size:11px; color:var(--text-muted);">
                <summary style="cursor:pointer; color:var(--accent-color, #10b981);">First-time calibration setup</summary>
                <div style="margin-top:6px; padding:8px; background:rgba(0,0,0,0.2); border-radius:6px; font-family:monospace; font-size:11px;">
                  python bbg_ovml_bot.py calibrate
                </div>
              </details>
            </div>

            <!-- Pathway Card 2: Remote / Dedicated Bloomberg Laptop -->
            <div class="bbg-pathway-card bbg-pathway-card--secondary" style="padding:16px; border-radius:10px; background:var(--surface-raised, rgba(255,255,255,0.03)); border:1px solid var(--border-subtle, rgba(255,255,255,0.08));">
              <div style="display:flex; justify-content:space-between; align-items:center; margin-bottom:8px;">
                <div style="font-weight:700; font-size:13px; color:var(--text-primary); display:flex; align-items:center; gap:6px;">
                  <span>🖥️ Capture on a different Bloomberg machine</span>
                </div>
                <span class="badge" style="font-size:10px; background:rgba(255,255,255,0.08); color:var(--text-muted);">Advanced</span>
              </div>
              <p style="font-size:11.5px; color:var(--text-secondary); margin-bottom:12px; line-height:1.4;">
                Bloomberg runs on a separate workstation. Transfer a job file, run it via CMD, and import the result.
              </p>
              <!-- 3-Step Flow Diagram -->
              <div style="display:grid; grid-template-columns:repeat(3, 1fr); gap:6px; margin-bottom:12px; font-size:11px; text-align:center;">
                <div style="padding:6px 4px; background:rgba(255,255,255,0.04); border-radius:6px; border:1px solid var(--border-subtle, rgba(255,255,255,0.06));">
                  <div style="font-weight:bold; color:var(--text-primary); margin-bottom:2px;">1. Download job</div>
                  <div style="font-size:9.5px; color:var(--text-muted);">JSON for current RFQ</div>
                </div>
                <div style="padding:6px 4px; background:rgba(255,255,255,0.04); border-radius:6px; border:1px solid var(--border-subtle, rgba(255,255,255,0.06));">
                  <div style="font-weight:bold; color:var(--text-primary); margin-bottom:2px;">2. Run on BBC laptop</div>
                  <div style="font-size:9.5px; color:var(--text-muted);">python bbg_ovml_bot.py</div>
                </div>
                <div style="padding:6px 4px; background:rgba(255,255,255,0.04); border-radius:6px; border:1px solid var(--border-subtle, rgba(255,255,255,0.06));">
                  <div style="font-weight:bold; color:var(--text-primary); margin-bottom:2px;">3. Import result</div>
                  <div style="font-size:9.5px; color:var(--text-muted);">Upload result.json</div>
                </div>
              </div>
              <div style="display:flex; align-items:center; gap:8px; flex-wrap:wrap;">
                <button class="btn btn-secondary btn-sm" type="button" data-download style="display:inline-flex; align-items:center; gap:4px;">
                  📥 Download job
                </button>
                <label class="btn btn-secondary btn-sm" style="display:inline-flex; align-items:center; gap:4px; cursor:pointer; margin-bottom:0;">
                  📤 Import result
                  <input type="file" accept=".json" data-import style="display:none;">
                </label>
              </div>
              <div style="margin-top:10px; font-size:11px; color:var(--text-muted); font-style:italic;">
                Contiguous strips of 1–12 months with equal monthly quantity.
              </div>
            </div>
          </div>
        </div>

        <!-- ═══ Status Live Poller ═══ -->
        <div style="display:flex; justify-content:space-between; align-items:center; margin-bottom:12px; padding:8px 12px; background:var(--surface-sunken, rgba(0,0,0,0.2)); border-radius:8px; border:1px solid var(--border-subtle, rgba(255,255,255,0.06));">
          <div style="display:flex; align-items:center; gap:8px;">
            <span style="font-size:12px; font-weight:600; color:var(--text-primary);">Status:</span>
            <span data-status style="font-size:12px; color:var(--text-secondary);" role="status" aria-live="polite">
              Review benchmark values before saving. Source valuation date/time must match RFQ date in MYT.
            </span>
          </div>
          <span data-count class="font-mono text-muted" style="font-size:11.5px;" role="status"></span>
        </div>

        <!-- ═══ Table Toolbar ═══ -->
        <div style="display:flex; justify-content:space-between; align-items:center; margin-bottom:10px; flex-wrap:wrap; gap:8px;">
          <div style="font-size:12px; color:var(--text-muted);">
            Review benchmark values before saving. Valuation time is entered explicitly.
          </div>
          <div style="display:flex; align-items:center; gap:8px;">
            <button class="btn btn-secondary btn-sm" type="button" data-all>Select all</button>
            <button class="btn btn-secondary btn-sm" type="button" data-none>Clear selection</button>
            <button class="btn btn-secondary btn-sm" type="button" data-restore>Restore saved values</button>
          </div>
        </div>

        <!-- ═══ Table ═══ -->
        <div class="matrix-table-wrap" tabindex="0" aria-label="Exact benchmark values" style="margin-bottom:18px;">
          <table class="perf-summary-table" style="width:100%;">
            <thead>
              <tr>
                <th style="width:48px; text-align:center;">USE</th>
                <th style="min-width:140px; text-align:left;">TENOR · STRIKES</th>
                <th style="min-width:110px; text-align:center;">BBG NET ($/BBL)</th>
                <th style="min-width:110px; text-align:center;">BUY LEG (OPTIONAL)</th>
                <th style="min-width:110px; text-align:center;">SELL LEG (OPTIONAL)</th>
                <th style="min-width:110px; text-align:center;">SWAP REF ($/BBL)</th>
                <th style="min-width:160px; text-align:center;">VALUATION DATE/TIME (MYT)</th>
                <th style="min-width:110px; text-align:center;">STATUS</th>
              </tr>
            </thead>
            <tbody>
              ${structures.map(s => {
                const p = periods.get(s.period_id) || {label: s.period_id, delivery_months: []};
                const q = saved.get(s.structure_id) || {};
                const schedule = RFQStructureSorting.isStandardPeriod(p) ? '' : `<details class="benchmark-schedule" style="margin-top:2px; font-size:10px; color:var(--text-muted);"><summary>Custom schedule</summary><small>${esc(p.delivery_months.join(', '))}</small></details>`;
                const isSaved = !!(q.net_premium || q.source);
                const statusBadge = isSaved
                  ? `<span class="badge" style="background:rgba(16,185,129,0.15); color:#34d399; border:1px solid rgba(16,185,129,0.3); font-size:10px;">${esc(q.source || 'Saved')}</span>`
                  : `<span class="badge" style="background:rgba(148,163,184,0.1); color:var(--text-muted); font-size:10px;">Not saved</span>`;

                return `
                  <tr data-id="${esc(s.structure_id)}">
                    <td style="text-align:center;">
                      <input type="checkbox" data-use checked aria-label="Select benchmark ${esc(s.structure_id)}">
                    </td>
                    <td>
                      <div style="font-weight:700; color:var(--text-primary); font-size:12.5px;">${esc(p.label)} · ${esc(s.buy_put_strike)}/${esc(s.sell_put_strike)}</div>
                      <div style="font-size:10.5px; color:var(--text-muted);">$${esc(s.width)} width</div>
                      ${schedule}
                    </td>
                    ${fields.map((f, i) => `
                      <td style="text-align:center;">
                        <input type="text"
                          class="input-field font-mono"
                          style="text-align:center; padding:5px 8px; font-size:12px; width:100%; max-width:${f === 'valuation_at' ? '155px' : '100px'};"
                          data-field="${f}"
                          aria-label="${labels[i]} for ${esc(s.structure_id)}"
                          value="${esc(q[f])}"
                          placeholder="${f === 'valuation_at' ? 'DD/MM/YYYY HH:MM:SS' : '—'}"
                          ${f === 'valuation_at' ? '' : 'inputmode="decimal"'}>
                      </td>
                    `).join('')}
                    <td style="text-align:center;">
                      <div data-status-cell>${statusBadge}</div>
                    </td>
                  </tr>
                `;
              }).join('')}
            </tbody>
          </table>
        </div>

        <!-- ═══ Note, Confirm, and Action Footnote ═══ -->
        <div style="display:flex; flex-direction:column; gap:12px; padding:14px; background:var(--surface-sunken, rgba(0,0,0,0.15)); border-radius:8px; border:1px solid var(--border-subtle, rgba(255,255,255,0.06));">
          <label class="flex-review-note" style="display:flex; flex-direction:column; gap:4px; font-size:12px; color:var(--text-secondary);">
            <span>Source / review note</span>
            <textarea data-note rows="2" maxlength="2000" placeholder="Source of manual values, verification or reason for a correction" class="input-field" style="padding:6px 10px; font-size:12px;"></textarea>
          </label>
          <div style="display:flex; justify-content:space-between; align-items:center; flex-wrap:wrap; gap:10px;">
            <label class="flex-review-confirm" style="display:inline-flex; align-items:center; gap:8px; font-size:12px; cursor:pointer;">
              <input type="checkbox" data-confirm-bottom>
              <span>I verified the selected exact strikes, delivery months, USD/bbl values and source valuation date/time.</span>
            </label>
            <button class="btn btn-primary" type="button" data-save style="display:inline-flex; align-items:center; gap:6px;">
              💾 Save reviewed benchmarks
            </button>
          </div>
          <div class="flex-review-footnote" style="font-size:11px; color:var(--text-muted);">Only selected rows are saved. Saving a benchmark does not execute a trade.</div>
        </div>
      </section>
    `;

    // Wire up two-way sync for top and bottom confirm checkboxes
    const topConfirm = root.querySelector('input[data-confirm]');
    const bottomConfirm = root.querySelector('input[data-confirm-bottom]');
    if (topConfirm && bottomConfirm) {
      const syncFromTop = () => { bottomConfirm.checked = topConfirm.checked; counts(); };
      const syncFromBottom = () => { topConfirm.checked = bottomConfirm.checked; counts(); };
      if (typeof topConfirm.addEventListener === 'function') {
        topConfirm.addEventListener('change', syncFromTop);
      } else {
        topConfirm.onchange = syncFromTop;
      }
      if (typeof bottomConfirm.addEventListener === 'function') {
        bottomConfirm.addEventListener('change', syncFromBottom);
      } else {
        bottomConfirm.onchange = syncFromBottom;
      }
    }

    root.oninput = event => {
      if (event.target.matches('[data-field], [data-note]')) {
        version++;
        if (topConfirm) topConfirm.checked = false;
        if (bottomConfirm) bottomConfirm.checked = false;
        counts();
      }
    };
    root.onchange = event => {
      if (event.target.matches('[data-use]')) {
        version++;
        if (topConfirm) topConfirm.checked = false;
        if (bottomConfirm) bottomConfirm.checked = false;
      }
      counts();
    };
    const selectAllBtn = root.querySelector('[data-all]');
    if (selectAllBtn) {
      selectAllBtn.onclick = () => {
        root.querySelectorAll('[data-use]').forEach(e => e.checked = true);
        version++;
        if (topConfirm) topConfirm.checked = false;
        if (bottomConfirm) bottomConfirm.checked = false;
        counts();
      };
    }
    const selectNoneBtn = root.querySelector('[data-none]');
    if (selectNoneBtn) {
      selectNoneBtn.onclick = () => {
        root.querySelectorAll('[data-use]').forEach(e => e.checked = false);
        version++;
        if (topConfirm) topConfirm.checked = false;
        if (bottomConfirm) bottomConfirm.checked = false;
        counts();
      };
    }
    const restoreBtn = root.querySelector('[data-restore]');
    if (restoreBtn) {
      restoreBtn.onclick = () => { contextKey = null; mount(root, options); };
    }
    const dlBtn = root.querySelector('[data-download]');
    if (dlBtn) dlBtn.onclick = download;
    const importInput = root.querySelector('[data-import]');
    if (importInput) importInput.onchange = importResult;
    root.querySelectorAll('[data-save]').forEach(btn => btn.onclick = save);
    const runBtn = root.querySelector('[data-run]');
    if (runBtn) runBtn.onclick = start;
    const stopBtn = root.querySelector('[data-stop]');
    if (stopBtn) {
      stopBtn.onclick = async () => {
        try {
          await request('/api/bbg-capture/stop', {run_id:run?.run_id}, true);
          message('Stopping. No values saved.');
        } catch(e) {
          message(e.message + ' Press Esc to stop on the desktop.');
        }
      };
    }
    if (config.readOnly) root.querySelectorAll('input,textarea,button').forEach(e => e.disabled = true);
    counts();
  }

  return {mount, reset:()=>{contextKey=null; preview=null; version++;}};
})();
