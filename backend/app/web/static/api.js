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

  return { api, errorMessage, me };
})();
