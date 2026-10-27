(function (root, factory) {
  if (typeof module === 'object' && module.exports) {
    module.exports = factory();
  } else {
    root.RFQTenorPresets = factory();
  }
}(typeof self !== 'undefined' ? self : this, function () {
  'use strict';

  var QUARTER_MONTHS = {
    q1: ['Jan', 'Feb', 'Mar'],
    q2: ['Apr', 'May', 'Jun'],
    q3: ['Jul', 'Aug', 'Sep'],
    q4: ['Oct', 'Nov', 'Dec']
  };
  var MONTH_NAMES = ['JAN','FEB','MAR','APR','MAY','JUN','JUL','AUG','SEP','OCT','NOV','DEC'];

  function monthRange(start, end) {
    var endpoints = [start, end].map(function (value) {
      var match = String(value || '').match(/^(20\d{2})-(0[1-9]|1[0-2])$/);
      if (!match) throw new Error('Choose both start and end months.');
      return Number(match[1]) * 12 + Number(match[2]) - 1;
    });
    if (endpoints[1] < endpoints[0]) throw new Error('End month must be on or after start month.');
    var months = Array.from({length:endpoints[1] - endpoints[0] + 1}, function (_, i) {
      var index = endpoints[0] + i;
      return Math.floor(index / 12) + '-' + String(index % 12 + 1).padStart(2, '0');
    });
    var first = MONTH_NAMES[Number(start.slice(5)) - 1], last = MONTH_NAMES[Number(end.slice(5)) - 1];
    var year1 = start.slice(2, 4), year2 = end.slice(2, 4);
    var label = start === end ? first + "'" + year1
      : year1 === year2 ? first + '-' + last + "'" + year1 : first + "'" + year1 + '-' + last + "'" + year2;
    return {label:label, delivery_months:months};
  }

  function deliveryYearSuffix(rfqDate) {
    var match = String(rfqDate || '').match(/^(\d{4})-(\d{2})-(\d{2})$/);
    if (!match) {
      throw new Error('Select a valid RFQ date before applying a quarter preset.');
    }

    var deliveryYear = Number(match[1]) + 1;
    return ('0' + (deliveryYear % 100)).slice(-2);
  }

  function quarterTenors(quarter, rfqDate) {
    var normalizedQuarter = String(quarter || '').toLowerCase();
    var months = QUARTER_MONTHS[normalizedQuarter];
    if (!months) {
      throw new Error('Unknown quarter preset: ' + quarter);
    }

    var yearSuffix = deliveryYearSuffix(rfqDate);
    var tenors = months.map(function (month) {
      return month + yearSuffix;
    });
    tenors.push(normalizedQuarter.toUpperCase() + yearSuffix);
    return tenors;
  }

  function preservePairsForTenors(pairs, tenors) {
    var allowedTenors = {};
    (tenors || []).forEach(function (tenor) {
      allowedTenors[String(tenor).toLowerCase()] = true;
    });

    return (pairs || []).filter(function (pair) {
      return pair && allowedTenors[String(pair.tenor || '').toLowerCase()];
    });
  }

  function exactPeriod(label, selectedYear) {
    var text = String(label).replace(/[\s'’\-]/g, '').toUpperCase();
    var match = text.match(/^(JAN|FEB|MAR|APR|MAY|JUN|JUL|AUG|SEP|OCT|NOV|DEC|Q[1-4]|[12]H|H[12]|CAL)(\d{4}|\d{2})?$/);
    if (!match) throw new Error('Use a month, quarter, half-year or Cal label, or supply custom months.');
    var token = match[1].replace(/^H([12])$/, '$1H');
    var year = match[2] ? Number(match[2]) + (match[2].length === 2 ? 2000 : 0) : Number(selectedYear);
    if (!Number.isInteger(year) || year < 2000 || year > 2099) throw new Error('Select a delivery year between 2000 and 2099.');
    var names = MONTH_NAMES;
    var start = names.indexOf(token) + 1;
    var count = 1;
    if (token[0] === 'Q') { start = (Number(token[1]) - 1) * 3 + 1; count = 3; }
    if (token === '1H' || token === '2H') { start = token === '1H' ? 1 : 7; count = 6; }
    if (token === 'CAL') { start = 1; count = 12; }
    return { label: token + "'" + String(year).slice(-2),
      delivery_months: Array.from({length: count}, function (_, i) { return year + '-' + String(start + i).padStart(2, '0'); }) };
  }

  return {
    monthRange: monthRange,
    exactPeriod: exactPeriod,
    quarterTenors: quarterTenors,
    preservePairsForTenors: preservePairsForTenors
  };
}));
