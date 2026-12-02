"use strict";
let adminBase = "";
let adminKey = "";
const message = (value) => { document.getElementById("admin-message").textContent = value; };
const form = document.getElementById("admin-settings");
document.getElementById("admin-api").value = globalThis.UBUNTUNES_CONFIG?.apiUrl || "";

async function admin(path, data) {
  const response = await fetch(adminBase+path, {cache: "no-store", credentials: "omit",
    headers: {Authorization: "Bearer "+adminKey, "Content-Type": "application/json"},
    ...(data === undefined ? {} : {method: "POST", body: JSON.stringify(data)})});
  const result = await response.json();
  if (!response.ok) throw new Error(result.error || "Relay administration failed.");
  return result;
}

async function refresh() {
  const result = await admin("/admin-api/status");
  for (const [key, value] of Object.entries(result.settings)) {
    const field = form.elements.namedItem(key);
    if (!field) continue;
    if (field.type === "checkbox") field.checked = value;
    else field.value = Array.isArray(value) ? value.join("\n") : value;
  }
  const library = result.library;
  document.getElementById("admin-stats").textContent = `${library.tracks.toLocaleString()} catalog songs · ${library.uploaded.toLocaleString()} uploaded · `+
    `${(library.bytes/1048576).toFixed(1)} MiB media · ${(result.transcoded.bytes/1048576).toFixed(1)} MiB converted · ${library.pending} requests · `+
    `${library.usage?.remote_visits || 0} visits · ${library.usage?.remote_streams || 0} streams`;
  document.getElementById("admin-panel").hidden = false;
}

document.getElementById("admin-connect").addEventListener("submit", async (event) => {
  event.preventDefault();
  try {
    const value = document.getElementById("admin-api").value.trim();
    if (value) {
      const url = new URL(value);
      if (!["https:", "http:"].includes(url.protocol) || url.username || url.password || url.search || url.hash) throw new Error("Use a valid API URL.");
      if (location.protocol === "https:" && url.protocol !== "https:") throw new Error("Use an HTTPS API with this page.");
      adminBase = url.href.replace(/\/+$/, "");
    } else adminBase = "";
    adminKey = document.getElementById("admin-key").value;
    await refresh();
    message("Connected. The admin key stays in this page's memory.");
  } catch (error) { message(error.message); }
});

form.addEventListener("submit", async (event) => {
  event.preventDefault();
  const data = {};
  for (const field of form.elements) {
    if (!field.name) continue;
    data[field.name] = field.type === "number" ? Number(field.value) : field.type === "checkbox" ? field.checked : field.value;
  }
  data.allowed_origins = data.allowed_origins.split(/\r?\n/).map((value) => value.trim()).filter(Boolean);
  try {
    await admin("/admin-api/settings", data);
    form.elements.namedItem("new_password").value = "";
    await refresh();
    message("Relay settings saved.");
  } catch (error) { message(error.message); }
});
document.getElementById("admin-refresh").addEventListener("click", () => refresh().catch((error) => message(error.message)));
for (const [id, route] of [["clear-uploaded", "clear-uploaded"], ["clear-converted", "clear-transcoded"]]) {
  document.getElementById(id).addEventListener("click", async () => {
    try { await admin("/admin-api/"+route, {}); await refresh(); message("Idle copies cleared; active transfers finish normally."); }
    catch (error) { message(error.message); }
  });
}
