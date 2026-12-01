(function () {
  "use strict";

  if (!document.getElementById("iranfixit-suggestion-select-style")) {
    const style = document.createElement("style");
    style.id = "iranfixit-suggestion-select-style";
    style.textContent = `
      .suggestion-combobox{position:relative;min-width:0;width:100%;isolation:isolate}
      .inline-control>.suggestion-combobox,.part-picker-inline>.suggestion-combobox{flex:1 1 auto;min-width:0}
      .suggestion-combobox.is-open{z-index:10020}
      .suggestion-input{width:100%;padding-inline-start:34px!important;background-image:none!important;cursor:text}
      .suggestion-combobox::after{content:"⌄";position:absolute;inset-inline-start:12px;top:21px;z-index:2;translate:0 -50%;color:var(--muted,var(--sa-muted,#64748b));font-size:20px;font-weight:900;line-height:1;pointer-events:none;transition:transform .18s ease}
      .suggestion-combobox.is-open::after{transform:rotate(180deg)}
      .suggestion-panel{position:absolute;inset-inline:0;top:calc(100% + 6px);z-index:10030;display:none;max-height:min(310px,48vh);overflow:auto;overscroll-behavior:contain;padding:6px;background:var(--surface,#fff);color:var(--text,var(--sa-text,#172033));border:1px solid var(--line,var(--sa-line,#dbe3ef));border-radius:14px;box-shadow:0 20px 48px rgba(15,23,42,.18);direction:rtl}
      .suggestion-combobox.is-open .suggestion-panel{display:grid;gap:3px}
      .suggestion-option{width:100%;min-height:40px;border:0;border-radius:9px;background:transparent;color:inherit;padding:8px 10px;text-align:right;font:inherit;font-weight:800;line-height:1.6;cursor:pointer}
      .suggestion-option:hover,.suggestion-option.is-active{background:var(--surface-2,var(--sa-surface-2,#f1f5f9));color:var(--brand,var(--sa-brand,#245eea))}
      .suggestion-empty{padding:14px 10px;text-align:center;color:var(--muted,var(--sa-muted,#64748b));font-size:12px}
      .suggestion-chips{display:flex;flex-wrap:wrap;gap:6px;margin-top:6px}
      .suggestion-chip{border:1px solid var(--line,var(--sa-line,#dbe3ef));border-radius:999px;background:var(--surface-2,var(--sa-surface-2,#f3f6fa));color:var(--text,var(--sa-text,#172033));padding:5px 9px;font:inherit;font-size:11px;font-weight:850;cursor:pointer}
    `;
    document.head.appendChild(style);
  }

  let sequence = 0;
  const instances = new Set();
  const normalize = (value) => String(value || "")
    .normalize("NFKC")
    .toLocaleLowerCase("fa-IR")
    .replace(/[يى]/g, "ی")
    .replace(/[ك]/g, "ک")
    .replace(/[\s\u200c\-_./()]+/g, "");

  function availableOptions(select) {
    return Array.from(select.options).filter((option) => (
      option.value && !option.disabled && !option.hidden &&
      option.dataset.inventoryBlocked !== "1" &&
      option.dataset.brandFilterBlocked !== "1"
    ));
  }

  function closeOthers(current) {
    instances.forEach((instance) => {
      if (instance !== current) instance.close();
    });
  }

  function bind(select) {
    if (!select || select.dataset.suggestionReady === "1") return select;
    select.dataset.suggestionReady = "1";
    const wasRequired = select.required;
    select.required = false;
    select.hidden = true;
    select.setAttribute("aria-hidden", "true");

    const combobox = document.createElement("div");
    combobox.className = "suggestion-combobox";
    const input = document.createElement("input");
    input.type = "text";
    input.className = select.classList.contains("sa-control") ? "sa-control suggestion-input" : "control suggestion-input";
    const configuredPlaceholder = select.dataset.suggestPlaceholder || select.dataset.searchPlaceholder || "";
    const allowCustom = select.dataset.suggestAllowCustom === "true";
    input.placeholder = configuredPlaceholder.includes("جستجو")
      ? "نام یا بخشی از اطلاعات را تایپ کنید"
      : (configuredPlaceholder || "برای مشاهده پیشنهادها تایپ کنید");
    input.autocomplete = "off";
    input.required = wasRequired;
    input.setAttribute("role", "combobox");
    input.setAttribute("aria-autocomplete", "list");
    input.setAttribute("aria-expanded", "false");

    const panel = document.createElement("div");
    panel.id = `iranfixit-suggestions-${++sequence}`;
    panel.className = "suggestion-panel";
    panel.setAttribute("role", "listbox");
    input.setAttribute("aria-controls", panel.id);
    combobox.append(input, panel);
    select.insertAdjacentElement("beforebegin", combobox);

    const chips = select.multiple ? document.createElement("div") : null;
    if (chips) {
      chips.className = "suggestion-chips";
      combobox.appendChild(chips);
    }

    const optionLabel = (option) => option.dataset.suggestionLabel || option.textContent.trim();
    let renderedOptions = [];
    let activeIndex = -1;
    // A selected default (for example the workshop owner) must not turn the
    // first click on a responsible-technician selector into a one-item search.
    // Keep the selected value intact, but show every eligible option until the
    // operator starts typing.
    let showAllOnOpen = false;

    const syncInput = () => {
      if (select.multiple) return;
      const selected = select.selectedOptions[0];
      input.value = selected && selected.value ? optionLabel(selected) : "";
      input.setCustomValidity("");
    };

    const renderChips = () => {
      if (!chips) return;
      chips.replaceChildren();
      Array.from(select.selectedOptions).filter((option) => option.value).forEach((option) => {
        const chip = document.createElement("button");
        chip.type = "button";
        chip.className = "suggestion-chip";
        chip.textContent = `${optionLabel(option)} ×`;
        chip.addEventListener("click", () => {
          option.selected = false;
          select.dispatchEvent(new Event("change", { bubbles: true }));
          renderChips();
        });
        chips.appendChild(chip);
      });
    };

    const close = () => {
      combobox.classList.remove("is-open");
      input.setAttribute("aria-expanded", "false");
      activeIndex = -1;
    };

    const choose = (option) => {
      if (!option) return false;
      if (select.multiple) {
        option.selected = true;
        input.value = "";
        renderChips();
      } else {
        select.value = option.value;
        input.value = optionLabel(option);
        close();
      }
      input.setCustomValidity("");
      select.dispatchEvent(new Event("change", { bubbles: true }));
      return true;
    };

    const render = () => {
      const query = showAllOnOpen ? "" : normalize(input.value);
      const limit = Math.max(10, Number(select.dataset.suggestionLimit || 80));
      const showAll = select.dataset.suggestShowAll === "true" || select.dataset.suggestShowAll === "1";
      const matchedOptions = availableOptions(select)
        .filter((option) => !query || normalize(optionLabel(option)).includes(query) || normalize(option.value).includes(query));
      renderedOptions = showAll ? matchedOptions : matchedOptions.slice(0, limit);
      panel.replaceChildren();
      activeIndex = -1;
      if (!renderedOptions.length) {
        const empty = document.createElement("div");
        empty.className = "suggestion-empty";
        empty.textContent = allowCustom
          ? "موردی پیدا نشد؛ همین عبارت را می‌توانید به‌صورت دستی ثبت کنید."
          : "پیشنهادی مطابق عبارت واردشده پیدا نشد.";
        panel.appendChild(empty);
      } else {
        renderedOptions.forEach((option) => {
          const button = document.createElement("button");
          button.type = "button";
          button.className = "suggestion-option";
          button.setAttribute("role", "option");
          button.textContent = optionLabel(option);
          button.addEventListener("pointerdown", (event) => event.preventDefault());
          button.addEventListener("click", () => choose(option));
          panel.appendChild(button);
        });
      }
    };

    const open = (showAllOptions = false) => {
      if (input.disabled) return;
      showAllOnOpen = showAllOptions && (
        select.dataset.suggestShowAll === "true" || select.dataset.suggestShowAll === "1"
      );
      closeOthers(instance);
      render();
      combobox.classList.add("is-open");
      input.setAttribute("aria-expanded", "true");
    };

    const findExact = (value) => {
      const key = normalize(value);
      if (!key) return null;
      return availableOptions(select).find((option) => (
        normalize(optionLabel(option)) === key || normalize(option.value) === key
      )) || null;
    };

    const commitCustom = () => {
      const value = String(input.value || "").trim();
      if (!allowCustom || select.multiple || value.length < 2) return false;
      const exact = findExact(value);
      if (exact) return choose(exact);
      const option = new Option(value, value, true, true);
      option.dataset.customValue = "1";
      select.add(option);
      input.value = value;
      input.setCustomValidity("");
      select.dispatchEvent(new Event("change", { bubbles: true }));
      close();
      return true;
    };

    const commitExact = () => {
      const exact = findExact(input.value);
      if (exact) return choose(exact);
      if (!select.multiple && select.value) {
        select.value = "";
        select.dispatchEvent(new Event("change", { bubbles: true }));
      }
      return false;
    };

    const refresh = () => {
      input.disabled = select.disabled;
      if (document.activeElement === input) render();
      else if (!select.multiple) syncInput();
      renderChips();
    };

    const setActive = (nextIndex) => {
      const buttons = Array.from(panel.querySelectorAll(".suggestion-option"));
      if (!buttons.length) return;
      activeIndex = (nextIndex + buttons.length) % buttons.length;
      buttons.forEach((button, index) => button.classList.toggle("is-active", index === activeIndex));
      buttons[activeIndex].scrollIntoView({ block: "nearest" });
    };

    input.addEventListener("focus", () => open(true));
    input.addEventListener("click", () => open(true));
    input.addEventListener("input", () => {
      showAllOnOpen = false;
      input.setCustomValidity("");
      const exact = findExact(input.value);
      if (exact && !select.multiple) {
        const previous = select.value;
        select.value = exact.value;
        if (previous !== select.value) select.dispatchEvent(new Event("change", { bubbles: true }));
      } else if (!select.multiple && select.value) {
        select.value = "";
        select.dispatchEvent(new Event("change", { bubbles: true }));
      }
      open(false);
    });
    input.addEventListener("blur", () => {
      window.setTimeout(() => {
        close();
        if (input.value && !findExact(input.value)) {
          if (!commitCustom()) input.setCustomValidity("یکی از پیشنهادهای فهرست را انتخاب کنید.");
        }
      }, 100);
    });
    input.addEventListener("keydown", (event) => {
      if (event.key === "ArrowDown") {
        event.preventDefault();
        if (!combobox.classList.contains("is-open")) open(true);
        setActive(activeIndex + 1);
      } else if (event.key === "ArrowUp") {
        event.preventDefault();
        if (!combobox.classList.contains("is-open")) open(true);
        setActive(activeIndex - 1);
      } else if (event.key === "Enter") {
        const option = activeIndex >= 0 ? renderedOptions[activeIndex] : findExact(input.value);
        if (option) {
          event.preventDefault();
          choose(option);
        } else if (allowCustom && input.value.trim()) {
          event.preventDefault();
          commitCustom();
        }
      } else if (event.key === "Escape") {
        close();
      }
    });

    const form = select.closest("form");
    form?.addEventListener("submit", (event) => {
      if (!select.value && input.value && !commitExact()) commitCustom();
      const invalid = wasRequired && (select.multiple ? !select.selectedOptions.length : !select.value);
      if (!invalid) return;
      event.preventDefault();
      input.setCustomValidity("انتخاب یکی از پیشنهادها الزامی است.");
      input.reportValidity();
      input.focus();
      open();
    });

    const instance = { close };
    instances.add(instance);
    select._refreshSuggestions = refresh;
    select._syncSuggestion = syncInput;
    select._suggestionInput = input;
    select._suggestionPanel = panel;
    select._commitSuggestionCustom = commitCustom;
    select.addEventListener("iranfixit:filter-options", refresh);
    select.addEventListener("iranfixit:suggestions-refresh", refresh);
    refresh();
    return select;
  }

  document.addEventListener("pointerdown", (event) => {
    if (!event.target.closest(".suggestion-combobox")) closeOthers(null);
  });

  function bindAll(root) {
    (root || document).querySelectorAll("select").forEach((select) => {
      if (select.dataset.noSuggest === "1" || select.dataset.noSuggest === "true") return;
      const explicit = select.hasAttribute("data-suggest-select") || select.hasAttribute("data-searchable-select");
      const usefulList = select.options.length >= Number(select.dataset.suggestThreshold || 7);
      if (explicit || usefulList) bind(select);
    });
  }

  window.IranFixitSuggestionSelect = { bind, bindAll, normalize };
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", () => bindAll(document));
  else bindAll(document);
  const observer = new MutationObserver((mutations) => {
    mutations.forEach((mutation) => mutation.addedNodes.forEach((node) => {
      if (!(node instanceof Element)) return;
      if (node.matches("select")) bindAll(node.parentElement || document);
      else if (node.matches("option") && node.closest("select")) bindAll(node.closest("select").parentElement || document);
      else bindAll(node);
    }));
  });
  observer.observe(document.documentElement, { childList: true, subtree: true });
})();
