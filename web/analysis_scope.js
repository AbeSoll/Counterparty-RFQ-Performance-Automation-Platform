/* Shared analysis-only CP selection. Quotes, RFQ panel and Excel are untouched. */
window.RFQAnalysisScope = (() => {
  const key = 'rfq.analysis.hidden-cps.v1';
  let hidden = new Set(), version = 0;
  const catalogues = new Map();
  try {
    const saved = JSON.parse(sessionStorage.getItem(key) || '[]');
    if (Array.isArray(saved)) hidden = new Set(saved.filter(v => typeof v === 'string'));
  } catch (_) { /* Storage is optional, never block analysis. */ }
  const esc = v => String(v).replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
  const names = () => [...new Set([...catalogues.values()].flat().concat([...hidden]))].sort();
  const hosts = () => [...document.querySelectorAll('[data-analysis-scope]')];
  function sync() {
    const all = names();
    hosts().forEach(host => {
      const list = host.querySelector('[data-cp-list]');
      // Preserve focus/keyboard position on checkbox changes and async refreshes.
      if (list.dataset.names !== JSON.stringify(all)) {
        list.innerHTML = all.map(cp => `<label><input type="checkbox" data-analysis-cp="${esc(cp)}"> <span>${esc(cp)}</span></label>`).join('');
        list.dataset.names = JSON.stringify(all);
      }
      list.querySelectorAll('input').forEach(node => node.checked = !hidden.has(node.dataset.analysisCp));
      host.querySelector('[data-cp-label]').textContent = hidden.size ? `Counterparties · ${hidden.size} hidden` : 'Counterparties · All';
      host.querySelector('[data-scope-note]').textContent = hidden.size
        ? 'Filtered ranking · Live Comparison and Executive Analytics use visible CPs. Master Excel keeps the full panel.'
        : 'All counterparties included';
      if (all.length && all.every(cp => hidden.has(cp))) host.querySelector('[data-scope-note]').textContent = 'No counterparties selected. Show a CP or reset the filter to see rankings.';
      host.classList.toggle('analysis-scope--filtered', hidden.size > 0);
      host.querySelector('[data-restore-cps]').disabled = !hidden.size;
    });
  }
  function change(next) {
    if ([...next].sort().join('\0') === [...hidden].sort().join('\0')) return;
    if (!window.dispatchEvent(new CustomEvent('rfq-analysis-beforechange', {cancelable:true}))) { sync(); return; }
    hidden = next; version++;
    try { sessionStorage.setItem(key, JSON.stringify([...hidden])); } catch (_) {}
    sync();
    window.dispatchEvent(new CustomEvent('rfq-analysis-change'));
  }
  function mount() {
    hosts().filter(host => !host.dataset.mounted).forEach(host => {
      host.dataset.mounted = 'true';
      host.className = 'analysis-scope-bar';
      host.innerHTML = `<details class="analysis-cp-picker">
        <summary><span data-cp-label>Counterparties · All</span></summary>
        <div class="analysis-cp-popover">
          <p>Include in analysis</p>
          <div class="analysis-cp-actions"><button type="button" class="btn btn-xs btn-secondary" data-all-cps>Show all</button><button type="button" class="btn btn-xs btn-secondary" data-no-cps>Hide all</button></div>
          <div data-cp-list class="analysis-cp-list"></div>
          <small>Uncheck to exclude a CP and recalculate rankings. Saved quotes are not changed.</small>
        </div></details>
        <span data-scope-note class="analysis-scope-note" role="status"></span>
        <button type="button" class="btn btn-xs btn-secondary" data-restore-cps>Reset filter</button>`;
      host.addEventListener('change', event => {
        if (!event.target.matches('[data-analysis-cp]')) return;
        const next = new Set(hidden), cp = event.target.dataset.analysisCp;
        event.target.checked ? next.delete(cp) : next.add(cp);
        change(next);
      });
      host.querySelector('[data-all-cps]').onclick = host.querySelector('[data-restore-cps]').onclick = () => change(new Set());
      host.querySelector('[data-no-cps]').onclick = () => change(new Set(names()));
      host.addEventListener('keydown', event => {
        if (event.key === 'Escape') { host.querySelector('details').open = false; host.querySelector('summary').focus(); }
      });
    });
    sync();
  }
  function url(path) {
    const url = new URL(path, window.location.origin);
    url.searchParams.delete('exclude_cp');
    [...hidden].sort().forEach(cp => url.searchParams.append('exclude_cp', cp));
    return url.pathname + url.search;
  }
  function learn(scope, source) {
    if (scope?.available_cps) catalogues.set(source, scope.available_cps);
    mount();
  }
  document.addEventListener('click', event => hosts().forEach(host => {
    if (!host.contains(event.target)) host.querySelector('details').open = false;
  }));
  mount();
  return { url, learn, mount, revision: () => version };
})();
