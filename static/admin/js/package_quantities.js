(() => {
  'use strict';
  const money = new Intl.NumberFormat('ro', { maximumFractionDigits: 2 });
  function update(details) {
    let total = 0;
    const selected = [];
    details.querySelectorAll('.package-quantity-option').forEach(option => {
      const quantity = Number(option.querySelector('input').value);
      const chosen = Number.isFinite(quantity) && quantity > 0;
      option.classList.toggle('is-selected', chosen);
      if (chosen) {
        selected.push(`${option.dataset.packageCode} ×${quantity}`);
        total += Number(option.dataset.unitPrice) * quantity;
      }
    });
    details.querySelector('.package-selection-summary').textContent = selected.join(' · ') || 'Niciun pachet selectat';
    details.querySelector('.package-selection-total').textContent = `${money.format(total)} lei`;
  }
  function setup() {
    document.querySelectorAll('.package-disclosure').forEach(details => {
      update(details);
      if (details.closest('td, .form-row')?.querySelector('.errorlist')) details.open = true;
    });
  }
  document.addEventListener('input', event => {
    const details = event.target.closest('.package-disclosure');
    if (details) update(details);
  });
  document.addEventListener('invalid', event => {
    const details = event.target.closest('.package-disclosure');
    if (details) details.open = true;
  }, true);
  document.addEventListener('formset:added', setup);
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', setup); else setup();
})();
