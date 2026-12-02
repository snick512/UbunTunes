"use strict";

// Minimal DOM transport for async lyric races and button interactions.
const elements = new Map();
class Element {
  constructor() {
    this.hidden = false;
    this.open = false;
    this.value = "";
    this.textContent = "";
    this.listeners = new Map();
    this.attributes = new Map();
    this.children = [];
    this.style = {setProperty() {}};
    this.classList = {toggle() {}};
    this.currentTime = 0;
    this.duration = NaN;
    this.playbackRate = 1;
    this.paused = true;
  }
  addEventListener(name, action) {
    if (!this.listeners.has(name)) this.listeners.set(name, []);
    this.listeners.get(name).push(action);
  }
  emit(name) { for (const action of this.listeners.get(name) || []) action({preventDefault() {}}); }
  setAttribute(name, value) { this.attributes.set(name, value); }
  removeAttribute(name) { this.attributes.delete(name); }
  replaceChildren(...items) { this.children = items; }
  showModal() { this.open = true; }
  close() { this.open = false; this.emit("close"); }
  focus() { document.activeElement = this; }
  pause() { this.paused = true; }
  play() { this.paused = false; return Promise.resolve(); }
  canPlayType(mime) { return mime === "audio/mpeg" ? "probably" : ""; }
  set src(value) { this._src = value; this.error = null; this.ended = false; }
  get src() { return this._src; }
  load() {}
}
const document = {
  baseURI: "http://127.0.0.1:8765/",
  documentElement: new Element(), activeElement: null,
  getElementById(id) {
    if (!elements.has(id)) elements.set(id, new Element());
    return elements.get(id);
  },
  querySelectorAll() { return []; },
};
const storage = new Map();
const localStorage = {getItem: (key) => storage.get(key) ?? null, setItem: (key, value) => storage.set(key, value)};
const setInterval = () => 1;
const timers = new Map();
let timerId = 0;
const setTimeout = (callback) => { timers.set(++timerId, callback); return timerId; };
const clearTimeout = (id) => timers.delete(id);
async function fireTimer(id) { const callback = timers.get(id); timers.delete(id); await callback(); }
const actions = new Map();
let positionState;
const navigator = {mediaSession: {metadata: null, playbackState: "none",
  setActionHandler(name, action) {
    if (name === "seekbackward") throw new Error("Unsupported action fixture");
    actions.set(name, action);
  },
  setPositionState(value) { positionState = value; },
}};
class MediaMetadata { constructor(value) { Object.assign(this, value); } }
const URL = globalThis.URL || class {
  constructor(path, base) { this.href = base.replace(/\/$/, "")+path; }
};
const routes = new Map();
const theme = {bg: "#111418", panel: "#15191e", raised: "#1e242c", ink: "#edf2f5", muted: "#8e9aa8",
  line: "#29323c", accent: "#85edaf", font_size: 10.5, font_family: "", light: false, lyrics_enabled: true};
async function fetch(path) {
  let result = path === "/api/theme" ? theme : {authenticated: false, login_required: true};
  if (routes.has(path)) result = await routes.get(path)();
  return {ok: true, json: async () => result};
}
function assert(condition, message) { if (!condition) throw new Error(message); }

// REMOTE_SOURCE

(async () => {
  await connect();
  authenticated = true;
  const first = {id: 1, title: "First song", artist: "Artist"};
  const second = {id: 2, title: "Second song", artist: "Artist"};
  let finishOld;
  routes.set("/api/lyrics/1", () => new Promise((resolve) => { finishOld = resolve; }));
  routes.set("/api/lyrics/2", () => ({lyrics: "Current <lyrics>\nSecond line"}));
  current = first;
  const old = loadLyrics(first);
  current = second;
  await loadLyrics(second);
  assert(!$("lyrics").hidden, "Available lyrics must enable the popup button");
  finishOld({lyrics: "Wrong song"});
  await old;
  assert($("lyrics-content").textContent === "Current <lyrics>\nSecond line", "Late lyrics must not replace the current song");
  $("lyrics").emit("click");
  assert($("lyrics-dialog").open && $("lyrics").attributes.get("aria-expanded") === "true", "Lyrics button must open its dialog");
  $("lyrics-close").emit("click");
  assert(!$("lyrics-dialog").open && document.activeElement === $("lyrics"), "X must dismiss lyrics and restore keyboard focus");

  $("lyrics").emit("click");
  routes.set("/api/lyrics/2", () => ({lyrics: ""}));
  await loadLyrics(second);
  assert($("lyrics").hidden && !$("lyrics-dialog").open && !$("lyrics-content").textContent,
    "Missing lyrics must hide both the button and empty overlay");

  routes.set("/api/lyrics/2", () => new Promise((resolve) => { finishOld = resolve; }));
  const pending = loadLyrics(second);
  applyTheme({...theme, lyrics_enabled: false});
  finishOld({lyrics: "Late disabled lyrics"});
  await pending;
  assert($("lyrics").hidden && !$("lyrics-content").textContent, "Disabling lyrics must discard an outstanding result");

  lyricsEnabled = true;
  const signingOut = loadLyrics(second);
  lock();
  finishOld({lyrics: "Late private lyrics"});
  await signingOut;
  assert($("lyrics").hidden && !$("lyrics-content").textContent, "Signing out must clear pending lyrics");

  $("shuffle").emit("click");
  assert(shuffle && storage.get("ubuntunes-shuffle") === "true", "Shuffle must toggle and retain the browser preference");
  for (const expected of ["all", "one", "off"]) {
    $("repeat").emit("click");
    assert(repeat === expected && storage.get("ubuntunes-repeat") === expected, "Repeat must cycle Off → All → One → Off");
  }
  authenticated = true;
  current = {id: 9, title: "The Song", artist: "The Band", album: "The Album", has_art: true};
  updateMediaMetadata(current);
  assert(document.title === "The Band - The Song · UbunTunes", "Page fallback title must identify artist and track");
  assert(navigator.mediaSession.metadata.title === "The Song" && navigator.mediaSession.metadata.artist === "The Band",
    "Phone media metadata must keep the actual artist and track title");
  assert(navigator.mediaSession.metadata.album === "The Album" && navigator.mediaSession.metadata.artwork[0].src === "http://127.0.0.1:8765/art/9",
    "Phone controls must receive the current album and absolute artwork URL");
  updateMediaMetadata({...current, artist: "Unknown artist", album_artist: "Album Band", has_art: false});
  assert(navigator.mediaSession.metadata.artist === "Album Band" && navigator.mediaSession.metadata.artwork.length === 0,
    "Missing performer metadata must fall back to the band, and missing art must clear the previous cover");
  audio.duration = 120;
  audio.currentTime = 30;
  audio.paused = false;
  updateMediaState(true);
  assert(navigator.mediaSession.playbackState === "playing" && positionState.position === 30 && positionState.duration === 120,
    "Phone playback state and seek position must follow the audio element");
  actions.get("seekto")({seekTime: 300});
  assert(audio.currentTime === 120, "Phone seeks must clamp to the song duration");
  assert(actions.has("nexttrack") && actions.has("previoustrack") && actions.has("play") && actions.has("pause"),
    "Unsupported media actions must not prevent the remaining phone controls from registering");
  actions.get("pause")();
  updateMediaState(true);
  assert(navigator.mediaSession.playbackState === "paused", "Phone pause state must follow playback");

  transcodeMode = "auto";
  transcodeAvailable = true;
  assert(audioFormat({mime_type: "audio/flac"}) === "mp3", "Unsupported original audio must select compatible MP3");
  assert(audioFormat({mime_type: "audio/mpeg"}) === "original", "Supported original audio should avoid conversion");
  transcodeMode = "mp3";
  assert(audioFormat({mime_type: "audio/mpeg"}) === "mp3", "Compatible mode must select MP3 consistently");
  transcodeMode = "original";
  assert(audioFormat({mime_type: "audio/flac"}) === "original", "Original-only mode must preserve the source choice");
  transcodeMode = "auto";
  mediaAttempt = {id: current.id, format: "original"};
  audio.error = {code: 4};
  await mediaFailure(mediaAttempt);
  assert(mediaAttempt.format === "mp3" && audio.src === "/stream/9?format=mp3", "Decode failure must switch to compatible audio once");
  audio.emit("playing");
  assert($("notice").hidden, "Preparing message must disappear when converted audio plays");

  relayMode = true;
  mediaAttempt = {id: current.id, format: "mp3"};
  routes.set("/api/stream-error/9", () => ({state: "offline", error: "Waiting for desktop"}));
  routes.set("/api/prepare/9", () => ({state: "uploading", error: "Uploading"}));
  await mediaFailure(mediaAttempt);
  assert(relayRetryTimer && timers.size === 1, "An offline desktop must schedule one automatic playback retry");
  await fireTimer(relayRetryTimer);
  assert(relayRetryTimer && timers.size === 1 && $("notice").textContent === "Uploading",
    "Pending uploads must continue polling quietly without starting duplicate timers");
  routes.set("/api/prepare/9", () => ({state: "error", error: "Daily budget reached", retry_after: 3600}));
  await fireTimer(relayRetryTimer);
  assert(relayRetryTimer && timers.size === 1, "A deferred upload must resume checking after its backoff");
  routes.set("/api/prepare/9", () => ({state: "ready", prefer_mp3: true}));
  await fireTimer(relayRetryTimer);
  assert(!relayRetryTimer && audio.src === "/stream/9?format=mp3" && !audio.paused,
    "A completed desktop upload must resume the selected song automatically");
  const savedPlaylists = playlists, savedLoadTracks = loadTracks;
  let refreshes = 0;
  playlists = loadTracks = async () => { refreshes++; };
  applyTheme({...theme, relay: true, catalog_revision: "before"});
  refreshes = 0;
  applyTheme({...theme, relay: true, catalog_revision: "after"});
  assert(refreshes === 2 && mediaAttempt.id === current.id && !audio.paused,
    "A replicated catalog change must refresh browsing automatically without restarting playback");
  playlists = savedPlaylists; loadTracks = savedLoadTracks;
  waitForRelay(mediaAttempt);
  query = {view: "playlist", playlist: 99, search: "Old server"};
  lock();
  assert(!relayRetryTimer && timers.size === 0, "Sign-out or switching APIs must cancel pending playback retries");
  assert(query.view === "library" && !query.playlist && !query.search,
    "A new server must start at Library instead of retaining another server's playlist/search");
  assert(navigator.mediaSession.metadata === null && navigator.mediaSession.playbackState === "none",
    "Signing out must clear private phone metadata and artwork");
  if (typeof print === "function") print("Remote UI checks passed");
  else console.log("Remote UI checks passed");
})().catch((error) => {
  if (typeof imports !== "undefined") {
    printerr(error.stack);
    imports.system.exit(1);
  } else {
    console.error(error);
    process.exitCode = 1;
  }
});
