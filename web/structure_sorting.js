(function (root, factory) {
  if (typeof module === 'object' && module.exports) {
    module.exports = factory();
  } else {
    root.RFQStructureSorting = factory();
  }
}(typeof self !== 'undefined' ? self : this, function () {
  'use strict';

  var MONTH_INDEX = {
    jan: 0, feb: 1, mar: 2, apr: 3, may: 4, jun: 5,
    jul: 6, aug: 7, sep: 8, oct: 9, nov: 10, dec: 11
  };
  var UNKNOWN_VALUE = Number.MAX_SAFE_INTEGER || 9007199254740991;

  function tenorSortKey(tenor) {
    var value = String(tenor || '').trim();
    var month = value.match(/^(Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)(\d{2}|\d{4})$/i);
    if (month) {
      var yr = Number(month[2]);
      yr = yr < 100 ? 2000 + yr : yr;
      return [0, yr, 0, MONTH_INDEX[month[1].toLowerCase()], value.toLowerCase()];
    }

    var quarter = value.match(/^Q([1-4])(\d{2}|\d{4})$/i);
    if (quarter) {
      var yr = Number(quarter[2]);
      yr = yr < 100 ? 2000 + yr : yr;
      return [0, yr, 1, Number(quarter[1]), value.toLowerCase()];
    }

    return [1, UNKNOWN_VALUE, 0, 0, value.toLowerCase()];
  }

  function compareTenors(left, right) {
    var leftKey = tenorSortKey(left);
    var rightKey = tenorSortKey(right);
    for (var index = 0; index < leftKey.length; index += 1) {
      if (leftKey[index] < rightKey[index]) return -1;
      if (leftKey[index] > rightKey[index]) return 1;
    }
    return 0;
  }

  function sortTenors(tenors) {
    return (tenors || []).slice().sort(compareTenors);
  }

  function bandSortValue(band) {
    var numeric = Number(String(band || '').trim());
    return isFinite(numeric) ? Math.abs(numeric) : UNKNOWN_VALUE;
  }

  function compareStructures(left, right) {
    var tenorComparison = compareTenors(left && left.tenor, right && right.tenor);
    if (tenorComparison) return tenorComparison;

    var leftBand = bandSortValue(left && left.band);
    var rightBand = bandSortValue(right && right.band);
    if (leftBand !== rightBand) return leftBand - rightBand;

    return String(left && left.band || '').localeCompare(String(right && right.band || ''));
  }

  function sortStructuresForDisplay(structures) {
    return (structures || []).slice().sort(compareStructures);
  }

  function isStandardPeriod(period) {
    if (!period) return false;
    var label = String(period.label || '').trim().replace(/[\s'’]/g, '');
    var months = period.delivery_months || [];
    if (/^(Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)(\d{2}|\d{4})$/i.test(label) && months.length === 1) return true;
    if (/^Q[1-4](\d{2}|\d{4})$/i.test(label) && months.length === 3) return true;
    if (/^(?:[12]H|H[12])(\d{2}|\d{4})$/i.test(label) && months.length === 6) return true;
    if (/^(?:Cal|C)(\d{2}|\d{4})$/i.test(label) && months.length === 12) return true;
    return false;
  }

  function periodSortKey(period) {
    if (!period) return [1, UNKNOWN_VALUE, 0, 0, ''];
    var label = String(period.label || '').trim().replace(/[\s'’]/g, '');
    var months = (period.delivery_months || []).slice().sort();
    var first = months[0] || '9999-99';
    var ym = first.split('-');
    var yr = Number(ym[0]) || 2099;
    var m = Number(ym[1]) || 12;
    var len = months.length;
    var isCal = len === 12 || /^(?:Cal|C)/i.test(label);
    var isStd = isStandardPeriod(period);
    // 1: Standard sub-annual periods (Q1, 1H, 2H etc.)
    // 2: Custom periods
    // 3: Cal (Full annual strip)
    var group = isCal ? 3 : (isStd ? 1 : 2);
    return [0, yr, group, m, len, label.toLowerCase()];
  }

  function comparePeriods(a, b) {
    var ka = periodSortKey(a), kb = periodSortKey(b);
    for (var i = 0; i < ka.length; i++) {
      if (ka[i] < kb[i]) return -1;
      if (ka[i] > kb[i]) return 1;
    }
    return 0;
  }

  function sortPeriodsForDisplay(periods) {
    return (periods || []).slice().sort(comparePeriods);
  }

  function sortExactStructuresForDisplay(structures, periods) {
    var pMap = new Map((periods || []).map(function (p) { return [p.period_id, p]; }));
    return (structures || []).slice().sort(function (a, b) {
      var pa = pMap.get(a.period_id) || { period_id: a.period_id, label: a.period_id, delivery_months: a.delivery_months };
      var pb = pMap.get(b.period_id) || { period_id: b.period_id, label: b.period_id, delivery_months: b.delivery_months };
      var pc = comparePeriods(pa, pb);
      if (pc) return pc;
      var buyDiff = Number(b.buy_put_strike || 0) - Number(a.buy_put_strike || 0);
      if (buyDiff !== 0) return buyDiff;
      var sellDiff = Number(b.sell_put_strike || 0) - Number(a.sell_put_strike || 0);
      if (sellDiff !== 0) return sellDiff;
      return String(a.structure_id || '').localeCompare(String(b.structure_id || ''));
    });
  }

  return {
    tenorSortKey: tenorSortKey,
    compareTenors: compareTenors,
    sortTenors: sortTenors,
    bandSortValue: bandSortValue,
    compareStructures: compareStructures,
    sortStructuresForDisplay: sortStructuresForDisplay,
    isStandardPeriod: isStandardPeriod,
    comparePeriods: comparePeriods,
    sortPeriodsForDisplay: sortPeriodsForDisplay,
    sortExactStructuresForDisplay: sortExactStructuresForDisplay
  };
}));

