/* Shared presentation utilities; financial values and mutations stay with their owners. */
(function (root) {
  'use strict';
  const paths = {
    upload: '<path d="M12 16V3m-4 4 4-4 4 4M4 15v5h16v-5"/>',
    users: '<path d="M16 21v-2a4 4 0 0 0-4-4H6a4 4 0 0 0-4 4v2m20 0v-2a4 4 0 0 0-3-3.87M15 3.13a4 4 0 0 1 0 7.75"/><circle cx="9" cy="7" r="4"/>',
    chat: '<path d="M21 11.5a8.4 8.4 0 0 1-.9 3.8 8.5 8.5 0 0 1-7.6 4.7 8.4 8.4 0 0 1-3.8-.9L3 21l1.9-5.7a8.4 8.4 0 0 1-.9-3.8 8.5 8.5 0 0 1 4.7-7.6 8.4 8.4 0 0 1 3.8-.9H13a8.5 8.5 0 0 1 8 8Z"/>',
    calendar: '<rect x="3" y="5" width="18" height="16" rx="2"/><path d="M16 3v4M8 3v4M3 11h18"/>',
    history: '<path d="M3 11a9 9 0 1 1 2.6 7M3 4v7h7m2-4v5l3 2"/>',
    plus: '<path d="M12 5v14M5 12h14"/>',
    close: '<path d="m6 6 12 12M6 18 18 6"/>',
    menu: '<path d="M4 6h16M4 12h16M4 18h16"/>',
    arrow: '<path d="M19 12H5m6-6-6 6 6 6"/>'
  };
  const icon = name => `<svg class="ui-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${paths[name] || paths.chat}</svg>`;
  function dashboardReturn() {
    try {
      const requested = new URL(new URLSearchParams(location.search).get('return_to') || '/', location.origin);
      if (requested.origin === location.origin && ['/', '/index.html'].includes(requested.pathname) && requested.href.length < 4096) return requested.pathname + requested.search;
    } catch (_) {}
    return '/';
  }
  function errorMessage(error) {
    const fallback = 'The request could not be completed. Check saved changes before retrying. Contact support if this continues.';
    const code = String(error?.code || '');
    const raw = error?.message || error?.error || (typeof error === 'string' ? error : '');
    const message = String(raw || '').trim();
    if (code === 'internal_error') return fallback;
    if (/Bloomberg SessionStarted timed out|SessionStartupFailure/i.test(message)) return 'Could not connect to Bloomberg. Sign in to Terminal, then try again.';
    if (/Bloomberg ServiceOpened timed out|ServiceOpenFailure/i.test(message)) return 'Bloomberg data is unavailable. Check Terminal access, then try again.';
    if (/Bloomberg.*timed out/i.test(message)) return 'Bloomberg did not respond in time. Try fetching again.';
    if (/Failed to fetch|NetworkError|Load failed|Network request failed/i.test(message)) return 'Connection lost. Check that RFQ is running, then check saved changes before retrying.';
    if (/Unexpected token|Unexpected end of JSON|JSON.parse|not valid JSON/i.test(message)) return 'Could not read the response. Refresh and check saved changes before retrying.';
    if (/database is locked|database is busy/i.test(message)) return 'RFQ is busy. Wait a moment and check saved changes before retrying.';
    if (/being used by another process|WinError 32/i.test(message)) return 'The file is open in another application. Close it, then try again.';
    if (/PermissionError|Permission denied|Access is denied|WinError 5/i.test(message)) return 'File access was denied. Check the folder permissions or choose another location.';
    if (/Traceback|\[Errno \d+\]|\[WinError \d+\]|sqlite3\.|OperationalError|TypeError|ReferenceError|Cannot read properties|is not a function|is not defined|HTTP (?:500|502|503)/i.test(message)) return fallback;
    // Keep actionable field and business-rule validation intact.
    return message.replace(/^(?:Failed to [^:]+|Parse error|Approve error|Error):\s*/i, '') || fallback;
  }
  root.RFQUI = {icon, dashboardReturn, errorMessage};
  if (typeof document === 'undefined') return;
  document.querySelectorAll('[data-ui-icon]').forEach(node => { node.innerHTML = icon(node.dataset.uiIcon); });
  if (document.body.classList.contains('manual-import-page')) {
    document.querySelectorAll('a[href="/"]').forEach(link => { link.href = dashboardReturn(); });
  }
  const importer = document.querySelector('a#manualImportEntry, #manualImportEntry a');
  importer?.addEventListener('click', () => {
    const target = new URL('/manual-import', location.origin);
    target.searchParams.set('return_to', location.pathname + location.search);
    importer.href = target.pathname + target.search;
  });

  // CP-response picker: docked/non-modal on wide screens, the existing modal
  // focus owner below takes over on smaller screens. No quote state is copied.
  const cpPanel = document.getElementById('historyPanel');
  const cpToggle = document.getElementById('toggleCounterpartyPanel');
  const cpClose = document.getElementById('closeCounterpartyPanel');
  const parser = document.getElementById('parserTab');
  const compact = root.matchMedia('(max-width: 1499px)');
  function syncCPPanel() {
    if (!cpPanel || !cpToggle) return;
    const open = !cpPanel.hidden;
    const modal = open && compact.matches;
    cpToggle.setAttribute('aria-expanded', String(open));
    cpToggle.title = `${open ? 'Hide' : 'Show'} saved counterparties`;
    parser?.classList.toggle('counterparty-drawer-open', open);
    cpPanel.classList.toggle('modal-backdrop', modal);
    cpPanel.classList.toggle('visible', modal);
    if (modal) {
      cpPanel.setAttribute('role', 'dialog');
      cpPanel.setAttribute('aria-modal', 'true');
    } else {
      cpPanel.removeAttribute('role');
      cpPanel.removeAttribute('aria-modal');
    }
  }
  function closeCPPanel() {
    if (!cpPanel || cpPanel.hidden) return;
    const ownsFocus = cpPanel.contains(document.activeElement);
    cpPanel.hidden = true;
    syncCPPanel();
    if (ownsFocus) cpToggle.focus();
  }
  cpToggle?.addEventListener('click', () => {
    if (!cpPanel.hidden) return closeCPPanel();
    cpPanel.hidden = false;
    syncCPPanel();
    if (!compact.matches) (cpPanel.querySelector('.history-item__open') || cpClose)?.focus();
  });
  cpClose?.addEventListener('click', closeCPPanel);
  cpPanel?.addEventListener('click', event => {
    if (compact.matches && (event.target === cpPanel || event.target.closest('.history-item__open'))) closeCPPanel();
  });
  document.addEventListener('keydown', event => {
    if (event.key !== 'Escape' || !cpPanel || cpPanel.hidden || compact.matches || document.querySelector('.modal-backdrop.visible, dialog[open]')) return;
    event.preventDefault(); event.stopImmediatePropagation(); closeCPPanel();
  });
  compact.addEventListener('change', syncCPPanel);
  syncCPPanel();

  // Legacy app-owned modals share focus trapping and restoration. Native dialogs
  // (including the CP directory) retain their browser-managed modality.
  let active = null;
  let returnFocus = null;
  const focusable = modal => [...modal.querySelectorAll('button, input, select, textarea, a[href], [tabindex]')]
    .filter(node => !node.disabled && node.tabIndex >= 0 && node.getClientRects().length);
  function reconcile() {
    const open = [...document.querySelectorAll('.modal-backdrop.visible')];
    // Confirmations may precede their parent dialog in document order.
    // Trap focus in the visibly topmost layer, not simply the last DOM node.
    const next = open.reduce((top, node) => !top || Number(getComputedStyle(node).zIndex) >= Number(getComputedStyle(top).zIndex) ? node : top, null);
    if (next === active) return;
    if (active) {
      document.querySelectorAll('[data-rfq-inert]').forEach(node => { node.inert = false; node.removeAttribute('data-rfq-inert'); });
    }
    if (next) {
      if (!active) returnFocus = document.activeElement;
      active = next;
      let branch = next;
      while (branch.parentElement && branch.parentElement !== document.body) {
        [...branch.parentElement.children].forEach(sibling => {
          if (sibling !== branch && sibling.tagName !== 'SCRIPT' && !sibling.inert && !sibling.classList.contains('modal-backdrop') && !sibling.classList.contains('toast-container') && sibling.tagName !== 'DIALOG') {
            sibling.inert = true; sibling.dataset.rfqInert = 'true';
          }
        });
        branch = branch.parentElement;
      }
      if (!next.contains(document.activeElement)) (next.querySelector('.modal-close') || focusable(next)[0])?.focus();
    } else {
      active = null;
      if (returnFocus?.isConnected) returnFocus.focus();
      returnFocus = null;
    }
  }
  new MutationObserver(records => {
    if (records.some(record => record.target === cpPanel || record.target.matches('.modal-backdrop'))) reconcile();
  }).observe(document.body, {subtree: true, attributes: true, attributeFilter: ['class']});
  document.addEventListener('keydown', event => {
    if (!active || document.querySelector('dialog[open]')) return;
    if (event.key === 'Escape') {
      const cancel = active.querySelector('.modal-close, [id$="CancelBtn"]');
      if (cancel) { event.preventDefault(); event.stopImmediatePropagation(); cancel.click(); }
    }
    if (event.key === 'Tab') {
      const nodes = focusable(active), first = nodes[0], last = nodes[nodes.length - 1];
      if (!first) return;
      if (event.shiftKey && (document.activeElement === first || !active.contains(document.activeElement))) { event.preventDefault(); last.focus(); }
      else if (!event.shiftKey && document.activeElement === last) { event.preventDefault(); first.focus(); }
    }
  });
})(typeof window !== 'undefined' ? window : globalThis);
