(() => {
  const form = document.getElementById('theftForm');
  const steps = [...document.querySelectorAll('[data-wizard-step]')];
  const progressBar = document.getElementById('wizardProgressBar');
  const progressFill = document.getElementById('wizardProgressFill');
  const progressLabel = document.getElementById('wizardProgressLabel');
  const progressTitle = document.getElementById('wizardProgressTitle');
  const stepTitles = ['شروع گزارش', 'جزئیات رخداد', 'شناسه دستگاه', 'اطلاعات مالک', 'تأیید و پرداخت'];
  const previous = document.getElementById('wizardPrev');
  const next = document.getElementById('wizardNext');
  const submit = document.getElementById('wizardSubmit');
  const errorBox = document.getElementById('wizardValidationError');
  if (!form || !steps.length || !next || !submit) return;

  let activeStep = 0;
  const digitOnly = (value) => String(value || '')
    .replace(/[۰-۹]/g, (digit) => '۰۱۲۳۴۵۶۷۸۹'.indexOf(digit))
    .replace(/[٠-٩]/g, (digit) => '٠١٢٣٤٥٦٧٨٩'.indexOf(digit))
    .replace(/\D/g, '');

  function showStep(index, { scroll = true } = {}) {
    activeStep = Math.max(0, Math.min(steps.length - 1, index));
    steps.forEach((step, position) => { step.hidden = position !== activeStep; });
    if (progressBar) progressBar.setAttribute('aria-valuenow', String(activeStep + 1));
    if (progressFill) progressFill.style.width = `${((activeStep + 1) / steps.length) * 100}%`;
    if (progressLabel) progressLabel.textContent = `مرحله ${String(activeStep + 1).replace(/[0-9]/g, (digit) => '۰۱۲۳۴۵۶۷۸۹'[Number(digit)])} از ۵`;
    if (progressTitle) progressTitle.textContent = stepTitles[activeStep];
    if (previous) previous.hidden = activeStep === 0;
    next.hidden = activeStep === steps.length - 1;
    next.textContent = activeStep === 0 ? 'شروع ثبت' : 'مرحله بعد';
    submit.hidden = activeStep !== steps.length - 1;
    if (errorBox) errorBox.hidden = true;
    if (activeStep === 1) setTimeout(() => window.dispatchEvent(new Event('resize')), 120);
    if (activeStep === steps.length - 1 && typeof window.renderReview === 'function') window.renderReview();
    if (scroll) document.querySelector('.wizard-progress')?.scrollIntoView({ behavior: window.matchMedia('(prefers-reduced-motion: reduce)').matches ? 'auto' : 'smooth', block: 'start' });
  }

  function nationalCodeValid(value) {
    const code = digitOnly(value);
    if (!/^\d{10}$/.test(code) || /^([0-9])\1{9}$/.test(code)) return false;
    const check = Number(code[9]);
    const sum = [...code.slice(0, 9)].reduce((total, digit, index) => total + Number(digit) * (10 - index), 0) % 11;
    return sum < 2 ? check === sum : check === 11 - sum;
  }

  function fail(message, selector) {
    if (errorBox) {
      errorBox.textContent = message;
      errorBox.hidden = false;
      errorBox.focus({ preventScroll: true });
    }
    const field = selector ? document.querySelector(selector) : null;
    if (field) {
      field.focus({ preventScroll: true });
      field.scrollIntoView({ behavior: 'smooth', block: 'center' });
    }
    return false;
  }

  function validStep(index) {
    if (errorBox) errorBox.hidden = true;
    if (index === 0) return true;

    if (index === 1) {
      const title = form.querySelector('[name="title"]');
      if ((title?.value.trim().length || 0) < 4) return fail('عنوان گزارش را حداقل با ۴ نویسه کامل کنید.', '[name="title"]');
      const lat = Number(form.querySelector('[name="latitude"]')?.value);
      const lng = Number(form.querySelector('[name="longitude"]')?.value);
      if (!Number.isFinite(lat) || !Number.isFinite(lng) || lat < 24 || lat > 40 || lng < 43 || lng > 64) {
        return fail('محل تقریبی رخداد را با انتخاب نقطه روی نقشه مشخص کنید.', '#theftMap');
      }
      if (!form.querySelector('[name="location_address"]')?.value.trim()) {
        return fail('نشانی تقریبی محل رخداد را از نقشه دریافت یا دستی وارد کنید.', '[name="location_address"]');
      }
      return true;
    }

    if (index === 2) {
      const imei = digitOnly(form.querySelector('[name="imei"]')?.value);
      if (imei.length !== 15) return fail('IMEI باید دقیقاً ۱۵ رقم باشد.', '[name="imei"]');
      const brand = form.querySelector('[name="device_brand"]')?.value.trim() || '';
      const model = form.querySelector('[name="device_model"]')?.value.trim() || '';
      const source = form.querySelector('[name="device_source"]')?.value || 'unknown';
      if (source === 'unknown' || source === 'manual' || !brand || !model) {
        let modelMap = {};
        try { modelMap = JSON.parse(document.getElementById('ifx-theft-catalog-json')?.value || '{}'); } catch (_) {}
        const allowedModels = modelMap[brand] || [];
        if (!brand || !allowedModels.includes(model)) {
          return fail('برند و مدل را از فهرست مخزن مرکزی انتخاب کنید.', !brand ? '[name="device_brand"]' : '[name="device_model"]');
        }
      }
      return true;
    }

    if (index === 3) {
      if ((form.querySelector('[name="reporter_name"]')?.value.trim().length || 0) < 3) return fail('نام و نام خانوادگی مالک را کامل وارد کنید.', '[name="reporter_name"]');
      if (!nationalCodeValid(form.querySelector('[name="national_code"]')?.value)) return fail('کد ملی مالک معتبر نیست؛ آن را بررسی کنید.', '[name="national_code"]');
      if (!/^09\d{9}$/.test(digitOnly(form.querySelector('[name="reporter_phone"]')?.value))) return fail('شماره موبایل باید ۱۱ رقم و با 09 شروع شود.', '[name="reporter_phone"]');
      if (!form.querySelector('[name="otp_token"]')?.value || form.querySelector('#otpVerified')?.value !== '1') return fail('ابتدا کد پیامکی شماره موبایل مالک را تأیید کنید.', '#otpCode');
      return true;
    }

    if (index === 4 && !form.querySelector('[name="terms_accepted"]')?.checked) {
      return fail('برای ثبت گزارش، پذیرش قوانین الزامی است.', '[name="terms_accepted"]');
    }
    return true;
  }

  // Own the navigation in capture phase so the legacy unconditional wizard
  // handler cannot skip validation or advance two steps at once.
  next.addEventListener('click', (event) => {
    event.preventDefault();
    event.stopImmediatePropagation();
    if (validStep(activeStep)) showStep(activeStep + 1);
  }, true);

  previous?.addEventListener('click', (event) => {
    event.preventDefault();
    event.stopImmediatePropagation();
    showStep(activeStep - 1);
  }, true);

  form.addEventListener('submit', (event) => {
    for (let index = 1; index < steps.length; index += 1) {
      if (!validStep(index)) {
        event.preventDefault();
        showStep(index);
        validStep(index);
        return;
      }
    }
    queueMicrotask(() => {
      if (!event.defaultPrevented && submit) {
        submit.setAttribute('aria-busy', 'true');
        submit.disabled = true;
      }
    });
  }, true);

  const hasErrors = document.getElementById('ifx-theft-has-errors')?.value === '1';
  const errorStep = Number(document.getElementById('ifx-theft-error-step')?.value || 0);
  const registerPanel = document.getElementById('registerPanel');
  if (registerPanel && 'IntersectionObserver' in window) {
    new IntersectionObserver(([entry]) => {
      document.body.classList.toggle('theft-form-visible', entry.isIntersecting && registerPanel.classList.contains('active'));
    }, { threshold: 0.1 }).observe(registerPanel);
  } else {
    document.body.classList.add('theft-form-visible');
  }
  showStep(hasErrors ? errorStep : 0, { scroll: hasErrors });
})();
