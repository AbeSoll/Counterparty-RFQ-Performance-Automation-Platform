(function (root, factory) {
  if (typeof module === 'object' && module.exports) {
    module.exports = factory();
  } else {
    root.RFQSessionDropdown = factory();
  }
}(typeof self !== 'undefined' ? self : this, function () {
  'use strict';

  var UNKNOWN_SEQUENCE = Number.MAX_SAFE_INTEGER || 9007199254740991;

  function actualSequence(session) {
    var explicit = Number(session && session.exercise_sequence);
    if (isFinite(explicit) && explicit > 0) return explicit;

    var match = String(session && session.session_id || '').match(/-(\d+)$/);
    return match ? Number(match[1]) : UNKNOWN_SEQUENCE;
  }

  function compareActualSessions(left, right) {
    var sequenceDifference = actualSequence(left) - actualSequence(right);
    if (sequenceDifference) return sequenceDifference;
    return String(left && left.session_id || '').localeCompare(String(right && right.session_id || ''));
  }

  function compareDisplaySessions(left, right) {
    var leftDate = String(left && left.date || '');
    var rightDate = String(right && right.date || '');
    var dateDifference = rightDate.localeCompare(leftDate);
    if (dateDifference) return dateDifference;

    var sequenceDifference = Number(right && right.display_sequence) - Number(left && left.display_sequence);
    if (sequenceDifference) return sequenceDifference;
    return String(right && right.session_id || '').localeCompare(String(left && left.session_id || ''));
  }

  function withDisplaySequences(sessions) {
    var groups = {};
    var dateOrder = [];

    (sessions || []).forEach(function (session) {
      var date = String(session && session.date || '').trim();
      var groupKey = date || ('session:' + String(session && session.session_id || ''));
      if (!groups[groupKey]) {
        groups[groupKey] = [];
        dateOrder.push(groupKey);
      }
      groups[groupKey].push(session);
    });

    var numberedSessions = dateOrder.reduce(function (result, groupKey) {
      groups[groupKey].sort(compareActualSessions).forEach(function (session, index) {
        result.push(Object.assign({}, session, { display_sequence: index + 1 }));
      });
      return result;
    }, []);

    return numberedSessions.sort(compareDisplaySessions);
  }

  return {
    withDisplaySequences: withDisplaySequences
  };
}));
