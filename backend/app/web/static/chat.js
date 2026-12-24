// The Genie chat page: streams a turn from POST /api/genie/chat and draws the
// replies, the tool calls Genie made (open any to see input and output), the
// bill from preview_order, and the cart.
"use strict";

(async () => {
  const { api, errorMessage, esc, requireUser, logout } = window.twiggy;
  const user = await requireUser();
  if (!user) return;

  const $ = (sel) => document.querySelector(sel);
  const feed = $("[data-feed]");
  const hello = $("[data-hello]");
  const form = $("[data-composer]");
  const box = form.elements.namedItem("message");
  const sendBtn = form.querySelector(".send");
  const convList = $("[data-convs]");
  const cartBox = $("[data-cart]");

  const LEAF = '<svg width="12" height="12" viewBox="0 0 20 20" aria-hidden="true"><path d="M3 17C4 8 10 3 18 2c-1 8-6 14-15 15Z" fill="#fff"/></svg>';
  const rupees = (n) => `₹${Number(n).toLocaleString("en-IN")}`;
  const timeIST = (iso) => new Date(iso).toLocaleTimeString("en-IN", { timeZone: "Asia/Kolkata", hour: "numeric", minute: "2-digit" });

  let conversationId = null;
  let busy = false;
  // The order simulator runs cooking and travel faster than real time (D-017).
  // Say so on the card, or a 47-minute ETA arriving in 5 minutes looks like a bug.
  const health = await api("/health");   // before any card is drawn, reloaded conversations included
  const simSpeed = (health.ok && health.data.sim_speed) || 1;

  // ---------- page frame ----------
  document.querySelectorAll("[data-name]").forEach((el) => { el.textContent = user.name.split(" ")[0]; });
  $("[data-initial]").textContent = user.name.trim().charAt(0).toUpperCase();
  $("[data-logout]").addEventListener("click", logout);
  drawChecks(user);
  $(".chat").hidden = false;

  function drawChecks(u) {
    const diet = { veg: "Veg only", eggetarian: "Veg + egg", jain: "Jain", nonveg: "Eats everything" }[u.diet] || u.diet;
    const rows = [`<li><b>Diet</b>${esc(diet)}</li>`];
    rows.push(`<li><b>Allergies</b>${u.allergens.length ? esc(u.allergens.map((a) => a.replace("_", " ")).join(", ")) : "None"}</li>`);
    rows.push(`<li><b>Budget</b>${u.default_budget ? `Asks above ${rupees(u.default_budget)}` : "No limit"}</li>`);
    rows.push(`<li><b>Deliver to</b>${esc(u.area)}, ${esc(u.city)}</li>`);
    $("[data-checks]").innerHTML = rows.join("");
  }

  // ---------- small text formatting: **bold**, lists, paragraphs ----------
  function format(text) {
    const blocks = esc(text.trim()).split(/\n{2,}/);
    return blocks.map((block) => {
      const lines = block.split("\n");
      if (lines.every((l) => /^\s*([-*•]|\d+\.)\s+/.test(l))) {
        return `<ul>${lines.map((l) => `<li>${inline(l.replace(/^\s*([-*•]|\d+\.)\s+/, ""))}</li>`).join("")}</ul>`;
      }
      return `<p>${lines.map(inline).join("<br>")}</p>`;
    }).join("");
  }
  const inline = (s) => s.replace(/\*\*(.+?)\*\*/g, "<strong>$1</strong>").replace(/`([^`]+)`/g, "<code>$1</code>");

  // ---------- messages ----------
  function scrollDown() { feed.scrollTop = feed.scrollHeight; }

  function addUser(text) {
    hello.hidden = true;
    const el = document.createElement("div");
    el.className = "m me";
    el.textContent = text;
    feed.append(el);
    scrollDown();
  }

  // One Genie reply. Text and tool calls are drawn in the order they happen.
  function newReply() {
    hello.hidden = true;
    const el = document.createElement("div");
    el.className = "m genie";
    el.innerHTML = `<div class="who"><span class="av">${LEAF}</span>Genie <small data-took></small></div><div class="body"><span class="typing" aria-label="Genie is thinking"><i></i><i></i><i></i></span></div>`;
    feed.append(el);
    scrollDown();
    const body = el.querySelector(".body");
    let textEl = null, textRaw = "", toolsEl = null;
    const calls = new Map();

    function clearTyping() { body.querySelector(".typing")?.remove(); }
    return {
      el,
      text(piece) {
        clearTyping();
        if (!textEl) { textEl = document.createElement("div"); textEl.className = "text"; body.append(textEl); textRaw = ""; toolsEl = null; }
        textRaw += piece;
        textEl.innerHTML = format(textRaw);
        scrollDown();
      },
      toolCall({ id, name, input }) {
        clearTyping();
        if (!toolsEl) { toolsEl = document.createElement("div"); toolsEl.className = "tools"; body.append(toolsEl); textEl = null; }
        const d = document.createElement("details");
        d.className = "tool pending";
        d.innerHTML = `<summary><span class="t-name">${esc(name)}</span><span class="t-out">working…</span></summary>
          <div class="t-io"><div><span>Input</span><pre>${esc(pretty(input))}</pre></div><div data-out></div></div>`;
        toolsEl.append(d);
        calls.set(id, d);
        scrollDown();
      },
      toolResult(r) {
        const d = calls.get(r.id);
        if (!d) return;
        d.classList.remove("pending");
        d.classList.add(r.ok ? "ok" : "bad");
        d.querySelector(".t-out").textContent = r.ok ? summarise(r.name, r.result) : (r.error?.code || "error");
        d.querySelector("[data-out]").innerHTML = `<span>${r.ok ? "Output" : "Error"}</span><pre>${esc(pretty(r.ok ? r.result : r.error))}</pre>`;
        if (r.ok && r.name === "track_order") { body.append(trackCard(r.result)); textEl = null; toolsEl = null; }
        if (r.ok && r.name === "cancel_order") updateCards(r.result);
        if (r.ok && r.name === "preview_order") { body.append(billCard(r.result)); textEl = null; toolsEl = null; }
        if (r.ok && r.name === "place_order") {
          const stamp = [...feed.querySelectorAll(".bill .stamp")].pop();   // the bill the user said yes to
          if (stamp) { stamp.textContent = "ORDERED"; stamp.classList.add("done"); }
          body.append(trackCard(r.result)); textEl = null; toolsEl = null;
        }
        scrollDown();
      },
      error(message) {
        clearTyping();
        const p = document.createElement("p");
        p.className = "oops";
        p.textContent = message;
        body.append(p);
        scrollDown();
      },
      done(meta) {
        clearTyping();
        if (!body.children.length) body.innerHTML = '<p class="muted">(No reply.)</p>';
        if (!meta) return;
        el.querySelector("[data-took]").textContent = `· ${(meta.ms / 1000).toFixed(1)} s`;
        const bits = [`${meta.tool_calls} tool${meta.tool_calls === 1 ? "" : "s"}`, `${meta.llm_calls} model call${meta.llm_calls === 1 ? "" : "s"}`];
        if (meta.cost_usd != null) bits.push(`$${meta.cost_usd.toFixed(4)}`);
        const m = document.createElement("div");
        m.className = "meta";
        m.textContent = bits.join(" · ");
        el.append(m);
      },
    };
  }

  function pretty(value) {
    const s = JSON.stringify(value, null, 2) ?? "";
    return s.length > 4000 ? `${s.slice(0, 4000)}\n…` : s;
  }

  // The few words on a tool chip.
  function summarise(name, r) {
    if (!r) return "done";
    switch (name) {
      case "search_restaurants": return `${r.restaurants.length} found`;
      case "get_menu": return r.name;
      case "add_to_cart": case "update_cart_item": case "view_cart": return `${r.item_count} in cart · ${rupees(r.total)}`;
      case "clear_cart": return "emptied";
      case "preview_order": return rupees(r.total);
      case "place_order": return "placed";
      case "track_order": return statusLabel(r.status);
      case "cancel_order": return "cancelled";
      default: return "done";
    }
  }

  function statusLabel(s) {
    return { PLACED: "Placed", ACCEPTED: "Accepted", PREPARING: "Cooking", OUT_FOR_DELIVERY: "On the way", DELIVERED: "Delivered", CANCELLED: "Cancelled" }[s] || s;
  }

  function vegMark(type) { return type === "veg" ? '<span class="veg" title="Veg"></span>' : `<span class="nv ${esc(type)}" title="${esc(type)}"></span>`; }

  // The bill from preview_order. Nothing is ordered yet: it waits for the user's yes.
  function billCard(p) {
    const el = document.createElement("div");
    el.className = "receipt bill";
    const rows = p.items.map((i) => `<div class="row">${vegMark(i.veg_type)}<span class="n">${esc(i.name)} × ${i.quantity}</span><span>${rupees(i.line_total)}</span></div>`).join("");
    const extra = p.requires_extra_confirmation
      ? `<div class="extra"><b>Check first:</b> ${p.extra_confirmation_reasons.map(esc).join(" ")}</div>` : "";
    el.innerHTML = `<span class="stamp">AWAITING YES</span>
      <div class="r-top"><span class="r-head">${esc(p.restaurant_name)}</span><span class="r-rate">~${p.eta_minutes} min</span></div>
      <div class="r-sub">to ${esc(p.delivery_address)}</div>
      <div class="rule"></div>${rows}<div class="rule"></div>
      <div class="row"><span class="n">Total</span><span class="total">${rupees(p.total)}</span></div>
      ${extra}<div class="ok">✓ Checked against your diet, allergies and budget</div>`;
    return el;
  }

  // ---------- live tracking (G3) ----------
  // A card per order in the chat, kept current by GET /api/orders/{id}/stream.
  // One stream per order, shared by all its cards (placed, then "where is it?").
  const STEPS = ["PLACED", "ACCEPTED", "PREPARING", "OUT_FOR_DELIVERY", "DELIVERED"];
  const PROGRESS = { PLACED: 4, ACCEPTED: 16, PREPARING: 40, OUT_FOR_DELIVERY: 72, DELIVERED: 96 };
  const SCOOTER = '<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="#fff" stroke-width="2.2" stroke-linecap="round" aria-hidden="true"><circle cx="6" cy="17" r="3"/><circle cx="18" cy="17" r="3"/><path d="M9 17h6l-3-8h4M6 17l3-7h3"/></svg>';
  const ended = (s) => s === "DELIVERED" || s === "CANCELLED";
  const watched = new Map();   // order id -> EventSource

  function trackCard(o) {
    const el = document.createElement("div");
    el.className = "track";
    el.dataset.order = o.order_id;
    drawTrack(el, o);
    watch(o);
    return el;
  }

  function drawTrack(el, o) {
    const at = Object.fromEntries(o.events.map((e) => [e.status, e.at]));
    const cancelled = o.status === "CANCELLED";
    const head = cancelled ? "Cancelled" : o.status === "PLACED" ? "Order placed" : statusLabel(o.status);
    const when = cancelled ? ["Cancelled at", at.CANCELLED || o.placed_at]
      : o.status === "DELIVERED" ? ["Delivered at", at.DELIVERED || o.estimated_delivery_at]
      : ["Arrives by", o.estimated_delivery_at];
    const shown = cancelled ? STEPS.filter((s) => at[s]).concat("CANCELLED") : STEPS;
    const steps = shown.map((s) => {
      const cls = !at[s] ? "" : s === o.status && !ended(s) ? "now" : "done";
      return `<li class="${cls}">${statusLabel(s)}${at[s] ? `<time>${esc(timeIST(at[s]))}</time>` : ""}</li>`;
    }).join("");
    el.classList.toggle("over", cancelled);
    el.innerHTML = `<div class="tk-top">
        <div><b>${head}</b>${ended(o.status) ? "" : '<span class="live">LIVE</span>'}<span class="from">${esc(o.restaurant_name)} · ${rupees(o.total)}</span></div>
        <div class="by"><small>${when[0]}</small>${esc(timeIST(when[1]))}</div>
      </div>
      ${cancelled ? "" : `<div class="road" style="--progress:${PROGRESS[o.status] ?? 0}%"><span>${SCOOTER}</span></div>`}
      <ol class="steps">${steps}</ol>
      ${simSpeed > 1 && !cancelled ? `<p class="sim">Real-world ETA ~${o.eta_minutes} min · demo runs ${simSpeed}× faster</p>` : ""}`;
  }

  function updateCards(o) {
    feed.querySelectorAll(`.track[data-order="${CSS.escape(String(o.order_id))}"]`).forEach((el) => drawTrack(el, o));
  }

  function watch(o) {
    if (ended(o.status) || watched.has(o.order_id)) return;
    const es = new EventSource(`/api/orders/${encodeURIComponent(o.order_id)}/stream`);
    watched.set(o.order_id, es);
    es.addEventListener("order", (e) => updateCards(JSON.parse(e.data)));
    es.addEventListener("end", () => stopWatching(o.order_id));
    // The server closes the stream every ~50 s on purpose; EventSource reconnects by
    // itself. Only a refused stream (404, 401) leaves it closed.
    es.addEventListener("error", () => { if (es.readyState === EventSource.CLOSED) watched.delete(o.order_id); });
  }

  function stopWatching(id) {
    watched.get(id)?.close();
    watched.delete(id);
  }

  // ---------- cart panel ----------
  function drawCart(c) {
    if (!c || !c.items || !c.items.length) {
      cartBox.innerHTML = '<p class="cart-empty">Empty for now. Ask Genie for something.</p>';
      return;
    }
    const rows = c.items.map((i) => `<li>${vegMark(i.veg_type)}<span>${esc(i.name)}<small>× ${i.quantity}</small></span><b>${rupees(i.line_total)}</b></li>`).join("");
    const warn = (c.warnings || []).map((w) => `<p class="warn">${esc(w)}</p>`).join("");
    cartBox.innerHTML = `<div class="c-from">${esc(c.restaurant_name)}${c.eta_minutes ? ` <small>· ~${c.eta_minutes} min</small>` : ""}</div>
      <ul>${rows}</ul>${warn}<div class="c-total"><span>Total</span><b>${rupees(c.total)}</b></div>`;
  }

  // ---------- your usual (G2) ----------
  // "Same again" asks Genie, it does not order: the cart, the bill and the yes still happen.
  let usualName = "";
  async function loadUsual() {
    const r = await api("/api/orders/usual");
    const u = r.ok ? r.data.usual : null;
    const box = $("[data-usual]");
    box.hidden = !u || !u.delivers_to_you;
    if (box.hidden) return;
    usualName = u.restaurant_name;
    $("[data-usual-name]").textContent = u.restaurant_name;
    const dishes = u.items.map((i) => `${i.name}${i.quantity > 1 ? ` × ${i.quantity}` : ""}`).join(", ");
    $("[data-usual-dishes]").textContent = `${dishes} · ${rupees(u.total)} · ordered ${u.times_ordered} times`;
  }
  $("[data-usual-go]").addEventListener("click", () => send(`My usual from ${usualName}, please`));

  async function loadCart() {
    const r = await api("/api/cart");
    if (r.ok) drawCart(r.data);
  }

  // ---------- conversations ----------
  async function loadConversations() {
    const r = await api("/api/genie/conversations");
    if (!r.ok) return;
    const list = r.data.conversations;
    if (!list.length) { convList.innerHTML = '<li class="muted">No conversations yet.</li>'; return; }
    convList.innerHTML = list.map((c) => `<li><button type="button" data-id="${esc(c.conversation_id)}"${c.conversation_id === conversationId ? ' aria-current="true"' : ""}>${esc(c.title || "Conversation")}</button></li>`).join("");
  }

  convList.addEventListener("click", (e) => {
    const b = e.target.closest("button[data-id]");
    if (b && !busy) openConversation(b.dataset.id);
  });

  function setUrl() {
    const url = conversationId ? `/app?c=${encodeURIComponent(conversationId)}` : "/app";
    history.replaceState(null, "", url);
  }

  function clearFeed() {
    [...watched.keys()].forEach(stopWatching);
    feed.querySelectorAll(".m").forEach((m) => m.remove());
    hello.hidden = false;
  }

  async function openConversation(id) {
    const r = await api(`/api/genie/conversations/${encodeURIComponent(id)}`);
    if (!r.ok) { conversationId = null; setUrl(); window.twiggy.toast(errorMessage(r.data), "error"); return; }
    conversationId = r.data.conversation_id;
    setUrl();
    clearFeed();
    let reply = null;
    const names = new Map();   // stored results carry the call's id, not the tool's name
    for (const item of r.data.items) {
      if (item.type === "user") { reply?.done(); reply = null; addUser(item.text); continue; }
      reply ||= newReply();
      if (item.type === "assistant") reply.text(item.text);
      else if (item.type === "tool_call") { names.set(item.id, item.name); reply.toolCall(item); }
      else if (item.type === "tool_result") reply.toolResult({ ...item, name: names.get(item.id) });
    }
    reply?.done();
    loadConversations();
  }

  $("[data-new]").addEventListener("click", () => {
    if (busy) return;
    conversationId = null;
    setUrl();
    clearFeed();
    loadConversations();
    box.focus();
  });

  // ---------- sending ----------
  async function send(text) {
    if (busy || !text.trim()) return;
    busy = true;
    sendBtn.disabled = true;
    feed.setAttribute("aria-busy", "true");
    addUser(text.trim());
    box.value = "";
    grow();
    const reply = newReply();
    let meta = null, placed = false;
    try {
      const res = await fetch("/api/genie/chat", {
        method: "POST",
        credentials: "same-origin",
        headers: { "Content-Type": "application/json", Accept: "text/event-stream" },
        body: JSON.stringify({ message: text.trim(), conversation_id: conversationId }),
      });
      if (!res.ok) {
        let data = null;
        try { data = await res.json(); } catch { /* not JSON */ }
        if (res.status === 401) { location.replace("/login?next=/app"); return; }
        const code = data?.error?.code;
        reply.error(code === "CONVERSATION_FULL" ? "This conversation is full. Press “New order” to start a fresh one." : errorMessage(data));
        return;
      }
      for await (const [event, data] of readEvents(res.body)) {
        if (event === "conversation") {
          const fresh = conversationId !== data.conversation_id;
          conversationId = data.conversation_id;
          setUrl();
          if (fresh) loadConversations();
        } else if (event === "text") reply.text(data.text);
        else if (event === "tool_call") reply.toolCall(data);
        else if (event === "tool_result") reply.toolResult(data);
        else if (event === "cart") drawCart(data);
        else if (event === "error") reply.error(data.message);
        else if (event === "done") meta = data;
        if (event === "tool_result" && data.ok && data.name === "place_order") placed = true;
      }
    } catch {
      reply.error("Lost the connection to Genie. Your cart is saved; please try again.");
    } finally {
      reply.done(meta);
      if (placed) loadUsual();
      busy = false;
      sendBtn.disabled = false;
      feed.removeAttribute("aria-busy");
      box.focus();
    }
  }

  // Server-Sent Events over fetch (EventSource can only GET): split on blank lines.
  async function* readEvents(stream) {
    const reader = stream.getReader();
    const decoder = new TextDecoder();
    let buffer = "";
    for (;;) {
      const { value, done } = await reader.read();
      if (done) break;
      buffer += decoder.decode(value, { stream: true }).replace(/\r\n/g, "\n");
      let cut;
      while ((cut = buffer.indexOf("\n\n")) !== -1) {
        const chunk = buffer.slice(0, cut);
        buffer = buffer.slice(cut + 2);
        let event = "message";
        const data = [];
        for (const line of chunk.split("\n")) {
          if (line.startsWith("event:")) event = line.slice(6).trim();
          else if (line.startsWith("data:")) data.push(line.slice(5).trimStart());
        }
        if (data.length) yield [event, JSON.parse(data.join("\n"))];
      }
    }
  }

  function grow() {
    box.style.height = "auto";
    box.style.height = `${Math.min(box.scrollHeight, 160)}px`;
    box.style.overflowY = box.scrollHeight > 160 ? "auto" : "hidden";
  }

  // ---------- voice (bonus) ----------
  // The browser's own speech recognition: words appear in the box as you speak, and
  // the message is sent when you stop. Placing an order still needs a yes to the bill.
  // Hidden where the browser has no speech recognition (Firefox, for one).
  const Speech = window.SpeechRecognition || window.webkitSpeechRecognition;
  const mic = $("[data-mic]");
  if (Speech) {
    const rec = new Speech();
    rec.lang = "en-IN";            // Indian English; copes with Hinglish words too
    rec.interimResults = true;
    let listening = false, heard = "";
    const setListening = (on) => {
      listening = on;
      mic.setAttribute("aria-pressed", String(on));
      mic.classList.toggle("on", on);
      box.placeholder = on ? "Listening… say what you’d like" : "Try “paneer something, under ₹300”";
    };
    rec.onresult = (e) => {
      heard = [...e.results].map((r) => r[0].transcript).join("");
      box.value = heard;
      grow();
    };
    rec.onend = () => {
      setListening(false);
      if (heard.trim()) send(heard);
      heard = "";
    };
    rec.onerror = (e) => {
      if (e.error === "not-allowed" || e.error === "service-not-allowed") window.twiggy.toast("Microphone blocked. Allow it in the browser to speak.", "error");
      else if (e.error !== "no-speech" && e.error !== "aborted") window.twiggy.toast("Couldn’t hear that. Try again or type.", "error");
    };
    mic.addEventListener("click", () => {
      if (listening) { rec.stop(); return; }
      if (busy) return;
      heard = "";
      try { rec.start(); setListening(true); } catch { /* already starting */ }
    });
    mic.hidden = false;
  }

  form.addEventListener("submit", (e) => { e.preventDefault(); send(box.value); });
  box.addEventListener("input", grow);
  box.addEventListener("keydown", (e) => {
    if (e.key === "Enter" && !e.shiftKey && !e.isComposing) { e.preventDefault(); send(box.value); }
  });
  $("[data-ideas]").addEventListener("click", (e) => {
    const b = e.target.closest("button");
    if (b) send(b.textContent);
  });

  // ---------- start ----------
  loadCart();
  loadUsual();
  const start = new URLSearchParams(location.search).get("c");
  if (start) await openConversation(start);
  else loadConversations();
  box.focus();
})();
