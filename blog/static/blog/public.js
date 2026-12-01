(() => {
  const body = document.querySelector("[data-article-body]");
  const toc = document.querySelector("[data-article-toc]");
  const items = document.querySelector("[data-toc-items]");
  const sidebarItems = document.querySelector("[data-toc-items-copy]");
  if (body && toc && items) {
    const headings = [...body.querySelectorAll("h2, h3")];
    if (headings.length) {
      items.replaceChildren();
      if (sidebarItems) sidebarItems.replaceChildren();
      headings.forEach((heading, index) => {
        if (!heading.id) heading.id = `blog-section-${index + 1}`;
        const makeItem = () => {
          const li = document.createElement("li");
          if (heading.tagName === "H3") li.className = "nested";
          const link = document.createElement("a");
          link.href = `#${heading.id}`;
          link.textContent = heading.textContent.trim();
          li.append(link);
          return li;
        };
        items.append(makeItem());
        if (sidebarItems) sidebarItems.append(makeItem());
      });
      toc.hidden = false;
    }
  }

  document.querySelector("[data-toggle-toc]")?.addEventListener("click", (event) => {
    const button = event.currentTarget;
    const list = items;
    const expanded = button.getAttribute("aria-expanded") === "true";
    button.setAttribute("aria-expanded", String(!expanded));
    button.textContent = expanded ? "+" : "−";
    if (list) list.hidden = expanded;
  });

  document.querySelector("[data-copy-article]")?.addEventListener("click", async (event) => {
    const button = event.currentTarget;
    try {
      await navigator.clipboard.writeText(window.location.href);
      button.textContent = "✓";
      button.setAttribute("aria-label", "لینک مقاله کپی شد");
      window.setTimeout(() => { button.textContent = "⧉"; }, 1600);
    } catch (_error) {
      window.prompt("لینک مقاله را کپی کنید:", window.location.href);
    }
  });

  const progress = document.querySelector("[data-reading-progress]");
  if (progress && body) {
    const update = () => {
      const rect = body.getBoundingClientRect();
      const total = Math.max(1, body.scrollHeight - window.innerHeight);
      const current = Math.min(total, Math.max(0, -rect.top));
      progress.style.width = `${Math.round((current / total) * 100)}%`;
    };
    window.addEventListener("scroll", update, { passive: true });
    window.addEventListener("resize", update, { passive: true });
    update();
  }
})();
