// Profile page: safety rules, address, MCP tokens and past orders.
"use strict";

(async () => {
  const { api, errorMessage, esc, requireUser, logout, toast } = window.twiggy;
  const $ = (sel, root = document) => root.querySelector(sel);

  let user = await requireUser();
  if (!user) return;
  let cities = [];

  $("[data-logout]").addEventListener("click", logout);

  function showUser() {
    const first = (user.name || "").trim().split(/\s+/)[0];
    $("[data-name]").textContent = first || "there";
    $("[data-initial]").textContent = (first || user.email)[0].toUpperCase();
    $("[data-email]").textContent = user.email;
  }

  // ---------- safety rules ----------
  const rules = $("[data-form=rules]");
  function fillRules() {
    rules.querySelectorAll("[name=diet]").forEach((r) => { r.checked = r.value === user.diet; });
    rules.querySelectorAll("[name=allergens]").forEach((c) => { c.checked = user.allergens.includes(c.value); });
    rules.default_budget.value = user.default_budget ?? "";
  }
  rules.addEventListener("submit", async (e) => {
    e.preventDefault();
    if (!rules.reportValidity()) return;
    const budget = rules.default_budget.value.trim();
    await save(rules, {
      diet: rules.querySelector("[name=diet]:checked").value,
      allergens: [...rules.querySelectorAll("[name=allergens]:checked")].map((c) => c.value),
      default_budget: budget ? Number(budget) : null,
    }, "Safety rules saved");
  });

  // ---------- name and address ----------
  const delivery = $("[data-form=delivery]");
  function fillAreas(cityName, selected) {
    const found = cities.find((c) => c.city === cityName);
    delivery.area.innerHTML = (found ? found.areas : [])
      .map((a) => `<option${a.name === selected ? " selected" : ""}>${esc(a.name)}</option>`).join("");
  }
  function fillDelivery() {
    delivery.elements.namedItem("name").value = user.name || "";
    delivery.city.innerHTML = cities.map((c) => `<option${c.city === user.city ? " selected" : ""}>${esc(c.city)}</option>`).join("");
    fillAreas(user.city, user.area);
    delivery.address_text.value = user.address_text || "";
  }
  delivery.city.addEventListener("change", () => fillAreas(delivery.city.value));
  delivery.addEventListener("submit", async (e) => {
    e.preventDefault();
    await save(delivery, {
      name: delivery.elements.namedItem("name").value,
      city: delivery.city.value,
      area: delivery.area.value,
      address_text: delivery.address_text.value,
    }, "Address saved");
  });

  async function save(form, body, done) {
    const button = form.querySelector("[type=submit]");
    button.disabled = true;
    const { ok, data } = await api("/api/me", { method: "PATCH", body });
    button.disabled = false;
    if (!ok) { toast(errorMessage(data), "error"); return; }
    user = data;
    showUser();
    toast(done);
  }

  // ---------- tokens ----------
  const tokenForm = $("[data-form=token]");
  const tokenList = $(".token-list");
  const reveal = $(".reveal");

  function when(iso) {
    if (!iso) return "never";
    const d = new Date(iso);
    return d.toLocaleDateString("en-IN", { day: "numeric", month: "short" }) + ", " +
      d.toLocaleTimeString("en-IN", { hour: "numeric", minute: "2-digit" });
  }

  async function loadTokens() {
    const { ok, data } = await api("/api/tokens");
    if (!ok) { tokenList.innerHTML = `<li class="empty">${esc(errorMessage(data))}</li>`; return; }
    if (!data.length) {
      tokenList.innerHTML = '<li class="empty">No tokens yet. Make one for each app you want to order from.</li>';
      return;
    }
    tokenList.innerHTML = data.map((t) => `
      <li class="token${t.revoked_at ? " revoked" : ""}">
        <span class="key" aria-hidden="true"></span>
        <div class="t-main">
          <b>${esc(t.name || "Unnamed token")}</b>
          <span class="mono">twg_…${esc(t.hint)}</span>
        </div>
        <div class="t-meta">Made ${when(t.created_at)} · last used ${when(t.last_used_at)}</div>
        ${t.revoked_at
          ? `<span class="tag">Revoked</span>`
          : `<button class="linkbtn danger" type="button" data-revoke="${esc(t.id)}">Revoke</button>`}
      </li>`).join("");
  }

  tokenForm.addEventListener("submit", async (e) => {
    e.preventDefault();
    const button = tokenForm.querySelector("[type=submit]");
    button.disabled = true;
    const { ok, data } = await api("/api/tokens", { method: "POST", body: { name: tokenForm.elements.namedItem("name").value || null } });
    button.disabled = false;
    if (!ok) { toast(errorMessage(data), "error"); return; }
    tokenForm.reset();
    $("[data-secret]").textContent = data.token;
    reveal.hidden = false;
    reveal.scrollIntoView({ behavior: "smooth", block: "nearest" });
    loadTokens();
  });

  $("[data-copy-secret]").addEventListener("click", async (e) => {
    try {
      await navigator.clipboard.writeText($("[data-secret]").textContent);
      e.target.textContent = "Copied";
    } catch {
      e.target.textContent = "Select and copy";
    }
    setTimeout(() => { e.target.textContent = "Copy"; }, 1600);
  });

  tokenList.addEventListener("click", async (e) => {
    const id = e.target.dataset.revoke;
    if (!id) return;
    // Two clicks, so a stray click can't cut off a working client.
    if (e.target.dataset.armed !== "1") {
      e.target.dataset.armed = "1";
      e.target.textContent = "Click again to revoke";
      setTimeout(() => { e.target.dataset.armed = ""; e.target.textContent = "Revoke"; }, 3000);
      return;
    }
    const { ok, data } = await api(`/api/tokens/${id}`, { method: "DELETE" });
    if (!ok) { toast(errorMessage(data), "error"); return; }
    toast("Token revoked. Apps using it can no longer order.");
    loadTokens();
  });

  // ---------- past orders ----------
  const STATUS = {
    PLACED: "Placed", ACCEPTED: "Accepted", PREPARING: "Cooking",
    OUT_FOR_DELIVERY: "On the way", DELIVERED: "Delivered", CANCELLED: "Cancelled",
  };
  async function loadOrders() {
    const list = $(".orders");
    const { ok, data } = await api("/api/orders");
    if (!ok || !data.length) {
      list.innerHTML = '<li class="empty">No orders yet. Your first one is a sentence away.</li>';
      return;
    }
    list.innerHTML = data.map((o) => `
      <li class="order">
        <div class="o-main">
          <b>${esc(o.restaurant_name)}</b>
          <span>${o.items.map((i) => `${esc(i.name)}${i.quantity > 1 ? ` × ${i.quantity}` : ""}`).join(", ")}</span>
        </div>
        <span class="o-when">${when(o.placed_at)}</span>
        <span class="status s-${o.status.toLowerCase()}">${STATUS[o.status] || esc(o.status)}</span>
        <span class="o-total">₹${o.total.toLocaleString("en-IN")}</span>
      </li>`).join("");
  }

  const locations = await api("/api/locations");
  cities = locations.ok ? locations.data : [{ city: user.city, areas: [{ name: user.area }] }];
  showUser();
  fillRules();
  fillDelivery();
  $(".profile").hidden = false;
  loadTokens();
  loadOrders();
})();
