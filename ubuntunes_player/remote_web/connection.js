"use strict";

globalThis.UbunTunesConnection = class {
  constructor() {
    this.base = "";
    this.token = "";
    this.media = "";
    this.epoch = 0;
    let preferred = globalThis.UBUNTUNES_CONFIG?.apiUrl || "";
    try { preferred = localStorage.getItem("ubuntunes-api-url") ?? preferred; } catch (_) { /* Optional storage. */ }
    try { preferred = new URL(document.baseURI).searchParams?.get("api") || preferred; } catch (_) { /* No query override. */ }
    try { this.change(preferred, false); } catch (error) { this.error = error.message; }
  }

  change(value, remember = true) {
    value = value.trim();
    if (value) {
      const url = new URL(value);
      if (!["http:", "https:"].includes(url.protocol) || url.username || url.password || url.search || url.hash) {
        throw new Error("Use an HTTP(S) API URL without credentials, query strings or fragments.");
      }
      if (new URL(document.baseURI).protocol === "https:" && url.protocol !== "https:") {
        throw new Error("An HTTPS web player needs an HTTPS API URL.");
      }
      value = url.href.replace(/\/+$/, "");
    }
    this.base = value;
    this.error = "";
    this.epoch++;
    this.token = this.media = "";
    try {
      if (remember) localStorage.setItem("ubuntunes-api-url", value);
      const saved = JSON.parse(sessionStorage.getItem(this.storageKey()) || "null");
      if (saved) { this.token = saved.token || ""; this.media = saved.media || ""; }
    } catch (_) { /* Sign in again if session storage is unavailable. */ }
  }

  storageKey() { return "ubuntunes-session:"+(this.base || new URL(document.baseURI).origin); }
  url(path) { return this.base+path; }
  crossOrigin() { return !!this.base && new URL(this.base).origin !== new URL(document.baseURI).origin; }
  headers() { return this.token ? {Authorization: "Bearer "+this.token} : {}; }
  resource(path) {
    const url = this.url(path);
    return this.media ? url+(url.includes("?") ? "&" : "?")+"media="+encodeURIComponent(this.media) : url;
  }

  signedIn(result) {
    this.token = result.token || this.token;
    this.media = result.media_token || this.media;
    try { sessionStorage.setItem(this.storageKey(), JSON.stringify({token: this.token, media: this.media})); } catch (_) { /* Memory-only session. */ }
  }

  clear() {
    this.token = this.media = "";
    try { sessionStorage.removeItem(this.storageKey()); } catch (_) { /* Optional storage. */ }
  }
};
