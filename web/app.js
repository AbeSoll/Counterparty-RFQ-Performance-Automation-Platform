/**
 * app.js — RFQ Review Dashboard Frontend Logic
 * ==============================================
 * Handles CP selection, parse requests, results display,
 * inline editing, approval, and export.
 */

// ================================================================
// State
// ================================================================
const state = {
  currentResult: null,      // Latest parse result from API
  modifiedFields: new Set(), // Track which cells user edited
  sessionCount: 0,
};

// ================================================================
// DOM Elements
// ================================================================
const $ = (sel) => document.querySelector(sel);
const cpSelect     = $('#cpSelect');
const pasteArea    = $('#pasteArea');
const parseBtn     = $('#parseBtn');
const clearBtn     = $('#clearBtn');
const emptyState   = $('#emptyState');
const statsRow     = $('#statsRow');
const tableContainer = $('#tableContainer');
const quoteTableBody = $('#quoteTableBody');
const tableTag     = $('#tableTag');
const errorsPanel  = $('#errorsPanel');
const errorsList   = $('#errorsList');
const approveGroup = $('#approveGroup');
const approveBtn   = $('#approveBtn');
const exportBtn    = $('#exportBtn');
const historyPanel = $('#historyPanel');
const historyList  = $('#historyList');
const sessionCount = $('#sessionCount');

// ================================================================
// Init
// ================================================================
async function init() {
  // Load supported 15 CPs
  try {
    const res = await fetch('/api/supported-cps');
    const data = await res.json();

    cpSelect.innerHTML = '<option value="">— Select Counterparty —</option>';
    for (const cp of data.cps) {
      const opt = document.createElement('option');
      opt.value = cp;
      opt.textContent = cp;
      cpSelect.appendChild(opt);
    }
  } catch (e) {
    showToast('Failed to load CPs from server', 'error');
  }

  // Enable parse button when both fields have content
  const checkReady = () => {
    parseBtn.disabled = !(cpSelect.value && pasteArea.value.trim());
  };
  cpSelect.addEventListener('change', checkReady);
  pasteArea.addEventListener('input', checkReady);

  // Parse button
  parseBtn.addEventListener('click', handleParse);

  // Keyboard shortcut: Ctrl+Enter to parse
  pasteArea.addEventListener('keydown', (e) => {
    if ((e.ctrlKey || e.metaKey) && e.key === 'Enter') {
      e.preventDefault();
      if (!parseBtn.disabled) handleParse();
    }
  });

  // Clear button
  clearBtn.addEventListener('click', handleClear);

  // Approve button
  approveBtn.addEventListener('click', handleApprove);

  // Export button
  exportBtn.addEventListener('click', handleExport);
}

// ================================================================
// Parse Handler
// ================================================================
async function handleParse() {
  const cpName  = cpSelect.value;
  const rawText = pasteArea.value.trim();

  if (!cpName || !rawText) return;

  // Show loading state
  parseBtn.classList.add('loading');
  parseBtn.disabled = true;

  try {
    const res = await fetch('/api/parse', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ cp_name: cpName, raw_text: rawText }),
    });

    const data = await res.json();

    if (data.error) {
      showToast(data.error, 'error');
      return;
    }

    state.currentResult = data;
    state.modifiedFields.clear();
    renderResults(data);
    showToast(`Parsed ${data.quotes.length}/8 quotes for ${data.cp_name}`, 'success');

  } catch (e) {
    showToast('Parse request failed: ' + e.message, 'error');
  } finally {
    parseBtn.classList.remove('loading');
    parseBtn.disabled = false;
  }
}

// ================================================================
// Render Results
// ================================================================
function renderResults(data) {
  // Hide empty state, show results
  emptyState.style.display = 'none';
  statsRow.style.display = 'grid';
  tableContainer.style.display = 'block';
  approveGroup.style.display = 'flex';

  // Stats
  $('#statCP').textContent = data.cp_name;

  const quoteCount = data.quotes.length;
  const quoteStat = $('#statQuotes');
  quoteStat.textContent = `${quoteCount}/8`;
  quoteStat.className = 'stat-card__value ' +
    (quoteCount === 8 ? 'green' : quoteCount >= 6 ? 'amber' : 'red');

  const conf = Math.round((data.confidence || 0) * 100);
  const confStat = $('#statConfidence');
  confStat.textContent = conf + '%';
  confStat.className = 'stat-card__value ' +
    (conf >= 80 ? 'green' : conf >= 50 ? 'amber' : 'red');

  const confBar = $('#confidenceBar');
  confBar.style.width = conf + '%';
  confBar.className = 'confidence-bar__fill ' +
    (conf >= 80 ? 'high' : conf >= 50 ? 'medium' : 'low');

  const statusStat = $('#statStatus');
  if (data.is_complete && !data.parse_errors.length) {
    statusStat.textContent = '✓ Ready';
    statusStat.className = 'stat-card__value green';
  } else if (quoteCount > 0) {
    statusStat.textContent = '⚠ Review';
    statusStat.className = 'stat-card__value amber';
  } else {
    statusStat.textContent = '✗ Failed';
    statusStat.className = 'stat-card__value red';
  }

  // Errors
  if (data.parse_errors && data.parse_errors.length > 0) {
    errorsPanel.classList.add('visible');
    errorsList.innerHTML = data.parse_errors
      .map(e => `<li>${escHtml(e)}</li>`)
      .join('');
  } else {
    errorsPanel.classList.remove('visible');
  }

  // Table
  tableTag.textContent = `${quoteCount} quotes`;

  // Sort: group by tenor, then -5 before -10
  const tenorOrder = {};
  const sortedQuotes = [...data.quotes].sort((a, b) => {
    const ta = a.tenor;
    const tb = b.tenor;
    if (ta !== tb) return ta.localeCompare(tb);
    return a.band === '-5' ? -1 : 1;
  });

  quoteTableBody.innerHTML = '';
  for (let i = 0; i < sortedQuotes.length; i++) {
    const q = sortedQuotes[i];
    const bandClass = q.band === '-5' ? 'band-5' : 'band-10';
    const bandWidth = (q.atm_strike - q.lower_strike).toFixed(2);

    const row = document.createElement('tr');
    row.innerHTML = `
      <td style="font-weight:700; color:var(--text-primary);">${escHtml(q.tenor)}</td>
      <td><span class="band-tag ${bandClass}">${escHtml(q.band)}</span></td>
      <td><input class="editable" type="number" step="0.01" data-idx="${i}" data-field="atm_strike"   value="${q.atm_strike}"></td>
      <td><input class="editable" type="number" step="0.01" data-idx="${i}" data-field="lower_strike" value="${q.lower_strike}"></td>
      <td><input class="editable" type="number" step="0.01" data-idx="${i}" data-field="premium"      value="${q.premium}"></td>
      <td><input class="editable" type="number" step="0.01" data-idx="${i}" data-field="swap_ref"     value="${q.swap_ref}"></td>
      <td style="font-family:'JetBrains Mono',monospace; font-size:12px; color:var(--text-muted);">${bandWidth}</td>
    `;
    quoteTableBody.appendChild(row);
  }

  // Attach edit listeners
  quoteTableBody.querySelectorAll('.editable').forEach(input => {
    input.addEventListener('input', handleCellEdit);
  });
}

// ================================================================
// Cell Edit Handler
// ================================================================
function handleCellEdit(e) {
  const input = e.target;
  const idx   = parseInt(input.dataset.idx);
  const field = input.dataset.field;
  const val   = parseFloat(input.value);

  if (isNaN(val)) return;

  // Mark as modified
  input.classList.add('modified');
  state.modifiedFields.add(`${idx}.${field}`);

  // Update the underlying data
  const sortedQuotes = [...state.currentResult.quotes].sort((a, b) => {
    if (a.tenor !== b.tenor) return a.tenor.localeCompare(b.tenor);
    return a.band === '-5' ? -1 : 1;
  });

  if (sortedQuotes[idx]) {
    sortedQuotes[idx][field] = val;
  }

  // Recalculate band width in same row
  const row = input.closest('tr');
  if (row) {
    const atmInput   = row.querySelector('[data-field="atm_strike"]');
    const lowerInput = row.querySelector('[data-field="lower_strike"]');
    if (atmInput && lowerInput) {
      const diff = (parseFloat(atmInput.value) - parseFloat(lowerInput.value)).toFixed(2);
      const lastTd = row.querySelector('td:last-child');
      if (lastTd) lastTd.textContent = diff;
    }
  }
}

// ================================================================
// Approve Handler
// ================================================================
async function handleApprove() {
  if (!state.currentResult) return;

  // Collect current values from editable inputs (may have been modified)
  const quotes = [];
  const rows = quoteTableBody.querySelectorAll('tr');
  rows.forEach(row => {
    const tenor = row.querySelector('td:first-child')?.textContent || '';
    const band  = row.querySelector('.band-tag')?.textContent || '';
    const atm   = parseFloat(row.querySelector('[data-field="atm_strike"]')?.value) || 0;
    const lower = parseFloat(row.querySelector('[data-field="lower_strike"]')?.value) || 0;
    const prem  = parseFloat(row.querySelector('[data-field="premium"]')?.value) || 0;
    const swap  = parseFloat(row.querySelector('[data-field="swap_ref"]')?.value) || 0;

    quotes.push({ tenor, band, atm_strike: atm, lower_strike: lower, premium: prem, swap_ref: swap });
  });

  const payload = {
    cp_name: state.currentResult.cp_name,
    confidence: state.currentResult.confidence,
    quotes: quotes,
    modifications: state.modifiedFields.size,
  };

  try {
    const res = await fetch('/api/approve', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    });
    const data = await res.json();

    state.sessionCount = data.session_count;
    sessionCount.textContent = data.session_count;

    // Add to history
    addHistoryItem(payload.cp_name, quotes.length, state.modifiedFields.size);

    showToast(`${payload.cp_name} approved (${quotes.length} quotes)`, 'success');

    // Reset for next CP
    handleClear();
  } catch (e) {
    showToast('Approve failed: ' + e.message, 'error');
  }
}

// ================================================================
// Export Handler
// ================================================================
async function handleExport() {
  try {
    const res = await fetch('/api/export', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
    });
    const data = await res.json();

    // Download as JSON file
    const blob = new Blob([JSON.stringify(data, null, 2)], { type: 'application/json' });
    const url  = URL.createObjectURL(blob);
    const a    = document.createElement('a');
    a.href     = url;
    a.download = `rfq_export_${new Date().toISOString().slice(0,10)}.json`;
    a.click();
    URL.revokeObjectURL(url);

    showToast(`Exported ${data.sessions.length} sessions`, 'success');
  } catch (e) {
    showToast('Export failed: ' + e.message, 'error');
  }
}

// ================================================================
// Clear Handler
// ================================================================
function handleClear() {
  cpSelect.value = '';
  pasteArea.value = '';
  parseBtn.disabled = true;
  state.currentResult = null;
  state.modifiedFields.clear();

  emptyState.style.display = 'flex';
  statsRow.style.display = 'none';
  tableContainer.style.display = 'none';
  approveGroup.style.display = 'none';
  errorsPanel.classList.remove('visible');
}

// ================================================================
// History
// ================================================================
function addHistoryItem(cpName, quoteCount, modifications) {
  historyPanel.style.display = 'block';

  const item = document.createElement('div');
  item.className = 'history-item';
  item.innerHTML = `
    <span class="history-item__cp">${escHtml(cpName)}</span>
    <span class="history-item__info">
      ${quoteCount} quotes${modifications > 0 ? ` · ${modifications} edits` : ''} ·
      ${new Date().toLocaleTimeString()}
    </span>
  `;
  historyList.prepend(item);
}

// ================================================================
// Toast Notifications
// ================================================================
function showToast(message, type = 'success') {
  const container = $('#toastContainer');
  const toast = document.createElement('div');
  toast.className = `toast ${type}`;
  toast.textContent = message;
  container.appendChild(toast);

  setTimeout(() => toast.remove(), 3000);
}

// ================================================================
// Utilities
// ================================================================
function escHtml(str) {
  const div = document.createElement('div');
  div.textContent = str;
  return div.innerHTML;
}

// ================================================================
// Boot
// ================================================================
document.addEventListener('DOMContentLoaded', init);
