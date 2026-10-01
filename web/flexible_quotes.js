/* Exact-strike quote review. DOM edits stay local until explicit approval. */
window.RFQFlexibleQuotes = (() => {
  const fields = ['net_premium', 'buy_leg_premium', 'sell_leg_premium', 'swap_ref'];
  const labels = ['Net', 'Buy leg', 'Sell leg', 'Swap ref'];
  const escape = value => String(value ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;', '<':'&lt;', '>':'&gt;', '"':'&quot;', "'":'&#39;'}[c]));
  const root = () => document.getElementById('flexQuoteReview');
  let draft = null;
  let context = null;
  function metrics(data, session, saved = false, options = {}) {
    const count = Number(data.coverage?.direct_count ?? (saved ? data.quotes.length : new Set(data.candidates.filter(c => c.mapping_status === 'matched' && !c.conflict).map(c => c.structure_id)).size));
    const total = session.requested_structures.length;
    const status = saved ? 'Approved' : 'Review Required';
    const cells = [['Counterparty', data.cp_name], ['Direct Coverage', `${count}/${total}`],
      ['Review Status', status], ['Turnaround Latency', options.latency || '—']];
    return `<div class="stats-row flex-quote-metrics">${cells.map(([label, value]) => {
      const valueClass = label === 'Counterparty' ? ' accent' : label === 'Turnaround Latency' ? ' green' : '';
      const sub = label === 'Direct Coverage' ? `${Math.max(0, total - count)} without direct quote` :
        label === 'Review Status' ? (saved ? 'Saved in active RFQ' : 'Review quotes before approval') : '';
      return `<div class="stat-card"><div class="stat-card__label">${label}</div><div class="stat-card__value${valueClass}" title="${escape(value)}">${label === 'Review Status' ? `<span class="review-badge ${saved ? 'ready' : 'review'}">${escape(value)}</span>` : escape(value)}</div>${sub ? `<div class="stat-card__sub">${escape(sub)}</div>` : ''}</div>`;
    }).join('')}</div>`;
  }

  // Exact decimal preview only; the backend remains authoritative on approval.
  function priceSummary(values) {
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
      return [f, tr.dataset.saved === 'true' && !input.classList.contains('modified')
        ? tr.originalValues[f] : input.value];
    }));
    let summary = priceSummary(values);
    if (autoDerive && summary.derived) {
      const targetInput = tr.querySelector(`[data-price="${summary.derived.field}"]`);
      if (targetInput && !targetInput.value.trim()) {
        targetInput.value = summary.derived.value;
        targetInput.classList.add('modified');
        values[summary.derived.field] = summary.derived.value;
        summary = priceSummary(values);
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
      calc.textContent = (summary.blocked || hasDiff) && summary.calculated !== null ? `Calculated: ${summary.calculated}` : '';
    }
  }

  function reset() {
    draft = context = null;
    if (root()) { root().onchange = root().oninput = null; root().replaceChildren(); root().hidden = true; }
  }

  function structureOptions(selected = '') {
    const periods = new Map((context?.session?.delivery_periods || []).map(p => [p.period_id, p]));
    const sorting = (typeof RFQStructureSorting !== 'undefined') ? RFQStructureSorting : (typeof window !== 'undefined' ? window.RFQStructureSorting : null);
    const structures = (sorting && sorting.sortExactStructuresForDisplay && context?.session?.requested_structures && context?.session?.delivery_periods)
      ? sorting.sortExactStructuresForDisplay(context.session.requested_structures, context.session.delivery_periods)
      : (context?.session?.requested_structures || []);
    return '<option value="">Choose requested structure</option>' + structures.map(s => {
      const p = periods.get(s.period_id);
      return `<option value="${escape(s.structure_id)}" ${selected === s.structure_id ? 'selected' : ''}>${escape(p?.label || '')} · ${escape(s.buy_put_strike)}/${escape(s.sell_put_strike)}</option>`;
    }).join('');
  }

  function row(candidate, manual = false) {
    const tr = document.createElement('tr');
    const id = manual ? '' : candidate.candidate_id;
    tr.dataset.candidateId = id;
    tr.originalValues = {...(candidate.values || {})};
    const status = manual ? 'Manual mapping' : candidate.conflict ? 'Conflicting quotes — choose one' :
      candidate.mapping_status !== 'matched' ? candidate.mapping_status.replaceAll('_', ' ') :
      candidate.warnings.filter(w => !w.startsWith('Net ') && !w.includes('premium')).join(' · ');
    const evidence = manual ? `<select class="editable" data-source-line aria-label="Original source line" style="font-size:11.5px; max-width:180px;"><option value="">Source line</option>${draft.source_lines.filter(l => l.text.trim()).map(l => `<option value="${l.line}">${l.line}: ${escape(l.text.slice(0, 50))}</option>`).join('')}</select>` :
      `<div style="font-size:12px; font-weight:600; color:var(--text-primary);">Line ${candidate.source_lines.join(', ')}</div><div style="font-size:11px; color:var(--text-muted); font-family:var(--font-mono); margin-top:2px;">${escape(candidate.quoted_at ? candidate.quoted_at.slice(11, 19) + ' MYT*' : 'Quote time not supplied')}</div>`;

    tr.innerHTML = `
      <td style="vertical-align:top;">
        <select class="editable" data-structure aria-label="Requested structure for ${escape(id || 'manual quote')}" style="font-weight:700; color:var(--text-primary); text-align:left; width:auto; max-width:240px; padding:4px 6px;">${structureOptions(candidate.structure_id)}</select>
        ${manual ? '' : `<div style="font-size:11px; color:var(--text-muted); margin-top:3px;">${escape(candidate.period_label + ' · ' + candidate.buy_put_strike + '/' + candidate.sell_put_strike + ' in source')}</div>`}
        ${status ? `<div class="flex-quote-status" style="font-size:11px; margin-top:2px;">${escape(status)}</div>` : ''}
        <div data-arithmetic style="font-size:11px; color:var(--danger, #ef4444); font-weight:600; margin-top:2px;"></div>
      </td>
      <td style="vertical-align:top;">
        <input class="editable font-mono" style="color:var(--accent); font-weight:700; font-size:13px;" type="text" inputmode="decimal" data-price="net_premium" aria-label="Net for ${escape(id || 'manual quote')}" value="${escape(candidate.values?.net_premium ?? '')}" placeholder="—">
        <div data-calculated style="font-size:10.5px; color:var(--text-secondary); font-family:var(--font-mono); text-align:center; margin-top:2px;"></div>
      </td>
      <td style="vertical-align:top;">
        <input class="editable font-mono" style="color:var(--text-primary); font-weight:600; font-size:12.5px;" type="text" inputmode="decimal" data-price="buy_leg_premium" aria-label="Buy leg for ${escape(id || 'manual quote')}" value="${escape(candidate.values?.buy_leg_premium ?? '')}" placeholder="—">
      </td>
      <td style="vertical-align:top;">
        <input class="editable font-mono" style="color:var(--text-primary); font-weight:600; font-size:12.5px;" type="text" inputmode="decimal" data-price="sell_leg_premium" aria-label="Sell leg for ${escape(id || 'manual quote')}" value="${escape(candidate.values?.sell_leg_premium ?? '')}" placeholder="—">
      </td>
      <td style="vertical-align:top;">
        <input class="editable font-mono" style="color:var(--text-primary); font-weight:600; font-size:12.5px;" type="text" inputmode="decimal" data-price="swap_ref" aria-label="Swap ref for ${escape(id || 'manual quote')}" value="${escape(candidate.values?.swap_ref ?? '')}" placeholder="—">
      </td>
      <td style="vertical-align:top;">${evidence}</td>`;
    updateRow(tr, true);
    return tr;
  }

  function selections() {
    return [...root().querySelectorAll('tbody tr')].map(tr => {
      const values = {...tr.originalValues, ...Object.fromEntries(fields.map(f => [f, tr.querySelector(`[data-price="${f}"]`).value.trim() || null]))};
      const choice = {
        structure_id: tr.querySelector('[data-structure]').value,
        values,
        change_confirmed: true
      };
      if (tr.dataset.candidateId) choice.candidate_id = tr.dataset.candidateId;
      else choice.source_line = Number(tr.querySelector('[data-source-line]').value);
      return choice;
    }).filter(c => c.structure_id);
  }

  function updateCount() {
    const choices = selections();
    const ids = choices.map(c => c.structure_id);
    const duplicate = ids.length !== new Set(ids).size;
    root().querySelector('[data-count]').textContent = `${choices.length} / ${draft.expected_count} quotes${duplicate ? ' · Duplicate structure selected' : ''}`;
    const invalid = [...root().querySelectorAll('tbody tr')].some(tr => tr.dataset.priceBlocked === 'true');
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
    panel.innerHTML = `${metrics(data, options.session, false, options)}
      <div class="table-container" style="margin-bottom:16px;">
        <div class="table-header"><div><div class="table-header__title">${escape(data.cp_name)} · Review Quotes</div>
          <div class="table-header__sub">USD/bbl · Buy − sell = net · Leg prices optional</div></div>
          <div class="table-header__tag" data-count role="status"></div></div>
        <div class="matrix-table-wrap parser-table-scroll flex-review-table" tabindex="0" aria-label="Exact-strike quote review table"><table><thead><tr>
          <th>Delivery Period · Strikes</th><th>Net</th><th>Buy Leg</th><th>Sell Leg</th><th>Swap Ref</th><th>Source</th></tr></thead><tbody></tbody></table></div>
      </div>
      <div class="flex-review-toolbar"><button type="button" class="btn btn-secondary" data-manual>Add manual mapping</button>
      <label>Show period <select data-period aria-label="Filter review by period"><option value="">All periods</option>${sortedPeriods.map(p => `<option value="${escape(p.period_id)}">${escape(p.label)}</option>`).join('')}</select></label></div>
      <details class="flex-review-source"><summary>Original message & unmapped text (${data.unmapped_lines.length})</summary>
      <pre>${data.source_lines.map(l => `${l.line}: ${escape(l.text)}`).join('\n')}</pre>
      ${data.unmapped_lines.length ? `<p>Inspect unmapped lines: ${data.unmapped_lines.map(l => l.source_line).join(', ')}. Use manual mapping only when the meaning is confirmed.</p>` : ''}</details>
      <label class="flex-review-confirm"><input type="checkbox" data-confirm> I checked the selected structures, USD/bbl units, quote time and terms against the original message.</label>
      <p class="flex-review-error" data-error role="alert"></p>
      <div class="flex-review-actions"><button type="button" class="btn btn-primary" data-save disabled>✓ Approve selected quotes</button></div>`;
    const tbody = panel.querySelector('tbody');
    const sortedCandidates = (sorting && sorting.sortCandidatesForDisplay)
      ? sorting.sortCandidatesForDisplay(data.candidates, options.session)
      : (data.candidates || []);
    sortedCandidates.forEach(c => tbody.appendChild(row(c)));
    if (!sortedCandidates.length) tbody.appendChild(row({}, true));
    panel.querySelector('[data-manual]').addEventListener('click', () => {
      const added = row({}, true);
      tbody.appendChild(added);
      panel.querySelector('[data-period]').value = '';
      tbody.querySelectorAll('tr').forEach(tr => tr.hidden = false);
      added.querySelector('[data-structure]').focus();
    });
    panel.oninput = event => {
      if (event.target.matches('[data-price]')) {
        event.target.classList.add('modified');
        updateRow(event.target.closest('tr'), true);
        panel.querySelector('[data-confirm]').checked = false;
        updateCount();
      }
    };
    panel.onchange = event => {
      if (event.target.matches('[data-structure], [data-source-line]')) {
        panel.querySelector('[data-confirm]').checked = false;
      }
      updateCount();
    };
    panel.querySelector('[data-period]').addEventListener('change', event => {
      const ids = new Set(options.session.requested_structures.filter(s => s.period_id === event.target.value).map(s => s.structure_id));
      tbody.querySelectorAll('tr').forEach(tr => tr.hidden = !!event.target.value && !ids.has(tr.querySelector('[data-structure]').value));
    });
    panel.querySelector('[data-save]').addEventListener('click', async event => {
      const button = event.currentTarget;
      button.disabled = true;
      const error = panel.querySelector('[data-error]');
      error.textContent = '';
      try {
        await options.approve({cp_name: data.cp_name, parse_id: data.parse_id,
          rfq_id: data.rfq_id, rfq_revision: data.rfq_revision,
          terms_confirmed: panel.querySelector('[data-confirm]').checked,
          review_note: '', selections: selections()});
      } catch (err) {
        error.textContent = err.message;
        updateCount();
      }
    });
    if (options.readOnly) panel.querySelectorAll('input, select, button').forEach(el => el.disabled = true);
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
    panel.innerHTML = `${metrics(record, session, true, options)}
      <div class="table-container" style="margin-bottom:16px;">
        <div class="table-header"><div><div class="table-header__title">${escape(record.cp_name)} · Saved Quotes</div>
          <div class="table-header__sub">USD/bbl · ${escape(record.response_coverage || 'Saved response')}</div></div>
          <div class="table-header__tag">${record.quotes.length} / ${(session?.requested_structures || []).length} quotes</div></div>
        <div class="matrix-table-wrap parser-table-scroll flex-review-table" tabindex="0"><table><thead><tr><th>Period · Strikes</th><th>Net</th><th>Buy Leg</th><th>Sell Leg</th><th>Swap Ref</th><th>Message Time</th><th>Status</th></tr></thead><tbody>${sortedQuotes.map(q => {
          const s = structures.get(q.structure_id);
          const calculated = q.net_basis === 'derived_from_legs';
          const net = q.effective_net ?? q.net_premium;
          const basis = calculated ? 'Net derived from reviewed leg prices' : 'Net recorded from source';
          return `<tr data-id="${escape(q.structure_id)}" data-saved="true">
            <td style="font-weight:700; color:var(--text-primary);">${escape(periods.get(s?.period_id)?.label)} · ${escape(s?.buy_put_strike)}/${escape(s?.sell_put_strike)}</td>
            ${fields.map((f, index) => {
              const val = index === 0 ? net : q[f];
              return `<td class="font-mono flex-net" title="${index === 0 ? basis : labels[index]}">${options.update
                ? `<input class="editable font-mono" type="text" inputmode="decimal" data-price="${f}" aria-label="${labels[index]} for ${escape(q.structure_id)}" value="${escape(val ?? '')}" placeholder="—">`
                : escape(val ?? '—')}${index === 0 ? '<div data-arithmetic class="flex-quote-edit-error"></div><div data-calculated></div>' : ''}</td>`;
            }).join('')}
            <td class="font-mono" style="font-size:11.5px; color:var(--text-muted);">${escape(q.quoted_at ? q.quoted_at.slice(11, 19) + ' MYT' : '—')}</td>
            <td style="font-size:12px; color:var(--text-secondary);">${escape(q.review_status)}</td>
          </tr>`;
        }).join('')}</tbody></table></div>
      </div>
      <div class="approval-status is-ready" style="margin-bottom:16px;">
        <div class="approval-status__title">Approved &amp; Verified</div>
        <ul class="approval-status__reasons"><li>This counterparty's quotes have been reviewed and approved for the active RFQ.</li></ul>
      </div>
      <details class="flex-review-source"><summary>Saved source evidence</summary>${(record.source_messages || [{raw_text: record.raw_text}]).map(m => `<pre>${escape(m.raw_text)}</pre>`).join('')}</details>
      <p class="flex-review-error" data-edit-error role="alert"></p>`;
    if (options.update) {
      const button = document.createElement('button');
      button.type = 'button'; button.className = 'btn btn-primary';
      button.style.cssText = 'flex:1; width:100%; justify-content:center; padding:12px 20px; font-size:13.5px; font-weight:700;';
      button.textContent = `✓ Update / Re-approve for ${record.cp_name}`;
      button.disabled = true;
      panel.appendChild(button);
      panel.querySelectorAll('tbody tr').forEach(tr => {
        tr.originalValues = record.quotes.find(q => q.structure_id === tr.dataset.id);
        updateRow(tr);
      });
      panel.oninput = event => {
        if (!event.target.matches('[data-price]')) return;
        event.target.classList.add('modified');
        updateRow(event.target.closest('tr'), true);
        button.disabled = !panel.querySelector('.editable.modified') ||
          [...panel.querySelectorAll('tbody tr')].some(tr => tr.dataset.priceBlocked === 'true');
      };
      button.onclick = async () => {
        const edits = [...panel.querySelectorAll('tbody tr')].map(tr => ({structure_id:tr.dataset.id,
          values:Object.fromEntries(fields.filter(f => tr.querySelector(`[data-price="${f}"]`).classList.contains('modified'))
            .map(f => [f, tr.querySelector(`[data-price="${f}"]`).value.trim() || null]))}))
          .filter(edit => Object.keys(edit.values).length);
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
  return {render, reset, saved, priceSummary};
})();
