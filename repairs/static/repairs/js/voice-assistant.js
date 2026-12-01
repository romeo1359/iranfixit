(() => {
  'use strict';

  const root = document.getElementById('iranfixitVoiceAssistant');
  if (!root) return;

  const $ = (selector) => root.querySelector(selector);
  const panel = $('.ifx-voice-panel');
  const toggle = $('[data-voice-toggle]');
  const closeButton = $('[data-voice-close]');
  const micButton = $('[data-voice-mic]');
  const stopButton = $('[data-voice-stop]');
  const statusNode = $('[data-voice-status]');
  const transcriptNode = $('[data-voice-transcript]');
  const textForm = $('[data-voice-text-form]');
  const textInput = $('[data-voice-text]');
  const confirmBox = $('[data-voice-confirm]');
  const confirmText = $('[data-voice-confirm-text]');
  const confirmYes = $('[data-voice-confirm-yes]');
  const confirmNo = $('[data-voice-confirm-no]');
  const Recognition = window.SpeechRecognition || window.webkitSpeechRecognition;
  const faDigits = '۰۱۲۳۴۵۶۷۸۹';
  const arDigits = '٠١٢٣٤٥٦٧٨٩';
  const customCommands = [];
  let recognition = null;
  let listening = false;
  let pendingAction = null;
  let lastEditable = null;

  const normalize = (value) => String(value || '')
    .trim()
    .toLowerCase()
    .replace(/[يى]/g, 'ی')
    .replace(/ك/g, 'ک')
    .replace(/[ً-ٰٟ]/g, '')
    .replace(/[‌‏‎]/g, ' ')
    .replace(/[۰-۹]/g, (digit) => faDigits.indexOf(digit))
    .replace(/[٠-٩]/g, (digit) => arDigits.indexOf(digit))
    .replace(/[،,:؛!?؟.]+/g, ' ')
    .replace(/\s+/g, ' ');

  const isEditable = (node) => node && !node.disabled && !node.readOnly && (
    node.matches('input:not([type="hidden"]):not([type="file"]), textarea, [contenteditable="true"]')
  );

  document.addEventListener('focusin', (event) => {
    if (isEditable(event.target) && !root.contains(event.target)) lastEditable = event.target;
  });

  function setStatus(message, tone = '') {
    statusNode.textContent = message;
    statusNode.classList.toggle('error', tone === 'error');
    statusNode.classList.toggle('success', tone === 'success');
  }

  function setOpen(open) {
    panel.hidden = !open;
    toggle.setAttribute('aria-expanded', open ? 'true' : 'false');
    if (open) textInput.focus({ preventScroll: true });
  }

  function setListening(active) {
    listening = active;
    toggle.classList.toggle('listening', active);
    micButton.classList.toggle('listening', active);
    micButton.querySelector('span').textContent = active ? 'در حال شنیدن…' : 'شروع شنیدن';
    stopButton.disabled = !active;
  }

  function clearPending(message = '') {
    pendingAction = null;
    confirmBox.hidden = true;
    confirmText.textContent = '';
    if (message) setStatus(message);
  }

  function stageAction(label, callback) {
    pendingAction = callback;
    confirmText.textContent = `${label} برای اجرا آماده است. برای جلوگیری از ثبت اشتباه، آن را تأیید کنید.`;
    confirmBox.hidden = false;
    setStatus('منتظر تأیید عملیات هستم.');
  }

  function route(name) {
    return root.dataset[`route${name[0].toUpperCase()}${name.slice(1)}`] || '';
  }

  function navigate(name, label) {
    const url = route(name);
    if (!url) return setStatus(`مسیر ${label} برای این حساب در دسترس نیست.`, 'error');
    setStatus(`در حال رفتن به ${label}…`, 'success');
    window.location.assign(url);
  }

  function searchRepairs(rawValue) {
    const value = normalize(rawValue).replace(/^(برای|شماره|قبض|imei|آی ?ام ?ای)\s*/i, '').trim();
    if (!value) return setStatus('بعد از واژه جستجو، شماره قبض، موبایل یا IMEI را بگویید.', 'error');
    const search = document.querySelector('form.search-box input[name="q"], input[name="q"][type="search"]');
    if (search && search.form) {
      search.value = value;
      search.dispatchEvent(new Event('input', { bubbles: true }));
      setStatus(`جستجوی «${value}»…`, 'success');
      search.form.requestSubmit();
      return;
    }
    const url = new URL(route('repairs'), window.location.origin);
    url.searchParams.set('q', value);
    window.location.assign(url.toString());
  }

  function dictate(value) {
    const target = isEditable(document.activeElement) && !root.contains(document.activeElement)
      ? document.activeElement
      : lastEditable;
    if (!target) return setStatus('ابتدا روی فیلدی که باید پر شود بزنید، سپس دوباره بگویید «بنویس …».', 'error');
    if (target.isContentEditable) target.textContent = value;
    else target.value = value;
    target.dispatchEvent(new Event('input', { bubbles: true }));
    target.dispatchEvent(new Event('change', { bubbles: true }));
    target.focus();
    setStatus('متن در فیلد فعال نوشته شد.', 'success');
  }

  function clearField() {
    const target = isEditable(document.activeElement) && !root.contains(document.activeElement)
      ? document.activeElement
      : lastEditable;
    if (!target) return setStatus('فیلد فعالی برای پاک‌کردن پیدا نشد.', 'error');
    if (target.isContentEditable) target.textContent = '';
    else target.value = '';
    target.dispatchEvent(new Event('input', { bubbles: true }));
    target.focus();
    setStatus('فیلد پاک شد.', 'success');
  }

  function candidateForm() {
    if (lastEditable?.form) return lastEditable.form;
    const forms = [...document.forms].filter((form) => {
      if (form.matches('.search-box,[data-voice-text-form]')) return false;
      const style = window.getComputedStyle(form);
      return style.display !== 'none' && style.visibility !== 'hidden';
    });
    return forms.length === 1 ? forms[0] : null;
  }

  function prepareFormSubmission() {
    const form = candidateForm();
    if (!form) return setStatus('ابتدا یکی از فیلدهای فرم موردنظر را انتخاب کنید.', 'error');
    const text = normalize(form.textContent);
    if (/(حذف|باطل|تعلیق|لغو حساب|مرجوع|تحویل نهایی)/.test(text)) {
      return setStatus('این فرم حساس یا تخریبی است و با دستیار صوتی ثبت نمی‌شود.', 'error');
    }
    stageAction('ثبت فرم فعلی', () => form.requestSubmit());
  }

  function runCustomCommand(command, context) {
    for (const item of customCommands) {
      try {
        if (item.matches(command, context)) {
          item.execute(command, context);
          return true;
        }
      } catch (error) {
        console.error('IranFixit voice command failed', item.id, error);
        setStatus('اجرای فرمان سفارشی ناموفق بود.', 'error');
        return true;
      }
    }
    return false;
  }

  function execute(rawCommand) {
    const command = normalize(rawCommand);
    transcriptNode.textContent = rawCommand || 'فرمان خالی بود.';
    if (!command) return setStatus('فرمانی دریافت نشد؛ دوباره تلاش کنید.', 'error');
    const context = { root, command, normalize, setStatus, stageAction, navigate, searchRepairs, dictate };
    if (runCustomCommand(command, context)) return;
    if (/^(لغو|بی خیال|انصراف)$/.test(command)) return clearPending('عملیات لغو شد.');
    if (/^(تایید|تأیید|انجام بده)$/.test(command)) {
      if (!pendingAction) return setStatus('عملیاتی برای تأیید وجود ندارد.', 'error');
      const action = pendingAction;
      clearPending();
      setStatus('عملیات تأیید شد.', 'success');
      action();
      return;
    }
    if (/(راهنما|چه کار|فرمان ها)/.test(command)) {
      root.querySelector('.ifx-voice-help').open = true;
      return setStatus('نمونه فرمان‌ها باز شد.', 'success');
    }
    if (/(بستن دستیار|دستیار بسته)/.test(command)) return setOpen(false);
    const routes = [
      ['create', /(پذیرش جدید|ثبت پذیرش|دستگاه جدید)/, 'پذیرش جدید'],
      ['repairs', /(لیست تعمیرات|پرونده ها|تعمیرات)/, 'فهرست تعمیرات'],
      ['inventory', /(انبار|موجودی قطعه)/, 'انبار'],
      ['parts', /(بازار قطعه|قطعات|درخواست قطعه)/, 'بازار قطعه'],
      ['warranties', /(گارانتی|ضمانت)/, 'گارانتی‌ها'],
      ['dashboard', /(داشبورد|خانه|صفحه اصلی پنل)/, 'داشبورد'],
      ['help', /(مرکز راهنما|راهنمای سامانه)/, 'مرکز راهنما'],
    ];
    const navigation = routes.find(([, pattern]) => pattern.test(command));
    if (navigation && /^(برو |باز کن |نمایش |صفحه )/.test(command)) return navigate(navigation[0], navigation[2]);
    if (navigation && !/(جستجو|پیدا)/.test(command)) return navigate(navigation[0], navigation[2]);
    const searchMatch = command.match(/(?:جستجو(?:ی)?|پیدا کن|قبض|imei|آی ?ام ?ای)\s+(.+)/i);
    if (searchMatch) return searchRepairs(searchMatch[1]);
    const dictateMatch = command.match(/^(?:بنویس|وارد کن|تایپ کن)\s+(.+)/);
    if (dictateMatch) return dictate(dictateMatch[1]);
    if (/^(پاک کن|فیلد را پاک کن|متن را پاک کن)$/.test(command)) return clearField();
    if (/^(ثبت فرم|ذخیره فرم|فرم را ثبت کن)$/.test(command)) return prepareFormSubmission();
    setStatus('فرمان شناخته نشد. «راهنما» را بگویید یا از نمونه فرمان‌ها استفاده کنید.', 'error');
  }

  function startListening() {
    setOpen(true);
    if (!Recognition) {
      setStatus('مرورگر شما تشخیص گفتار را پشتیبانی نمی‌کند؛ از Chrome/Edge یا فرمان متنی استفاده کنید.', 'error');
      return;
    }
    if (!recognition) {
      recognition = new Recognition();
      recognition.lang = 'fa-IR';
      recognition.continuous = false;
      recognition.interimResults = false;
      recognition.maxAlternatives = 3;
      recognition.onstart = () => { setListening(true); setStatus('گوش می‌دهم؛ فرمان را واضح و کوتاه بگویید.'); };
      recognition.onend = () => setListening(false);
      recognition.onerror = (event) => {
        const messages = {
          'not-allowed': 'اجازه میکروفن داده نشد. دسترسی میکروفن مرورگر را فعال کنید.',
          'service-not-allowed': 'سرویس تشخیص گفتار مرورگر در دسترس نیست.',
          'no-speech': 'صدایی تشخیص داده نشد؛ دوباره تلاش کنید.',
          network: 'ارتباط سرویس تشخیص گفتار برقرار نشد؛ فرمان متنی همچنان فعال است.',
        };
        setStatus(messages[event.error] || 'تشخیص گفتار ناموفق بود؛ دوباره تلاش کنید.', 'error');
      };
      recognition.onresult = (event) => {
        const result = event.results[event.resultIndex || 0];
        const transcript = result?.[0]?.transcript || '';
        execute(transcript);
      };
    }
    try { recognition.start(); } catch (error) {
      if (!listening) setStatus('میکروفن آماده نشد؛ یک‌بار صفحه را تازه کنید.', 'error');
    }
  }

  window.IranFixitVoiceAssistant = {
    execute,
    normalize,
    open: () => setOpen(true),
    close: () => setOpen(false),
    registerCommand(command) {
      if (!command || typeof command.matches !== 'function' || typeof command.execute !== 'function') {
        throw new TypeError('Voice command requires matches() and execute().');
      }
      customCommands.push({ id: command.id || `custom-${customCommands.length + 1}`, ...command });
    },
  };

  toggle.addEventListener('click', () => setOpen(panel.hidden));
  closeButton.addEventListener('click', () => setOpen(false));
  micButton.addEventListener('click', startListening);
  stopButton.addEventListener('click', () => recognition?.stop());
  confirmYes.addEventListener('click', () => execute('تأیید'));
  confirmNo.addEventListener('click', () => execute('لغو'));
  textForm.addEventListener('submit', (event) => {
    event.preventDefault();
    execute(textInput.value);
    textInput.select();
  });
  document.addEventListener('keydown', (event) => {
    if (event.key === 'Escape' && !panel.hidden) setOpen(false);
  });
})();
