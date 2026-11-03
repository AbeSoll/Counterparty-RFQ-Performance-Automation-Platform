/**
 * app.js — RFQ Review Dashboard Frontend Logic (Session-Driven)
 * =============================================================
 * Handles dynamic session config (+ add tenor), BBG benchmarks,
 * CP response parsing, inline verification, live cross-CP comparison matrix,
 * and direct Master Excel (.xlsx) exportation.
 */

// ================================================================
// State
// ================================================================
const FRONTEND_VERSION = '2026.11.02.1';
let exactParseRequest = 0;
let revisionTokens = null;
let parseRevisionTokens = null;
let bbgDraft = null;
let bbgPreview = null;
let bbgRequestSerial = 0;
let bbgTableVersion = 0;
let bbgSaveInFlight = false;
const revisionMutations = new Set(['/api/session','/api/bbg-benchmark','/api/approve','/api/exact-quote-update','/api/reset-session','/api/remove-cp','/api/update-cp-time','/api/sessions/delete','/api/insight-ratings','/api/insight-ratings/reset']);
async function rfqFetch(url, options = {}) {
  const path = String(url).split('?')[0];
  if (options.method === 'POST' && revisionMutations.has(path)) {
    const body = options.body ? JSON.parse(options.body) : {};
    const binding = path === '/api/approve' ? parseRevisionTokens : revisionTokens;
    options = {...options, headers: {...options.headers, 'Content-Type': 'application/json'}, body: JSON.stringify({...binding, ...body})};
  }
  const response = await window.fetch(url, options);
  if (response.ok && options.method === 'POST' && (revisionMutations.has(path) || path === '/api/sessions/load' || path === '/api/sessions/new')) {
    state.lastSummaryData = null;
    state.summaryLoadedFor = '';
    state.bbgPaintKey = '';
    window.TreasuryDashboard?.invalidate();
  }
  if (response.ok && (path === '/api/session' || path === '/api/sessions/load' || path === '/api/sessions/new' || revisionMutations.has(path) || path === '/api/parse')) {
    const data = await response.clone().json();
    if (path === '/api/parse') parseRevisionTokens = data.revision_tokens;
    // Benchmark handlers adopt tokens only after checking their original draft context.
    else if (data.revision_tokens && path !== '/api/bbg-benchmark') revisionTokens = data.revision_tokens;
    if (data.review_url) window.location.assign(data.review_url);
  }
  return response;
}

const state = {
  session: {
    session_id: '',
    date: '',
    exercise_sequence: 1,
    commodity: 'Brent (CO1)',
    tenors: ['Jan27', 'Feb27', 'Mar27', 'Q127'],
    bands: ['-5', '-10'],
    tenor_band_pairs: [
      { tenor: 'Jan27', band: '-5' }, { tenor: 'Jan27', band: '-10' },
      { tenor: 'Feb27', band: '-5' }, { tenor: 'Feb27', band: '-10' },
      { tenor: 'Mar27', band: '-5' }, { tenor: 'Mar27', band: '-10' },
      { tenor: 'Q127', band: '-5' }, { tenor: 'Q127', band: '-10' },
    ],
    rfq_t: '16:40:21',
    expected_quote_count: 8,
    bbg_benchmarks: {},
  },
  approvedCPs: {},           // cp_name -> CPQuote dict
  currentParseResult: null,  // latest CP quote parsed
  currentQuoteById: new Map(), // stable client quote id -> parsed quote object
  modifiedFields: new Set(), // tracked edits
  isCreatingSession: false,
  allCpSortMode: 'isda-first',  // 'overall' | 'isda-first'
  dailyMetricSortMode: 'overall', // Daily operational table only
  metricSortMode: 'best', // best | wins | bbg | responsiveness | coverage
  cumulativeMatrixDimension: 'bbg', // 'bbg' | 'best' | 'resp' | 'wins' | 'rfqs'
  matrixRowMode: 'date',
  cumulativeSelectionKey: '',
  monthlySelectedSessionIds: new Set(),
  monthlyAvailableSessions: [],
  lastSummaryData: null,
  lastMonthlyData: null,
  lastMonthlyFingerprint: '',
  monthlyLoading: false,
  sessionLoading: false,
  masterExportPending: false,
  hiddenMonthlyRows: new Set(),
  insightRatings: {},
  insightDirtyCPs: new Set(),
};

function syncAllSortGroupButtons() {
  const mode = state.allCpSortMode || 'isda-first';
  $$('#allCpSortGroup .pill-btn, #monthlySortGroup .pill-btn').forEach(btn => {
    btn.classList.toggle('active', btn.dataset.sort === mode);
  });
  const statusText = $('#monthlySummaryStatusText');
  if (statusText) {
    statusText.textContent = mode === 'isda-first'
      ? 'ISDA banks first, then other categories.'
      : 'All counterparties ranked together.';
  }
}

// ================================================================
// DOM Elements
// ================================================================
const $ = (sel) => document.querySelector(sel);
const $$ = (sel) => document.querySelectorAll(sel);
const deploymentWarning = $('#deploymentWarning');
const footerYear = $('#footerYear');
if (footerYear) footerYear.textContent = String(new Date().getFullYear());

// Header & Tabs
const navTabs = $$('.nav-tab[data-tab]');
const tabPanes = $$('.tab-pane');
const sessionSummaryPill = $('#sessionSummaryPill');
const sessionConfigBtn = $('#sessionConfigBtn');
const bbgBadge = $('#bbgBadge');
const approvedBadge = $('#approvedBadge');
const approvedSidebarCount = $('#approvedSidebarCount');
const sidebarToggleBtn = $('#sidebarToggleBtn');
const mobileNavBtn = $('#mobileNavBtn');
const sidebarScrim = $('#sidebarScrim');
let navigationReturnFocus = null;

function setNavigationState(open, mobile = false) {
  if (!mobile || !open) closeMobileNavigation();
  document.body.classList.toggle('sidebar-collapsed', !mobile && !open);
  document.body.classList.toggle('sidebar-mobile-open', mobile && open);
  if (sidebarToggleBtn) {
    sidebarToggleBtn.setAttribute('aria-expanded', String(!(!mobile && !open)));
    sidebarToggleBtn.setAttribute('aria-label', !mobile && !open ? 'Expand navigation' : 'Collapse navigation');
    sidebarToggleBtn.title = !mobile && !open ? 'Expand navigation' : 'Collapse navigation';
    const icon = sidebarToggleBtn.querySelector('span[aria-hidden="true"]');
    if (icon) icon.textContent = !mobile && !open ? '›' : '‹';
  }
  if (mobileNavBtn) mobileNavBtn.setAttribute('aria-expanded', String(mobile && open));
  if (mobile && open) {
    navigationReturnFocus = document.activeElement;
    $('.app-shell__body').inert = true;
    $('#appSidebar').setAttribute('role', 'dialog');
    $('#appSidebar').setAttribute('aria-modal', 'true');
    $('#appSidebar').querySelector('.nav-tab')?.focus();
  }
}

function closeMobileNavigation() {
  const wasOpen = document.body.classList.contains('sidebar-mobile-open');
  document.body.classList.remove('sidebar-mobile-open');
  if (mobileNavBtn) mobileNavBtn.setAttribute('aria-expanded', 'false');
  $('#appSidebar')?.removeAttribute('role');
  $('#appSidebar')?.removeAttribute('aria-modal');
  if (wasOpen) {
    $('.app-shell__body').inert = false;
    if (navigationReturnFocus?.isConnected) navigationReturnFocus.focus();
    navigationReturnFocus = null;
  }
}

// Modal Elements
const sessionModal = $('#sessionModal');
const closeSessionModal = $('#closeSessionModal');
const sessionDate = $('#sessionDate');
const sessionCommodity = $('#sessionCommodity');
const sessionRfqT = $('#sessionRfqT');
const sessionRfqTDate = $('#sessionRfqTDate');
const tenorTagsContainer = $('#tenorTags');
const newTenorInput = $('#newTenorInput');
const addTenorBtn = $('#addTenorBtn');
const tenorCountLabel = $('#tenorCountLabel');
const bandTagsContainer = $('#bandTags');
const newBandInput = $('#newBandInput');
const addBandBtn = $('#addBandBtn');
const bandCountLabel = $('#bandCountLabel');
const bandQuickSelector = $('#bandQuickSelector');
const tenorBandPairSelector = $('#tenorBandPairSelector');
const calcTenorCount = $('#calcTenorCount');
const calcBandCount = $('#calcBandCount');
const calcTotalExpected = $('#calcTotalExpected');
const saveSessionConfigBtn = $('#saveSessionConfigBtn');
const resetSessionBtn = $('#resetSessionBtn');
const deleteSessionBtn = $('#deleteSessionBtn');

// Flexible Multi-Structure RFQ Composer Elements (Phase 2 Planning)
const composerModeSelector = $('#composerModeSelector');
const modeLegacyBtn = $('#modeLegacyBtn');
const modeFlexibleBtn = $('#modeFlexibleBtn');
const composerModeLockNotice = $('#composerModeLockNotice');
const composerModeStatusBadge = $('#composerModeStatusBadge');
const legacyComposerSection = $('#legacyComposerSection');
const flexibleComposerSection = $('#flexibleComposerSection');

const flexPeriodTags = $('#flexPeriodTags');
const flexPeriodCountLabel = $('#flexPeriodCountLabel');

const flexStrikeTags = $('#flexStrikeTags');
const flexStrikeCountLabel = $('#flexStrikeCountLabel');
const newFlexBuyStrike = $('#newFlexBuyStrike');
const newFlexSellStrike = $('#newFlexSellStrike');
const flexWidthBadge = $('#flexWidthBadge');
const addFlexStrikeBtn = $('#addFlexStrikeBtn');

const flexMatrixContainer = $('#flexMatrixContainer');
const flexSelectAllBtn = $('#flexSelectAllBtn');
const flexDeselectAllBtn = $('#flexDeselectAllBtn');
const flexMatrixCountLabel = $('#flexMatrixCountLabel');

const flexImpactSection = $('#flexImpactSection');
const flexImpactStatusBadge = $('#flexImpactStatusBadge');
const flexImpactSummary = $('#flexImpactSummary');
const flexImpactAdded = $('#flexImpactAdded');
const flexImpactRemoved = $('#flexImpactRemoved');
const flexImpactChanged = $('#flexImpactChanged');
const flexBlockedAlert = $('#flexBlockedAlert');
const flexRevisionAuditBox = $('#flexRevisionAuditBox');
const flexChangeReason = $('#flexChangeReason');
const flexImpactConfirmed = $('#flexImpactConfirmed');

// Planning Mode Banners across downstream tabs
const planningParserBanner = $('#planningParserBanner');
const planningBbgBanner = $('#planningBbgBanner');
const planningBbgTableContainer = $('#planningBbgTableContainer');
const planningSummaryBanner = $('#planningSummaryBanner');
const planningSummaryTableContainer = $('#planningSummaryTableContainer');
const planningAnalyticsBanner = $('#planningAnalyticsBanner');

// Parser Tab
const cpSelect = $('#cpSelect');
const updateRfqABadge = $('#updateRfqABadge');
const rfqAInput = $('#rfqAInput');
const rfqADateInput = $('#rfqADateInput');
const pasteArea = $('#pasteArea');
const parseBtn = $('#parseBtn');
const manualQuotesBtn = $('#manualQuotesBtn');
const clearBtn = $('#clearBtn');
const emptyState = $('#emptyState');
const statsRow = $('#statsRow');
const statCP = $('#statCP');
const statQuotes = $('#statQuotes');
const statCoverageBreakdown = $('#statCoverageBreakdown');
const statReviewStatus = $('#statReviewStatus');
const statReviewSub = $('#statReviewSub');
const statTurnaround = $('#statTurnaround');
const errorsPanel = $('#errorsPanel');
const errorsList = $('#errorsList');
const tableContainer = $('#tableContainer');
const quoteTableBody = $('#quoteTableBody');
const tableTag = $('#tableTag');
const approveGroup = $('#approveGroup');
const approveBtn = $('#approveBtn');
const approveCpName = $('#approveCpName');
const approvalStatus = $('#approvalStatus');
const approvalStatusTitle = $('#approvalStatusTitle');
const approvalStatusReasons = $('#approvalStatusReasons');
const approvalAcknowledgeWrap = $('#approvalAcknowledgeWrap');
const approvalAcknowledge = $('#approvalAcknowledge');
const historyList = $('#historyList');

// Topbar Session Selector Elements
const sessionSelect = $('#sessionSelect');
const btnNewSession = $('#btnNewSession');
const sessionPicker = $('#sessionPicker');
const sessionPickerTrigger = $('#sessionPickerTrigger');
const sessionPickerMenu = $('#sessionPickerMenu');
const sessionPickerSearch = $('#sessionPickerSearch');
const sessionPickerOptions = $('#sessionPickerOptions');
const sessionPickerValue = $('#sessionPickerValue');
const sessionPickerHint = $('#sessionPickerHint');

const sessionViewCalBtn = $('#sessionViewCalBtn');
const sessionViewTreeBtn = $('#sessionViewTreeBtn');
const sessionJumpActiveBtn = $('#sessionJumpActiveBtn');
const sessionPickerCalendarView = $('#sessionPickerCalendarView');
const sessionPickerTreeView = $('#sessionPickerTreeView');
const sessionCalPrevMonth = $('#sessionCalPrevMonth');
const sessionCalTitle = $('#sessionCalTitle');
const sessionCalNextMonth = $('#sessionCalNextMonth');
const sessionCalYears = $('#sessionCalYears');
const sessionCalGrid = $('#sessionCalGrid');
const sessionCalTrancheDrawer = $('#sessionCalTrancheDrawer');

let sessionPickerData = [];
let sessionPickerViewMode = 'calendar'; // 'calendar' or 'tree'
let sessionCalYear = 2026;
let sessionCalMonth = 7; // August (0-indexed: 0=Jan, 7=Aug)
let sessionTreeCollapsed = {}; // key -> boolean
let sessionSelectedCalDate = null; // 'YYYY-MM-DD'

const CAL_MONTH_NAMES = ['January', 'February', 'March', 'April', 'May', 'June', 'July', 'August', 'September', 'October', 'November', 'December'];
const CAL_WEEKDAYS = ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun'];

function syncSessionPickerToActive() {
  const activeId = sessionSelect ? sessionSelect.value : '';
  const active = sessionPickerData.find(s => s.session_id === activeId);
  if (active) {
    if (state.session && state.session.session_id === active.session_id && active.display_sequence) {
      state.session.display_sequence = active.display_sequence;
    }
    if (sessionPickerValue) {
      sessionPickerValue.textContent = rfqDropdownLabel(active);
      if (sessionPickerTrigger) sessionPickerTrigger.title = rfqSessionDetails(active);
    }
    if (active.date && active.date.length >= 7) {
      const parts = active.date.split('-');
      const y = parseInt(parts[0], 10);
      const m = parseInt(parts[1], 10) - 1;
      if (!isNaN(y) && !isNaN(m)) {
        sessionCalYear = y;
        sessionCalMonth = m;
      }
    }
    const yr = String(active.date || '').slice(0, 4);
    const mo = String(active.date || '').slice(0, 7);
    if (yr) sessionTreeCollapsed[yr] = false;
    if (mo) sessionTreeCollapsed[mo] = false;
  }
}

function selectSessionFromPicker(sessionId) {
  if (!sessionId) return;
  if (sessionSelect) {
    sessionSelect.value = sessionId;
    sessionSelect.dispatchEvent(new Event('change', { bubbles: true }));
  }
  const active = sessionPickerData.find(s => s.session_id === sessionId);
  if (sessionPickerValue && active) {
    sessionPickerValue.textContent = rfqDropdownLabel(active);
    if (sessionPickerTrigger) sessionPickerTrigger.title = rfqSessionDetails(active);
  }
  closeSessionPicker();
}

function switchSessionPickerView(mode) {
  sessionPickerViewMode = mode;
  if (sessionViewCalBtn) sessionViewCalBtn.classList.toggle('is-active', mode === 'calendar');
  if (sessionViewTreeBtn) sessionViewTreeBtn.classList.toggle('is-active', mode === 'tree');
  if (sessionPickerCalendarView) sessionPickerCalendarView.style.display = mode === 'calendar' ? 'flex' : 'none';
  if (sessionPickerTreeView) sessionPickerTreeView.style.display = mode === 'tree' ? 'block' : 'none';
  renderSessionPicker(sessionPickerSearch ? sessionPickerSearch.value : '');
}

function renderSessionCalendar() {
  if (!sessionCalGrid) return;
  if (sessionCalTitle) {
    sessionCalTitle.textContent = `${CAL_MONTH_NAMES[sessionCalMonth]} ${sessionCalYear}`;
  }

  // Render Year Quick Pills
  if (sessionCalYears) {
    const yearsSet = new Set();
    sessionPickerData.forEach(s => {
      const y = parseInt(String(s.date || '').slice(0, 4), 10);
      if (!isNaN(y)) yearsSet.add(y);
    });
    yearsSet.add(sessionCalYear);
    const years = Array.from(yearsSet).sort((a, b) => b - a);
    sessionCalYears.innerHTML = '';
    years.forEach(yr => {
      const pill = document.createElement('button');
      pill.type = 'button';
      pill.className = `session-picker__cal-year-pill${yr === sessionCalYear ? ' is-active' : ''}`;
      pill.textContent = yr;
      pill.addEventListener('click', (e) => {
        e.stopPropagation();
        sessionCalYear = yr;
        if (sessionCalTrancheDrawer) sessionCalTrancheDrawer.style.display = 'none';
        renderSessionCalendar();
      });
      sessionCalYears.appendChild(pill);
    });
  }

  // Clear Grid
  sessionCalGrid.innerHTML = '';

  // Weekday Headers
  CAL_WEEKDAYS.forEach((day, idx) => {
    const head = document.createElement('div');
    head.className = `cal-head-day${idx >= 5 ? ' is-weekend' : ''}`;
    head.textContent = day;
    sessionCalGrid.appendChild(head);
  });

  const daysInMonth = new Date(sessionCalYear, sessionCalMonth + 1, 0).getDate();
  const startDay = new Date(sessionCalYear, sessionCalMonth, 1).getDay();
  // Monday is 0, Sunday is 6
  const startOffset = (startDay + 6) % 7;

  // Empty cells for offset
  for (let i = 0; i < startOffset; i++) {
    const emptyCell = document.createElement('div');
    emptyCell.className = 'cal-cell cal-cell--empty';
    sessionCalGrid.appendChild(emptyCell);
  }

  // Map sessions for current month
  const curMonthPrefix = `${sessionCalYear}-${String(sessionCalMonth + 1).padStart(2, '0')}`;
  const dayMap = {};
  sessionPickerData.forEach(s => {
    if (s.date && s.date.startsWith(curMonthPrefix)) {
      const parts = s.date.split('-');
      const d = parseInt(parts[2], 10);
      if (!dayMap[d]) dayMap[d] = [];
      dayMap[d].push(s);
    }
  });

  const activeSessionId = sessionSelect ? sessionSelect.value : '';

  for (let day = 1; day <= daysInMonth; day++) {
    const dow = (startOffset + day - 1) % 7;
    const isWeekend = dow >= 5;
    const sessions = dayMap[day] || [];
    const dateStr = `${curMonthPrefix}-${String(day).padStart(2, '0')}`;
    const dateLabel = formatDateDDMMYYYY(dateStr);

    const cell = document.createElement('button');
    cell.type = 'button';
    cell.className = 'cal-cell';
    if (isWeekend) cell.classList.add('cal-cell--weekend');

    const topWrap = document.createElement('div');
    topWrap.className = 'cal-cell__top';
    const dayNum = document.createElement('span');
    dayNum.className = 'cal-cell__day-num';
    dayNum.textContent = day;
    topWrap.appendChild(dayNum);

    const btmWrap = document.createElement('div');
    btmWrap.className = 'cal-cell__bottom';

    if (sessions.length > 0) {
      cell.classList.add('cal-cell--has-rfq');
      const complete = sessions.filter(s => s.approved_count >= 13).length;
      const partial = sessions.filter(s => s.approved_count > 0 && s.approved_count < 13).length;
      const drafts = sessions.length - complete - partial;
      const statusLabel = `${complete} with 13+ CPs, ${partial} with partial responses, ${drafts} draft${drafts === 1 ? '' : 's'}`;
      const detailLabel = sessions.length === 1 ? (sessions[0].approved_count > 0 ? `${sessions[0].approved_count} CPs` : 'Draft') : statusLabel;
      const dayLabel = `${dateLabel}: ${sessions.length} RFQ session${sessions.length === 1 ? '' : 's'}, ${detailLabel}`;
      cell.setAttribute('aria-label', dayLabel);
      cell.title = dayLabel;
      if (sessions.length > 1) {
        cell.classList.add('cal-cell--multi');
        cell.setAttribute('aria-controls', 'sessionCalTrancheDrawer');
        cell.setAttribute('aria-expanded', 'false');
        const badge = document.createElement('span');
        const tone = complete === sessions.length ? 'green' : complete + partial > 0 ? 'amber' : 'slate';
        badge.className = `cal-cell__multi-badge cal-cell__multi-badge--${tone}`;
        badge.textContent = `×${sessions.length}`;
        badge.title = dayLabel;
        btmWrap.appendChild(badge);
      }

      const isActive = sessions.some(s => s.session_id === activeSessionId);
      cell.setAttribute('aria-pressed', String(isActive));
      if (isActive) {
        cell.classList.add('cal-cell--active-session');
        cell.setAttribute('aria-label', `${dayLabel}, active session`);
      }

      if (sessions.length === 1) {
        const dotsWrap = document.createElement('div');
        dotsWrap.className = 'cal-cell__dots';
        const s = sessions[0];
        const dot = document.createElement('span');
        const dotType = s.approved_count >= 13 ? 'cal-dot--green' : s.approved_count > 0 ? 'cal-dot--amber' : 'cal-dot--slate';
        dot.className = `cal-dot ${dotType}`;
        dot.setAttribute('aria-hidden', 'true');
        dotsWrap.appendChild(dot);
        btmWrap.appendChild(dotsWrap);

        const cpText = document.createElement('span');
        cpText.className = 'cal-cell__cp-text';
        cpText.textContent = s.approved_count > 0 ? `${s.approved_count} CPs` : 'Draft';
        btmWrap.appendChild(cpText);
      }

      cell.addEventListener('click', (e) => {
        e.stopPropagation();
        if (sessions.length === 1) {
          selectSessionFromPicker(sessions[0].session_id);
        } else {
          openTrancheDrawer(dateStr, sessions);
          sessionCalGrid.querySelectorAll('[aria-expanded]').forEach(dayCell => dayCell.setAttribute('aria-expanded', String(dayCell === cell)));
        }
      });
    } else {
      cell.disabled = true;
      cell.setAttribute('aria-label', `${dateLabel}: no RFQ sessions`);
    }

    cell.appendChild(topWrap);
    cell.appendChild(btmWrap);
    sessionCalGrid.appendChild(cell);
  }
  positionSessionPickerMenu();
}

function openTrancheDrawer(dateStr, sessions) {
  if (!sessionCalTrancheDrawer) return;
  sessionSelectedCalDate = dateStr;
  const activeSessionId = sessionSelect ? sessionSelect.value : '';
  const formattedDate = formatDateDDMMYYYY(dateStr);

  sessionCalTrancheDrawer.innerHTML = `
    <div class="session-picker__tranche-head">
      <span>${formattedDate} · ${sessions.length} RFQs</span>
      <span style="font-size:10px; color:var(--text-muted);">Select RFQ</span>
    </div>
    <div class="session-picker__tranche-list"></div>
  `;

  const listEl = sessionCalTrancheDrawer.querySelector('.session-picker__tranche-list');
  sessions.forEach(s => {
    const item = document.createElement('button');
    item.type = 'button';
    item.className = `session-picker__tranche-item${s.session_id === activeSessionId ? ' is-selected' : ''}`;
    const dotType = s.approved_count >= 13 ? 'cal-dot--green' : s.approved_count > 0 ? 'cal-dot--amber' : 'cal-dot--slate';
    const badge = s.approved_count > 0 ? `${s.approved_count} CPs` : 'Empty';
    item.title = rfqSessionDetails(s);
    item.innerHTML = `
      <span class="session-picker__tranche-label">
        <span class="cal-dot ${dotType}"></span>
        ${escHtml(rfqDropdownLabel(s).split(' · ').slice(-1)[0])}
      </span>
      <span class="session-picker__tranche-meta">${badge}</span>
    `;
    item.addEventListener('click', (e) => {
      e.stopPropagation();
      selectSessionFromPicker(s.session_id);
    });
    listEl.appendChild(item);
  });

  sessionCalTrancheDrawer.style.display = 'flex';
  positionSessionPickerMenu();
  listEl.querySelector('button')?.focus({ preventScroll: true });
  sessionCalTrancheDrawer.scrollIntoView({ block: 'nearest' });
}

function renderSessionTree(filter = '') {
  if (!sessionPickerOptions) return;
  const query = String(filter).trim().toLowerCase();
  const visible = sessionPickerData.filter(s =>
    `${rfqDropdownLabel(s)} ${s.session_id} ${RFQDates.sessionId(s.session_id)} ${s.date || ''} ${s.approved_count || 0} cps`.toLowerCase().includes(query)
  );

  const years = {};
  visible.forEach(s => {
    const year = String(s.date || '').slice(0, 4) || 'Other';
    const month = String(s.date || '').slice(0, 7) || 'Other RFQ dates';
    if (!years[year]) years[year] = {};
    if (!years[year][month]) years[year][month] = [];
    years[year][month].push(s);
  });

  sessionPickerOptions.innerHTML = '';
  if (!visible.length) {
    sessionPickerOptions.innerHTML = '<div class="session-picker__empty">No matching RFQ sessions</div>';
    return;
  }

  const activeSessionId = sessionSelect ? sessionSelect.value : '';

  Object.keys(years).sort((a, b) => b.localeCompare(a)).forEach(year => {
    const yearGroup = document.createElement('div');
    yearGroup.className = 'session-picker__year-group';
    const isYearCollapsed = query ? false : (sessionTreeCollapsed[year] === true);
    if (isYearCollapsed) yearGroup.classList.add('is-collapsed');

    let yearCount = 0;
    Object.values(years[year]).forEach(arr => { yearCount += arr.length; });

    const yearToggle = document.createElement('button');
    yearToggle.type = 'button';
    yearToggle.className = 'session-picker__year-toggle';
    yearToggle.innerHTML = `<span><span class="chevron">▼</span> ${escHtml(year)}</span><span class="session-picker__option-meta">${yearCount} session${yearCount === 1 ? '' : 's'}</span>`;
    yearToggle.addEventListener('click', (e) => {
      e.stopPropagation();
      sessionTreeCollapsed[year] = !sessionTreeCollapsed[year];
      yearGroup.classList.toggle('is-collapsed', sessionTreeCollapsed[year]);
    });
    yearGroup.appendChild(yearToggle);

    const yearBody = document.createElement('div');
    yearBody.className = 'session-picker__year-body';

    Object.keys(years[year]).sort((a, b) => b.localeCompare(a)).forEach(month => {
      const monthGroup = document.createElement('div');
      monthGroup.className = 'session-picker__month-group';
      const isMonthCollapsed = query ? false : (sessionTreeCollapsed[month] === true);
      if (isMonthCollapsed) monthGroup.classList.add('is-collapsed');

      const monthLabel = month.length === 7 ? new Date(`${month}-01T00:00:00`).toLocaleDateString('en-US', { month: 'long', year: 'numeric' }) : month;
      const monthSessions = years[year][month];

      const monthToggle = document.createElement('button');
      monthToggle.type = 'button';
      monthToggle.className = 'session-picker__month-toggle';
      monthToggle.innerHTML = `<span><span class="chevron">▼</span> ${escHtml(monthLabel)}</span><span class="session-picker__option-meta">${monthSessions.length}</span>`;
      monthToggle.addEventListener('click', (e) => {
        e.stopPropagation();
        sessionTreeCollapsed[month] = !sessionTreeCollapsed[month];
        monthGroup.classList.toggle('is-collapsed', sessionTreeCollapsed[month]);
      });
      monthGroup.appendChild(monthToggle);

      const monthBody = document.createElement('div');
      monthBody.className = 'session-picker__month-body';

      monthSessions.forEach(s => {
        const option = document.createElement('button');
        option.type = 'button';
        option.className = 'session-picker__option';
        option.setAttribute('role', 'option');
        const isSelected = s.session_id === activeSessionId;
        option.setAttribute('aria-selected', isSelected ? 'true' : 'false');
        option.title = rfqSessionDetails(s);

        const dotType = s.approved_count >= 13 ? 'cal-dot--green' : s.approved_count > 0 ? 'cal-dot--amber' : 'cal-dot--slate';
        const badge = s.approved_count > 0 ? `${s.approved_count} CPs` : 'Empty';

        option.innerHTML = `
          <span style="display:flex; align-items:center; gap:7px;">
            <span class="cal-dot ${dotType}"></span>
            ${escHtml(rfqDropdownLabel(s))}
          </span>
          <span class="session-picker__option-meta">${badge}</span>
        `;
        option.addEventListener('click', (e) => {
          e.stopPropagation();
          selectSessionFromPicker(s.session_id);
        });
        monthBody.appendChild(option);
      });

      monthGroup.appendChild(monthBody);
      yearBody.appendChild(monthGroup);
    });

    yearGroup.appendChild(yearBody);
    sessionPickerOptions.appendChild(yearGroup);
  });
}

function renderSessionPicker(filter = '') {
  const query = String(filter).trim().toLowerCase();
  const visible = sessionPickerData.filter(s =>
    `${rfqDropdownLabel(s)} ${s.session_id} ${RFQDates.sessionId(s.session_id)} ${s.date || ''} ${s.approved_count || 0} cps ${s.approved_count > 0 ? '' : 'empty draft'}`.toLowerCase().includes(query)
  );

  if (sessionPickerHint) {
    if (query) {
      sessionPickerHint.textContent = `${visible.length} session${visible.length === 1 ? '' : 's'} matching "${filter}"`;
    } else {
      sessionPickerHint.textContent = `${sessionPickerData.length} total sessions · ${sessionPickerViewMode === 'calendar' ? 'Trading calendar view' : 'Hierarchical tree view'}`;
    }
  }

  if (query) {
    // When actively searching, force show the tree list with matches
    if (sessionPickerCalendarView) sessionPickerCalendarView.style.display = 'none';
    if (sessionPickerTreeView) sessionPickerTreeView.style.display = 'block';
    renderSessionTree(query);
  } else {
    // Render chosen mode
    if (sessionPickerViewMode === 'calendar') {
      if (sessionPickerCalendarView) sessionPickerCalendarView.style.display = 'flex';
      if (sessionPickerTreeView) sessionPickerTreeView.style.display = 'none';
      renderSessionCalendar();
    } else {
      if (sessionPickerCalendarView) sessionPickerCalendarView.style.display = 'none';
      if (sessionPickerTreeView) sessionPickerTreeView.style.display = 'block';
      renderSessionTree();
    }
  }
  positionSessionPickerMenu();
}

function positionSessionPickerMenu() {
  if (!sessionPicker?.classList.contains('is-open') || !sessionPickerMenu || !sessionPickerTrigger) return;
  const viewport = window.visualViewport;
  const margin = 12;
  const gap = 8;
  const left = (viewport?.offsetLeft || 0) + margin;
  const top = (viewport?.offsetTop || 0) + margin;
  const width = viewport?.width || document.documentElement.clientWidth;
  const height = viewport?.height || window.innerHeight;
  const right = left + width - margin * 2;
  const bottom = top + height - margin * 2;
  const anchor = sessionPickerTrigger.getBoundingClientRect();
  const origin = sessionPicker.getBoundingClientRect();
  const menuWidth = Math.min(430, Math.max(0, width - margin * 2));
  sessionPickerMenu.style.width = `${menuWidth}px`;
  sessionPickerMenu.style.left = `${Math.max(left, Math.min(anchor.left, right - menuWidth)) - origin.left}px`;
  const below = Math.max(0, bottom - anchor.bottom - gap);
  const above = Math.max(0, anchor.top - gap - top);
  const openAbove = below < Math.min(540, sessionPickerMenu.scrollHeight) && above > below;
  const maxHeight = Math.min(540, openAbove ? above : below);
  sessionPickerMenu.style.maxHeight = `${maxHeight}px`;
  const menuHeight = sessionPickerMenu.getBoundingClientRect().height;
  sessionPickerMenu.style.top = `${Math.max(top, Math.min(openAbove ? anchor.top - gap - menuHeight : anchor.bottom + gap, bottom - menuHeight)) - origin.top}px`;
}

function closeSessionPicker() {
  const restoreFocus = sessionPickerMenu?.contains(document.activeElement);
  sessionPicker?.classList.remove('is-open');
  sessionPickerTrigger?.setAttribute('aria-expanded', 'false');
  if (sessionCalTrancheDrawer) sessionCalTrancheDrawer.style.display = 'none';
  sessionCalGrid?.querySelectorAll('[aria-expanded]').forEach(cell => cell.setAttribute('aria-expanded', 'false'));
  if (restoreFocus) sessionPickerTrigger?.focus();
}

sessionPickerTrigger?.addEventListener('click', () => {
  const open = sessionPicker.classList.toggle('is-open');
  sessionPickerTrigger.setAttribute('aria-expanded', String(open));
  if (open) {
    syncSessionPickerToActive();
    renderSessionPicker(sessionPickerSearch ? sessionPickerSearch.value : '');
    sessionPickerSearch?.focus();
  } else {
    closeSessionPicker();
  }
});

sessionPickerSearch?.addEventListener('input', () => {
  renderSessionPicker(sessionPickerSearch.value);
});

sessionViewCalBtn?.addEventListener('click', (e) => {
  e.stopPropagation();
  switchSessionPickerView('calendar');
});

sessionViewTreeBtn?.addEventListener('click', (e) => {
  e.stopPropagation();
  switchSessionPickerView('tree');
});

sessionJumpActiveBtn?.addEventListener('click', (e) => {
  e.stopPropagation();
  syncSessionPickerToActive();
  if (sessionCalTrancheDrawer) sessionCalTrancheDrawer.style.display = 'none';
  renderSessionPicker('');
});

sessionCalPrevMonth?.addEventListener('click', (e) => {
  e.stopPropagation();
  sessionCalMonth--;
  if (sessionCalMonth < 0) {
    sessionCalMonth = 11;
    sessionCalYear--;
  }
  if (sessionCalTrancheDrawer) sessionCalTrancheDrawer.style.display = 'none';
  renderSessionCalendar();
});

sessionCalNextMonth?.addEventListener('click', (e) => {
  e.stopPropagation();
  sessionCalMonth++;
  if (sessionCalMonth > 11) {
    sessionCalMonth = 0;
    sessionCalYear++;
  }
  if (sessionCalTrancheDrawer) sessionCalTrancheDrawer.style.display = 'none';
  renderSessionCalendar();
});

document.addEventListener('click', e => {
  if (sessionPicker && !sessionPicker.contains(e.target)) closeSessionPicker();
});

sessionPicker?.addEventListener('keydown', e => {
  if (e.key === 'Escape' && sessionPicker.classList.contains('is-open')) {
    e.stopPropagation();
    closeSessionPicker();
    sessionPickerTrigger?.focus();
  }
});
window.addEventListener('resize', positionSessionPickerMenu);
document.addEventListener('scroll', e => {
  if (!sessionPickerMenu?.contains(e.target)) positionSessionPickerMenu();
}, true);
window.visualViewport?.addEventListener('resize', positionSessionPickerMenu);
window.visualViewport?.addEventListener('scroll', positionSessionPickerMenu);

// BBG Tab
const bbgTableBody = $('#bbgTableBody');
const saveBbgBtn = $('#saveBbgBtn');

// Summary Tab
const insightScoreContainer = $('#insightScoreContainer');
const insightHead           = $('#insightHead');
const insightBody           = $('#insightBody');
const insightSaveStatus     = $('#insightSaveStatus');
const btnSaveInsight        = $('#btnSaveInsight');
const insightRationaleInput = $('#insightRationaleInput');
const dailyScoringContainer = $('#dailyScoringContainer');
const dailyScoringTable     = $('#dailyScoringTable');
const dailyScoringHead      = $('#dailyScoringHead');
const dailyScoringBody      = $('#dailyScoringBody');
const perfSummaryTable      = $('#perfSummaryTable');
const perfHead              = $('#perfHead');
const perfBody              = $('#perfBody');
const matrixHead            = $('#matrixHead');
const matrixBody            = $('#matrixBody');
const monthlyScoringContainer = $('#monthlyScoringContainer');
const monthlyScoringTable     = $('#monthlyScoringTable');
const monthlyScoringHead      = $('#monthlyScoringHead');
const monthlyScoringBody      = $('#monthlyScoringBody');
const refreshSummaryBtn     = $('#refreshSummaryBtn');
const exportMonthlyExcelBtn = $('#exportMonthlyExcelBtn');
const isdaFilterGroup       = $('#isdaFilterGroup');
const countAll              = $('#countAll');
const countIsda             = $('#countIsda');
const countNonIsda          = $('#countNonIsda');
const summaryStatusText     = $('#summaryStatusText');
const rankingTag            = $('#rankingTag');

// ================================================================
// Initialization
// ================================================================
async function init() {

  // Sidebar navigation: collapse on desktop, use a temporary drawer on mobile.
  sidebarToggleBtn?.addEventListener('click', () => {
    const mobile = window.matchMedia('(max-width: 900px)').matches;
    if (mobile) {
      const open = !document.body.classList.contains('sidebar-mobile-open');
      setNavigationState(open, true);
    } else {
      const collapsed = document.body.classList.toggle('sidebar-collapsed');
      setNavigationState(!collapsed, false);
    }
  });
  mobileNavBtn?.addEventListener('click', () => {
    const open = !document.body.classList.contains('sidebar-mobile-open');
    setNavigationState(open, true);
  });
  sidebarScrim?.addEventListener('click', closeMobileNavigation);
  document.addEventListener('keydown', (event) => {
    if (!document.body.classList.contains('sidebar-mobile-open')) return;
    if (event.key === 'Escape') closeMobileNavigation();
    if (event.key === 'Tab') {
      const nodes = [...$('#appSidebar').querySelectorAll('button, a[href]')].filter(node => !node.disabled && node.getClientRects().length);
      const first = nodes[0], last = nodes[nodes.length - 1];
      if (event.shiftKey && document.activeElement === first) { event.preventDefault(); last?.focus(); }
      else if (!event.shiftKey && document.activeElement === last) { event.preventDefault(); first?.focus(); }
    }
  });
  window.matchMedia('(max-width: 900px)').addEventListener('change', closeMobileNavigation);

  // Paint the destination first; only the latest navigation may render data.
  let workspaceReady = false, navigationPaint = 0;
  function queueTabPaint(tab) {
    const ticket = ++navigationPaint;
    requestAnimationFrame(() => requestAnimationFrame(() => {
      if (ticket !== navigationPaint || !workspaceReady || state.sessionLoading || !tab?.classList.contains('active')) return;
      const targetId = tab.dataset.tab;
      if (targetId === 'summaryTab') {
        const summaryKey = `${state.session?.session_id || ''}|${window.RFQAnalysisScope?.revision() || 0}`;
        const summaryReady = state.summaryLoadedFor === summaryKey && state.lastSummaryData && $('#matrixBody')?.childElementCount;
        if (!summaryReady) loadSummaryMatrix();
      } else if (targetId === 'bbgTab') {
        const bbgKey = `${state.session?.session_id || ''}|${state.session?.structure_schema_version || ''}|${bbgTableVersion}`;
        if (bbgKey !== state.bbgPaintKey) renderBbgTable();
      } else if (targetId === 'analyticsTab') {
        renderAnalyticsDashboard();
      }
    }));
  }
  // 1. Setup Tab Navigation
  navTabs.forEach(tab => {
    tab.addEventListener('click', () => {
      if (tab.classList.contains('active')) {
        closeMobileNavigation();
        return;
      }
      navTabs.forEach(t => t.classList.remove('active'));
      navTabs.forEach(t => t.removeAttribute('aria-current'));
      tabPanes.forEach(p => p.classList.remove('active'));
      tab.classList.add('active');
      tab.setAttribute('aria-current', 'page');
      const targetId = tab.dataset.tab;
      $(`#${targetId}`)?.classList.add('active');
      const titles = {parserTab:'Counterparty quotes', bbgTab:'Bloomberg benchmark', summaryTab:'Live comparison', analyticsTab:'Executive analytics'};
      document.title = `${titles[targetId] || 'Workspace'} · RFQ Platform`;

      queueTabPaint(tab);

      // Sync URL tab state
      try {
        const url = new URL(window.location.href);
        const tabShort = targetId.replace('Tab', '');
        url.searchParams.set('tab', tabShort);
        if (tabShort !== 'analytics') {
          url.searchParams.delete('view');
          url.searchParams.delete('tenor');
          url.searchParams.delete('band');
          url.searchParams.delete('from');
          url.searchParams.delete('to');
          url.searchParams.delete('cps');
        }
        window.history.replaceState({ tab: tabShort }, '', url.pathname + url.search);
      } catch (e) {}
      closeMobileNavigation();
    });
  });

  // Setup Executive Analytics Controls
  const analyticsSwitcher = $('#analyticsStructureSwitcher');
  if (analyticsSwitcher) {
    analyticsSwitcher.addEventListener('click', (e) => {
      const btn = e.target.closest('.btn-structure');
      if (!btn || !btn.dataset.band) return;
      analyticsSwitcher.querySelectorAll('.btn-structure').forEach(b => b.classList.remove('active'));
      btn.classList.add('active');
      state.analyticsBand = btn.dataset.band;
      renderAnalyticsDashboard();
    });
  }

  const refreshAnalyticsBtn = $('#refreshAnalyticsBtn');
  if (refreshAnalyticsBtn) {
    refreshAnalyticsBtn.addEventListener('click', async () => {
      const origText = refreshAnalyticsBtn.innerHTML;
      refreshAnalyticsBtn.disabled = true;
      refreshAnalyticsBtn.innerHTML = '🔄 Refreshing...';
      try {
        await renderAnalyticsDashboard(true);
        showToast('Analytics refreshed', 'info');
      } finally {
        refreshAnalyticsBtn.disabled = false;
        refreshAnalyticsBtn.innerHTML = origText;
      }
    });
  }

  // 2. Setup Session Modal Triggers
  sessionConfigBtn.addEventListener('click', () => {
    closeMobileNavigation();
    state.isCreatingSession = false;
    openSessionModal();
  });
  closeSessionModal.addEventListener('click', closeSessionModalFn);
  sessionModal.addEventListener('click', (e) => {
    if (e.target === sessionModal) closeSessionModalFn();
  });
  document.addEventListener('keydown', (e) => {
    if (e.key !== 'Escape') return;
    if (sessionModal?.classList.contains('visible')) closeSessionModalFn();
    if ($('#sessionHistoryModal')?.classList.contains('visible')) closeSessionHistoryModalFn();
    if ($('#confirmModal')?.classList.contains('visible')) $('#confirmModalClose')?.click();
  });

  // 3. Tenor & Band Manager Listeners
  addTenorBtn?.addEventListener('click', handleAddTenor);
  newTenorInput?.addEventListener('keydown', (e) => {
    if (e.key === 'Enter') {
      e.preventDefault();
      handleAddTenor();
    }
  });

  addBandBtn?.addEventListener('click', handleAddBand);
  newBandInput?.addEventListener('keydown', (e) => {
    if (e.key === 'Enter') {
      e.preventDefault();
      handleAddBand();
    }
  });

  // Presets (Tenor & Band)
  const atmPresets = $('#atmTenorPresets');
  if (atmPresets) {
    const year = $('#atmPresetYear');
    year.value = Number(String(state.session.date || new Date().getFullYear()).slice(0, 4)) + 1;
    let group;
    ['Jan','Feb','Mar','Apr','May','Jun','Jul','Aug','Sep','Oct','Nov','Dec','Q1','Q2','Q3','Q4','1H','2H','Cal'].forEach(token => {
      if (token === 'Jan' || token === 'Q1') {
        group = document.createElement('div'); group.className = 'preset-group';
        const label = document.createElement('span'); label.className = 'preset-label';
        label.textContent = token === 'Jan' ? 'Months:' : 'Presets:';
        group.append(label); atmPresets.append(group);
      }
      const button = document.createElement('button');
      button.type = 'button'; button.className = 'btn-preset'; button.textContent = token;
      button.addEventListener('click', () => {
        try {
          const period = window.RFQTenorPresets.exactPeriod(token, year.value);
          const atmToken = token === '1H' ? 'H1' : token === '2H' ? 'H2' : token;
          newTenorInput.value = atmToken + period.label.slice(-2);
          handleAddTenor();
        } catch (error) { showToast(error.message, 'error'); }
      });
      group.append(button);
    });
  }
  $$('.btn-preset').forEach(btn => {
    btn.addEventListener('click', () => {
      if (btn.dataset.preset) applyTenorPreset(btn.dataset.preset);
      if (btn.dataset.bandPreset) applyBandPreset(btn.dataset.bandPreset);
    });
  });

  // Quick Band Selector Toggles (5 to 10)
  bandQuickSelector?.addEventListener('click', (e) => {
    const btn = e.target.closest('.band-toggle-btn');
    if (!btn || !btn.dataset.band) return;
    toggleBand(btn.dataset.band);
  });
  tenorBandPairSelector?.addEventListener('click', (e) => {
    const btn = e.target.closest('[data-pair-tenor][data-pair-band]');
    if (!btn) return;
    toggleTenorBandPair(btn.dataset.pairTenor, btn.dataset.pairBand);
  });

  sessionRfqT.addEventListener('blur', () => {
    normalizeTimestampInputs(sessionRfqT, sessionRfqTDate);
    if (flexComposerState.mode === 'flexible') scheduleFlexPreview();
  });
  sessionRfqTDate?.addEventListener('change', () => {
    if (flexComposerState.mode === 'flexible') scheduleFlexPreview();
  });

  saveSessionConfigBtn.addEventListener('click', handleSaveSessionConfig);
  resetSessionBtn.addEventListener('click', handleResetSession);
  deleteSessionBtn?.addEventListener('click', handleDeleteSession);

  // Flexible Multi-Structure Mode & Controls Listeners
  modeLegacyBtn?.addEventListener('click', () => setComposerMode('legacy'));
  modeFlexibleBtn?.addEventListener('click', () => setComposerMode('flexible'));
  $('#composerModeSelector')?.addEventListener('keydown', event => {
    if (!['ArrowLeft', 'ArrowRight', 'ArrowUp', 'ArrowDown', 'Home', 'End'].includes(event.key)) return;
    const enabled = [modeLegacyBtn, modeFlexibleBtn].filter(button => button && !button.disabled);
    const current = enabled.indexOf(event.target);
    if (current < 0) return;
    event.preventDefault();
    const direction = ['ArrowLeft', 'ArrowUp'].includes(event.key) ? -1 : 1;
    const next = event.key === 'Home' ? 0 : event.key === 'End' ? enabled.length - 1 : (current + direction + enabled.length) % enabled.length;
    enabled[next].click();
    enabled[next].focus();
  });
  addFlexStrikeBtn?.addEventListener('click', handleAddCustomFlexStrike);
  flexSelectAllBtn?.addEventListener('click', flexSelectAll);
  flexDeselectAllBtn?.addEventListener('click', flexDeselectAll);

  document.querySelectorAll('.flex-period-preset').forEach(btn => {
    btn.addEventListener('click', () => {
      const preset = btn.dataset.flexPreset;
      const rfqDate = sessionDate?.value || state.session?.date;
      try {
      if (preset === 'standard4') {
        ['Q1', '1H', '2H', 'Cal'].forEach(p => {
          addFlexPeriod(resolvePresetPeriod(p, rfqDate));
        });
      } else if (preset) {
        addFlexPeriod(resolvePresetPeriod(preset, rfqDate));
      }
      } catch (error) { showToast(error.message, 'warning'); }
    });
  });
  $('#addFlexMonthRange')?.addEventListener('click', handleAddFlexMonthRange);
  ['#flexRangeStart', '#flexRangeEnd'].forEach(selector => {
    $(selector)?.addEventListener('input', () => {
      $('#flexRangeError').hidden = true;
      $(selector).removeAttribute('aria-invalid');
    });
  });

  document.querySelectorAll('.flex-strike-preset').forEach(btn => {
    btn.addEventListener('click', () => {
      const buy = btn.dataset.buy;
      const sell = btn.dataset.sell;
      if (buy === 'all4') {
        [['72', '62'], ['72', '65'], ['79', '69'], ['87', '77']].forEach(([b, s]) => {
          addFlexStrikePair(b, s);
        });
      } else if (buy && sell) {
        addFlexStrikePair(buy, sell);
      }
    });
  });

  const updateWidthBadge = () => {
    if ($('#flexProduct')?.value === 'BRENT_APO_PUT') {
      if (flexWidthBadge) flexWidthBadge.textContent = 'Outright put · no spread width';
      return;
    }
    const buy = parseFloat(newFlexBuyStrike?.value);
    const sell = parseFloat(newFlexSellStrike?.value);
    if (!isNaN(buy) && !isNaN(sell)) {
      const w = buy - sell;
      if (w > 0) {
        if (flexWidthBadge) {
          flexWidthBadge.textContent = `Width: $${w.toFixed(2)}/bbl`;
          flexWidthBadge.className = 'flex-width-badge is-valid';
        }
      } else {
        if (flexWidthBadge) {
          flexWidthBadge.textContent = 'Bought must exceed sold';
          flexWidthBadge.className = 'flex-width-badge is-invalid';
        }
      }
    } else {
      if (flexWidthBadge) {
        flexWidthBadge.textContent = 'Width: —';
        flexWidthBadge.className = 'flex-width-badge';
      }
    }
  };
  newFlexBuyStrike?.addEventListener('input', updateWidthBadge);
  newFlexSellStrike?.addEventListener('input', updateWidthBadge);
  $('#flexProduct')?.addEventListener('change', () => {
    const outright = $('#flexProduct').value === 'BRENT_APO_PUT';
    if ($('#flexSellStrikeLabel')) $('#flexSellStrikeLabel').hidden = outright;
    if (newFlexSellStrike) newFlexSellStrike.disabled = outright;
    if (addFlexStrikeBtn) addFlexStrikeBtn.textContent = outright ? '+ Add Buy Put' : '+ Add Strike Pair';
    updateWidthBadge();
  });
  $('#flexSettlementBasis')?.addEventListener('change', () => {
    updateFlexSettlementHelp();
    scheduleFlexPreview();
  });

  flexChangeReason?.addEventListener('input', (e) => {
    flexComposerState.changeReason = e.target.value;
  });
  flexImpactConfirmed?.addEventListener('change', (e) => {
    flexComposerState.impactConfirmed = e.target.checked;
  });

  // Default RFQ.A to the current MYT date and time.
  if (rfqAInput) {
    setTimestampInputs(rfqAInput, rfqADateInput, new Date().toISOString());
    rfqAInput.dataset.userEdited = 'false';
    rfqAInput.addEventListener('input', () => {
      rfqAInput.dataset.userEdited = 'true';
    });
    rfqAInput.addEventListener('blur', () => {
      normalizeTimestampInputs(rfqAInput, rfqADateInput);
      rfqAInput.dataset.userEdited = 'true';
    });
  }
  rfqADateInput?.addEventListener('input', () => {
    rfqAInput.dataset.userEdited = 'true';
  });

  // 4. Parser Tab Listeners
  const checkReady = () => {
    parseBtn.disabled = Boolean(state.isViewer) || !(cpSelect.value && pasteArea.value.trim());
  };

  cpSelect.addEventListener('change', syncCpSelectState);
  const invalidateExactDraft = () => {
    if (state.session?.structure_schema_version !== 2) return;
    exactParseRequest++;
    RFQFlexibleQuotes.reset();
    state.currentParseResult = null;
    emptyState.style.display = 'flex';
  };
  cpSelect.addEventListener('change', invalidateExactDraft);
  pasteArea.addEventListener('input', invalidateExactDraft);
  rfqAInput.addEventListener('input', invalidateExactDraft);
  rfqADateInput?.addEventListener('input', invalidateExactDraft);

  updateRfqABadge?.addEventListener('click', () => {
    const cp = cpSelect.value;
    if (cp && rfqAInput) {
      handleUpdateCPTime(cp, timestampInputValue(rfqAInput, rfqADateInput));
    }
  });
  pasteArea.addEventListener('input', () => {
    checkReady();
    // Auto-detect timestamp from pasted chat and sync RFQ.A.
    if (rfqAInput) {
      const detected = extractTimestampFromText(pasteArea.value);
      if (detected) {
        if (rfqAInput.dataset.userEdited === 'true') rfqAInput.value = detected;
        else setArrivalInputs(detected);
      }
    }
  });

  parseBtn.addEventListener('click', handleParse);
  manualQuotesBtn?.addEventListener('click', () => handleExactParse(true));
  clearBtn.addEventListener('click', handleClearParser);
  approveBtn.addEventListener('click', handleApprove);
  approvalAcknowledge?.addEventListener('change', updateApprovalGate);

  // 5. Master Excel Live Sync Trigger
  const masterSyncBadge = $('#masterSyncBadge');
  if (masterSyncBadge) {
    masterSyncBadge.addEventListener('click', handleSyncMasterExcel);
  }

  // 6. Theme Toggle (Day / Night Mode)
  initTheme();
  $('#themeToggleBtn')?.addEventListener('click', toggleTheme);

  // Keyboard shortcut: Ctrl+Enter to parse
  pasteArea.addEventListener('keydown', (e) => {
    if ((e.ctrlKey || e.metaKey) && e.key === 'Enter') {
      e.preventDefault();
      if (!parseBtn.disabled) handleParse();
    }
  });

  // 5. BBG Tab Listeners
  saveBbgBtn?.addEventListener('click', handleSaveBbgBenchmarks);
  initLocalBloombergCapture();
  $('#applyBbgPreviewBtn')?.addEventListener('click', handleApplyBbgPreview);
  $('#dismissBbgPreviewBtn')?.addEventListener('click', () => { bbgPreview = null; renderBbgPreview(); });
  $('#discardBbgDraftBtn')?.addEventListener('click', () => {
    if (bbgSaveInFlight || localBbgStarting || localBbgPolling) return;
    bbgDraft = null;
    bbgPreview = null;
    bbgRequestSerial++;
    renderBbgTable();
    showToast('Restored the saved benchmark values.', 'info');
  });

  // 6. Summary Tab Listeners
  refreshSummaryBtn.addEventListener('click', () => {
    loadSummaryMatrix();
    const monthlyContainer = $('#monthlyCumulativeViewContainer');
    if (monthlyContainer && monthlyContainer.style.display !== 'none') {
      loadMonthlyCumulativeSummary();
    }
  });
  btnSaveInsight?.addEventListener('click', saveInsightScoresNow);
  exportMonthlyExcelBtn?.addEventListener('click', handleExportMasterExcel);
  initViewModeSwitcher();

  // Topbar Session Selector Listeners
  sessionSelect?.addEventListener('change', handleSwitchSession);
  btnNewSession?.addEventListener('click', handleNewSessionClick);
  $('#btnSessionHistory')?.addEventListener('click', handleOpenSessionHistory);
  $('#closeSessionHistoryModal')?.addEventListener('click', closeSessionHistoryModalFn);
  $('#sessionHistoryModal')?.addEventListener('click', (e) => {
    if (e.target === $('#sessionHistoryModal')) closeSessionHistoryModalFn();
  });
  $('#closeSnapshotInspectionBtn')?.addEventListener('click', () => {
    const sec = $('#snapshotInspectionSection');
    if (sec) sec.style.display = 'none';
  });

  // Filter pills
  isdaFilterGroup?.addEventListener('click', (e) => {
    const btn = e.target.closest('.pill-btn');
    if (!btn) return;
    isdaFilterGroup.querySelectorAll('.pill-btn').forEach(b => b.classList.remove('active'));
    btn.classList.add('active');
    state.currentFilter = btn.dataset.filter || 'all';
    if (state.lastSummaryData) {
      renderSummaryDashboard(state.lastSummaryData);
    }
  });

  // Unified CPs sorting toggle for Single Date View
  const allCpSortGroup = $('#allCpSortGroup');
  allCpSortGroup?.addEventListener('click', (e) => {
    const btn = e.target.closest('.pill-btn');
    if (!btn) return;
    state.allCpSortMode = btn.dataset.sort || 'overall';
    syncAllSortGroupButtons();
    if (state.lastSummaryData) renderSummaryDashboard(state.lastSummaryData);
    if (state.lastMonthlyData) renderMonthlyCumulativeDashboard(state.lastMonthlyData);
  });

  // Unified CPs sorting toggle for Cumulative View
  const monthlySortGroup = $('#monthlySortGroup');
  monthlySortGroup?.addEventListener('click', (e) => {
    const btn = e.target.closest('.pill-btn');
    if (!btn) return;
    state.allCpSortMode = btn.dataset.sort || 'overall';
    syncAllSortGroupButtons();
    if (state.lastMonthlyData) renderMonthlyCumulativeDashboard(state.lastMonthlyData);
    if (state.lastSummaryData) renderSummaryDashboard(state.lastSummaryData);
  });

  // Historical Matrix Dimension Switcher
  const matrixDimensionGroup = $('#matrixDimensionGroup');
  matrixDimensionGroup?.addEventListener('click', (e) => {
    const btn = e.target.closest('.pill-btn');
    if (!btn || !btn.dataset.dim) return;
    matrixDimensionGroup.querySelectorAll('.pill-btn').forEach(b => b.classList.remove('active'));
    btn.classList.add('active');
    state.cumulativeMatrixDimension = btn.dataset.dim;
    if (state.lastMonthlyData) {
      renderDimensionMatrixTable(state.lastMonthlyData);
    }
  });
  $('#matrixRowMode')?.addEventListener('change', (event) => {
    state.matrixRowMode = event.target.value === 'month' ? 'month' : 'date';
    if (state.lastMonthlyData) renderDimensionMatrixTable(state.lastMonthlyData);
  });

  // 7. Load Initial Session & CPs from Backend
  const initParams = new URLSearchParams(window.location.search);
  const tabNames = {parser: 'parserTab', bbg: 'bbgTab', summary: 'summaryTab', analytics: 'analyticsTab'};
  const initialTab = tabNames[(initParams.get('tab') || 'parser').toLowerCase().replace(/tab$/, '')] || 'parserTab';
  $(`.nav-tab[data-tab="${initialTab}"]`)?.click();
  await Promise.all([checkBackendVersion(), loadSupportedCPs(), loadSessionList()]);

  // URL Deep-Linking: Check if a specific RFQ session was requested via URL
  const reqSession = initParams.get('rfq') || initParams.get('session');
  if (reqSession && sessionSelect) {
    const hasOpt = Array.from(sessionSelect.options).some(o => o.value === reqSession);
    if (hasOpt) {
      sessionSelect.value = reqSession;
      window.RFQSessionDropdown?.updateButtonLabel?.(reqSession);
    }
  }

  await loadSessionData();

  workspaceReady = true;
  queueTabPaint($('.nav-tab.active'));

  // Handle browser Back / Forward (popstate)
  window.addEventListener('popstate', () => {
    const popParams = new URLSearchParams(window.location.search);
    const popTab = popParams.get('tab') || 'parser';
    const targetTabId = popTab.endsWith('Tab') ? popTab : `${popTab}Tab`;
    const tabBtn = $(`.nav-tab[data-tab="${targetTabId}"]`);
    if (tabBtn && !tabBtn.classList.contains('active')) {
      tabBtn.click();
    } else if (targetTabId === 'analyticsTab' && window.TreasuryDashboard) {
      window.TreasuryDashboard.render();
    }
  });
}

function showDeploymentWarning(message) {
  if (!deploymentWarning) return;
  deploymentWarning.textContent = message;
  deploymentWarning.hidden = false;
}

async function checkBackendVersion() {
  try {
    const res = await rfqFetch('/api/version', { cache: 'no-store' });
    if (!res.ok) {
      throw new Error(`version endpoint returned ${res.status}`);
    }
    const data = await res.json();
    applyRuntimeRole(data);
    const backendVersion = String(data.backend_version || 'unknown');
    if (backendVersion !== FRONTEND_VERSION) {
      console.warn(
        '[RFQ deployment] Frontend/backend version mismatch.',
        { frontendVersion: FRONTEND_VERSION, backendVersion }
      );
      if (deploymentWarning) deploymentWarning.title = `Frontend ${FRONTEND_VERSION}; backend ${backendVersion}`;
      showDeploymentWarning('Restart the RFQ app, then refresh this page.');
    }
  } catch (error) {
    console.warn('[RFQ deployment] Backend version check failed.', error);
    if (deploymentWarning) deploymentWarning.title = error.message;
    showDeploymentWarning('Cannot verify the RFQ server. Restart the app and refresh.');
  }
}

function applyRuntimeRole(versionData) {
  const roleBadge = $('#runtimeRoleBadge');
  const roleDot = $('#runtimeRoleDot');
  const roleText = $('#runtimeRoleText');
  if (!roleBadge || !versionData) return;

  const isViewer = versionData.runtime_role === 'viewer' || versionData.is_read_only;
  state.isViewer = Boolean(isViewer);
  state.departmentPreview = Boolean(versionData.features?.department_preview);
  if (state.departmentPreview) {
    // Department users fetch through the host's Bloomberg API; screen capture is host-only.
    window.RFQBloombergCapturePanel?.restrictToApi();
    if (!$('#departmentSignOut')) {
      const signOut = document.createElement('button');
      signOut.id = 'departmentSignOut';
      signOut.type = 'button';
      signOut.className = 'btn btn-secondary';
      signOut.textContent = 'Sign out';
      signOut.addEventListener('click', async () => {
        if (!await showConfirmDialog({title:'Sign out?', message:'Save any changes before signing out.', actionText:'Sign out', isDanger:false})) return;
        signOut.disabled = true;
        try {
          const response = await fetch('/department/logout', {method:'POST'});
          if (!response.ok) throw new Error('Sign out did not complete. Try again.');
          window.location.assign('/department/login');
        } catch (error) {
          showToast(error.message, 'error');
          signOut.disabled = false;
        }
      });
      roleBadge.after(signOut);
    }
    roleBadge.title = 'Department preview · separate workspace';
  }
  const manualImportEntry = $('#manualImportEntry');
  if (manualImportEntry) manualImportEntry.hidden = Boolean(isViewer);
  if (isViewer) {
    if (roleDot) roleDot.style.background = '#0093D0';
    if (roleText) roleText.textContent = state.departmentPreview ? `Viewer: ${versionData.operator_name}` : 'Viewer (Read-Only)';
    const writerName = versionData.writer_id || 'Another operator';
    roleBadge.title = state.departmentPreview ? 'Department preview · View-only access' : `Read-Only Viewer Mode. Active Operator is ${writerName}. Modifications are disabled.`;
    roleBadge.classList.add('status-badge--viewer');

    const btnNew = $('#btnNewSession');
    if (btnNew) {
      btnNew.disabled = true;
      btnNew.title = 'New RFQ creation is disabled in Read-Only Viewer Mode.';
    }
    const parse = $('#parseBtn');
    if (parse) {
      parse.disabled = true;
      parse.title = 'Quote parsing is disabled in Read-Only Viewer Mode.';
    }
    const clear = $('#clearBtn');
    if (clear) {
      clear.disabled = true;
      clear.title = 'Quote clearing is disabled in Read-Only Viewer Mode.';
    }
    const approve = $('#approveBtn');
    if (approve) {
      approve.disabled = true;
      approve.title = 'Approval is disabled in Read-Only Viewer Mode.';
    }
    const saveCfg = $('#saveSessionConfigBtn');
    if (saveCfg) {
      saveCfg.disabled = true;
      saveCfg.title = 'Configuration saving is disabled in Read-Only Viewer Mode.';
    }
    const delSess = $('#deleteSessionBtn');
    if (delSess) {
      delSess.disabled = true;
      delSess.title = 'Session deletion is disabled in Read-Only Viewer Mode.';
    }
    const rstSess = $('#resetSessionBtn');
    if (rstSess) {
      rstSess.disabled = true;
      rstSess.title = 'Session resetting is disabled in Read-Only Viewer Mode.';
    }
  } else {
    if (roleDot) roleDot.style.background = '#00A29C';
    const writerName = versionData.operator_name || 'Account unavailable — restart server';
    if (roleText) roleText.textContent = `Operator: ${writerName}`;
    roleBadge.title = state.departmentPreview ? 'Department preview · Operator access' : `Operator Mode (Full Write Access). Publishing snapshots to OneDrive.`;
    roleBadge.classList.remove('status-badge--viewer');
  }
}

function syncCpSelectState() {
  document.querySelectorAll('#historyList .history-item').forEach(row => {
    const selected = row.dataset.cp === cpSelect?.value;
    row.classList.toggle('is-selected', selected);
    row.querySelector('.history-item__open')?.setAttribute('aria-pressed', String(selected));
  });
  if (manualQuotesBtn) {
    const flexible = state.session?.structure_schema_version === 2;
    manualQuotesBtn.hidden = !flexible;
    manualQuotesBtn.disabled = Boolean(state.isViewer) || !cpSelect?.value;
  }
  if (typeof parseBtn !== 'undefined' && parseBtn) {
    parseBtn.disabled = Boolean(state.isViewer) || !(cpSelect?.value && pasteArea?.value.trim());
  }
  const cp = cpSelect?.value;
  const approvedItem = cp && state.approvedCPs ? (state.approvedCPs[cp.toUpperCase()] || state.approvedCPs[cp]) : null;
  const isAdded = Boolean(approvedItem);
  if (cpSelect) {
    cpSelect.classList.toggle('is-added', isAdded);
  }

  const updateRfqABadge = $('#updateRfqABadge');
  if (cp && approvedItem) {
    if (rfqAInput && (approvedItem.rfq_a || approvedItem.first_quoted_at)) {
      setArrivalInputs(approvedItem.rfq_a || approvedItem.first_quoted_at, approvedItem);
    }
    if (updateRfqABadge) {
      updateRfqABadge.style.display = state.session?.structure_schema_version === 2 ? 'none' : 'inline';
    }
  } else {
    if (updateRfqABadge) {
      updateRfqABadge.style.display = 'none';
    }
  }
}

function updateCpSelectOptions() {
  if (!cpSelect) return;
  const currentVal = cpSelect.value;
  const snapshot = state.session?.counterparty_snapshot;
  const approvedMap = state.approvedCPs || {};

  // Build the counterparty list: prefer session counterparty_snapshot, fallback to existing options
  let cpList = [];
  if (snapshot && typeof snapshot === 'object' && Object.keys(snapshot).length > 0) {
    cpList = Object.entries(snapshot).map(([code, profile]) => ({
      code,
      name: profile?.name || code
    }));
  } else {
    for (let i = 0; i < cpSelect.options.length; i++) {
      const opt = cpSelect.options[i];
      if (opt.value) {
        cpList.push({ code: opt.value, name: opt.value });
      }
    }
  }

  // Count added CPs
  let addedCount = 0;
  cpList.forEach(cp => {
    if (approvedMap[cp.code.toUpperCase()] || approvedMap[cp.code]) {
      addedCount++;
    }
  });

  const totalCount = cpList.length;
  const placeholderText = totalCount > 0
    ? `— Select Counterparty (${addedCount}/${totalCount} Added) —`
    : '— Select Counterparty —';

  cpSelect.replaceChildren(new Option(placeholderText, ''));

  cpList.forEach(cp => {
    const approvedItem = approvedMap[cp.code.toUpperCase()] || approvedMap[cp.code];
    const isAdded = Boolean(approvedItem);
    const hasCustomName = cp.name && cp.name !== cp.code;

    let text = '';
    if (isAdded) {
      const quotes = approvedItem.quotes;
      const qCount = Array.isArray(quotes) ? quotes.length : (approvedItem.quote_count || 0);
      const qText = qCount > 0 ? `${qCount} quotes` : 'Added';
      text = `✓ ${cp.code} (${qText})${hasCustomName ? ` — ${cp.name}` : ''}`;
    } else {
      text = hasCustomName ? `${cp.code} — ${cp.name}` : cp.code;
    }

    const opt = new Option(text, cp.code);
    if (isAdded) {
      opt.className = 'cp-option--added';
      opt.style.color = '#10b981';
      opt.style.fontWeight = '600';
    }
    cpSelect.add(opt);
  });

  cpSelect.value = currentVal;
  syncCpSelectState();
}

function setActiveSession(session, source) {
  state.bbgPaintKey = '';
  state.lastSummaryData = null;
  state.summaryLoadedFor = '';
  window.TreasuryDashboard?.invalidate();
  invalidateCumulativeReport();
  const sessionChanged = state.session?.session_id && state.session.session_id !== session?.session_id;
  if (session && !session.display_sequence && typeof sessionPickerData !== 'undefined' && Array.isArray(sessionPickerData)) {
    const matched = sessionPickerData.find(s => s && s.session_id === session.session_id);
    if (matched && matched.display_sequence) {
      session.display_sequence = matched.display_sequence;
    }
  }
  state.session = session;
  if (session?.counterparty_snapshot) {
    updateCpSelectOptions();
    const count = Object.keys(session.counterparty_snapshot).length;
    document.getElementById('cpPanelLabel').textContent = `Counterparty (${count} CPs)`;
    document.getElementById('cpPanelCount').textContent = count;
  }
  if (sessionChanged) {
    const monthPicker = $('#monthlyMonthPicker');
    if (monthPicker && /^\d{4}-\d{2}-\d{2}$/.test(session?.date || '')) {
      monthPicker.value = session.date.slice(0, 7);
    }
    const asOf = $('#cumulativeAsOf');
    if (asOf) asOf.value = defaultCumulativeDate();
    resetCumulativeSelection();
    restoreCumulativeControls();
    handleClearParser();
    state.insightRatings = {};
    state.insightDirtyCPs.clear();
    state.analyticsData = null;
    state.lastSummaryData = null;
    state.summaryLoadedFor = '';
    state.bbgPaintKey = '';
    if (insightRationaleInput) insightRationaleInput.value = '';
    if (typeof RFQAnalytics !== 'undefined' && RFQAnalytics.destroyAllCharts) {
      RFQAnalytics.destroyAllCharts();
    }
    if (source !== 'initial session load' && $('#analyticsTab')?.classList.contains('active')) {
      renderAnalyticsDashboard(true);
    }
  }
  if (session?.structure_schema_version !== 2 && !Array.isArray(session?.tenor_band_pairs)) {
    console.warn(
      '[RFQ deployment] Session payload is missing tenor_band_pairs.',
      { source, session_id: session?.session_id || 'unknown', benchmark_count: Object.keys(session?.bbg_benchmarks || {}).length }
    );
  }
  updatePlanningModeUI();
  if (session?.structure_schema_version === 2 || session?.structures) {
    updateMasterSyncBadge({ status: 'not_enabled_for_exact_structures' });
  }
}

// ================================================================
// Multi-Day Session Management
// ================================================================
async function loadSessionList() {
  try {
    const res = await rfqFetch('/api/sessions');
    const data = await res.json();
    if (!res.ok || data.error || !Array.isArray(data.sessions)) {
      throw new Error(data.error || `Unable to load sessions (${res.status})`);
    }
    if (data.sessions && sessionSelect) {
      sessionSelect.innerHTML = '';
      const displaySessions = window.RFQSessionDropdown.withDisplaySequences(data.sessions);

      // Group sessions by Month (e.g. "August 2026")
      const monthGroups = {};
      displaySessions.forEach(s => {
        let monthLabel = 'Other RFQ Dates';
        if (s.date && s.date.length >= 7) {
          try {
            const parts = s.date.split('-');
            if (parts.length >= 2) {
              const dt = new Date(parseInt(parts[0]), parseInt(parts[1]) - 1, parts[2] ? parseInt(parts[2]) : 1);
              monthLabel = dt.toLocaleDateString('en-US', { month: 'long', year: 'numeric' });
            }
          } catch (e) {
            monthLabel = s.date.slice(0, 7);
          }
        }
        if (!monthGroups[monthLabel]) monthGroups[monthLabel] = [];
        monthGroups[monthLabel].push(s);
      });

      for (const [monthLabel, sessions] of Object.entries(monthGroups)) {
        const groupEl = document.createElement('optgroup');
        groupEl.label = `📅 ${monthLabel}`;
        sessions.forEach(s => {
          const opt = document.createElement('option');
          opt.value = s.session_id;
          const badge = s.approved_count > 0 ? ` (${s.approved_count} CPs)` : ' (Empty)';
          opt.textContent = `${rfqDropdownLabel(s)}${badge}`;
          if (s.session_id === data.active_session_id) {
            opt.selected = true;
          }
          groupEl.appendChild(opt);
        });
        sessionSelect.appendChild(groupEl);
      }
      sessionPickerData = displaySessions;
      syncSessionPickerToActive();
      renderSessionPicker();
    }
  } catch (err) {
    console.error('Failed to load session list:', err);
    showToast('Failed to load session list: ' + (err.message || err), 'error');
  }
}

async function handleSwitchSession() {
  const sessionId = sessionSelect.value;
  if (!sessionId) return;
  state.sessionLoading = true;
  invalidateCumulativeReport();
  showToast(`Loading RFQ ${RFQDates.sessionId(sessionId)}...`, 'info');
  try {
    const res = await rfqFetch('/api/sessions/load', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ session_id: sessionId })
    });
    const data = await res.json();
    if (data.error) {
      showToast(data.error, 'error');
      return;
    }
    if (data.session) {
      setActiveSession(data.session, 'session switch');
      const activeMonth = (state.session.date || '').slice(0, 7);
      const monthPicker = $('#monthlyMonthPicker');
      if (monthPicker && activeMonth) monthPicker.value = activeMonth;
      state.cumulativeSelectionKey = '';
      state.monthlySelectedSessionIds = new Set();
      restoreCumulativeControls();
      updateSessionPill();
      renderTenorTags();
      renderBbgTable();
      syncSessionPickerToActive();
      renderSessionPicker();
    }
    state.approvedCPs = {};
    if (data.approved_cps) {
      data.approved_cps.forEach(cp => {
        state.approvedCPs[cp.cp_name.toUpperCase()] = cp;
      });
    }
    renderApprovedSidebar();
    showToast(`Switched to ${rfqDateLabel(data.session)} (${data.approved_count} CPs approved)`, 'success');
    if ($('#summaryTab')?.classList.contains('active')) {
      loadSummaryMatrix();
    }
  } catch (err) {
    showToast('Failed to switch RFQ date: ' + err.message, 'error');
  } finally {
    state.sessionLoading = false;
    syncMasterExcelExport();
  }
}

async function handleNewSessionClick() {
  state.isCreatingSession = true;
  openSessionModal();
  setTimestampInputs(rfqAInput, rfqADateInput, new Date().toISOString());
  showToast('Configure the RFQ and save.', 'info');
}

// ================================================================
// Load CPs & Session
// ================================================================
async function loadSupportedCPs() {
  try {
    const res = await rfqFetch('/api/supported-cps');
    const data = await res.json();
    if (data.cps && Array.isArray(data.cps)) {
      if (!state.session?.counterparty_snapshot) {
        state.session = state.session || {};
        state.session.counterparty_snapshot = {};
        for (const cp of data.cps) {
          state.session.counterparty_snapshot[cp] = { code: cp, name: cp };
        }
      }
      updateCpSelectOptions();
    }
  } catch (e) {
    showToast('Failed to load CPs from server', 'error');
  }
}

async function loadSessionData() {
  state.sessionLoading = true;
  invalidateCumulativeReport();
  updateMasterSyncBadge(null);
  state.analyticsData = null;
  try {
    const res = await rfqFetch('/api/session');
    const data = await res.json();
    if (!res.ok || data.error || !data.session || !Array.isArray(data.approved_cps)) {
      throw new Error(data.error || `Unable to load RFQ (${res.status})`);
    }
    if (data.session) {
      setActiveSession(data.session, 'initial session load');
      updateSessionPill();
      renderTenorTags();
      renderBbgTable();
    }
    if (data.approved_cps) {
      state.approvedCPs = {};
      data.approved_cps.forEach(cp => {
        state.approvedCPs[cp.cp_name.toUpperCase()] = cp;
      });
      renderApprovedSidebar();
    }
  } catch (e) {
    console.error('Failed to load session:', e);
    showToast('Failed to load RFQ: ' + (e.message || e), 'error');
  } finally {
    state.sessionLoading = false;
    syncMasterExcelExport();
  }
}

// ================================================================
// Flexible Multi-Structure RFQ Composer & Planning (Phase 2)
// ================================================================

const flexComposerState = {
  mode: 'legacy', // 'legacy' | 'flexible'
  periods: [], // array of DeliveryPeriod objects: { period_id, label, delivery_months, monthly_quantities_bbl }
  strikePairs: [], // array of { buy_put_strike, sell_put_strike }
  selectedKeys: new Set(), // Set of '{period_id}|{buy}|{sell}'
  preview: null,
  previewHash: '',
  changeReason: '',
  impactConfirmed: false,
};

function setComposerMode(mode) {
  flexComposerState.mode = mode;
  if (modeLegacyBtn) modeLegacyBtn.tabIndex = mode === 'legacy' ? 0 : -1;
  if (modeFlexibleBtn) modeFlexibleBtn.tabIndex = mode === 'flexible' ? 0 : -1;
  if (mode === 'flexible') {
    modeFlexibleBtn?.classList.add('is-active');
    modeFlexibleBtn?.setAttribute('aria-checked', 'true');
    modeLegacyBtn?.classList.remove('is-active');
    modeLegacyBtn?.setAttribute('aria-checked', 'false');
    if (legacyComposerSection) legacyComposerSection.style.display = 'none';
    if (flexibleComposerSection) flexibleComposerSection.style.display = 'flex';

    if (flexComposerState.periods.length === 0) {
      initDefaultFlexibleStructures();
    } else {
      renderFlexibleComposer();
      scheduleFlexPreview();
    }
  } else {
    modeLegacyBtn?.classList.add('is-active');
    modeLegacyBtn?.setAttribute('aria-checked', 'true');
    modeFlexibleBtn?.classList.remove('is-active');
    modeFlexibleBtn?.setAttribute('aria-checked', 'false');
    if (legacyComposerSection) legacyComposerSection.style.display = 'flex';
    if (flexibleComposerSection) flexibleComposerSection.style.display = 'none';
    updateSessionStructureCalculation();
  }
}

function initDefaultFlexibleStructures() {
  if ($('#flexSettlementBasis')) $('#flexSettlementBasis').value = '';
  const rfqDate = sessionDate?.value || state.session?.date || new Date().toISOString().slice(0, 10);
  $('#flexPresetYear').value = String(Number(rfqDate.slice(0, 4)) + 1);
  const q1 = resolvePresetPeriod('Q1', rfqDate);
  const h1 = resolvePresetPeriod('1H', rfqDate);
  const h2 = resolvePresetPeriod('2H', rfqDate);
  const cal = resolvePresetPeriod('Cal', rfqDate);
  initFlexMonthRange(q1.delivery_months);

  flexComposerState.periods = [q1, h1, h2, cal];
  flexComposerState.strikePairs = [
    { buy_put_strike: '72', sell_put_strike: '62' },
    { buy_put_strike: '72', sell_put_strike: '65' },
    { buy_put_strike: '79', sell_put_strike: '69' },
    { buy_put_strike: '87', sell_put_strike: '77' },
  ];
  flexComposerState.selectedKeys = new Set();
  flexComposerState.periods.forEach(p => {
    flexComposerState.strikePairs.forEach(pair => {
      flexComposerState.selectedKeys.add(`${p.period_id}|${pair.buy_put_strike}|${pair.sell_put_strike}`);
    });
  });

  renderFlexibleComposer();
  scheduleFlexPreview();
}

function loadExistingFlexibleStructures() {
  const periods = state.session?.delivery_periods || [];
  const requested = state.session?.requested_structures || [];
  if ($('#flexSettlementBasis')) {
    $('#flexSettlementBasis').value = requested.length && requested.every(s => s.quote_basis === 'MONTHLY_STRIP' && s.settlement_convention === 'INDEPENDENT_MONTHLY') ? 'monthly_strip'
      : requested.length && requested.every(s => s.quote_basis === 'WHOLE_PERIOD_APO' && s.settlement_convention === 'SINGLE_PERIOD') ? 'whole_period' : '';
  }
  $('#flexPresetYear').value = periods[0]?.delivery_months?.[0]?.slice(0, 4) || '';
  initFlexMonthRange(periods[0]?.delivery_months || []);
  const sizes = periods.flatMap(p => p.monthly_quantities_bbl || []);
  const uniform = periods.every(p => p.monthly_quantities_bbl?.length === p.delivery_months.length)
    && sizes.length && sizes.every(q => Number(q) === Number(sizes[0]));
  const existingQty = uniform ? sizes[0] : '';
  if ($('#flexDefaultQty')) $('#flexDefaultQty').value = existingQty;

  flexComposerState.periods = JSON.parse(JSON.stringify(periods));
  const pairMap = new Map();
  requested.forEach(s => {
    const key = `${s.buy_put_strike}|${s.sell_put_strike}`;
    if (!pairMap.has(key)) {
      pairMap.set(key, { buy_put_strike: s.buy_put_strike, sell_put_strike: s.sell_put_strike, product: s.product });
    }
  });
  flexComposerState.strikePairs = Array.from(pairMap.values());
  flexComposerState.selectedKeys = new Set(
    requested.map(s => `${s.period_id}|${s.buy_put_strike}|${s.sell_put_strike}`)
  );
  flexComposerState.changeReason = '';
  flexComposerState.impactConfirmed = false;
  if (flexChangeReason) flexChangeReason.value = '';
  if (flexImpactConfirmed) flexImpactConfirmed.checked = false;

  renderFlexibleComposer();
  scheduleFlexPreview();
}

function optionalMonthlyQuantities(months, input) {
  const value = String(input ?? '').trim();
  if (!value) return null;
  if (!/^(?:\d+(?:\.\d*)?|\.\d+)$/.test(value) || !Number.isFinite(Number(value)) || Number(value) <= 0) {
    const error = new Error('Enter a positive monthly quantity or leave it blank.');
    error.inputId = 'flexDefaultQty';
    throw error;
  }
  return months.map(() => value);
}

function resolvePresetPeriod(preset, rfqDate) {
  const expanded = RFQTenorPresets.exactPeriod(preset, $('#flexPresetYear')?.value);
  return buildFlexiblePeriod(expanded);
}

function buildFlexiblePeriod(expanded) {
  const label = expanded.label;
  const months = expanded.delivery_months;
  const quantities = optionalMonthlyQuantities(months, $('#flexDefaultQty')?.value);

  const pid = `p_${label.toLowerCase().replace(/[^a-z0-9_]/g, '_')}`;
  return {
    period_id: pid,
    label,
    delivery_months: months,
    monthly_quantities_bbl: quantities,
  };
}

function initFlexMonthRange(months) {
  if ($('#flexRangeStart')) $('#flexRangeStart').value = months[0] || '';
  if ($('#flexRangeEnd')) $('#flexRangeEnd').value = months[1] || months[0] || '';
  if ($('#flexRangeError')) $('#flexRangeError').hidden = true;
  ['#flexRangeStart', '#flexRangeEnd'].forEach(selector => $(selector)?.removeAttribute('aria-invalid'));
}

function handleAddFlexMonthRange() {
  const start = $('#flexRangeStart'), end = $('#flexRangeEnd'), errorBox = $('#flexRangeError');
  errorBox.hidden = true;
  start.removeAttribute('aria-invalid'); end.removeAttribute('aria-invalid');
  try {
    addFlexPeriod(buildFlexiblePeriod(RFQTenorPresets.monthRange(start.value, end.value)));
  } catch (error) {
    errorBox.textContent = error.message;
    errorBox.hidden = false;
    const input = error.inputId ? document.getElementById(error.inputId) : !start.value ? start : end;
    input?.setAttribute('aria-invalid', 'true');
    input?.focus();
  }
}

function addFlexPeriod(period) {
  const existing = flexComposerState.periods.find(p => p.period_id === period.period_id ||
    p.delivery_months.join(',') === period.delivery_months.join(','));
  if (existing) {
    showToast(`${existing.label} is already included.`, 'info');
    return;
  }
  flexComposerState.periods.push(period);
  flexComposerState.strikePairs.forEach(pair => {
    flexComposerState.selectedKeys.add(`${period.period_id}|${pair.buy_put_strike}|${pair.sell_put_strike}`);
  });
  renderFlexibleComposer();
  scheduleFlexPreview();
}

function removeFlexPeriod(periodId) {
  if (flexComposerState.periods.length <= 1) {
    showToast('RFQ must have at least one delivery period', 'warning');
    return;
  }
  flexComposerState.periods = flexComposerState.periods.filter(p => p.period_id !== periodId);
  for (const k of Array.from(flexComposerState.selectedKeys)) {
    if (k.startsWith(`${periodId}|`)) flexComposerState.selectedKeys.delete(k);
  }
  renderFlexibleComposer();
  scheduleFlexPreview();
}

function addFlexStrikePair(buy, sell, product = 'BRENT_APO_PUT_SPREAD') {
  const outright = product === 'BRENT_APO_PUT';
  const buyNum = parseFloat(buy);
  const sellNum = parseFloat(sell);
  if (isNaN(buyNum) || buyNum <= 0 || (!outright && (isNaN(sellNum) || sellNum <= 0))) {
    showToast('Strikes must be positive numbers', 'error');
    return;
  }
  if (!outright && buyNum <= sellNum) {
    showToast('Bought put strike must exceed sold put strike', 'error');
    return;
  }
  const buyStr = String(buy).trim().replace(/^0+(\d)/, '$1');
  const sellStr = outright ? null : String(sell).trim().replace(/^0+(\d)/, '$1');

  if (flexComposerState.strikePairs.some(p => p.buy_put_strike === buyStr && p.sell_put_strike === sellStr)) {
    showToast(`${outright ? buyStr + ' Put' : 'Strike pair ' + buyStr + '/' + sellStr} already exists`, 'warning');
    return;
  }

  flexComposerState.strikePairs.push({ buy_put_strike: buyStr, sell_put_strike: sellStr, product });
  flexComposerState.periods.forEach(p => {
    flexComposerState.selectedKeys.add(`${p.period_id}|${buyStr}|${sellStr}`);
  });
  renderFlexibleComposer();
  scheduleFlexPreview();
}

function removeFlexStrikePair(buy, sell) {
  if (flexComposerState.strikePairs.length <= 1) {
    showToast('RFQ must have at least one strike pair', 'warning');
    return;
  }
  flexComposerState.strikePairs = flexComposerState.strikePairs.filter(
    p => !(p.buy_put_strike === buy && p.sell_put_strike === sell)
  );
  for (const k of Array.from(flexComposerState.selectedKeys)) {
    if (k.endsWith(`|${buy}|${sell}`)) flexComposerState.selectedKeys.delete(k);
  }
  renderFlexibleComposer();
  scheduleFlexPreview();
}

function flexSelectAll() {
  flexComposerState.periods.forEach(p => {
    flexComposerState.strikePairs.forEach(pair => {
      flexComposerState.selectedKeys.add(`${p.period_id}|${pair.buy_put_strike}|${pair.sell_put_strike}`);
    });
  });
  renderFlexMatrix();
  scheduleFlexPreview();
}

function flexDeselectAll() {
  flexComposerState.selectedKeys.clear();
  renderFlexMatrix();
  scheduleFlexPreview();
}

function normalizeMonthTokens(rawInput, fallbackYear) {
  if (!rawInput) return [];
  const parts = rawInput.split(/[,;\s]+/).map(p => p.trim()).filter(Boolean);
  const monthMap = {
    jan: '01', january: '01',
    feb: '02', february: '02',
    mar: '03', march: '03',
    apr: '04', april: '04',
    may: '05',
    jun: '06', june: '06',
    jul: '07', july: '07',
    aug: '08', august: '08',
    sep: '09', sept: '09', september: '09',
    oct: '10', october: '10',
    nov: '11', november: '11',
    dec: '12', december: '12'
  };
  const yrFallback = String(fallbackYear || $('#flexPresetYear')?.value || state.session?.date?.slice(0, 4) || new Date().getFullYear());
  const normalized = [];

  for (const part of parts) {
    if (/^\d{4}-\d{2}$/.test(part)) {
      normalized.push(part);
      continue;
    }
    const textMatch = part.match(/^([a-z]{3,9})[-/\s]?(\d{2}|\d{4})$/i);
    if (textMatch) {
      const mStr = monthMap[textMatch[1].toLowerCase()];
      if (mStr) {
        let yr = textMatch[2];
        if (yr.length === 2) yr = `20${yr}`;
        normalized.push(`${yr}-${mStr}`);
        continue;
      }
    }
    const pureName = monthMap[part.toLowerCase()];
    if (pureName) {
      normalized.push(`${yrFallback}-${pureName}`);
      continue;
    }
    const slashMatch = part.match(/^(\d{1,2})[/-](\d{4})$/);
    if (slashMatch) {
      normalized.push(`${slashMatch[2]}-${String(slashMatch[1]).padStart(2, '0')}`);
      continue;
    }
    normalized.push(part);
  }

  // Deduplicate and strictly sort chronologically
  return Array.from(new Set(normalized)).sort();
}

function handleAddCustomFlexStrike() {
  const product = $('#flexProduct')?.value || 'BRENT_APO_PUT_SPREAD';
  const buy = (newFlexBuyStrike?.value || '').trim();
  const sell = (newFlexSellStrike?.value || '').trim();
  if (!buy || (!sell && product !== 'BRENT_APO_PUT')) {
    showToast(product === 'BRENT_APO_PUT' ? 'Enter the bought put strike' : 'Enter both bought and sold put strikes', 'warning');
    return;
  }
  addFlexStrikePair(buy, sell, product);
  if (newFlexBuyStrike) newFlexBuyStrike.value = '';
  if (newFlexSellStrike) newFlexSellStrike.value = '';
  if (flexWidthBadge) {
    flexWidthBadge.textContent = product === 'BRENT_APO_PUT' ? 'Outright put · no spread width' : 'Width: —';
    flexWidthBadge.className = 'flex-width-badge';
  }
}

function buildRequestedStructures() {
  const structures = [];
  let idx = 1;
  const periods = flexComposerState.periods || [];
  const pairs = flexComposerState.strikePairs || [];
  const selected = flexComposerState.selectedKeys;
  const settlement = $('#flexSettlementBasis')?.value;

  periods.forEach(p => {
    pairs.forEach(pair => {
      const buyStr = String(pair.buy_put_strike).trim();
      const sellStr = String(pair.sell_put_strike).trim();
      const key = `${p.period_id}|${buyStr}|${sellStr}`;
      if (selected.has(key)) {
        // Retain saved identities (and their basis/settlement terms) when the matrix changes.
        const existing = (state.isCreatingSession ? [] : state.session?.requested_structures || []).find(s =>
          s.period_id === p.period_id && String(s.buy_put_strike) === buyStr && String(s.sell_put_strike) === sellStr);
        const structId = existing?.structure_id || `s_${p.period_id}_${buyStr}_${sellStr}`;
        structures.push({
          ...existing,
          structure_id: structId,
          period_id: p.period_id,
          buy_put_strike: buyStr,
          sell_put_strike: pair.product === 'BRENT_APO_PUT' ? null : sellStr,
          product: pair.product || 'BRENT_APO_PUT_SPREAD',
          quote_unit: 'USD/bbl',
          strike_mode: 'EXPLICIT_STRIKES',
          ...(!existing && settlement === 'monthly_strip' ? {
            quote_basis: 'MONTHLY_STRIP', settlement_convention: 'INDEPENDENT_MONTHLY',
          } : !existing && settlement === 'whole_period' ? {
            quote_basis: 'WHOLE_PERIOD_APO', settlement_convention: 'SINGLE_PERIOD',
          } : {}),
        });
        idx++;
      }
    });
  });
  return structures;
}

let flexPreviewDebounceTimer = null;
function scheduleFlexPreview() {
  clearTimeout(flexPreviewDebounceTimer);
  flexPreviewDebounceTimer = setTimeout(triggerFlexPreview, 150);
}

async function triggerFlexPreview() {
  const structures = buildRequestedStructures();
  const periods = flexComposerState.periods || [];

  if (flexMatrixCountLabel) {
    const totalPossible = periods.length * (flexComposerState.strikePairs || []).length;
    flexMatrixCountLabel.textContent = `${structures.length} / ${totalPossible} structures`;
  }

  if (!periods.length || !structures.length) {
    if (flexImpactStatusBadge) {
      flexImpactStatusBadge.textContent = 'Incomplete';
      flexImpactStatusBadge.className = 'badge';
    }
    if (flexImpactSummary) flexImpactSummary.textContent = 'Add at least one delivery period and select at least one structure.';
    if (flexImpactAdded) flexImpactAdded.textContent = '+0 Added';
    if (flexImpactRemoved) flexImpactRemoved.textContent = '-0 Removed';
    if (flexImpactChanged) flexImpactChanged.textContent = '0 Changed';
    if (flexBlockedAlert) flexBlockedAlert.style.display = 'none';
    if (flexRevisionAuditBox) flexRevisionAuditBox.style.display = 'none';
    return;
  }

  const payload = {
    structure_schema_version: 2,
    date: sessionDate.value,
    commodity: sessionCommodity.value || 'Brent (CO1)',
    rfq_t: timestampInputValue(sessionRfqT, sessionRfqTDate),
    delivery_periods: periods,
    requested_structures: structures,
    creating: Boolean(state.isCreatingSession),
    session_id: state.session?.session_id,
  };

  try {
    const res = await rfqFetch('/api/rfq-structures/preview', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    });
    const data = await res.json();
    if (!res.ok || data.error) {
      throw new Error(data.error || 'Preview failed');
    }
    flexComposerState.preview = data;
    flexComposerState.previewHash = data.preview_hash;

    const impact = data.impact || {};
    if (flexImpactStatusBadge) {
      if (impact.can_save) {
        flexImpactStatusBadge.textContent = 'Preview Valid';
        flexImpactStatusBadge.className = 'badge badge--planning';
      } else {
        flexImpactStatusBadge.textContent = 'Blocked';
        flexImpactStatusBadge.className = 'badge badge--danger';
      }
    }
    if (flexImpactSummary) {
      flexImpactSummary.textContent = `${data.structure_count} structures configured across ${data.period_count} delivery periods.`;
    }
    if (flexImpactAdded) flexImpactAdded.textContent = `+${(impact.added || []).length} Added`;
    if (flexImpactRemoved) flexImpactRemoved.textContent = `-${(impact.removed || []).length} Removed`;
    if (flexImpactChanged) flexImpactChanged.textContent = `${(impact.changed || []).length} Changed`;

    if (impact.blocked_structure_ids && impact.blocked_structure_ids.length > 0) {
      if (flexBlockedAlert) {
        flexBlockedAlert.style.display = 'block';
        const structureMap = new Map((state.session?.requested_structures || []).map(s => [s.structure_id, s]));
        const periodMap = new Map((state.session?.delivery_periods || []).map(p => [p.period_id, p]));
        const blockedNames = impact.blocked_structure_ids.map(id => {
          const s = structureMap.get(id);
          if (s) {
            const p = periodMap.get(s.period_id);
            const pLabel = p ? p.label : s.period_id;
            return `<strong>${escHtml(pLabel)} · ${escHtml(RFQStructureSorting.strikeLabel(s))}</strong> (<code>${escHtml(id)}</code>)`;
          }
          return `<code>${escHtml(id)}</code>`;
        }).join(', ');

        flexBlockedAlert.innerHTML = `<strong>⚠️ Blocked Removal:</strong> The following structure(s) have recorded quotes/benchmarks and cannot be removed: ${blockedNames}.<br><span style="font-size:12px; margin-top:6px; display:inline-block; color:var(--text-secondary);">💡 If only Bloomberg benchmarks were saved for this structure, you can delete the benchmark in the <strong>Bloomberg Benchmark</strong> tab using the ✕ button to unblock its removal.</span>`;
      }
      if (saveSessionConfigBtn) saveSessionConfigBtn.disabled = true;
    } else {
      if (flexBlockedAlert) flexBlockedAlert.style.display = 'none';
      if (saveSessionConfigBtn) saveSessionConfigBtn.disabled = false;
    }

    if (impact.requires_confirmation) {
      if (flexRevisionAuditBox) flexRevisionAuditBox.style.display = 'block';
    } else {
      if (flexRevisionAuditBox) flexRevisionAuditBox.style.display = 'none';
    }
  } catch (err) {
    if (flexImpactStatusBadge) {
      flexImpactStatusBadge.textContent = 'Invalid';
      flexImpactStatusBadge.className = 'badge badge--danger';
    }
    if (flexImpactSummary) flexImpactSummary.textContent = err.message;
  }
}

function updateFlexSettlementHelp() {
  const hint = $('#flexSettlementHint');
  if (!hint) return;
  const summaries = {
    '': 'New structures have unconfirmed settlement terms.',
    monthly_strip: 'Each month settles separately. Q1 = 3 monthly settlements.',
    whole_period: 'One option settles over the entire period. Q1 = 1 settlement.',
  };
  hint.textContent = summaries[$('#flexSettlementBasis')?.value] || summaries[''];
}

function renderFlexibleComposer() {
  updateFlexSettlementHelp();
  renderFlexPeriodTags();
  renderFlexStrikeTags();
  renderFlexMatrix();
}

function renderFlexPeriodTags() {
  if (!flexPeriodTags) return;
  flexPeriodTags.innerHTML = '';
  if (flexPeriodCountLabel) {
    flexPeriodCountLabel.textContent = `${flexComposerState.periods.length} periods configured`;
  }
  RFQStructureSorting.sortPeriodsForDisplay(flexComposerState.periods).forEach(p => {
    const tag = document.createElement('span');
    tag.className = 'tenor-tag';
    tag.title = `${(p.delivery_months || []).join(', ')} · ${(p.monthly_quantities_bbl || []).join(', ')} bbl/month`;
    tag.innerHTML = `
      <span style="font-weight:500;">${escHtml(p.label)}</span>
      <label class="tenor-quantity">bbl/month <input class="input-field font-mono" type="text" inputmode="decimal" data-period-quantity aria-label="Monthly quantity for ${escHtml(p.label)} (optional)" value="${escHtml(new Set(p.monthly_quantities_bbl || []).size === 1 ? p.monthly_quantities_bbl[0] : '')}" placeholder="${p.monthly_quantities_bbl ? 'Varied' : 'Optional'}"></label>
      <button type="button" class="tenor-tag__remove" data-pid="${escHtml(p.period_id)}" aria-label="Remove ${escHtml(p.label)}">×</button>
    `;
    const quantityInput = tag.querySelector('[data-period-quantity]');
    quantityInput.addEventListener('change', () => {
      try {
        p.monthly_quantities_bbl = optionalMonthlyQuantities(p.delivery_months, quantityInput.value);
      } catch (error) {
        quantityInput.setAttribute('aria-invalid', 'true');
        showToast(error.message, 'warning');
        return;
      }
      quantityInput.removeAttribute('aria-invalid');
      scheduleFlexPreview();
    });
    tag.querySelector('.tenor-tag__remove').addEventListener('click', () => {
      removeFlexPeriod(p.period_id);
    });
    flexPeriodTags.appendChild(tag);
  });
}

function renderFlexStrikeTags() {
  if (!flexStrikeTags) return;
  flexStrikeTags.innerHTML = '';
  if (flexStrikeCountLabel) {
    flexStrikeCountLabel.textContent = `${flexComposerState.strikePairs.length} products / strikes configured`;
  }
  flexComposerState.strikePairs.forEach(pair => {
    const buy = parseFloat(pair.buy_put_strike);
    const sell = parseFloat(pair.sell_put_strike);
    const width = !isNaN(buy) && !isNaN(sell) ? (buy - sell).toFixed(2) : '—';
    const tag = document.createElement('span');
    tag.className = 'tenor-tag';
    tag.title = pair.product === 'BRENT_APO_PUT' ? 'Outright bought put · no sell leg' : `Spread width: ${width} USD/bbl`;
    tag.innerHTML = `
      <span class="font-mono" style="font-weight:500;">${escHtml(RFQStructureSorting.strikeLabel(pair))}</span>
      <button type="button" class="tenor-tag__remove" data-buy="${escHtml(pair.buy_put_strike)}" data-sell="${escHtml(pair.sell_put_strike)}" aria-label="Remove ${escHtml(RFQStructureSorting.strikeLabel(pair))}">×</button>
    `;
    tag.querySelector('.tenor-tag__remove').addEventListener('click', () => {
      removeFlexStrikePair(pair.buy_put_strike, pair.sell_put_strike);
    });
    flexStrikeTags.appendChild(tag);
  });
}

function renderFlexMatrix() {
  if (!flexMatrixContainer) return;
  const periods = RFQStructureSorting.sortPeriodsForDisplay(flexComposerState.periods);
  const pairs = flexComposerState.strikePairs || [];

  if (!periods.length || !pairs.length) {
    flexMatrixContainer.innerHTML = '<div style="padding:16px; text-align:center; color:var(--text-muted); font-size:12px;">Add at least one delivery period and one strike pair to view the structure matrix.</div>';
    if (flexMatrixCountLabel) flexMatrixCountLabel.textContent = '0 / 0 structures';
    return;
  }

  let tableHtml = `
    <table class="flex-matrix-table">
      <thead>
        <tr>
          <th>Delivery Period</th>
          ${pairs.map(pair => {
            const width = (parseFloat(pair.buy_put_strike) - parseFloat(pair.sell_put_strike)).toFixed(2);
            return `<th style="text-align:center;"><span class="font-mono">${escHtml(RFQStructureSorting.strikeLabel(pair))}</span><div style="font-size:10px; color:var(--text-muted);">${pair.product === 'BRENT_APO_PUT' ? 'Outright bought put' : '$' + width + 'w'}</div></th>`;
          }).join('')}
        </tr>
      </thead>
      <tbody>
  `;

  periods.forEach(p => {
    const mos = (p.delivery_months || []).join(', ');
    tableHtml += `
      <tr>
        <td>
          <div style="font-weight:500; color:var(--text-primary);">${escHtml(p.label)}</div>
          ${RFQStructureSorting.isStandardPeriod(p) ? '' : `<details class="composer-schedule"><summary>Custom schedule</summary><small>${escHtml(mos)}</small></details>`}
        </td>
    `;
    pairs.forEach(pair => {
      const key = `${p.period_id}|${pair.buy_put_strike}|${pair.sell_put_strike}`;
      const checked = flexComposerState.selectedKeys.has(key);
      tableHtml += `
        <td style="text-align:center;">
          <label class="flex-matrix-cell ${checked ? 'is-checked' : 'is-unchecked'}" style="justify-content:center;">
            <input type="checkbox" class="flex-matrix-cb" data-key="${escHtml(key)}" aria-label="Request ${escHtml(p.label)} ${escHtml(pair.buy_put_strike)}/${escHtml(pair.sell_put_strike)}" ${checked ? 'checked' : ''}>
          </label>
        </td>
      `;
    });
    tableHtml += '</tr>';
  });

  tableHtml += '</tbody></table>';
  flexMatrixContainer.innerHTML = tableHtml;

  flexMatrixContainer.querySelectorAll('.flex-matrix-cb').forEach(cb => {
    cb.addEventListener('change', (e) => {
      const k = e.target.dataset.key;
      if (e.target.checked) {
        flexComposerState.selectedKeys.add(k);
      } else {
        flexComposerState.selectedKeys.delete(k);
      }
      const parentLabel = e.target.closest('.flex-matrix-cell');
      if (parentLabel) {
        parentLabel.classList.toggle('is-checked', e.target.checked);
        parentLabel.classList.toggle('is-unchecked', !e.target.checked);
      }
      scheduleFlexPreview();
    });
  });

  const totalPossible = periods.length * pairs.length;
  const selectedCount = flexComposerState.selectedKeys.size;
  if (flexMatrixCountLabel) {
    flexMatrixCountLabel.textContent = `${selectedCount} / ${totalPossible} structures`;
  }
}

function updatePlanningModeUI() {
  const isV2 = state.session?.structure_schema_version === 2;
  const structures = state.session?.requested_structures || [];
  const periods = state.session?.delivery_periods || [];
  if (isV2 && bbgBadge) {
    const text = `${(state.session.benchmarks || []).length}/${structures.length}`;
    bbgBadge.textContent = text;
    bbgBadge.closest('.nav-tab')?.setAttribute('title', `Bloomberg Benchmark (${text})`);
  }
  if (isV2) $('#updateRfqABadge').style.display = 'none';

  if (planningParserBanner) {
    if (isV2) {
      planningParserBanner.style.display = 'none';
      planningParserBanner.innerHTML = `
        <div class="planning-mode-banner__icon">📋</div>
        <div class="planning-mode-banner__content">
          <div class="planning-mode-banner__title">Exact-strike quote review</div>
          <div class="planning-mode-banner__text">
            This session is configured with <strong>${structures.length} requested structures</strong> across ${periods.length} delivery periods.
            Paste a CP response to review net premiums and optional leg prices.
          </div>
        </div>
        <div class="planning-mode-banner__badge">Quote review</div>
      `;
    } else {
      planningParserBanner.style.display = 'none';
    }
  }

  if (planningBbgBanner) {
    if (isV2) {
      planningBbgBanner.style.display = 'none';
      planningBbgBanner.innerHTML = `
        <div class="planning-mode-banner__icon">🏛️</div>
        <div class="planning-mode-banner__content">
          <div class="planning-mode-banner__title">Exact-strike benchmark review</div>
          <div class="planning-mode-banner__text">
            Capture uses the requested strike pair and delivery months. Review values before saving.
          </div>
        </div>
        <div class="planning-mode-banner__badge">Benchmark review</div>
      `;
      if (planningBbgTableContainer) {
        planningBbgTableContainer.style.display = 'block';
      }
    } else {
      planningBbgBanner.style.display = 'none';
      if (planningBbgTableContainer) planningBbgTableContainer.style.display = 'none';
    }
  }

  if (planningSummaryBanner) {
    planningSummaryBanner.style.display = 'none';
    if (planningSummaryTableContainer) planningSummaryTableContainer.style.display = 'none';
  }

  if (planningAnalyticsBanner) {
    planningAnalyticsBanner.style.display = 'none';
  }
}

function renderPlanningStructuresCard(title, structures, periods) {
  const periodMap = new Map((periods || []).map(p => [p.period_id, p]));
  let rowsHtml = '';
  (structures || []).forEach((s, idx) => {
    const p = periodMap.get(s.period_id);
    const pLabel = p ? p.label : s.period_id;
    const mos = p ? (p.delivery_months || []).join(', ') : '—';
    const buy = parseFloat(s.buy_put_strike);
    const sell = parseFloat(s.sell_put_strike);
    const width = !isNaN(buy) && !isNaN(sell) ? (buy - sell).toFixed(2) : '—';

    rowsHtml += `
      <tr>
        <td style="color:var(--text-muted); font-size:11px;">#${idx + 1}</td>
        <td><code>${escHtml(s.structure_id)}</code></td>
        <td style="font-weight:500; color:var(--text-primary);">${escHtml(pLabel)}</td>
        <td style="font-size:11px; color:var(--text-muted); max-width:200px; white-space:nowrap; overflow:hidden; text-overflow:ellipsis;" title="${escHtml(mos)}">${escHtml(mos)}</td>
        <td class="font-mono" style="font-weight:500;">$${escHtml(s.buy_put_strike)}</td>
        <td class="font-mono" style="font-weight:500;">${s.product === 'BRENT_APO_PUT' ? 'N/A' : '$' + escHtml(s.sell_put_strike)}</td>
        <td class="font-mono" style="font-weight:500; color:var(--accent);">${s.product === 'BRENT_APO_PUT' ? 'Outright Buy Put' : '$' + width + '/bbl'}</td>
        <td><span class="badge badge--planning">Planning</span></td>
      </tr>
    `;
  });

  return `
    <div class="planning-structures-card">
      <div class="planning-structures-card__header">
        <div class="planning-structures-card__title">📐 ${escHtml(title)} (${(structures || []).length} Structures)</div>
        <span class="text-muted" style="font-size:11px;">Brent APO structures · USD/bbl</span>
      </div>
      <div style="overflow-x:auto;">
        <table class="planning-structures-table">
          <thead>
            <tr>
              <th>#</th>
              <th>Structure ID</th>
              <th>Period</th>
              <th>Delivery Schedule</th>
              <th>Bought Put Strike</th>
              <th>Sold Put Strike</th>
              <th>Spread Width</th>
              <th>Workflow Status</th>
            </tr>
          </thead>
          <tbody>
            ${rowsHtml || '<tr><td colspan="8" style="text-align:center; padding:16px; color:var(--text-muted);">No structures defined.</td></tr>'}
          </tbody>
        </table>
      </div>
    </div>
  `;
}

// Session Modal, Dynamic Tenor & Band Protection Manager
// ================================================================
function openSessionModal() {
  const creating = Boolean(state.isCreatingSession);
  if (resetSessionBtn) resetSessionBtn.style.display = creating ? 'none' : '';
  if (deleteSessionBtn) deleteSessionBtn.style.display = creating ? 'none' : '';
  const createdAt = creating ? new Date().toISOString() : null;
  sessionDate.value = creating ? RFQDates.isoDate(createdAt) : (state.session.date || RFQDates.isoDate(new Date().toISOString()));
  if ($('#atmPresetYear')) $('#atmPresetYear').value = Number(sessionDate.value.slice(0, 4)) + 1;
  sessionDate.disabled = !creating;
  sessionDate.title = creating ? '' : 'Session Date is immutable after creation; create a new RFQ for another shift.';
  sessionCommodity.value = state.session.commodity || 'Brent (CO1)';
  setTimestampInputs(sessionRfqT, sessionRfqTDate, creating ? createdAt : state.session.rfq_t, sessionDate.value);

  const isV2 = state.session?.structure_schema_version === 2;
  if (creating) {
    if (modeLegacyBtn) modeLegacyBtn.disabled = false;
    if (modeFlexibleBtn) modeFlexibleBtn.disabled = false;
    if (composerModeLockNotice) composerModeLockNotice.style.display = 'none';
    setComposerMode(flexComposerState.mode || 'legacy');
  } else {
    if (isV2) {
      if (modeLegacyBtn) {
        modeLegacyBtn.disabled = true;
        modeLegacyBtn.title = 'Existing multi-structure RFQ cannot be converted to legacy.';
      }
      if (modeFlexibleBtn) modeFlexibleBtn.disabled = false;
      if (composerModeLockNotice) {
        composerModeLockNotice.style.display = 'flex';
        composerModeLockNotice.textContent = 'RFQ type cannot be changed after creation.';
      }
      setComposerMode('flexible');
      loadExistingFlexibleStructures();
    } else {
      if (modeLegacyBtn) modeLegacyBtn.disabled = false;
      if (modeFlexibleBtn) {
        modeFlexibleBtn.disabled = true;
        modeFlexibleBtn.title = 'Legacy RFQs are immutable in structure format. Create a separate multi-structure RFQ.';
      }
      if (composerModeLockNotice) {
        composerModeLockNotice.style.display = 'flex';
        composerModeLockNotice.textContent = 'RFQ type cannot be changed after creation. Create a new RFQ to use exact strikes.';
      }
      setComposerMode('legacy');
    }
  }

  renderTenorTags();
  renderBandTags();
  sessionModal.classList.add('visible');
}

function closeSessionModalFn() {
  sessionModal.classList.remove('visible');
  state.isCreatingSession = false;
}

function closeSessionHistoryModalFn() {
  const modal = $('#sessionHistoryModal');
  if (modal) modal.classList.remove('visible');
  const sec = $('#snapshotInspectionSection');
  if (sec) sec.style.display = 'none';
}

async function handleOpenSessionHistory() {
  const sid = state.session?.session_id;
  if (!sid) {
    showToast('No active RFQ session selected', 'warning');
    return;
  }

  const modal = $('#sessionHistoryModal');
  const summaryEl = $('#sessionHistorySummary');
  const timelineEl = $('#sessionHistoryTimeline');
  const snapshotSec = $('#snapshotInspectionSection');

  if (!modal || !timelineEl) return;

  if (snapshotSec) snapshotSec.style.display = 'none';
  if (summaryEl) summaryEl.textContent = `Loading revision history for ${sid}…`;
  timelineEl.innerHTML = '<div style="padding: 20px; text-align: center; color: var(--text-muted);">Fetching revisions…</div>';
  modal.classList.add('visible');

  try {
    const res = await rfqFetch(`/api/sessions/${encodeURIComponent(sid)}/revisions`);
    if (!res.ok) {
      const err = await res.json().catch(() => ({}));
      throw new Error(err.error || `HTTP ${res.status}`);
    }
    const data = await res.json();
    if (summaryEl) {
      summaryEl.textContent = `Session: ${RFQDates.sessionId(data.session_id)} · Total Revisions: ${data.total_revisions} · Active: ${data.active_revision_id ? data.active_revision_id.slice(0, 8) + '…' : 'None'} (Row Version: ${data.row_version ?? 1})`;
    }

    timelineEl.innerHTML = '';
    if (!data.revisions || !data.revisions.length) {
      timelineEl.innerHTML = '<div style="padding: 16px; color: var(--text-muted);">No revisions recorded for this session.</div>';
      return;
    }

    data.revisions.forEach((rev, idx) => {
      const isActive = rev.revision_id === data.active_revision_id;
      const card = document.createElement('div');
      card.className = `rev-timeline-item ${isActive ? 'active' : ''}`;

      const originClass = `rev-origin-${rev.origin || 'baseline'}`;
      const createdStr = RFQDates.dateTime(rev.created_at, 'Unknown date');
      const shortId = rev.revision_id ? rev.revision_id.slice(0, 8) : 'unknown';

      card.innerHTML = `
        <div class="rev-timeline-header">
          <div class="rev-timeline-title">
            <span style="font-size:15px; font-weight:500;">Revision #${rev.revision_number || (idx + 1)}</span>
            <code style="font-size:12px; color:var(--text-muted); padding:2px 6px; background:rgba(255,255,255,0.05); border-radius:4px;" title="${rev.revision_id}">${shortId}…</code>
            <span class="rev-badge-origin ${originClass}">${rev.origin || 'baseline'}</span>
            ${isActive ? '<span class="rev-badge-active">Active Now</span>' : ''}
          </div>
          <div style="font-size:12px; color:var(--text-muted);">${createdStr}</div>
        </div>
        <div class="rev-timeline-meta">
          <strong>Reason:</strong> ${escHtml(rev.reason || 'No description recorded')}
          ${rev.batch_id ? `<br><strong>Import Batch:</strong> <code style="font-size:11px; color:#38bdf8;">${rev.batch_id}</code>` : ''}
          ${rev.candidate_id ? ` · <strong>Candidate:</strong> <code>${rev.candidate_id}</code>` : ''}
        </div>
        <div class="rev-timeline-actions">
          <button class="btn btn-xs btn-secondary btn-inspect-rev" data-sid="${escHtml(data.session_id)}" data-rid="${escHtml(rev.revision_id)}">
            🔍 Inspect Frozen Snapshot
          </button>
        </div>
      `;

      const inspectBtn = card.querySelector('.btn-inspect-rev');
      inspectBtn?.addEventListener('click', () => {
        inspectSessionSnapshot(data.session_id, rev.revision_id);
      });

      timelineEl.appendChild(card);
    });
  } catch (err) {
    if (summaryEl) summaryEl.textContent = globalThis.RFQUI?.errorMessage(err) || 'Could not load revision history. Try again.';
    timelineEl.innerHTML = `<div style="padding: 16px; color: var(--red);">Error: ${escHtml(globalThis.RFQUI?.errorMessage(err) || 'Could not load this information. Try again.')}</div>`;
  }
}

async function inspectSessionSnapshot(sessionId, revisionId) {
  const snapshotSec = $('#snapshotInspectionSection');
  const labelEl = $('#snapshotInspectionLabel');
  const detailsEl = $('#snapshotInspectionDetails');

  if (!snapshotSec || !detailsEl) return;

  snapshotSec.style.display = 'block';
  if (labelEl) labelEl.textContent = `Revision ${revisionId.slice(0, 8)}… Snapshot Details`;
  detailsEl.innerHTML = '<div style="padding: 12px; text-align: center; color: var(--text-muted);">Loading snapshot details…</div>';
  snapshotSec.scrollIntoView({ behavior: 'smooth', block: 'nearest' });

  try {
    const res = await rfqFetch(`/api/sessions/${encodeURIComponent(sessionId)}/revisions/${encodeURIComponent(revisionId)}`);
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    const data = await res.json();
    const payload = data.payload || {};

    const sentAt = payload.rfq_t || payload.sent_at?.value || 'N/A';
    const commodity = payload.commodity || 'Brent (CO1)';
    const tenors = Array.isArray(payload.tenors) ? payload.tenors.join(', ') : 'N/A';
    const bbgQuotes = payload.bbg_benchmarks || {};
    const bbgCount = Object.keys(bbgQuotes).length;
    const approvedCPs = payload.approved_cps || {};
    const cpCount = Object.keys(approvedCPs).length;
    const insights = Array.isArray(payload.insights) ? payload.insights : [];

    let bbgRowsHtml = '';
    Object.entries(bbgQuotes).forEach(([key, b]) => {
      bbgRowsHtml += `<tr>
        <td>${escHtml(b.tenor || key.split('|')[0])}</td>
        <td>${escHtml(b.band || key.split('|')[1] || '')}</td>
        <td>${b.premium != null ? Number(b.premium).toFixed(2) : '—'}</td>
        <td>${b.atm_strike != null ? Number(b.atm_strike).toFixed(2) : '—'}</td>
        <td>${b.lower_strike != null ? Number(b.lower_strike).toFixed(2) : '—'}</td>
        <td>${b.swap_ref != null ? Number(b.swap_ref).toFixed(2) : '—'}</td>
      </tr>`;
    });

    let cpRowsHtml = '';
    Object.entries(approvedCPs).forEach(([cpName, cp]) => {
      const qCount = Array.isArray(cp.quotes) ? cp.quotes.length : 0;
      cpRowsHtml += `<tr>
        <td><strong>${escHtml(cpName)}</strong></td>
        <td>${escHtml(cp.rfq_a || '—')}</td>
        <td>${qCount} quote(s)</td>
        <td>${cp.status || 'approved'}</td>
      </tr>`;
    });

    let insightsHtml = '';
    if (insights.length) {
      insightsHtml = `
        <h5 style="margin:12px 0 6px; font-size:13px; color:#e2e8f0;">Market Insight Scores (${insights.length})</h5>
        <div style="display:flex; flex-wrap:wrap; gap:8px;">
          ${insights.map(i => `<span style="padding:3px 8px; background:rgba(56,189,248,0.1); border:1px solid #38bdf8; border-radius:4px; font-size:12px;"><strong>${escHtml(i.cp)}:</strong> ${i.score} (${escHtml(RFQDates.sessionId(i.source_session_id, i.source_kind || 'session'))})</span>`).join('')}
        </div>
      `;
    }

    detailsEl.innerHTML = `
      <div style="display:grid; grid-template-columns:repeat(auto-fit, minmax(180px, 1fr)); gap:10px; margin-bottom:12px;">
        <div style="background:rgba(255,255,255,0.03); padding:8px 12px; border-radius:6px;">
          <div style="font-size:11px; color:var(--text-muted);">Commodity & Sent Time</div>
          <div style="font-weight:500;">${escHtml(commodity)} @ ${escHtml(sentAt)}</div>
        </div>
        <div style="background:rgba(255,255,255,0.03); padding:8px 12px; border-radius:6px;">
          <div style="font-size:11px; color:var(--text-muted);">Configured Tenors</div>
          <div style="font-weight:500;">${escHtml(tenors)}</div>
        </div>
        <div style="background:rgba(255,255,255,0.03); padding:8px 12px; border-radius:6px;">
          <div style="font-size:11px; color:var(--text-muted);">BBG Benchmarks</div>
          <div style="font-weight:500;">${bbgCount} benchmark quote(s)</div>
        </div>
        <div style="background:rgba(255,255,255,0.03); padding:8px 12px; border-radius:6px;">
          <div style="font-size:11px; color:var(--text-muted);">Responding CPs</div>
          <div style="font-weight:500;">${cpCount} approved CP(s)</div>
        </div>
      </div>

      ${bbgRowsHtml ? `
        <details style="margin:10px 0;">
          <summary style="cursor:pointer; font-weight:500; color:#38bdf8;">Bloomberg Benchmark Rates (${bbgCount})</summary>
          <div class="table-wrap" style="max-height:200px; overflow-y:auto; margin-top:6px;">
            <table class="table" style="font-size:12px;">
              <thead><tr><th>Tenor</th><th>Band</th><th>Premium</th><th>ATM Strike</th><th>Lower Strike</th><th>Swap Ref</th></tr></thead>
              <tbody>${bbgRowsHtml}</tbody>
            </table>
          </div>
        </details>
      ` : ''}

      ${cpRowsHtml ? `
        <details style="margin:10px 0;">
          <summary style="cursor:pointer; font-weight:500; color:#38bdf8;">Approved CP Responses (${cpCount})</summary>
          <div class="table-wrap" style="max-height:200px; overflow-y:auto; margin-top:6px;">
            <table class="table" style="font-size:12px;">
              <thead><tr><th>Counterparty</th><th>RFQ Arrival Time (RFQ.A)</th><th>Quotes</th><th>Status</th></tr></thead>
              <tbody>${cpRowsHtml}</tbody>
            </table>
          </div>
        </details>
      ` : ''}

      ${insightsHtml}

      <details style="margin-top:12px;">
        <summary style="cursor:pointer; font-size:12px; color:var(--text-muted);">View Raw Snapshot JSON</summary>
        <div class="snapshot-box">${escHtml(JSON.stringify(payload, null, 2))}</div>
      </details>
    `;
  } catch (err) {
    detailsEl.innerHTML = `<div style="padding:12px; color:var(--red);">Failed to load snapshot details: ${escHtml(globalThis.RFQUI?.errorMessage(err) || 'Could not load this information. Try again.')}</div>`;
  }
}

function updateSessionStructureCalculation() {
  const tCount = (state.session.tenors || []).length;
  const bCount = (state.session.bands || []).length;
  const total = getSessionPairs().length;

  if (tenorCountLabel) tenorCountLabel.textContent = `${tCount} tenors selected`;
  if (bandCountLabel) bandCountLabel.textContent = `${bCount} bands selected`;
  if (calcTenorCount) calcTenorCount.textContent = tCount;
  if (calcBandCount) calcBandCount.textContent = bCount;
  if (calcTotalExpected) calcTotalExpected.textContent = `${total} selected structures`;
}

function getSessionPairs() {
  const pairs = Array.isArray(state.session.tenor_band_pairs)
    ? state.session.tenor_band_pairs
    : [];
  const seen = new Set();
  const valid = pairs.filter(pair => {
    const tenor = String(pair?.tenor || '').trim();
    const band = String(pair?.band || '').trim();
    const key = `${tenor.toLowerCase()}|${band}`;
    if (!tenor || !band || seen.has(key)) return false;
    seen.add(key);
    return true;
  }).map(pair => ({ tenor: String(pair.tenor).trim(), band: String(pair.band).trim() }));
  return window.RFQStructureSorting
    ? window.RFQStructureSorting.sortStructuresForDisplay(valid)
    : valid;
}

function renderTenorBandPairs() {
  if (!tenorBandPairSelector) return;
  const selected = new Set(getSessionPairs().map(pair => `${pair.tenor}|${pair.band}`));
  tenorBandPairSelector.innerHTML = (state.session.tenors || []).map(tenor => `
    <div style="display:flex; align-items:center; gap:8px; flex-wrap:wrap;">
      <strong style="min-width:64px;">${escHtml(tenor)}</strong>
      ${(state.session.bands || []).map(band => {
    const active = selected.has(`${tenor}|${band}`);
    return `<button type="button" class="pill-btn${active ? ' active' : ''}"
          data-pair-tenor="${escHtml(tenor)}" data-pair-band="${escHtml(band)}"
          aria-pressed="${active}">${escHtml(band)}</button>`;
  }).join('')}
    </div>
  `).join('');
  updateSessionStructureCalculation();
}

function toggleTenorBandPair(tenor, band) {
  const pairs = getSessionPairs();
  const index = pairs.findIndex(pair => pair.tenor === tenor && pair.band === band);
  if (index >= 0) pairs.splice(index, 1);
  else pairs.push({ tenor, band });
  const sorted = window.RFQStructureSorting
    ? window.RFQStructureSorting.sortStructuresForDisplay(pairs)
    : pairs;
  state.session.tenor_band_pairs = sorted;
  renderTenorBandPairs();
}

function renderTenorTags() {
  if (!tenorTagsContainer) return;
  tenorTagsContainer.innerHTML = '';
  state.session.tenors.forEach(t => {
    const tag = document.createElement('span');
    tag.className = 'tenor-tag';
    tag.innerHTML = `
      <span>${escHtml(t)}</span>
      <span class="tenor-tag__remove" data-tenor="${escHtml(t)}" title="Remove tenor">✕</span>
    `;
    tag.querySelector('.tenor-tag__remove').addEventListener('click', () => {
      removeTenor(t);
    });
    tenorTagsContainer.appendChild(tag);
  });

  updateSessionStructureCalculation();
  renderTenorBandPairs();
}

function handleAddTenor() {
  const raw = newTenorInput.value.trim();
  if (!raw) return;

  const formatted = formatTenorInput(raw);
  if (!state.session.tenors.includes(formatted)) {
    state.session.tenors.push(formatted);
    if (window.RFQStructureSorting && window.RFQStructureSorting.sortTenors) {
      state.session.tenors = window.RFQStructureSorting.sortTenors(state.session.tenors);
    }
    renderTenorTags();
    newTenorInput.value = '';
  } else {
    showToast(`Tenor '${formatted}' already in list`, 'error');
  }
}

function removeTenor(tenor) {
  if (state.session.tenors.length <= 1) {
    showToast('RFQ must have at least 1 tenor', 'error');
    return;
  }
  state.session.tenors = state.session.tenors.filter(t => t !== tenor);
  state.session.tenor_band_pairs = getSessionPairs().filter(pair => pair.tenor !== tenor);
  renderTenorTags();
}

function formatTenorInput(raw) {
  const s = raw.trim();
  if (/^q[1-4]/i.test(s)) {
    return s.toUpperCase().replace(/\s+|-/g, '');
  }
  return s.charAt(0).toUpperCase() + s.slice(1).replace(/\s+|-/g, '');
}

function applyTenorPreset(preset) {
  try {
    const tenors = window.RFQTenorPresets.quarterTenors(
      preset,
      sessionDate.value || state.session.date
    );
    const sortedTenors = window.RFQStructureSorting && window.RFQStructureSorting.sortTenors
      ? window.RFQStructureSorting.sortTenors(tenors)
      : tenors;
    const preservedPairs = window.RFQTenorPresets.preservePairsForTenors(
      getSessionPairs(),
      sortedTenors
    );

    state.session.tenors = sortedTenors;
    state.session.tenor_band_pairs = window.RFQStructureSorting
      ? window.RFQStructureSorting.sortStructuresForDisplay(preservedPairs)
      : preservedPairs;
    renderTenorTags();
    showToast(`Applied ${preset.toUpperCase()} tenor preset`, 'success');
  } catch (error) {
    showToast(error.message, 'error');
  }
}

// Band Protection Manager
function renderBandTags() {
  if (!bandTagsContainer) return;
  bandTagsContainer.innerHTML = '';
  state.session.bands.forEach(b => {
    const tag = document.createElement('span');
    tag.className = 'tenor-chip';
    tag.innerHTML = `
      <span class="band-tag ${window.RFQBandColors.className(b)}">${escHtml(b)}</span>
      <span class="tenor-chip__del" data-band="${escHtml(b)}" title="Remove band">✕</span>
    `;
    tag.querySelector('.tenor-chip__del').addEventListener('click', () => {
      removeBand(b);
    });
    bandTagsContainer.appendChild(tag);
  });

  // Sync quick selector active states
  if (bandQuickSelector) {
    bandQuickSelector.querySelectorAll('.band-toggle-btn').forEach(btn => {
      const b = btn.dataset.band;
      btn.classList.toggle('active', state.session.bands.includes(b));
    });
  }

  updateSessionStructureCalculation();
  renderTenorBandPairs();
}

function handleAddBand() {
  if (!newBandInput) return;
  const raw = newBandInput.value.trim();
  if (!raw) return;

  const formatted = formatBandInput(raw);
  if (!formatted) {
    showToast('Invalid band value. Enter e.g. -6, 6, -8', 'error');
    return;
  }
  if (!state.session.bands.includes(formatted)) {
    state.session.bands.push(formatted);
    state.session.bands.sort((a, b) => Math.abs(parseFloat(a)) - Math.abs(parseFloat(b)));
    renderBandTags();
    newBandInput.value = '';
    showToast(`Added band ${formatted}`, 'success');
  } else {
    showToast(`Band '${formatted}' already in list`, 'error');
  }
}

function formatBandInput(raw) {
  const s = raw.trim();
  const num = Math.abs(parseFloat(s));
  if (isNaN(num) || num <= 0) return null;
  return `-${num % 1 === 0 ? num.toFixed(0) : num}`;
}

function toggleBand(band) {
  if (state.session.bands.includes(band)) {
    if (state.session.bands.length <= 1) {
      showToast('RFQ must have at least 1 protection band', 'error');
      return;
    }
    state.session.bands = state.session.bands.filter(b => b !== band);
    state.session.tenor_band_pairs = getSessionPairs().filter(pair => pair.band !== band);
  } else {
    state.session.bands.push(band);
    state.session.bands.sort((a, b) => Math.abs(parseFloat(a)) - Math.abs(parseFloat(b)));
  }
  renderBandTags();
}

function removeBand(band) {
  if (state.session.bands.length <= 1) {
    showToast('RFQ must have at least 1 protection band', 'error');
    return;
  }
  state.session.bands = state.session.bands.filter(b => b !== band);
  state.session.tenor_band_pairs = getSessionPairs().filter(pair => pair.band !== band);
  renderBandTags();
}

function applyBandPreset(preset) {
  if (preset === 'standard') {
    state.session.bands = ['-5', '-10'];
  } else if (preset === 'mid') {
    state.session.bands = ['-6', '-8'];
  } else if (preset === 'tight') {
    state.session.bands = ['-5', '-6'];
  } else if (preset === 'wide') {
    state.session.bands = ['-8', '-10'];
  } else if (preset === 'all') {
    state.session.bands = ['-5', '-6', '-7', '-8', '-9', '-10'];
  }
  state.session.tenor_band_pairs = getSessionPairs().filter(pair => state.session.bands.includes(pair.band));
  renderBandTags();
  showToast(`Applied band preset: ${preset.toUpperCase()}`, 'success');
}

async function handleSaveSessionConfig() {
  if (flexComposerState.mode === 'flexible') {
    if (flexPeriodTags?.querySelector('[data-period-quantity][aria-invalid="true"]')) {
      showToast('Correct the highlighted tenor quantity before saving.', 'error');
      return;
    }
    if (!flexComposerState.periods.length) {
      showToast('Add at least one delivery period', 'error');
      return;
    }
    if (!flexComposerState.strikePairs.length) {
      showToast('Add at least one strike pair', 'error');
      return;
    }
    const structures = buildRequestedStructures();
    if (!structures.length) {
      showToast('Select at least one structure in the matrix', 'error');
      return;
    }
    const impact = flexComposerState.preview?.impact;
    if (impact && !impact.can_save) {
      showToast('Cannot save: Some structures have recorded quote evidence and cannot be removed.', 'error');
      return;
    }
    if (impact?.requires_confirmation) {
      if (!flexComposerState.impactConfirmed) {
        showToast('Please confirm the revision changes before saving.', 'warning');
        return;
      }
      if (!flexComposerState.changeReason.trim()) {
        showToast('Please provide a revision change reason for the audit trail.', 'warning');
        return;
      }
    }

    const payload = {
      structure_schema_version: 2,
      date: sessionDate.value,
      commodity: sessionCommodity.value || 'Brent (CO1)',
      rfq_t: timestampInputValue(sessionRfqT, sessionRfqTDate),
      delivery_periods: flexComposerState.periods,
      requested_structures: structures,
      preview_hash: flexComposerState.preview?.preview_hash,
      impact_confirmed: flexComposerState.impactConfirmed,
      change_reason: flexComposerState.changeReason.trim(),
      creating: Boolean(state.isCreatingSession),
    };

    try {
      const endpoint = state.isCreatingSession ? '/api/sessions/new' : '/api/session';
      const res = await rfqFetch(endpoint, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload),
      });
      const data = await res.json();
      if (!res.ok || data.error) {
        throw new Error(data.error || `RFQ update failed (${res.status})`);
      }
      if (data.session) {
        setActiveSession(data.session, 'session configuration save');
        state.isCreatingSession = false;
        const monthPicker = $('#monthlyMonthPicker');
        if (monthPicker) monthPicker.value = (state.session.date || '').slice(0, 7);
        state.cumulativeSelectionKey = '';
        state.monthlySelectedSessionIds = new Set();
        restoreCumulativeControls();
        state.approvedCPs = {};
        (data.approved_cps || []).forEach(cp => {
          state.approvedCPs[cp.cp_name.toUpperCase()] = cp;
        });
        updateSessionPill();
        updatePlanningModeUI();
        renderApprovedSidebar();
        closeSessionModalFn();
        await loadSessionList();
        showToast(
          `Saved ${rfqDateLabel(state.session)}: ${state.session.expected_quote_count} structures (Planning Mode)`,
          'success'
        );
      }
    } catch (e) {
      showToast('Failed to save multi-structure RFQ: ' + e.message, 'error');
    }
    return;
  }

  const payload = {
    date: sessionDate.value,
    commodity: sessionCommodity.value,
    rfq_t: timestampInputValue(sessionRfqT, sessionRfqTDate),
    tenors: state.session.tenors,
    bands: state.session.bands,
    tenor_band_pairs: getSessionPairs(),
  };

  if (!payload.tenor_band_pairs.length) {
    showToast('Select at least one tenor-band pair', 'error');
    return;
  }

  try {
    const endpoint = state.isCreatingSession ? '/api/sessions/new' : '/api/session';
    const res = await rfqFetch(endpoint, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    });
    const data = await res.json();
    if (!res.ok || data.error) {
      throw new Error(data.error || `RFQ update failed (${res.status})`);
    }
    if (data.session) {
      setActiveSession(data.session, 'session configuration save');
      state.isCreatingSession = false;
      const monthPicker = $('#monthlyMonthPicker');
      if (monthPicker) monthPicker.value = (state.session.date || '').slice(0, 7);
      state.cumulativeSelectionKey = '';
      state.monthlySelectedSessionIds = new Set();
      restoreCumulativeControls();
      state.approvedCPs = {};
      (data.approved_cps || []).forEach(cp => {
        state.approvedCPs[cp.cp_name.toUpperCase()] = cp;
      });
      updateSessionPill();
      renderBbgTable();
      renderApprovedSidebar();
      closeSessionModalFn();
      await loadSessionList();
      showToast(
        `Created ${rfqDateLabel(state.session)}: ${state.session.expected_quote_count} quotes expected`,
        'success'
      );
    }
  } catch (e) {
    showToast('Failed to save RFQ configuration: ' + e.message, 'error');
  }
}

async function handleResetSession() {
  const confirmed = await showConfirmDialog({
    title: 'Clear RFQ Quotes',
    message: 'Are you sure you want to clear all approved counterparty quotes from this RFQ?',
    actionText: 'Clear Quotes',
    isDanger: true,
  });
  if (!confirmed) return;

  try {
    const res = await rfqFetch('/api/reset-session', { method: 'POST' });
    const data = await res.json();
    if (!res.ok || data.error) {
      showToast(data.error || 'Reset failed (' + res.status + ')', 'error');
      return;
    }
    state.approvedCPs = {};
    state.session.bbg_benchmarks = {};
    renderApprovedSidebar();
    renderBbgTable();
    handleClearParser();
    closeSessionModalFn();
    await loadSessionList();
    showToast('RFQ quotes cleared successfully', 'success');
  } catch (e) {
    showToast('Reset failed: ' + (e.message || e), 'error');
  }
}

async function handleDeleteSession() {
  const currentId = state.session.session_id;
  const confirmed = await showConfirmDialog({
    title: 'Delete RFQ',
    message: `Are you sure you want to delete RFQ "${currentId}"?`,
    actionText: 'Delete RFQ',
    isDanger: true,
  });
  if (!confirmed) return;

  try {
    const res = await rfqFetch('/api/sessions/delete', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ session_id: currentId }),
    });
    const data = await res.json();
    if (data.error) {
      showToast(data.error, 'error');
      return;
    }

    if (data.active_session) {
      setActiveSession(data.active_session, 'session delete fallback');
      updateSessionPill();
      renderTenorTags();
      renderBbgTable();
    }
    state.approvedCPs = {};
    if (data.approved_cps) {
      data.approved_cps.forEach(cp => {
        state.approvedCPs[cp.cp_name.toUpperCase()] = cp;
      });
    }
    renderApprovedSidebar();
    handleClearParser();
    closeSessionModalFn();
    await loadSessionList();
    showToast(`RFQ ${currentId} deleted successfully`, 'success');
    if ($('#summaryTab')?.classList.contains('active')) {
      loadSummaryMatrix();
    }
  } catch (err) {
    showToast('Failed to delete RFQ: ' + err.message, 'error');
  }
}

function updateSessionPill() {
  if (!sessionSummaryPill) return;
  const dStr = state.session?.date ? formatDateDDMMYYYY(state.session.date) : '';
  if (state.session?.structure_schema_version === 2) {
    const pCount = (state.session.delivery_periods || []).length;
    const sCount = (state.session.requested_structures || []).length;
    sessionSummaryPill.textContent = `${sCount} Struct`;
    sessionSummaryPill.title = `${dStr} · ${pCount} Tenors · ${sCount} Structures (Click to configure)`;
  } else {
    const tCount = (state.session?.tenors || []).length;
    const expected = state.session?.expected_quote_count || 0;
    sessionSummaryPill.textContent = `${tCount} Tenors`;
    sessionSummaryPill.title = `${dStr} · ${tCount} Tenors (${expected} Explicit Pairs) (Click to configure)`;
  }
}

// ================================================================
// BBG Benchmark Tab (Option 1 Input Table)
// ================================================================
function formatTimeString(val) {
  const s = String(val || '').trim();
  if (!s) return '16:34:59';

  const isoMatch = s.match(/T(\d{2}:\d{2}(?::\d{2})?)/);
  if (isoMatch) return formatTimeString(isoMatch[1]);

  const clockMatch = s.match(/(?:T|\s|^)(\d{1,2}:\d{2}(?::\d{2})?)/);
  if (clockMatch && clockMatch[1] !== s) return formatTimeString(clockMatch[1]);

  // Already in HH:MM:SS or H:MM:SS
  if (/^\d{1,2}:\d{2}:\d{2}$/.test(s)) {
    const parts = s.split(':');
    return `${parts[0].padStart(2, '0')}:${parts[1]}:${parts[2]}`;
  }

  // In HH:MM or H:MM -> append :00
  if (/^\d{1,2}:\d{2}$/.test(s)) {
    const parts = s.split(':');
    return `${parts[0].padStart(2, '0')}:${parts[1]}:00`;
  }

  // Single or double digit hour e.g. "13" -> "13:00:00", "9" -> "09:00:00"
  if (/^\d{1,2}$/.test(s)) {
    return `${s.padStart(2, '0')}:00:00`;
  }

  // 4 digits e.g. "1640" -> "16:40:00"
  if (/^\d{4}$/.test(s)) {
    return `${s.slice(0, 2)}:${s.slice(2, 4)}:00`;
  }

  // 6 digits e.g. "164021" -> "16:40:21"
  if (/^\d{6}$/.test(s)) {
    return `${s.slice(0, 2)}:${s.slice(2, 4)}:${s.slice(4, 6)}`;
  }

  return s;
}

function setTimestampInputs(clockInput, dateInput, value, fallbackDay = '') {
  if (!clockInput) return;
  const raw = String(value || '').trim();
  const day = RFQDates.isoDate(raw);
  clockInput.value = day ? RFQDates.time(raw, '') : (raw ? formatTimeString(raw) : '');
  if (dateInput) dateInput.value = day || fallbackDay;
  // Keep the original ISO instant, including its precision, until either input changes.
  clockInput.dataset.timestamp = day ? raw : '';
  clockInput.dataset.timestampClock = clockInput.value;
  clockInput.dataset.timestampDay = dateInput?.value || '';
}

function normalizeTimestampInputs(clockInput, dateInput) {
  const raw = String(clockInput?.value || '').trim();
  if (RFQDates.isoDate(raw)) setTimestampInputs(clockInput, dateInput, raw);
  else if (raw && !/^\d{4}-\d{2}-\d{2}[T ]/.test(raw)) clockInput.value = formatTimeString(raw);
}

function timestampInputValue(clockInput, dateInput) {
  const raw = String(clockInput?.value || '').trim();
  if (!raw) return '';
  if (/^\d{4}-\d{2}-\d{2}[T ]/.test(raw)) {
    if (!RFQDates.responseInstant(raw, '', '')) return '';
    setTimestampInputs(clockInput, dateInput, raw);
  }
  const clock = formatTimeString(clockInput.value);
  const day = dateInput?.value || '';
  if (clockInput.dataset.timestamp && clock === clockInput.dataset.timestampClock && day === clockInput.dataset.timestampDay) {
    return clockInput.dataset.timestamp;
  }
  return day ? RFQDates.timestamp(clock, day) : /^(?:[01]\d|2[0-3]):[0-5]\d:[0-5]\d$/.test(clock) ? clock : '';
}

function arrivalActualDate(value, record = null) {
  const day = RFQDates.isoDate(value) || RFQDates.isoDate(record?.first_quoted_at);
  if (day) return day;
  const instant = RFQDates.responseInstant(value, state.session?.date, state.session?.rfq_t);
  return instant ? RFQDates.isoDate(instant.toISOString()) : (state.session?.date || '');
}

function setArrivalInputs(value, record = null) {
  setTimestampInputs(rfqAInput, rfqADateInput, value, arrivalActualDate(value, record));
}

function extractTimestampFromText(text) {
  const src = String(text || '');
  const match = src.match(/\[?\b([01]?\d|2[0-3]):([0-5]\d)(?::([0-5]\d))?\b\]?/);
  if (!match || !match[1]) return null;
  const h = match[1].padStart(2, '0');
  const m = match[2];
  const s = match[3] || '00';
  return `${h}:${m}:${s}`;
}

function calcLowerStrike(atmStr, width) {
  return BbgLinkedFields.shiftStrike(atmStr, -width);
}

function syncLinkedBbgFields(tenor, sourceField, rawValue, sourceBand, sourceInput) {
  const derived = BbgLinkedFields.deriveReference(sourceField, rawValue, sourceBand);
  if (derived.action === 'invalid') return;

  const tenorRows = bbgTableBody.querySelectorAll(`tr[data-tenor="${tenor}"]`);
  tenorRows.forEach(row => {
    const rowAtmInput = row.querySelector('[data-field="atm_strike"]');
    const rowLwrInput = row.querySelector('[data-field="lower_strike"]');
    const rowSwapInput = row.querySelector('[data-field="swap_ref"]');
    const [atmInput, lwrInput, swapInput] = [rowAtmInput, rowLwrInput, rowSwapInput];

    if (derived.action === 'clear') {
      if (rowAtmInput) rowAtmInput.value = '';
      if (rowLwrInput) rowLwrInput.value = '';
      if (rowSwapInput) rowSwapInput.value = '';
      return;
    }

    const width = Math.abs(parseFloat(row.dataset.band)) || 5;
    // Never rewrite the active input while the user is typing. Reassigning
    // its value moves the caret and breaks intermediate values such as "60.".
    if (rowAtmInput && rowAtmInput !== sourceInput) rowAtmInput.value = derived.reference;
    if (rowLwrInput && rowLwrInput !== sourceInput) {
      rowLwrInput.value = calcLowerStrike(derived.reference, width);
    }
    if (rowSwapInput && rowSwapInput !== sourceInput) rowSwapInput.value = derived.reference;
  });
}

function bbgCurrentContext() {
  return BloombergReview.context(revisionTokens, state.session.session_id);
}

function ensureBbgDraft() {
  const context = bbgCurrentContext();
  if (!bbgDraft || !BloombergReview.sameContext(bbgDraft.context, context)) {
    const hadDraft = Boolean(bbgDraft);
    bbgDraft = {
      context,
      baseline: BloombergReview.clone(state.session.bbg_benchmarks),
      rows: BloombergReview.clone(state.session.bbg_benchmarks),
      preview_id: null,
    };
    bbgPreview = null;
    bbgTableVersion++;
    bbgRequestSerial++;
    if (hadDraft) showToast('The RFQ revision changed. Benchmark draft was reset to its saved values.', 'info');
  }
  return bbgDraft;
}

function captureBbgDraft() {
  if (!bbgDraft || !BloombergReview.sameContext(bbgDraft.context, bbgCurrentContext())) return;
  bbgTableBody.querySelectorAll('tr').forEach(tr => {
    const values = {};
    BloombergReview.fields.forEach(field => {
      const input = tr.querySelector(`[data-field="${field}"]`);
      values[field] = field === 'timestamp' && input?.dataset.userEdited !== 'true'
        ? (bbgDraft.rows[tr.dataset.key]?.timestamp ?? '')
        : (['premium', 'upper_avg_vol', 'lower_avg_vol'].includes(field) && input ? BloombergReview.priceInputValue(input)
          : input?.value ?? bbgDraft.rows[tr.dataset.key]?.[field] ?? '');
    });
    bbgDraft.rows[tr.dataset.key] = BloombergReview.editedRow(bbgDraft.baseline[tr.dataset.key], values);
    const item = bbgDraft.rows[tr.dataset.key];
    const isSaved = Boolean(bbgDraft.baseline[tr.dataset.key]?.premium && item.source !== 'MANUAL_EDIT');
    const status = tr.querySelector('.status-indicator');
    if (status) {
      status.textContent = bbgRowStatus(item, isSaved);
      status.classList.toggle('bbg-status-badge--saved', isSaved);
    }
  });
  bbgTableVersion++;
  if (bbgPreview) {
    bbgPreview = null;
    renderBbgPreview();
  }
  const status = $('#bbgDraftStatus');
  if (status) status.textContent = 'Unsaved benchmark draft. Review all values, then save.';
  updateBbgReadyCount();
}

function updateBbgReadyCount() {
  const rows = [...bbgTableBody.querySelectorAll('tr')];
  const ready = rows.filter(tr => {
    const row = bbgDraft?.rows[tr.dataset.key] || {};
    return BloombergReview.valueText(row.premium).trim() && BloombergReview.validTimestamp(row.timestamp);
  }).length;
  const count = $('#bbgReadyCount');
  if (count) count.textContent = `${ready} ready / ${rows.length} requested`;
}

function bbgRowStatus(item, isSaved = false) {
  if (item.source === 'MANUAL_EDIT') return 'REVIEW';
  if (item.source === 'BOP_API') return 'API';
  if (item.source === 'SCREEN_AUTOMATION') return item.validation_status === 'ready' ? 'CAPTURED' : 'INCOMPLETE';
  if (item.source === 'MANUAL') return 'MANUAL';
  if (isSaved) return 'MANUAL';
  return BloombergReview.valueText(item.premium).trim() ? 'DRAFT' : 'NOT SAVED';
}

function renderBbgTable() {
  if (state.session?.structure_schema_version === 2) {
    updatePlanningModeUI();
    const tabCard = $('#bbgTab .tab-card');
    if (tabCard) tabCard.style.display = 'none';
    RFQFlexibleBenchmarks.mount(planningBbgTableContainer, {session:state.session, context:bbgCurrentContext(), readOnly:state.isViewer,
      fetch: rfqFetch, toast: showToast, confirm: showConfirmDialog,
      saved: data => {
        if (data.revision_tokens) revisionTokens = data.revision_tokens;
        state.session.benchmarks = data.benchmarks;
        state.bbgPaintKey = '';
        renderBbgTable();
      }});
    state.bbgPaintKey = `${state.session?.session_id || ''}|${state.session?.structure_schema_version || ''}|${bbgTableVersion}`;
    return;
  }
  RFQFlexibleBenchmarks.reset();
  const tabCard = $('#bbgTab .tab-card');
  if (tabCard) tabCard.style.display = 'block';

  const draft = ensureBbgDraft();
  const methodPicker = RFQBloombergCapturePanel.mount($('#bbgCapturePanel'), {
    canSwitch: () => !bbgSaveInFlight && !localBbgStarting && !localBbgPolling,
  });
  RFQBopBenchmarks.mount($('#bbgApiPanel'), {
    context: bbgCurrentContext, fetch: rfqFetch, readOnly: state.isViewer, toast: showToast,
    canFetch: () => !bbgSaveInFlight && !bbgDraft?.preview_id && !localBbgStarting && !localBbgPolling,
    onBusy: value => methodPicker.setBusy('api', value),
    ticket: () => { captureBbgDraft(); return {context:{...draft.context}, version:bbgTableVersion}; },
    valid: ticket => !bbgSaveInFlight && ticket.version === bbgTableVersion,
    preview: (data, ticket) => {
      stageBbgPreview({...data, context:ticket.context, tableVersion:ticket.version});
      showToast('Prices ready. Review and save.', 'info');
    }
  });
  bbgTableBody.innerHTML = '';
  const pairs = window.RFQStructureSorting.sortStructuresForDisplay(getSessionPairs());
  let filledCount = 0;

  for (const pair of pairs) {
    const t = pair.tenor;
    const b = pair.band;
    const key = `${t}|${b}`;
    const saved = draft.rows[key] || {};
    const value = field => escHtml(BloombergReview.valueText(saved[field])).replaceAll('"', '&quot;');
    if (BloombergReview.valueText(saved.premium).trim()) filledCount++;
    const bandClass = window.RFQBandColors.className(b);
    const tr = document.createElement('tr');
    tr.dataset.key = key;
    tr.dataset.tenor = t;
    tr.dataset.band = b;
    const rawTs = saved.timestamp;
    const clockVal = String(rawTs ?? '').match(/(?:T|\s|^)(\d{2}:\d{2}:\d{2})/)?.[1]
      || (rawTs && /^\d{1,2}:\d{2}$/.test(String(rawTs).trim()) ? `${String(rawTs).trim().padStart(5, '0')}:00` : '')
      || (rawTs ? RFQDates.time(rawTs, '') : '');
    tr.innerHTML = `
      <td style="font-weight:500; color:var(--text-primary); text-align:center;">${escHtml(t)}</td>
      <td style="text-align:center;"><span class="band-tag ${bandClass}">${escHtml(b)}</span></td>
      <td style="text-align:center;"><input class="input-field bbg-cell font-mono" style="width:100%; text-align:center;" type="text" inputmode="decimal" data-field="atm_strike" value="${value('atm_strike')}" placeholder="e.g. 74.715"></td>
      <td style="text-align:center;"><input class="input-field bbg-cell font-mono" style="width:100%; text-align:center;" type="text" inputmode="decimal" data-field="upper_avg_vol" value="${value('upper_avg_vol')}" placeholder="e.g. 32.5%"></td>
      <td style="text-align:center;"><input class="input-field bbg-cell font-mono" style="width:100%; text-align:center;" type="text" inputmode="decimal" data-field="lower_strike" value="${value('lower_strike')}" placeholder="e.g. 69.715"></td>
      <td style="text-align:center;"><input class="input-field bbg-cell font-mono" style="width:100%; text-align:center;" type="text" inputmode="decimal" data-field="lower_avg_vol" value="${value('lower_avg_vol')}" placeholder="e.g. 33.1%"></td>
      <td style="text-align:center;"><input class="input-field bbg-cell font-mono" style="width:100%; font-weight:500; color:var(--accent); text-align:center;" type="text" inputmode="decimal" data-field="premium" value="${value('premium')}" placeholder="e.g. 2.54"></td>
      <td style="text-align:center;"><input class="input-field bbg-cell font-mono" style="width:100%; text-align:center;" type="text" inputmode="decimal" data-field="swap_ref" value="${value('swap_ref')}" placeholder="e.g. 74.715"></td>
      <td style="text-align:center;"><input class="input-field bbg-cell font-mono" style="width:100%; text-align:center;" type="text" data-field="timestamp" value="${escHtml(clockVal)}" title="Valuation time (MYT). Enter HH:MM:SS." placeholder="HH:MM:SS"></td>
      <td style="text-align:center;"><span class="badge bbg-status-badge status-indicator ${Boolean(draft.baseline[key]?.premium && saved.source !== 'MANUAL_EDIT') ? 'bbg-status-badge--saved' : ''}">${escHtml(bbgRowStatus(saved, Boolean(draft.baseline[key]?.premium && saved.source !== 'MANUAL_EDIT')))}</span></td>
    `;
    tr.querySelectorAll('input').forEach(input => {
      input.setAttribute('aria-label', `${t} ${b} ${input.dataset.field.replaceAll('_', ' ')}`);
      input.autocomplete = 'off';
      input.disabled = bbgSaveInFlight;
      input.addEventListener('input', () => {
        input.dataset.userEdited = 'true';
        if (['premium', 'upper_avg_vol', 'lower_avg_vol'].includes(input.dataset.field)) {
          delete input.dataset.exactValue;
          delete input.dataset.displayValue;
          input.title = '';
        }
        if (['atm_strike', 'lower_strike', 'swap_ref'].includes(input.dataset.field)) {
          // These helpers are only for deliberate manual input, never API response application.
          syncLinkedBbgFields(t, input.dataset.field, input.value, b, input);
        }
        captureBbgDraft();
      });
    });
    for (const field of ['premium', 'upper_avg_vol', 'lower_avg_vol']) {
      const input = tr.querySelector(`[data-field="${field}"]`);
      BloombergReview.setPriceInput(input, saved[field]);
      input.addEventListener('focus', () => { input.value = BloombergReview.priceInputValue(input); });
      input.addEventListener('blur', () => { BloombergReview.setPriceInput(input, BloombergReview.priceInputValue(input)); });
    }
    const tsInput = tr.querySelector('[data-field="timestamp"]');
    tsInput.addEventListener('blur', () => {
      if (tsInput.dataset.userEdited !== 'true') return;
      const raw = tsInput.value.trim();
      if (!raw) {
        captureBbgDraft();
        return;
      }
      const formatted = formatTimeString(raw);
      if (formatted !== tsInput.value) {
        tsInput.value = formatted;
        captureBbgDraft();
      }
      if (/^\d{2}:\d{2}:\d{2}$/.test(formatted)) {
        bbgTableBody.querySelectorAll('tr').forEach(otherTr => {
          const peer = otherTr.querySelector('[data-field="timestamp"]');
          if (peer && peer !== tsInput && !peer.value.trim()) {
            peer.value = formatted;
            peer.dataset.userEdited = 'true';
          }
        });
        captureBbgDraft();
      }
    });
    bbgTableBody.appendChild(tr);
  }
  window.RFQAtmTableFilters?.mount(bbgTableBody);
  const bbgText = `${filledCount}/${pairs.length}`;
  bbgBadge.textContent = bbgText;
  bbgBadge.closest('.nav-tab')?.setAttribute('title', `Bloomberg Benchmark (${bbgText})`);
  bbgBadge.style.color = filledCount === pairs.length ? 'var(--green)' : 'var(--text-muted)';
  const status = $('#bbgDraftStatus');
  if (status) status.textContent = draft.preview_id
    ? 'Prices ready. Review and save.'
    : 'Review prices and valuation time, then save.';
  updateBbgReadyCount();
  if (saveBbgBtn) saveBbgBtn.disabled = bbgSaveInFlight || localBbgStarting || Boolean(localBbgPolling);
  renderBbgPreview();
  state.bbgPaintKey = `${state.session?.session_id || ''}|${state.session?.structure_schema_version || ''}|${bbgTableVersion}`;
}

async function handleSaveBbgBenchmarks() {
  if (state.session?.structure_schema_version === 2) {
    showToast('This RFQ is in multi-structure planning mode. Bloomberg benchmark saving for exact-strike structures is pending Phase 4.', 'warning');
    return;
  }
  if (bbgSaveInFlight || localBbgStarting || localBbgPolling) return;
  if (!bbgDraft || !BloombergReview.sameContext(bbgDraft.context, bbgCurrentContext())) {
    showToast('The RFQ changed. Reload the benchmark table before saving.', 'error');
    return;
  }
  captureBbgDraft();
  let benchmarks;
  try {
    benchmarks = BloombergReview.serialize(bbgDraft.rows);
    if (!Object.keys(benchmarks).length) throw new Error('Enter at least one complete benchmark before saving.');
  } catch (error) {
    showToast(error.message, 'error');
    return;
  }
  const context = { ...bbgDraft.context };
  const payload = { ...context, benchmarks, preview_id: bbgDraft.preview_id };
  bbgSaveInFlight = true;
  setBbgMethodBusy('save', true);
  saveBbgBtn.disabled = true;
  bbgTableBody.querySelectorAll('input').forEach(input => { input.disabled = true; });
  try {
    // Keep the original RFQ binding; rfqFetch enforces expected_revision_id concurrency token.
    const fetchFn = typeof rfqFetch === 'function' ? rfqFetch : window.fetch;
    const res = await fetchFn('/api/bbg-benchmark', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    });
    const data = await res.json();
    if (!res.ok || data.error) throw new Error(data.detail || data.error || `Benchmark save failed (${res.status})`);
    if (!BloombergReview.sameContext(context, bbgCurrentContext())) {
      showToast('Benchmarks saved for the previous RFQ. The currently selected RFQ was left unchanged.', 'info');
      return;
    }
    if (data.revision_tokens) revisionTokens = data.revision_tokens;
    state.session.bbg_benchmarks = data.benchmarks || benchmarks;
    bbgDraft = null;
    bbgPreview = null;
    renderBbgTable();
    state.lastSummaryData = null;
    state.analyticsData = null;
    window.dispatchEvent(new CustomEvent('rfq:session-updated', { detail: { source: 'bbg-benchmarks', data } }));
    if (data.excel_sync) updateMasterSyncBadge(data.excel_sync);
    if (data.excel_sync?.locked || data.excel_sync?.success === false) {
      showToast(`Saved ${data.benchmark_count} benchmarks. Excel sync is pending: ${data.excel_sync.message || 'retry from the Excel status badge'}`, 'warning');
    } else {
      showToast(`Saved ${data.benchmark_count} benchmarks${data.excel_sync ? ' and synced to Master Excel' : ''}.`, 'success');
    }
  } catch (error) {
    showToast('Failed to save benchmarks: ' + error.message, 'error');
  } finally {
    bbgSaveInFlight = false;
    setBbgMethodBusy('save', false);
    saveBbgBtn.disabled = false;
    bbgTableBody.querySelectorAll('input').forEach(input => { input.disabled = false; });
  }
}

if (typeof window !== 'undefined' && typeof window.addEventListener === 'function') {
  window.addEventListener('rfq:session-updated', event => {
    const detail = event.detail || {};
    if (detail.data?.benchmarks && state.session) {
      state.session.benchmarks = detail.data.benchmarks;
    }
  });
}


function renderBbgPreview() {
  const panel = $('#bbgPreviewPanel');
  if (!panel) return;
  panel.hidden = !bbgPreview;
  if (!bbgPreview) return;
  const rows = Object.entries(bbgPreview.benchmarks || {});
  const ready = rows.filter(([, item]) => item.validation_status === 'ready').length;
  const sourceLabel = {
    SCREEN_AUTOMATION: 'Screen automation',
    BOP_API: 'Direct Bloomberg API',
  }[bbgPreview.source] || 'Imported result';
  $('#bbgPreviewSummary').textContent = `${sourceLabel} preview: ${ready}/${rows.length} returned rows ready. ${bbgPreview.complete ? 'Complete.' : 'Incomplete — resolve the details below and capture again.'} Saved benchmarks have not changed.`;
  const messages = [...(bbgPreview.errors || []), ...(bbgPreview.warnings || [])];
  if (!bbgPreview.complete && !messages.length) messages.push('Some expected structures or required values are missing.');
  $('#bbgPreviewMessages').innerHTML = messages.map(message => `<li>${escHtml(String(message))}</li>`).join('');
  $('#bbgPreviewBody').innerHTML = rows.map(([key, item]) => {
    const clock = value => String(value ?? '').match(/(?:T|\s|^)(\d{2}:\d{2}:\d{2})/)?.[1]
      || (value && /^\d{1,2}:\d{2}$/.test(String(value).trim()) ? `${String(value).trim().padStart(5, '0')}:00` : '')
      || (value ? RFQDates.time(value, '') : '');
    const cells = ['atm_strike', 'upper_avg_vol', 'lower_strike', 'lower_avg_vol', 'premium', 'swap_ref', 'timestamp']
      .map(field => `<td class="font-mono" style="text-align:center;">${escHtml(field === 'timestamp' ? (clock(item[field]) || BloombergReview.valueText(item[field])) : BloombergReview.valueText(item[field])) || '—'}</td>`).join('');
    const details = (item.validation_errors || []).join(' ');
    const provenance = item.provenance || {};
    const retrieved = provenance.retrieved_at ? `Retrieved: ${RFQDates.dateTime(provenance.retrieved_at)}` : '';
    const valuation = provenance.valuation_at ? `Valuation: ${clock(provenance.valuation_at) || RFQDates.time(provenance.valuation_at)}` : '';
    return `<tr><td style="text-align:center;">${escHtml(key.replace('|', ' '))}</td>${cells}<td style="text-align:center;">${escHtml(item.validation_status || 'incomplete')}<div class="text-muted">${escHtml([details, valuation, retrieved].filter(Boolean).join(' · '))}</div></td></tr>`;
  }).join('');
  $('#applyBbgPreviewBtn').textContent = 'I reviewed these values — apply to draft';
  $('#bbgPreviewHelp').textContent = 'Check every structure, value and valuation time. Only a complete preview with verified fields can be applied. Applying updates the draft; Save Benchmark commits it.';
  $('#applyBbgPreviewBtn').disabled = bbgSaveInFlight || !BloombergReview.canApply(bbgPreview, bbgCurrentContext());
}

function stageBbgPreview(preview) {
  if (bbgSaveInFlight || !bbgDraft || preview?.tableVersion !== bbgTableVersion) {
    throw new Error('Benchmark inputs changed. Fetch again.');
  }
  const rows = BloombergReview.applyPreview(preview, bbgCurrentContext(), bbgDraft.rows);
  bbgDraft.rows = rows;
  bbgDraft.baseline = BloombergReview.clone(rows);
  bbgDraft.preview_id = preview.preview_id;
  bbgPreview = null;
  bbgTableVersion++;
  renderBbgTable();
}

function handleApplyBbgPreview() {
  try {
    stageBbgPreview(bbgPreview);
    showToast('Reviewed values applied to the draft. Save Benchmark to commit them.', 'info');
  } catch (error) {
    showToast(error.message, 'error');
  }
}

function setBbgMethodBusy(key, value) {
  window.RFQBloombergCapturePanel?.mount($('#bbgCapturePanel'))?.setBusy(key, value);
  if (key === 'capture') {
    if (saveBbgBtn) saveBbgBtn.disabled = value || bbgSaveInFlight;
    const restore = $('#discardBbgDraftBtn');
    if (restore) restore.disabled = value || bbgSaveInFlight;
  }
}

let localBbgRun = null;
let localBbgPolling = null;
let localBbgStarting = false;
let localBbgPollInFlight = false;

function initLocalBloombergCapture() {
  const consent = $('#bbgDesktopConfirmed');
  consent?.addEventListener('change', () => {
    $('#runBbgCaptureBtn').disabled = !consent.checked || localBbgStarting || Boolean(localBbgPolling);
  });
  $('#runBbgCaptureBtn')?.addEventListener('click', async () => {
    if (!consent.checked || localBbgStarting || localBbgPolling) return;
    localBbgStarting = true;
    setBbgMethodBusy('capture', true);
    $('#runBbgCaptureBtn').disabled = true;
    $('#reviewBbgCaptureBtn').hidden = true;
    try {
      captureBbgDraft();
      const context = { ...bbgCurrentContext() };
      const run = await localCaptureRequest('/start', { ...context, desktop_confirmed: true });
      localBbgRun = { ...run, context, tableVersion: bbgTableVersion };
      paintLocalCapture(run);
      pollLocalCapture();
    } catch (error) {
      $('#bbgLocalCaptureStatus').textContent = globalThis.RFQUI?.errorMessage(error) || error.message;
    } finally {
      localBbgStarting = false;
      if (!localBbgPolling) setBbgMethodBusy('capture', false);
      $('#runBbgCaptureBtn').disabled = !consent.checked || Boolean(localBbgPolling);
    }
  });
  $('#stopBbgCaptureBtn')?.addEventListener('click', async () => {
    if (!localBbgRun) return;
    try {
      const stopped = await localCaptureRequest('/stop', { run_id: localBbgRun.run_id });
      paintLocalCapture(stopped);
      if (!['countdown', 'running', 'stopping'].includes(stopped.state)) {
        clearTimeout(localBbgPolling);
        localBbgPolling = null;
        setBbgMethodBusy('capture', false);
      } else if (!localBbgPolling && !localBbgPollInFlight) pollLocalCapture();
    }
    catch (error) { $('#bbgLocalCaptureStatus').textContent = (globalThis.RFQUI?.errorMessage(error) || error.message) + ' Press Esc on the Bloomberg desktop to stop.'; }
  });
  $('#reviewBbgCaptureBtn')?.addEventListener('click', reviewLocalCapture);
}

async function localCaptureRequest(action, body) {
  const response = await window.fetch('/api/bbg-capture' + action, {
    method: body ? 'POST' : 'GET',
    headers: { 'X-RFQ-Capture': '1', ...(body ? { 'Content-Type': 'application/json' } : {}) },
    ...(body ? { body: JSON.stringify(body) } : {})
  });
  const data = await response.json();
  if (!response.ok || data.error) throw new Error(data.error || 'Capture request failed.');
  return data;
}

function paintLocalCapture(run) {
  const active = ['countdown', 'running', 'stopping'].includes(run.state);
  $('#stopBbgCaptureBtn').disabled = !active;
  $('#runBbgCaptureBtn').disabled = active || !$('#bbgDesktopConfirmed').checked;
  $('#bbgCaptureProgress').hidden = !active && run.state !== 'completed';
  $('#bbgCaptureProgress').max = Math.max(1, run.total || 1);
  $('#bbgCaptureProgress').value = run.completed || 0;
  $('#reviewBbgCaptureBtn').hidden = run.state !== 'completed';
  $('#bbgLocalCaptureStatus').textContent = RFQBloombergCapturePanel.captureStatus(run);
}

async function pollLocalCapture() {
  if (!localBbgRun || localBbgPollInFlight) return;
  localBbgPollInFlight = true;
  localBbgPolling = true;
  let active = true;
  try {
    const data = await localCaptureRequest('');
    const run = data.capture;
    if (run.run_id !== localBbgRun?.run_id) {
      active = false;
      throw new Error('Capture changed or the server restarted. Existing benchmarks are unchanged.');
    }
    paintLocalCapture(run);
    active = ['countdown', 'running', 'stopping'].includes(run.state);
    if (active) return;
    localBbgPolling = null;
    if (run.state === 'completed') await reviewLocalCapture();
    setBbgMethodBusy('capture', false);
  } catch (error) {
    $('#bbgLocalCaptureStatus').textContent = (globalThis.RFQUI?.errorMessage(error) || error.message) + (active ? ' Retrying status. Stop capture or press Esc if needed.' : ' No values saved.');
    $('#stopBbgCaptureBtn').disabled = !active;
  } finally {
    localBbgPollInFlight = false;
    localBbgPolling = active ? setTimeout(pollLocalCapture, 1000) : null;
    if (!active) setBbgMethodBusy('capture', false);
  }
}

async function reviewLocalCapture() {
  if (!localBbgRun) return;
  const { context, tableVersion } = localBbgRun;
  const button = $('#reviewBbgCaptureBtn');
  button.disabled = true;
  try {
    if (tableVersion !== bbgTableVersion || !BloombergReview.sameContext(context, bbgCurrentContext())) {
      throw new Error('RFQ or benchmark draft changed during capture. Result was not applied; run a fresh capture for the selected RFQ.');
    }
    const data = await localCaptureRequest('/preview', { ...context, run_id: localBbgRun.run_id });
    if (tableVersion !== bbgTableVersion || !BloombergReview.sameContext(context, bbgCurrentContext())) {
      throw new Error('RFQ changed while loading capture. Result was not applied.');
    }
    bbgPreview = { ...data, context, tableVersion };
    renderBbgPreview();
    $('#bbgLocalCaptureStatus').textContent = 'Values loaded into review. Check every row, apply to draft, then Save Benchmark.';
  } catch (error) { $('#bbgLocalCaptureStatus').textContent = globalThis.RFQUI?.errorMessage(error) || error.message; }
  finally { button.disabled = false; }
}

function calcLatency(rfqTStr, rfqAStr) {
  if (!rfqTStr || !rfqAStr) return '—';
  try {
    const day = state.session?.date;
    const sent = RFQDates.responseInstant(rfqTStr, day, '');
    const arrival = RFQDates.responseInstant(rfqAStr, day, rfqTStr);
    if (!sent || !arrival) return '—';
    const seconds = (arrival.getTime() - sent.getTime()) / 1000;
    if (!Number.isFinite(seconds) || seconds < 0) return '—';
    const diff = Math.floor(seconds);

    const mins = Math.floor(diff / 60);
    const secs = diff % 60;
    if (mins >= 60) {
      const hrs = Math.floor(mins / 60);
      const rm = mins % 60;
      return `+${hrs}h ${rm}m`;
    }
    return `+${mins}m ${secs}s`;
  } catch (e) {
    return '—';
  }
}

// ================================================================
// Parser Tab (CP Quotes)
// ================================================================
async function handleParse() {
  if (state.session?.structure_schema_version === 2) {
    return handleExactParse();
  }
  const cpName = cpSelect.value;
  const rawText = pasteArea.value.trim();
  if (!cpName || !rawText) return;

  const rawRfqA = timestampInputValue(rfqAInput, rfqADateInput);

  parseBtn.classList.add('loading');
  parseBtn.disabled = true;

  try {
    const res = await rfqFetch('/api/parse', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        cp_name: cpName,
        raw_text: rawText,
        rfq_a: rawRfqA,
      }),
    });

    const data = await res.json();
    if (!res.ok || data.error) {
      throw new Error(data.detail || data.error || `Parse API failed (${res.status})`);
    }

    state.currentParseResult = {
      ...data,
      quotes: Array.isArray(data.quotes) ? data.quotes : [],
      rfq_a: rawRfqA,
      // Kept locally for audit/display. The server owns the immutable parse draft.
      raw_text: data.raw_text ?? rawText,
      _clientSessionId: state.session.session_id || '',
    };
    state.modifiedFields.clear();
    renderParseResults(state.currentParseResult);

    const assessment = assessApprovalReadiness();
    const toastType = assessment.status === 'blocked'
      ? 'error'
      : assessment.status === 'review'
        ? 'warning'
        : 'success';
    showToast(
      `Parsed ${state.currentParseResult.quotes.length}/${assessment.expected} quotes for ${data.cp_name}`,
      toastType,
    );

  } catch (e) {
    showToast('Parse error: ' + e.message, 'error');
  } finally {
    parseBtn.classList.remove('loading');
    parseBtn.disabled = false;
  }
}

function showExactReviewPanel() {
  if (planningParserBanner) planningParserBanner.style.display = 'none';
  emptyState.style.display = 'none';
  statsRow.style.display = 'none';
  tableContainer.style.display = 'none';
  approveGroup.style.display = 'none';
  errorsPanel.classList.remove('visible');
}

async function handleExactParse(manual = false) {
  if (state.isViewer || !cpSelect.value || (!manual && !pasteArea.value.trim())) return;
  const serial = ++exactParseRequest;
  const session = state.session;
  const cp = cpSelect.value;
  const rfqA = timestampInputValue(rfqAInput, rfqADateInput);
  const binding = {...revisionTokens};
  parseBtn.disabled = true;
  parseBtn.classList.add('loading');
  if (manualQuotesBtn) manualQuotesBtn.disabled = true;
  try {
    const res = await rfqFetch('/api/parse', {method: 'POST', headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({...binding, cp_name: cp, entry_mode: manual ? 'manual' : 'parsed', raw_text: manual ? '' : pasteArea.value,
        rfq_a: rfqA})});
    const data = await res.json();
    if (serial !== exactParseRequest || state.session.session_id !== session.session_id || cpSelect.value !== cp) return;
    if (!res.ok || data.error) throw new Error(data.error || 'Could not parse this response');
    state.currentParseResult = data;
    showExactReviewPanel();
    RFQFlexibleQuotes.render(data, {session, readOnly: Boolean(state.isViewer),
      latency: calcLatency(session.rfq_t, data.rfq_a), approve: async payload => {
      if (state.session.session_id !== session.session_id || cpSelect.value !== cp) throw new Error('RFQ or counterparty changed. Start the review again.');
      const response = await rfqFetch('/api/approve', {method: 'POST', headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({...data.revision_tokens, ...payload, rfq_a: rfqA})});
      const saved = await response.json();
      if (!response.ok || saved.error) throw new Error(saved.error || 'Approval failed');
      if (state.session.session_id !== session.session_id) return;
      state.approvedCPs[saved.cp_name] = saved.response;
      state.currentParseResult = null;
      renderApprovedSidebar();
      handleLoadApprovedCP(saved.cp_name);
      state.lastSummaryData = null;
      state.analyticsData = null;
      await loadSessionList();
      window.dispatchEvent(new CustomEvent('rfq:session-updated', { detail: { source: 'flexible-quotes', cp_name: saved.cp_name } }));
      showToast(`Saved ${saved.response.quotes.length}/${session.requested_structures.length} quotes for ${saved.cp_name}`, 'success');
    }});
  } catch (err) {
    if (serial === exactParseRequest) showToast(err.message, 'error');
  } finally {
    parseBtn.classList.remove('loading');
    parseBtn.disabled = state.isViewer || !(cpSelect.value && pasteArea.value.trim());
    if (manualQuotesBtn) manualQuotesBtn.disabled = state.isViewer || !cpSelect.value;
  }
}

function quoteIsSynthetic(quote) {
  return Boolean(
    quote?.is_synthetic
    || String(quote?.quote_type || '').toLowerCase().startsWith('avg')
    || String(quote?.quote_type || '').toLowerCase().includes('synthetic')
  );
}

function quoteIsDerived(quote) {
  return Boolean(
    quote
    && !quoteIsSynthetic(quote)
    && String(quote.strike_source || 'explicit') !== 'explicit'
  );
}

function indexCurrentQuotes(data) {
  state.currentQuoteById = new Map();
  const occurrences = new Map();

  (data.quotes || []).forEach((quote, sourceIndex) => {
    const suppliedId = quote.quote_id ?? quote.source_quote_id ?? quote.id;
    const naturalKey = `${quote.tenor || 'unknown'}|${quote.band || 'unknown'}`;
    const baseId = suppliedId !== undefined && suppliedId !== null && String(suppliedId) !== ''
      ? `server:${String(suppliedId)}`
      : `quote:${naturalKey}`;
    const occurrence = occurrences.get(baseId) || 0;
    occurrences.set(baseId, occurrence + 1);

    let clientId = quote._clientQuoteId || `${baseId}:${occurrence}`;
    while (state.currentQuoteById.has(clientId)) {
      clientId = `${baseId}:${sourceIndex}:${occurrence}`;
    }

    try {
      Object.defineProperty(quote, '_clientQuoteId', {
        value: clientId,
        writable: true,
        configurable: true,
        enumerable: false,
      });
    } catch (_) {
      quote._clientQuoteId = clientId;
    }
    state.currentQuoteById.set(clientId, quote);
  });
}

function assessApprovalReadiness() {
  const result = state.currentParseResult;
  const quotes = Array.isArray(result?.quotes) ? result.quotes : [];
  const expected = Math.max(
    1,
    Number(result?.expected_count)
    || Number(state.session.expected_quote_count)
    || getSessionPairs().length
    || 1,
  );
  const blockedReasons = [];
  const reviewReasons = [];

  if (!result || quotes.length === 0) {
    blockedReasons.push('No valid quotes are available to approve.');
  }

  const activePairs = new Set(getSessionPairs().map(pair => `${pair.tenor}|${pair.band}`));
  const seenKeys = new Set();
  const invalidKeys = [];
  const unexpectedKeys = [];
  const duplicateKeys = [];

  quotes.forEach((quote) => {
    const tenor = String(quote?.tenor || '');
    const band = String(quote?.band || '');
    const key = `${tenor || '?'}|${band || '?'}`;
    const atm = Number(quote?.atm_strike);
    const lower = Number(quote?.lower_strike);
    const premium = Number(quote?.premium);
    const swap = Number(quote?.swap_ref);

    if (seenKeys.has(key)) duplicateKeys.push(key);
    seenKeys.add(key);

    if (activePairs.size && !activePairs.has(key)) {
      unexpectedKeys.push(key);
    }

    const numericFieldsAreValid = [atm, lower, premium, swap].every(Number.isFinite);
    const strikesAreValid = numericFieldsAreValid && atm > 0 && lower > 0;
    const priceFieldsAreValid = numericFieldsAreValid && premium > 0 && swap > 0;
    if (!strikesAreValid || !priceFieldsAreValid) invalidKeys.push(key);
  });

  if (invalidKeys.length) {
    blockedReasons.push(`${invalidKeys.length} quote(s) have missing or non-numeric values: ${[...new Set(invalidKeys)].join(', ')}.`);
    if (quotes.some(q => q.atm_strike == null || q.lower_strike == null)) {
      blockedReasons.push('CP upper/lower strikes are missing. Workbook premiums and swap references do not establish CP strikes. Paste the original CP response with its strike pairs and parse again; you can replace the saved response without deleting it first.');
    }
  }
  if (unexpectedKeys.length) {
    blockedReasons.push(`Quotes outside the active tenor/band configuration: ${[...new Set(unexpectedKeys)].join(', ')}.`);
  }
  if (duplicateKeys.length) {
    blockedReasons.push(`Duplicate tenor/band quote keys: ${[...new Set(duplicateKeys)].join(', ')}.`);
  }

  const parsedSessionId = String(result?._clientSessionId || result?.rfq_id || result?.session_id || '');
  const activeSessionId = String(state.session.session_id || '');
  if (parsedSessionId && activeSessionId && parsedSessionId !== activeSessionId) {
    blockedReasons.push('The RFQ date changed after parsing. Parse the response again for the active RFQ.');
  }

  if (quotes.length > 0 && quotes.length < expected) {
    reviewReasons.push(`Partial quotes: ${quotes.length} of ${expected} present.`);
  }

  const syntheticCount = quotes.filter(quoteIsSynthetic).length;
  if (syntheticCount) {
    reviewReasons.push(`${syntheticCount} synthetic/averaged quote(s) require review acknowledgement.`);
  }

  const derivedCount = quotes.filter(quoteIsDerived).length;
  if (derivedCount) {
    reviewReasons.push(`${derivedCount} quote(s) use derived strike values and require review acknowledgement.`);
  }

  const warnings = Array.isArray(result?.parse_errors)
    ? result.parse_errors.filter(message => String(message || '').trim())
    : [];
  if (warnings.length) {
    reviewReasons.push(`${warnings.length} parser warning(s) are shown above.`);
  }

  const confidence = Number(result?.confidence);
  if (!Number.isFinite(confidence) || confidence < 0.8) {
    reviewReasons.push(`Parser confidence is ${Number.isFinite(confidence) ? Math.round(confidence * 100) : 0}%, below the 80% auto-ready threshold.`);
  }
  if (state.modifiedFields.size) {
    reviewReasons.push(`${state.modifiedFields.size} field edit(s) require confirmation.`);
  }

  const isApprovedWithoutEdits = Boolean(result?.is_approved && state.modifiedFields.size === 0);
  const status = blockedReasons.length
    ? 'blocked'
    : isApprovedWithoutEdits
      ? 'approved'
      : reviewReasons.length
        ? 'review'
        : 'ready';

  return {
    status,
    expected,
    blockedReasons,
    reviewReasons,
    syntheticCount,
    derivedCount,
  };
}

function updateApprovalGate() {
  if (!state.currentParseResult || !approvalStatus || !approveBtn) return;

  const assessment = assessApprovalReadiness();
  const reasons = assessment.status === 'blocked'
    ? assessment.blockedReasons
    : assessment.status === 'approved'
      ? ['Saved in this RFQ.']
      : assessment.status === 'review'
        ? assessment.reviewReasons
        : [`All ${state.currentParseResult.quotes.length} direct quotes passed the client review checks.`];

  const statusClass = assessment.status === 'approved' ? 'is-ready' : `is-${assessment.status}`;
  approvalStatus.className = `approval-status ${statusClass}`;
  approvalStatusTitle.textContent = assessment.status === 'blocked'
    ? 'Approval blocked'
    : assessment.status === 'approved'
      ? 'Quotes saved'
      : assessment.status === 'review'
        ? (approvalAcknowledge?.checked ? 'Review required — acknowledged' : 'Review required')
        : 'Ready to approve';
  approvalStatusReasons.innerHTML = reasons.map(reason => `<li>${escHtml(reason)}</li>`).join('');

  if (statReviewStatus) {
    statReviewStatus.className = `review-badge ${assessment.status === 'approved' || assessment.status === 'ready' ? 'ready' : assessment.status}`;
    statReviewStatus.textContent = assessment.status === 'blocked'
      ? 'Blocked'
      : assessment.status === 'approved'
        ? 'Approved'
        : assessment.status === 'review'
          ? 'Review Required'
          : 'Ready';
  }
  if (statReviewSub) {
    statReviewSub.textContent = assessment.status === 'blocked'
      ? `${assessment.blockedReasons.length} blocking issue(s)`
      : assessment.status === 'approved'
        ? 'Saved in active RFQ'
        : assessment.status === 'review'
          ? (approvalAcknowledge?.checked ? 'Acknowledged' : `${assessment.reviewReasons.length} item(s) to verify`)
          : 'Safe to approve';
  }

  const needsAcknowledgement = assessment.status === 'review';
  if (approvalAcknowledgeWrap) approvalAcknowledgeWrap.hidden = !needsAcknowledgement;
  if (approvalAcknowledge) approvalAcknowledge.disabled = !needsAcknowledgement;

  const enabled = assessment.status === 'ready'
    || assessment.status === 'approved'
    || (needsAcknowledgement && Boolean(approvalAcknowledge?.checked));
  approveBtn.disabled = !enabled;
  approveBtn.setAttribute('aria-disabled', enabled ? 'false' : 'true');
  approveBtn.textContent = assessment.status === 'approved'
    ? 'Save and re-approve'
    : 'Approve and save';
  approveBtn.title = assessment.status === 'blocked'
    ? 'Resolve invalid quote data before approval.'
    : assessment.status === 'approved'
      ? 'Quotes are already approved. Edit values to update and re-save.'
      : needsAcknowledgement && !approvalAcknowledge?.checked
        ? 'Acknowledge the review items before approval.'
        : '';
}

function renderParseResults(data) {
  indexCurrentQuotes(data);
  if (approvalAcknowledge) approvalAcknowledge.checked = false;

  emptyState.style.display = 'none';
  statsRow.style.display = 'grid';
  tableContainer.style.removeProperty('display');
  approveGroup.style.display = 'flex';
  approveCpName.textContent = data.cp_name;

  // Stats Card
  statCP.textContent = data.cp_name;

  const coverage = data.coverage || {};
  const directCount = Number(coverage.direct_count ?? data.quotes.filter(q => !quoteIsSynthetic(q)).length);
  const synthCount = Number(coverage.synthetic_count ?? data.quotes.filter(quoteIsSynthetic).length);
  const derivedCount = Number(coverage.derived_count ?? data.quotes.filter(quoteIsDerived).length);
  const expected = data.expected_count || coverage.expected_count || state.session.expected_quote_count || 8;
  const missingCount = Number(coverage.missing_count ?? Math.max(0, expected - (directCount + synthCount + derivedCount)));

  statQuotes.textContent = `${directCount}/${expected}`;
  statQuotes.className = 'stat-card__value ' +
    (directCount >= expected ? 'green' : (directCount + synthCount + derivedCount) >= expected ? 'amber' : 'red');

  if (statCoverageBreakdown) {
    statCoverageBreakdown.textContent = `Synth: ${synthCount} · Derived: ${derivedCount} · Miss: ${missingCount}`;
  }

  // Turnaround Latency Card
  const arrivalTime = data.rfq_a || timestampInputValue(rfqAInput, rfqADateInput);
  const latencyStr = calcLatency(state.session.rfq_t, arrivalTime);
  statTurnaround.textContent = latencyStr;
  statTurnaround.className = 'stat-card__value green';

  // Parser governance notices. Out-of-scope rows and identical duplicates are
  // useful audit information, but are not parser failures and must not force
  // a review when all active structures are complete.
  const diagnostics = data.diagnostics || {};
  const notices = [];
  (data.parse_errors || []).forEach(message => notices.push({ level: 'warning', text: message }));
  if (Number(diagnostics.duplicate_quote_count || 0) > 0) {
    notices.push({
      level: 'info',
      text: diagnostics.duplicate_notice || `Consolidated ${diagnostics.duplicate_quote_count} identical duplicate quote(s).`,
    });
  }
  if (Number(diagnostics.out_of_scope_count || 0) > 0) {
    const keys = (diagnostics.out_of_scope_quotes || [])
      .map(item => `${item.tenor}|${item.band}`)
      .filter(Boolean);
    const suffix = keys.length ? `: ${[...new Set(keys)].join(', ')}` : '';
    notices.push({
      level: 'info',
      text: `${diagnostics.out_of_scope_count} valid quote(s) outside the active RFQ configuration were excluded${suffix}.`,
    });
  }
  if (notices.length > 0) {
    errorsPanel.classList.add('visible');
    errorsList.innerHTML = notices
      .map(notice => `<li class="parser-notice parser-notice--${notice.level}">${escHtml(notice.text)}</li>`)
      .join('');
  } else {
    errorsPanel.classList.remove('visible');
  }

  // Quote Table
  const qCount = data.quotes.length;
  tableTag.textContent = `${qCount} quotes`;
  quoteTableBody.innerHTML = '';

  const bbgMap = state.session.bbg_benchmarks || {};

  const sortedQuotes = window.RFQStructureSorting.sortStructuresForDisplay(data.quotes);

  sortedQuotes.forEach((q) => {
    const key = `${q.tenor}|${q.band}`;
    const bandClass = window.RFQBandColors.className(q.band);

    // BBG Benchmark value
    const bbgPrem = (bbgMap[key] && bbgMap[key].premium > 0) ? parseFloat(bbgMap[key].premium).toFixed(3) : '—';

    // Delta vs BBG
    let deltaHtml = '<span class="delta-tag delta-zero">—</span>';
    if (bbgMap[key] && bbgMap[key].premium > 0 && q.premium > 0) {
      const diff = q.premium - bbgMap[key].premium;
      const diffStr = (diff >= 0 ? '+' : '') + diff.toFixed(2);
      const diffClass = diff < 0 ? 'delta-neg' : diff > 0 ? 'delta-pos' : 'delta-zero';
      deltaHtml = `<span class="delta-tag ${diffClass}">${diffStr}</span>`;
    }

    const isAvg = quoteIsSynthetic(q);
    const isDerived = quoteIsDerived(q);
    const tenorBadge = isAvg ? ` <span class="badge-avg" title="${escHtml(q.quote_type || 'Auto-averaged from monthly legs')}">Avg</span>` : '';
    const derivedBadge = isDerived
      ? `<span class="badge-avg" style="font-size:11px;" title="${escHtml(q.structure_source || 'Derived strike layout')}">Derived strike</span>`
      : '';
    const quoteTypeBadge = isAvg
      ? `<span class="badge-avg" style="font-size:11px;">Synthetic</span>`
      : `${derivedBadge}<span style="font-size:12px; color:var(--text-muted);">${escHtml(q.quote_type || 'Indic')}</span>`;

    const row = document.createElement('tr');
    const quoteId = q._clientQuoteId;
    row.dataset.quoteId = quoteId;
    row.dataset.tenor = q.tenor;
    row.dataset.band = q.band;
    row.dataset.quoteType = q.quote_type || 'Indic';
    row.dataset.isSynthetic = isAvg ? 'true' : 'false';
    row.dataset.strikeSource = q.strike_source || 'explicit';
    row.innerHTML = `
      <td style="font-weight:500; color:var(--text-primary);">${escHtml(q.tenor)}${tenorBadge}</td>
      <td><span class="band-tag ${bandClass}">${escHtml(q.band)}</span></td>
      <td><input class="editable font-mono" style="color:var(--accent); font-weight:500;" type="number" step="0.001" data-field="premium" value="${escHtml(String(q.premium ?? ''))}"></td>
      <td><input class="editable font-mono" type="number" step="0.001" data-field="swap_ref" value="${escHtml(String(q.swap_ref ?? ''))}"></td>
      <td style="font-family:var(--font-mono); font-size:12px; color:var(--text-secondary);">${bbgPrem}</td>
      <td class="delta-cell">${deltaHtml}</td>
      <td>${quoteTypeBadge}</td>
    `;
    quoteTableBody.appendChild(row);
  });
  window.RFQAtmTableFilters?.mount(quoteTableBody);

  // Attach Edit Listeners
  quoteTableBody.querySelectorAll('.editable').forEach(input => {
    input.addEventListener('input', handleCellEdit);
  });
  updateApprovalGate();
}

function handleCellEdit(e) {
  const input = e.target;
  const field = input.dataset.field;
  const val = parseFloat(input.value);
  const row = input.closest('tr');
  const quoteId = row?.dataset.quoteId || '';

  input.classList.add('modified');
  state.modifiedFields.add(`${quoteId}.${field}`);
  if (state.currentParseResult) {
    state.currentParseResult.is_approved = false;
  }
  if (approvalAcknowledge) approvalAcknowledge.checked = false;

  const quote = state.currentQuoteById.get(quoteId);
  if (quote) {
    quote[field] = Number.isFinite(val) ? val : null;
  }

  // Recalculate delta vs BBG dynamically if premium changed
  if (row) {
    const tenor = row.dataset.tenor;
    const band = row.dataset.band;
    const key = `${tenor}|${band}`;
    const prem = parseFloat(row.querySelector('[data-field="premium"]')?.value || 0);
    const bbgMap = state.session.bbg_benchmarks || {};
    const deltaCell = row.querySelector('.delta-cell');
    if (deltaCell && bbgMap[key] && bbgMap[key].premium > 0 && prem > 0) {
      const diff = prem - bbgMap[key].premium;
      const diffStr = (diff >= 0 ? '+' : '') + diff.toFixed(2);
      const diffClass = diff < 0 ? 'delta-neg' : diff > 0 ? 'delta-pos' : 'delta-zero';
      deltaCell.innerHTML = `<span class="delta-tag ${diffClass}">${diffStr}</span>`;
    }
  }
  updateApprovalGate();
}

async function handleApprove() {
  if (state.session?.structure_schema_version === 2) {
    showToast('This RFQ is in multi-structure planning mode. Quote approval for exact-strike structures is pending Phase 3.', 'warning');
    return;
  }
  if (!state.currentParseResult) return;

  const assessment = assessApprovalReadiness();
  if (assessment.status === 'blocked') {
    showToast('Approval is blocked. Resolve the invalid quote data first.', 'error');
    updateApprovalGate();
    return;
  }
  if (assessment.status === 'review' && !approvalAcknowledge?.checked) {
    showToast('Review and acknowledge the highlighted items before approval.', 'warning');
    updateApprovalGate();
    return;
  }

  const quotes = [];
  quoteTableBody.querySelectorAll('tr').forEach(row => {
    const sourceQuote = state.currentQuoteById.get(row.dataset.quoteId);
    if (!sourceQuote) return;

    const reviewedQuote = {
      tenor: String(sourceQuote.tenor || ''),
      band: String(sourceQuote.band || ''),
      // Swap ref may differ from quoted ATM, so preserve both strikes exactly.
      atm_strike: Number(sourceQuote.atm_strike),
      lower_strike: Number(sourceQuote.lower_strike),
      premium: Number(row.querySelector('[data-field="premium"]')?.value),
      swap_ref: Number(row.querySelector('[data-field="swap_ref"]')?.value),
      quote_type: sourceQuote.quote_type || 'Indic',
      is_synthetic: quoteIsSynthetic(sourceQuote),
      quote_key: sourceQuote.quote_key || `${sourceQuote.tenor}|${sourceQuote.band}`,
    };
    if (sourceQuote.quote_id !== undefined && sourceQuote.quote_id !== null) {
      reviewedQuote.quote_id = sourceQuote.quote_id;
    }
    if (sourceQuote.source_quote_id !== undefined && sourceQuote.source_quote_id !== null) {
      reviewedQuote.source_quote_id = sourceQuote.source_quote_id;
    }
    quotes.push(reviewedQuote);
  });

  const rawRfqA = timestampInputValue(rfqAInput, rfqADateInput);

  const payload = {
    cp_name: state.currentParseResult.cp_name,
    confidence: state.currentParseResult.confidence,
    rfq_a: rawRfqA,
    quotes: quotes,
    modifications: state.modifiedFields.size,
    review_acknowledged: assessment.status === 'review' && Boolean(approvalAcknowledge?.checked),
  };

  // Identify the immutable server-side parse draft. Raw text/provenance remain server-owned.
  ['parse_id', 'rfq_id', 'rfq_revision'].forEach((field) => {
    const value = state.currentParseResult[field];
    if (value !== undefined && value !== null && value !== '') payload[field] = value;
  });

  approveBtn.classList.add('loading');
  approveBtn.disabled = true;
  try {
    const res = await rfqFetch('/api/approve', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    });
    let data = {};
    try {
      data = await res.json();
    } catch (_) {
      data = {};
    }

    if (!res.ok || data.error) {
      const validationDetails = Array.isArray(data.details) && data.details.length
        ? `: ${data.details.join(' · ')}`
        : '';
      const message = `${data.detail || data.error || `Approval API failed (${res.status})`}${validationDetails}`;
      if (res.status === 409) {
        state.currentParseResult._approvalConflict = `Server rejected this stale parse: ${message}. Parse the response again.`;
        updateApprovalGate();
        showToast('RFQ data changed after parsing. Re-parse before approval.', 'error');
        return;
      }
      throw new Error(message);
    }

    // Local state changes only after the server confirms persistence.
    state.approvedCPs[payload.cp_name.toUpperCase()] = payload;
    renderApprovedSidebar();
    await loadSessionList();
    if (data.excel_sync) {
      updateMasterSyncBadge(data.excel_sync);
      if (data.excel_sync.locked) {
        showToast(`${payload.cp_name} saved locally. Excel sync is pending because the workbook is open.`, 'warning');
      } else if (data.excel_sync.success === false) {
        showToast(`${payload.cp_name} saved locally, but Excel sync failed: ${data.excel_sync.message || 'retry from the Excel status badge'}`, 'error');
      } else {
        showToast(`${payload.cp_name} saved locally and synced to Master Excel.`, 'success');
      }
    } else {
      showToast(`${payload.cp_name} saved locally (${quotes.length} quotes). Excel sync status was not returned.`, 'info');
    }
    handleClearParser();
  } catch (e) {
    showToast('Approve error: ' + e.message, 'error');
  } finally {
    approveBtn.classList.remove('loading');
    if (state.currentParseResult) updateApprovalGate();
  }
}

function handleClearParser() {
  exactParseRequest++;
  RFQFlexibleQuotes.reset();
  cpSelect.value = '';
  pasteArea.value = '';
  if (rfqAInput) {
    setArrivalInputs(RFQDates.time(new Date().toISOString()));
    rfqAInput.dataset.userEdited = 'false';
  }
  parseBtn.disabled = true;
  syncCpSelectState();
  state.currentParseResult = null;
  state.currentQuoteById = new Map();
  state.modifiedFields.clear();
  if (approvalAcknowledge) {
    approvalAcknowledge.checked = false;
    approvalAcknowledge.disabled = true;
  }
  if (approvalAcknowledgeWrap) approvalAcknowledgeWrap.hidden = true;

  emptyState.style.display = 'flex';
  statsRow.style.display = 'none';
  tableContainer.style.display = 'none';
  approveGroup.style.display = 'none';
  errorsPanel.classList.remove('visible');
}

function renderApprovedSidebar() {
  const keys = Object.keys(state.approvedCPs);
  approvedSidebarCount.textContent = keys.length;
  const savedCount = $('#savedCounterpartyCount');
  if (savedCount) savedCount.textContent = keys.length;
  const apprText = `${keys.length} CP`;
  approvedBadge.textContent = apprText;
  approvedBadge.closest('.nav-tab')?.setAttribute('title', `Live Comparison (${apprText})`);
  updateCpSelectOptions();

  const shortcuts = $('#savedQuoteShortcuts');
  const emptyTitle = emptyState?.querySelector('.empty-state__title');
  const emptyDesc = emptyState?.querySelector('.empty-state__desc');
  if (shortcuts) {
    shortcuts.replaceChildren();
    if (!keys.length) {
      shortcuts.hidden = true;
      if (emptyTitle) emptyTitle.textContent = 'Ready for a response';
      if (emptyDesc) emptyDesc.innerHTML = 'Select a counterparty, paste their Bloomberg Chat response, and click <strong>Parse Response</strong> (or press <strong>Ctrl+Enter</strong>).';
    } else {
      shortcuts.hidden = false;
      const label = document.createElement('p');
      label.className = 'saved-quote-shortcuts__label';
      label.textContent = 'Saved on this RFQ';
      shortcuts.appendChild(label);
      keys.forEach(cp => {
        const button = document.createElement('button');
        button.type = 'button';
        button.className = 'btn btn-secondary btn-xs';
        button.textContent = cp;
        button.addEventListener('click', () => handleLoadApprovedCP(cp));
        shortcuts.appendChild(button);
      });
      if (emptyTitle) emptyTitle.textContent = 'Saved quotes';
      if (emptyDesc) emptyDesc.textContent = 'Open a counterparty to review, or paste a new response on the left.';
    }
  }

  if (keys.length === 0) {
    historyList.innerHTML = '<div class="empty-hint">No counterparties approved yet for this RFQ.</div>';
    return;
  }

  historyList.innerHTML = '';
  keys.forEach(cp => {
    const item = state.approvedCPs[cp];
    const div = document.createElement('div');
    div.className = 'history-item';
    div.dataset.cp = cp;
    div.classList.toggle('is-selected', cpSelect?.value === cp);
    const storedArrival = item.rfq_a || item.first_quoted_at || '';
    const currentTime = storedArrival ? formatTimeString(RFQDates.time(storedArrival, '')) : '';
    const actualDay = arrivalActualDate(storedArrival, item);

    div.innerHTML = `
      <button type="button" class="history-item__left history-item__open" aria-pressed="${cpSelect?.value === cp}" title="View ${escHtml(cp)} quotes">
        <span class="history-item__cp">${escHtml(cp)}</span>
        <span class="history-item__info">
          ${item.quotes ? item.quotes.length : 0} ${item.quotes?.length === 1 ? 'quote' : 'quotes'}
        </span>
      </button>
      <div class="history-item__time-wrap" title="${escHtml(actualDay ? RFQDates.date(actualDay) + ' MYT' : 'Arrival date unavailable')}">
        <input type="text" class="history-item__time-input font-mono" value="${escHtml(currentTime)}" placeholder="HH:MM:SS" data-cp="${escHtml(cp)}" aria-label="Arrival timestamp for ${escHtml(cp)}">
      </div>
      <button class="history-item__remove" title="Remove ${escHtml(cp)} from RFQ" aria-label="Remove ${escHtml(cp)} from RFQ" data-cp="${escHtml(cp)}">✕</button>
    `;

    // Click left to inspect/load into parser
    div.querySelector('.history-item__left').addEventListener('click', () => {
      handleLoadApprovedCP(cp);
    });

    // Time input direct edit
    const timeInput = div.querySelector('.history-item__time-input');
    timeInput.disabled = Boolean(state.isViewer);
    div.querySelector('.history-item__remove').disabled = Boolean(state.isViewer);
    let lastCommittedTime = currentTime;

    const commitTimeChange = () => {
      const val = timeInput.value.trim();
      if (!val || val === lastCommittedTime) return;
      handleUpdateCPTime(cp, val, timeInput).then(success => {
        if (success) lastCommittedTime = timeInput.value;
      });
    };

    timeInput.addEventListener('keydown', (e) => {
      if (e.key === 'Enter') {
        e.preventDefault();
        timeInput.blur();
      }
    });

    timeInput.addEventListener('blur', commitTimeChange);

    // Click remove button
    div.querySelector('.history-item__remove').addEventListener('click', (e) => {
      e.stopPropagation();
      handleRemoveCP(cp);
    });

    historyList.appendChild(div);
  });
}

async function handleUpdateCPTime(cpName, rawTime, inputEl) {
  if (!cpName) return false;
  const record = state.approvedCPs[cpName.toUpperCase()];
  const raw = String(rawTime || '').trim();
  const explicitDate = /^\d{4}-\d{2}-\d{2}[T ]/.test(raw);
  // A sidebar clock edit keeps the saved arrival day; only an ISO input replaces it.
  const formattedTime = explicitDate
    ? (RFQDates.responseInstant(raw, '', '') ? raw : '')
    : RFQDates.timestamp(raw ? formatTimeString(raw) : '', arrivalActualDate(record?.rfq_a || record?.first_quoted_at, record));
  if (!formattedTime) {
    showToast('Enter a valid arrival date and time.', 'error');
    return false;
  }
  try {
    const res = await rfqFetch('/api/update-cp-time', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        cp_name: cpName,
        rfq_a: formattedTime,
      }),
    });
    const data = await res.json();
    if (!res.ok || data.error) {
      showToast(data.error || 'Failed to update time', 'error');
      if (inputEl && state.approvedCPs[cpName.toUpperCase()]) {
        inputEl.value = RFQDates.time(state.approvedCPs[cpName.toUpperCase()].rfq_a, '');
      }
      return false;
    }

    // Update local state
    const key = cpName.toUpperCase();
    const savedTime = RFQDates.isoDate(data.rfq_a) ? data.rfq_a
      : RFQDates.timestamp(data.rfq_a, RFQDates.isoDate(formattedTime)) || formattedTime;
    if (state.approvedCPs[key]) {
      state.approvedCPs[key].rfq_a = savedTime;
    }
    if (inputEl) {
      inputEl.value = RFQDates.time(savedTime, '');
      inputEl.parentElement.title = RFQDates.date(RFQDates.isoDate(savedTime)) + ' MYT';
    }

    // If active in parser panel, update top input as well
    if (cpSelect && cpSelect.value.toUpperCase() === key && rfqAInput) {
      setArrivalInputs(savedTime);
    }
    if (state.currentParseResult && state.currentParseResult.cp_name.toUpperCase() === key) {
      state.currentParseResult.rfq_a = savedTime;
      if (statTurnaround) {
        statTurnaround.textContent = calcLatency(state.session.rfq_t, savedTime);
      }
    }
    if (state.session?.structure_schema_version === 2 && cpSelect?.value.toUpperCase() === key) {
      handleLoadApprovedCP(cpName);
    }

    showToast(`✓ Updated ${cpName} arrival time to ${data.rfq_a}`, 'success');

    // Refresh live comparison if active
    const summaryTab = $('#summaryTab');
    if (summaryTab && summaryTab.classList.contains('active')) {
      loadSummaryMatrix();
    }
    return true;
  } catch (err) {
    showToast('Failed to update timestamp: ' + err.message, 'error');
    return false;
  }
}

async function handleRemoveCP(cpName) {
  const confirmed = await showConfirmDialog({
    title: 'Remove Counterparty Quote',
    message: `Are you sure you want to remove ${cpName} quotes from the current RFQ?`,
    actionText: 'Remove CP',
    isDanger: true,
  });
  if (!confirmed) return;

  try {
    const res = await rfqFetch('/api/remove-cp', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ cp_name: cpName }),
    });
    const data = await res.json();
    if (!res.ok || data.error) {
      throw new Error(data.detail || data.error || `Removal failed (${res.status}). Refresh the session and retry.`);
    }
    delete state.approvedCPs[cpName.toUpperCase()];
    renderApprovedSidebar();
    await loadSessionList();

    // If currently on summary tab, refresh live comparison
    const summaryTab = $('#summaryTab');
    if (summaryTab && summaryTab.classList.contains('active')) {
      loadSummaryMatrix();
    }

    // If currently parsing this CP, clear view
    if (state.currentParseResult && state.currentParseResult.cp_name.toUpperCase() === cpName.toUpperCase()) {
      handleClearParser();
    }

    showToast(`Removed ${cpName} from RFQ`, 'success');
  } catch (e) {
    showToast(`Failed to remove ${cpName}: ` + e.message, 'error');
  }
}

function handleLoadApprovedCP(cpName) {
  const item = state.approvedCPs[cpName.toUpperCase()];
  if (!item) return;

  // Switch to parser tab
  const parserTab = document.querySelector('.nav-tab[data-tab="parserTab"]');
  if (parserTab) parserTab.click();

  cpSelect.value = cpName;
  syncCpSelectState();
  if (rfqAInput && (item.rfq_a || item.first_quoted_at)) {
    setArrivalInputs(item.rfq_a || item.first_quoted_at, item);
    rfqAInput.dataset.userEdited = 'true';
  }

  if (state.session?.structure_schema_version === 2) {
    exactParseRequest++;
    state.currentParseResult = null;
    showExactReviewPanel();
    RFQFlexibleQuotes.saved(item, state.session, {latency: calcLatency(state.session.rfq_t, item.rfq_a),
      update: state.isViewer ? null : async edits => {
        const res = await rfqFetch('/api/exact-quote-update', {method:'POST',
          headers:{'Content-Type':'application/json'}, body:JSON.stringify({cp_name:cpName, edits})});
        const saved = await res.json();
        if (!res.ok || saved.error) throw new Error(saved.error || 'Quote update failed');
        state.approvedCPs[saved.cp_name] = saved.response;
        renderApprovedSidebar();
        handleLoadApprovedCP(saved.cp_name);
        state.lastSummaryData = null;
        state.analyticsData = null;
        await loadSessionList();
        window.dispatchEvent(new CustomEvent('rfq:session-updated', {detail:{source:'flexible-quotes', cp_name:saved.cp_name}}));
        showToast(`Updated and re-approved ${edits.length} quote(s) for ${saved.cp_name}`, 'success');
      }});
    return;
  }

  state.currentParseResult = {
    cp_name: cpName,
    confidence: item.confidence || 0.95,
    rfq_a: item.rfq_a,
    quotes: item.quotes || [],
    parse_errors: [],
    expected_count: state.session.expected_quote_count,
    is_complete: (item.quotes || []).length >= state.session.expected_quote_count,
    is_approved: true,
    review_acknowledged: true,
    parse_id: item.parse_id,
    rfq_id: item.rfq_id,
    rfq_revision: item.rfq_revision,
    _clientSessionId: state.session.session_id || '',
  };
  state.currentParseResult._approvalConflict = 'This response is already approved. Parse the response again before saving a new approval.';
  state.modifiedFields.clear();
  renderParseResults(state.currentParseResult);
  showToast(`Loaded saved quotes for ${cpName}`, 'success');
}

// ================================================================
// Summary & Comparison Matrix Tab
// ================================================================
let summaryRequestSequence = 0;
let monthlyRequestSequence = 0;
window.addEventListener('rfq-analysis-beforechange', event => {
  if (state.insightDirtyCPs.size) {
    event.preventDefault();
    showToast('Save your unsaved FO Insight ratings before changing the CP filter.', 'info');
  }
});
window.addEventListener('rfq-analysis-change', () => {
  state.lastSummaryData = null;
  invalidateCumulativeReport();
  state.analyticsData = null;
  loadSummaryMatrix();
  if ($('#analyticsTab')?.classList.contains('active')) renderAnalyticsDashboard();
});
window.addEventListener('rfq:session-updated', () => {
  state.lastSummaryData = null;
  invalidateCumulativeReport();
  state.analyticsData = null;
  if ($('#summaryTab')?.classList.contains('active')) loadSummaryMatrix();
  if ($('#analyticsTab')?.classList.contains('active')) renderAnalyticsDashboard();
});

async function loadSummaryMatrix() {
  const sequence = ++summaryRequestSequence;
  const scopeVersion = window.RFQAnalysisScope?.revision();
  const sessionId = state.session.session_id;
  const isCurrent = () => sequence === summaryRequestSequence && sessionId === state.session.session_id && scopeVersion === window.RFQAnalysisScope?.revision();
  $('#summaryTab')?.classList.add('analysis-pending');
  $('#summaryTab')?.classList.remove('analysis-error');
  try {
    const detailRequest = sessionId
      ? rfqFetch(`/api/insight-ratings?session_id=${encodeURIComponent(sessionId)}`)
      : Promise.resolve(null);
    const [res, detailRes] = await Promise.all([rfqFetch(window.RFQAnalysisScope?.url('/api/summary') || '/api/summary'), detailRequest]);
    const data = await res.json();
    const detail = detailRes?.ok ? await detailRes.json() : null;
    if (!isCurrent()) return;
    if (!res.ok || data.error) {
      throw new Error(data.detail || data.error || `Summary API failed (${res.status})`);
    }
    if (detail) {
      state.insightRatings = detail.ratings || {};
    }
    state.insightDirtyCPs.clear();
    if (insightRationaleInput) insightRationaleInput.value = '';
    if (insightSaveStatus) insightSaveStatus.textContent = 'No unsaved changes';
    state.analyticsData = data;
    window.RFQAnalysisScope?.learn(data.analysis_scope, 'summary');
    renderSummaryDashboard(data);
    state.summaryLoadedFor = `${sessionId || ''}|${scopeVersion || 0}`;
  } catch (e) {
    if (!isCurrent()) return;
    $('#summaryTab')?.classList.add('analysis-error');
    showToast('Failed to load summary matrix: ' + e.message, 'error');
  } finally {
    if (isCurrent()) $('#summaryTab')?.classList.remove('analysis-pending');
  }
}

function metricSortLabel(mode) {
  return {
    overall: 'Final weighted rank',
    wins: 'Best Quote Won',
    bbg: 'Competitiveness vs Bloomberg Benchmark',
    best: 'Competitiveness vs Best Quote',
    responsiveness: 'Responsiveness',
    coverage: 'Quote coverage',
  }[mode] || 'Final weighted rank';
}

const { sortByMetric, rankByMetric, sortByDimension, rankByDimension, quoteWeightedAverage } = window.RFQRanking;

function nullableNumber(value) {
  return value === null || value === undefined || value === '-' ? Number.POSITIVE_INFINITY : Number(value);
}
function formatMinutesAsTime(value) {
  if (value === null || value === undefined || !Number.isFinite(Number(value))) return '—';
  const totalSeconds = Math.max(0, Math.round(Number(value) * 60));
  const hours = Math.floor(totalSeconds / 3600);
  const minutes = Math.floor((totalSeconds % 3600) / 60);
  const seconds = totalSeconds % 60;
  return `${String(hours).padStart(2, '0')}:${String(minutes).padStart(2, '0')}:${String(seconds).padStart(2, '0')}`;
}

function roundHalfUp(val, digits = 2) {
  if (val === null || val === undefined || val === '') return null;
  const num = Number(val);
  if (!Number.isFinite(num)) return null;
  const sign = num < 0 ? -1 : 1;
  const factor = Math.pow(10, digits);
  const rounded = Math.round((Math.abs(num) + 1e-12) * factor) / factor;
  return sign * rounded;
}

function formatCumulativeDelta(value, missing = '—') {
  const rounded = roundHalfUp(value, 2);
  if (rounded === null) return missing;
  return `${rounded > 0 ? '+' : ''}${rounded.toFixed(2)}`;
}

function formatActualNumber(value) {
  if (value === null || value === undefined || value === '') return '-';
  const raw = String(value).trim();
  const num = Number(raw);
  if (!raw || !Number.isFinite(num)) return '-';
  if (!/[eE]/.test(raw)) {
    const parts = raw.split('.');
    if (parts.length <= 1) return raw;
    if (parts[1].length <= 6) return raw;
  }
  const cleaned = Math.round(num * 1000000) / 1000000;
  return String(cleaned);
}

function getPanelSummaries(rawSummaries, totalStructures = 0) {
  return [...(rawSummaries || [])];
}

// Compatibility name retained for browser extensions and older UI tests. The
// function is no longer a fifteen-CP padding operation.
function getCanonical15Summaries(rawSummaries, totalStructures = 0) {
  return getPanelSummaries(rawSummaries, totalStructures);
}

function renderInsightScoreTable(data, isGroupedMode = true) {
  if (!insightScoreContainer || !insightHead || !insightBody) return;
  const rawSummaries = data.cp_summaries || [];
  if (rawSummaries.length === 0 && (!data.approved_cps || Object.keys(data.approved_cps).length === 0)) {
    insightScoreContainer.style.display = 'none';
    return;
  }
  insightScoreContainer.style.display = 'block';

  const allSummaries = getPanelSummaries(rawSummaries);

  // Group by ISDA first to match Image 2
  const isdaList = allSummaries.filter(c => c.isda_category === 'ISDA');
  const nonIsdaList = allSummaries.filter(c => c.isda_category !== 'ISDA');
  const orderedList = isGroupedMode ? [...isdaList, ...nonIsdaList] : allSummaries;

  // Thead Row 1: Category Group Headers (when grouped)
  let headHtml = '';
  if (isGroupedMode) {
    headHtml += '<tr><th colspan="2" class="insight-metric-col group-header-metric" style="text-align:left;">Classification</th>';
    if (isdaList.length > 0) {
      headHtml += `<th colspan="${isdaList.length}" class="group-header-isda" style="text-align:center;">ISDA CP</th>`;
    }
    if (nonIsdaList.length > 0) {
      headHtml += `<th colspan="${nonIsdaList.length}" class="group-header-nonisda" style="text-align:center;">NON-ISDA CP</th>`;
    }
    headHtml += '</tr>';
  }

  // Thead Row 2: CP Names
  headHtml += '<tr><th colspan="2" class="insight-metric-col" style="text-align:left;">Counterparty</th>';
  orderedList.forEach(cp => {
    const classification = classificationMeta(cp.isda_category);
    const boundaryClass = isGroupedMode && (cp === nonIsdaList[0] ? ' isda-group-boundary' : '') || '';
    const badgeHtml = !isGroupedMode
      ? `<div style="margin-top:3px;"><span class="${classification.className}">${classification.label}</span></div>`
      : '';
    headHtml += `
      <th class="insight-cp-col${boundaryClass}" style="text-align:center;">
        <div class="cp-header-name">${escHtml(cp.cp_name)}</div>
        ${badgeHtml}
      </th>
    `;
  });
  headHtml += '</tr>';
  insightHead.innerHTML = headHtml;

  // Tbody: Insight Score inputs
  let bodyHtml = '<tr><td colspan="2" class="insight-metric-col" style="text-align:left;"><div style="font-weight:500; font-size:12px; color:var(--text-primary);">Insight Score</div><div style="font-size:10px; color:var(--text-muted); font-weight:500;">Pillar 5 · 10% Wt</div></td>';
  orderedList.forEach(cp => {
    const val = (cp.insight_score !== null && cp.insight_score !== undefined) ? cp.insight_score : '';
    const sourceType = state.insightRatings[cp.cp_name]?.source_type || 'not-set';
    const boundaryClass = isGroupedMode && (cp === nonIsdaList[0] ? ' isda-group-boundary' : '') || '';
    bodyHtml += `
      <td class="insight-cp-col${boundaryClass}" style="text-align:center;">
        <input type="number" step="any" class="insight-input"
               data-cp="${escHtml(cp.cp_name)}"
               data-source-type="${escHtml(sourceType)}"
               value="${escHtml(String(val))}"
               placeholder="—"
               title="Market Insight score for ${escHtml(cp.cp_name)}; higher is better"
               aria-label="Market Insight score for ${escHtml(cp.cp_name)}; higher is better; source ${escHtml(sourceType)}">
      </td>
    `;
  });
  bodyHtml += '</tr>';

  insightBody.innerHTML = bodyHtml;

  // Event handlers
  insightBody.querySelectorAll('.insight-input').forEach(input => {
    input.addEventListener('input', () => {
      state.insightDirtyCPs.add(input.dataset.cp);
      input.classList.add('is-dirty');
      if (insightSaveStatus) {
        const count = state.insightDirtyCPs.size;
        insightSaveStatus.textContent = `${count} unsaved change${count === 1 ? '' : 's'}`;
        insightSaveStatus.className = 'insight-save-status is-dirty';
      }
    });
  });
}

async function saveInsightScoresNow() {
  if (!insightBody) return;
  const inputs = insightBody.querySelectorAll('.insight-input');
  const ratings = {};
  const rationale = insightRationaleInput?.value.trim() || '';
  let invalidCp = '';
  let inheritedCpMissingRationale = '';
  inputs.forEach(input => {
    const cp = input.dataset.cp;
    if (!state.insightDirtyCPs.has(cp)) return;
    const val = input.value.trim();
    const numericValue = Number(val);
    if (val === '' || !Number.isFinite(numericValue)) {
      invalidCp ||= cp;
      return;
    }
    const existing = state.insightRatings[cp] || {};
    if (existing.source_type === 'inherited' && !rationale) {
      inheritedCpMissingRationale ||= cp;
      return;
    }
    ratings[cp] = {
      score: numericValue,
      rationale: rationale || existing.rationale || '',
    };
  });

  if (state.insightDirtyCPs.size === 0) {
    if (insightSaveStatus) {
      insightSaveStatus.textContent = 'No changes to save';
      insightSaveStatus.className = 'insight-save-status';
    }
    return;
  }
  if (invalidCp) {
    if (insightSaveStatus) {
      insightSaveStatus.textContent = `${invalidCp}: enter a finite number`;
      insightSaveStatus.className = 'insight-save-status is-error';
    }
    [...inputs].find(input => input.dataset.cp === invalidCp)?.focus();
    return;
  }
  if (inheritedCpMissingRationale) {
    if (insightSaveStatus) {
      insightSaveStatus.textContent = `${inheritedCpMissingRationale}: rationale required`;
      insightSaveStatus.className = 'insight-save-status is-error';
    }
    insightRationaleInput?.focus();
    return;
  }

  if (insightSaveStatus) {
    insightSaveStatus.textContent = 'Saving...';
    insightSaveStatus.className = 'insight-save-status is-saving';
  }
  if (btnSaveInsight) btnSaveInsight.disabled = true;
  try {
    const sessionId = (state.lastSummaryData && state.lastSummaryData.session && state.lastSummaryData.session.session_id) || state.currentSessionId || '';
    const res = await rfqFetch('/api/insight-ratings', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        session_id: sessionId,
        ratings: ratings,
        rated_by: 'user'
      })
    });
    const result = await res.json();
    if (!res.ok || result.error) {
      throw new Error(result.error || `Save failed (${res.status})`);
    }
    state.insightRatings = result.ratings || state.insightRatings;
    state.insightDirtyCPs.clear();
    inputs.forEach(input => input.classList.remove('is-dirty'));
    if (insightRationaleInput) insightRationaleInput.value = '';
    if (insightSaveStatus) {
      insightSaveStatus.textContent = '✓ Saved';
      insightSaveStatus.className = 'insight-save-status is-saved';
    }
    await loadSummaryMatrix();
  } catch (err) {
    if (insightSaveStatus) {
      insightSaveStatus.textContent = '⚠️ Save failed';
      insightSaveStatus.className = 'insight-save-status is-error';
    }
    showToast('Failed to save insight scores: ' + err.message, 'error');
  } finally {
    if (btnSaveInsight) btnSaveInsight.disabled = false;
  }
}

function comparisonColumns(table, count, withWeight, compactName) {
  if (!table) return;
  table.querySelector('colgroup')?.remove();
  const values = '<col class="cp-value-col">'.repeat(Math.max(0, count));
  const weight = withWeight ? '<col class="weight-col">' : '';
  const name = compactName ? 'metric-name-col metric-name-col--compact' : 'metric-name-col';
  table.insertAdjacentHTML('afterbegin', `<colgroup><col class="${name}">${weight}${values}</colgroup>`);
}

function renderDailyScoringTable(data, summaries, isGroupedMode = false, firstNonIsdaIndex = -1) {
  if (!dailyScoringHead || !dailyScoringBody) return;
  if (!dailyScoringContainer) return;

  if (summaries.length === 0) {
    dailyScoringContainer.style.display = 'none';
    return;
  }
  dailyScoringContainer.style.display = 'block';

  // Thead Row 1: Category Group Headers (when grouped)
  let headHtml = '';
  if (isGroupedMode) {
    headHtml += '<tr><th colspan="2" style="background:var(--bg-card); border-bottom:none;"></th>';
    const isdaCount = summaries.filter(r => r.isda_category === 'ISDA').length;
    const nonIsdaCount = summaries.filter(r => r.isda_category !== 'ISDA').length;
    if (isdaCount > 0) headHtml += `<th colspan="${isdaCount}" class="group-header-isda" style="text-align:center;">ISDA CP</th>`;
    if (nonIsdaCount > 0) headHtml += `<th colspan="${nonIsdaCount}" class="group-header-nonisda" style="text-align:center;">NON-ISDA CP</th>`;
    headHtml += '</tr>';
  }

  // Header Row 2: Columns
  headHtml += '<tr><th class="metric-col-head" style="text-align:left;">PERFORMANCE METRIC</th><th class="weight-column" style="text-align:center;">Wt%</th>';
  summaries.forEach((cp, idx) => {
    const classification = classificationMeta(cp.isda_category);
    const boundaryClass = (isGroupedMode && idx === firstNonIsdaIndex) ? ' isda-group-boundary' : '';
    const badgeHtml = !isGroupedMode
      ? `<div style="margin-top:3px;"><span class="${classification.className}">${classification.label}</span></div>`
      : '';
    headHtml += `
      <th class="${boundaryClass}" style="text-align:center;">
        <div class="cp-header-name">${escHtml(cp.cp_name)}</div>
        ${badgeHtml}
      </th>
    `;
  });
  headHtml += '</tr>';
  dailyScoringHead.innerHTML = headHtml;
  comparisonColumns(dailyScoringHead.closest('table'), summaries.length, true);

  // 5-Pillar Rows (Matching Image 2 exactly with full names)
  let rBbg = '<tr><td class="metric-title" style="text-align:left;">Comp vs Bloomberg Benchmark</td><td class="pillar-weight weight-column" style="text-align:center;">20%</td>';
  let rBest = '<tr><td class="metric-title" style="text-align:left;">Comp vs Best Quote</td><td class="pillar-weight weight-column" style="text-align:center;">20%</td>';
  let rBestQuote = '<tr><td class="metric-title" style="text-align:left;">Best Quote Won</td><td class="pillar-weight weight-column" style="text-align:center;">20%</td>';
  let rResp = '<tr><td class="metric-title" style="text-align:left;">Responsiveness</td><td class="pillar-weight weight-column" style="text-align:center;">30%</td>';
  let rInsight = '<tr><td class="metric-title" style="text-align:left;">Market Insight</td><td class="pillar-weight weight-column" style="text-align:center;">10%</td>';
  let rTotal = '<tr class="total-row"><td class="metric-title" style="text-align:left; font-weight:500; color:var(--text-primary);">TOTAL</td><td class="pillar-weight weight-column" style="text-align:center; color:var(--accent); font-weight:500;">100%</td>';
  let rRank = '<tr class="rank-row"><td class="metric-title" style="text-align:left; font-weight:500; color:var(--text-primary);">RANK</td><td class="weight-column font-mono" style="text-align:center; color:var(--text-muted); font-size:11px;">-</td>';

  summaries.forEach((cp, idx) => {
    const boundaryClass = (isGroupedMode && idx === firstNonIsdaIndex) ? ' isda-group-boundary' : '';
    const rankBbgDisp = (cp.rank_bbg !== '-' && cp.rank_bbg !== undefined && cp.rank_bbg !== null) ? cp.rank_bbg : '-';
    const rankBestDisp = (cp.rank_best !== '-' && cp.rank_best !== undefined && cp.rank_best !== null) ? cp.rank_best : '-';
    const rankQuoteDisp = (cp.rank_best_quotes !== '-' && cp.rank_best_quotes !== undefined && cp.rank_best_quotes !== null)
      ? cp.rank_best_quotes
      : ((cp.rank_wins !== '-' && cp.rank_wins !== undefined && cp.rank_wins !== null) ? cp.rank_wins : '-');
    const rankRespDisp = (cp.rank_resp !== '-' && cp.rank_resp !== undefined && cp.rank_resp !== null) ? cp.rank_resp : '-';
    const rankInsightDisp = (cp.rank_insight !== '-' && cp.rank_insight !== undefined && cp.rank_insight !== null) ? cp.rank_insight : '-';
    const totalDisp = (cp.weighted_score !== '-' && cp.weighted_score !== null && cp.weighted_score !== undefined) ? Number(cp.weighted_score).toFixed(2) : '-';
    const selectedRank = (cp.rank !== '-' && cp.rank !== null && cp.rank !== undefined) ? cp.rank : null;

    rBbg += `<td class="font-mono text-center${boundaryClass}" style="text-align:center; font-weight:500;">${rankBbgDisp}</td>`;
    rBest += `<td class="font-mono text-center${boundaryClass}" style="text-align:center; font-weight:500;">${rankBestDisp}</td>`;
    rBestQuote += `<td class="font-mono text-center${boundaryClass}" style="text-align:center; font-weight:500;">${rankQuoteDisp}</td>`;
    rResp += `<td class="font-mono text-center${boundaryClass}" style="text-align:center; font-weight:500;">${rankRespDisp}</td>`;
    rInsight += `<td class="font-mono text-center${boundaryClass}" style="text-align:center; font-weight:500;">${rankInsightDisp}</td>`;
    rTotal += `<td class="font-mono text-center${boundaryClass}" style="text-align:center; font-weight:500; color:var(--accent); font-size:13px;">${totalDisp}</td>`;
    rRank += `<td class="font-mono text-center ${selectedRank === 1 ? 'rank-1' : ''}${boundaryClass}" style="text-align:center; font-weight:500; font-size:14px;">${selectedRank === null ? '-' : `#${selectedRank}`}</td>`;
  });

  rBbg += '</tr>';
  rBest += '</tr>';
  rBestQuote += '</tr>';
  rResp += '</tr>';
  rInsight += '</tr>';
  rTotal += '</tr>';
  rRank += '</tr>';

  dailyScoringBody.innerHTML = rBbg + rBest + rBestQuote + rResp + rInsight + rTotal + rRank;
}

function renderSummaryDashboard(data, { operationalOnly = false } = {}) {
  state.lastSummaryData = data;
  const isFlexible = data?.structure_schema_version === 2;
  const tabCard = $('#summaryTab .tab-card');
  if (tabCard) tabCard.style.display = 'block';
  if (planningSummaryTableContainer) {
    planningSummaryTableContainer.style.display = 'none';
    planningSummaryTableContainer.innerHTML = '';
  }
  updateSummaryMethodNote(isFlexible);
  $('#summaryTab').classList.toggle('summary-flexible', isFlexible);
  const monthlyButton = $('#btnViewMonthlyCumulative');
  if (monthlyButton) { monthlyButton.disabled = false; monthlyButton.title = ''; }
  if (isFlexible && !monthlyButton?.classList.contains('active')) {
    $('#singleDateViewContainer').style.display = 'block';
    $('#monthlyCumulativeViewContainer').style.display = 'none';
    $('#btnViewSingleDate').classList.add('active');
    monthlyButton?.classList.remove('active');
  }
  const exactControls = $('#exactPriceControls');
  if (exactControls) exactControls.hidden = !isFlexible;
  if (!isFlexible) {
    window.RFQFlexibleComparison?.reset();
    $('#matrixTable')?.classList.remove('exact-price-matrix', 'exact-price-matrix--legs');
  }

  const rawSummaries = data.cp_summaries || [];
  const structures = isFlexible ? data.structures || [] : window.RFQStructureSorting.sortStructuresForDisplay(data.structures || []);
  const totalStructures = structures.length;
  const allSummaries = getPanelSummaries(rawSummaries, totalStructures);
  const currentFilter = state.currentFilter || 'all';

  // ISDA/Non-ISDA switcher controls column ordering (overall rank vs ISDA-first grouping)
  const isGroupedMode = (state.allCpSortMode || 'isda-first') === 'isda-first';

  // Preserve in-progress Insight edits when only the operational sort changes.
  if (!operationalOnly) renderInsightScoreTable(data, isGroupedMode);

  // Update filter pill counts (DOM elements are hidden but counts still tracked)
  const isdaCount = allSummaries.filter(c => c.isda_category === 'ISDA').length;
  const nonIsdaCount = allSummaries.filter(c => c.isda_category !== 'ISDA').length;
  if (countAll) countAll.textContent = allSummaries.length;
  if (countIsda) countIsda.textContent = isdaCount;
  if (countNonIsda) countNonIsda.textContent = nonIsdaCount;

  const weightedSummaries = sortByMetric(allSummaries, 'overall', false);
  const orderedWeightedSummaries = isGroupedMode
    ? [...weightedSummaries.filter(c => c.isda_category === 'ISDA'), ...weightedSummaries.filter(c => c.isda_category !== 'ISDA')]
    : weightedSummaries;
  const firstNonIsdaWeightedIndex = isGroupedMode ? orderedWeightedSummaries.findIndex(c => c.isda_category !== 'ISDA') : -1;

  const filteredSummaries = sortByMetric(allSummaries, state.dailyMetricSortMode, false);
  const orderedFilteredSummaries = isGroupedMode
    ? [...filteredSummaries.filter(c => c.isda_category === 'ISDA'), ...filteredSummaries.filter(c => c.isda_category !== 'ISDA')]
    : filteredSummaries;
  const firstNonIsdaIndex = isGroupedMode ? orderedFilteredSummaries.findIndex(c => c.isda_category !== 'ISDA') : -1;

  if (summaryStatusText) {
    summaryStatusText.textContent = isGroupedMode
      ? 'ISDA banks first, then other categories.'
      : 'Sorted by best overall quote, lowest rank first.';
  }

  if (!operationalOnly) renderDailyScoringTable(data, orderedWeightedSummaries, isGroupedMode, firstNonIsdaWeightedIndex);

  // 1. Render Clean Operational Performance Summary Table (Daily)
  if (perfHead && perfBody) {
    if (orderedFilteredSummaries.length === 0) {
      perfHead.innerHTML = '<tr><th class="metric-col-head" style="text-align:left;">PERFORMANCE METRIC</th><th style="text-align:center;">Status</th></tr>';
      comparisonColumns(perfSummaryTable, 1, false);
      perfBody.innerHTML = '<tr><td class="metric-title" style="text-align:left;">No Data</td><td class="empty-hint" style="text-align:center;">No approved counterparties match the selected filter.</td></tr>';
      perfSummaryTable.classList.remove('perf-summary-table--many-cps');
    } else {
      // Toggle compact styling when many CPs are displayed (e.g. All Counterparties) so all columns fit on screen
      if (orderedFilteredSummaries.length > 8) {
        perfSummaryTable.classList.add('perf-summary-table--many-cps');
      } else {
        perfSummaryTable.classList.remove('perf-summary-table--many-cps');
      }

      const selectedRankByCp = rankByMetric(allSummaries, state.dailyMetricSortMode, false);

      // Header row
      let headHtml = '';
      if (isGroupedMode) {
        const isdaGroupCount = orderedFilteredSummaries.filter(c => c.isda_category === 'ISDA').length;
        const nonIsdaGroupCount = orderedFilteredSummaries.filter(c => c.isda_category !== 'ISDA').length;
        headHtml += '<tr><th style="background:var(--bg-card); border-bottom:none;"></th>';
        if (isdaGroupCount > 0) headHtml += `<th colspan="${isdaGroupCount}" class="group-header-isda" style="text-align:center;">ISDA CP</th>`;
        if (nonIsdaGroupCount > 0) headHtml += `<th colspan="${nonIsdaGroupCount}" class="group-header-nonisda" style="text-align:center;">NON-ISDA CP</th>`;
        headHtml += '</tr>';
      }
      headHtml += '<tr><th class="metric-col-head" style="text-align:left;">PERFORMANCE METRIC</th>';
      orderedFilteredSummaries.forEach((cp, idx) => {
        const classification = classificationMeta(cp.isda_category);
        const boundaryClass = (isGroupedMode && idx === firstNonIsdaIndex) ? ' isda-group-boundary' : '';
        const badgeHtml = !isGroupedMode
          ? `<div style="margin-top:3px;"><span class="${classification.className}">${classification.label}</span></div>`
          : '';
        headHtml += `
          <th class="${boundaryClass}" style="text-align:center;">
            <div class="cp-header-name">${escHtml(cp.cp_name)}</div>
            ${badgeHtml}
          </th>
        `;
      });
      headHtml += '</tr>';
      perfHead.innerHTML = headHtml;
      comparisonColumns(perfSummaryTable, orderedFilteredSummaries.length, false);

      // Metric Rows (Aligned with Cumulative framework naming)
      let rBbg = '<tr><td class="metric-title" style="text-align:left;" title="Average Δ vs BBG (USD/bbl)">Comp vs Bloomberg Benchmark</td>';
      let rBest = '<tr><td class="metric-title" style="text-align:left;" title="Average Δ vs Best (USD/bbl)">Comp vs Best Quote</td>';
      let rCoverage = '<tr><td class="metric-title">Quotes / requested structures</td>';
      let rResp = '<tr><td class="metric-title" style="text-align:left;" title="Responsiveness (RFQ.A − RFQ.T)">Responsiveness</td>';
      let rWon = '<tr><td class="metric-title" style="text-align:left;">Best Quote Won</td>';
      let rRank = `<tr class="rank-row"><td class="metric-title" style="text-align:left; font-weight:500; color:var(--text-primary);" title="Sorted by ${metricSortLabel(state.dailyMetricSortMode)}">Rank</td>`;

      orderedFilteredSummaries.forEach((cp, idx) => {
        const boundaryClass = (isGroupedMode && idx === firstNonIsdaIndex) ? ' isda-group-boundary' : '';
        const selectedRank = selectedRankByCp[cp.cp_name];
        const formatDailyDelta = (val) => {
          if (val === null || val === undefined || val === '') return { text: '-', cls: 'delta-zero' };
          const r = roundHalfUp(val, 2);
          if (r === null) return { text: '-', cls: 'delta-zero' };
          if (Math.abs(r) === 0) return { text: '0.00', cls: 'delta-zero' };
          const text = (r >= 0 ? '+' : '') + r.toFixed(2);
          const cls = r <= 0 ? 'delta-neg' : 'delta-pos';
          return { text, cls };
        };
        const dBBGFmt = formatDailyDelta(cp.raw_avg_delta_bbg ?? cp.avg_delta_bbg);
        const dBestFmt = formatDailyDelta(cp.raw_avg_delta_best ?? cp.avg_delta_best);
        rCoverage += `<td class="font-mono text-center${boundaryClass}">${cp.quote_count || 0} / ${totalStructures}</td>`;

        let respClass = 'font-mono';
        if (cp.is_slow) respClass += ' resp-slow';
        else if (cp.responsiveness_sec && cp.responsiveness_sec <= 600) respClass += ' resp-fast';

        rBbg += `<td class="font-mono text-center ${dBBGFmt.cls}${boundaryClass}" style="text-align:center;" title="Exact: ${cp.raw_avg_delta_bbg ?? cp.avg_delta_bbg}">${dBBGFmt.text}</td>`;
        rBest += `<td class="font-mono text-center ${dBestFmt.cls}${boundaryClass}" style="text-align:center;" title="Exact: ${cp.raw_avg_delta_best ?? cp.avg_delta_best}">${dBestFmt.text}</td>`;
        rResp += `<td class="text-center ${respClass}${boundaryClass}" style="text-align:center;">${cp.has_activity ? (cp.responsiveness_str || '-') : '-'}</td>`;
        rWon += `<td class="font-mono text-center${boundaryClass}" style="text-align:center; font-weight:500; color:${cp.win_count > 0 ? '#34d399' : 'inherit'};">${cp.has_activity ? `${cp.win_count} / ${totalStructures}` : '-'}</td>`;
        rRank += `<td class="text-center ${selectedRank === 1 ? 'rank-1' : ''}${boundaryClass}" style="text-align:center;">${selectedRank === null || selectedRank === undefined ? '-' : `#${selectedRank}`}</td>`;
      });

      rBbg += '</tr>';
      rBest += '</tr>';
      rResp += '</tr>';
      rWon += '</tr>';
      rRank += '</tr>';

      perfBody.innerHTML = rBbg + rBest + rCoverage + '</tr>' + rResp + rWon + rRank;
    }
  }

  if (operationalOnly) return;

  // 2. Cross-Matrix Table (Columns sorted in exact ranking/grouping order with ISDA/Non-ISDA category labels!)
  const approved = data.approved_cps || {};
  const bestQuotes = data.best_quotes || {};
  const bbg = (data.session && data.session.bbg_benchmarks) || {};
  const matrixSummaries = sortByMetric(allSummaries, 'best', false);
  const orderedMatrixSummaries = isGroupedMode
    ? [...matrixSummaries.filter(c => c.isda_category === 'ISDA'), ...matrixSummaries.filter(c => c.isda_category !== 'ISDA')]
    : matrixSummaries;
  const firstNonIsdaMatrixIndex = isGroupedMode ? orderedMatrixSummaries.findIndex(c => c.isda_category !== 'ISDA') : -1;

  if (isFlexible) {
    window.RFQFlexibleComparison.mount({data, summaries: orderedMatrixSummaries, grouped: isGroupedMode,
      head: matrixHead, body: matrixBody, table: $('#matrixTable'), controls: exactControls});
    const dateBadge = $('#activeDateBadge');
    if (dateBadge) dateBadge.textContent = rfqDateLabel(state.session);
    if (monthlyButton?.classList.contains('active')) loadMonthlyCumulativeSummary();
    return;
  }

  // Build Matrix Head with CP Name AND Category Label
  let matrixHeadHtml = '';
  if (isGroupedMode) {
    const isdaGroupCount = orderedMatrixSummaries.filter(c => c.isda_category === 'ISDA').length;
    const nonIsdaGroupCount = orderedMatrixSummaries.filter(c => c.isda_category !== 'ISDA').length;
    matrixHeadHtml += '<tr><th colspan="3" style="background:var(--bg-card); border-bottom:none;"></th>';
    if (isdaGroupCount > 0) matrixHeadHtml += `<th colspan="${isdaGroupCount}" class="group-header-isda" style="text-align:center;">ISDA CP</th>`;
    if (nonIsdaGroupCount > 0) matrixHeadHtml += `<th colspan="${nonIsdaGroupCount}" class="group-header-nonisda" style="text-align:center;">NON-ISDA CP</th>`;
    matrixHeadHtml += '</tr>';
  }
  matrixHeadHtml += `<tr><th style="text-align:center;">Tenor</th><th style="text-align:center;">Band</th><th class="matrix-bbg-cell" style="text-align:center;">BBG Benchmark</th>`;
  orderedMatrixSummaries.forEach((cpObj, idx) => {
    const classification = classificationMeta(cpObj.isda_category);
    const boundaryClass = (isGroupedMode && idx === firstNonIsdaMatrixIndex) ? ' isda-group-boundary' : '';
    const badgeHtml = !isGroupedMode
      ? `<div style="margin-top:3px;"><span class="${classification.className}">${classification.label}</span></div>`
      : '';
    matrixHeadHtml += `
      <th class="${boundaryClass}" style="text-align:center;">
        <div class="cp-header-name">${escHtml(cpObj.cp_name)}</div>
        ${badgeHtml}
      </th>
    `;
  });
  matrixHeadHtml += `</tr>`;
  matrixHead.innerHTML = matrixHeadHtml;

  // Build Matrix Body
  matrixBody.innerHTML = '';
  structures.forEach(s => {
    const key = s.key;
    const bandClass = window.RFQBandColors.className(s.band);
    const bbgVal = formatActualNumber(bbg[key] && bbg[key].premium);
    const bestInfo = bestQuotes[key];

    let rowHtml = `
      <tr>
        <td class="text-center" style="text-align:center; font-weight:500;">${escHtml(s.tenor)}</td>
        <td class="text-center" style="text-align:center;"><span class="band-tag ${bandClass}">${escHtml(s.band)}</span></td>
        <td class="matrix-bbg-cell font-mono text-center" style="text-align:center;">${bbgVal}</td>
    `;

    const cleanT = (t) => (t || '').replace(/\s*Avg$/i, '').trim().toLowerCase();

    orderedMatrixSummaries.forEach((cpObj, idx) => {
      const boundaryClass = (isGroupedMode && idx === firstNonIsdaMatrixIndex) ? ' isda-group-boundary' : '';
      const cp = cpObj.cp_name;
      const cpQuotes = (approved[cp] && approved[cp].quotes) || [];
      const match = cpQuotes.find(q => cleanT(q.tenor) === cleanT(s.tenor) && q.band === s.band);
      if (match) {
        const isBest = bestInfo && (Array.isArray(bestInfo.best_cps)
          ? bestInfo.best_cps.includes(cp)
          : bestInfo.best_cp === cp);
        const cellClass = isBest ? `matrix-best-cell font-mono text-center${boundaryClass}` : `font-mono text-center${boundaryClass}`;
        const premTxt = formatActualNumber(match.premium);
        const content = isBest
          ? `<span class="matrix-best-value">${premTxt}</span> <span class="matrix-best-star">★</span>`
          : premTxt;
        rowHtml += `<td class="${cellClass}" style="text-align:center;">${content}</td>`;
      } else {
        rowHtml += `<td class="text-muted font-mono text-center${boundaryClass}" style="color:var(--text-muted); text-align:center;">—</td>`;
      }
    });

    rowHtml += `</tr>`;
    matrixBody.innerHTML += rowHtml;
  });

  // Update header badges
  const actDateBadge = $('#activeDateBadge');
  const mLabel = $('#monthlyLabel');
  if (actDateBadge) actDateBadge.textContent = rfqDateLabel(state.session);
  if (mLabel) {
    const mStr = (state.session.date || new Date().toISOString()).slice(0, 7);
    try {
      const [y, m] = mStr.split('-');
      const dt = new Date(parseInt(y), parseInt(m) - 1, 1);
      mLabel.textContent = dt.toLocaleString('en-US', { month: 'short', year: 'numeric' });
    } catch (e) {
      mLabel.textContent = mStr;
    }
  }

  // If monthly cumulative view is currently open, refresh it as well
  const monthlyContainer = $('#monthlyCumulativeViewContainer');
  if (monthlyContainer && monthlyContainer.style.display !== 'none') {
    loadMonthlyCumulativeSummary();
  }
}

// ================================================================
// Monthly Cumulative Analytics View Switcher & Loader
// ================================================================
function defaultCumulativeDate() {
  if (state.session.date) return state.session.date.slice(0, 10);
  const today = new Date();
  return `${today.getFullYear()}-${String(today.getMonth() + 1).padStart(2, '0')}-${String(today.getDate()).padStart(2, '0')}`;
}

function defaultCumulativeMonth() {
  return defaultCumulativeDate().slice(0, 7);
}

function resetCumulativeSelection() {
  state.cumulativeSelectionKey = '';
  state.monthlySelectedSessionIds = new Set();
}

function readCumulativePreferences() {
  try {
    const saved = JSON.parse(window.sessionStorage.getItem('rfq.analysis.cumulative.v1') || 'null');
    if (saved?.version === 1 && saved.selections && typeof saved.selections === 'object' && !Array.isArray(saved.selections)) return saved;
  } catch (_) { /* Analysis remains available when browser storage is blocked. */ }
  return { version: 1, selections: {} };
}

function rememberCumulativeSelection(view = 'cumulative') {
  const saved = readCumulativePreferences();
  const request = cumulativeRequestState();
  if (view === 'single') {
    if (!saved.active) return;
    saved.active.view = 'single';
  } else {
    if (state.cumulativeSelectionKey !== request.key) return;
    const ids = [...state.monthlySelectedSessionIds];
    const available = state.monthlyAvailableSessions.map(session => session.session_id);
    const all = available.length === ids.length && available.every(id => state.monthlySelectedSessionIds.has(id));
    delete saved.selections[request.key];
    saved.selections[request.key] = { all, ids: all ? [] : ids };
    saved.selections = Object.fromEntries(Object.entries(saved.selections).slice(-24));
    saved.active = { view, scope: request.scope, monthStr: request.monthStr, dateFrom: request.dateFrom, dateTo: request.dateTo };
  }
  try { window.sessionStorage.setItem('rfq.analysis.cumulative.v1', JSON.stringify(saved)); } catch (_) {}
}

function restoreCumulativeControls() {
  const active = readCumulativePreferences().active;
  if (!active || !['monthly', 'mtd', 'ytd', 'custom'].includes(active.scope) || !/^\d{4}-\d{2}$/.test(active.monthStr || '')) return false;
  if (active.scope === 'custom' && (!/^\d{4}-\d{2}-\d{2}$/.test(active.dateFrom || '') || !/^\d{4}-\d{2}-\d{2}$/.test(active.dateTo || '') || active.dateFrom > active.dateTo)) return false;
  if (['mtd', 'ytd'].includes(active.scope) && !/^\d{4}-\d{2}-\d{2}$/.test(active.dateTo || '')) return false;
  const scope = $('#cumulativeScope');
  const month = $('#monthlyMonthPicker');
  const from = $('#cumulativeDateFrom');
  const to = $('#cumulativeDateTo');
  if (scope) scope.value = active.scope;
  if (month) month.value = active.monthStr;
  if (from) from.value = active.dateFrom || '';
  if (to) to.value = active.dateTo || '';
  if (['mtd', 'ytd'].includes(active.scope)) {
    const asOf = $('#cumulativeAsOf');
    if (asOf) { asOf.value = active.dateTo; asOf.dataset.initialized = 'true'; }
  }
  return active.view === 'cumulative';
}

function restoreCumulativeSelection(request) {
  if (state.cumulativeSelectionKey === request.key) return;
  const saved = readCumulativePreferences().selections[request.key];
  if (!saved || saved.all !== false || !Array.isArray(saved.ids) || saved.ids.length > 500 || saved.ids.some(id => typeof id !== 'string' || !id || id.length > 256)) return;
  const catalogue = typeof sessionPickerData !== 'undefined' ? sessionPickerData : [];
  const available = new Set(catalogue.map(session => session.session_id));
  // A deleted selection must stay empty, rather than silently selecting all.
  state.monthlySelectedSessionIds = new Set(saved.ids.filter(id => !catalogue.length || available.has(id)));
  state.cumulativeSelectionKey = request.key;
}

function syncCumulativeScopeControls() {
  const scope = $('#cumulativeScope')?.value || 'monthly';
  const throughDate = scope === 'mtd' || scope === 'ytd';
  const asOf = $('#cumulativeAsOf');
  if (asOf && !asOf.value && !asOf.dataset.initialized) {
    asOf.value = defaultCumulativeDate();
    asOf.dataset.initialized = 'true';
  }
  const monthPicker = $('#monthlyMonthPicker');
  if (throughDate && asOf?.value && monthPicker) monthPicker.value = asOf.value.slice(0, 7);
  const monthStr = monthPicker?.value || defaultCumulativeMonth();
  if (monthPicker && !monthPicker.value) monthPicker.value = monthStr;

  const monthControl = $('#cumulativeMonthControl');
  const customRange = $('#cumulativeCustomRange');
  const monthLabel = $('#cumulativeMonthLabel');
  const help = $('#monthlyScopeHelp');
  if (monthControl) monthControl.style.display = scope === 'monthly' ? '' : 'none';
  const asOfControl = $('#cumulativeAsOfControl');
  if (asOfControl) asOfControl.style.display = throughDate ? '' : 'none';
  if (customRange) customRange.style.display = scope === 'custom' ? 'flex' : 'none';
  if (monthLabel) monthLabel.textContent = 'Month';

  if (help) {
    help.textContent = scope === 'monthly'
      ? 'Select one or more RFQ dates within the selected month.'
      : scope === 'mtd'
        ? 'Compare RFQ dates from the start of the month through the As of date.'
        : scope === 'ytd'
        ? 'Compare RFQ dates from January 1 through the As of date.'
        : 'Compare RFQ dates within an inclusive custom date range.';
  }

  if (scope === 'custom') {
    const dateFrom = $('#cumulativeDateFrom');
    const dateTo = $('#cumulativeDateTo');
    const [year, month] = monthStr.split('-').map(Number);
    const lastDay = String(new Date(year, month, 0).getDate()).padStart(2, '0');
    if (dateFrom && !dateFrom.value) dateFrom.value = `${monthStr}-01`;
    if (dateTo && !dateTo.value) {
      const activeDate = state.session.date || '';
      dateTo.value = activeDate.startsWith(`${monthStr}-`) ? activeDate : `${monthStr}-${lastDay}`;
    }
  }
}

function cumulativeRequestState() {
  const scope = $('#cumulativeScope')?.value || 'monthly';
  const throughDate = scope === 'mtd' || scope === 'ytd';
  const asOf = $('#cumulativeAsOf')?.value || '';
  const monthStr = throughDate ? asOf.slice(0, 7) : ($('#monthlyMonthPicker')?.value || defaultCumulativeMonth());
  const dateFrom = $('#cumulativeDateFrom')?.value || '';
  const dateTo = throughDate ? asOf : ($('#cumulativeDateTo')?.value || '');
  return {
    scope,
    monthStr,
    dateFrom,
    dateTo,
    key: `${state.session?.structure_schema_version === 2 ? 'flexible' : 'standard'}|${scope}|${scope === 'custom' ? '' : monthStr}|${scope === 'custom' ? dateFrom : ''}|${scope === 'monthly' ? '' : dateTo}`,
  };
}

function cumulativeFingerprint() {
  return JSON.stringify({
    request: cumulativeRequestState().key,
    session: state.session.session_id,
    date: state.session.date,
    revision: revisionTokens,
    cpScope: window.RFQAnalysisScope?.url('/api/monthly-summary') || '/api/monthly-summary',
    cpRevision: window.RFQAnalysisScope?.revision(),
    selectionKey: state.cumulativeSelectionKey,
    sessions: [...state.monthlySelectedSessionIds].sort(),
    structure: state.session?.structure_schema_version === 2 ? ($('#flexCumulativeStructurePicker')?.value || '') : '',
  });
}

function invalidateCumulativeReport() {
  monthlyRequestSequence++;
  state.lastMonthlyData = null;
  state.lastMonthlyFingerprint = '';
  state.monthlyLoading = false;
  $('#monthlyCumulativeViewContainer')?.classList.remove('analysis-pending');
  syncMasterExcelExport();
}

function cumulativeExportProblem() {
  if (state.sessionLoading || state.monthlyLoading || $('#monthlyCumulativeViewContainer')?.classList.contains('analysis-pending')) {
    return 'Wait for the selected analysis to finish loading.';
  }
  if ($('#monthlyCumulativeViewContainer')?.classList.contains('analysis-error')) {
    return 'Refresh cumulative analysis before exporting.';
  }
  if (!state.monthlySelectedSessionIds.size) return 'Select at least one RFQ for cumulative analysis.';
  if (!state.lastMonthlyData?.report_id || !state.lastMonthlyFingerprint || state.lastMonthlyFingerprint !== cumulativeFingerprint()) {
    return 'Refresh cumulative analysis to export the current selection.';
  }
  return '';
}

function syncMasterExcelExport() {
  const button = $('#exportMonthlyExcelBtn');
  if (!button) return;
  const cumulative = $('#btnViewMonthlyCumulative')?.classList.contains('active');
  const problem = cumulative ? cumulativeExportProblem() : (state.sessionLoading || !state.session.session_id ? 'Load a saved RFQ before exporting.' : '');
  button.disabled = state.masterExportPending || Boolean(problem);
  button.title = state.masterExportPending ? 'Preparing workbook…' : (problem || (cumulative ? 'Export the displayed report with its RFQ, date, CP and structure filters.' : 'Export this RFQ workbook.'));
}

function cumulativeAvailableSessions(data) {
  const flexible = state.session?.structure_schema_version === 2;
  return (data.available_sessions || data.sessions || []).filter(session => Boolean(session.is_flexible || session.structure_schema_version === 2) === flexible);
}

function updateSummaryMethodNote(flexible = state.session?.structure_schema_version === 2) {
  const note = $('#summaryMethodNote');
  if (!note) return;
  const cumulative = $('#btnViewMonthlyCumulative')?.classList.contains('active');
  note.textContent = flexible && cumulative
    ? 'Average across eligible quotes · Indicative performance, not a package price.'
    : flexible
      ? 'Session averages use each available structure delta once per CP. Coverage can differ between CPs; this is not a package price.'
      : 'Indicative RFQ pricing. Executive Analytics separately checks matching strikes and direct quotes.';
}

function initViewModeSwitcher() {
  const btnSingle = $('#btnViewSingleDate');
  const btnMonthly = $('#btnViewMonthlyCumulative');
  const singleContainer = $('#singleDateViewContainer');
  const monthlyContainer = $('#monthlyCumulativeViewContainer');
  updateSummaryMethodNote();

  if (btnSingle && btnMonthly) {
    btnSingle.onclick = () => {
      btnSingle.classList.add('active');
      btnMonthly.classList.remove('active');
      if (singleContainer) singleContainer.style.display = 'block';
      if (monthlyContainer) monthlyContainer.style.display = 'none';
      rememberCumulativeSelection('single');
      updateSummaryMethodNote();
      syncMasterExcelExport();
    };

    btnMonthly.onclick = () => {
      btnMonthly.classList.add('active');
      btnSingle.classList.remove('active');
      if (singleContainer) singleContainer.style.display = 'none';
      if (monthlyContainer) monthlyContainer.style.display = 'block';
      const picker = $('#monthlyMonthPicker');
      if (picker && !picker.value) {
        picker.value = defaultCumulativeMonth();
      }
      syncCumulativeScopeControls();
      updateSummaryMethodNote();
      loadMonthlyCumulativeSummary();
    };
  }

  $('#cumulativeScope')?.addEventListener('change', () => {
    state.hiddenMonthlyRows.clear();
    resetCumulativeSelection();
    syncCumulativeScopeControls();
    loadMonthlyCumulativeSummary();
  });

  $('#monthlyMetricSort')?.addEventListener('change', (event) => {
    state.metricSortMode = event.target.value || 'best';
    if (state.lastMonthlyData) renderMonthlyHorizontalComparison(state.lastMonthlyData.rankings || []);
  });
  $('#dailyMetricSort')?.addEventListener('change', (event) => {
    state.dailyMetricSortMode = event.target.value || 'overall';
    if (state.lastSummaryData) renderSummaryDashboard(state.lastSummaryData, { operationalOnly: true });
  });
  const monthPicker = $('#monthlyMonthPicker');
  monthPicker?.addEventListener('change', () => {
    state.hiddenMonthlyRows.clear();
    resetCumulativeSelection();
    syncCumulativeScopeControls();
    loadMonthlyCumulativeSummary();
  });
  ['#cumulativeAsOf', '#cumulativeDateFrom', '#cumulativeDateTo'].forEach(selector => {
    $(selector)?.addEventListener('change', () => {
      state.hiddenMonthlyRows.clear();
      resetCumulativeSelection();
      loadMonthlyCumulativeSummary();
    });
  });
  ['#cumulativeScope', '#monthlyMonthPicker', '#cumulativeAsOf', '#cumulativeDateFrom', '#cumulativeDateTo'].forEach(selector => {
    $(selector)?.addEventListener('input', invalidateCumulativeReport);
  });
  $('#monthlySelectAllBtn')?.addEventListener('click', () => {
    state.monthlySelectedSessionIds = new Set(
      state.monthlyAvailableSessions.map(session => session.session_id)
    );
    rememberCumulativeSelection();
    loadMonthlyCumulativeSummary();
  });
  if (restoreCumulativeControls()) {
    btnMonthly?.classList.add('active');
    btnSingle?.classList.remove('active');
    if (singleContainer) singleContainer.style.display = 'none';
    if (monthlyContainer) monthlyContainer.style.display = 'block';
    syncCumulativeScopeControls();
    updateSummaryMethodNote();
  }
}

async function loadMonthlyCumulativeSummary() {
  invalidateCumulativeReport();
  const sequence = monthlyRequestSequence;
  const container = $('#monthlyCumulativeViewContainer');
  container?.classList.remove('analysis-error');
  syncCumulativeScopeControls();
  const request = cumulativeRequestState();
  const selectionChanged = state.cumulativeSelectionKey !== request.key;
  restoreCumulativeSelection(request);
  updateSummaryMethodNote();

  let problem = '';
  if ((request.scope === 'mtd' || request.scope === 'ytd') && !request.dateTo) problem = 'Choose an As of date for cumulative analysis.';
  if (request.scope === 'custom' && (!request.dateFrom || !request.dateTo || request.dateFrom > request.dateTo)) problem = 'Choose an inclusive date range with From on or before To.';
  if (state.cumulativeSelectionKey === request.key && !state.monthlySelectedSessionIds.size) problem = 'Select at least one RFQ for cumulative analysis.';
  if (problem) {
    const status = $('#monthlyRankingStatus');
    if (status) { status.textContent = problem; status.style.display = ''; }
    showToast(problem, 'info');
    return;
  }

  const params = new URLSearchParams({ scope: request.scope, month: request.monthStr });
  if (request.scope === 'custom') {
    params.set('date_from', request.dateFrom);
    params.set('date_to', request.dateTo);
  }
  if (request.scope === 'mtd' || request.scope === 'ytd') params.set('date_to', request.dateTo);
  params.set('include_synthetic', 'true');
  const flexible = state.session?.structure_schema_version === 2;
  params.set('analysis_mode', flexible ? 'flexible' : 'standard');
  const flexStructPicker = $('#flexCumulativeStructurePicker');
  if (flexStructPicker && selectionChanged) flexStructPicker.value = '';
  if (flexible && flexStructPicker && flexStructPicker.value) {
    params.set('structure_key', flexStructPicker.value);
  }
  if (state.cumulativeSelectionKey === request.key && state.monthlySelectedSessionIds.size > 0) {
    params.set('session_ids', [...state.monthlySelectedSessionIds].join(','));
  }
  let fingerprint = cumulativeFingerprint();
  const isCurrent = () => sequence === monthlyRequestSequence && fingerprint === cumulativeFingerprint();
  state.monthlyLoading = true;
  container?.classList.add('analysis-pending');
  syncMasterExcelExport();
  try {
    const path = `/api/monthly-summary?${params.toString()}`;
    const res = await rfqFetch(window.RFQAnalysisScope?.url(path) || path);
    const data = await res.json();
    if (!isCurrent()) return;
    if (!res.ok || data.error) {
      throw new Error(data.error || `Monthly summary failed (${res.status})`);
    }
    state.monthlyAvailableSessions = cumulativeAvailableSessions(data);
    if (state.cumulativeSelectionKey !== request.key) {
      state.cumulativeSelectionKey = request.key;
      state.monthlySelectedSessionIds = new Set(
        data.selected_session_ids || state.monthlyAvailableSessions.map(session => session.session_id)
      );
    }
    rememberCumulativeSelection($('#btnViewMonthlyCumulative')?.classList.contains('active') ? 'cumulative' : 'single');
    fingerprint = cumulativeFingerprint();
    window.RFQAnalysisScope?.learn(data.analysis_scope, 'monthly');
    renderMonthlyCumulativeDashboard(data);
    if (state.monthlySelectedSessionIds.size && data.analysis_scope?.visible_cps?.length !== 0) {
      state.lastMonthlyData = data;
      state.lastMonthlyFingerprint = cumulativeFingerprint();
    } else {
      const status = $('#monthlyRankingStatus');
      if (status) {
        status.textContent = state.monthlySelectedSessionIds.size ? 'No counterparties selected. Show a CP to see rankings and export.' : 'No RFQs in this scope. Choose another period.';
        status.style.display = '';
      }
    }
  } catch (e) {
    if (!isCurrent()) return;
    state.lastMonthlyData = null;
    state.lastMonthlyFingerprint = '';
    container?.classList.add('analysis-error');
    showToast('Failed to load monthly summary: ' + e.message, 'error');
  } finally {
    if (sequence === monthlyRequestSequence) {
      state.monthlyLoading = false;
      container?.classList.remove('analysis-pending');
      syncMasterExcelExport();
    }
  }
}

function renderMonthlySessionFilters(data) {
  const container = $('#monthlySessionFilters');
  if (!container) return;
  const focusedId = container.contains(document.activeElement) ? document.activeElement.dataset?.sessionId : '';
  const scrollTop = container.scrollTop;
  const rawSessions = cumulativeAvailableSessions(data);
  const sessions = (typeof window !== 'undefined' && window.RFQSessionDropdown && window.RFQSessionDropdown.withDisplaySequences)
    ? window.RFQSessionDropdown.withDisplaySequences(rawSessions)
    : rawSessions;
  const summary = $('#monthlySessionSelectionLabel');
  const updateSummary = () => {
    const selected = sessions.filter(s => state.monthlySelectedSessionIds.has(s.session_id)).length;
    if (summary) summary.textContent = selected === sessions.length ? `All ${selected} RFQs` : `${selected} of ${sessions.length} RFQs`;
  };
  updateSummary();
  if (sessions.length === 0) {
    container.innerHTML = '<span class="text-muted" style="font-size:12px;">No saved RFQ dates in this analysis range.</span>';
    return;
  }

  container.innerHTML = '';
  sessions.forEach(session => {
    const label = document.createElement('label');
    label.className = 'rfq-selection__option';
    label.title = rfqSessionDetails(session);
    const input = document.createElement('input');
    input.type = 'checkbox';
    input.dataset.sessionId = session.session_id;
    input.checked = state.monthlySelectedSessionIds.has(session.session_id);
    input.addEventListener('change', () => {
      if (input.checked) {
        state.monthlySelectedSessionIds.add(session.session_id);
      } else {
        state.monthlySelectedSessionIds.delete(session.session_id);
      }
      updateSummary();
      rememberCumulativeSelection();
      loadMonthlyCumulativeSummary();
    });
    const text = document.createElement('span');
    text.textContent = rfqDropdownLabel(session);
    label.append(input, text);
    container.appendChild(label);
    if (focusedId === session.session_id) input.focus({preventScroll: true});
  });
  container.scrollTop = scrollTop;
}

function getSortedMonthlyRankings(rankings) {
  const mode = state.allCpSortMode || 'isda-first';
  const ordered = sortByMetric(rankings, state.metricSortMode, true);
  if (mode === 'isda-first') {
    const isdaList = ordered.filter(r => r.isda_category === 'ISDA');
    const nonIsdaList = ordered.filter(r => r.isda_category !== 'ISDA');
    return {
      ordered: [...isdaList, ...nonIsdaList],
      firstNonIsdaIndex: isdaList.length,
      isGrouped: true,
    };
  }
  return {
    ordered,
    firstNonIsdaIndex: -1,
    isGrouped: false,
  };
}

function getWeightedMonthlyRankings(rankings) {
  const mode = state.allCpSortMode || 'isda-first';
  const ordered = sortByMetric(rankings, 'overall', true);
  if (mode === 'isda-first') {
    const isdaList = ordered.filter(r => r.isda_category === 'ISDA');
    const nonIsdaList = ordered.filter(r => r.isda_category !== 'ISDA');
    return {
      ordered: [...isdaList, ...nonIsdaList],
      firstNonIsdaIndex: isdaList.length,
      isGrouped: true,
    };
  }
  return {
    ordered,
    firstNonIsdaIndex: -1,
    isGrouped: false,
  };
}

function getDimensionSortedMonthlyRankings(rankings, dimension) {
  const mode = state.allCpSortMode || 'isda-first';
  const sortedRankings = sortByDimension(rankings, dimension);
  if (mode === 'isda-first') {
    const isdaList = sortedRankings.filter(r => r.isda_category === 'ISDA');
    const nonIsdaList = sortedRankings.filter(r => r.isda_category !== 'ISDA');
    return {
      ordered: [...isdaList, ...nonIsdaList],
      firstNonIsdaIndex: isdaList.length,
      isGrouped: true,
    };
  }
  return {
    ordered: sortedRankings,
    firstNonIsdaIndex: -1,
    isGrouped: false,
  };
}

function getDimensionSortedMonthlyRankings(rankings, dimension) {
  const mode = state.allCpSortMode || 'isda-first';
  const sortedRankings = sortByDimension(rankings, dimension);
  if (mode === 'isda-first') {
    const isdaList = sortedRankings.filter(r => r.isda_category === 'ISDA');
    const nonIsdaList = sortedRankings.filter(r => r.isda_category !== 'ISDA');
    return {
      ordered: [...isdaList, ...nonIsdaList],
      firstNonIsdaIndex: isdaList.length,
      isGrouped: true,
    };
  }
  return {
    ordered: sortedRankings,
    firstNonIsdaIndex: -1,
    isGrouped: false,
  };
}

function renderMonthlyScoringTable(rankings) {
  const head = $('#monthlyScoringHead');
  const body = $('#monthlyScoringBody');
  const container = $('#monthlyScoringContainer');
  if (!head || !body) return;
  if (!rankings || rankings.length === 0) {
    if (container) container.style.display = 'none';
    return;
  }
  if (container) container.style.display = 'block';

  const { ordered, isGrouped, firstNonIsdaIndex } = getWeightedMonthlyRankings(rankings);

  // Group Header row matching Image 2
  let headHtml = '';
  if (isGrouped) {
    headHtml += '<tr><th colspan="2" style="background:var(--bg-card); border-bottom:none;"></th>';
    const isdaCount = ordered.filter(r => r.isda_category === 'ISDA').length;
    const nonIsdaCount = ordered.filter(r => r.isda_category !== 'ISDA').length;
    if (isdaCount > 0) headHtml += `<th colspan="${isdaCount}" class="group-header-isda" style="text-align:center;">ISDA CP</th>`;
    if (nonIsdaCount > 0) headHtml += `<th colspan="${nonIsdaCount}" class="group-header-nonisda" style="text-align:center;">NON-ISDA CP</th>`;
    headHtml += '</tr>';
  }

  // Header Row: Columns
  headHtml += '<tr><th class="metric-col-head" style="text-align:left;">CUMULATIVE METRIC</th><th class="weight-column" style="text-align:center;">Wt%</th>';
  ordered.forEach((r, i) => {
    const classification = classificationMeta(r.isda_category);
    const isBoundary = isGrouped && i === firstNonIsdaIndex;
    const badgeHtml = !isGrouped
      ? `<div style="margin-top:3px;"><span class="${classification.className}" style="font-size:9px;">${classification.label}</span></div>`
      : '';
    headHtml += `
      <th style="text-align:center;" class="${isBoundary ? 'isda-group-boundary' : ''}">
        <div class="cp-header-name">${escHtml(r.cp_name)}</div>
        ${badgeHtml}
      </th>
    `;
  });
  headHtml += '</tr>';
  head.innerHTML = headHtml;
  comparisonColumns(head.closest('table'), ordered.length, true);

  // 5-Pillar Rows (Matching exact requested full names)
  let rBbg = '<tr><td class="metric-title" style="text-align:left;">Comp vs Bloomberg Benchmark</td><td class="pillar-weight weight-column" style="text-align:center;">20%</td>';
  let rBest = '<tr><td class="metric-title" style="text-align:left;">Comp vs Best Quote</td><td class="pillar-weight weight-column" style="text-align:center;">20%</td>';
  let rBestQuote = '<tr><td class="metric-title" style="text-align:left;">Best Quote Won</td><td class="pillar-weight weight-column" style="text-align:center;">20%</td>';
  let rResp = '<tr><td class="metric-title" style="text-align:left;">Responsiveness</td><td class="pillar-weight weight-column" style="text-align:center;">30%</td>';
  let rInsight = '<tr><td class="metric-title" style="text-align:left;">Market Insight</td><td class="pillar-weight weight-column" style="text-align:center;">10%</td>';
  let rTotal = '<tr class="total-row"><td class="metric-title" style="text-align:left; font-weight:500; color:var(--text-primary);">TOTAL</td><td class="pillar-weight weight-column" style="text-align:center; color:var(--accent); font-weight:500;">100%</td>';
  let rRank = '<tr class="rank-row"><td class="metric-title" style="text-align:left; font-weight:500; color:var(--text-primary);">RANK</td><td class="weight-column font-mono" style="text-align:center; color:var(--text-muted); font-size:11px;">-</td>';

  ordered.forEach((r, i) => {
    const isBoundary = isGrouped && i === firstNonIsdaIndex;
    const boundaryClass = isBoundary ? ' isda-group-boundary' : '';
    const rankBbgDisp = (r.rank_bbg !== '-' && r.rank_bbg !== undefined && r.rank_bbg !== null) ? r.rank_bbg : '-';
    const rankBestDisp = (r.rank_best !== '-' && r.rank_best !== undefined && r.rank_best !== null) ? r.rank_best : '-';
    const rankQuoteDisp = (r.rank_best_quotes !== '-' && r.rank_best_quotes !== undefined && r.rank_best_quotes !== null)
      ? r.rank_best_quotes
      : ((r.rank_wins !== '-' && r.rank_wins !== undefined && r.rank_wins !== null) ? r.rank_wins : '-');
    const rankRespDisp = (r.rank_resp !== '-' && r.rank_resp !== undefined && r.rank_resp !== null) ? r.rank_resp : '-';
    const rankInsightDisp = (r.rank_insight !== '-' && r.rank_insight !== undefined && r.rank_insight !== null) ? r.rank_insight : '-';
    const totalDisp = (r.weighted_score !== '-' && r.weighted_score !== null && r.weighted_score !== undefined) ? Number(r.weighted_score).toFixed(2) : '-';
    const selectedRank = (r.rank !== '-' && r.rank !== null && r.rank !== undefined) ? r.rank : null;

    rBbg += `<td class="font-mono text-center ${boundaryClass}" style="text-align:center; font-weight:500;">${rankBbgDisp}</td>`;
    rBest += `<td class="font-mono text-center ${boundaryClass}" style="text-align:center; font-weight:500;">${rankBestDisp}</td>`;
    rBestQuote += `<td class="font-mono text-center ${boundaryClass}" style="text-align:center; font-weight:500;">${rankQuoteDisp}</td>`;
    rResp += `<td class="font-mono text-center ${boundaryClass}" style="text-align:center; font-weight:500;">${rankRespDisp}</td>`;
    rInsight += `<td class="font-mono text-center ${boundaryClass}" style="text-align:center; font-weight:500;">${rankInsightDisp}</td>`;
    rTotal += `<td class="font-mono text-center ${boundaryClass}" style="text-align:center; font-weight:500; color:var(--accent); font-size:13px;">${totalDisp}</td>`;
    rRank += `<td class="font-mono text-center ${selectedRank === 1 ? 'rank-1' : ''}${boundaryClass}" style="text-align:center; font-weight:500; font-size:14px;">${selectedRank === null ? '-' : `#${selectedRank}`}</td>`;
  });

  rBbg += '</tr>';
  rBest += '</tr>';
  rBestQuote += '</tr>';
  rResp += '</tr>';
  rInsight += '</tr>';
  rTotal += '</tr>';
  rRank += '</tr>';

  body.innerHTML = rBbg + rBest + rBestQuote + rResp + rInsight + rTotal + rRank;
}

function renderMonthlyHorizontalComparison(rankings) {
  const head = $('#monthlyPerformanceHead');
  const body = $('#monthlyPerformanceBody');
  if (!head || !body) return;

  rankings = cumulativePerformanceRankings(rankings);
  const { ordered: sorted, isGrouped } = getSortedMonthlyRankings(rankings);
  const ordered = sorted;
  const firstNonIsdaIndex = ordered.findIndex(r => r.isda_category !== 'ISDA');
  const selectedRankByCp = rankByMetric(rankings, state.metricSortMode, true);

  let headHtml = '';
  if (isGrouped) {
    const isdaCount = ordered.filter(r => r.isda_category === 'ISDA').length;
    const nonIsdaCount = ordered.filter(r => r.isda_category !== 'ISDA').length;
    headHtml += '<tr><th style="background:var(--bg-card); border-bottom:none;"></th>';
    if (isdaCount > 0) headHtml += `<th colspan="${isdaCount}" class="group-header-isda" style="text-align:center;">ISDA CP</th>`;
    if (nonIsdaCount > 0) headHtml += `<th colspan="${nonIsdaCount}" class="group-header-nonisda" style="text-align:center;">NON-ISDA CP</th>`;
    headHtml += '</tr>';
  }
  headHtml += `<tr><th class="metric-col-head">Performance Metric</th>${ordered.map((r, i) => {
    const classification = classificationMeta(r.isda_category);
    const isBoundary = isGrouped && i === firstNonIsdaIndex;
    const badgeHtml = !isGrouped
      ? `<div style="margin-top:3px;"><span class="${classification.className}" style="font-size:9px;">${classification.label}</span></div>`
      : '';
    return `
      <th style="text-align:center;" class="${isBoundary ? 'isda-group-boundary' : ''}">
        <div class="cp-header-name">${escHtml(r.cp_name)}</div>
        ${badgeHtml}
      </th>`;
  }).join('')}</tr>`;
  head.innerHTML = headHtml;
  comparisonColumns(head.closest('table'), ordered.length, false);

  const hidden = $('#monthlyHiddenRows');
  if (hidden) {
    hidden.innerHTML = state.hiddenMonthlyRows.size
      ? `Hidden rows: ${[...state.hiddenMonthlyRows].map(rowId => `<button class="hidden-analysis-item" type="button" data-show-row="${escHtml(rowId)}">Show ${escHtml(metricRowLabel(rowId))}</button>`).join('')}`
      : '';
    hidden.querySelectorAll('[data-show-row]').forEach(btn => btn.addEventListener('click', () => {
      state.hiddenMonthlyRows.delete(btn.dataset.showRow);
      renderMonthlyHorizontalComparison(rankings);
    }));
  }

  const signed = value => formatCumulativeDelta(value, '-');
  const fixed = (value, places = 1, suffix = '') => value === null || value === undefined ? '-' : `${Number(value).toFixed(places)}${suffix}`;
  const wins = value => value === null || value === undefined ? '-' : Number(value).toFixed(Number(value) % 1 ? 1 : 0);
  const valueClass = (rowId, row) => {
    if (rowId === 'delta-bbg' || rowId === 'delta-best') {
      const value = rowId === 'delta-bbg' ? row.avg_delta_bbg : row.avg_delta_best;
      return value === null || value === undefined ? 'delta-zero' : value <= 0 ? 'delta-neg' : 'delta-pos';
    }
    if (rowId === 'responsiveness') {
      if (row.avg_speed_minutes === null || row.avg_speed_minutes === undefined) return '';
      return row.avg_speed_minutes > 20 ? 'resp-slow' : row.avg_speed_minutes <= 10 ? 'resp-fast' : '';
    }
    if (rowId === 'wins') return Number(row.best_quote_count) > 0 ? 'delta-neg' : '';
    return '';
  };
  const metrics = [
    ['delta-bbg', 'Comp vs Bloomberg Benchmark', r => signed(r.avg_delta_bbg)],
    ['delta-best', 'Comp vs Best Quote', r => signed(r.avg_delta_best)],
    ['responsiveness', 'Responsiveness', r => r.has_activity ? formatMinutesAsTime(r.avg_speed_minutes) : '-'],
    ['wins', 'Best Quote Won', r => r.has_activity ? `${wins(r.best_quote_count)} / ${r.total_quotes || 0}` : '-'],
    ['win-rate', 'Win Rate', r => r.has_activity ? fixed(r.win_rate_pct, 1, '%') : '-'],
    ['coverage', 'Quote Coverage', r => r.has_activity ? fixed(r.coverage_pct, 1, '%') : '-'],
    ['dates', 'RFQ Dates Participated', r => r.has_activity ? `${r.sessions_participated || 0}` : '-'],
    ['rank', `Rank (${metricSortLabel(state.metricSortMode)})`, r => selectedRankByCp[r.cp_name] ? `#${selectedRankByCp[r.cp_name]}` : '-'],
  ];
  body.innerHTML = metrics.filter(([rowId]) => !state.hiddenMonthlyRows.has(rowId)).map(([rowId, label, getValue], rowIndex) => `
    <tr>
      <td style="font-weight:${rowIndex === metrics.length - 1 ? '700' : '500'};"><span>${label}</span> <button class="icon-action" type="button" data-hide-row="${rowId}" title="Hide ${label}" aria-label="Hide ${label}">×</button></td>
      ${ordered.map((r, i) => {
    const isBoundary = isGrouped && i === firstNonIsdaIndex;
    const semanticClass = valueClass(rowId, r);
    return `<td style="text-align:center; font-family:var(--font-mono);${!r.has_activity ? 'opacity:.45;' : ''}" class="${semanticClass} ${isBoundary ? 'isda-group-boundary' : ''}">${getValue(r)}</td>`;
  }).join('')}
    </tr>`).join('');
  body.querySelectorAll('[data-hide-row]').forEach(btn => btn.addEventListener('click', () => {
    state.hiddenMonthlyRows.add(btn.dataset.hideRow);
    renderMonthlyHorizontalComparison(rankings);
  }));
}

function metricRowLabel(rowId) {
  return {
    'delta-bbg': 'Comp vs Bloomberg Benchmark',
    'delta-best': 'Comp vs Best Quote',
    responsiveness: 'Responsiveness',
    wins: 'Best Quote Won',
    'win-rate': 'Win Rate',
    coverage: 'Quote Coverage',
    dates: 'RFQ Dates Participated',
    rank: 'Selected Sort Rank',
  }[rowId] || rowId;
}

function cumulativePerformanceRankings(rankings) {
  return (rankings || []).map(row => ({
    ...row,
    avg_delta_bbg: row.raw_avg_delta_bbg ?? row.avg_delta_bbg,
    avg_delta_best: row.raw_avg_delta_best ?? row.avg_delta_best,
    avg_speed_minutes: row.raw_avg_speed_minutes ?? row.avg_speed_minutes,
  }));
}

function getDimensionRows(sessions, rowMode) {
  if (rowMode !== 'month') return sessions;
  const poolMetric = (metrics, sumKey, countKey) => {
    const observations = metrics.filter(metric => metric[sumKey] !== undefined && metric[countKey] !== undefined);
    if (!observations.length) return null;
    // Backend sums are fixed-point decimal strings; keep their totals exact.
    let total = 0n, scale = 0, count = 0;
    observations.forEach(metric => {
      const metricCount = Number(metric[countKey]);
      if (!(metricCount > 0)) return;
      const [integer, fraction = ''] = String(metric[sumKey]).split('.');
      const nextScale = Math.max(scale, fraction.length);
      total = total * 10n ** BigInt(nextScale - scale)
        + BigInt(integer + fraction) * 10n ** BigInt(nextScale - fraction.length);
      scale = nextScale;
      count += metricCount;
    });
    const digits = (total < 0n ? -total : total).toString().padStart(scale + 1, '0');
    const decimal = scale ? `${digits.slice(0, -scale)}.${digits.slice(-scale)}` : digits;
    const sum = `${total < 0n ? '-' : ''}${decimal}`.replace(/(\.\d*?)0+$/, '$1').replace(/\.$/, '');
    return { sum, count, average: count ? Number(sum) / count : null };
  };
  const grouped = new Map();
  sessions.forEach(session => {
    const month = String(session.date || session.session_id || '').slice(0, 7) || 'Unknown';
    if (!grouped.has(month)) grouped.set(month, []);
    grouped.get(month).push(session);
  });
  return [...grouped.entries()].sort(([a], [b]) => a.localeCompare(b)).map(([month, monthSessions]) => {
    const cpMetrics = {};
    const cpNames = new Set(monthSessions.flatMap(session => Object.keys(session.cp_metrics || {})));
    cpNames.forEach(cpName => {
      const metrics = monthSessions.map(session => (session.cp_metrics || {})[cpName]).filter(Boolean);
      const bbg = poolMetric(metrics, 'raw_delta_bbg_sum', 'bbg_quote_count');
      const best = poolMetric(metrics, 'raw_delta_best_sum', 'competitive_quote_count');
      const response = poolMetric(metrics, 'raw_response_seconds_sum', 'response_observation_count');
      const rawAvgDeltaBbg = bbg ? bbg.average : quoteWeightedAverage(metrics, 'raw_avg_delta_bbg', 'avg_delta_bbg');
      const rawAvgDeltaBest = best ? best.average : quoteWeightedAverage(metrics, 'raw_avg_delta_best', 'avg_delta_best');
      const responseMetrics = metrics.filter(metric => {
        const speed = metric.raw_avg_speed_minutes ?? metric.speed_minutes;
        return Number(metric.quote_count) > 0 && speed !== null && speed !== undefined;
      });
      const speedMinutes = response
        ? response.average === null ? null : response.average / 60
        : responseMetrics.length ? responseMetrics.reduce((sum, metric) => sum + Number(metric.raw_avg_speed_minutes ?? metric.speed_minutes), 0) / responseMetrics.length : null;
      cpMetrics[cpName] = {
        avg_delta_bbg: rawAvgDeltaBbg,
        avg_delta_best: rawAvgDeltaBest,
        raw_avg_delta_bbg: rawAvgDeltaBbg,
        raw_avg_delta_best: rawAvgDeltaBest,
        speed_minutes: speedMinutes,
        ...(bbg ? { raw_delta_bbg_sum: bbg.sum, bbg_quote_count: bbg.count } : {}),
        ...(best ? { raw_delta_best_sum: best.sum, competitive_quote_count: best.count } : {}),
        ...(response ? { raw_response_seconds_sum: response.sum, response_observation_count: response.count, raw_avg_speed_minutes: speedMinutes } : {}),
        win_count: metrics.reduce((sum, metric) => sum + Number(metric.win_count || 0), 0),
        quote_count: metrics.reduce((sum, metric) => sum + Number(metric.quote_count || 0), 0),
      };
    });
    return { date: month, session_id: month, cp_metrics: cpMetrics };
  });
}

function renderDimensionMatrixTable(data) {
  const head = $('#dimensionMatrixHead');
  const body = $('#dimensionMatrixBody');
  if (!head || !body) return;

  const rankings = cumulativePerformanceRankings(data.rankings);
  const sessions = getDimensionRows(data.sessions || [], state.matrixRowMode);
  const dim = state.cumulativeMatrixDimension || 'bbg';
  const rowLabel = state.matrixRowMode === 'month' ? 'RFQ Month' : 'RFQ Date';
  const { ordered, firstNonIsdaIndex, isGrouped } = getDimensionSortedMonthlyRankings(rankings, dim);
  const dimensionRankByCp = rankByDimension(rankings, dim);

  // Header
  let headHtml = '';
  if (isGrouped) {
    const isdaCount = ordered.filter(r => r.isda_category === 'ISDA').length;
    const nonIsdaCount = ordered.filter(r => r.isda_category !== 'ISDA').length;
    headHtml += '<tr><th style="background:var(--bg-card); border-bottom:none;"></th>';
    if (isdaCount > 0) headHtml += `<th colspan="${isdaCount}" class="group-header-isda" style="text-align:center;">ISDA CP</th>`;
    if (nonIsdaCount > 0) headHtml += `<th colspan="${nonIsdaCount}" class="group-header-nonisda" style="text-align:center;">NON-ISDA CP</th>`;
    headHtml += '</tr>';
  }
  headHtml += `
    <tr>
      <th class="metric-col-head">${rowLabel}</th>
      ${ordered.map((r, i) => {
    const classification = classificationMeta(r.isda_category);
    const isBoundary = isGrouped && i === firstNonIsdaIndex;
    const badgeHtml = !isGrouped
      ? `<div style="margin-top:3px;"><span class="${classification.className}" style="font-size:9px;">${classification.label}</span></div>`
      : '';
    return `
          <th style="text-align:center;" class="${isBoundary ? 'isda-group-boundary' : ''}">
            <div class="cp-header-name">${escHtml(r.cp_name)}</div>
            ${badgeHtml}
          </th>`;
  }).join('')}
    </tr>
  `;
  head.innerHTML = headHtml;
  comparisonColumns(head.closest('table'), ordered.length, false, true);

  if (sessions.length === 0) {
    body.innerHTML = `<tr><td colspan="${ordered.length + 1}" style="text-align:center; padding:24px; color:var(--text-muted);">No session records available for this analysis scope.</td></tr>`;
    return;
  }

  // Rows for each date
  let rowsHtml = '';
  sessions.forEach(sess => {
    const rawDate = sess.date || sess.session_id || '—';
    const displayDate = state.matrixRowMode === 'month' ? formatMonthMMYYYY(rawDate) : formatDateDDMMYYYY(rawDate);
    const cpMetrics = sess.cp_metrics || {};

    rowsHtml += `
      <tr>
        <td style="font-weight:500; font-family:var(--font-mono); white-space:nowrap;">${escHtml(displayDate)}</td>
        ${ordered.map((r, i) => {
      const isBoundary = isGrouped && i === firstNonIsdaIndex;
      const cpData = cpMetrics[r.cp_name] || {};
      let valStr = '—';
      let semanticClass = '';

      if (dim === 'bbg') {
        const val = cpData.raw_avg_delta_bbg ?? cpData.avg_delta_bbg;
        if (val === null || val === undefined) {
          valStr = '—';
          semanticClass = 'delta-zero';
        } else {
          const num = Number(val);
          valStr = formatCumulativeDelta(val);
          semanticClass = num <= 0 ? 'delta-neg' : 'delta-pos';
        }
      } else if (dim === 'best') {
        const val = cpData.raw_avg_delta_best ?? cpData.avg_delta_best;
        if (val === null || val === undefined) {
          valStr = '—';
          semanticClass = 'delta-zero';
        } else {
          const num = Number(val);
          valStr = formatCumulativeDelta(val);
          semanticClass = num <= 0 ? 'delta-neg' : 'delta-pos';
        }
      } else if (dim === 'resp') {
        const val = cpData.raw_avg_speed_minutes ?? cpData.speed_minutes;
        if (val !== null && val !== undefined) {
          valStr = formatMinutesAsTime(val);
          semanticClass = val > 20 ? 'resp-slow' : val <= 10 ? 'resp-fast' : '';
        }
      } else if (dim === 'wins') {
        const wins = cpData.win_count;
        const quotes = cpData.quote_count || 0;
        if (quotes > 0) {
          valStr = `${wins || 0} / ${quotes}`;
          semanticClass = wins > 0 ? 'delta-neg' : '';
        }
      } else if (dim === 'rfqs') {
        const quotes = cpData.quote_count;
        if (quotes !== undefined && quotes !== null) {
          valStr = `${quotes}`;
          semanticClass = quotes > 0 ? '' : 'delta-zero';
        }
      }

      return `<td style="text-align:center; font-family:var(--font-mono);" class="${semanticClass} ${isBoundary ? 'isda-group-boundary' : ''}">${valStr}</td>`;
    }).join('')}
      </tr>
    `;
  });

  // W.Avg Row
  const wAvgLabel = (dim === 'wins' || dim === 'rfqs') ? 'TOTAL' : 'W.AVG';
  rowsHtml += `
    <tr class="matrix-row-wavg">
      <td style="font-weight:500; color:var(--accent); font-size:12px;">${wAvgLabel}</td>
      ${ordered.map((r, i) => {
    const isBoundary = isGrouped && i === firstNonIsdaIndex;
    let avgStr = '—';
    let avgClass = '';
    if (dim === 'bbg') {
      const val = r.avg_delta_bbg;
      if (val === null || val === undefined) {
        avgStr = '—';
        avgClass = 'delta-zero';
      } else {
        const num = Number(val);
        avgStr = formatCumulativeDelta(val);
        avgClass = num <= 0 ? 'delta-neg' : 'delta-pos';
      }
    } else if (dim === 'best') {
      const val = r.avg_delta_best;
      if (val === null || val === undefined) {
        avgStr = '—';
        avgClass = 'delta-zero';
      } else {
        const num = Number(val);
        avgStr = formatCumulativeDelta(val);
        avgClass = num <= 0 ? 'delta-neg' : 'delta-pos';
      }
    } else if (dim === 'resp') {
      if (r.avg_speed_minutes !== null && r.avg_speed_minutes !== undefined) {
        avgStr = formatMinutesAsTime(r.avg_speed_minutes);
        avgClass = r.avg_speed_minutes > 20 ? 'resp-slow' : r.avg_speed_minutes <= 10 ? 'resp-fast' : '';
      }
    } else if (dim === 'wins') {
      avgStr = `${Number(r.best_quote_count || 0).toFixed(Number(r.best_quote_count) % 1 ? 1 : 0)} / ${r.total_quotes || 0}`;
      avgClass = 'delta-neg';
    } else if (dim === 'rfqs') {
      avgStr = `${r.total_quotes || 0}`;
      avgClass = '';
    }
    return `<td style="text-align:center; font-family:var(--font-mono); font-weight:500;" class="${avgClass} ${isBoundary ? 'isda-group-boundary' : ''}">${avgStr}</td>`;
  }).join('')}
    </tr>
  `;

  // Rank Row
  rowsHtml += `
    <tr class="matrix-row-rank">
      <td style="font-weight:500; color:var(--amber); font-size:12px;">Rank</td>
      ${ordered.map((r, i) => {
    const isBoundary = isGrouped && i === firstNonIsdaIndex;
    const rankVal = dimensionRankByCp[r.cp_name] ?? '-';

    let rankClass = 'cell-rank-pill';
    if (rankVal === 1 || rankVal === '1') rankClass += ' cell-rank-1';
    else if (rankVal === 2 || rankVal === '2') rankClass += ' cell-rank-2';
    else if (rankVal === 3 || rankVal === '3') rankClass += ' cell-rank-3';

    const displayRank = (rankVal && rankVal !== '-') ? `#${rankVal}` : '—';
    return `<td style="text-align:center;" class="${isBoundary ? 'isda-group-boundary' : ''}"><span class="${rankClass}">${displayRank}</span></td>`;
  }).join('')}
    </tr>
  `;

  body.innerHTML = rowsHtml;
}

function renderMonthlyCumulativeDashboard(data) {
  const monthStr = data.month || '2026-08';
  let periodFormatted = data.period_label || monthStr;
  if (!data.period_label) {
    try {
      const [y, m] = monthStr.split('-');
      const dt = new Date(parseInt(y), parseInt(m) - 1, 1);
      periodFormatted = dt.toLocaleString('en-US', { month: 'short', year: 'numeric' });
    } catch (e) { }
  }

  const mLabel = $('#monthlyLabel');
  const mTitle = $('#monthlyTableTitle');
  if (mLabel) mLabel.textContent = periodFormatted;
  if (mTitle) mTitle.textContent = periodFormatted;
  syncCumulativeScopeControls();
  syncAllSortGroupButtons();
  renderMonthlySessionFilters(data);
  updateSummaryMethodNote(data.structure_schema_version === 2);
  renderFlexCumulativeStructurePicker(data);

  const statusEl = $('#monthlyRankingStatus');
  if (statusEl) {
    statusEl.textContent = '';
    statusEl.style.display = 'none';
  }

  const summary = data.summary || {};
  const statSessions = $('#statMonthlySessions');
  const statStructs = $('#statMonthlyStructures');
  const statCPs = $('#statMonthlyActiveCPs');
  const statAvgDelta = $('#statMonthlyAvgDelta');
  const statAvgSpeed = $('#statMonthlyAvgSpeed');

  if (statSessions) statSessions.textContent = `${summary.total_sessions || 0} RFQs`;
  if (statStructs) statStructs.textContent = `${summary.total_structures || 0} Structures`;
  if (statCPs) {
    const rankedCPCount = Array.isArray(data.rankings) ? data.rankings.length : 0;
    statCPs.textContent = `${summary.active_cps_count || 0} / ${rankedCPCount} CPs`;
    statCPs.title = 'Counterparties that submitted at least one quote in the selected scope / counterparties evaluated.';
  }

  if (statAvgDelta) {
    const dVal = summary.raw_avg_market_delta_bbg ?? summary.avg_market_delta_bbg;
    statAvgDelta.textContent = dVal === null || dVal === undefined
      ? '—'
      : `${formatCumulativeDelta(dVal)} $/bbl`;
    statAvgDelta.style.color = dVal === null || dVal === undefined
      ? 'var(--text-muted)' : dVal <= 0 ? 'var(--green)' : dVal <= 0.1 ? 'var(--amber)' : 'var(--red)';
  }

  if (statAvgSpeed) {
    const sVal = summary.raw_avg_market_speed_mins ?? summary.avg_market_speed_mins;
    statAvgSpeed.textContent = formatMinutesAsTime(sVal);
  }

  const deltaCard = $('#marketAvgDeltaCard');
  const speedCard = $('#marketAvgSpeedCard');
  if (deltaCard) {
    deltaCard.title = data.structure_schema_version === 2
      ? 'Average of pooled original eligible quote deltas (CP premium - matching exact-structure Bloomberg premium) across the selected date/session range.'
      : `Formula: Sum(CP premium - matching BBG premium) / eligible quotes. Current scope: ${Number(summary.market_delta_sum || 0).toFixed(2)} / ${summary.market_delta_observation_count || 0}.`;
  }
  if (speedCard) {
    speedCard.title = data.structure_schema_version === 2
      ? 'Average response time across pooled original eligible timed observations in the selected date/session range. Sum of response seconds / timed observations.'
      : `Formula: Sum CP response times / CP-date responses. Current scope: ${formatMinutesAsTime(summary.market_speed_total_mins || 0)} / ${summary.market_speed_observation_count || 0}.`;
  }

  const rankings = data.rankings || [];
  renderMonthlyScoringTable(rankings);
  renderMonthlyHorizontalComparison(rankings);
  renderDimensionMatrixTable(data);
}

function renderFlexCumulativeStructurePicker(data) {
  const container = $('#flexCumulativeStructureFilter');
  if (!container) return;
  const choices = data.structure_choices || [];
  if (!choices.length) {
    container.style.display = 'none';
    container.innerHTML = '';
    return;
  }
  container.style.display = 'flex';
  container.style.alignItems = 'center';
  container.style.flexWrap = 'wrap';
  container.style.gap = '8px';
  container.style.minWidth = '0';
  let picker = $('#flexCumulativeStructurePicker');
  if (!picker) {
    container.innerHTML = '<label for="flexCumulativeStructurePicker" style="font-size:12px;font-weight:500;color:var(--text-secondary);margin-right:6px;white-space:nowrap;">Structure Scope:</label>';
    picker = document.createElement('select');
    picker.id = 'flexCumulativeStructurePicker';
    picker.style.cssText = 'font-size:12px;padding:6px 10px;border-radius:6px;background:var(--bg-card);color:var(--text-primary);border:1px solid var(--border-subtle);width:340px;max-width:100%;min-width:0;text-overflow:ellipsis;';
    picker.addEventListener('input', invalidateCumulativeReport);
    picker.addEventListener('change', () => loadMonthlyCumulativeSummary());
    container.appendChild(picker);
  }
  const currentValue = picker.value || data.selected_structure_key || '';
  picker.innerHTML = '<option value="">All structures</option>';
  picker.title = 'Average across eligible original quote deltas in the selected date/session range; not a package price.';
  const groups = new Map();
  choices.forEach(c => {
    const tenor = c.period_label;
    if (!groups.has(tenor)) {
      const group = document.createElement('optgroup');
      group.label = tenor;
      groups.set(tenor, group);
      picker.appendChild(group);
    }
    const opt = document.createElement('option');
    opt.value = c.key;
    opt.textContent = c.sell_put_strike == null ? `${c.buy_put_strike} Put` : `${c.buy_put_strike}/${c.sell_put_strike} Put Spread`;
    opt.title = c.label;
    if (c.key === currentValue) opt.selected = true;
    groups.get(tenor).appendChild(opt);
  });
}

// ================================================================
// Export Handlers (Excel)
// ================================================================
async function handleExportMasterExcel() {
  if (state.masterExportPending) return;
  const cumulative = Boolean($('#btnViewMonthlyCumulative')?.classList.contains('active'));
  const sessionId = state.session?.session_id;
  const sequence = monthlyRequestSequence;
  const fingerprint = cumulative ? cumulativeFingerprint() : '';
  const reportId = state.lastMonthlyData?.report_id;
  let downloadUrl;
  let fallbackFilename;
  if (cumulative) {
    const problem = cumulativeExportProblem();
    if (problem) {
      syncMasterExcelExport();
      showToast(problem, 'info');
      return;
    }
    downloadUrl = `/api/export-cumulative-excel?report_id=${encodeURIComponent(reportId)}`;
    fallbackFilename = `RFQ_Master_${cumulativeRequestState().monthStr}.xlsx`;
  } else {
    if (state.sessionLoading || !sessionId) {
      showToast('Save this RFQ before exporting its workbook.', 'error');
      return;
    }
    downloadUrl = `/api/export-excel?session_id=${encodeURIComponent(sessionId)}`;
    fallbackFilename = `RFQ_${sessionId}.xlsx`;
  }
  const isCurrent = () => sessionId === state.session?.session_id && !state.sessionLoading
    && cumulative === Boolean($('#btnViewMonthlyCumulative')?.classList.contains('active'))
    && (!cumulative || (sequence === monthlyRequestSequence && reportId === state.lastMonthlyData?.report_id
      && fingerprint === cumulativeFingerprint() && !cumulativeExportProblem()));
  state.masterExportPending = true;
  syncMasterExcelExport();
  try {
    // rfqFetch leaves binary GET responses untouched; mutation JSON handling does not apply.
    const response = await rfqFetch(downloadUrl, { cache: 'no-store' });
    if (!response.ok) {
      const error = await response.json().catch(() => ({}));
      throw new Error(error.detail || error.error || `Export failed (HTTP ${response.status})`);
    }
    if (!isCurrent()) throw new Error('Selection changed. Refresh the analysis and export again.');
    const blob = await response.blob();
    if (!blob.size) throw new Error('Export returned an empty workbook');
    if (!isCurrent()) throw new Error('Selection changed. Refresh the analysis and export again.');
    const disposition = response.headers.get('Content-Disposition') || '';
    const filename = /filename="?([^";]+\.xlsx)"?/i.exec(disposition)?.[1]
      || fallbackFilename;
    const href = URL.createObjectURL(blob);
    const link = document.createElement('a');
    link.href = href;
    link.download = filename;
    document.body.appendChild(link);
    link.click();
    link.remove();
    setTimeout(() => URL.revokeObjectURL(href), 1000);
    showToast('Master Excel Workbook download started.', 'success');
  } catch (error) {
    showToast(`Master Excel export failed: ${error.message}`, 'error');
  } finally {
    state.masterExportPending = false;
    syncMasterExcelExport();
  }
}

// ================================================================
// Utility Helpers
// ================================================================
function formatMonthMMYYYY(monthStr) {
  if (!monthStr) return '';
  const s = String(monthStr).trim();
  const match = s.match(/^(\d{4})-(\d{2})/);
  if (match) {
    return `${match[2]}/${match[1]}`;
  }
  return s;
}

function formatDateDDMMYYYY(dateStr) {
  if (!dateStr) return '';
  const s = String(dateStr).trim();
  const match = s.match(/^(\d{4})-(\d{2})-(\d{2})/);
  if (match) {
    return `${match[3]}-${match[2]}-${match[1]}`;
  }
  const matchCompact = s.match(/^(\d{4})(\d{2})(\d{2})/);
  if (matchCompact) {
    return `${matchCompact[3]}-${matchCompact[2]}-${matchCompact[1]}`;
  }
  return s;
}

function formatDeltaValue(val) {
  if (val === null || val === undefined || isNaN(val)) {
    return { text: '—', style: 'color:var(--text-muted);' };
  }
  const num = Number(val);
  if (Math.abs(num) < 0.0001) {
    return { text: '-', style: 'color:#34d399; font-weight:500;' };
  }
  const text = (num >= 0 ? '+' : '') + num.toFixed(2);
  const style = num <= 0 ? 'color:#34d399;' : num <= 0.1 ? 'color:#fbbf24;' : 'color:#f87171;';
  return { text, style };
}

function rfqDateLabel(rfq) {
  if (!rfq) return 'Undated RFQ';
  const rawDate = rfq.date || rfq.session_id || '';
  if (!rawDate) return 'Undated RFQ';
  const match = String(rawDate).match(/^(\d{4})-(\d{2})-(\d{2})/);
  let dateLabel = formatDateDDMMYYYY(rawDate);
  if (match) {
    const monthNames = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];
    dateLabel = `${match[3]} ${monthNames[Number(match[2]) - 1]} ${match[1]}`;
  }
  let sequence = Number(rfq.display_sequence);
  if (!sequence && typeof sessionPickerData !== 'undefined' && Array.isArray(sessionPickerData)) {
    const found = sessionPickerData.find(s => s && s.session_id === rfq.session_id);
    if (found && found.display_sequence) {
      sequence = Number(found.display_sequence);
    }
  }
  if (!sequence) {
    const idMatch = String(rfq.session_id || '').match(/-(\d+)$/);
    sequence = Number(rfq.exercise_sequence || (idMatch ? idMatch[1] : 1)) || 1;
  }
  return `${dateLabel} RFQ${sequence}`;
}

function rfqDropdownLabel(rfq) {
  return rfqDateLabel(rfq).replace(/ RFQ(\d+)$/, ' · RFQ $1');
}

function rfqSessionDetails(rfq) {
  const label = rfqDateLabel(rfq);
  if (!rfq || typeof RFQDates === 'undefined') return label;
  const sentDay = RFQDates.isoDate(rfq.rfq_t);
  const activityTo = /^\d{4}-\d{2}-\d{2}$/.test(rfq.activity_date_to || '') ? rfq.activity_date_to : '';
  const overnight = Boolean(rfq.date && (sentDay > rfq.date || activityTo > rfq.date));
  if (!sentDay && !overnight) return label;
  const clock = RFQDates.time(rfq.rfq_t, '');
  const nightShift = overnight || (sentDay && clock && (clock < '05:00:00' || clock >= '18:00:00'));
  const sent = sentDay ? RFQDates.dateTime(rfq.rfq_t, '') : (clock ? `${RFQDates.date(rfq.date)} ${clock} MYT` : '');
  const details = [label, ...(nightShift ? ['NS'] : []), ...(sent ? ['Sent ' + sent] : [])];
  if (activityTo && activityTo > (sentDay || rfq.date)) details.push('Activity to ' + RFQDates.date(activityTo) + ' MYT');
  return details.join('\n');
}

function classificationMeta(value) {
  if (value === 'ISDA') return { label: 'ISDA', className: 'badge-isda' };
  if (value === 'Non-ISDA') return { label: 'Non-ISDA', className: 'badge-nonisda' };
  if (value === 'Mixed') return { label: 'Mixed across RFQs', className: 'badge-inactive' };
  return { label: 'Unclassified', className: 'badge-inactive' };
}

function escHtml(str) {
  if (!str) return '';
  const div = document.createElement('div');
  div.textContent = str;
  return div.innerHTML;
}

function showConfirmDialog({ title = 'Confirm Action', message = 'Are you sure?', actionText = 'Confirm', isDanger = true } = {}) {
  return new Promise((resolve) => {
    const modal = $('#confirmModal');
    const titleEl = $('#confirmModalTitleText');
    const msgEl = $('#confirmModalMessage');
    const cancelBtn = $('#confirmModalCancelBtn');
    const actionBtn = $('#confirmModalActionBtn');
    const closeBtn = $('#confirmModalClose');

    if (!modal || !actionBtn) {
      resolve(true);
      return;
    }

    if (titleEl) titleEl.textContent = title;
    if (msgEl) msgEl.textContent = message;
    actionBtn.textContent = actionText;

    actionBtn.className = `btn ${isDanger ? 'btn-danger' : 'btn-primary'}`;

    const cleanup = (result) => {
      modal.classList.remove('visible');
      cancelBtn.onclick = null;
      actionBtn.onclick = null;
      closeBtn.onclick = null;
      resolve(result);
    };

    cancelBtn.onclick = () => cleanup(false);
    closeBtn.onclick = () => cleanup(false);
    actionBtn.onclick = () => cleanup(true);

    modal.classList.add('visible');
  });
}


// ================================================================
// Executive Treasury & Commodity Hedging Analytics Dashboard
// ================================================================
async function renderAnalyticsDashboard(force = false) {
  return window.TreasuryDashboard.render(state.session, {force: force === true});
}

function showToast(message, type = 'success') {
  if (type === 'error') message = globalThis.RFQUI?.errorMessage(message) || message;
  const container = $('#toastContainer');
  if (!container) return;
  if ([...container.children].some(node => node.dataset.message === message)) return;
  const toast = document.createElement('div');
  toast.className = `toast ${type}`;
  toast.dataset.message = message;
  toast.setAttribute('role', type === 'error' ? 'alert' : 'status');
  const text = document.createElement('span');
  text.textContent = message;
  const close = document.createElement('button');
  close.type = 'button'; close.className = 'toast-dismiss'; close.textContent = '×';
  close.setAttribute('aria-label', 'Dismiss notification'); close.addEventListener('click', () => toast.remove());
  toast.append(text, close);
  container.appendChild(toast);
  while (container.children.length > 3) container.firstElementChild.remove();
  let timer;
  const resume = () => { if (type !== 'error') timer = setTimeout(() => toast.remove(), 4500); };
  const pause = () => clearTimeout(timer);
  toast.addEventListener('mouseenter', pause); toast.addEventListener('mouseleave', resume);
  toast.addEventListener('focusin', pause); toast.addEventListener('focusout', resume); resume();
}

function initTheme() {
  window.RFQTheme?.syncControls();
}

function applyTheme(theme) {
  window.RFQTheme?.set(theme);
}
function formatDateDDMMYYYY(dateStr) {
  if (!dateStr) return '';
  const s = String(dateStr).trim();
  const match = s.match(/^(\d{4})-(\d{2})-(\d{2})/);
  if (match) {
    return match[3] + '-' + match[2] + '-' + match[1];
  }
  const matchCompact = s.match(/^(\d{4})(\d{2})(\d{2})/);
  if (matchCompact) {
    return matchCompact[3] + '-' + matchCompact[2] + '-' + matchCompact[1];
  }
  return s;
}

function formatDeltaValue(val) {
  if (val === null || val === undefined || isNaN(val)) {
    return { text: '—', style: 'color:var(--text-muted);' };
  }
  const r = roundHalfUp(val, 2);
  if (r === null) {
    return { text: '—', style: 'color:var(--text-muted);' };
  }
  if (Math.abs(r) === 0) {
    return { text: '-', style: 'color:#34d399; font-weight:500;' };
  }
  const text = (r >= 0 ? '+' : '') + r.toFixed(2);
  const style = r <= 0 ? 'color:#34d399;' : r <= 0.1 ? 'color:#fbbf24;' : 'color:#f87171;';
  return { text, style };
}

function updateMasterSyncBadge(syncResult) {
  const dot = $('#masterSyncDot');
  const text = $('#masterSyncText');
  const badge = $('#masterSyncBadge');
  if (!dot || !text) return;

  if (syncResult && (syncResult.status === 'not_enabled_for_exact_structures' || syncResult.status === 'on_demand')) {
    dot.style.background = '#38bdf8';
    text.textContent = 'Excel: Export (.xlsx)';
    if (badge) badge.title = 'Click to download Master Workbook (.xlsx) for this RFQ session';
    return;
  }

  if (syncResult && syncResult.locked) {
    dot.style.background = '#f59e0b';
    text.textContent = 'Excel: Sync blocked';
  } else if (syncResult && syncResult.success === false) {
    dot.style.background = '#ef4444';
    text.textContent = 'Excel: Sync Failed';
  } else if (syncResult && syncResult.success === true) {
    dot.style.background = '#10b981';
    text.textContent = 'Excel: Synced';
  } else {
    dot.style.background = '#64748b';
    text.textContent = 'Excel: Not checked';
  }
  if (badge) badge.title = syncResult?.path ? `${syncResult.message || ''}\nWorkbook: ${syncResult.path}` : 'Click to sync saved RFQs for the active month';
}

async function handleSyncMasterExcel() {
  if (state.session?.structure_schema_version === 2 || state.session?.structures) {
    showToast('Exporting Master Excel Workbook (.xlsx)...', 'info');
    await handleExportMasterExcel();
    return;
  }
  const dot = $('#masterSyncDot');
  const text = $('#masterSyncText');
  if (dot) dot.style.background = '#3b82f6';
  if (text) text.textContent = 'Excel: Syncing...';

  try {
    const res = await rfqFetch('/api/sync-master-excel', { method: 'POST' });
    const data = await res.json();
    updateMasterSyncBadge(data);
    if (data.status === 'not_enabled_for_exact_structures') {
      showToast(data.message || 'Multi-structure RFQs export on demand via "Export Master Workbook (.xlsx)"', 'info');
    } else if (data.success) {
      showToast(data.message || 'Working workbook synchronized', 'success');
    } else if (data.locked) {
      showToast(data.message, 'warning');
    } else {
      showToast(data.message || 'Sync failed', 'error');
    }
  } catch (err) {
    updateMasterSyncBadge({ success: false });
    showToast('Failed to sync master workbook: ' + err.message, 'error');
  }
}


function toggleTheme() {
  const curr = document.documentElement.getAttribute('data-theme') || 'light';
  applyTheme(curr === 'light' ? 'dark' : 'light');
}

// ================================================================
// Boot
// ================================================================
document.addEventListener('DOMContentLoaded', init);
