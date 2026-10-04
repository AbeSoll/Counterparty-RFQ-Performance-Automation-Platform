/* One canonical capture panel: the Standard ATM markup in index.html.
   Snapshot before application bindings/status updates; Flexible only remaps
   control hooks. Layout, copy, icons, and accessibility stay identical. */
window.RFQBloombergCapturePanel = (() => {
  const template = document.querySelector('#bbgTab .bbg-capture-panel').cloneNode(true);
  const hooks = {
    bbgDesktopConfirmed: 'ready', runBbgCaptureBtn: 'run', stopBbgCaptureBtn: 'stop',
    reviewBbgCaptureBtn: 'review', downloadBbgAutomationJobBtn: 'download',
    importBbgAutomationResultBtn: 'import-trigger', bbgAutomationResultFile: 'import',
    bbgLocalCaptureStatus: 'capture-status', bbgAutomationStatus: 'remote-status',
    bbgCaptureProgress: 'capture-progress', bbgApiPanel: 'api-panel'
  };
  function flexibleHTML() {
    const panel = template.cloneNode(true);
    panel.querySelectorAll('[id]').forEach(node => {
      const id = node.id;
      if (hooks[id]) node.setAttribute(`data-${hooks[id]}`, '');
      node.id = `flex-${id}`;
    });
    panel.querySelectorAll('[aria-labelledby]').forEach(node => {
      node.setAttribute('aria-labelledby', node.getAttribute('aria-labelledby').split(' ').map(id => `flex-${id}`).join(' '));
    });
    return panel.outerHTML;
  }
  return { flexibleHTML };
})();
