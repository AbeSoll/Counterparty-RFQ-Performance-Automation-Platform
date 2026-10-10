/* Presentation-only filtering: all rows remain available to Save / Approve. */
window.RFQAtmTableFilters = {
  mount(body) {
    if (!body) return;
    const table = body.closest('table');
    const id = body.id + 'Filters';
    let bar = document.getElementById(id);
    if (!bar) {
      bar = document.createElement('div');
      bar.id = id;
      bar.className = 'atm-table-filters';
      if (body.id === 'bbgTableBody') bar.classList.add('bbg-benchmark-filters');
      for (const [key, label, all] of [['tenor', 'Tenor', 'All tenors'], ['band', 'Protection band', 'All bands']]) {
        const field = document.createElement('label');
        field.textContent = label + ': ';
        const select = document.createElement('select');
        select.className = 'input-field';
        select.dataset.filter = key;
        select.dataset.all = all;
        field.append(select);
        bar.append(field);
      }
      const count = document.createElement('span');
      count.setAttribute('aria-live', 'polite');
      bar.append(count);
      const toolbar = body.id === 'bbgTableBody' ? document.querySelector('#bbgTableToolbar [data-bbg-filters]') : null;
      if (toolbar) toolbar.append(bar);
      else table.parentElement.insertBefore(bar, table);
    }
    const rows = [...body.rows];
    const selects = [...bar.querySelectorAll('select')];
    for (const select of selects) {
      const previous = select.value;
      const values = [...new Set(rows.map(row => row.dataset[select.dataset.filter]))];
      select.replaceChildren(new Option(select.dataset.all, ''));
      values.forEach(value => select.add(new Option(value, value)));
      select.value = values.includes(previous) ? previous : '';
    }
    const apply = () => {
      rows.forEach(row => { row.hidden = selects.some(select => select.value && row.dataset[select.dataset.filter] !== select.value); });
      bar.lastElementChild.textContent = selects.some(select => select.value)
        ? `Showing ${rows.filter(row => !row.hidden).length} of ${rows.length} structures` : '';
    };
    selects.forEach(select => { select.onchange = apply; });
    apply();
  }
};
