(() => {
  'use strict';
  function setup() {
    document.querySelectorAll('.ave-child-roster').forEach(roster => {
      const body = roster.querySelector('tbody');
      if (!body) return;
      const select = roster.querySelector('[data-roster-sort-select]');
      const key = `ave-child-sort:${location.pathname}`;
      const collator = new Intl.Collator('ro', { sensitivity: 'base', numeric: true });
      function field(row, name) {
        const cell = row.querySelector(`.field-${name}`);
        return cell?.querySelector('input')?.value ?? cell?.textContent.trim() ?? '';
      }
      function apply(sort) {
        if (![...select.options].some(option => option.value === sort)) sort = 'oldest';
        const rows = [...body.querySelectorAll('tr.form-row.has_original')];
        const anchor = body.querySelector('tr.form-row:not(.has_original), tr.add-row');
        rows.sort((a, b) => {
          const index = Number(field(a, 'entry_index')) - Number(field(b, 'entry_index'));
          if (sort === 'oldest') return index;
          if (sort === 'newest') return -index;
          const names = collator.compare(`${field(a, 'last_name')} ${field(a, 'first_name')}`, `${field(b, 'last_name')} ${field(b, 'first_name')}`);
          return (sort === 'name-desc' ? -names : names) || index;
        });
        const fragment = document.createDocumentFragment();
        rows.forEach(row => {
          const errors = row.previousElementSibling;
          if (errors?.classList.contains('row-form-errors')) fragment.append(errors);
          fragment.append(row);
        });
        body.insertBefore(fragment, anchor);
        select.value = sort;
        try { sessionStorage.setItem(key, sort); } catch { /* Sorting works without storage. */ }
      }
      select.addEventListener('change', () => apply(select.value));

      const money = new Intl.NumberFormat('ro', { maximumFractionDigits: 2 });
      const entries = [];
      function expand(row, open) {
        if (open) entries.filter(item => item !== row).forEach(item => expand(item, false));
        row.classList.toggle('is-collapsed', !open);
        row.querySelector('.ave-child-toggle')?.setAttribute('aria-expanded', String(open));
        if (open) row.querySelectorAll('.package-disclosure').forEach(details => { details.open = true; });
      }
      function update(row) {
          const sibling = row.querySelector('.field-with_sibling input')?.checked && field(row, 'sibling_first_name');
          const name = `${field(row, 'last_name')} ${field(row, 'first_name')}${sibling ? ` & ${sibling}` : ''}`.trim();
        row.querySelector('.ave-child-title').textContent = name;
        const selected = [];
        let total = 0;
        row.querySelectorAll('.package-quantity-option').forEach(option => {
          const quantity = Number(option.querySelector('input').value);
          if (Number.isFinite(quantity) && quantity > 0) {
            selected.push(`${option.dataset.packageCode} ×${quantity}`);
            total += Number(option.dataset.unitPrice) * quantity;
          }
        });
        row.querySelector('.ave-child-order').textContent = `${row.querySelector('.field-with_sibling input')?.checked ? 'Cu frate/soră · ' : ''}${selected.join(' · ') || 'Niciun pachet selectat'} · ${money.format(total)} lei`;
        row.querySelector('.ave-child-toggle').setAttribute('aria-label', `Modifică ${name}`);
      }
      body.querySelectorAll('tr.form-row.has_original').forEach(row => {
        const original = row.querySelector('td.original');
        const button = document.createElement('button');
        button.type = 'button';
        button.className = 'ave-child-toggle';
        const photo = row.querySelector('.field-reference_photo img')?.cloneNode(true);
        const avatar = photo || document.createElement('span');
        avatar.className = 'ave-child-avatar';
        if (photo) photo.alt = ''; else avatar.textContent = `${field(row, 'first_name')[0] || ''}${field(row, 'last_name')[0] || ''}`;
        const text = document.createElement('span');
        text.className = 'ave-child-description';
        for (const className of ['ave-child-title', 'ave-child-order', 'ave-child-meta']) {
          const line = document.createElement('span');
          line.className = className;
          line.id = `${row.id}-${className}`;
          text.append(line);
        }
        text.querySelector('.ave-child-meta').textContent = `#${field(row, 'entry_index')} · ${field(row, 'photo_count')} fotografii`;
        const arrow = document.createElement('span');
        arrow.className = 'ave-child-arrow'; arrow.textContent = '⌄'; arrow.setAttribute('aria-hidden', 'true');
        button.append(avatar, text, arrow);
        const actions = document.createElement('div'); actions.className = 'ave-child-row-actions';
        const changeLink = original.querySelector('.inlinechangelink, .inlineviewlink');
        if (changeLink) { changeLink.textContent = 'Profil'; actions.append(changeLink); }
        for (const [selector, label] of [['.field-reference_photo a', 'Foto'], ['.field-album_link a', 'Album']]) {
          const link = row.querySelector(selector)?.cloneNode(true);
          if (link) { link.textContent = label; actions.append(link); }
        }
        original.prepend(button); original.append(actions);
        row.classList.add('ave-roster-row');
        const controlled = [];
        row.querySelectorAll('td:not(.original)').forEach((cell, index) => {
          cell.id = `${row.id}-field-${index}`; controlled.push(cell.id);
        });
        button.setAttribute('aria-controls', controlled.join(' '));
        button.setAttribute('aria-describedby', `${row.id}-ave-child-order ${row.id}-ave-child-meta`);
        button.addEventListener('click', () => expand(row, row.classList.contains('is-collapsed')));
        entries.push(row);
        update(row);
        expand(row, Boolean(row.querySelector('.errorlist') || row.previousElementSibling?.classList.contains('row-form-errors')));
      });
      roster.classList.add('ave-roster-enhanced');
      body.addEventListener('input', event => {
        const row = event.target.closest('.ave-roster-row');
        if (row) update(row);
      });
      body.addEventListener('invalid', event => {
        const row = event.target.closest('.ave-roster-row');
        if (row) expand(row, true);
      }, true);
      let initial = 'oldest';
      try { initial = sessionStorage.getItem(key) || initial; } catch { /* Storage may be disabled. */ }
      apply(initial);
    });
  }
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', setup); else setup();
})();
