/* Exact-structure Bloomberg review; saved state changes only after explicit save. */
window.RFQFlexibleBenchmarks = (() => {
  const esc = v => String(v ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
  const fields = ['net_premium', 'buy_leg_premium', 'sell_leg_premium', 'swap_ref', 'valuation_at'];
  const labels = ['BBG net', 'Buy leg (optional)', 'Sell leg (optional)', 'Swap ref', 'Valuation date/time (MYT)'];
  let root, options, contextKey, preview = null, version = 0, busy = false, run = null;
  const same = ctx => JSON.stringify(ctx) === contextKey;
  const selected = () => [...root.querySelectorAll('tbody tr')].filter(r => r.querySelector('[data-use]').checked);
  const message = text => { if (root) root.querySelector('[data-status]').textContent = text; };
  const ids = () => selected().map(r => r.dataset.id);
  const rowValues = row => Object.fromEntries(fields.map(f => [f, row.querySelector(`[data-field="${f}"]`).value.trim() || null]));
  function counts() {
    const count = selected().length;
    root.querySelector('[data-count]').textContent = `${count} selected / ${options.session.requested_structures.length} requested · max 100 per batch`;
    root.querySelector('[data-save]').disabled = options.readOnly || busy || !count || count > 100 || !root.querySelector('[data-confirm]').checked;
    root.querySelector('[data-run]').disabled = options.readOnly || busy || !!run?.active || !root.querySelector('[data-ready]').checked;
    root.querySelector('[data-stop]').disabled = !run?.active;
    root.querySelector('[data-download]').disabled = options.readOnly || busy || !count || count > 100;
  }
  async function request(path, body, capture = false) {
    const response = await fetch(path, {method: body === undefined ? 'GET' : 'POST',
      headers: {...(capture ? {'X-RFQ-Capture':'1'} : {}), ...(body !== undefined ? {'Content-Type':'application/json'} : {})},
      ...(body !== undefined ? {body:JSON.stringify(body)} : {})});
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
      row.querySelector('[data-use]').checked = !!q;
      if (!q) return;
      fields.forEach(f => { row.querySelector(`[data-field="${f}"]`).value = q[f] ?? ''; });
      row.querySelector('[data-basis]').textContent = 'Captured · review required';
    });
    root.querySelector('[data-confirm]').checked = false;
    root.querySelector('[data-note]').value = '';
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
      a.download = data.filename; document.body.append(a); a.click(); a.remove(); URL.revokeObjectURL(a.href);
      message(`Job downloaded for ${data.job.structures.length} structures. Results must return to this server before the job expires.`);
    } catch (e) { message(e.message); } finally { busy = false; counts(); }
  }
  async function importResult(event) {
    const file = event.target.files[0]; if (!file) return;
    const ctx = {...options.context}, startVersion = version;
    busy = true; counts();
    try {
      if (file.size > 1024 * 1024) throw Error('Result file exceeds 1 MB.');
      const form = new FormData(); form.append('file', file, file.name);
      const response = await fetch('/api/bbg-screen-result', {method:'POST', body:form});
      const data = await response.json();
      if (!response.ok || data.error) throw Error(data.error || 'Result rejected');
      applyPreview(data, ctx, startVersion);
    } catch (e) { message(e.message); } finally { event.target.value = ''; busy = false; counts(); }
  }
  async function save() {
    const ctx = {...options.context}; busy = true; counts();
    root.querySelectorAll('input,textarea,select').forEach(e => e.disabled = true);
    try {
      const data = await request('/api/bbg-benchmark', {...ctx, preview_id:preview?.preview_id,
        terms_confirmed:root.querySelector('[data-confirm]').checked,
        review_note:root.querySelector('[data-note]').value,
        benchmarks:selected().map(r => ({structure_id:r.dataset.id, ...rowValues(r)}))});
      if (!same(ctx)) throw Error('Saved for the original RFQ; current session was not changed.');
      options.saved(data);
      message(`Saved ${data.benchmark_count} total benchmarks. Comparison and Excel remain pending later phases.`);
    } catch (e) { message(e.message); }
    finally { busy = false; root.querySelectorAll('input,textarea,select').forEach(e => e.disabled = options.readOnly); counts(); }
  }
  async function start() {
    if (!root.querySelector('[data-ready]').checked || run?.active) return;
    const ctx = {...options.context}, startVersion = version; busy = true; counts();
    try {
      const data = await request('/api/bbg-capture/start', {...ctx, structure_ids:ids(), desktop_confirmed:true}, true);
      run = {...data, active:true, ctx, startVersion};
      message('Switch to Bloomberg now. Do not use the mouse or keyboard. Esc stops capture.');
      poll();
    } catch (e) { message(e.message); } finally { busy = false; counts(); }
  }
  async function poll() {
    try {
      const {capture} = await request('/api/bbg-capture', undefined, true);
      if (capture.run_id !== run.run_id) throw Error('Capture changed or server restarted. No values saved.');
      run.active = ['countdown','running','stopping'].includes(capture.state);
      message(`${capture.completed || 0}/${capture.total || 0} · ${capture.state} · ${capture.message || ''}`);
      counts();
      if (run.active) { setTimeout(poll, 1000); return; }
      if (capture.state === 'completed') {
        const data = await request('/api/bbg-capture/preview', {...run.ctx, run_id:run.run_id}, true);
        applyPreview(data, run.ctx, run.startVersion);
      }
    } catch (e) { message(e.message + ' If the bot is still moving, press Esc.'); }
  }
  function mount(container, config) {
    root = container; options = config;
    const key = JSON.stringify(config.context);
    if (contextKey === key && root.querySelector('[data-count]')) return;
    contextKey = key; preview = null; version++;
    const periods = new Map(config.session.delivery_periods.map(p => [p.period_id,p]));
    const saved = new Map((config.session.benchmarks || []).map(q => [q.structure_id,q]));
    root.innerHTML = `<section class="flex-quote-review" aria-label="Exact-strike Bloomberg benchmarks">
      <div class="flex-review-heading"><div><h3>Bloomberg benchmarks · exact structures</h3><p>USD/bbl · Select a batch, capture or enter values, then review and save.</p></div><span data-count role="status"></span></div>
      <div class="flex-review-toolbar"><label><input type="checkbox" data-ready> Bloomberg is ready on this laptop; I will leave the desktop untouched.</label>
      <button class="btn btn-primary btn-sm" data-run>Run capture</button><button class="btn btn-secondary btn-sm" data-stop>Stop capture</button></div>
      <details class="flex-review-source"><summary>Setup / use another Bloomberg laptop</summary><p>Calibration: <code>python bbg_ovml_bot.py calibrate</code>. Keep OVML in the calibrated position. No screenshots or Bloomberg deals are saved.</p>
      <button class="btn btn-secondary btn-sm" data-download>Download selected job</button> <code>python bbg_ovml_bot.py run-job job.json</code>
      <label>Import result JSON <input type="file" accept=".json" data-import></label>
      <p>Screen capture supports contiguous strips of 1–12 months with equal monthly quantity. Other schedules require manual review. A batch is at most 100 structures; select another batch after saving.</p></details>
      <p data-status role="status" aria-live="polite">Source valuation date/time must be explicit and match the RFQ date in MYT. A clock alone is insufficient.</p>
      <div class="flex-review-toolbar"><button class="btn btn-secondary btn-sm" data-all>Select all</button><button class="btn btn-secondary btn-sm" data-none>Clear selection</button><button class="btn btn-secondary btn-sm" data-restore>Restore saved values</button></div>
      <div class="flex-review-table" tabindex="0" aria-label="Exact benchmark values"><table><thead><tr><th>Use</th><th>Period · exact strikes</th>${labels.map(l=>`<th>${l}</th>`).join('')}</tr></thead><tbody>${config.session.requested_structures.map(s=>{
        const p = periods.get(s.period_id), q = saved.get(s.structure_id) || {};
        return `<tr data-id="${esc(s.structure_id)}"><td><input type="checkbox" data-use checked aria-label="Select benchmark ${esc(s.structure_id)}"></td><td>${esc(p.label)} · ${esc(s.buy_put_strike)}/${esc(s.sell_put_strike)}<small>${esc(p.delivery_months.join(', '))}</small><small data-basis>${esc(q.source ? q.source + ' · saved' : 'Not saved')}</small></td>${fields.map((f,i)=>`<td><input type="text" data-field="${f}" aria-label="${labels[i]} for ${esc(s.structure_id)}" value="${esc(q[f])}" placeholder="${f==='valuation_at' ? 'DD/MM/YYYY HH:MM:SS' : '—'}" ${f==='valuation_at' ? '' : 'inputmode="decimal"'}></td>`).join('')}</tr>`;
      }).join('')}</tbody></table></div>
      <label class="flex-review-note">Source / review note<textarea data-note rows="2" maxlength="2000" placeholder="Source of manual values, verification or reason for a correction"></textarea></label>
      <label class="flex-review-confirm"><input type="checkbox" data-confirm> I verified the selected exact strikes, delivery months, USD/bbl values and source valuation date/time.</label>
      <button class="btn btn-primary" data-save>Save reviewed benchmarks</button>
      <p class="flex-review-footnote">Only selected rows change. No automatic ranking, execution or Excel sync.</p></section>`;
    root.oninput = event => { if (event.target.matches('[data-field], [data-note]')) { version++; root.querySelector('[data-confirm]').checked=false; counts(); } };
    root.onchange = event => { if (event.target.matches('[data-use]')) { version++; root.querySelector('[data-confirm]').checked=false; } counts(); };
    root.querySelector('[data-all]').onclick = () => { root.querySelectorAll('[data-use]').forEach(e=>e.checked=true); version++; root.querySelector('[data-confirm]').checked=false; counts(); };
    root.querySelector('[data-none]').onclick = () => { root.querySelectorAll('[data-use]').forEach(e=>e.checked=false); version++; root.querySelector('[data-confirm]').checked=false; counts(); };
    root.querySelector('[data-restore]').onclick = () => { contextKey=null; mount(root, options); };
    root.querySelector('[data-download]').onclick = download;
    root.querySelector('[data-import]').onchange = importResult;
    root.querySelector('[data-save]').onclick = save;
    root.querySelector('[data-run]').onclick = start;
    root.querySelector('[data-stop]').onclick = async () => {
      try { await request('/api/bbg-capture/stop', {run_id:run?.run_id}, true); message('Stopping. No values saved.'); }
      catch(e) { message(e.message + ' Press Esc to stop on the desktop.'); }
    };
    if (config.readOnly) root.querySelectorAll('input,textarea,button').forEach(e=>e.disabled=true);
    counts();
  }
  return {mount, reset:()=>{contextKey=null; preview=null; version++;}};
})();
