(() => {
  const faDigits = (value) => String(value).replace(/\d/g, (digit) => "۰۱۲۳۴۵۶۷۸۹"[digit]);
  const articleForm = document.querySelector("[data-article-form]");
  const editor = document.querySelector("[data-blog-editor]");
  const bodySource = document.getElementById("id_body_html");

  if (editor && bodySource) {
    editor.innerHTML = bodySource.value;
    editor.addEventListener("input", () => { bodySource.value = editor.innerHTML; });
    document.querySelectorAll("[data-editor-command]").forEach((button) => {
      button.addEventListener("click", () => {
        editor.focus();
        const command = button.dataset.editorCommand;
        if (command === "createLink") {
          const url = window.prompt("نشانی کامل لینک (https://) را وارد کنید");
          if (url && /^https?:\/\//i.test(url)) document.execCommand(command, false, url);
        } else {
          document.execCommand(command, false, button.dataset.editorValue || null);
        }
        bodySource.value = editor.innerHTML;
      });
    });
  }

  // Image previews are shared by article covers and author profile photos.
  document.querySelectorAll("[data-image-picker]").forEach((picker) => {
    const input = picker.querySelector("input[type=file]");
    const image = picker.querySelector("[data-image-preview]");
    const placeholder = picker.querySelector("[data-image-placeholder]");
    const filename = picker.querySelector("[data-image-filename]");
    if (!input || !image) return;
    let localUrl = "";
    input.addEventListener("change", () => {
      const file = input.files?.[0];
      if (!file) return;
      if (!file.type.startsWith("image/")) {
        input.value = "";
        if (filename) filename.textContent = "لطفاً یک فایل تصویری انتخاب کنید.";
        return;
      }
      if (localUrl) URL.revokeObjectURL(localUrl);
      localUrl = URL.createObjectURL(file);
      image.src = localUrl;
      image.hidden = false;
      if (placeholder) placeholder.hidden = true;
      if (filename) filename.textContent = file.name;
    });
  });

  if (!articleForm) return;

  const byId = (name) => document.getElementById(`id_${name}`);
  const title = byId("title");
  const slug = byId("slug");
  const metaTitle = byId("meta_title");
  const excerpt = byId("excerpt");
  const metaDescription = byId("meta_description");
  const canonical = byId("canonical_url");
  const focusKeyword = byId("focus_keyword");
  const keywords = byId("secondary_keywords");
  const seoTitleNodes = document.querySelectorAll("[data-google-title]");
  const seoDescriptionNodes = document.querySelectorAll("[data-google-description]");
  const seoUrlNodes = document.querySelectorAll("[data-google-url]");

  const updateGooglePreview = () => {
    const visibleTitle = (metaTitle?.value.trim() || title?.value.trim() || "عنوان مقاله در نتیجه جستجو");
    const description = (metaDescription?.value.trim() || excerpt?.value.trim() || "توضیحات مقاله در نتیجه جستجو نمایش داده می‌شود.");
    const generatedSlug = slug?.value.trim() || "عنوان-مقاله";
    const url = canonical?.value.trim() || `${window.location.origin}/blog/${generatedSlug}/`;
    seoTitleNodes.forEach((node) => { node.textContent = visibleTitle; });
    seoDescriptionNodes.forEach((node) => { node.textContent = description; });
    seoUrlNodes.forEach((node) => { node.textContent = url; });
    document.querySelectorAll("[data-title-count]").forEach((node) => { node.textContent = faDigits(visibleTitle.length); });
    document.querySelectorAll("[data-description-count]").forEach((node) => { node.textContent = faDigits(description.length); });
  };
  [title, slug, metaTitle, excerpt, metaDescription, canonical].forEach((field) => field?.addEventListener("input", updateGooglePreview));
  updateGooglePreview();

  // FAQs remain a normal JSONField on the backend; this small builder only improves editing.
  const faqJson = byId("faqs");
  const faqList = document.querySelector("[data-faq-list]");
  const suggestionBox = document.querySelector("[data-faq-suggestions]");
  let faqs = [];
  try { faqs = JSON.parse(faqJson?.value || "[]"); } catch { faqs = []; }
  if (!Array.isArray(faqs)) faqs = [];
  faqs = faqs.filter((row) => row && typeof row === "object").map((row) => ({ question: String(row.question || ""), answer: String(row.answer || "") }));

  const syncFaqs = () => {
    if (faqJson) faqJson.value = JSON.stringify(faqs.filter((row) => row.question.trim() || row.answer.trim()));
  };
  const addFaq = (question = "", answer = "", focusInput = true) => {
    const row = { question, answer };
    faqs.push(row);
    const card = document.createElement("div");
    card.className = "blog-faq-item";
    const questionLabel = document.createElement("label");
    questionLabel.textContent = "پرسش";
    const questionInput = document.createElement("input");
    questionInput.type = "text";
    questionInput.maxLength = 240;
    questionInput.placeholder = "مثلاً هزینه یا زمان تعمیر چقدر است؟";
    questionInput.value = question;
    const answerLabel = document.createElement("label");
    answerLabel.textContent = "پاسخ";
    const answerInput = document.createElement("textarea");
    answerInput.rows = 2;
    answerInput.maxLength = 1200;
    answerInput.placeholder = "پاسخ دقیق و مبتنی بر اطلاعات واقعی را بنویسید.";
    answerInput.value = answer;
    const remove = document.createElement("button");
    remove.type = "button";
    remove.className = "blog-faq-remove";
    remove.textContent = "حذف";
    questionLabel.append(questionInput);
    answerLabel.append(answerInput);
    card.append(questionLabel, answerLabel, remove);
    faqList?.append(card);
    const update = () => {
      row.question = questionInput.value;
      row.answer = answerInput.value;
      syncFaqs();
    };
    questionInput.addEventListener("input", update);
    answerInput.addEventListener("input", update);
    remove.addEventListener("click", () => {
      faqs = faqs.filter((item) => item !== row);
      card.remove();
      syncFaqs();
    });
    syncFaqs();
    if (focusInput) questionInput.focus();
  };

  const makeSuggestions = () => {
    if (!suggestionBox) return;
    const keyword = (focusKeyword?.value.trim() || keywords?.value.split(/[،,\n]/).map((item) => item.trim()).filter(Boolean)[0] || title?.value.trim() || "تعمیر این دستگاه").replace(/[؟?]+$/, "");
    const safeKeyword = keyword.length > 80 ? keyword.slice(0, 80).trim() : keyword;
    const candidates = [
      `هزینهٔ ${safeKeyword} چقدر است؟`,
      `تعمیر ${safeKeyword} معمولاً چقدر زمان می‌برد؟`,
      `چه زمانی برای ${safeKeyword} باید به تعمیرکار مراجعه کرد؟`,
      `قبل از ${safeKeyword} چه نکاتی را باید بدانیم؟`,
    ];
    suggestionBox.replaceChildren();
    const label = document.createElement("span");
    label.className = "blog-faq-suggestion-label";
    label.textContent = "پیشنهاد پرسش:";
    suggestionBox.append(label);
    candidates.forEach((question) => {
      if (faqs.some((row) => row.question.trim() === question)) return;
      const button = document.createElement("button");
      button.type = "button";
      button.textContent = `+ ${question}`;
      button.addEventListener("click", () => {
        addFaq(question);
        makeSuggestions();
      });
      suggestionBox.append(button);
    });
  };
  [title, focusKeyword, keywords].forEach((field) => field?.addEventListener("input", makeSuggestions));
  document.querySelector("[data-add-faq]")?.addEventListener("click", () => addFaq());
  faqs.forEach((row) => addFaq(row.question, row.answer, false));
  makeSuggestions();

  articleForm.addEventListener("submit", (event) => {
    if (editor && bodySource) bodySource.value = editor.innerHTML;
    syncFaqs();
    const incomplete = faqs.find((row) => Boolean(row.question.trim()) !== Boolean(row.answer.trim()));
    if (incomplete) {
      event.preventDefault();
      window.alert("برای هر پرسشی که وارد کرده‌اید، پاسخ را هم تکمیل کنید یا ردیف را حذف کنید.");
      document.querySelector("[data-faq-list]")?.scrollIntoView({ behavior: "smooth", block: "center" });
    }
  });
})();
