(function attachRfqDates(root, factory) {
  const api = factory();
  if (typeof module !== 'undefined' && module.exports) module.exports = api;
  root.RFQDates = api;
})(typeof globalThis !== 'undefined' ? globalThis : this, function createRfqDates() {
  'use strict';
  const timestampFormat = new Intl.DateTimeFormat('en-GB', {
    timeZone: 'Asia/Kuala_Lumpur', year: 'numeric', month: '2-digit', day: '2-digit',
    hour: '2-digit', minute: '2-digit', second: '2-digit', hourCycle: 'h23'
  });

  function date(value, missing = 'Missing') {
    if (value == null || value === '') return missing;
    // Calendar dates have no timezone; never shift an RFQ's exercise day.
    const match = /^(\d{4})-(\d{2})-(\d{2})$/.exec(value);
    return match ? `${match[3]}-${match[2]}-${match[1]}` : String(value);
  }

  function dateTime(value, missing = 'Missing') {
    if (value == null || value === '') return missing;
    // Only parse canonical timestamps, never guess the order of a slash date.
    if (!/^\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:\d{2})$/.test(value)) return String(value);
    const instant = new Date(value);
    if (Number.isNaN(instant.getTime())) return String(value);
    const p = Object.fromEntries(timestampFormat.formatToParts(instant).map(part => [part.type, part.value]));
    return `${p.day}-${p.month}-${p.year} ${p.hour}:${p.minute}:${p.second} MYT`;
  }

  function sessionId(value, missing = '—') {
    if (value == null || value === '') return missing;
    // Presentation only. API keys, links, sorting and stored IDs stay canonical.
    const match = /^(\d{4})(\d{2})(\d{2})(-\d+)$/.exec(String(value));
    if (!match) return String(value);
    const calendar = new Date(`${match[1]}-${match[2]}-${match[3]}T00:00:00Z`);
    if (Number.isNaN(calendar.getTime()) || calendar.toISOString().slice(0, 10) !== `${match[1]}-${match[2]}-${match[3]}`) return String(value);
    return `${match[3]}${match[2]}${match[1]}${match[4]}`;
  }

  function comparison(path, value) {
    if (typeof value !== 'string') return value;
    if (/\/(?:session_id|source_session_id)$/.test(path)) return sessionId(value);
    if (/\/(?:date|delivery_start|delivery_end)$/.test(path)) return date(value);
    if (/\/(?:sent_at|arrival_at)\/value$|\/valuation_at$/.test(path)) return dateTime(value);
    return value;
  }

  function time(value, missing = 'Missing') {
    const formatted = dateTime(value, missing);
    const match = / (\d{2}:\d{2}:\d{2}) MYT$/.exec(formatted);
    return match ? match[1] : formatted;
  }

  return Object.freeze({ date, dateTime, time, sessionId, comparison });
});
