/* IranFixit 3.2.0 — CSP-safe declarative DOM behaviors. */
(() => {
  'use strict';
  const closest = (target, selector) => target instanceof Element ? target.closest(selector) : null;

  document.addEventListener('error', (event) => {
    const image = event.target;
    if (!(image instanceof HTMLImageElement)) return;
    const fallback = image.dataset.fallbackSrc;
    if (!fallback || image.dataset.fallbackApplied === '1') return;
    image.dataset.fallbackApplied = '1';
    image.src = fallback;
  }, true);

  document.addEventListener('submit', (event) => {
    const form = event.target instanceof HTMLFormElement ? event.target : null;
    const message = form?.dataset.confirmSubmit;
    if (message && !window.confirm(message)) event.preventDefault();
  }, true);

  document.addEventListener('change', (event) => {
    const control = closest(event.target, '[data-submit-on-change]');
    if (control?.form) control.form.requestSubmit ? control.form.requestSubmit() : control.form.submit();
  });

  document.addEventListener('click', async (event) => {
    const confirmNode = closest(event.target, '[data-confirm-click]');
    if (confirmNode && !window.confirm(confirmNode.dataset.confirmClick || 'آیا مطمئن هستید؟')) {
      event.preventDefault();
      event.stopImmediatePropagation();
      return;
    }
    const node = closest(event.target, '[data-ifx-action]');
    if (!node) return;
    const action = node.dataset.ifxAction;
    if (action === 'print') { event.preventDefault(); window.print(); return; }
    if (action === 'history-back') { event.preventDefault(); window.history.back(); return; }
    if (action === 'click-target') { event.preventDefault(); document.getElementById(node.dataset.targetId || '')?.click(); return; }
    if (action === 'print-repair-financial') { event.preventDefault(); if (typeof window.printRepairFinancialReport === 'function') window.printRepairFinancialReport(); return; }
    if (action === 'invoice-size') { event.preventDefault(); if (typeof window.switchSize === 'function') window.switchSize(node.dataset.invoiceSize || 'a4'); return; }
    if (action === 'password-toggle') {
      event.preventDefault();
      const input = document.getElementById(node.dataset.targetId || '');
      if (input instanceof HTMLInputElement) input.type = input.type === 'password' ? 'text' : 'password';
      return;
    }
    if (action === 'copy-input') {
      event.preventDefault();
      const input = document.getElementById(node.dataset.sourceId || '');
      const value = input && 'value' in input ? String(input.value || '') : '';
      if (!value) return;
      try {
        await navigator.clipboard.writeText(value);
        window.toastr?.success?.('لینک کپی شد.');
      } catch (_) {
        if (input instanceof HTMLInputElement || input instanceof HTMLTextAreaElement) { input.select(); document.execCommand('copy'); }
      }
    }
  });
})();
