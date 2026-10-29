/* Shared, synchronous theme bootstrap. Run before styles on every route. */
(function (root) {
  'use strict';
  const key = 'rfq_theme';
  const valid = value => value === 'light' || value === 'dark';
  let preference;
  try { preference = root.localStorage.getItem(key); } catch (_) {}
  let current = valid(preference) ? preference : 'light';
  const icons = {
    dark: '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M20.5 13.2A8.7 8.7 0 0 1 10.8 3.5a8.7 8.7 0 1 0 9.7 9.7Z"/></svg>',
    light: '<svg viewBox="0 0 24 24" aria-hidden="true"><circle cx="12" cy="12" r="4"/><path d="M12 2v2m0 16v2M2 12h2m16 0h2M5 5l1.5 1.5m11 11L19 19M5 19l1.5-1.5m11-11L19 5"/></svg>'
  };
  function syncControls() {
    document.querySelectorAll('#themeToggleBtn, [data-theme-toggle]').forEach(button => {
      const next = current === 'light' ? 'dark' : 'light';
      button.title = `Switch to ${next} mode`;
      button.setAttribute('aria-label', button.title);
      button.innerHTML = icons[next];
    });
  }
  let painted = false, paintVersion = 0;
  function apply(value, persist = true) {
    if (!valid(value)) return;
    const changing = painted && value !== current;
    current = value;
    const rootNode = document.documentElement;
    if (changing) rootNode.classList.add('theme-switching');
    rootNode.dataset.theme = current;
    rootNode.style.colorScheme = current;
    if (persist) { try { root.localStorage.setItem(key, current); } catch (_) {} }
    syncControls();
    if (changing) {
      const version = ++paintVersion;
      root.requestAnimationFrame(() => root.requestAnimationFrame(() => {
        if (version === paintVersion) rootNode.classList.remove('theme-switching');
      }));
    }
    painted = true;
    if (changing) root.dispatchEvent(new CustomEvent('rfq:themechange', {detail: current}));
  }
  root.RFQTheme = {current: () => current, set: apply, toggle: () => apply(current === 'light' ? 'dark' : 'light'), syncControls};
  apply(current, false);
  document.addEventListener('DOMContentLoaded', () => {
    syncControls();
    document.querySelectorAll('[data-theme-toggle]').forEach(button => button.addEventListener('click', root.RFQTheme.toggle));
  });
  root.addEventListener('storage', event => { if (event.key === key && valid(event.newValue)) apply(event.newValue, false); });
  root.addEventListener('pageshow', () => {
    try { const saved = root.localStorage.getItem(key); if (valid(saved) && saved !== current) apply(saved, false); } catch (_) {}
  });
})(window);
