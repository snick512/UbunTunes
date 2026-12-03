# Testing UbunTunes

Run the dependency check and automated suite:

```sh
make check
```

Tests use temporary paths, SQLite databases, generated audio, and a silent
GStreamer sink. They do not read or modify your personal library or contact live
artwork/lyrics providers. The tagged FLAC test uses FFmpeg when available and is
skipped otherwise. SQLite backups and SQL exports are tested locally; a running
MySQL/MariaDB server is not part of the suite.

Coverage includes:

- Desktop reconnects and lost poll responses release abandoned upload claims
  immediately, including over real loopback HTTP. Long desktop conversions renew
  their leases without duplicate jobs; transfers already arriving at the server
  remain protected during reconciliation. Tests check bounded/validated progress
  reports, queued/converting/uploading/offline/error states, error backoffs, and
  browser retries after a backoff expires. Cached audio that fails in the browser
  reports a playback error, and failed status checks report the lost connection.
- Oldest-upload-first cycling during background/manual playback preparation,
  pinned audio/artwork protection, immediate cap reductions, parallel upload
  reservations, free-disk reserve enforcement and rejection of impossible
  uploads without losing retained copies. A library larger than its media budget
  completes one pass without repeated upload churn and can fetch evicted tracks
  again on demand. Tests migrate legacy catalog/queue/usage/staging data, check
  database integrity and bound Python cleanup allocations for 6,000 tracks.
  Browser dashboard checks convert a 5 GB cap into MiB without exceeding it and
  preserve unchanged limits. Appearance checks cover black/pink defaults, light
  mode and existing explicit color selections. Migration interruption checks
  preserve already copied staging/state and complete retirement after restart.
- Upcoming-song reservations preserve actual Shuffle order, history, exclusions,
  repeat boundaries and sequential playback without recording unplayed songs.
  Browser checks exercise buffered element handoff, permission fallback, stale
  plan cleanup, hidden password controls and password confirmation/sign-out.
  Relay checks cover prioritized uploads, bounded/authenticated preparation,
  pinned current tracks, expiry/cancellation, cache cleanup and manual-request
  preservation. Password changes are exercised against real local TCP and relay
  handlers, including current-password checks, hash persistence, revocation,
  disabled-login rejection, rate limits and external configuration conflicts.
- Pre-upload MP3 preparation from WAV, FLAC, Ogg and AAC/M4A, with FFprobe checking
  192 kbit/s MP3; already-MP3 sources remain byte-for-byte unchanged. Tests check
  actual loopback upload headers, correct remote paths/MIME/ranges and playback
  without a second encode, metadata refresh/source revisions, original hashes,
  encoded-byte quotas/file limits, and size-limited preparation. Temporary copies
  and partial outputs must disappear after success, failed upload/conversion,
  missing FFmpeg and cancellation. Invalid format headers/bodies are rejected;
  older relays report the required update and never receive an unintended original.
- Relay catalog-first replication and preserved playlist/album identities, atomic
  snapshots, publisher ownership, browser-demand audio upload/streaming, a waiting
  request completing after upload, server-side MP3 conversion and offline cache
  reuse. Tests exercise real loopback HTTP with the outbound transport as well as
  deterministic memory transports. Interrupted uploads requeue and remove parts.
  Full sync covers persistent daily reservations/refunds, a combined bandwidth
  limiter across workers, server upload slots, storage admission, deferred songs
  not blocking later songs, disabling background work and demand priority.
  Browser/upload/admin credentials and media-only grants stay separate, credential
  changes revoke access, exact CORS origins/proxy hosts are checked, and cross-site
  media cannot use ambient cookies. Export tests check only public assets are
  copied. The relay imports/runs CLI help without GTK. JavaScript checks cover
  independent API selection, tab-scoped login, connection switching, offline retry
  through automatic playback, and cancelling retries on sign-out/API changes.
  Manual-sync checks cover the actual desktop context-menu action, multi-selection,
  its persistent server-scoped outbox, retry/deduplication, audio/artwork/local
  lyrics availability offline, shared daily/file limits and upload-only API roles.
  Scheduling checks cover local daytime/overnight/all-day boundaries, validation,
  persisted batch intervals and one-time passes across restarts, and manual
  uploads outside those windows. The remote root page retains the shared player's
  controls and replicated theme; the desktop opens that server's player directly.
  Favorites checks cover Liked/Starred independently and as a union, duplicate
  prevention, newly marked songs, removing marks, disabling filters while work
  is queued, shared schedule/quota enforcement, pause behavior and an actionable
  error when the remote server needs an update. Native checks verify that Like/
  Star changes wake catalog synchronization after saving their SQLite flags.
- Real on-demand MP3 conversions from WAV, FLAC, Ogg/Vorbis, Opus, AAC/M4A and
  ADTS AAC; FFprobe confirms MP3 codec, duration, stereo and 44.1 kHz output,
  while source hashes stay unchanged. Cache tests cover shared concurrent jobs,
  reuse, changed sources, size/age pruning, active readers during Clear,
  failed inputs, missing FFmpeg, low storage, cancelled workers and partial cleanup.
  HTTP checks verify converted MIME, byte ranges (including Safari's 0–1 byte
  probe), HEAD, cache reuse, authentication, disabled conversion and error messages.
  Client checks cover codec selection, decode fallback, correct artist/title/album
  and absolute artwork URL, playback/seek state, supported phone actions and
  clearing metadata on sign-out. Phone OS layouts still require device testing.
- Remote settings validation, salted password hashes, blank-password retention,
  session login/logout/expiry/credential changes, rate limiting, origin/host checks,
  public appearance without settings disclosure, Unicode search, playlist order,
  edition filtering, pagination, artwork, unavailable/reconnected audio, byte-range
  and HEAD requests, and rejected arbitrary paths, symlinks and special files.
  Request-handler tests use real HTTP bytes and SQLite through an in-memory
  transport. They also verify concurrent reads, opt-in counters and an unchanged
  desktop queue. A second set uses real loopback TCP, covering port changes,
  bind failure/recovery, disable, and disconnecting an active stream; these tests
  explicitly skip when the environment prohibits network sockets.
- Browser queue checks cover complete 230-song shuffle rounds beyond visible
  pages, no immediate repeat across rounds, previous/next history, retained
  exclusions across toggles, Off/All/One repeat and single-song/empty queues.
  A small DOM fixture exercises the actual browser script's lyrics dialog,
  dismissal/focus, missing lyrics, late responses after song changes, disabling
  and sign-out, and remembered Shuffle/Repeat controls. These checks use Node.js
  or GJS when available and otherwise skip; neither is an application dependency.
  HTTP checks cover full queue identities, authenticated track/lyrics reads,
  timestamp removal, cache reuse, optional online lookup without artwork requests,
  and quiet missing/disabled/provider-failure handling.
- Lyrics metadata-variant and search fallbacks, artist/title/duration matching,
  positive/negative cache recovery, explicit retry, malformed responses,
  cancellation, offline reuse, local preference and anonymous opted-in requests.
  Empty, instrumental, timing-only and metadata-only content stays blank and
  hidden; automatic provider diagnostics never enter the player status area.
- Configurable shuffle history, counts above 100, immediate resize/persistence,
  boundary validation and full-round exclusions surviving memory-size changes.
- Single/bulk metadata corrections, preserved IDs/favorites/queues/history,
  unchanged and changed-file rescans, concurrent edits/indexing, source resets,
  backups/SQL exports, offline disks and optional-dependency failure handling.
- Real Mutagen writes to WAV, MP3, FLAC, Ogg, Opus, M4A and AIFF fixtures. Decoded
  audio hashes remain unchanged; WAV artwork and track totals survive. Failed or
  cancelled writes keep the original file and remove temporary copies.
- Column width/order capture, restore and JSON roundtrips, internal autosaves
  preserving Settings drafts, explicit layout reset, custom colors, font-family
  escaping, size scaling and CSS parsing at both supported size limits.
- Identical-title clean/explicit and standard/deluxe editions, release IDs,
  multi-disc folders with missing disc tags, case/Unicode variations, guest
  performers, complete search-result counts, edition pagination, and isolated
  cover updates. Existing indexed albums regroup without accessing music disks,
  changing track IDs, or resetting playlists, favorites, queues, or shuffle memory.
- Floating artist/title navigation selects the artist or exact album edition,
  preserves playback, escapes markup, and suppresses underlining. Browsing
  history distinguishes editions that share an artist and title.
- First-launch profile import with live WAL contents, stable track IDs and paths,
  favorites, playlists, queue, shuffle history, artwork references, and counters.
  Existing new profiles take precedence. Failed imports leave no partial database
  and can be retried; original files are preserved. Retired settings are dropped.
- New-name XDG paths, read-only CLI behavior without display access, relocatable
  installed launchers, matching desktop/icon identities, removal of old managed
  application code, repeat installs, and uninstall preserving profiles and music.
- Dialog centering and size limits on monitors with panels, negative origins,
  and scaled logical coordinates; stale picker sizes, reopening, monitor changes,
  and cancelling deferred placement on close. Wayland uses transient relationships
  and centering hints without unsupported global move requests.
- Continuous song/artist/album pages with no missing or repeated rows, stable
  filtered queue positions, ignored stale completions, single-page rendering,
  and finite empty/error/exact-boundary behavior.
- Back/forward history restores collection/filter/layout state, handles boundaries,
  limits session history, and drops forward entries when browsing a new branch.
- Picker ownership survives garbage collection and repeated opens. Tests cover
  multiple-folder acceptance, cancellation, parent cleanup, late responses,
  save destinations, and errors. The graphical smoke test opens the actual GTK
  file dialogs and checks that the Settings window retains them.
- Original version-1 C database fixture: IDs, favorites, plays, playlist order,
  duplicate queue entries, and counters survive opening and metadata updates.
- Compatible JSON, retired watcher keys, unknown fields, atomic owner-only saves,
  malformed external edits, and refused conflicting saves.
- Unicode search, bound values, playlist reorder/remove/cascade, queue persistence,
  missing rows, counters, WAL-aware backup, and complete SQL snapshot export.
- Real silent WAV/FLAC metadata discovery, missing-file restoration, local covers
  and lyric changes, hidden/symlink exclusion, overlapping roots, corrupt input,
  cancellation preserving committed work, and no source-file deletion.
- Simulated drive disconnects/remounts recover cached unavailable tracks in
  normal and shuffle playback, retaining IDs, favorites, and playlists. Real
  GStreamer plays a previously unavailable file. Manual scan completion clears
  playback failures without clearing shuffle exclusions. Tests cover unreadable
  folders and a 1,001-song absent drive without per-song filesystem probes.
- A single active scan, ignored duplicate requests, shutdown callback suppression,
  immutable provider snapshots, and discarded stale provider results.
- Real lifecycle methods: applying/reloading preferences and offering opened files
  do not initiate scans or index any file.
- GTK native-field collision regression for Settings and Help; Settings entry points
  and clear-history controls in the graphical smoke test.
- Real shuffle across 1,200 identities and 140 actual SQLite tracks, duplicate queue
  entries, settings/collection changes, toggles/reorders, repeat boundaries, persistent
  configurable recent history, weighted older-song fallback, and independent history clearing.
- Shuffle Previous/Next follows actual playback across skips and queue edits,
  retraces forward history without losing round exclusions, and ignores unplayed
  loads. Tests cover rapid commands, missing files, decoder failures, history
  boundaries/clearing, explicit selection branches, and MPRIS Previous at queue
  row zero. Non-shuffle restart-current behavior remains covered.
- Pause/resume, seek, queue edits, shuffle exhaustion, repeat, decoder failures,
  volume/mute, disabled counters, and real GStreamer playback/seek/volume to fakesink.
- Offline providers, URL encoding, cached results and 404 misses, HTTPS redirects,
  shortcut conflicts, Shift+? normalization, twelve stylesheet variants, and
  MPRIS property signatures/stale seek protection.

## Remote playback acceptance

1. Open Settings → Remote. Confirm Remote starts off, port 8765 is selected,
   and no password is displayed. Enable it and Apply. Open web player and try
   one listed network address from another device on the same network.
2. Browse and search Library, Liked, Starred and a saved playlist. Play a song,
   pause/resume, change volume and seek near its end. Confirm automatic next
   works across the first 100 songs of a longer collection. Browse another
   collection and confirm playback continues through the original collection.
   Enable Shuffle and confirm songs beyond the visible page can play without
   repeats before exhaustion. Previous/Next must retrace actual playback.
   Cycle Repeat through Off, All and One; check queue wrapping, repeated shuffle
   rounds and single-song replay. Reload to check saved browser preferences.
3. Open the artist or album from a row or the playing song. Confirm identical
   album titles retain the chosen edition. Verify mobile widths keep the player
   usable. Try an absent drive and an unsupported browser audio format; errors
   should be visible and the remaining library usable.
   For a song with lyrics, open Lyrics, scroll through it and dismiss using ×
   or Escape. Keep it open across a song change; verify updated lyrics and a
   reset scroll position. Songs with no lyrics must hide the button and close
   an empty popup. Disable Show lyrics and check that an open popup disappears.
4. Change desktop background, surface, text, accent, font and light/dark mode.
   Confirm the open web player follows within 15 seconds, including its login
   screen. Desktop playback and browser volume/queue should remain independent.
5. Require a login, enter a username/password and Apply. In a fresh browser
   session confirm listings, artwork and audio require login. Sign in, play,
   then sign out. Check blank-password retention, password replacement and
   invalidation of old sessions when the username or password changes.
6. Change the port and Apply; the old address must stop responding. Try an
   occupied port and confirm an actionable error without disrupting desktop
   playback. Choose a free port to recover. Disable Remote and Apply, or quit
   UbunTunes, and confirm the listener and active transfers close.
7. Reopen Dashboard to check remote visits/streams. Disable recording and
   confirm further requests leave these counters unchanged; Reset clears them.
8. With FFmpeg installed, try FLAC, Ogg/Opus and AAC on mobile Safari and Android.
   Automatic should use supported originals and MP3 fallback for unsupported
   formats. Compatible MP3 must always request a copy. Confirm initial preparation,
   subsequent cache reuse, seeking before/after buffering, and visible errors
   for a disconnected drive or missing encoder. Original mode must still work
   for formats supported by the browser.
9. In Remote settings, change the cache size and unused-days expiry, Apply,
   and refresh usage. Check least-recently-used/expired copies are removed.
   Clear while a transfer is open: it should finish, then its copy should clear.
   Confirm original audio, covers, lyrics and playlists remain intact.
10. While audio plays, lock an iPhone/Android device and check the media card's
    actual artist, title, album and cover. Change songs and confirm all update;
    a song without artwork must clear the old cover. Exercise phone play/pause,
    previous/next and seek controls where provided, and confirm sign-out removes
    the old media metadata. Browser/OS determine the card's layout and actions.

## Outbound relay acceptance

Use an isolated relay/profile and test music; see [RELAY.md](RELAY.md) for setup.

1. Deploy the relay behind HTTPS on a remote host. Keep the desktop's direct
   Remote web player off and its inbound ports closed. Enable outbound relay in
   Settings with the API URL/upload key. Confirm reconnect status and the entire
   catalog/playlists on the web before any audio is uploaded.
2. Select an uncached track, confirm the original uploads only then, and play/seek
   the server's converted MP3 on mobile Safari and Android. Check album edition,
   artist/title, artwork, lyrics popup, shuffle/repeat and phone media controls.
3. Quit the desktop: cached tracks should play, and an uncached selection should
   wait. Restart UbunTunes and confirm that selection resumes automatically (a
   browser may require Play to restore audio permission). Disconnect/reconnect
   the desktop network and check autonomous reconnection without disturbing the
   catalog. Update metadata/playlists and confirm the next catalog refresh.
4. Export static assets to a different HTTPS origin and allow that exact origin
   in the relay dashboard. Set its API default or use Connection. Sign in, play,
   reload within the tab, sign out and switch APIs; old credentials, audio and
   metadata must clear. Test a subdirectory static deployment and API base path.
   Confirm a disallowed origin cannot read authenticated API data.
5. Right-click one song, then multiple selected songs → Sync to remote server.
   Verify audio, indexed covers and local lyrics arrive and remain playable while
   the desktop is offline. Queue while disconnected, quit/restart, and reconnect;
   selections should resume without duplicate copies or changing local playback.
   Limit uploads to a small daily/file quota and low combined speed. Confirm the
   catalog stays complete, limits apply
   to background uploads too, and a deferred file does not block eligible later
   files. Use multiple upload workers and confirm the combined rate/server slot
   cap. Disable full sync and check queued background work pauses.
6. Configure a daily sync window and batch interval. Outside it, right-click
   sync and browser-demand playback should work while automatic library uploads
   wait. Test daytime and overnight windows, a restart between batches and
   today's quota display. Queue whole library sync, then enable Sync the library
   automatically with a newly scanned track. Pause library sync should stop
   queued background work while manual selections still work.
   With whole-library sync off, test Liked only, Starred only, and both: existing
   and newly marked songs should sync within the schedule and limits, a song with
   both marks should upload once, and unmarked songs should wait. Remove marks
   and disable switches while uploads are queued; existing remote copies should
   remain, and Pause library sync should clear both favorites switches.
   Fill a small server cache: full sync should preserve earlier copies;
   on-demand playback may evict idle least-recently-used copies. Clear idle
   uploads/conversions, change expiry limits, restart and inspect cleanup. Audio
   currently streaming should finish normally. Retained MP3 should play even
   after its original copy is cleared and the desktop is offline.
7. Change listener credentials in `/admin.html`; old sessions and media grants
   must stop working. Check uploader/listener/owner keys cannot act as each other.
   Toggle usage recording and check counters. Inspect exported files and public
   API responses for local paths, private configuration and upload/admin keys.
8. Enable Convert non-MP3 tracks to 192 kbps MP3 before upload. Sync a large FLAC/
   WAV and verify the relay receives an MP3, charges the converted byte size and
   serves it without another encode. Upload an existing MP3 and compare its bytes.
   Confirm titles/artwork/lyrics and seeking on the relay player, including an
   initial waiting stream. Compare desktop original hashes and check the private
   upload temporary folder is empty after success, network failure, missing/bad
   encoder, size rejection and application shutdown during preparation/upload.
   Reapply settings and change source metadata; the saved MP3 should keep its
   path/type/size until the source revision changes or its uploaded copy is cleared.
9. Enable upcoming preparation at depths 1 and 5. Play with Shuffle and inspect
   uploads while the current song plays; the first prepared song must be the one
   Next/automatic advance plays. Check repeat/history, changing queues/settings,
   pause, sign-out and closing a tab. Preparation leases and transient conversions
   should release after use or expiry; active/manual library copies remain intact.
   Verify transitions and autoplay fallback on mobile Safari/Android; browser,
   encoder and network limits can still cause gaps.
10. On a protected local/relay player, change the password using its current/new/
    confirmation form. Old sessions and media grants must fail, new login must
    work after restart, and private settings must contain only a hash. Disable
    login through desktop/owner settings: no password control or enable option
    should appear in the listener player, and its password API must reject changes.
11. In relay administration, set an uploaded storage budget smaller than a test
    collection and keep automatic replacement selected. Sync past that budget:
    the oldest audio upload and its cover must disappear, new songs must arrive,
    and catalog entries must remain searchable. Keep a track playing/prepared to
    verify it is protected, then request an evicted song to fetch it again.
    Lower the cap and check immediate trimming and delayed release of pinned
    files. Confirm one-time sync finishes without cycling the same uploads
    indefinitely. Check the GB display, free-disk reserve and separate converted
    cache budget, then restart and verify all three SQLite files retain their data.

## Native window smoke test

```sh
make check-ui
```

Run from a graphical desktop with GTK display access. The test uses temporary
XDG directories and a separate application instance; it opens a native window
without publishing MPRIS controls. It exercises panes, preferences, no automatic
scanning after Apply, shortcuts/help, playlist dialog creation, all theme modes,
inline/popup control placement, dialog ownership and monitor-sized defaults,
direct artist/album links (including escaped metadata and unchanged playback),
underline suppression, vertical Settings tabs, continuous scrolling across
song/album pages, tooltip suppression, back/forward button state, custom appearance,
column resize/reorder/reset and an asynchronous metadata edit, and the
UbunTunes title and local-library navigation. It exits with code 77 when a
display cannot be opened.

## Manual acceptance on Wayland

1. Launch `GDK_BACKEND=wayland ./ubuntunes`. Confirm the three panes resize,
   Artists/Albums/Songs have clear gaps, and both light/dark modes are readable.
   The details pane should start with artwork, without Now Playing/Playing labels.
   Visit Library → artist → album; use the top-left arrows to go back/forward.
   Search filters and the selected layout should return; playback should continue.
2. Add two music folders in Settings → Library. Apply and restart: nothing is
   indexed until Scan library now. Add a file while idle and while playing:
   it appears only after another explicit scan. Cancel a larger scan and confirm
   already-indexed files remain and another scan can be requested.
   Open Add folder repeatedly: the same picker should come to the front in the
   center of the active monitor, with its title and action buttons visible.
   Check Settings, Help, playlist, metadata, error, and backup
   dialogs on each monitor, including a smaller or scaled display. On Wayland,
   transient-window placement follows the compositor's rules.
3. Drop a file/folder or pass it on the command line. Confirm Library settings
   receives draft folders and no scan or autoplay starts.
4. Browse/search a large collection. Scroll past the first 300 songs and 48
   artist/album cards; remaining items must appear automatically. Switch views
   during loading and check for mixed, missing, or repeated entries. Artist/album
   links should be plain text with hover feedback. Play an album, then browse
   elsewhere. Click artists/albums in song rows and Now Playing, plus the floating
   player artist and track title. The title must open its exact album edition;
   both floating labels must remain plain and un-underlined. Check two editions
   of the same album: their cards, track counts, Play/Add to queue actions,
   covers, and back/forward history must stay separate. Check CD1/CD2 as one album.
   Confirm navigation clears a previous search and leaves the queue playing. Test
   Enter on artist/album cells and Ctrl/Shift multi-selection. Then seek,
   pause/resume, shuffle through the queue, repeat, mute, and use media keys. Confirm
   shuffle Previous returns to the song heard before a skip, even after three
   seconds; multiple Previous/Next presses should retrace playback before fresh
   shuffle choices resume. Reorder the queue and check this order is preserved.
   Confirm fresh shuffle choices do not repeat songs before all distinct available
   queue entries have played, including with more than 100 songs. Inspect and clear
   the log in Settings → Playback.
5. Create, rename, reorder, and delete playlists. Try duplicate/empty names.
   Use track context menus, copying paths/URLs and opening the file manager.
6. Hover over More and move into its controls: the opaque popup stays available.
   Click to pin, dismiss with Escape/outside click, and switch extras inline.
   Check top/bottom placement and absence of black hover tooltips.
7. Open Help using Shift+? and F1. Capture/clear/reset shortcuts in Settings;
   conflicting combinations must be rejected. Type normally in search and the
   playlist name field; Space/Enter must still activate focused buttons.
8. Right-click a song and correct its artist/album metadata. Check immediate
   search/grouping changes and the playing labels without interrupted playback.
   Rescan unchanged and modified files: corrections must remain. Try a bulk edit
   with only Album/Album artist checked and confirm individual titles stay intact.
   Test Reset library edits and the optional file-write checkbox on test copies;
   verify file tags in another tool, unchanged audio, and clear partial errors for
   disconnected or unwritable files.
   Resize/reorder song columns, browse views, change themes and restart; widths
   and order should remain. Test horizontal scrolling and Appearance's reset.
   Choose custom colors and a font family/size, Apply, restart and reset them.
   Check the color/font dialogs stay centered and readable in both theme modes.
   Enable online lyrics and try version-tagged tracks, then use Retry lyrics in
   Settings. Blank, instrumental and unavailable results must hide the entire
   lyrics section, including after settings changes and redraws. Local LRC files
   should show readable text without timestamp clutter. Change tracks quickly
   during lookup; stale results must
   not replace the playing track. Check offline behavior and provider failures.
   In Playback, enter a recent-song memory count, Apply, skip songs and restart.
   The count must persist, the log must follow the chosen limit, and no-repeat
   rounds must still cover all songs in queues larger than that limit.
9. Edit settings JSON externally. Confirm valid edits reload without scanning,
   malformed edits stay untouched, and a stale settings draft requires reload.
10. Disconnect/reconnect a music folder and scan each time. Existing track IDs,
    favorites, and playlists must be retained. Back up through Dashboard and
    inspect the backup while the app is running.
    Also try Play before rescanning after a remount: indexed files should recover
    in both normal and shuffle mode. Check folder access in Settings and confirm
    absent paths are named in scan/playback messages. If storage was mounted
    after starting a restricted process, restart the player and repeat.

11. Upgrade an existing installation in the same prefix. Confirm the launcher,
    icon, About window, Help, and desktop media identity show UbunTunes, with no
    online search/download actions or Downloads settings page. Verify playlists,
    favorites, queue, shuffle history, and previously saved local audio survive.
    Restart and confirm subsequent launches use the UbunTunes profile.

## Verification in this workspace

The automated suite completed **263 tests: 262 passed, one intentional skip**,
including rolling relay storage, interrupted-upgrade recovery, tagged FLAC discovery, actual
GStreamer playback through a silent sink, profile migration from an active WAL
library, and staged installation/upgrade/uninstall checks. All twelve light/dark
accent stylesheets parsed successfully. The graphical smoke test cannot open the
host Wayland display from this execution environment, so native layout, hover
behavior, actual audio output, and live desktop MPRIS behavior require a desktop
run. A disposable copy of the saved library also verified that City of Evil
opens as separate 11-track clean/explicit editions and The Stage as separate
11-track standard and 22-track deluxe editions, without a filesystem rescan.
A live LRCLIB lookup also retrieved lyrics for a version-tagged Avenged Sevenfold
track using the new lookup path and a disposable cache; no personal cache or
music file was modified by this check.
