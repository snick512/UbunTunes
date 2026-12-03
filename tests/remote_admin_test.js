"use strict";
const elements = new Map();
class Element {
  constructor(name = "", type = "") { this.name = name; this.type = type; this.value = ""; this.checked = false; this.listeners = new Map(); }
  addEventListener(name, action) { this.listeners.set(name, action); }
  async emit(name) { return this.listeners.get(name)({preventDefault() {}}); }
}
const document = {getElementById(id) { if (!elements.has(id)) elements.set(id, new Element()); return elements.get(id); }};
const fields = [["storage_gb", "number"], ["storage_policy", "select-one"], ["disk_reserve_mb", "number"],
  ["allowed_origins", "textarea"], ["login_required", "checkbox"], ["new_password", "password"]].map(([name, type]) => new Element(name, type));
fields.namedItem = (name) => fields.find((field) => field.name === name);
document.getElementById("admin-settings").elements = fields;
document.getElementById("admin-key").value = "owner-key-fixture";
const location = {protocol: "https:"};
let settings = {storage_mb: 10240, storage_policy: "cycle", disk_reserve_mb: 256, allowed_origins: [], login_required: true};
let saved;
async function fetch(path, options) {
  if (options.headers.Authorization !== "Bearer owner-key-fixture") throw new Error("Missing admin authentication");
  if (path === "/admin-api/settings") { saved = JSON.parse(options.body); settings = {...settings, ...saved}; }
  return {ok: true, async json() { return {settings, library: {tracks: 20, uploaded: 5, bytes: 1000000,
    limit_bytes: settings.storage_mb*1048576, free_bytes: 12345678900, evicted_tracks: 8, pending: 1,
    usage: {remote_visits: 3, remote_streams: 2}}, transcoded: {bytes: 0}}; }};
}
function assert(condition, message) { if (!condition) throw new Error(message); }
// ADMIN_SOURCE
(async () => {
  await document.getElementById("admin-connect").emit("submit");
  assert(fields.namedItem("storage_gb").value === 10.73741824, "Existing MiB limits must display as GB");
  assert(document.getElementById("admin-stats").textContent.includes("8 songs removed"), "Show rolling storage usage");
  fields.namedItem("storage_gb").value = "5";
  fields.namedItem("disk_reserve_mb").value = "128";
  await document.getElementById("admin-settings").emit("submit");
  assert(saved.storage_mb === 4768 && saved.storage_mb*1048576 <= 5e9, "A 5 GB cap must round down safely");
  assert(!("storage_gb" in saved) && saved.disk_reserve_mb === 128 && saved.storage_policy === "cycle", "Save server storage controls");
  const first = saved.storage_mb;
  await document.getElementById("admin-settings").emit("submit");
  assert(saved.storage_mb === first, "Saving an unchanged limit must preserve it");
  if (typeof print === "function") print("Remote administration checks passed");
  else console.log("Remote administration checks passed");
})().catch((error) => {
  if (typeof imports !== "undefined") { printerr(error.stack); imports.system.exit(1); }
  else { console.error(error); process.exitCode = 1; }
});
