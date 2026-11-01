/* One canonical capture panel: the Standard ATM markup in index.html.
   Snapshot before application bindings/status updates; Flexible only remaps
   control hooks. Layout, copy, icons, and accessibility stay identical. */
(function (root, factory) {
  const api = factory();
  if (typeof module !== 'undefined' && module.exports) module.exports = api;
  root.RFQBloombergCapturePanel = api;
})(typeof globalThis !== 'undefined' ? globalThis : this, function () {
  const template = typeof document === 'undefined' ? null
    : document.querySelector('#bbgCapturePanel').cloneNode(true);
  const mounts = new WeakMap();
  const controls = new Set();
  const methods = ['api', 'screen'];
  const preferenceKey = 'rfq.benchmark-method';
  let preferred = 'screen'; // preserve the existing workflow until the user chooses
  let apiOnly = false; // department users: screen capture runs on the host desktop only
  try {
    const stored = localStorage.getItem(preferenceKey);
    if (methods.includes(stored)) preferred = stored;
  } catch (_) { /* Preferences are optional; capture must work without storage. */ }
  const hooks = {
    bbgDesktopConfirmed: 'ready', runBbgCaptureBtn: 'run', stopBbgCaptureBtn: 'stop',
    reviewBbgCaptureBtn: 'review', bbgLocalCaptureStatus: 'capture-status',
    bbgCaptureProgress: 'capture-progress', bbgApiPanel: 'api-panel'
  };
  function captureStatus(run) {
    if (!run) return 'Confirm Bloomberg is ready to start.';
    if (run.state === 'countdown') return `Starts in ${run.seconds_remaining ?? 5}s. Switch to Bloomberg.`;
    if (run.state === 'running') return `${run.completed || 0}/${run.total || 0} · ${run.structure || 'Capturing…'}`;
    if (run.state === 'stopping') return 'Stopping capture…';
    if (run.state === 'completed') return `Captured ${run.completed || 0}. Review and save.`;
    if (run.state === 'cancelled' || run.state === 'stopped') return 'Capture stopped. Nothing saved.';
    return globalThis.RFQUI?.errorMessage(run.message || 'Capture did not complete. Try again.')
      || run.message || 'Capture did not complete. Try again.';
  }
  function flexibleHTML() {
    const panel = template.cloneNode(true);
    if (panel.id) panel.id = `flex-${panel.id}`;
    panel.querySelectorAll('[id]').forEach(node => {
      const id = node.id;
      if (hooks[id]) node.setAttribute(`data-${hooks[id]}`, '');
      node.id = `flex-${id}`;
    });
    ['aria-labelledby', 'aria-describedby', 'for'].forEach(attribute => {
      panel.querySelectorAll(`[${attribute}]`).forEach(node => {
        node.setAttribute(attribute, node.getAttribute(attribute).split(' ').map(id => `flex-${id}`).join(' '));
      });
    });
    panel.querySelectorAll('[data-method-choice]').forEach(node => { node.name = 'flex-bbg-price-method'; });
    return panel.outerHTML;
  }

  function mount(panel, settings) {
    if (!panel) return null;
    if (mounts.has(panel)) {
      const existing = mounts.get(panel);
      if (settings) existing.configure(settings);
      return existing;
    }
    const radios = [...panel.querySelectorAll('[data-method-choice]')];
    const sections = [...panel.querySelectorAll('[data-method-panel]')];
    const status = panel.querySelector('[data-method-status]');
    const busy = new Set();
    let options = settings || {}, selected = preferred;
    const blocked = () => busy.size > 0 || options.canSwitch?.() === false;
    function paint() {
      const locked = blocked();
      if (apiOnly) selected = 'api';
      panel.dataset.method = selected;
      radios.forEach(input => {
        input.checked = input.value === selected; input.disabled = locked;
        const choice = apiOnly && input.closest ? input.closest('label') : null;
        if (choice) choice.hidden = input.value !== 'api';
      });
      sections.forEach(section => { section.hidden = section.dataset.methodPanel !== selected; });
      if (status) status.textContent = apiOnly ? 'Fetched on the Bloomberg host.' : locked
        ? 'Finish or stop capture before switching source.'
        : 'Switching source keeps your draft.';
    }
    function select(method) {
      if (!methods.includes(method) || blocked() || (apiOnly && method !== 'api')) { paint(); return false; }
      selected = preferred = method;
      try { localStorage.setItem(preferenceKey, method); } catch (_) { /* no financial state here */ }
      paint();
      return true;
    }
    radios.forEach(input => input.addEventListener('change', () => {
      if (input.checked) select(input.value);
    }));
    const control = {
      select, refresh: paint,
      setBusy(key, value) { value ? busy.add(key) : busy.delete(key); paint(); },
      configure(value) {
        options = value;
        if (!blocked()) selected = preferred;
        paint();
      }
    };
    mounts.set(panel, control);
    controls.add(control);
    paint();
    return control;
  }
  function restrictToApi() {
    apiOnly = true;
    controls.forEach(control => control.refresh());
  }
  return { flexibleHTML, mount, captureStatus, restrictToApi };
});
