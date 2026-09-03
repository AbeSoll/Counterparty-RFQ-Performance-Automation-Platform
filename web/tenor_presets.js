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

  return {
    quarterTenors: quarterTenors,
    preservePairsForTenors: preservePairsForTenors
  };
}));
