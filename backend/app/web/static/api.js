// Small helpers shared by every page: call the API and turn its errors into one readable line.
"use strict";

window.twiggy = (() => {
  async function api(path, { method = "GET", body } = {}) {
    const res = await fetch(path, {
      method,
      credentials: "same-origin",
      headers: body === undefined ? {} : { "Content-Type": "application/json" },
      body: body === undefined ? undefined : JSON.stringify(body),
    });
    let data = null;
    if (res.status !== 204) {
      try { data = await res.json(); } catch { data = null; }
    }
    return { ok: res.ok, status: res.status, data };
  }

  // The API returns errors in three shapes: our own {error: {message}}, FastAPI's
  // {detail: "text"}, and Pydantic's {detail: [{loc, msg}, ...]} for bad input.
  function errorMessage(data, fallback = "Something went wrong. Please try again.") {
    if (!data) return fallback;
    if (data.error && data.error.message) return data.error.message;
    if (typeof data.detail === "string") return data.detail;
    if (Array.isArray(data.detail) && data.detail.length) {
      const first = data.detail[0];
      const field = (first.loc || []).filter((p) => p !== "body").join(" ");
      const msg = (first.msg || "").replace(/^Value error, /, "");
      return field ? `${field.replace(/_/g, " ")}: ${msg}` : msg;
    }
    return fallback;
  }

  async function me() {
    const r = await api("/api/me");
    return r.ok ? r.data : null;
  }

  // For text that goes into innerHTML: token names, restaurant names, anything not ours.
  function esc(value) {
    return String(value ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  }

  // Send signed-out visitors to the login page, then back here.
  async function requireUser() {
    const user = await me();
    if (!user) location.replace(`/login?next=${encodeURIComponent(location.pathname)}`);
    return user;
  }

  async function logout() {
    await api("/api/auth/logout", { method: "POST" });
    location.assign("/");
  }

  let toastTimer;
  function toast(text, kind = "ok") {
    let el = document.querySelector(".toast");
    if (!el) {
      el = document.createElement("div");
      el.className = "toast";
      el.setAttribute("role", "status");
      document.body.append(el);
    }
    el.textContent = text;
    el.dataset.kind = kind;
    el.classList.add("show");
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => el.classList.remove("show"), 2600);
  }

  return { api, errorMessage, me, esc, requireUser, logout, toast };
})();
