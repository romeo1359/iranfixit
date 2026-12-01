/* Live editor and responsive floating SMS preview. */
(() => {
  const samples = {
    customer_name: 'رضایی', repair_code: '۸۹۲۸۱۲۴۷۱۰', tracking_code: '۷۳۹۲۱',
    short_link: '/r/8928124710', payment_link: 'iranfixit.ir/pay/IFX-123', online_link: 'iranfixit.ir/o/IFR-123',
    workshop_name: 'تعمیرگاه نمونه', repairshop_name: 'تعمیرگاه نمونه',
    workshop_phone: '۰۲۱۱۲۳۴۵۶۷۸', workshop_address: 'تهران، خیابان نمونه',
    device: 'Samsung A04s', amount_due: '۱٬۲۵۰٬۰۰۰', amount: '۱٬۲۵۰٬۰۰۰',
    payment_amount: '۵۰۰٬۰۰۰', delivery_amount: '۱٬۷۵۰٬۰۰۰',
    account_status: 'پرداخت با موفقیت ثبت شد', verification_code: '۴۸۲۱',
    phone: '۰۹۱۲۱۲۳۴۵۶۷', current_status: 'آماده تحویل',
    warranty_code: 'WR-73921', warranty_end: '۱۴۰۵/۰۸/۰۲',
    coordination_reason: 'نیاز به هماهنگی با مشتری', courier_name: 'احمدی',
    courier_phone: '۰۹۱۲۱۲۳۴۵۶۷', previous_balance: '۳۰۰٬۰۰۰',
    current_invoice_amount: '۱٬۴۵۰٬۰۰۰', total_account_amount: '۱٬۷۵۰٬۰۰۰',
    debt_schedule: 'سه روز آینده', check_number: '۱۲۳۴۵۶',
    check_amount: '۲٬۰۰۰٬۰۰۰', check_due_date: '۱۴۰۵/۰۷/۰۷',
    check_owner: 'رضایی', check_return_reason: 'عدم موجودی',
    module_name: 'اشتراک سالانه', auction_link: 'iranfixit.ir/auction/123',
    theft_tracking_link: 'iranfixit.ir/theft/IF-123', reporter_name: 'علی رضایی',
    imei: '۳۵۲۰۹۹۹۹۹۹۹۹۹۹۹',
  };
  const out = document.getElementById('globalPreview');
  const titleOut = document.getElementById('previewPatternTitle');
  const segment = document.getElementById('globalSegment');
  const preview = document.getElementById('phonePreview');
  const previewToggle = document.getElementById('previewToggle');
  const previewClose = document.getElementById('previewClose');
  const backdrop = document.getElementById('previewBackdrop');
  const rows = [...document.querySelectorAll('[data-pattern-row]')];
  const variableMapNode = document.getElementById('sms-quick-variables');
  const variableLabelsNode = document.getElementById('sms-variable-labels');
  let quickVariables = {};
  let variableLabels = {};
  try { quickVariables = JSON.parse(variableMapNode?.textContent || '{}'); } catch (_) { quickVariables = {}; }
  try { variableLabels = JSON.parse(variableLabelsNode?.textContent || '{}'); } catch (_) { variableLabels = {}; }
  const variableButtons = [...document.querySelectorAll('[data-global-variable]')];
  const libraryButtons = [...document.querySelectorAll('[data-library-variable]')];
  const libraryToggle = document.getElementById('variableLibraryToggle');
  const libraryPanel = document.getElementById('variableLibraryPanel');
  const librarySearch = document.getElementById('variableLibrarySearch');
  const libraryEmpty = document.getElementById('variableLibraryEmpty');
  const groups = [...document.querySelectorAll('[data-pattern-group]')];
  const empty = document.getElementById('patternEmpty');
  const search = document.getElementById('patternSearch');
  let activeForm = null;
  let activeCategory = 'all';
  let suggestedVariableLabels = new Set();

  if (!out || !preview) return;
  // Portal fixed UI to body so page overflow/stacking contexts cannot trap it.
  [backdrop, preview, previewToggle].filter(Boolean).forEach((node) => document.body.appendChild(node));
  preview.inert = true;
  preview.setAttribute('aria-hidden', 'true');
  const normalize = (value) => String(value || '').toLowerCase()
    .replace(/[ي]/g, 'ی').replace(/[ك]/g, 'ک').replace(/[\s\u200c\-_./]+/g, '');
  const substitute = (text) => String(text || '').replace(/%([a-zA-Z0-9_]+)%/g, (_, key) => samples[key] || `[${key}]`);

  function render(form) {
    if (!form) return;
    activeForm = form;
    const body = form.querySelector('[data-preview-source]')?.value || '';
    const text = substitute(body);
    out.textContent = text || 'متن پیام را وارد کنید…';
    titleOut.textContent = form.querySelector('[name=title]')?.value || 'پترن پیام';
    const extractedInput = form.querySelector('.field.span input[readonly][dir="ltr"]');
    if (extractedInput) {
      const extracted = [...new Set([...body.matchAll(/%([A-Za-z][A-Za-z0-9_]{2,39})%/g)].map((match) => match[1]))];
      extractedInput.value = extracted.join(',');
    }
    const code = form.querySelector('[name=code]')?.value || '';
    const eventVariables = Object.prototype.hasOwnProperty.call(quickVariables, code)
      ? new Set(quickVariables[code]) : null;
    variableButtons.forEach((button) => {
      button.hidden = Boolean(eventVariables && !eventVariables.has(button.dataset.globalVariable.slice(1, -1)));
    });
    suggestedVariableLabels = new Set(variableButtons
      .filter((button) => !button.hidden)
      .map((button) => normalize(variableLabels[button.dataset.globalVariable.slice(1, -1)] || '')));
    filterVariableLibrary();
    const length = [...text].length;
    const unicode = /[^\x00-\x7F]/.test(text);
    const single = unicode ? 70 : 160;
    const multipart = unicode ? 67 : 153;
    const parts = length <= single ? 1 : Math.ceil(length / multipart);
    segment.textContent = `${length.toLocaleString('fa-IR')} نویسه · ${parts.toLocaleString('fa-IR')} بخش پیامک`;
  }

  function filter() {
    const query = normalize(search?.value);
    let shown = 0;
    rows.forEach((row) => {
      const visible = (activeCategory === 'all' || row.dataset.category === activeCategory)
        && (!query || normalize(row.dataset.search).includes(query));
      row.hidden = !visible;
      if (visible) shown += 1;
    });
    groups.forEach((group) => {
      group.hidden = ![...group.querySelectorAll('[data-pattern-row]')].some((row) => !row.hidden);
    });
    empty.style.display = shown ? 'none' : 'block';
  }

  rows.forEach((row, index) => {
    const form = row.querySelector('[data-pattern-form]');
    const titleInput = form.querySelector('[name=title]');
    if (titleInput) {
      titleInput.readOnly = true;
      titleInput.value = row.querySelector('.p-name b')?.textContent || titleInput.value;
      const titleLabel = titleInput.closest('.field')?.querySelector('label');
      if (titleLabel) titleLabel.textContent = 'عنوان رویداد';
    }
    row.addEventListener('toggle', () => {
      if (!row.open) return;
      rows.forEach((other) => { if (other !== row) other.open = false; });
      render(form);
    });
    form.querySelectorAll('input,textarea,select').forEach((field) => {
      field.addEventListener('input', () => { if (activeForm === form || row.open) render(form); });
      field.addEventListener('change', () => { if (activeForm === form || row.open) render(form); });
    });
    if (index === 0) render(form);
  });

  function insertVariable(token) {
    if (!activeForm) {
      const first = document.querySelector('[data-pattern-row]');
      first?.setAttribute('open', '');
      activeForm = first?.querySelector('[data-pattern-form]') || null;
    }
    const area = activeForm?.querySelector('[data-preview-source]');
    if (!area) return;
    const start = area.selectionStart ?? area.value.length;
    const end = area.selectionEnd ?? area.value.length;
    area.value = area.value.slice(0, start) + token + area.value.slice(end);
    area.focus();
    area.setSelectionRange(start + token.length, start + token.length);
    render(activeForm);
  }

  document.querySelectorAll('[data-global-variable]').forEach((button) => button.addEventListener('click', () => {
    insertVariable(button.dataset.globalVariable);
  }));
  libraryButtons.forEach((button) => button.addEventListener('click', () => {
    insertVariable(button.dataset.libraryVariable);
  }));

  function filterVariableLibrary() {
    if (!libraryPanel || libraryPanel.hidden) return;
    const query = normalize(librarySearch?.value || '');
    let shown = 0;
    libraryButtons.forEach((button) => {
      const matches = !query || normalize(button.dataset.librarySearch).includes(query);
      const duplicate = suggestedVariableLabels.has(normalize(button.dataset.libraryLabel));
      const visible = matches && !duplicate;
      button.hidden = !visible;
      if (visible) shown += 1;
    });
    if (libraryEmpty) libraryEmpty.hidden = shown > 0;
  }
  libraryToggle?.addEventListener('click', () => {
    const open = libraryPanel.hidden;
    libraryPanel.hidden = !open;
    libraryToggle.setAttribute('aria-expanded', String(open));
    if (open) {
      filterVariableLibrary();
      librarySearch?.focus();
    }
  });
  librarySearch?.addEventListener('input', filterVariableLibrary);

  search?.addEventListener('input', filter);
  document.querySelectorAll('.category-tab').forEach((button) => button.addEventListener('click', () => {
    activeCategory = button.dataset.category;
    document.querySelectorAll('.category-tab').forEach((tab) => tab.classList.toggle('active', tab === button));
    filter();
  }));

  function setPreviewOpen(open) {
    preview.classList.toggle('is-open', open);
    backdrop.hidden = !open;
    preview.inert = !open;
    preview.setAttribute('aria-hidden', String(!open));
    previewToggle.setAttribute('aria-expanded', String(open));
    document.body.classList.toggle('sms-preview-open', open);
    if (open) previewClose?.focus();
    else previewToggle?.focus();
  }
  previewToggle?.addEventListener('click', () => setPreviewOpen(!preview.classList.contains('is-open')));
  previewClose?.addEventListener('click', () => setPreviewOpen(false));
  backdrop?.addEventListener('click', () => setPreviewOpen(false));
  document.addEventListener('keydown', (event) => { if (event.key === 'Escape' && preview.classList.contains('is-open')) setPreviewOpen(false); });
  filter();
})();
