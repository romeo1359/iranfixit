(function () {
  "use strict";

  const toEnglishDigits = (value) => String(value || "")
    .replace(/[۰-۹]/g, (digit) => String("۰۱۲۳۴۵۶۷۸۹".indexOf(digit)))
    .replace(/[٠-٩]/g, (digit) => String("٠١٢٣٤٥٦٧٨٩".indexOf(digit)));

  const clean = (value) => toEnglishDigits(value).replace(/\D/g, "").slice(0, 15);

  function isImeiInput(input) {
    if (!input || input.tagName !== "INPUT") return false;
    if (["file", "hidden", "checkbox", "radio"].includes((input.type || "").toLowerCase())) return false;
    return /imei/i.test(input.name || "") || /imei/i.test(input.id || "");
  }

  function bind(input) {
    if (!isImeiInput(input) || input.dataset.imeiDigitsReady === "1") return;
    input.dataset.imeiDigitsReady = "1";
    input.inputMode = "numeric";
    if (!input.maxLength || input.maxLength < 0 || input.maxLength > 15) input.maxLength = 15;
    input.setAttribute("pattern", "[0-9۰-۹٠-٩]{0,15}");
    input.addEventListener("input", () => {
      const digits = clean(input.value);
      if (input.value !== digits) input.value = digits;
    });
    input.addEventListener("paste", () => window.setTimeout(() => {
      input.value = clean(input.value);
      input.dispatchEvent(new Event("input", { bubbles: true }));
    }, 0));
  }

  function bindAll(root) {
    if (root?.matches?.("input")) bind(root);
    (root || document).querySelectorAll?.("input").forEach(bind);
  }

  window.IranFixitImeiInput = { bind, bindAll, clean };
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", () => bindAll(document));
  else bindAll(document);
  new MutationObserver((records) => records.forEach((record) => record.addedNodes.forEach(bindAll)))
    .observe(document.documentElement, { childList: true, subtree: true });
})();
