# Changelog

Notable changes to UbunTunes, its desktop application, remote web player and
outbound relay server.

The current package version is **1.2.1**. Entries below follow recorded
development dates, not separately published version releases. The earliest Git
snapshot already contains the desktop foundation; those features are collected
under **Baseline** without assigning them invented earlier release dates.

## Unreleased

### Added

- This changelog covering the recorded development history and existing feature set.
- [STYLE_GUIDE.md](STYLE_GUIDE.md) documenting visual design, interaction,
  interface copy, accessibility and implementation conventions.

## 2026-12-03

### Added

- **Seamless web playback** settings for automatic preparation of 1–5 upcoming
  tracks, with preparation enabled and a depth of 2 by default.
- Real Shuffle look-ahead that reserves the actual upcoming order without
  marking unheard tracks as played. Sequential playback, repeat and playback
  history use the same preparation path.
- Advance desktop uploads and compatible-audio preparation for upcoming tracks,
  plus a second browser audio element to buffer the next song.
- Automatic release of abandoned preparation plans, browser buffers and newly
  generated temporary preparation conversions. Disconnected plans expire after
  90 seconds; existing uploaded library copies follow their storage policy.
- A **Change password** dialog in protected local and relay web players, with
  current-password verification, confirmation, rate limiting and persisted hashes.
  The control is hidden and changes are rejected when listener login is disabled.
- A relay administration control for uploaded songs and artwork storage in GB.
  The underlying MiB budget rounds down so a chosen GB limit is not exceeded.
- A configurable free-disk reserve, defaulting to 256 MiB, for upload admission
  and remote conversion protection.
- Separate relay SQLite files for the visible catalog, transfer/usage state and
  catalog import staging, with automatic migration from the earlier layout.
- Managed-file indexing, bounded eviction batches, streaming catalog/directory
  cleanup and small SQLite page caches for relay operations.
- Tests for preparation order, buffered playback, password changes, rolling
  storage, database migration, interrupted upgrades and bounded cleanup memory.

### Changed

- The desktop now defaults to a **black background and pink accent**. Light,
  Dark and System themes, other accents and explicit custom colors remain available.
- Relay storage now replaces the oldest idle audio uploads and their artwork
  before admitting newer uploads, including scheduled and favorite uploads.
  Age follows audio upload time rather than recent playback.
- Playing, prepared and converting sources remain protected by active leases.
  Lowering a storage limit trims idle copies immediately and remaining protected
  copies become eligible when released.
- Eviction retains searchable catalog entries, playlists and desktop originals.
  Selecting an evicted track can fetch it from the desktop again.
- Background sync remembers successfully sent revisions after eviction, allowing
  a library larger than its storage budget to finish a pass without repeatedly
  uploading the same evicted tracks. New revisions, new favorite marks, manual
  selections and playback requests can trigger subsequent uploads.
- The optional pause-at-cap policy retains the earlier background-sync behavior.
  Converted audio continues to have a separate cache budget.
- Password changes revoke listener sessions and media grants and require a fresh
  sign-in. Conflicting edits to private configuration are preserved.
- Browser headers wrap more gracefully on narrow screens.
- Desktop polls report active transfer/conversion phases and byte progress.
  Long conversions renew their upload reservations.
- Web status now distinguishes queued, assigned, reading, converting, uploading,
  offline and failed transfers instead of relying on a generic preparation message.

### Fixed

- Abandoned upload reservations after desktop restarts or lost poll responses
  could block songs for the five-minute lease period. Reconnecting desktops now
  release those claims immediately while retaining actual transfers/conversions.
- Upcoming-track previews could diverge from eventual Shuffle choices. Reserved
  choices now survive round boundaries and preserve actual playback history.
- Mobile browsers that reject playback on a second audio element now fall back
  to the previously authorized element.
- Upload preparation and abandoned buffers now release temporary conversions
  after their last preparation/playback lease.
- Upload admission accounts for simultaneous reservations and rejects an upload
  that cannot fit the entire cap without emptying existing retained copies.
- Metadata replication alone no longer makes transfer status report that an
  uploader is polling. Active incoming transfers remain identifiable.
- Preparation responses now reflect the state after a track has been enqueued.
- Upload retries continue when an eligible error backoff expires; failed status
  requests display a connection problem while retrying.
- A cached track that fails in the browser now reports a playback problem rather
  than appearing successful or entering another desktop-upload retry loop.
- Remote conversions stop and remove partial output when the configured
  free-disk reserve is reached.

### Upgrade notes

- Update and restart both the desktop application and Python relay for upload
  recovery, preparation and current transfer status reporting.
- Refresh browser clients. Re-export and deploy the public assets when hosting
  the web player independently.
- Preserve the private relay configuration and data directory during upgrades.
  The SQLite layout migrates automatically; consistent backups include all three
  databases. See [RELAY.md](RELAY.md).
- Advance buffering reduces upload and conversion waits. Browser permissions,
  network conditions and transfer budgets still affect transitions; sample-accurate
  gapless playback is not guaranteed.

## 2026-12-02

### Added

- Desktop **Sync to remote server** actions for individual tracks and multi-song
  selections, including indexed artwork and local lyrics.
- A durable, server-scoped SQLite outbox so manual selections survive connection
  failures and application restarts without being sent to a different server.
- A direct **Open remote web player** action using the relay's own hosted player.
- Automatic whole-library syncing, a persistent one-time whole-library pass,
  immediate catalog refresh and controls to pause background syncing.
- Daily local-time upload windows, including overnight windows, and configurable
  batch intervals that survive restarts.
- Independent automatic **Liked** and **Starred** syncing, including the union of
  both marks without duplicate audio uploads.
- Optional conversion of non-MP3 tracks to **192 kbps MP3 before uploading**.
  Existing MP3 files are uploaded unchanged.
- Desktop status for queued selections, transfer counts, sent/reserved daily
  usage and automatic syncing deferred by scheduling.
- Tests for manual syncing, favorite changes, scheduling, restart persistence,
  file-size/daily budgets and actual uploaded MP3 payloads.

### Changed

- The outbound relay setup centers on a remote server that hosts its own player;
  separately hosted static browser assets remain an optional deployment.
- Manual and playback requests work outside background sync windows and batch
  intervals while sharing configured quotas, speed and per-file limits.
- Newly indexed tracks and favorite changes are picked up by catalog replication.
  Removing favorite marks pauses their pending automatic work while retaining
  existing remote copies.
- Upload quotas and file-size limits use the converted payload size when desktop
  MP3 conversion is enabled.
- The relay recognizes uploaded MP3 copies, preserves their stored extension and
  size across catalog refreshes and serves them directly without a second encode.
- Temporary desktop upload conversions are removed after success, upload failure,
  conversion failure, size rejection and cancellation.
- Retired separate relay-player URL preferences are removed from active settings.

### Fixed

- Deferred or oversized background tracks no longer prevent later eligible tracks
  from being considered for upload.
- Disabling background/favorite syncing stops its queued automatic work without
  disabling manual selections or playback requests.
- Stale catalog revisions cannot adopt conversions or completed uploads from an
  older source revision.
- Interrupted uploads requeue and clean up their partial files.
- Missing or failed desktop conversion reports an error and retries later instead
  of silently sending the original against the selected conversion preference.
- Older relay versions report when an update is required for favorite syncing
  or desktop-converted MP3 uploads.

## Baseline — present in the 2026-12-02 initial snapshot

### Desktop application and identity

- Native Python 3 application using GTK 3, GStreamer, SQLite and JSON preferences.
- UbunTunes branding, launchers, application identity, icon and Help, with the
  earlier Neon Music profile supported for migration.
- Local-library playback without a subscription or required online account.
- Removal of YouTube/downloader workflows from the active application and
  retirement of obsolete watcher, downloader and audio-effects settings.
- Debian/Ubuntu, Fedora and Arch dependency guidance, a dependency checker and
  relocatable user/system installation scripts without a C compilation step.

### Library, browsing and playback

- Explicit background indexing through **Settings → Library → Scan library now**,
  with cancellation and protection against duplicate concurrent scans.
- Adding folders, applying settings, launching, dropping files or opening paths
  prepares library choices without starting an automatic scan.
- Local MP3, FLAC, Ogg, Opus, WAV, AAC/M4A and other formats supported by installed
  GStreamer plugins, with silent metadata discovery and local artwork/lyrics.
- Home, Library, Liked, Starred, Up next, artists, albums, songs and saved playlists,
  Unicode search, continuous background-loaded collections and browsing history.
- Queue/playlist creation, ordering, removal and context-menu operations that
  retain original audio files.
- Edition-aware album grouping using release IDs, album artists and folders,
  including separate clean/explicit or standard/deluxe editions and multi-disc order.
- Missing-drive recovery that rechecks indexed files when played, while retaining
  IDs, favorites, playlist membership and saved metadata corrections.
- Real Shuffle with full-round exclusions independent of the recent-play limit,
  duplicate-entry handling and no immediate repeat when beginning another round.
- Configurable persistent recent-song memory from 1–10,000 plays, defaulting to
  100, plus inspection and clearing without deleting the library.
- Previous/Next navigation through actual shuffled playback history, including
  skipped songs, while browsing and queue edits preserve session exclusions.
- Pause/resume, stop, seek, repeat, volume/mute and desktop MPRIS transport,
  metadata and media-key integration.

### Interface, metadata and lyrics

- Resizable navigation, collection and artwork/details panes, with a compact
  floating top/bottom player and a hover/click More-controls popup.
- Plain, clickable artist/album labels and a floating track title that opens its
  exact album edition without disrupting playback or retaining unrelated search filters.
- Centered, parent-owned dialogs and native file pickers with monitor workarea
  bounds and Wayland-compatible placement behavior.
- Light/Dark/System themes, six accents, custom background/surface/text colors,
  selectable fonts, scalable text and persistent song-column widths/order.
- Single-track and bulk metadata editing, SQLite overrides that survive rescans,
  reset-to-source behavior and optional atomic file-tag writing through Mutagen.
- Optional online artwork and lyrics, local metadata preference, sensible caching,
  version-aware lyric matching and an explicit lyrics retry action.
- Missing, instrumental or timing-only lyrics stay blank and hidden. Browser
  lyrics use a centered scrolling overlay with close/Escape dismissal.
- Accessible control names, keyboard navigation, Help and 28 configurable shortcuts,
  with hover tooltips suppressed throughout the native interface.

### Remote web player and audio compatibility

- Opt-in **Settings → Remote** server with selectable port, matching desktop
  appearance, searchable catalog, playlists and independent browser playback.
- Optional listener username/password protection, salted password hashes,
  rate-limited login, session expiry and protected library/media endpoints.
- Browser Shuffle and Off/All/One repeat controls with remembered preferences,
  complete queue selection and Previous/Next history.
- Phone/browser Media Session metadata with track title, artist/band, album and
  artwork; the browser title follows **Artist - Title**.
- On-demand, seekable FFmpeg MP3 copies for browsers that cannot decode original
  FLAC, Ogg, Opus, AAC or other sources, alongside Automatic and Original modes.
- Separate conversion-cache size, age expiry, usage and clear controls, shared
  jobs, concurrency limits, cancellation and active-reader protection.
- Correct audio MIME types, HEAD and byte-range responses, including small Safari
  range probes, plus rejection of arbitrary file paths and unsafe file types.
- Optional static web-player export, API URL selection, scoped sessions/media
  grants and explicit allowed-origin configuration for independent hosting.

### Relay foundation, data and tooling

- A headless Python relay with an API and hosted web player for desktops that can
  make outbound connections but cannot expose an incoming port.
- Catalog-first replication, on-demand audio/artwork/lyrics upload requests,
  server conversion, cached playback and automatic reconnect behavior.
- Separate listener, desktop upload and owner-administration credentials.
- An owner dashboard for storage, upload, catalog, conversion and authentication
  controls, with service and HTTPS reverse-proxy examples.
- Shared upload-speed limits, parallel upload limits, per-file caps and persistent
  daily payload budgets that reset at midnight UTC.
- SQLite library, playlists, queue, listening history and optional aggregate usage
  counters; human-readable, validated JSON settings with atomic conflict-aware saves.
- SQLite backup and optional MySQL/MariaDB SQL snapshot export. SQLite remains the
  live database; a MySQL server is not required to run the player.
- First-launch import of missing legacy profile data, including active WAL
  contents, while preserving existing new-profile data and original music.
- Automated Python, GStreamer, SQLite, HTTP, browser-script, migration,
  installation and conversion checks, plus a separate graphical smoke test.
- Setup and behavioral documentation in [README.md](README.md),
  [BUILDING.md](BUILDING.md), [RELAY.md](RELAY.md) and [TESTING.md](TESTING.md).

## Maintenance

Add new changes under **Unreleased** using Added, Changed, Fixed, Removed or
Security when applicable. Record behavior and upgrade impact. Move those entries
into a dated/versioned section when a release is actually made; keep release
versions consistent with [pyproject.toml](pyproject.toml).
