/* Exact-strike quote review. DOM edits stay local until explicit approval. */
window.RFQFlexibleQuotes = (() => {
  const fields = ['net_premium', 'buy_leg_premium', 'sell_leg_premium', 'swap_ref'];
  const labels = ['Net', 'Buy leg', 'Sell leg', 'Swap ref'];
  const escape = value => String(value ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;', '<':'&lt;', '>':'&gt;', '"':'&quot;', "'":'&#39;'}[c]));
  const root = () => document.getElementById('flexQuoteReview');
  let draft = null;
  let context = null;
  function metrics(data, session, saved = false) {
    const count = saved ? data.quotes.length : new Set(data.candidates.filter(c => c.mapping_status === 'matched' && !c.conflict).map(c => c.structure_id)).size;
    const total = session.requested_structures.length;
    const cells = [['Counterparty', data.cp_name], ['Direct Coverage', `${count}/${total}`],
      ['Review Status', saved ? 'Approved' : 'Review required']];
    return `<div class="stats-row flex-quote-metrics">${cells.map(([label, value]) => `<div class="stat-card"><div class="stat-card__label">${label}</div><div class="stat-card__value" title="${escape(value)}">${escape(value)}</div></div>`).join('')}</div>`;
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
      const calculated = delta === null ? null : asText(delta);
      if (delta !== null && delta < 0n) return {label:'Sell leg exceeds buy leg — review required', calculated, blocked:true};
      if (net && delta !== null && atScale(net) !== delta) return {label:'Quoted net differs from legs — review required', calculated, blocked:true};
      if (net) return {label:delta === null ? 'Quoted net · legs optional' : 'Quoted net matches legs', calculated, effective:asText(atScale(net)), blocked:false};
      if (delta !== null) return {label:'Calculated from legs · no quoted net supplied', calculated, effective:calculated, blocked:false};
      return {label:'Enter quoted net or both leg prices', calculated:null, blocked:true};
    } catch (_) { return {label:'Enter valid non-negative decimal prices', calculated:null, blocked:true}; }
  }

  function updateRow(tr) {
    const values = Object.fromEntries(fields.map(f => [f, tr.querySelector(`[data-price="${f}"]`).value]));
    const summary = priceSummary(values);
    tr.dataset.priceBlocked = String(summary.blocked);
    tr.querySelector('[data-arithmetic]').textContent = summary.blocked ? summary.label : '';
    tr.querySelector('[data-arithmetic]').title = summary.label;
    tr.querySelector('[data-calculated]').textContent = summary.blocked && summary.calculated !== null ? `Calculated: ${summary.calculated}` : '';
  }

  function reset() {
    draft = context = null;
    if (root()) { root().onchange = root().oninput = null; root().replaceChildren(); root().hidden = true; }
  }

  function structureOptions(selected = '') {
    const periods = new Map(context.session.delivery_periods.map(p => [p.period_id, p]));
    return '<option value="">Choose requested structure</option>' + context.session.requested_structures.map(s => {
      const p = periods.get(s.period_id);
      return `<option value="${escape(s.structure_id)}" ${selected === s.structure_id ? 'selected' : ''}>${escape(p.label)} · ${escape(s.buy_put_strike)}/${escape(s.sell_put_strike)}</option>`;
    }).join('');
  }

  function row(candidate, manual = false) {
    const tr = document.createElement('tr');
    const id = manual ? '' : candidate.candidate_id;
    tr.dataset.candidateId = id;
    tr.originalValues = {...(candidate.values || {})};
    const valid = !manual && candidate.mapping_status === 'matched' && !candidate.conflict && !candidate.warnings.length;
    const status = manual ? 'Manual mapping' : candidate.conflict ? 'Conflicting quotes — choose one' :
      candidate.mapping_status !== 'matched' ? candidate.mapping_status.replaceAll('_', ' ') :
      candidate.warnings.filter(w => !w.startsWith('Net ') && !w.includes('premium')).join(' · ');
    const evidence = manual ? `<select data-source-line aria-label="Original source line"><option value="">Source line</option>${draft.source_lines.filter(l => l.text.trim()).map(l => `<option value="${l.line}">${l.line}: ${escape(l.text.slice(0, 70))}</option>`).join('')}</select>` :
      `Line ${candidate.source_lines.join(', ')}<br><small>${escape(candidate.quoted_at ? candidate.quoted_at.slice(11, 19) + ' MYT*' : 'Quote time not supplied')}</small>`;
    tr.innerHTML = `<td><input type="checkbox" data-use aria-label="Select quote ${escape(id || 'manual')}" ${valid ? 'checked' : ''}></td>
      <td><select data-structure aria-label="Requested structure for ${escape(id || 'manual quote')}">${structureOptions(candidate.structure_id)}</select><small class="flex-quote-status">${escape(status)}</small>
      <small data-arithmetic></small>
      <small>${manual ? '' : escape(candidate.period_label + ' · ' + candidate.buy_put_strike + '/' + candidate.sell_put_strike + ' in source')}</small></td>
      ${fields.map((f, i) => {
        const val = candidate.values?.[f] ?? '';
        return `<td><input type="text" inputmode="decimal" data-price="${f}" aria-label="${labels[i]} for ${escape(id || 'manual quote')}" value="${escape(val)}" placeholder="—">${i === 0 ? '<small data-calculated></small>' : ''}</td>`;
      }).join('')}
      <td>${evidence}</td>
      <td><label class="flex-change-confirm"><input type="checkbox" data-change-confirmed aria-label="Confirm correction or replacement for ${escape(id || 'manual quote')}"> Confirmed</label></td>`;
    updateRow(tr);
    return tr;
  }

  function selections() {
    return [...root().querySelectorAll('tbody tr')].filter(tr => tr.querySelector('[data-use]').checked).map(tr => {
      const values = {...tr.originalValues, ...Object.fromEntries(fields.map(f => [f, tr.querySelector(`[data-price="${f}"]`).value.trim() || null]))};
      const choice = { structure_id: tr.querySelector('[data-structure]').value, values,
        change_confirmed: tr.querySelector('[data-change-confirmed]').checked };
      if (tr.dataset.candidateId) choice.candidate_id = tr.dataset.candidateId;
      else choice.source_line = Number(tr.querySelector('[data-source-line]').value);
      return choice;
    });
  }

  function updateCount() {
    const choices = selections();
    const ids = choices.map(c => c.structure_id);
    const duplicate = ids.length !== new Set(ids).size;
    root().querySelector('[data-count]').textContent = `${choices.length} selected / ${draft.expected_count} requested${duplicate ? ' · Duplicate structure selected' : ''}`;
    const invalid = [...root().querySelectorAll('tbody tr')].some(tr => tr.querySelector('[data-use]').checked && tr.dataset.priceBlocked === 'true');
    root().querySelector('[data-save]').disabled = !choices.length || duplicate || invalid || ids.includes('') ||
      !root().querySelector('[data-confirm]').checked || context.readOnly;
  }

  function render(data, options) {
    draft = data;
    context = options;
    const panel = root();
    panel.hidden = false;
    panel.innerHTML = `${metrics(data, options.session)}
      <div class="table-container" style="margin-bottom:16px;">
        <div class="table-header"><div><div class="table-header__title">${escape(data.cp_name)} · Review Quotes</div>
          <div class="table-header__sub">USD/bbl · Buy − sell = net · Leg prices optional</div></div>
          <div class="table-header__tag" data-count role="status"></div></div>
        <div class="flex-review-table" tabindex="0" aria-label="Exact-strike quote review table"><table><thead><tr><th>Use</th><th>Delivery period · strikes</th>
          <th>Net</th><th>Buy leg</th><th>Sell leg</th><th>Swap ref</th><th>Source</th><th>Confirm</th></tr></thead><tbody></tbody></table></div>
      </div>
      <div class="flex-review-toolbar"><button type="button" class="btn btn-secondary" data-manual>Add manual mapping</button>
      <label>Show period <select data-period aria-label="Filter review by period"><option value="">All periods</option>${options.session.delivery_periods.map(p => `<option value="${escape(p.period_id)}">${escape(p.label)}</option>`).join('')}</select></label></div>
      <details class="flex-review-source"><summary>Original message & unmapped text (${data.unmapped_lines.length})</summary>
      <pre>${data.source_lines.map(l => `${l.line}: ${escape(l.text)}`).join('\n')}</pre>
      ${data.unmapped_lines.length ? `<p>Inspect unmapped lines: ${data.unmapped_lines.map(l => l.source_line).join(', ')}. Use manual mapping only when the meaning is confirmed.</p>` : ''}</details>
      <label class="flex-review-confirm"><input type="checkbox" data-confirm> I checked the selected structures, USD/bbl units, quote time and terms against the original message.</label>
      <p class="flex-review-error" data-error role="alert"></p>
      <div class="flex-review-actions"><button type="button" class="btn btn-primary" data-save disabled style="flex:1; width:100%; justify-content:center; padding:12px 20px; font-size:13.5px; font-weight:700;">✓ Approve selected quotes</button></div>`;
    const tbody = panel.querySelector('tbody');
    data.candidates.forEach(c => tbody.appendChild(row(c)));
    if (!data.candidates.length) tbody.appendChild(row({}, true));
    panel.querySelector('[data-manual]').addEventListener('click', () => {
      const added = row({}, true);
      tbody.appendChild(added);
      panel.querySelector('[data-period]').value = '';
      tbody.querySelectorAll('tr').forEach(tr => tr.hidden = false);
      added.querySelector('[data-structure]').focus();
    });
    panel.oninput = event => {
      if (event.target.matches('[data-price]')) {
        event.target.classList.add('is-modified');
        event.target.closest('tr').querySelector('[data-change-confirmed]').checked = false;
        updateRow(event.target.closest('tr'));
        panel.querySelector('[data-confirm]').checked = false;
        updateCount();
      }
    };
    panel.onchange = event => {
      if (event.target.matches('[data-structure], [data-source-line], [data-use]')) {
        panel.querySelector('[data-confirm]').checked = false;
        event.target.closest('tr').querySelector('[data-change-confirmed]').checked = false;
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
    const structures = new Map(session.requested_structures.map(s => [s.structure_id, s]));
    const periods = new Map(session.delivery_periods.map(p => [p.period_id, p]));
    panel.innerHTML = `${metrics(record, session, true)}
      <div class="table-container" style="margin-bottom:16px;">
        <div class="table-header"><div><div class="table-header__title">${escape(record.cp_name)} · Saved Quotes</div>
          <div class="table-header__sub">USD/bbl · ${escape(record.response_coverage || 'Saved response')}</div></div>
          <div class="table-header__tag">${record.quotes.length} / ${session.requested_structures.length} quotes</div></div>
        <div class="flex-review-table" tabindex="0"><table><thead><tr><th>Period · Strikes</th><th>Net</th><th>Buy Leg</th><th>Sell Leg</th><th>Swap Ref</th><th>Message Time</th><th>Status</th></tr></thead><tbody>${record.quotes.map(q => {
          const s = structures.get(q.structure_id);
          const calculated = q.net_basis === 'derived_from_legs';
          const net = q.effective_net ?? q.net_premium;
          const basis = calculated ? 'Net derived from reviewed leg prices' : 'Net recorded from source';
          return `<tr><td>${escape(periods.get(s?.period_id)?.label)} · ${escape(s?.buy_put_strike)}/${escape(s?.sell_put_strike)}</td><td class="flex-net" title="${basis}">${escape(net ?? '—')}${q.arithmetic_status === 'mismatch' ? '<small class="quote-net--warning">Net differs</small>' : ''}</td>${fields.slice(1).map(f => {
            const val = q[f];
            return `<td>${escape(val ?? '—')}</td>`;
          }).join('')}<td>${escape(q.quoted_at ? q.quoted_at.slice(11, 19) + ' MYT' : '—')}</td><td>${escape(q.review_status)}</td></tr>`;
        }).join('')}</tbody></table></div>
      </div>
      <div class="approval-status is-ready" style="margin-bottom:16px;">
        <div class="approval-status__title">Approved & Verified</div>
        <ul class="approval-status__reasons"><li>This counterparty's quotes have been reviewed and approved for the active RFQ.</li></ul>
      </div>
      <details class="flex-review-source"><summary>Saved source evidence</summary>${(record.source_messages || [{raw_text: record.raw_text}]).map(m => `<pre>${escape(m.raw_text)}</pre>`).join('')}</details>`;
    if (options.edit) {
      const button = document.createElement('button');
      button.type = 'button'; button.className = 'btn btn-primary';
      button.style.cssText = 'flex:1; width:100%; justify-content:center; padding:12px 20px; font-size:13.5px; font-weight:700;';
      button.textContent = `✓ Update / Re-approve for ${record.cp_name}`; button.onclick = options.edit;
      panel.appendChild(button);
    }
  }
  return {render, reset, saved, priceSummary};
})();
