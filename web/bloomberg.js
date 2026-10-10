(function attachBloombergReview(root, factory) {
  const api = factory();
  if (typeof module !== 'undefined' && module.exports) module.exports = api;
  root.BloombergReview = api;
})(typeof globalThis !== 'undefined' ? globalThis : this, function createBloombergReview() {
  'use strict';
  const requiredNumericFields = ['atm_strike', 'lower_strike', 'premium', 'swap_ref'];
  const optionalNumericFields = ['upper_avg_vol', 'lower_avg_vol'];
  const numericFields = [...requiredNumericFields, ...optionalNumericFields];
  const fields = ['bop_id', ...numericFields, 'timestamp'];
  const clone = value => JSON.parse(JSON.stringify(value || {}));
  const context = (tokens, sessionId) => ({
    session_id: sessionId || tokens?.session_id || '',
    expected_revision_id: tokens?.expected_revision_id ?? null,
    expected_row_version: tokens?.expected_row_version ?? null,
  });
  const sameContext = (left, right) => Boolean(left && right && left.session_id &&
    ['session_id', 'expected_revision_id', 'expected_row_version'].every(key => left[key] === right[key]));
  const valueText = value => (value == null || value === 'undefined') ? '' : String(value);
  const priceDisplay = value => {
    const text = valueText(value).trim();
    return /^[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:e[+-]?\d+)?$/i.test(text) && Number.isFinite(Number(text))
      ? Number(text).toFixed(2) : text;
  };
  const priceInputValue = input => input?.value === input?.dataset.displayValue
    ? input.dataset.exactValue : input?.value ?? '';
  const setPriceInput = (input, value) => {
    const text = valueText(value);
    input.dataset.exactValue = text;
    input.dataset.displayValue = priceDisplay(text);
    input.value = input.dataset.displayValue;
    input.title = text ? `Full precision: ${text}. Focus to edit.` : '';
  };
  const number = value => {
    const text = valueText(value).replace(/%/g, '').trim();
    if (!text) return null;
    return /^[+-]?(?:\d+\.?\d*|\.\d+)$/.test(text) && Number.isFinite(Number(text)) ? Number(text) : NaN;
  };
  const decimalSpelling = value => {
    const text = valueText(value).replace(/%/g, '').trim();
    if (!text) return null;
    if (!/^[+-]?(?:\d+\.?\d*|\.\d+)$/.test(text)) return undefined;
    const negative = text.startsWith('-');
    const [whole, fraction = ''] = text.replace(/^[+-]/, '').split('.');
    const result = `${whole.replace(/^0+/, '') || '0'}${fraction.replace(/0+$/, '') ? '.' + fraction.replace(/0+$/, '') : ''}`;
    return (negative && result !== '0' ? '-' : '') + result;
  };
  const equivalent = (field, left, right) => numericFields.includes(field)
    ? decimalSpelling(left) === decimalSpelling(right)
    : valueText(left).trim() === valueText(right).trim();

  function validTimestamp(value) {
    const text = valueText(value).trim();
    const clock = '(?:[01]\\d|2[0-3]):[0-5]\\d(?::[0-5]\\d(?:\\.\\d+)?)?(?:Z|[+-](?:[01]\\d|2[0-3]):[0-5]\\d)?';
    if (new RegExp(`^${clock}$`).test(text)) return true;
    const iso = new RegExp(`^(\\d{4})-(\\d{2})-(\\d{2})[T ]${clock}$`).exec(text);
    const local = /^(\d{2})\/(\d{2})\/(\d{4}) (?:[01]\d|2[0-3]):[0-5]\d(?::[0-5]\d)?$/.exec(text);
    if (!iso && !local) return false;
    const [year, month, day] = iso ? [+iso[1], +iso[2], +iso[3]] : [+local[3], +local[2], +local[1]];
    const date = new Date(Date.UTC(year, month - 1, day));
    return date.getUTCFullYear() === year && date.getUTCMonth() === month - 1 && date.getUTCDate() === day;
  }

  function editedRow(baseline, values) {
    const result = { ...clone(baseline), ...values };
    const changed = fields.some(field => !equivalent(field, baseline?.[field], values[field]));
    result.source = changed && (baseline?.source || baseline?.provenance)
      ? 'MANUAL_EDIT' : baseline?.source || 'MANUAL';
    return result;
  }

  function isIdentifierPreview(preview) {
    const rows = Object.values(preview?.benchmarks || {});
    return Boolean(preview?.source === 'BOP_ID_LIST' && preview.success === true &&
      !(preview.errors || []).length && rows.length &&
      rows.every(row => row.source === 'BOP_ID_ASSIGNED' && valueText(row.bop_id).trim()));
  }

  function canApply(preview, currentContext) {
    const rows = Object.values(preview?.benchmarks || {});
    return Boolean(preview?.preview_id && sameContext(preview.context, currentContext) &&
      (isIdentifierPreview(preview) ||
        (preview.complete === true && rows.length && rows.every(row => row.validation_status === 'ready'))));
  }

  function applyPreview(preview, currentContext, baseline) {
    if (!canApply(preview, currentContext)) throw new Error('Only a complete, ready preview for this RFQ can be applied.');
    const rows = clone(baseline);
    Object.entries(preview.benchmarks).forEach(([key, item]) => {
      rows[key] = clone(item);
      // Missing values never inherit an earlier saved valuation or a browser clock.
      fields.forEach(field => { rows[key][field] = item[field] ?? ''; });
      if (isIdentifierPreview(preview)) {
        [...numericFields, 'timestamp'].forEach(field => { rows[key][field] = ''; });
      }
    });
    return rows;
  }

  function serialize(rows) {
    const benchmarks = {};
    for (const [key, row] of Object.entries(rows)) {
      if (fields.every(field => !valueText(row[field]).trim())) continue;
      const output = clone(row);
      const exact = row.source === 'BOP_API' || row.provenance?.original_source === 'BOP_API' || row.provenance?.mapping_verified === true;
      const [tenor, band] = key.split('|');
      Object.assign(output, { tenor, band });
      for (const field of requiredNumericFields) {
        output[field] = exact ? decimalSpelling(row[field]) : number(row[field]);
        if (output[field] == null || (!exact && !Number.isFinite(output[field]))) {
          throw new Error(`${tenor} ${band}: ${field.replaceAll('_', ' ')} is required and must be a valid number.`);
        }
      }
      for (const field of optionalNumericFields) {
        const val = exact ? decimalSpelling(row[field]) : number(row[field]);
        if (val !== null) {
          if (val === undefined || (!exact && !Number.isFinite(val))) {
            throw new Error(`${tenor} ${band}: ${field.replaceAll('_', ' ')} must be a valid number.`);
          }
          output[field] = val;
        } else {
          output[field] = null;
        }
      }
      output.timestamp = valueText(row.timestamp).trim();
      if (!validTimestamp(output.timestamp)) {
        throw new Error(`${tenor} ${band}: enter a valid valuation time (HH:MM:SS) or source date and time.`);
      }
      output.bop_id = valueText(row.bop_id).trim();
      benchmarks[key] = output;
    }
    return benchmarks;
  }

  return Object.freeze({ requiredNumericFields, optionalNumericFields, numericFields, fields, clone, context, sameContext, valueText, priceDisplay, priceInputValue, setPriceInput, validTimestamp, editedRow, isIdentifierPreview, canApply, applyPreview, serialize });
});
