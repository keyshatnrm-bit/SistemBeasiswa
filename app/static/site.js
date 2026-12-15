// Protect against accidental double submissions without changing submitted form data.
document.addEventListener('submit', (event) => {
  const form = event.target;
  if (form.dataset.sending) { event.preventDefault(); return; }
  form.dataset.sending = '1';
});
window.addEventListener('pageshow', () => document.querySelectorAll('form[data-sending]').forEach(f => delete f.dataset.sending));

// Print buttons (laporan WP / evaluasi).
document.querySelectorAll('[data-print]').forEach((btn) => btn.addEventListener('click', () => window.print()));

// Mobile app navigation.
document.querySelectorAll('[data-sidebar-toggle]').forEach((btn) => btn.addEventListener('click', () => {
  const sidebar = document.getElementById(btn.getAttribute('aria-controls'));
  const open = sidebar.classList.toggle('is-open');
  btn.setAttribute('aria-expanded', String(open));
}));

// Table controls operate on the rows rendered by the server.
document.querySelectorAll('[data-filter]').forEach((search) => {
  const selector = search.dataset.filter;
  const table = document.querySelector(selector);
  if (!table || !table.tBodies.length) return;
  const body = table.tBodies[0];
  const originalRows = Array.from(body.rows);
  const label = document.querySelector(`[data-filter-label="${selector}"]`);
  const count = document.querySelector(`[data-count-for="${selector}"]`);
  const toolbar = search.closest('.toolbar');
  if (!toolbar) return;
  let page = 1;
  let sortColumn = -1;
  let descending = false;
  const collator = new Intl.Collator('id', { numeric: true, sensitivity: 'base' });

  const reset = document.createElement('button');
  reset.type = 'button';
  reset.className = 'btn btn-outline-primary btn-sm';
  reset.textContent = 'Reset tampilan';
  toolbar.append(reset);

  const controls = document.createElement('div');
  controls.className = 'table-pagination no-print';
  const sizeLabel = document.createElement('label');
  sizeLabel.textContent = 'Baris per halaman ';
  const size = document.createElement('select');
  size.className = 'form-select form-select-sm';
  [10, 25, 50, 0].forEach((value) => {
    size.add(new Option(value ? String(value) : 'Semua', String(value)));
  });
  size.value = '25';
  sizeLabel.append(size);
  const previous = document.createElement('button');
  previous.type = 'button';
  previous.className = 'btn btn-outline-primary btn-sm';
  previous.textContent = 'Sebelumnya';
  const next = previous.cloneNode(true);
  next.textContent = 'Berikutnya';
  const status = document.createElement('span');
  status.setAttribute('role', 'status');
  status.setAttribute('aria-live', 'polite');
  controls.append(sizeLabel, previous, status, next);
  table.closest('.table-responsive').after(controls);
  const empty = document.createElement('p');
  empty.className = 'table-empty';
  empty.textContent = 'Tidak ada data yang cocok. Ubah pencarian atau reset tampilan.';
  empty.hidden = true;
  controls.before(empty);

  const headers = Array.from(table.tHead.rows[0].cells);
  const sortButtons = [];
  headers.forEach((header, index) => {
    const title = header.textContent.trim();
    if (title === 'Tindakan' || title === 'Proporsi V') return;
    const button = document.createElement('button');
    button.type = 'button';
    button.className = 'table-sort';
    button.textContent = title;
    button.title = `Urutkan berdasarkan ${title}`;
    header.textContent = '';
    header.append(button);
    sortButtons.push({ header, button, index, title });
    button.addEventListener('click', () => {
      descending = sortColumn === index ? !descending : false;
      sortColumn = index;
      page = 1;
      render();
    });
  });

  function render() {
    const query = search.value.trim().toLocaleLowerCase('id');
    const selectedLabel = label ? label.value : '';
    const ordered = [...originalRows];
    if (sortColumn >= 0) {
      ordered.sort((a, b) => {
        const left = a.cells[sortColumn].textContent.trim();
        const right = b.cells[sortColumn].textContent.trim();
        const numeric = headers[sortColumn].classList.contains('num') ||
          headers[sortColumn].textContent.trim() === 'Peringkat';
        const comparison = numeric && left !== '' && right !== '' &&
          Number.isFinite(Number(left)) && Number.isFinite(Number(right))
          ? Number(left) - Number(right) : collator.compare(left, right);
        return descending ? -comparison : comparison;
      });
    }
    const matching = ordered.filter((row) =>
      (!query || row.textContent.toLocaleLowerCase('id').includes(query)) &&
      (!selectedLabel || row.dataset.label === selectedLabel));
    const limit = Number(size.value) || Math.max(matching.length, 1);
    const pages = Math.max(1, Math.ceil(matching.length / limit));
    page = Math.min(page, pages);
    const visible = new Set(matching.slice((page - 1) * limit, page * limit));
    const matches = new Set(matching);
    ordered.forEach((row) => {
      row.hidden = !matches.has(row);
      row.classList.toggle('page-hidden', matches.has(row) && !visible.has(row));
      body.append(row);
    });
    sortButtons.forEach(({ header, index }) => {
      if (index === sortColumn) header.setAttribute('aria-sort', descending ? 'descending' : 'ascending');
      else header.removeAttribute('aria-sort');
    });
    if (count) count.textContent = `${matching.length} dari ${originalRows.length} baris`;
    empty.hidden = matching.length > 0;
    previous.disabled = page === 1;
    next.disabled = page === pages;
    status.textContent = matching.length
      ? `${(page - 1) * limit + 1}–${Math.min(page * limit, matching.length)} dari ${matching.length} · Halaman ${page}/${pages}`
      : '0 baris';
  }

  search.addEventListener('input', () => { page = 1; render(); });
  if (label) label.addEventListener('change', () => { page = 1; render(); });
  size.addEventListener('change', () => { page = 1; render(); });
  previous.addEventListener('click', () => { page -= 1; render(); });
  next.addEventListener('click', () => { page += 1; render(); });
  reset.addEventListener('click', () => {
    search.value = '';
    if (label) label.value = '';
    sortColumn = -1;
    descending = false;
    size.value = '25';
    page = 1;
    render();
    search.focus();
  });
  render();
});
