/* Exact-strike quote review. DOM edits stay local until explicit approval. */
window.RFQFlexibleQuotes = (() => {
  const fields = ['net_premium', 'buy_leg_premium', 'sell_leg_premium', 'swap_ref'];
  const labels = ['Net', 'Buy leg', 'Sell leg', 'Swap ref'];
  const escape = value => String(value ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;', '<':'&lt;', '>':'&gt;', '"':'&quot;', "'":'&#39;'}[c]));
  const priceDisplay = (field, value) => {
    const text = String(value ?? '');
    return field !== 'swap_ref' && /^[+]?(?:\d+(?:\.\d*)?|\.\d+)$/.test(text) && Number.isFinite(Number(text))
      ? Number(text).toFixed(2) : text;
  };
  const inputPrice = input => {
    if (!input) return '';
    return input.dataset && input.value === input.dataset.displayValue
      ? (input.dataset.exactValue ?? input.value)
      : (input.value ?? '');
  };
  const setInputPrice = (input, value) => {
    if (!input) return;
    const display = priceDisplay(input.dataset?.price, value);
    if (input.dataset) {
      input.dataset.exactValue = String(value ?? '');
      input.dataset.displayValue = display;
    }
    input.value = display;
  };
  const priceAttributes = (field, value) => `value="${escape(priceDisplay(field, value))}" data-exact-value="${escape(value ?? '')}" data-display-value="${escape(priceDisplay(field, value))}" title="${escape(value == null ? '' : 'Full precision: ' + value + '. Focus to edit.')}"`;
  const focusPrice = event => {
    if (event.target.matches('[data-price]')) event.target.value = inputPrice(event.target);
  };
  const blurPrice = event => {
    if (event.target.matches('[data-price]')) setInputPrice(event.target, inputPrice(event.target));
  };
  const strikeLabel = s => typeof RFQStructureSorting !== 'undefined' && RFQStructureSorting.strikeLabel
    ? RFQStructureSorting.strikeLabel(s) : s.product === 'BRENT_APO_PUT' ? s.buy_put_strike + ' Put' : s.buy_put_strike + '/' + s.sell_put_strike;
  const root = () => document.getElementById('flexQuoteReview');
  let draft = null;
  let context = null;
  function formatQuoteClock(raw) {
    const text = String(raw ?? '').trim();
    const match = text.match(/^(\d{2})(\d{2})(\d{2})?$/);
    return match ? `${match[1]}:${match[2]}:${match[3] || '00'}` : /^\d{2}:\d{2}$/.test(text) ? text + ':00' : text;
  }
  const displayedQuoteClock = raw => /^\d{4}-\d{2}-\d{2}[T ]/.test(String(raw || '')) ? String(raw).slice(11, 19) : formatQuoteClock(raw);
  function validQuoteTime(raw) {
    const text = formatQuoteClock(raw);
    if (/^(?:[01]\d|2[0-3]):[0-5]\d:[0-5]\d$/.test(text)) return true;
    return /^\d{4}-\d{2}-\d{2}[T ](?:[01]\d|2[0-3]):[0-5]\d(?::[0-5]\d)?(?:Z|[+-]\d{2}:\d{2})?$/.test(text) && Number.isFinite(Date.parse(text));
  }
  function quoteLatencySeconds(session, raw) {
    if (!session?.date || !session?.rfq_t || !raw) return null;
    let text = formatQuoteClock(raw);
    const blast = /^\d{4}-\d{2}-\d{2}[T ]/.test(session.rfq_t)
      ? Date.parse(/(?:Z|[+-]\d{2}:\d{2})$/.test(session.rfq_t) ? session.rfq_t : session.rfq_t + '+08:00')
      : Date.parse(`${session.date}T${session.rfq_t}+08:00`);
    if (/^\d{2}:\d{2}:\d{2}$/.test(text)) {
      const blastClock = /^\d{4}-\d{2}-\d{2}[T ]/.test(session.rfq_t) ? session.rfq_t.slice(11, 19) : session.rfq_t;
      const actualDate = /^\d{4}-\d{2}-\d{2}[T ]/.test(session.rfq_t) ? RFQDates.isoDate(session.rfq_t) : session.date;
      const nextDay = blastClock >= '18:00:00' && text <= '08:00:00';
      const day = new Date(Date.parse(actualDate + 'T00:00:00Z') + (nextDay ? 86400000 : 0)).toISOString().slice(0, 10);
      text = `${day}T${text}+08:00`;
    } else if (!/(Z|[+-]\d{2}:\d{2})$/.test(text)) text += '+08:00';
    const seconds = (Date.parse(text) - blast) / 1000;
    // A small negative clock skew is unknown, not a 24-hour response.
    return Number.isFinite(seconds) && seconds >= 0 ? seconds : null;
  }
  function eligiblePrice(q) {
    if (!q || ![undefined, null, 'approved'].includes(q.review_status) ||
        (q.terms_confirmed !== undefined && q.terms_confirmed !== true) || q.is_synthetic ||
        ['unverified_order_basis', 'front_office_target', 'executed_trade'].includes(q.pricing_basis)) return false;
    return String(q.quote_type || '').trim().toLowerCase() !== 'order' ||
      (q.review_status === 'approved' && q.terms_confirmed === true);
  }
  function averageQuoteLatency(record, session) {
    const times = (record.quotes || record.candidates || []).filter(eligiblePrice)
      .map(q => quoteLatencySeconds(q.requested_at ? {...session, rfq_t: q.requested_at} : session, q.quoted_at)).filter(v => v !== null);
    if (!times.length) return '—';
    const seconds = Math.round(times.reduce((sum, v) => sum + v, 0) / times.length);
    const hours = Math.floor(seconds / 3600), minutes = Math.floor(seconds % 3600 / 60), rest = seconds % 60;
    return '+' + (hours ? `${hours}h ` : '') + `${minutes}m ${rest}s`;
  }
  function metrics(data, session, saved = false, options = {}) {
    const count = Number(data.coverage?.direct_count ?? (saved ? data.quotes.length : new Set(data.candidates.filter(c => c.mapping_status === 'matched' && !c.conflict).map(c => c.structure_id)).size));
    const total = session.requested_structures.length;
    const status = saved && data.quotes?.some(q => !eligiblePrice(q)) ? 'Review pending' : saved ? 'Approved' : 'Review Required';
    const cells = [['Counterparty', data.cp_name], ['Direct Coverage', `${count}/${total}`],
      ['Review Status', status], ['Turnaround Latency', session.date && session.rfq_t ? averageQuoteLatency(data, session) : options.latency || '—']];
    return `<div class="stats-row flex-quote-metrics">${cells.map(([label, value]) => {
      const valueClass = label === 'Counterparty' ? ' accent' : label === 'Turnaround Latency' ? ' green' : '';
      const sub = label === 'Direct Coverage' ? `${Math.max(0, total - count)} without direct quote` :
        label === 'Review Status' ? (saved ? 'Saved in active RFQ' : 'Review quotes before approval') :
        label === 'Turnaround Latency' ? 'Mean of recorded structure quote times' : '';
      return `<div class="stat-card"><div class="stat-card__label">${label}</div><div class="stat-card__value${valueClass}" ${label === 'Turnaround Latency' ? 'data-quote-latency' : label === 'Direct Coverage' ? 'data-quote-coverage' : ''} title="${escape(value)}">${label === 'Review Status' ? `<span class="review-badge ${status === 'Approved' ? 'ready' : 'review'}">${escape(value)}</span>` : escape(value)}</div>${sub ? `<div class="stat-card__sub" ${label === 'Direct Coverage' ? 'data-quote-missing' : ''}>${escape(sub)}</div>` : ''}</div>`;
    }).join('')}</div>`;
  }

  // Exact decimal preview only; the backend remains authoritative on approval.
  function priceSummary(values, product) {
    const parse = value => {
      if (value == null || String(value).trim() === '') return null;
      const text = String(value).trim();
      if (text.length > 60 || !/^[+]?(?:\d+(?:\.\d*)?|\.\d+)$/.test(text)) throw Error('decimal');
      const [whole, fraction = ''] = text.replace(/^\+/, '').split('.');
      if (fraction.length > 28 || (whole + fraction).replace(/^0+/, '').length > 28) throw Error('precision');
      return {value: BigInt((whole || '0') + fraction), scale: fraction.length};
    };
    try {
      const net = parse(values.net_premium), buy = parse(values.buy_leg_premium), sell = parse(values.sell_leg_premium);
      if (product === 'BRENT_APO_PUT') {
        if (sell) return {label:'Sell leg not applicable to outright put', calculated:null, blocked:true};
        if (net && buy && net.value * 10n ** BigInt(buy.scale) !== buy.value * 10n ** BigInt(net.scale)) return {label:'Outright premium and bought premium disagree', calculated:null, blocked:true};
        const premium = values.net_premium || values.buy_leg_premium;
        return premium ? {label:'Outright bought put premium', effective:premium, calculated:null, blocked:false,
          derived:net ? null : {field:'net_premium', value:premium}} : {label:'Enter outright put premium', calculated:null, blocked:true};
      }
      const scale = Math.max(net?.scale || 0, buy?.scale || 0, sell?.scale || 0);
      const atScale = v => v.value * 10n ** BigInt(scale - v.scale);
      const delta = buy && sell ? atScale(buy) - atScale(sell) : null;
      const asText = value => {
        const negative = value < 0n;
        let text = (negative ? -value : value).toString().padStart(scale + 1, '0');
        if (scale) text = (text.slice(0, -scale) + '.' + text.slice(-scale)).replace(/0+$/, '').replace(/\.$/, '');
        return (negative ? '-' : '') + text;
      };
      let derived = null;
      if (net && buy && !sell) {
        if (atScale(buy) >= atScale(net)) {
          derived = {field: 'sell_leg_premium', value: asText(atScale(buy) - atScale(net))};
        }
      } else if (net && sell && !buy) {
        derived = {field: 'buy_leg_premium', value: asText(atScale(net) + atScale(sell))};
      } else if (buy && sell && !net) {
        if (atScale(buy) >= atScale(sell)) {
          derived = {field: 'net_premium', value: asText(atScale(buy) - atScale(sell))};
        }
      }
      const calculated = delta === null ? null : asText(delta);
      if (delta !== null && delta < 0n) return {label:'Sell leg exceeds buy leg — review required', calculated, derived, blocked:true};
      if (net && delta !== null && atScale(net) !== delta) return {label:'Quoted net retained; differs from legs', calculated, effective:asText(atScale(net)), derived:null, blocked:false, arithmetic_status:'mismatch'};
      if (net) return {label:delta === null ? 'Quoted net · legs optional' : 'Quoted net matches legs', calculated, effective:asText(atScale(net)), derived, blocked:false};
      if (delta !== null) return {label:'Calculated from legs · no quoted net supplied', calculated, effective:calculated, derived, blocked:false};
      return {label:'Enter quoted net or both leg prices', calculated:null, derived, blocked:true};
    } catch (_) { return {label:'Enter valid non-negative decimal prices', calculated:null, derived:null, blocked:true}; }
  }

  function updateRow(tr, autoDerive = false) {
    let values = Object.fromEntries(fields.map(f => {
      const input = tr.querySelector(`[data-price="${f}"]`);
      return [f, tr.dataset?.saved === 'true' && !input?.classList?.contains('modified')
        ? tr.originalValues[f] : inputPrice(input)];
    }));
    let summary = priceSummary(values, tr.dataset.product);
    if (autoDerive && summary.derived) {
      const targetInput = tr.querySelector(`[data-price="${summary.derived.field}"]`);
      if (targetInput && !targetInput.value.trim()) {
        setInputPrice(targetInput, summary.derived.value);
        targetInput.classList.add('modified');
        values[summary.derived.field] = summary.derived.value;
        summary = priceSummary(values, tr.dataset.product);
      }
    }
    const hasDiff = summary.arithmetic_status === 'mismatch';
    tr.dataset.priceBlocked = String(summary.blocked);
    const arith = tr.querySelector('[data-arithmetic]');
    if (arith) {
      arith.textContent = (summary.blocked || hasDiff) ? summary.label : '';
      arith.title = summary.label;
      if (arith.style) arith.style.color = summary.blocked ? 'var(--danger, #ef4444)' : 'var(--warning, #f59e0b)';
    }
    const calc = tr.querySelector('[data-calculated]');
    if (calc) {
      calc.textContent = (summary.blocked || hasDiff) && summary.calculated !== null ? `Calculated: ${priceDisplay('net_premium', summary.calculated)}` : '';
      calc.title = summary.calculated || '';
    }
    if (draft?.entry_mode === 'manual' && fields.every(f => !tr.querySelector(`[data-price="${f}"]`).value.trim())) {
      if (arith) arith.textContent = '';
      if (calc) calc.textContent = '';
    }
  }

  function reset() {
    draft = context = null;
    if (root()) { root().onchange = root().oninput = root().onfocusin = root().onfocusout = null; root().replaceChildren(); root().hidden = true; }
  }

  function structureOptions(selected = '') {
    const periods = new Map((context?.session?.delivery_periods || []).map(p => [p.period_id, p]));
    const sorting = (typeof RFQStructureSorting !== 'undefined') ? RFQStructureSorting : (typeof window !== 'undefined' ? window.RFQStructureSorting : null);
    const structures = (sorting && sorting.sortExactStructuresForDisplay && context?.session?.requested_structures && context?.session?.delivery_periods)
      ? sorting.sortExactStructuresForDisplay(context.session.requested_structures, context.session.delivery_periods)
      : (context?.session?.requested_structures || []);
    return '<option value="">Choose requested structure</option>' + structures.map(s => {
      const p = periods.get(s.period_id);
      const qty = p?.monthly_quantities_bbl || [];
      const qtyLabel = new Set(qty).size === 1 ? `${Number(qty[0]).toLocaleString('en-US')} bbl/m` : 'Varied / unknown quantity';
      return `<option value="${escape(s.structure_id)}" ${selected === s.structure_id ? 'selected' : ''}>${escape(p?.label || '')} · ${escape(strikeLabel(s))} · ${escape(qtyLabel)}</option>`;
    }).join('');
  }

  function row(candidate, manual = false, idx = 0) {
    const tr = document.createElement('tr');
    const id = manual ? '' : candidate.candidate_id;
    const rowName = id || candidate.structure_id || 'manual quote';
    tr.dataset.candidateId = id;
    tr.dataset.sortIndex = String(idx);
    tr.originalValues = {...(candidate.values || {})};

    const structMap = new Map((context?.session?.requested_structures || []).map(s => [s.structure_id, s]));
    const periods = new Map((context?.session?.delivery_periods || []).map(p => [p.period_id, p]));
    const periodByLabel = new Map((context?.session?.delivery_periods || []).map(p => [p.label, p]));

    const s = candidate.structure_id ? structMap.get(candidate.structure_id) : null;
    const p = s ? periods.get(s.period_id) : (candidate.period_id ? periods.get(candidate.period_id) : periodByLabel.get(candidate.period_label));
    const periodId = p?.period_id || s?.period_id || candidate.period_id || '';
    const buyStrike = s?.buy_put_strike ?? candidate.buy_put_strike;
    const sellStrike = s?.sell_put_strike ?? candidate.sell_put_strike;
    const pair = (buyStrike != null && sellStrike != null && String(buyStrike) !== '' && String(sellStrike) !== '')
      ? `${buyStrike}/${sellStrike}` : s?.product === 'BRENT_APO_PUT' ? strikeLabel(s)
      : '';

    tr.dataset.periodId = periodId;
    tr.dataset.pair = pair;
    tr.dataset.product = s?.product || candidate.product || 'BRENT_APO_PUT_SPREAD';

    const manualEntry = draft.entry_mode === 'manual';
    const status = manual ? (manualEntry ? 'Manual entry · leave unquoted prices blank' : 'Manual mapping') : candidate.conflict ? 'Conflicting quotes — choose one' :
      candidate.mapping_status !== 'matched' ? candidate.mapping_status.replaceAll('_', ' ') :
      candidate.warnings.filter(w => !w.startsWith('Net ') && !w.includes('premium')).join(' · ');
    const evidence = manualEntry ? 'User-entered quote' : manual ? `<select class="editable" data-source-line aria-label="Original source line" style="font-size:11.5px; max-width:180px;"><option value="">Source line</option>${draft.source_lines.filter(l => l.text.trim()).map(l => `<option value="${l.line}">${l.line}: ${escape(l.text.slice(0, 50))}</option>`).join('')}</select>` :
      `<div style="font-size:12px; font-weight:600; color:var(--text-primary);">Line ${candidate.source_lines.join(', ')}</div><div style="font-size:11px; color:var(--text-muted); font-family:var(--font-mono); margin-top:2px;">${escape(candidate.quoted_at ? candidate.quoted_at.slice(11, 19) + ' MYT*' : 'Quote time not supplied')}</div>`;

    tr.innerHTML = `
      <td style="vertical-align:top;">
        <select class="editable" data-structure aria-label="Requested structure for ${escape(id || 'manual quote')}" style="font-weight:700; color:var(--text-primary); text-align:left; width:auto; max-width:240px; padding:4px 6px;">${structureOptions(candidate.structure_id)}</select>
        ${manual ? '' : `<div style="font-size:11px; color:var(--text-muted); margin-top:3px;">${escape(candidate.period_label + ' · ' + strikeLabel(candidate) + ' in source')}</div>`}
        ${status ? `<div class="flex-quote-status" style="font-size:11px; margin-top:2px;">${escape(status)}</div>` : ''}
        <div data-arithmetic style="font-size:11px; color:var(--danger, #ef4444); font-weight:600; margin-top:2px;"></div>
      </td>
      <td style="vertical-align:top;">
        <input class="editable font-mono" style="color:var(--accent); font-weight:700; font-size:13px;" type="text" inputmode="decimal" data-price="net_premium" aria-label="${tr.dataset.product === 'BRENT_APO_PUT' ? 'Put premium' : 'Net'} for ${escape(rowName)}" ${priceAttributes('net_premium', candidate.values?.net_premium)} placeholder="—">
        <div data-calculated style="font-size:10.5px; color:var(--text-secondary); font-family:var(--font-mono); text-align:center; margin-top:2px;"></div>
      </td>
      <td style="vertical-align:top;">
        <input class="editable font-mono" style="color:var(--text-primary); font-weight:600; font-size:12.5px;" type="text" inputmode="decimal" data-price="buy_leg_premium" aria-label="Buy leg for ${escape(rowName)}" ${priceAttributes('buy_leg_premium', candidate.values?.buy_leg_premium)} placeholder="—">
      </td>
      <td style="vertical-align:top;">
        <input class="editable font-mono" style="color:var(--text-primary); font-weight:600; font-size:12.5px;" type="text" inputmode="decimal" data-price="sell_leg_premium" aria-label="Sell leg for ${escape(rowName)}" ${priceAttributes('sell_leg_premium', candidate.values?.sell_leg_premium)} placeholder="—">
      </td>
      <td style="vertical-align:top;">
        <input class="editable font-mono" style="color:var(--text-primary); font-weight:600; font-size:12.5px;" type="text" inputmode="decimal" data-price="swap_ref" aria-label="Swap ref for ${escape(rowName)}" ${priceAttributes('swap_ref', candidate.values?.swap_ref)} placeholder="—">
      </td>
      <td><input class="editable font-mono flex-quote-time" type="text" data-quoted-at aria-label="Quote time MYT for ${escape(rowName)}" value="${escape(displayedQuoteClock(candidate.quoted_at) || draft.rfq_a || '')}" placeholder="HH:MM:SS"><small class="flex-quote-time-note">${candidate.quoted_at ? escape(RFQDates.date(candidate.quoted_at.slice(0, 10))) + ' · source clock' : 'Arrival default — confirm or edit'} · MYT</small></td>
      <td style="vertical-align:top;">${evidence}</td>`;
    if (tr.dataset.product === 'BRENT_APO_PUT') { const input = tr.querySelector('[data-price="sell_leg_premium"]'); input.disabled = true; input.placeholder = 'N/A'; }
    updateRow(tr, true);
    return tr;
  }

  function selections() {
    return [...root().querySelectorAll('tbody tr')].map(tr => {
      const values = {...tr.originalValues, ...Object.fromEntries(fields.map(f => [f, inputPrice(tr.querySelector(`[data-price="${f}"]`)).trim() || null]))};
      const choice = {
        structure_id: tr.querySelector('[data-structure]').value,
        values,
        change_confirmed: true
      };
      if (tr.dataset.candidateId) choice.candidate_id = tr.dataset.candidateId;
      else if (draft.entry_mode !== 'manual') choice.source_line = Number(tr.querySelector('[data-source-line]').value);
      const timeInput = tr.querySelector('[data-quoted-at]');
      if (draft.entry_mode === 'manual' || timeInput.classList.contains('modified')) choice.quoted_at = formatQuoteClock(timeInput.value);
      return choice;
    }).filter(c => c.structure_id && (draft.entry_mode !== 'manual' || fields.some(f => c.values[f] !== null && c.values[f] !== undefined)));
  }

  function updateCount() {
    const choices = selections();
    const ids = choices.map(c => c.structure_id);
    const duplicate = ids.length !== new Set(ids).size;
    root().querySelector('[data-count]').textContent = `${choices.length} / ${draft.expected_count} quotes${duplicate ? ' · Duplicate structure selected' : ''}`;
    const selectedRows = [...root().querySelectorAll('tbody tr')].filter(tr => tr.querySelector('[data-structure]').value &&
      (draft.entry_mode !== 'manual' || fields.some(f => tr.querySelector(`[data-price="${f}"]`).value.trim())));
    const invalid = selectedRows.some(tr => tr.dataset.priceBlocked === 'true' || !validQuoteTime(tr.querySelector('[data-quoted-at]').value));
    const validCount = selectedRows.filter(tr => tr.dataset.priceBlocked !== 'true').length;
    const coverage = root().querySelector('[data-quote-coverage]');
    if (coverage) coverage.textContent = `${validCount}/${draft.expected_count}`;
    const missing = root().querySelector('[data-quote-missing]');
    if (missing) missing.textContent = `${Math.max(0, draft.expected_count - validCount)} without direct quote`;
    const latency = root().querySelector('[data-quote-latency]');
    if (latency) latency.textContent = averageQuoteLatency({quotes: selectedRows.map(tr => {
      const candidate = draft.candidates.find(c => c.candidate_id === tr.dataset.candidateId);
      const input = tr.querySelector('[data-quoted-at]');
      return {quoted_at: input.classList.contains('modified') ? input.value : candidate?.quoted_at || input.value};
    })}, context.session);
    root().querySelector('[data-save]').disabled = !choices.length || duplicate || invalid ||
      !root().querySelector('[data-confirm]').checked || context.readOnly;
  }

  function render(data, options) {
    draft = data;
    context = options;
    const panel = root();
    panel.hidden = false;
    const sorting = (typeof RFQStructureSorting !== 'undefined') ? RFQStructureSorting : (typeof window !== 'undefined' ? window.RFQStructureSorting : null);
    const sortedPeriods = (sorting && sorting.sortPeriodsForDisplay && options?.session?.delivery_periods)
      ? sorting.sortPeriodsForDisplay(options.session.delivery_periods)
      : (options?.session?.delivery_periods || []);

    const pairSet = new Set();
    (options?.session?.requested_structures || []).forEach(s => {
      if (s.buy_put_strike != null) {
        pairSet.add(strikeLabel(s));
      }
    });
    (data?.candidates || []).forEach(c => {
      if (c.buy_put_strike != null && c.sell_put_strike != null) {
        pairSet.add(`${c.buy_put_strike}/${c.sell_put_strike}`);
      }
    });
    const distinctPairs = Array.from(pairSet).sort((a, b) => {
      const [b1, s1 = 0] = a.split('/').map(parseFloat);
      const [b2, s2 = 0] = b.split('/').map(parseFloat);
      return (b1 - b2) || (s1 - s2);
    });

    panel.innerHTML = `${metrics(data, options.session, false, options)}
      <div class="table-container" style="margin-bottom:16px;">
        <div class="table-header"><div><div class="table-header__title">${escape(data.cp_name)} · ${data.entry_mode === 'manual' ? 'Enter Quotes Manually' : 'Review Quotes'}</div>
          <div class="table-header__sub">USD/bbl · Put spread: buy − sell. Outright put: bought premium only.</div></div>
          <div class="table-header__tag" data-count role="status"></div></div>
        <div class="flex-review-toolbar flex-quote-filter-bar" style="display:flex; justify-content:space-between; align-items:center; padding:10px 14px; border-bottom:1px solid var(--border-subtle, rgba(255,255,255,0.08)); flex-wrap:wrap; gap:12px;">
          <div style="display:flex; align-items:center; gap:12px; flex-wrap:wrap;">
            <label style="font-size:12px; color:var(--text-secondary); display:flex; align-items:center; gap:6px; margin:0;">
              Tenor:
              <select class="input-field" data-filter-tenor data-period aria-label="Filter review by tenor" style="padding:4px 8px; font-size:12px;">
                <option value="">All tenors</option>
                ${sortedPeriods.map(p => `<option value="${escape(p.period_id)}">${escape(p.label)}</option>`).join('')}
              </select>
            </label>
            <label style="font-size:12px; color:var(--text-secondary); display:flex; align-items:center; gap:6px; margin:0;">
              Strike pair:
              <select class="input-field" data-filter-pair aria-label="Filter review by strike pair" style="padding:4px 8px; font-size:12px;">
                <option value="">All strike pairs</option>
                ${distinctPairs.map(pr => `<option value="${escape(pr)}">${escape(pr)}</option>`).join('')}
              </select>
            </label>
            <span data-filter-count class="text-muted font-mono" style="font-size:11.5px;"></span>
          </div>
          <div>
            <button type="button" class="btn btn-secondary btn-sm" data-manual>${data.entry_mode === 'manual' ? 'Add quote row' : 'Add manual mapping'}</button>
          </div>
        </div>
        <div class="matrix-table-wrap parser-table-scroll flex-review-table" tabindex="0" aria-label="Exact-strike quote review table"><table><thead><tr>
          <th style="min-width:140px; text-align:left; cursor:pointer; user-select:none;" data-sort-header title="Click to sort by Tenor & Strikes">Delivery Period · Strikes <span data-sort-indicator style="font-size:10px; margin-left:4px;">▲</span></th><th>${context?.session?.requested_structures?.some(s => s.product === 'BRENT_APO_PUT') ? 'Premium' : 'Net'}</th><th>Buy Leg</th><th>Sell Leg</th><th>Swap Ref</th><th>Quote time (MYT)</th><th>Source</th></tr></thead><tbody></tbody></table></div>
      </div>
      <details class="flex-review-source"><summary>${data.entry_mode === 'manual' ? 'Manual source note (optional)' : `Original message & unmapped text (${data.unmapped_lines.length})`}</summary>
      ${data.entry_mode === 'manual' ? '<textarea class="input-field" data-source-note maxlength="2000" aria-label="Manual quote source note" placeholder="Optional: chat reference or trade recap; keep indicative and execution prices separate"></textarea>' : ''}
      <pre>${data.source_lines.map(l => `${l.line}: ${escape(l.text)}`).join('\n')}</pre>
      ${data.unmapped_lines.length ? `<p>Inspect unmapped lines: ${data.unmapped_lines.map(l => l.source_line).join(', ')}. Use manual mapping only when the meaning is confirmed.</p>` : ''}</details>
      <label class="flex-review-confirm"><input type="checkbox" data-confirm> I checked the selected structures, USD/bbl units, quote times and terms against the source. Approval records quotes; it does not execute a trade.</label>
      <p class="flex-review-error" data-error role="alert"></p>
      <div class="flex-review-actions"><button type="button" class="btn btn-primary" data-save disabled>✓ Approve selected quotes</button></div>`;

    const tbody = panel.querySelector('tbody');
    const sortedCandidates = (sorting && sorting.sortCandidatesForDisplay)
      ? sorting.sortCandidatesForDisplay(data.candidates, options.session)
      : (data.candidates || []);
    if (data.entry_mode === 'manual') {
      const requested = sorting ? sorting.sortExactStructuresForDisplay(options.session.requested_structures, options.session.delivery_periods) : options.session.requested_structures;
      requested.forEach((s, idx) => tbody.appendChild(row({structure_id: s.structure_id}, true, idx)));
    } else {
      sortedCandidates.forEach((c, idx) => tbody.appendChild(row(c, false, idx)));
      if (!sortedCandidates.length) tbody.appendChild(row({}, true, 0));
    }

    let currentFilterTenor = '';
    let currentFilterPair = '';
    let sortDirection = 'asc';

    function applyFilters() {
      const rows = tbody?.querySelectorAll ? Array.from(tbody.querySelectorAll('tr')) : [];
      let visibleCount = 0;
      rows.forEach(r => {
        const matchTenor = !currentFilterTenor || r.dataset?.periodId === currentFilterTenor;
        const matchPair = !currentFilterPair || r.dataset?.pair === currentFilterPair;
        const show = matchTenor && matchPair;
        r.hidden = !show;
        if (show) visibleCount++;
      });
      const filterCountEl = panel.querySelector?.('[data-filter-count]');
      if (filterCountEl) {
        if (currentFilterTenor || currentFilterPair) {
          filterCountEl.textContent = `Showing ${visibleCount} of ${rows.length} quotes`;
        } else {
          filterCountEl.textContent = '';
        }
      }
    }

    const tenorFilter = panel.querySelector?.('[data-filter-tenor]');
    if (tenorFilter?.addEventListener) {
      tenorFilter.addEventListener('change', e => {
        currentFilterTenor = e.target.value;
        applyFilters();
      });
    }

    const pairFilter = panel.querySelector?.('[data-filter-pair]');
    if (pairFilter?.addEventListener) {
      pairFilter.addEventListener('change', e => {
        currentFilterPair = e.target.value;
        applyFilters();
      });
    }

    const sortHeader = panel.querySelector?.('[data-sort-header]');
    if (sortHeader?.addEventListener) {
      sortHeader.addEventListener('click', () => {
        sortDirection = sortDirection === 'asc' ? 'desc' : 'asc';
        const indicator = panel.querySelector?.('[data-sort-indicator]');
        if (indicator) indicator.textContent = sortDirection === 'asc' ? '▲' : '▼';
        if (tbody) {
          const rows = tbody.querySelectorAll ? Array.from(tbody.querySelectorAll('tr')) : [];
          rows.sort((a, b) => {
            const idxA = Number(a.dataset?.sortIndex || 0);
            const idxB = Number(b.dataset?.sortIndex || 0);
            return sortDirection === 'asc' ? idxA - idxB : idxB - idxA;
          });
          rows.forEach(r => tbody.appendChild(r));
        }
      });
    }

    const manualBtn = panel.querySelector?.('[data-manual]');
    if (manualBtn?.addEventListener) {
      manualBtn.addEventListener('click', () => {
        const rowCount = tbody.querySelectorAll ? tbody.querySelectorAll('tr').length : 0;
        const added = row({}, true, rowCount);
        tbody.appendChild(added);
        if (tenorFilter) tenorFilter.value = '';
        if (pairFilter) pairFilter.value = '';
        currentFilterTenor = '';
        currentFilterPair = '';
        applyFilters();
        added.querySelector?.('[data-structure]')?.focus?.();
        updateCount();
      });
    }

    panel.oninput = event => {
      if (event.target.matches('[data-price], [data-quoted-at]')) {
        event.target.classList.add('modified');
        if (event.target.matches('[data-price]')) {
          delete event.target.dataset.displayValue;
          updateRow(event.target.closest('tr'), true);
        }
        const confirmEl = panel.querySelector?.('[data-confirm]');
        if (confirmEl) confirmEl.checked = false;
        updateCount();
      }
    };

    panel.onfocusin = focusPrice;
    panel.onfocusout = event => {
      blurPrice(event);
      if (event.target.matches('[data-quoted-at]')) {
        event.target.value = formatQuoteClock(event.target.value);
        event.target.setAttribute('aria-invalid', String(!validQuoteTime(event.target.value)));
      }
    };

    panel.onchange = event => {
      if (event.target.matches('[data-structure]')) {
        const rowEl = event.target.closest('tr');
        const structMap = new Map((options?.session?.requested_structures || []).map(s => [s.structure_id, s]));
        const selected = structMap.get(event.target.value);
        if (rowEl) {
          rowEl.dataset.periodId = selected?.period_id || '';
          rowEl.dataset.pair = selected ? strikeLabel(selected) : '';
          rowEl.dataset.product = selected?.product || '';
          const sell = rowEl.querySelector('[data-price="sell_leg_premium"]');
          sell.disabled = selected?.product === 'BRENT_APO_PUT';
          sell.placeholder = sell.disabled ? 'N/A' : '—';
          updateRow(rowEl, false);
        }
        const confirmEl = panel.querySelector?.('[data-confirm]');
        if (confirmEl) confirmEl.checked = false;
        applyFilters();
      } else if (event.target.matches('[data-source-line]')) {
        const confirmEl = panel.querySelector?.('[data-confirm]');
        if (confirmEl) confirmEl.checked = false;
      }
      updateCount();
    };

    panel.querySelector?.('[data-save]')?.addEventListener?.('click', async event => {
      const button = event.currentTarget;
      button.disabled = true;
      const error = panel.querySelector?.('[data-error]');
      if (error) error.textContent = '';
      try {
        await options.approve({cp_name: data.cp_name, parse_id: data.parse_id,
          rfq_id: data.rfq_id, rfq_revision: data.rfq_revision,
          terms_confirmed: panel.querySelector?.('[data-confirm]')?.checked,
          review_note: panel.querySelector?.('[data-source-note]')?.value || '', selections: selections()});
      } catch (err) {
        if (error) error.textContent = err.message;
        updateCount();
      }
    });

    if (options.readOnly && panel.querySelectorAll) {
      panel.querySelectorAll('input, select, button').forEach(el => el.disabled = true);
    }
    updateCount();
  }

  function saved(record, session, options = {}) {
    reset();
    const panel = root();
    panel.hidden = false;
    const structures = new Map((session?.requested_structures || []).map(s => [s.structure_id, s]));
    const periods = new Map((session?.delivery_periods || []).map(p => [p.period_id, p]));
    const sorting = (typeof RFQStructureSorting !== 'undefined') ? RFQStructureSorting : (typeof window !== 'undefined' ? window.RFQStructureSorting : null);
    const sortedQuotes = (sorting && sorting.sortQuotesForDisplay)
      ? sorting.sortQuotesForDisplay(record.quotes, session)
      : (record?.quotes || []);

    const sortedPeriods = (sorting && sorting.sortPeriodsForDisplay && session?.delivery_periods)
      ? sorting.sortPeriodsForDisplay(session.delivery_periods)
      : (session?.delivery_periods || []);

    const pairSet = new Set();
    (session?.requested_structures || []).forEach(s => {
      if (s.buy_put_strike != null) {
        pairSet.add(strikeLabel(s));
      }
    });
    (record?.quotes || []).forEach(q => {
      const s = structures.get(q.structure_id);
      const b = s?.buy_put_strike ?? q.buy_put_strike;
      const k = s?.sell_put_strike ?? q.sell_put_strike;
      if (b != null && k != null) pairSet.add(`${b}/${k}`);
    });
    const distinctPairs = Array.from(pairSet).sort((a, b) => {
      const [b1, s1 = 0] = a.split('/').map(parseFloat);
      const [b2, s2 = 0] = b.split('/').map(parseFloat);
      return (b1 - b2) || (s1 - s2);
    });

    panel.innerHTML = `${metrics(record, session, true, options)}
      <div class="table-container" style="margin-bottom:16px;">
        <div class="table-header"><div><div class="table-header__title">${escape(record.cp_name)} · Saved Quotes</div>
          <div class="table-header__sub">USD/bbl · ${escape(record.response_coverage || 'Saved response')}</div></div>
          <div class="table-header__tag">${record.quotes.length} / ${(session?.requested_structures || []).length} quotes</div></div>
        <div class="flex-review-toolbar flex-quote-filter-bar" style="display:flex; justify-content:space-between; align-items:center; padding:10px 14px; border-bottom:1px solid var(--border-subtle, rgba(255,255,255,0.08)); flex-wrap:wrap; gap:12px;">
          <div style="display:flex; align-items:center; gap:12px; flex-wrap:wrap;">
            <label style="font-size:12px; color:var(--text-secondary); display:flex; align-items:center; gap:6px; margin:0;">
              Tenor:
              <select class="input-field" data-filter-tenor aria-label="Filter saved quotes by tenor" style="padding:4px 8px; font-size:12px;">
                <option value="">All tenors</option>
                ${sortedPeriods.map(p => `<option value="${escape(p.period_id)}">${escape(p.label)}</option>`).join('')}
              </select>
            </label>
            <label style="font-size:12px; color:var(--text-secondary); display:flex; align-items:center; gap:6px; margin:0;">
              Strike pair:
              <select class="input-field" data-filter-pair aria-label="Filter saved quotes by strike pair" style="padding:4px 8px; font-size:12px;">
                <option value="">All strike pairs</option>
                ${distinctPairs.map(pr => `<option value="${escape(pr)}">${escape(pr)}</option>`).join('')}
              </select>
            </label>
            <span data-filter-count class="text-muted font-mono" style="font-size:11.5px;"></span>
          </div>
        </div>
        <div class="matrix-table-wrap parser-table-scroll flex-review-table" tabindex="0"><table><thead><tr><th style="min-width:140px; text-align:left; cursor:pointer; user-select:none;" data-sort-header title="Click to sort by Tenor & Strikes">Period · Strikes <span data-sort-indicator style="font-size:10px; margin-left:4px;">▲</span></th><th>${session?.requested_structures?.some(s => s.product === 'BRENT_APO_PUT') ? 'Premium' : 'Net'}</th><th>Buy Leg</th><th>Sell Leg</th><th>Swap Ref</th><th>Message Time</th><th>Status</th></tr></thead><tbody>${sortedQuotes.map((q, idx) => {
          const s = structures.get(q.structure_id);
          const calculated = q.net_basis === 'derived_from_legs';
          const net = q.effective_net ?? q.net_premium;
          const basis = s?.product === 'BRENT_APO_PUT' ? 'Outright bought put premium' : calculated ? 'Net derived from reviewed leg prices' : 'Net recorded from source';
          const period = periods.get(s?.period_id);
          const periodId = s?.period_id || q.period_id || '';
          const buyVal = s?.buy_put_strike ?? q.buy_put_strike;
          const sellVal = s?.sell_put_strike ?? q.sell_put_strike;
          const pair = (buyVal != null && sellVal != null && String(buyVal) !== '' && String(sellVal) !== '') ? `${buyVal}/${sellVal}` : s?.product === 'BRENT_APO_PUT' ? strikeLabel(s) : '';
          const periodLabel = period?.label || s?.period_label || q.period_label || periodId;

          return `<tr data-id="${escape(q.structure_id)}" data-period-id="${escape(periodId)}" data-pair="${escape(pair)}" data-sort-index="${idx}" data-saved="true" data-product="${escape(s?.product || '')}">
            <td style="font-weight:700; color:var(--text-primary);">${escape(periodLabel)} · ${escape(s ? strikeLabel(s) : buyVal + '/' + sellVal)}</td>
            ${fields.map((f, index) => {
              const val = index === 0 ? net : q[f];
              return `<td class="font-mono flex-net" title="${index === 0 ? basis : labels[index]}">${options.update
                ? `<input class="editable font-mono" type="text" inputmode="decimal" data-price="${f}" aria-label="${s?.product === 'BRENT_APO_PUT' && index === 0 ? 'Put premium' : labels[index]} for ${escape(q.structure_id)}" ${priceAttributes(f, val)} placeholder="${s?.product === 'BRENT_APO_PUT' && f === 'sell_leg_premium' ? 'N/A' : '—'}" ${s?.product === 'BRENT_APO_PUT' && f === 'sell_leg_premium' ? 'disabled' : ''}>`
                : escape(val == null ? '—' : priceDisplay(f, val))}${index === 0 ? '<div data-arithmetic class="flex-quote-edit-error"></div><div data-calculated></div>' : ''}</td>`;
            }).join('')}
            <td class="font-mono" title="${escape(q.quoted_at ? RFQDates.dateTime(q.quoted_at) : 'No quote time recorded')} · ${escape(q.timestamp_basis || 'Unknown time basis')}">${options.update ? `<input class="editable font-mono flex-quote-time" type="text" data-quoted-at aria-label="Quote time MYT for ${escape(q.structure_id)}" value="${escape(displayedQuoteClock(q.quoted_at))}" placeholder="HH:MM:SS">` : escape(q.quoted_at ? displayedQuoteClock(q.quoted_at) + ' MYT' : 'Not recorded')}<small class="flex-quote-time-note">${escape(/^\d{4}-\d{2}-\d{2}[T ]/.test(q.quoted_at || '') ? RFQDates.date(q.quoted_at.slice(0, 10)) : 'Date inferred / not recorded')} · ${escape(!q.quoted_at ? 'Time not recorded' : q.timestamp_basis === 'user_provided_arrival_MYT' ? 'Arrival supplied by user' : q.timestamp_basis === 'user_entered_quote_time_MYT' ? 'Time supplied by user' : q.timestamp_basis ? 'Source time' : 'Basis not recorded')}</small></td>
            <td style="font-size:12px; color:var(--text-secondary);">${escape(String(q.quote_type || '').trim().toLowerCase() === 'order' ? (eligiblePrice(q) ? 'Order · confirmed CP quote' : 'Order · review pending') : q.review_status)}</td>
          </tr>`;
        }).join('')}</tbody></table></div>
      </div>
      <div class="approval-status ${record.quotes.some(q => !eligiblePrice(q)) ? 'is-review' : 'is-ready'}" style="margin-bottom:16px;">
        <div class="approval-status__title">${record.quotes.some(q => !eligiblePrice(q)) ? 'Review pending' : 'Approved &amp; Verified'}</div>
        <ul class="approval-status__reasons"><li>${record.quotes.some(q => !eligiblePrice(q)) ? 'Records pending confirmation are saved but excluded from CP price comparisons.' : "This counterparty's quotes have been reviewed and approved for the active RFQ."}</li></ul>
      </div>
      <details class="flex-review-source"><summary>Saved source evidence</summary>${(record.source_messages || [{raw_text: record.raw_text}]).map(m => `<p>${m.entry_mode === 'manual' ? 'Manual entry' : 'Parsed message'}</p><pre>${escape(m.raw_text)}${m.review_note ? '\nReview note: ' + escape(m.review_note) : ''}</pre>`).join('')}</details>
      <p class="flex-review-error" data-edit-error role="alert"></p>`;

    if (typeof panel.querySelector === 'function') {
      let currentFilterTenor = '';
      let currentFilterPair = '';
      let sortDirection = 'asc';

      const applySavedFilters = () => {
        const rows = panel.querySelectorAll ? Array.from(panel.querySelectorAll('tbody tr')) : [];
        let visibleCount = 0;
        rows.forEach(r => {
          const matchTenor = !currentFilterTenor || r.dataset?.periodId === currentFilterTenor;
          const matchPair = !currentFilterPair || r.dataset?.pair === currentFilterPair;
          const show = matchTenor && matchPair;
          r.hidden = !show;
          if (show) visibleCount++;
        });
        const filterCountEl = panel.querySelector('[data-filter-count]');
        if (filterCountEl) {
          if (currentFilterTenor || currentFilterPair) {
            filterCountEl.textContent = `Showing ${visibleCount} of ${rows.length} quotes`;
          } else {
            filterCountEl.textContent = '';
          }
        }
      };

      const tenorFilter = panel.querySelector('[data-filter-tenor]');
      if (tenorFilter?.addEventListener) {
        tenorFilter.addEventListener('change', e => {
          currentFilterTenor = e.target.value;
          applySavedFilters();
        });
      }

      const pairFilter = panel.querySelector('[data-filter-pair]');
      if (pairFilter?.addEventListener) {
        pairFilter.addEventListener('change', e => {
          currentFilterPair = e.target.value;
          applySavedFilters();
        });
      }

      const sortHeader = panel.querySelector('[data-sort-header]');
      if (sortHeader?.addEventListener) {
        sortHeader.addEventListener('click', () => {
          sortDirection = sortDirection === 'asc' ? 'desc' : 'asc';
          const indicator = panel.querySelector('[data-sort-indicator]');
          if (indicator) indicator.textContent = sortDirection === 'asc' ? '▲' : '▼';
          const tbody = panel.querySelector('tbody');
          if (tbody) {
            const rows = panel.querySelectorAll ? Array.from(panel.querySelectorAll('tbody tr')) : [];
            rows.sort((a, b) => {
              const idxA = Number(a.dataset?.sortIndex || 0);
              const idxB = Number(b.dataset?.sortIndex || 0);
              return sortDirection === 'asc' ? idxA - idxB : idxB - idxA;
            });
            rows.forEach(r => tbody.appendChild(r));
          }
        });
      }
    }

    if (options.update) {
      const button = document.createElement('button');
      button.type = 'button'; button.className = 'btn btn-primary';
      button.style.cssText = 'flex:1; width:100%; justify-content:center; padding:12px 20px; font-size:13.5px; font-weight:700;';
      button.textContent = `✓ Update / Re-approve for ${record.cp_name}`;
      button.disabled = true;
      panel.appendChild(button);
      if (panel.querySelectorAll) {
        panel.querySelectorAll('tbody tr').forEach(tr => {
          tr.originalValues = record.quotes.find(q => q.structure_id === tr.dataset.id);
          updateRow(tr);
        });
      }
      panel.oninput = event => {
        if (!event.target.matches('[data-price], [data-quoted-at]')) return;
        event.target.classList.add('modified');
        if (event.target.matches('[data-price]')) {
          delete event.target.dataset.displayValue;
          updateRow(event.target.closest('tr'), true);
        }
        button.disabled = !panel.querySelector('.editable.modified') ||
          [...panel.querySelectorAll('tbody tr')].some(tr => tr.dataset.priceBlocked === 'true' ||
            (tr.querySelector('[data-quoted-at]').classList.contains('modified') && !validQuoteTime(tr.querySelector('[data-quoted-at]').value)));
      };
      panel.onfocusin = focusPrice;
      panel.onfocusout = event => {
        blurPrice(event);
        if (event.target.matches('[data-quoted-at]')) {
          event.target.value = formatQuoteClock(event.target.value);
          event.target.setAttribute('aria-invalid', String(!validQuoteTime(event.target.value)));
        }
      };
      button.onclick = async () => {
        const edits = [...panel.querySelectorAll('tbody tr')].map(tr => {
          const edit = {structure_id:tr.dataset.id,
            values:Object.fromEntries(fields.filter(f => tr.querySelector(`[data-price="${f}"]`).classList.contains('modified'))
              .map(f => [f, inputPrice(tr.querySelector(`[data-price="${f}"]`)).trim() || null]))};
          const time = tr.querySelector('[data-quoted-at]');
          if (time.classList.contains('modified')) edit.quoted_at = formatQuoteClock(time.value);
          return edit;
        }).filter(edit => Object.keys(edit.values).length || 'quoted_at' in edit);
        if (!edits.length) return;
        button.disabled = true;
        panel.querySelector('[data-edit-error]').textContent = '';
        try { await options.update(edits); }
        catch (error) {
          panel.querySelector('[data-edit-error]').textContent = error.message;
          button.disabled = false;
        }
      };
    }
  }
  return {render, reset, saved, priceSummary, formatQuoteClock, averageQuoteLatency};
})();
