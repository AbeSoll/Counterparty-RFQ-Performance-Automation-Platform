/* Exact-strike quote review. DOM edits stay local until explicit approval. */
window.RFQFlexibleQuotes = (() => {
  const fields = ['net_premium', 'buy_leg_premium', 'sell_leg_premium', 'swap_ref'];
  const labels = ['Net', 'Buy leg', 'Sell leg', 'Swap ref'];
  const escape = value => String(value ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;', '<':'&lt;', '>':'&gt;', '"':'&quot;', "'":'&#39;'}[c]));
  const root = () => document.getElementById('flexQuoteReview');
  let draft = null;
  let context = null;

  function reset() {
    draft = context = null;
    if (root()) { root().onchange = null; root().replaceChildren(); root().hidden = true; }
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
    const valid = !manual && candidate.mapping_status === 'matched' && !candidate.conflict && !candidate.warnings.length;
    const status = manual ? 'Manual mapping' : candidate.conflict ? 'Conflicting quotes — choose one' :
      candidate.warnings.join(' · ') || (candidate.mapping_status === 'matched' ?
        (candidate.arithmetic_status === 'consistent' ? 'Net matches legs' : 'Net-only / incomplete legs') : candidate.mapping_status.replaceAll('_', ' '));
    const evidence = manual ? `<select data-source-line aria-label="Original source line"><option value="">Source line</option>${draft.source_lines.filter(l => l.text.trim()).map(l => `<option value="${l.line}">${l.line}: ${escape(l.text.slice(0, 70))}</option>`).join('')}</select>` :
      `Line ${candidate.source_lines.join(', ')}<br><small>${escape(candidate.quoted_at ? candidate.quoted_at.slice(11, 19) + ' MYT*' : 'Quote time not supplied')}</small>`;
    tr.innerHTML = `<td><input type="checkbox" data-use aria-label="Select quote ${escape(id || 'manual')}" ${valid ? 'checked' : ''}></td>
      <td><select data-structure aria-label="Requested structure for ${escape(id || 'manual quote')}">${structureOptions(candidate.structure_id)}</select><small class="flex-quote-status">${escape(status)}</small>
      <small>${manual ? '' : escape(candidate.period_label + ' · ' + candidate.buy_put_strike + '/' + candidate.sell_put_strike + ' in source')}</small></td>
      ${fields.map((f, i) => `<td><input type="text" inputmode="decimal" data-price="${f}" aria-label="${labels[i]} for ${escape(id || 'manual quote')}" value="${escape(candidate.values?.[f])}" placeholder="—"></td>`).join('')}
      <td>${evidence}</td>
      <td><input type="text" data-reason aria-label="Review reason for ${escape(id || 'manual quote')}" placeholder="Required for changes" maxlength="1000"></td>`;
    return tr;
  }

  function selections() {
    return [...root().querySelectorAll('tbody tr')].filter(tr => tr.querySelector('[data-use]').checked).map(tr => {
      const values = Object.fromEntries(fields.map(f => [f, tr.querySelector(`[data-price="${f}"]`).value.trim() || null]));
      const choice = { structure_id: tr.querySelector('[data-structure]').value, values,
        reason: tr.querySelector('[data-reason]').value.trim() };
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
    root().querySelector('[data-save]').disabled = !choices.length || duplicate || ids.includes('') ||
      !root().querySelector('[data-confirm]').checked || context.readOnly;
  }

  function render(data, options) {
    draft = data;
    context = options;
    const panel = root();
    panel.hidden = false;
    panel.innerHTML = `<div class="flex-review-heading"><div><h3>${escape(data.cp_name)} · Review exact-strike quotes</h3>
      <p>USD/bbl · Buy − sell = net · Leg prices optional</p></div><span data-count role="status"></span></div>
      <div class="flex-review-table" tabindex="0" aria-label="Exact-strike quote review table"><table><thead><tr><th>Use</th><th>Delivery period · strikes</th>
      <th>Net</th><th>Buy leg</th><th>Sell leg</th><th>Swap ref</th><th>Source</th><th>Review reason</th></tr></thead><tbody></tbody></table></div>
      <div class="flex-review-toolbar"><button type="button" class="btn btn-secondary" data-manual>Add manual mapping</button>
      <label>Show period <select data-period aria-label="Filter review by period"><option value="">All periods</option>${options.session.delivery_periods.map(p => `<option value="${escape(p.period_id)}">${escape(p.label)}</option>`).join('')}</select></label></div>
      <details class="flex-review-source"><summary>Original message & unmapped text (${data.unmapped_lines.length})</summary>
      <p>Source is unchanged. *Message clock uses the RFQ date in MYT; confirm against the chat.</p>
      <pre>${data.source_lines.map(l => `${l.line}: ${escape(l.text)}`).join('\n')}</pre>
      ${data.unmapped_lines.length ? `<p>Inspect unmapped lines: ${data.unmapped_lines.map(l => l.source_line).join(', ')}. Use manual mapping only when the meaning is confirmed.</p>` : ''}</details>
      <label class="flex-review-note">Review note<textarea data-note rows="2" maxlength="2000" placeholder="Explain partial coverage, omitted text or excluded alternatives"></textarea></label>
      <label class="flex-review-confirm"><input type="checkbox" data-confirm> I checked the selected structures, USD/bbl units, quote time and terms against the original message.</label>
      <p class="flex-review-error" data-error role="alert"></p>
      <button type="button" class="btn btn-primary" data-save disabled>Approve selected quotes</button>
      <p class="flex-review-footnote">Approvals are not executions. Bloomberg, rankings and Excel for this mode remain unavailable until later phases.</p>`;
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
    panel.onchange = updateCount;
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
          review_note: panel.querySelector('[data-note]').value, selections: selections()});
      } catch (err) {
        error.textContent = err.message;
        updateCount();
      }
    });
    if (options.readOnly) panel.querySelectorAll('input, textarea, button').forEach(el => el.disabled = true);
    updateCount();
  }

  function saved(record, session) {
    reset();
    const panel = root();
    panel.hidden = false;
    const structures = new Map(session.requested_structures.map(s => [s.structure_id, s]));
    const periods = new Map(session.delivery_periods.map(p => [p.period_id, p]));
    panel.innerHTML = `<div class="flex-review-heading"><h3>${escape(record.cp_name)} · Saved quotes</h3><span>${record.quotes.length} / ${session.requested_structures.length} requested</span></div>
      <div class="flex-review-table" tabindex="0"><table><thead><tr><th>Period · strikes</th><th>Net</th><th>Buy leg</th><th>Sell leg</th><th>Swap ref</th><th>Status</th></tr></thead><tbody>${record.quotes.map(q => {
        const s = structures.get(q.structure_id);
        return `<tr><td>${escape(periods.get(s?.period_id)?.label)} · ${escape(s?.buy_put_strike)}/${escape(s?.sell_put_strike)}</td>${fields.map(f => `<td>${escape(q[f] ?? '—')}</td>`).join('')}<td>${escape(q.review_status)}</td></tr>`;
      }).join('')}</tbody></table></div><p class="flex-review-footnote">USD/bbl · ${escape(record.response_coverage || 'Saved response')}. Parse a new response to add or revise quotes; earlier evidence is retained.</p>
      <details class="flex-review-source"><summary>Saved source evidence</summary>${(record.source_messages || [{raw_text: record.raw_text}]).map(m => `<p>${escape(m.reviewed_at || '')} · ${escape(m.review_note || '')}</p><pre>${escape(m.raw_text)}</pre>`).join('')}</details>`;
  }
  return {render, reset, saved};
})();
