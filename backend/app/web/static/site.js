// Landing page: logged-in links, the client tabs and the copy button.
"use strict";

(async () => {
  // Show this site's own address in the snippets, so they also work on a local server.
  document.querySelectorAll("[data-origin]").forEach((el) => { el.textContent = location.origin; });

  const tabs = document.querySelectorAll(".tab");
  tabs.forEach((tab) => tab.addEventListener("click", () => {
    tabs.forEach((t) => t.setAttribute("aria-selected", String(t === tab)));
    document.querySelectorAll("[data-panel]").forEach((p) => { p.hidden = p.dataset.panel !== tab.dataset.tab; });
  }));

  const copy = document.querySelector(".copy");
  if (copy) copy.addEventListener("click", async () => {
    const pre = document.querySelector("[data-panel]:not([hidden])");
    const text = pre.textContent.split("\n").filter((line) => !/^\s*(#|\/\/)/.test(line)).join("\n").trim();
    try {
      await navigator.clipboard.writeText(text);
      copy.textContent = "Copied";
    } catch {
      copy.textContent = "Select and copy";
    }
    setTimeout(() => { copy.textContent = "Copy"; }, 1600);
  });

  const user = await window.twiggy.me();
  if (user) {
    document.querySelectorAll("[data-auth-link]").forEach((a) => { a.textContent = "Open Genie"; a.href = "/app"; });
    document.querySelectorAll("[data-start-link]").forEach((a) => { a.href = "/app"; });
  }
})();
