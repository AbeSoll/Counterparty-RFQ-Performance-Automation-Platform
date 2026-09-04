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
    var month = value.match(/^(Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)(\d{2})$/i);
    if (month) {
      return [0, Number(month[2]), 0, MONTH_INDEX[month[1].toLowerCase()], value.toLowerCase()];
    }

    var quarter = value.match(/^Q([1-4])(\d{2})$/i);
    if (quarter) {
      return [0, Number(quarter[2]), 1, Number(quarter[1]), value.toLowerCase()];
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

  return {
    sortStructuresForDisplay: sortStructuresForDisplay
  };
}));
