"use strict";

const $ = (id) => document.getElementById(id);
const audio = $("audio");
const connection = globalThis.UbunTunesConnection ? new globalThis.UbunTunesConnection() : null;
const resource = (path) => connection ? connection.resource(path) : path;
let authenticated = false;
let query = {view: "library"};
let tracks = [];
let total = 0;
let generation = 0;
let searchTimer;
let current = null;
let queue = null;
let playSerial = 0;
let shuffle = false;
let repeat = "off";
let lyricsEnabled = true;
let lyricsText = "";
let lyricsGeneration = 0;
let transcodeMode = "auto";
let transcodeAvailable = false;
let mediaAttempt = null;
let lastPositionUpdate = 0;
let relayMode = false;
let catalogRevision = null;
let relayRetryTimer = 0;
let lyricsPending = false;
let lyricsLoading = false;

try {
  shuffle = localStorage.getItem("ubuntunes-shuffle") === "true";
  const savedRepeat = localStorage.getItem("ubuntunes-repeat");
  if (["off", "all", "one"].includes(savedRepeat)) repeat = savedRepeat;
} catch (_) { /* Playback controls work when browser storage is disabled. */ }

function notice(message = "") {
  $("notice").textContent = message;
  $("notice").hidden = !message;
}

async function api(path, data) {
  const epoch = connection?.epoch;
  const response = await fetch(connection ? connection.url(path) : path, {
    cache: "no-store", credentials: connection?.crossOrigin() ? "omit" : "same-origin",
    headers: {...(connection?.headers() || {}), ...(data === undefined ? {} : {"Content-Type": "application/json"})},
    ...(data === undefined ? {} : {method: "POST", body: JSON.stringify(data)}),
  });
  const result = await response.json();
  if (connection && epoch !== connection.epoch) {
    const error = new Error("Connection changed"); error.name = "AbortError"; throw error;
  }
  if (!response.ok) {
    const error = new Error(result.error || "Unable to load your library.");
    error.status = response.status;
    throw error;
  }
  return result;
}

function lock(clearConnection = true) {
  if (clearConnection) connection?.clear();
  authenticated = false;
  catalogRevision = null;
  clearTimeout(searchTimer);
  query = {view: "library"};
  $("search").value = "";
  $("collection-title").textContent = "Library";
  $("playlists").value = "";
  generation++;
  playSerial++;
  mediaAttempt = null;
  if (relayRetryTimer) { clearTimeout(relayRetryTimer); relayRetryTimer = 0; }
  updateMediaMetadata(null);
  clearLyrics();
  audio.pause();
  audio.removeAttribute("src");
  audio.load();
  queue = current = null;
  tracks = [];
  $("tracks").replaceChildren();
  $("player").hidden = $("library").hidden = $("logout").hidden = true;
  $("login").hidden = false;
  $("connecting").hidden = true;
  $("password").value = "";
}

function failure(error) {
  if (error.name === "AbortError") return;
  if (error.status === 401) lock();
  notice(error.status ? error.message : "Cannot reach UbunTunes. Keep the desktop app open and check your connection, then refresh.");
}

function applyTheme(theme) {
  const style = document.documentElement.style;
  for (const key of ["bg", "panel", "raised", "ink", "muted", "line", "accent"]) {
    style.setProperty("--" + key, theme[key]);
  }
  style.setProperty("--size", theme.font_size + "pt");
  style.setProperty("--font", theme.font_family ? JSON.stringify(theme.font_family) + ", system-ui, sans-serif" : "system-ui, sans-serif");
  style.colorScheme = theme.light ? "light" : "dark";
  transcodeMode = theme.transcode_mode || "auto";
  transcodeAvailable = theme.transcode_available === true;
  relayMode = theme.relay === true;
  if (relayMode && catalogRevision !== null && catalogRevision !== theme.catalog_revision && authenticated) {
    Promise.all([playlists(), loadTracks()]).catch(failure);
  }
  catalogRevision = relayMode ? theme.catalog_revision : null;
  const enabled = theme.lyrics_enabled !== false;
  if (enabled !== lyricsEnabled) {
    lyricsEnabled = enabled;
    if (!enabled) clearLyrics();
    else if (current) loadLyrics(current);
  }
  if (relayMode && current && lyricsPending && !lyricsLoading && lyricsEnabled) loadLyrics(current);
}

function clearLyrics() {
  lyricsGeneration++;
  lyricsText = "";
  lyricsPending = lyricsLoading = false;
  $("lyrics").hidden = true;
  $("lyrics-content").textContent = "";
  $("lyrics-song").textContent = "";
  if ($("lyrics-dialog").open) $("lyrics-dialog").close();
}

async function loadLyrics(song) {
  const version = ++lyricsGeneration;
  lyricsText = "";
  lyricsLoading = true;
  $("lyrics").hidden = true;
  $("lyrics-content").textContent = "";
  $("lyrics-song").textContent = song.title + " · " + song.artist;
  if (!lyricsEnabled) {
    clearLyrics();
    return;
  }
  try {
    const result = await api("/api/lyrics/" + song.id);
    if (version !== lyricsGeneration || !authenticated || current?.id !== song.id) return;
    lyricsText = typeof result.lyrics === "string" ? result.lyrics : "";
    lyricsPending = result.pending === true;
    $("lyrics-content").textContent = lyricsText;
    $("lyrics-content").scrollTop = 0;
    $("lyrics").hidden = !lyricsText;
    if (!lyricsText && $("lyrics-dialog").open) $("lyrics-dialog").close();
  } catch (error) {
    if (version !== lyricsGeneration || current?.id !== song.id) return;
    clearLyrics();
    if (error.status === 401) failure(error);
  } finally {
    if (version === lyricsGeneration) lyricsLoading = false;
  }
}

async function playlists() {
  const result = await api("/api/playlists");
  if (!authenticated) return;
  const selected = $("playlists").value;
  $("playlists").replaceChildren(new Option("Playlists", ""));
  for (const item of result.playlists) $("playlists").add(new Option(item.name, String(item.id)));
  $("playlists").value = selected;
}

async function enter(session) {
  authenticated = true;
  $("connecting").hidden = $("login").hidden = true;
  $("library").hidden = false;
  $("logout").hidden = !session.login_required;
  await Promise.all([playlists(), loadTracks()]);
}

async function connect() {
  try {
    if (connection?.error) throw new Error(connection.error);
    const [theme, session] = await Promise.all([api("/api/theme"), api("/api/session")]);
    applyTheme(theme);
    if (session.authenticated) {
      connection?.signedIn(session);
      $("logout").hidden = !session.login_required;
      if (!authenticated) await enter(session);
    } else if (authenticated || $("login").hidden) {
      lock();
    }
  } catch (error) {
    if (error.name === "AbortError") return;
    $("connecting").textContent = "Waiting for UbunTunes…";
    failure(error);
  }
}

function time(seconds) {
  seconds = Number.isFinite(seconds) ? Math.max(0, Math.floor(seconds)) : 0;
  return seconds >= 3600
    ? `${Math.floor(seconds / 3600)}:${String(Math.floor(seconds / 60) % 60).padStart(2, "0")}:${String(seconds % 60).padStart(2, "0")}`
    : `${Math.floor(seconds / 60)}:${String(seconds % 60).padStart(2, "0")}`;
}

function collection(nextQuery, title) {
  clearTimeout(searchTimer);
  query = nextQuery;
  $("search").value = "";
  $("collection-title").textContent = title;
  $("playlists").value = query.view === "playlist" ? String(query.playlist) : "";
  document.querySelectorAll("[data-view]").forEach((button) => {
    button.setAttribute("aria-pressed", String(button.dataset.view === query.view));
  });
  loadTracks().catch(failure);
}

function artist(song) {
  collection({view: "artist", artist: song.artist}, song.artist);
}

function album(song) {
  collection({view: "album", album_key: song.album_key}, song.album);
}

function link(text, action, className = "") {
  const button = document.createElement("button");
  button.className = "text-link " + className;
  button.textContent = text;
  button.addEventListener("click", action);
  return button;
}

function renderRows(items) {
  const fragment = document.createDocumentFragment();
  for (const song of items) {
    const row = document.createElement("tr");
    row.dataset.id = String(song.id);
    const title = link(song.title, () => playFrom(song.id), "song");
    title.setAttribute("aria-label", "Play " + song.title + " by " + song.artist);
    for (const content of [title, link(song.artist, () => artist(song), "muted"), link(song.album, () => album(song), "muted")]) {
      const cell = document.createElement("td");
      cell.append(content);
      row.append(cell);
    }
    const duration = document.createElement("td");
    duration.className = "duration";
    duration.textContent = song.duration_ms ? time(song.duration_ms / 1000) : "—";
    row.append(duration);
    fragment.append(row);
  }
  $("tracks").append(fragment);
  highlight();
}

async function fetchTracks(params, offset = 0) {
  return api("/api/tracks?" + new URLSearchParams({...params, offset, limit: 100}));
}

async function loadTracks(append = false) {
  if (!authenticated) return;
  const version = append ? generation : ++generation;
  $("more").disabled = true;
  if (!append) {
    tracks = [];
    total = 0;
    $("tracks").replaceChildren();
    $("count").textContent = "Loading music…";
    $("empty").hidden = $("more").hidden = true;
  }
  try {
    const result = await fetchTracks(query, tracks.length);
    if (version !== generation || !authenticated) return;
    tracks.push(...result.tracks);
    total = result.total;
    renderRows(result.tracks);
    $("count").textContent = total.toLocaleString() + (total === 1 ? " song" : " songs");
    $("empty").hidden = total !== 0;
    $("more").hidden = tracks.length >= total || result.tracks.length === 0;
  } finally {
    if (version === generation) $("more").disabled = false;
  }
}

function highlight() {
  for (const row of $("tracks").children) {
    const active = current !== null && row.dataset.id === String(current.id);
    row.classList.toggle("current", active);
    if (active) row.setAttribute("aria-current", "true");
    else row.removeAttribute("aria-current");
  }
}

function controls() {
  $("toggle").textContent = audio.paused ? "Play" : "Pause";
  $("previous").disabled = !queue || queue.loading;
  $("next").disabled = !queue || queue.loading || (queue.ready && !queue.model.canNext());
  $("shuffle").setAttribute("aria-pressed", String(shuffle));
  $("shuffle").setAttribute("aria-label", shuffle ? "Shuffle: On" : "Shuffle: Off");
  const label = {off: "Off", all: "All", one: "One"}[repeat];
  const next = {off: "all songs", all: "one song", one: "turn repeat off"}[repeat];
  $("repeat").textContent = "Repeat: " + label;
  $("repeat").setAttribute("aria-label", "Repeat: " + label + ". Click to " + (repeat === "one" ? next : "repeat " + next) + ".");
  $("repeat").classList.toggle("active", repeat !== "off");
  updateMediaState();
}

function mediaSession() {
  return typeof navigator !== "undefined" && "mediaSession" in navigator ? navigator.mediaSession : null;
}

function updateMediaMetadata(song) {
  const known = (value) => typeof value === "string" && value.trim() && value.trim().toLowerCase() !== "unknown artist";
  const artist = song ? (known(song.artist) ? song.artist : (known(song.album_artist) ? song.album_artist : "Unknown artist")) : "";
  document.title = song ? `${artist} - ${song.title} · UbunTunes` : "UbunTunes · Remote";
  const session = mediaSession();
  if (!session) return;
  try {
    session.metadata = song && typeof MediaMetadata !== "undefined" ? new MediaMetadata({
      title: song.title, artist, album: song.album || "",
      artwork: song.has_art ? [{src: new URL(resource("/art/" + song.id), document.baseURI).href, sizes: "any"}] : [],
    }) : null;
    if (!song) session.playbackState = "none";
    if (typeof session.setPositionState === "function") session.setPositionState();
  } catch (_) { /* Optional platform integration must not interrupt playback. */ }
}

function updateMediaState(force = false) {
  const session = mediaSession();
  if (!session) return;
  try {
    session.playbackState = current && authenticated ? (audio.paused ? "paused" : "playing") : "none";
    if (!current || !authenticated) {
      if (typeof session.setPositionState === "function") session.setPositionState();
      return;
    }
    const now = Date.now();
    if (typeof session.setPositionState === "function" && (force || now-lastPositionUpdate > 1000)) {
      lastPositionUpdate = now;
      if (Number.isFinite(audio.duration) && audio.duration > 0) {
        session.setPositionState({duration: audio.duration, playbackRate: audio.playbackRate || 1,
          position: Math.max(0, Math.min(audio.currentTime || 0, audio.duration))});
      } else session.setPositionState();
    }
  } catch (_) { /* Browsers support different subsets of media actions. */ }
}

function bindMediaActions() {
  const session = mediaSession();
  if (!session || typeof session.setActionHandler !== "function") return;
  const seek = (position) => {
    if (!current || !Number.isFinite(audio.duration) || !Number.isFinite(position)) return;
    audio.currentTime = Math.max(0, Math.min(position, audio.duration));
    updateMediaState(true);
  };
  for (const [action, handler] of Object.entries({
    play: () => { if (current && authenticated) resumeAudio(); },
    pause: () => audio.pause(),
    previoustrack: () => advance(-1), nexttrack: () => advance(1),
    seekto: (details) => seek(details.seekTime),
    seekbackward: (details) => seek(audio.currentTime-(details.seekOffset || 10)),
    seekforward: (details) => seek(audio.currentTime+(details.seekOffset || 10)),
  })) {
    try { session.setActionHandler(action, handler); } catch (_) { /* Unsupported action. */ }
  }
}

function audioFormat(song) {
  if (transcodeMode === "original" || !transcodeAvailable) return "original";
  if (transcodeMode === "mp3") return "mp3";
  return song.mime_type && typeof audio.canPlayType === "function" && audio.canPlayType(song.mime_type) ? "original" : "mp3";
}

async function startAudio(attempt, format) {
  if (relayRetryTimer) { clearTimeout(relayRetryTimer); relayRetryTimer = 0; }
  attempt.format = format;
  attempt.reportingError = false;
  audio.crossOrigin = connection?.crossOrigin() ? "anonymous" : null;
  audio.src = resource("/stream/" + attempt.id + (format === "mp3" ? "?format=mp3" : ""));
  if (format === "mp3") notice("Preparing compatible audio…");
  else if (relayMode) notice("Preparing this song from your desktop…");
  try {
    await audio.play();
  } catch (error) {
    if (mediaAttempt !== attempt || attempt.format !== format || error.name === "AbortError") return;
    if (error.name === "NotAllowedError") notice("Tap Play to start audio on this device.");
    else mediaFailure(attempt, error.name === "NotSupportedError");
  }
}

async function mediaFailure(attempt, unsupported = false) {
  if (!attempt || mediaAttempt !== attempt) return;
  const code = audio.error?.code;
  if (attempt.format === "original" && transcodeAvailable && transcodeMode !== "original" && (unsupported || code === 3 || code === 4)) {
    startAudio(attempt, "mp3");
    return;
  }
  if (attempt.reportingError) return;
  attempt.reportingError = true;
  try {
    const result = await api("/api/stream-error/" + attempt.id);
    if (mediaAttempt === attempt) {
      notice(result.error);
      if (relayMode && (["offline", "queued", "uploading", "waiting"].includes(result.state) || result.retry_after > 0)) {
        waitForRelay(attempt, result.retry_after*1000);
      }
      else if (result.prefer_mp3 && attempt.format !== "mp3") startAudio(attempt, "mp3");
    }
  } catch (error) {
    if (mediaAttempt === attempt) failure(error);
  }
}

function waitForRelay(attempt, delay = 4000) {
  if (relayRetryTimer) return;
  relayRetryTimer = setTimeout(async () => {
    relayRetryTimer = 0;
    if (mediaAttempt !== attempt || !authenticated) return;
    try {
      const result = await api("/api/prepare/" + attempt.id);
      if (mediaAttempt !== attempt) return;
      if (result.state === "ready") startAudio(attempt, result.prefer_mp3 ? "mp3" : attempt.format);
      else {
        notice(result.error);
        if (result.state !== "error" || result.retry_after > 0) waitForRelay(attempt, result.retry_after*1000);
      }
    } catch (error) {
      if (mediaAttempt === attempt) {
        if (error.status === 401) failure(error);
        else waitForRelay(attempt);
      }
    }
  }, Math.max(4000, Math.min(delay || 4000, 60000)));
}

async function resumeAudio() {
  if (audio.error && mediaAttempt) {
    await startAudio(mediaAttempt, mediaAttempt.format);
    return;
  }
  try { await audio.play(); } catch (error) {
    if (error.name === "NotAllowedError") notice("Tap Play to start audio on this device.");
    else if (error.name !== "AbortError") mediaFailure(mediaAttempt, error.name === "NotSupportedError");
  }
}

function savePlaybackOptions() {
  if (queue) {
    queue.model.shuffle = shuffle;
    queue.model.repeat = repeat;
  }
  try {
    localStorage.setItem("ubuntunes-shuffle", String(shuffle));
    localStorage.setItem("ubuntunes-repeat", repeat);
  } catch (_) { /* Keep the session choices when storage is disabled. */ }
  controls();
}

async function loadQueueIds(playingQueue) {
  playingQueue.loading = true;
  controls();
  try {
    const result = await api("/api/queue?" + new URLSearchParams(playingQueue.query));
    if (queue !== playingQueue || !authenticated) return false;
    playingQueue.model.setIds(result.ids);
    playingQueue.ready = true;
    return true;
  } catch (error) {
    if (queue === playingQueue) failure(error);
    return false;
  } finally {
    playingQueue.loading = false;
    controls();
  }
}

function playFrom(id) {
  const position = tracks.findIndex((song) => song.id === id);
  if (position < 0) return;
  queue = {model: new globalThis.UbunTunesQueue(tracks.map((song) => song.id), id, {shuffle, repeat}),
    songs: new Map(tracks.map((song) => [song.id, song])), query: {...query}, loading: false, ready: false};
  playTrack(tracks[position]);
  const playingQueue = queue;
  loadQueueIds(playingQueue).then((ready) => {
    if (ready && queue === playingQueue && audio.ended) advance(1, true);
  });
}

async function playTrack(song) {
  const serial = ++playSerial;
  const changed = current?.id !== song.id;
  current = song;
  updateMediaMetadata(song);
  notice();
  $("player").hidden = false;
  $("playing-title").textContent = song.title;
  $("playing-artist").textContent = song.artist;
  $("cover").hidden = !song.has_art;
  if (song.has_art) $("cover").src = resource("/art/" + song.id);
  else $("cover").removeAttribute("src");
  $("elapsed").textContent = "0:00";
  $("length").textContent = time(song.duration_ms / 1000);
  $("seek").value = "0";
  $("seek").disabled = true;
  highlight();
  if (changed) loadLyrics(song);
  mediaAttempt = {serial, id: song.id, format: "original", reportingError: false};
  // Call play immediately from the user's click, including while FFmpeg prepares.
  const playing = startAudio(mediaAttempt, audioFormat(song));
  controls();
  await playing;
}

async function advance(direction, automatic = false) {
  if (!queue || queue.loading) return;
  if (direction < 0 && !shuffle && audio.currentTime > 3) {
    audio.currentTime = 0;
    return;
  }
  const playingQueue = queue;
  if (!queue.ready && !await loadQueueIds(playingQueue)) return;
  if (queue !== playingQueue) return;
  const target = queue.model.target(direction, automatic);
  if (!target) return;
  queue.loading = true;
  controls();
  try {
    const song = queue.songs.get(target.id) || await api("/api/track/" + target.id);
    if (queue !== playingQueue || !authenticated) return;
    queue.songs.set(song.id, song);
    queue.model.commit(target);
    playTrack(song);
  } catch (error) {
    if (queue === playingQueue) failure(error);
  } finally {
    playingQueue.loading = false;
    controls();
  }
}

$("login-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  $("sign-in").disabled = true;
  notice();
  try {
    const result = await api("/api/login", {username: $("username").value.trim(), password: $("password").value});
    connection?.signedIn(result);
    $("password").value = "";
    await connect();
  } catch (error) {
    failure(error);
  } finally {
    $("sign-in").disabled = false;
  }
});

$("logout").addEventListener("click", async () => {
  try {
    await api("/api/logout", {});
    lock();
    notice();
  } catch (error) { failure(error); }
});

$("connection-open").addEventListener("click", () => {
  $("api-url").value = connection?.base || "";
  $("connection-error").textContent = connection?.error || "";
  $("connection-dialog").showModal();
});
$("connection-close").addEventListener("click", () => $("connection-dialog").close());
$("connection-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  try {
    if (!connection) throw new Error("Reload the web player to load its connection module.");
    connection.change($("api-url").value);
    lock(false);
    notice();
    $("connection-dialog").close();
    await connect();
  } catch (error) { $("connection-error").textContent = error.message; }
});

document.querySelectorAll("[data-view]").forEach((button) => {
  button.addEventListener("click", () => collection({view: button.dataset.view}, button.textContent));
});
$("playlists").addEventListener("change", () => {
  if ($("playlists").value) {
    collection({view: "playlist", playlist: $("playlists").value}, $("playlists").selectedOptions[0].text);
  }
});
$("search").addEventListener("input", () => {
  clearTimeout(searchTimer);
  searchTimer = setTimeout(() => {
    query = {...query, search: $("search").value};
    loadTracks().catch(failure);
  }, 200);
});
$("refresh").addEventListener("click", async () => {
  notice();
  try { await Promise.all([playlists(), loadTracks()]); } catch (error) { failure(error); }
  if (current) loadLyrics(current);
});
$("more").addEventListener("click", () => loadTracks(true).catch(failure));
$("toggle").addEventListener("click", () => {
  if (audio.paused) resumeAudio();
  else audio.pause();
});
$("previous").addEventListener("click", () => advance(-1));
$("next").addEventListener("click", () => advance(1));
$("shuffle").addEventListener("click", () => {
  shuffle = !shuffle;
  savePlaybackOptions();
});
$("repeat").addEventListener("click", () => {
  repeat = {off: "all", all: "one", one: "off"}[repeat];
  savePlaybackOptions();
});
$("lyrics").addEventListener("click", () => {
  if (lyricsText && !$("lyrics-dialog").open) {
    $("lyrics-dialog").showModal();
    $("lyrics").setAttribute("aria-expanded", "true");
  }
});
$("lyrics-close").addEventListener("click", () => $("lyrics-dialog").close());
$("lyrics-dialog").addEventListener("close", () => {
  $("lyrics").setAttribute("aria-expanded", "false");
  if (!$("lyrics").hidden) $("lyrics").focus();
});
$("playing-title").addEventListener("click", () => { if (current) album(current); });
$("playing-artist").addEventListener("click", () => { if (current) artist(current); });
$("cover").addEventListener("error", () => {
  $("cover").hidden = true;
  if (current) {
    updateMediaMetadata({...current, has_art: false});
    updateMediaState(true);
  }
});
$("volume").addEventListener("input", () => {
  audio.volume = Number($("volume").value);
  try { localStorage.setItem("ubuntunes-volume", String(audio.volume)); } catch (_) { /* Storage may be disabled. */ }
});
try {
  const saved = localStorage.getItem("ubuntunes-volume");
  if (saved !== null && Number.isFinite(Number(saved)) && Number(saved) >= 0 && Number(saved) <= 1) $("volume").value = saved;
} catch (_) { /* Use the default volume. */ }
audio.volume = Number($("volume").value);
$("seek").addEventListener("input", () => {
  if (Number.isFinite(audio.duration)) audio.currentTime = Number($("seek").value);
});
audio.addEventListener("loadedmetadata", () => {
  const seekable = Number.isFinite(audio.duration) && audio.duration > 0;
  $("seek").disabled = !seekable;
  $("seek").max = seekable ? String(audio.duration) : "1";
  $("length").textContent = time(audio.duration);
  if (current) updateMediaMetadata(current);
  updateMediaState(true);
});
audio.addEventListener("timeupdate", () => {
  $("elapsed").textContent = time(audio.currentTime);
  $("seek").value = String(audio.currentTime);
  updateMediaState();
});
audio.addEventListener("play", controls);
audio.addEventListener("pause", controls);
audio.addEventListener("playing", () => {
  if (["Preparing compatible audio…", "Preparing this song from your desktop…"].includes($("notice").textContent)) notice();
  if (current) updateMediaMetadata(current);
  updateMediaState(true);
});
audio.addEventListener("seeked", () => updateMediaState(true));
audio.addEventListener("ratechange", () => updateMediaState(true));
audio.addEventListener("ended", () => advance(1, true));
audio.addEventListener("error", () => {
  if (current) mediaFailure(mediaAttempt);
});
bindMediaActions();
controls();
connect();
setInterval(connect, 15000);
