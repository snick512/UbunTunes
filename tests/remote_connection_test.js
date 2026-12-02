"use strict";
// GJS has no browser URL object; use its standard URI parser for the fixture.
if (!globalThis.URL) {
  const GLib = imports.gi.GLib;
  globalThis.URL = class {
    constructor(value, base) {
      const flags = GLib.UriFlags.NONE;
      const uri = base ? GLib.Uri.parse_relative(GLib.Uri.parse(base, flags), value, flags) : GLib.Uri.parse(value, flags);
      this.protocol = uri.get_scheme()+":";
      const user = (uri.get_userinfo() || "").split(":");
      this.username = user[0]; this.password = user[1] || "";
      const port = uri.get_port();
      const authority = (uri.get_host() || "").toLowerCase()+((port > 0 && !((this.protocol === "https:" && port === 443) ||
        (this.protocol === "http:" && port === 80))) ? ":"+port : "");
      this.origin = this.protocol+"//"+authority;
      this.search = uri.get_query() ? "?"+uri.get_query() : "";
      this.hash = uri.get_fragment() ? "#"+uri.get_fragment() : "";
      this.href = this.origin+(uri.get_path() || "/")+this.search+this.hash;
      this.searchParams = {get: (name) => {
        for (const part of (uri.get_query() || "").split("&")) {
          const [key, value] = part.split("=");
          if (decodeURIComponent(key) === name) return decodeURIComponent(value || "");
        }
        return null;
      }};
    }
  };
}
const document = {baseURI: "https://player.example.test/music/index.html"};
const preferences = new Map();
const sessions = new Map();
const localStorage = {getItem: (key) => preferences.get(key) ?? null, setItem: (key, value) => preferences.set(key, value)};
const sessionStorage = {getItem: (key) => sessions.get(key) ?? null, setItem: (key, value) => sessions.set(key, value), removeItem: (key) => sessions.delete(key)};
globalThis.UBUNTUNES_CONFIG = {apiUrl: "https://api.example.test/library/"};
function assert(value, message) { if (!value) throw new Error(message); }

// CONNECTION_SOURCE

const first = new globalThis.UbunTunesConnection();
assert(first.base === "https://api.example.test/library", "Static hosting must support an API base path");
assert(first.url("/api/tracks") === "https://api.example.test/library/api/tracks", "API reads must target the chosen server");
assert(first.crossOrigin() && !first.headers().Authorization, "A new origin must not receive another origin's credentials");
first.signedIn({token: "listener-session", media_token: "media-only-grant"});
assert(first.headers().Authorization === "Bearer listener-session", "API requests must use the listener bearer session");
assert(first.resource("/stream/4?format=mp3") === "https://api.example.test/library/stream/4?format=mp3&media=media-only-grant",
  "Media elements need their scoped grant on the selected API's URL");
assert(!first.resource("/art/4").includes("listener-session"), "The full listener session must never appear in a media URL");
assert(![...preferences.values()].join().includes("listener-session"), "Listener secrets must not persist in localStorage");
first.change("https://other.example.test");
assert(!first.headers().Authorization && !first.media, "Switching APIs must clear the previous origin's credentials");
first.change("https://api.example.test/library");
assert(first.token === "listener-session", "Returning to the same API can restore that tab's scoped session");
first.clear();
assert(!first.headers().Authorization && !first.media, "Sign out must clear both API and media access");
for (const url of ["ftp://api.example.test", "https://owner:password@api.example.test", "https://api.example.test/#secret",
                   "https://api.example.test/?secret=1", "http://api.example.test"]) {
  let rejected = false;
  try { first.change(url); } catch (_) { rejected = true; }
  assert(rejected, "Unsafe or mixed-content API URLs must be rejected");
}
first.change("");
assert(first.url("/api/tracks") === "/api/tracks" && !first.crossOrigin(), "An empty API setting must retain same-server operation");
if (typeof print === "function") print("Independent connection checks passed");
else console.log("Independent connection checks passed");
