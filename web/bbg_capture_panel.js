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
  const methods = ['api', 'screen', 'remote'];
  const preferenceKey = 'rfq.benchmark-method';
  let preferred = 'screen'; // preserve the existing workflow until the user chooses
  try {
    const stored = localStorage.getItem(preferenceKey);
    if (methods.includes(stored)) preferred = stored;
  } catch (_) { /* Preferences are optional; capture must work without storage. */ }
  const hooks = {
    bbgDesktopConfirmed: 'ready', runBbgCaptureBtn: 'run', stopBbgCaptureBtn: 'stop',
    reviewBbgCaptureBtn: 'review', downloadBbgAutomationJobBtn: 'download',
    importBbgAutomationResultBtn: 'import-trigger', bbgAutomationResultFile: 'import',
    bbgLocalCaptureStatus: 'capture-status', bbgAutomationStatus: 'remote-status',
    bbgCaptureProgress: 'capture-progress', bbgApiPanel: 'api-panel'
  };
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
      panel.dataset.method = selected;
      radios.forEach(input => { input.checked = input.value === selected; input.disabled = locked; });
      sections.forEach(section => { section.hidden = section.dataset.methodPanel !== selected; });
      if (status) status.textContent = locked
        ? 'Finish the current operation before changing method. Stop capture remains in this panel.'
        : 'Changing method keeps your draft prices. You can also enter values directly in the table.';
    }
    function select(method) {
      if (!methods.includes(method) || blocked()) { paint(); return false; }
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
    paint();
    return control;
  }
  return { flexibleHTML, mount };
});
