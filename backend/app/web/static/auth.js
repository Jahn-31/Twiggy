// Login and signup forms. Both post JSON and, on success, the server sets the session cookie.
"use strict";

(() => {
  const { api, errorMessage, me } = window.twiggy;
  const form = document.querySelector("form[data-auth]");
  const errorBox = form.querySelector(".error");
  const submit = form.querySelector(".submit");

  // Only same-site paths, so a crafted ?next= link can't send people to another site.
  function nextPath() {
    const next = new URLSearchParams(location.search).get("next") || "/app";
    return next.startsWith("/") && !next.startsWith("//") ? next : "/app";
  }

  function showError(text) {
    errorBox.textContent = text;
    errorBox.classList.remove("show");
    void errorBox.offsetWidth; // restart the animation on repeated errors
    errorBox.classList.add("show");
    errorBox.focus();
  }

  me().then((user) => { if (user) location.replace(nextPath()); });

  // Signup: fill the area list for the chosen city.
  const city = form.querySelector("[name=city]");
  const area = form.querySelector("[name=area]");
  if (city && area) {
    let cities = [];
    api("/api/locations").then(({ ok, data }) => {
      if (!ok) return;
      cities = data;
      city.innerHTML = '<option value="" disabled selected>Choose a city</option>' +
        cities.map((c) => `<option>${c.city}</option>`).join("");
    });
    city.addEventListener("change", () => {
      const found = cities.find((c) => c.city === city.value);
      area.innerHTML = found ? found.areas.map((a) => `<option>${a.name}</option>`).join("") : "";
      area.disabled = !found;
    });
  }

  function body() {
    const data = new FormData(form);
    if (form.dataset.auth === "login") {
      return { email: data.get("email"), password: data.get("password") };
    }
    const budget = String(data.get("default_budget") || "").trim();
    return {
      name: data.get("name"),
      email: data.get("email"),
      password: data.get("password"),
      city: data.get("city") || "",
      area: data.get("area") || "",
      address_text: data.get("address_text") || "",
      diet: data.get("diet"),
      allergens: data.getAll("allergens"),
      default_budget: budget ? Number(budget) : null,
    };
  }

  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    if (!form.reportValidity()) return;
    const label = submit.firstChild.textContent;
    submit.disabled = true;
    submit.firstChild.textContent = form.dataset.auth === "login" ? "Logging in… " : "Setting up… ";
    try {
      const { ok, data } = await api(`/api/auth/${form.dataset.auth}`, { method: "POST", body: body() });
      if (ok) { location.assign(nextPath()); return; }
      showError(errorMessage(data));
    } catch {
      showError("Can't reach Twiggy right now. Check your connection and try again.");
    }
    submit.disabled = false;
    submit.firstChild.textContent = label;
  });
})();
