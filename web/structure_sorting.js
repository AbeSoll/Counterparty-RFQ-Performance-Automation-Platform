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
    var value = String(tenor || '').trim().replace(/[\s'’]/g, '');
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

    var half = value.match(/^(?:([12])H|H([12]))(\d{2}|\d{4})$/i);
    if (half) {
      var yr = Number(half[3]);
      return [0, yr < 100 ? 2000 + yr : yr, 2, Number(half[1] || half[2]), value.toLowerCase()];
    }
    var calendar = value.match(/^(?:Cal|C)(\d{2}|\d{4})$/i);
    if (calendar) {
      var yr = Number(calendar[1]);
      return [0, yr < 100 ? 2000 + yr : yr, 4, 0, value.toLowerCase()];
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

  // Display order only. Never mutate revision-bound schedules, IDs or stored rows.
  function periodKey(period) {
    var key = tenorSortKey(period.label);
    if (key[0] === 0) return key;
    var first = (period.delivery_months || []).slice().sort()[0] || '';
    return [0, Number(first.slice(0, 4)) || UNKNOWN_VALUE, 3, first, String(period.label || '')];
  }
  function comparePeriods(left, right) {
    var a = periodKey(left), b = periodKey(right);
    for (var i = 0; i < a.length; i += 1) {
      if (a[i] < b[i]) return -1;
      if (a[i] > b[i]) return 1;
    }
    return 0;
  }
  function sortPeriodsForDisplay(periods) {
    return (periods || []).slice().sort(comparePeriods);
  }
  function sortExactStructuresForDisplay(structures, periods) {
    var byId = {};
    (periods || []).forEach(function (p) { byId[p.period_id] = p; });
    return (structures || []).slice().sort(function (a, b) {
      var order = comparePeriods(byId[a.period_id] || {label:a.period_label}, byId[b.period_id] || {label:b.period_label});
      return order || Number(a.buy_put_strike) - Number(b.buy_put_strike) || Number(a.sell_put_strike) - Number(b.sell_put_strike);
    });
  }
  function groupPairwiseEvidenceLabels(labels) {
    var groups = new Map();
    (labels || []).forEach(function (label) {
      var parts = String(label).split(/\s+·\s+/);
      var tenor = parts.shift();
      var detail = parts.join(' · ');
      var schedule = detail.match(/\s+(\([^)]*\))$/);
      if (schedule) detail = detail.slice(0, -schedule[0].length);
      var heading = tenor + (schedule ? ' ' + schedule[1] : '');
      if (!groups.has(heading)) groups.set(heading, {tenor: tenor, heading: heading, details: []});
      if (detail) groups.get(heading).details.push(detail);
    });
    return Array.from(groups.values()).sort(function (a, b) {
      return compareTenors(a.tenor, b.tenor) || a.heading.localeCompare(b.heading);
    }).map(function (group) {
      group.details.sort(function (a, b) {
        var x = a.match(/^(\d+(?:\.\d+)?)\s*\/\s*(\d+(?:\.\d+)?)$/);
        var y = b.match(/^(\d+(?:\.\d+)?)\s*\/\s*(\d+(?:\.\d+)?)$/);
        if (x && y) return Number(x[1]) - Number(y[1]) || Number(x[2]) - Number(y[2]);
        return a.localeCompare(b, undefined, {numeric: true});
      });
      return group;
    });
  }
  function isStandardPeriod(period) {
    var key = tenorSortKey(period.label);
    if (key[0] !== 0) return false;
    var count = key[2] === 0 ? 1 : key[2] === 1 ? 3 : key[2] === 2 ? 6 : 12;
    var start = key[2] === 0 ? key[3] + 1 : key[2] === 1 ? (key[3] - 1) * 3 + 1 : key[2] === 2 ? (key[3] - 1) * 6 + 1 : 1;
    var months = (period.delivery_months || []).slice().sort();
    if (months.length !== count) return false;
    for (var i = 0; i < count; i += 1) {
      if (months[i] !== key[1] + '-' + ('0' + (start + i)).slice(-2)) return false;
    }
    return true;
  }

  return {
    tenorSortKey: tenorSortKey,
    compareTenors: compareTenors,
    sortTenors: sortTenors,
    bandSortValue: bandSortValue,
    compareStructures: compareStructures,
    sortStructuresForDisplay: sortStructuresForDisplay,
    sortPeriodsForDisplay: sortPeriodsForDisplay,
    sortExactStructuresForDisplay: sortExactStructuresForDisplay,
    groupPairwiseEvidenceLabels: groupPairwiseEvidenceLabels,
    isStandardPeriod: isStandardPeriod
  };
}));
