(function attachBbgLinkedFields(root, factory) {
  const api = factory();
  if (typeof module !== 'undefined' && module.exports) module.exports = api;
  root.BbgLinkedFields = api;
})(typeof globalThis !== 'undefined' ? globalThis : this, function createBbgLinkedFields() {
  function shiftStrike(rawValue, offset) {
    const text = String(rawValue ?? '').trim();
    if (!text) return '';
    const value = Number(text);
    if (!Number.isFinite(value)) return '';

    const decimalMatch = text.match(/\.(\d+)/);
    const decimalPlaces = decimalMatch ? decimalMatch[1].length : 2;
    const factor = 10 ** decimalPlaces;
    const shifted = Math.round((value + offset) * factor) / factor;
    return shifted.toFixed(decimalPlaces);
  }

  function deriveReference(field, rawValue, band) {
    const text = String(rawValue ?? '').trim();
    if (!text) return { action: 'clear', reference: '' };
    if (!Number.isFinite(Number(text))) return { action: 'invalid', reference: '' };

    if (field === 'lower_strike') {
      const width = Math.abs(parseFloat(band)) || 5;
      return { action: 'sync', reference: shiftStrike(text, width) };
    }
    return { action: 'sync', reference: text };
  }

  return { deriveReference, shiftStrike };
});
