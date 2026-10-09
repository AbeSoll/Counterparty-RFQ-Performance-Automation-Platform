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

    // Date range aliases: e.g. Jan-27 Mar-27 or Jan27-Mar27
    var range = value.match(/^([A-Za-z]{3})[\s'’\-]*(\d{2}|\d{4})\s*[-–/]?\s*([A-Za-z]{3})[\s'’\-]*(\d{2}|\d{4})$/i);
    if (range) {
      var m1 = MONTH_INDEX[range[1].toLowerCase()];
      var m2 = MONTH_INDEX[range[3].toLowerCase()];
      var y1 = Number(range[2]); y1 = y1 < 100 ? 2000 + y1 : y1;
      var y2 = Number(range[4]); y2 = y2 < 100 ? 2000 + y2 : y2;
      if (m1 !== undefined && m2 !== undefined && y1 === y2) {
        if (m1 === 0 && m2 === 2) return [0, y1, 1, 1, value.toLowerCase()]; // Q1
        if (m1 === 3 && m2 === 5) return [0, y1, 1, 2, value.toLowerCase()]; // Q2
        if (m1 === 6 && m2 === 8) return [0, y1, 1, 3, value.toLowerCase()]; // Q3
        if (m1 === 9 && m2 === 11) return [0, y1, 1, 4, value.toLowerCase()]; // Q4
        if (m1 === 0 && m2 === 5) return [0, y1, 2, 1, value.toLowerCase()]; // 1H
        if (m1 === 6 && m2 === 11) return [0, y1, 2, 2, value.toLowerCase()]; // 2H
        if (m1 === 0 && m2 === 11) return [0, y1, 4, 0, value.toLowerCase()]; // Cal
      }
    }

    // Monthly tenors: Jan through Dec (e.g. Jan27, Jan'27, Jan)
    var month = value.match(/^(Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)(?:[\s'’\-]*(\d{2}|\d{4}))?$/i);
    if (month) {
      var yr = month[2] ? Number(month[2]) : 0;
      yr = (yr && yr < 100) ? 2000 + yr : yr;
      return [0, yr, 0, MONTH_INDEX[month[1].toLowerCase()], value.toLowerCase()];
    }

    // Quarterly tenors: Q1-Q4 or 1Q-4Q (e.g. Q127, 1Q27, Q1'27, Q1)
    var quarter = value.match(/^(?:Q([1-4])|([1-4])Q)(?:[\s'’\-]*(\d{2}|\d{4}))?$/i);
    if (quarter) {
      var qNum = Number(quarter[1] || quarter[2]);
      var yr = quarter[3] ? Number(quarter[3]) : 0;
      yr = (yr && yr < 100) ? 2000 + yr : yr;
      return [0, yr, 1, qNum, value.toLowerCase()];
    }

    // Half-year tenors: 1H-2H or H1-H2 (e.g. 1H27, H127, 1H)
    var half = value.match(/^(?:([12])H|H([12]))(?:[\s'’\-]*(\d{2}|\d{4}))?$/i);
    if (half) {
      var hNum = Number(half[1] || half[2]);
      var yr = half[3] ? Number(half[3]) : 0;
      yr = (yr && yr < 100) ? 2000 + yr : yr;
      return [0, yr, 2, hNum, value.toLowerCase()];
    }

    // Calendar year tenors: Cal, Calendar, C, FY (e.g. Cal27, CAL'27, C27, Calendar27, Cal)
    var calendar = value.match(/^(?:Cal(?:endar)?|C|FY)(?:[\s'’\-]*(\d{2}|\d{4}))?$/i);
    if (calendar) {
      var yr = calendar[1] ? Number(calendar[1]) : 0;
      yr = (yr && yr < 100) ? 2000 + yr : yr;
      return [0, yr, 4, 0, value.toLowerCase()];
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

  function compareCandidates(a, b, session) {
    if (!a && !b) return 0;
    if (!a) return 1;
    if (!b) return -1;

    var structures = session && session.requested_structures;
    var periods = session && session.delivery_periods;
    var periodMap = {};
    if (periods) {
      periods.forEach(function (p) { periodMap[p.period_id] = p; });
    }
    var structMap = {};
    if (structures) {
      structures.forEach(function (s) { structMap[s.structure_id] = s; });
    }

    var structA = a.structure_id ? structMap[a.structure_id] : null;
    var structB = b.structure_id ? structMap[b.structure_id] : null;

    var pA = structA ? periodMap[structA.period_id] : (a.period_id ? periodMap[a.period_id] : null);
    var pB = structB ? periodMap[structB.period_id] : (b.period_id ? periodMap[b.period_id] : null);

    var labelA = (pA && pA.label) || a.period_label || a.tenor || '';
    var labelB = (pB && pB.label) || b.period_label || b.tenor || '';

    var tenorComparison = comparePeriods(pA || {label: labelA}, pB || {label: labelB});
    if (tenorComparison !== 0) return tenorComparison;

    var buyA = Number(a.buy_put_strike != null ? a.buy_put_strike : (structA ? structA.buy_put_strike : 0)) || 0;
    var buyB = Number(b.buy_put_strike != null ? b.buy_put_strike : (structB ? structB.buy_put_strike : 0)) || 0;
    if (buyA !== buyB) return buyA - buyB;

    var sellA = Number(a.sell_put_strike != null ? a.sell_put_strike : (structA ? structA.sell_put_strike : 0)) || 0;
    var sellB = Number(b.sell_put_strike != null ? b.sell_put_strike : (structB ? structB.sell_put_strike : 0)) || 0;
    if (sellA !== sellB) return sellA - sellB;

    var lineA = Array.isArray(a.source_lines) && a.source_lines.length ? a.source_lines[0] : (Number(a.source_line) || 0);
    var lineB = Array.isArray(b.source_lines) && b.source_lines.length ? b.source_lines[0] : (Number(b.source_line) || 0);
    if (lineA !== lineB) return lineA - lineB;

    return String(a.candidate_id || '').localeCompare(String(b.candidate_id || ''));
  }

  function sortCandidatesForDisplay(candidates, session) {
    return (candidates || []).slice().sort(function (a, b) {
      return compareCandidates(a, b, session);
    });
  }

  function sortQuotesForDisplay(quotes, session) {
    return (quotes || []).slice().sort(function (a, b) {
      return compareCandidates(a, b, session);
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

  // Display terms, not hashes or guessed suffixes. Quantities remain separate
  // groups even when the tenor and strike labels happen to be identical.
  function groupPairwiseEvidenceDetails(details) {
    var groups = new Map();
    (details || []).forEach(function (item) {
      var months = item.delivery_months || [];
      var quantities = item.monthly_quantities_bbl || [];
      var key = JSON.stringify([item.tenor, months, quantities, item.quote_basis, item.settlement_convention, item.product]);
      var schedule = item.show_schedule ? ' (' + months.join(', ') + ')' : '';
      var quantity = quantities.length && new Set(quantities).size === 1
        ? Number(quantities[0]).toLocaleString('en-US', {maximumFractionDigits: 20}) + ' bbl/month'
        : item.quantity_label;
      if (!groups.has(key)) groups.set(key, {tenor: item.tenor, heading: item.tenor + schedule,
        quantity: quantity, title: months.map(function (month, i) {
          return month + ': ' + (quantities[i] || 'unknown') + ' bbl';
        }).join('; ') + ' · ' + (item.quote_basis || 'Basis not recorded') + ' · ' + (item.settlement_convention || 'Settlement not recorded'), details: []});
      groups.get(key).details.push(item.strikes);
    });
    return Array.from(groups.values()).sort(function (a, b) {
      return compareTenors(a.tenor, b.tenor) || a.heading.localeCompare(b.heading) ||
        a.quantity.localeCompare(b.quantity, undefined, {numeric: true});
    }).map(function (group) {
      group.details.sort(function (a, b) {
        var x = a.match(/\d+(?:\.\d+)?/g) || [], y = b.match(/\d+(?:\.\d+)?/g) || [];
        return Number(x[0]) - Number(y[0]) || Number(x[1] || 0) - Number(y[1] || 0) || a.localeCompare(b);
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
    strikeLabel: function (s) { return s.product === 'BRENT_APO_PUT' ? s.buy_put_strike + ' Put' : s.buy_put_strike + '/' + s.sell_put_strike; },
    tenorSortKey: tenorSortKey,
    compareTenors: compareTenors,
    sortTenors: sortTenors,
    bandSortValue: bandSortValue,
    compareStructures: compareStructures,
    sortStructuresForDisplay: sortStructuresForDisplay,
    sortPeriodsForDisplay: sortPeriodsForDisplay,
    sortExactStructuresForDisplay: sortExactStructuresForDisplay,
    compareCandidates: compareCandidates,
    sortCandidatesForDisplay: sortCandidatesForDisplay,
    sortQuotesForDisplay: sortQuotesForDisplay,
    groupPairwiseEvidenceLabels: groupPairwiseEvidenceLabels,
    groupPairwiseEvidenceDetails: groupPairwiseEvidenceDetails,
    isStandardPeriod: isStandardPeriod
  };
}));
