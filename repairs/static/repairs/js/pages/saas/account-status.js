(() => {
  "use strict";

  const card = document.querySelector("[data-auto-refresh='true']");
  if (!card) return;

  window.setTimeout(() => window.location.reload(), 8000);
})();
