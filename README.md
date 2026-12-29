# UbunTunes

**Real Shuffle. Real play. Your entire music library.**

[UbunTunes website](https://ubuncast.org/Tunes/) · [UbunCast](https://ubuncast.org/) · [UbunCast Wiki](https://ubuncast.org/wiki/)

A native Linux music player for people who want to hear their music — not the same handful of songs over and over again.

UbunTunes puts your own collection first. Rediscover forgotten tracks, explore complete albums, and listen on your computer or through your phone's browser. No subscription, no required online account, and no recommendation feed deciding what you should hear next.

## Shuffle should mean shuffle.

If you have thousands of songs, why keep hearing the same ones?

**Real Shuffle** gives every distinct available song in your active queue a chance to play before the next shuffle round begins. It remembers what has already played instead of simply picking another random track every time you press Next.

- **No automatic repeats within a round.** Every available, playable track gets its turn. Duplicate queue entries do not give a song extra chances.
- **Remember your listening history.** Choose how many recent plays UbunTunes remembers across restarts, from 1 to 10,000 (100 by default).
- **Previous actually means previous.** Return to the song you heard before, even if you skipped it. Next retraces your listening history before selecting something new.
- **Keep exploring.** Browse artists, albums and playlists without losing your playback queue. Changing collections or toggling shuffle does not erase the current session's played-song exclusions.
- **Start fresh when you want.** Clear the shuffle log from Settings without deleting your music, playlists or favorites.

> Imagine a queue of 1,000 distinct, playable songs. With Real Shuffle, automatic selection works through the entire queue before a repeat round can begin. Your 100-song recent-history setting does not limit that full-round protection.

Want to hear a favorite again? Select it yourself. Real Shuffle prevents automatic repetition, not intentional listening.

## Real play. Music without distractions.

Play an entire album as it was intended, create your own listening queue, or rediscover your collection with Real Shuffle. UbunTunes is built around listening rather than keeping you busy with an interface.

- **Your music stays yours:** play local MP3, FLAC, Ogg, Opus, AAC and other supported formats without uploading your collection.
- **Albums stay albums:** different releases and editions remain separate, and multi-disc albums retain their disc and track order.
- **A player that stays out of the way:** compact floating controls, searchable collections, album artwork and lyrics that disappear when unavailable.
- **Listen anywhere on your trusted network:** enable the optional web player to stream your collection to another computer, phone or tablet. On-demand FFmpeg conversion helps browsers play formats they cannot handle natively.
- **Sync to your remote player:** right-click songs to upload them to your own relay server, or schedule library syncing with daily quotas and upload limits. The relay hosts the same UbunTunes web player without an incoming desktop port.
- **Make it your own:** customize colors, fonts, themes, columns, keyboard shortcuts, playlists and track metadata.
- **Local by design:** listening history and optional usage counters stay on your computer. Online artwork and lyrics lookups are optional and disabled initially.

## Start listening

See [BUILDING.md](BUILDING.md) for dependencies and installation instructions.
See [CHANGELOG.md](CHANGELOG.md) for project changes and
[STYLE_GUIDE.md](STYLE_GUIDE.md) for design and contribution conventions.

```sh
./ubuntunes
# Or:
python3 -m ubuntunes_player
```

1. Open **Settings → Library** and add your music folders.
2. Select **Scan library now** to index your collection.
3. Choose an artist, album, playlist or your library and start playing.
4. Enable **Real Shuffle** in **Settings → Playback**, or use the shuffle button in the playback controls.

**Your library. Your history. Your choice of what plays next.**

---

## Read the details

<details>
<summary><strong>Technical documentation, configuration, playback behavior and architecture</strong></summary>

UbunTunes is a native Linux music player written in **Python 3**.
GTK 3 provides the Wayland interface, GStreamer handles audio, SQLite stores the
library and playlists, and human-readable JSON stores preferences. The optional
remote web player uses a built-in HTTP server; no separate web server,
subscription service, or C compiler is needed.

### Real Shuffle

Enable **Settings → Playback → Real shuffle**, or use the shuffle button in the
playback controls. Automatic selection plays each distinct available song in the
active queue once before repeating. Duplicate queue entries count as one song.
The current application session keeps a full exclusion set, even for libraries
larger than the recent-song memory. Settings changes, shuffle toggles, queue reordering, and
switching collections do not erase those exclusions. Explicitly choosing a song
or using Previous remains an intentional replay.

While shuffle is on, **Previous** returns to the last song actually played,
including songs you skipped, instead of moving to the previous queue row. It
does so even after three seconds of playback. Repeated presses retrace the
session's playback order. **Next** then retraces those songs forward before
choosing another unplayed song. Queue reordering does not change this history;
removed, missing, unavailable, and failed tracks are skipped. Choosing a song
explicitly starts a new forward path. This navigation keeps up to 100 session
entries and preserves the shuffle round's exclusions. Without shuffle, Previous
retains its usual restart-current behavior after three seconds.

**Settings → Playback → Remember recent songs** accepts a whole number from
**1 to 10,000**, with a default of **100**. That many actual plays are saved in
SQLite across application launches. Apply changes the memory size immediately
without stopping playback or resetting the current shuffle round. Decreasing
the number trims older log entries; increasing it fills the extra space with
future plays. The full-round no-repeat rule remains independent of this number.
Pausing/resuming does not add another play. New selections prefer songs
outside that history; when a smaller queue has no such choices, older plays get
higher random weights. This avoids both starvation and a fixed repeating order.
The full session exclusions last until the player exits; the bounded log carries
recent-play priority into the next session.

With Repeat off, playback stops when all available songs in the queue have been
used. A repeat mode starts a new round only after exhaustion, avoiding the last
song immediately when another choice exists. With real shuffle enabled, Repeat
current track repeats the queue as complete rounds; single-song looping applies
when shuffle is off. Missing and failed files do not block exhaustion.

**Settings → Playback → Clear real shuffle log** immediately clears the saved
recent-play log, playback navigation history, and the session exclusions. The
currently playing song remains excluded to prevent an immediate repeat. Recent plays can be inspected in the
same tab. This log is local and separate from optional usage counters; clearing
it retains music, playlists, favorites, and statistics.

### Interface

- Three resizable panes: navigation and playlists, artist/album/song browsing,
  and the playing song's artwork, audio details, file tags, and lyrics.
- Back/forward buttons in the top-left header restore previous collections,
  search filters, and browsing layouts. The artwork pane starts directly with
  the cover, without redundant Now Playing or Playing labels.
- Home, Library, Liked, Starred, and Up next views, with Unicode-aware search.
  Artists, Albums, and Songs have separate, spaced pill controls. Collection
  browsing loads automatically as you scroll, with background reads and batched
  rendering. Songs and collections remain continuous without a Load more button.
- Create playlists with **+**. The rounded playlist dialog supports keyboard
  entry, rejects empty/duplicate names, and shows errors inline.
- Click artist/album names in the song list or Now Playing details to open their
  collections directly. The artist in the playback bar is clickable too.
  The floating track title opens the exact album edition containing that song.
  These names stay plain, without underlines, and use subtle hover feedback. They clear
  the search filter and leave the playback queue intact. Album cards also link
  directly to their artist.
- Right-click songs to play, add to playlists/queue, like/star, open the artist
  or album, copy the file path/URL, or reveal the file in your file manager.
  Playlist menus rename/delete; queue and playlist menus reorder/remove tracks.
  Shift+F10 opens the selected song's menu. Removing a playlist never deletes audio.
- A compact floating top/bottom playback bar with album thumbnail, centered
  transport controls, a separate seek row, volume, shuffle, repeat, and
  desktop MPRIS support. Browsing leaves the playback queue intact.
- **More playback controls** opens an opaque hover popup. Click to pin it;
  Escape or an outside click dismisses it. Keep extras inline through Settings.
  Hover tooltips are disabled throughout; buttons retain accessible names.
- Black background and pink accents by default, with Light/Dark/System themes
  and green, purple, blue, pink, red, or orange accents.
- Custom background, surface, text, secondary text and accent colors, plus a font
  family chooser and adjustable font size in Settings → Appearance.
- Song columns retain resized widths and dragged order across views and launches.
- Single-track and bulk metadata editing, with persistent library corrections
  and optional tag writing to audio files.
- Help menu, a guide displaying current bindings, and 28 configurable shortcuts.
- Settings dashboard with local counters, JSON editing, SQLite backup, and a
  MySQL/MariaDB SQL snapshot export.
- Optional remote web player with a selectable port, matching appearance,
  searchable library/playlists and optional username/password login.

### Edit track metadata

Right-click one or more songs and choose **Edit metadata…**, or use the same
button under the playing track's File details. Edit title, artist, album artist,
album, genre, year, track/disc numbers, MusicBrainz release ID, and lyrics. In a
bulk selection, check **Set** only beside fields that should change; other fields
retain their individual values. Use 0 for unknown numeric values.

Save updates search, album grouping, the playing track's labels, and desktop
media metadata immediately. Track IDs, favorites, playlists, queue and listening
history are retained. Corrections are stored in SQLite and survive both unchanged
and changed-file rescans, including for music on disconnected drives. **Reset
library edits** restores the latest indexed source values for those tracks.
Correct or clear an incorrect MusicBrainz release ID when moving a song into a
different album.

The **Also write tags to the audio files** checkbox additionally saves changed
fields in supported MP3, FLAC, Ogg/Opus, M4A/MP4, WAV and AIFF files. This option
is off by default; its initial state is configurable in Settings → Library.
It needs optional Mutagen; see [BUILDING.md](BUILDING.md). Writes use a temporary
copy in the same directory and preserve unrelated tags, artwork, filenames and
encoded audio. The folder needs room for this copy. Batch failures name the
affected tracks; successful tracks remain saved. Cancelling stops remaining work.
Reset library edits never rewrites audio files.

### Colors, fonts and columns

In **Settings → Appearance**, choose theme presets or override background,
surfaces/controls, text, secondary text and accent colors. Pick a color or enter
`#RRGGBB`; an empty value follows the selected theme. Choose a font family and a
size from 6–32 points. Headings and smaller labels scale with the selected size.
Changes take effect with Apply. **Reset custom colors and font** restores the
theme defaults in the draft.

Resize song columns by dragging their edges, and drag headers to reorder them.
Widths and order save automatically to `column_layout` in settings JSON and
persist across browsing, theme changes and restarts. Wide layouts scroll
horizontally instead of shrinking the columns. **Reset song column layout** in
Appearance restores the default layout when you Apply.

### Album editions

Albums with identical artist/title tags keep separate editions instead of mixing
their songs. A tagged MusicBrainz release ID identifies a release; otherwise the
album artist, normalized title, and containing album folder identify it. Standard
`CD1`, `CD 2`, `Disc 1`, and `Disk 2` subfolders belong to the enclosing album and
play in disc/track order even when disc-number tags are missing. Album-artist tags
keep guest performers together on the same album.

Album cards show the edition description from its folder, year, formats, and
complete song count. Opening a card, using Go to album, or clicking the floating
track title selects that exact edition. Back/forward history retains it. Searching
for a song finds its album while keeping the edition's full count. Already indexed
music uses this grouping immediately after restarting; no rescan is required.

### Add music and scan on demand

Open **Settings → Library**, add folders, and click **Scan library now**. This
saves the folder list and starts one background scan. **Apply only saves settings.**

Music folders are never watched. Launching the player, changing a preference,
adding a file, or opening a folder never starts a scan. Duplicate scan requests
are ignored; **Cancel scan** preserves completed indexing work. Request another
scan when you add/change music or reconnect a disk.

Dropping files/folders onto the window, or passing paths on the command line,
opens Library settings with their folders added to the draft. You still choose
**Scan library now**. No import copies or edits your original files.

**Add folder…** opens a GTK folder picker owned by Settings, supports selecting
multiple folders, and does not require a desktop portal. Repeated clicks bring
the existing picker forward. Cancelling adds nothing; accepting updates the
draft folder list without starting a scan. Backup and SQL-export pickers use
the same dialog lifecycle.

File pickers, Settings, Help, and other dialogs request centered
placement on their parent's monitor. Their sizes are limited to its usable area,
including when reopening a dialog or using a smaller monitor. On Wayland the
desktop compositor controls the final placement of these transient windows.

```sh
./ubuntunes ~/Music
./ubuntunes '/path/to/album/song.flac'
```

The scanner recognizes MP3, FLAC, Ogg/Opus, WAV, AAC/M4A, WMA, APE, AIFF, ALAC,
MP2, AC3, MKA, and related extensions. Actual playback and tag support depend on
the installed GStreamer plugins. Hidden files/directories and symbolic links
are skipped. Add real target folders explicitly.

Untagged files use the filename and Unknown artist/album. A manual scan marks
missing files unavailable while retaining favorites and playlist membership.
Removing a configured folder excludes it from future scans; existing library
rows remain. Unchanged audio skips decoding while local covers/sidecar lyrics
are refreshed during a requested scan.

After a drive reconnects at its original path, Play rechecks the selected file
instead of trusting a cached unavailable flag. This also works in Real Shuffle.
The file's existing ID, favorites, and playlist membership are retained. Manual
scan completion clears cached playback failures, without resetting shuffle's
played-song exclusions. New files still require an explicit library scan.

**Settings → Library → Check folder access** reports each configured path as
available or unavailable/unreadable. It checks folders only and does not index
music. If a drive is absent, scan and playback messages name the missing folder
instead of silently treating its songs as permanently unavailable. Mount it at
the saved path and retry Play. If a file manager sees a mounted drive but the
player cannot, close the player and relaunch it after mounting; a restricted
process may retain an older view of mounted storage. Check read permissions
when the folder exists but individual files cannot be opened.

The details pane shows duration, container type, codec, bitrate, decoded sample
rate/channel count, genre/year, and size where available. Bitrate is labeled as
an estimate when derived from size/duration. Decoded sample format is not
presented as the source's original bit depth.

### Remote web player

For a remote server with its own web player, use **Settings → Remote → Remote
library sync**. Enter the server HTTPS URL and desktop upload key, enable it,
then right-click any song or selection → **Sync to remote server**. Manual
selections, indexed covers and local lyrics queue immediately and survive
connection failures/restarts. Choose a daily local-time window and automatic
batch interval to spread library syncing over time, with a shared daily quota,
upload speed and per-file limit. Enable **Automatically sync Liked tracks** and/or
**Automatically sync Starred tracks** to copy those favorites as you mark them,
without enabling whole-library sync. Songs marked both ways upload once.
Optionally **convert non-MP3 tracks to 192 kbps MP3 before upload** on the desktop
to save remote storage and bandwidth. Original files stay untouched; temporary
upload copies are deleted after success, failure or cancellation. Existing MP3s
are sent unchanged. This needs FFmpeg on the desktop and an updated relay.
The relay administration page accepts an uploaded-song storage limit in GB and
automatically replaces the oldest idle tracks to fit newer uploads. Playing and
prepared audio stays protected, and catalog entries remain searchable after
eviction. Catalog, transfer state and import staging use separate SQLite files
with bounded cleanup queries.
**Open remote web player** opens the server's
own player with matching colors, playlists, shuffle/repeat, lyrics and phone
media controls. **Seamless web playback** prepares 1–5 upcoming songs (default 2),
reserving the actual Real Shuffle order and buffering the next song ahead of
its transition. Temporary conversion copies and unused preload buffers are
released afterward. Protected web players offer **Change password**; the option
stays hidden when login is disabled. See [RELAY.md](RELAY.md) for setup, scheduling
and browser/network limitations. The direct
local-server option below remains independently available.

Open **Settings → Remote**, enable **Remote web player**, choose a port
(1024–65535, default **8765**), and click **Apply**. **Open web player** opens
the local browser page. The same section shows this computer's available
network addresses: open one on your phone, tablet or another computer to listen.
Allow inbound TCP on the selected port in your own firewall if required.
UbunTunes must remain open and the music drive must remain connected.

The minimal responsive page follows the desktop's background, surfaces, text,
accent, font family and font size, including desktop light/dark appearance.
Changes reach open web players within 15 seconds. Search the library, Liked,
Starred or an existing playlist; select a song to stream it. Artist and album
names open their collections, retaining exact album editions. Play/pause,
previous/next, automatic advance, seek and volume work in the browser. Long
song lists are paginated, while playback covers the full selected collection.
Browsing leaves the browser's playback queue intact.

**Shuffle** plays every distinct song in the collection before starting another
round, including songs beyond the visible page. Previous follows the songs
actually played, and Next retraces that history before choosing a fresh song.
Toggling Shuffle retains the current round's exclusions. **Repeat** cycles
through **Off → All → One**: Off stops at the end, All repeats the collection
(or starts another complete shuffle round), and One repeats the current song
when it finishes. Manual Next still advances with One selected. Shuffle and
repeat choices are remembered in this browser independently of desktop playback.

When lyrics are available, **Lyrics** opens a centered, scrollable popup in the
same colors. Use **×** or **Escape** to close it. The popup follows song changes
while open; dismissing it keeps it closed. Missing lyrics and failed lookups hide
the button and close an empty popup. Lyrics use indexed tags and the desktop's
cache, and use the existing online-lyrics setting when fetching is enabled.
**Settings → Artwork & lyrics → Show lyrics** also controls remote lyrics.

Audio plays on the **browsing device**, with its own queue and volume. The desktop
player's playback is independent. Browser and phone media controls receive the
playing track's title, artist/band, album and cover art through Media Session.
The page title also follows **Artist - Title** as a fallback. If the performer
tag is missing, phone metadata uses the album artist. Play/pause, previous/next,
seek controls and playback position are integrated where supported. The exact
phone notification/lock-screen layout is controlled by its browser and OS.

#### On-demand audio conversion

Install **FFmpeg** on the UbunTunes computer for compatible web audio; see
[BUILDING.md](BUILDING.md). In Settings → Remote, **Web audio** offers:

| Mode | Behavior |
| --- | --- |
| Automatic (default) | Use the original when the browser reports support; use MP3 otherwise and retry MP3 after a decode/format failure. |
| Compatible MP3 for every track | Convert all requested audio to 192 kbit/s, 44.1 kHz stereo MP3. |
| Original audio only | Serve originals without conversion. Browser format support applies. |

Conversions happen **only on a playback request**, using the local FFmpeg
decoders for FLAC, Ogg/Vorbis, Opus, AAC/M4A, WAV and other indexed formats.
No music-folder scan or bulk conversion starts. Original files stay unchanged.
The first request waits while a complete MP3 copy is prepared; later requests
reuse it. A short preparation message clears when audio starts. Completed MP3
copies support byte-range requests, including Safari's small probe requests,
so seeking works with normal HTML audio without an HLS library. MP3 conversion
is lossy; choose originals when you want native quality and the browser supports it.

Requests for the same source share one conversion. At most two FFmpeg processes
run together, with four pending/running conversions allowed. Source identity,
size and modification time identify each cached copy; changed files produce a
new copy. Stopping Remote cancels unfinished conversions. Missing FFmpeg, failed
decoders and low storage produce actionable errors. Without FFmpeg, formats
already supported by the browser remain playable. Some mobile browsers may
require tapping Play to resume after an automatic format fallback.

**Settings → Remote → Audio compatibility and cache** includes:

- **Maximum cache size:** 64–102,400 MiB; default **1,024 MiB**.
- **Remove after unused days:** default **30 days**; **0** disables age expiry.
- **Clear transcoded cache:** deletes generated copies; original music, artwork,
  lyrics, favorites and playlists stay intact. Active transfers finish before
  their copy is removed.
- Current cache usage, file count, active conversions and FFmpeg availability.

Cleanup removes the least recently used inactive copies and runs on startup,
settings changes, playback/cache activity and once per minute while the app is
open. This maintenance never scans the music library. Active conversions and
copies used within the last 30 seconds can temporarily exceed the saved size
limit. Generated copies live in `~/.cache/ubuntunes/transcoded/` (or the
corresponding `XDG_CACHE_HOME` location). A single very long track larger than
the selected limit may need conversion again after eviction.

Optionally enable **Require username and password**, enter both, and Apply.
Leave the password field empty on later edits to retain the saved password.
Passwords are stored as salted PBKDF2-SHA256 hashes in the owner-only settings
JSON. Browser sessions use HttpOnly/SameSite cookies, expire after 12 hours,
and are invalidated when the login changes, the port changes, or Remote stops.
The login protects music listings, playlists, lyrics, artwork and audio. Login attempts
are rate limited. Only indexed audio and recognized artwork are served; the
server does not expose directory browsing, local paths or settings JSON.

Remote starts **off**. When enabled it listens on all IPv4 interfaces using HTTP
and is intended for a trusted network. With login disabled, anyone who can reach
the port can listen. For use beyond a trusted network, provide HTTPS through a
separate protected access setup; the built-in server does not provide TLS.
Changing ports closes the old listener. An occupied port shows an error in
Settings while desktop playback remains usable. Disable Remote and Apply, or
quit UbunTunes, to close the listener and active connections.

Dashboard includes local remote-visit and remote-stream counters. These count
page visits and audio requests starting at byte zero, rather than completed
listens or unique people. They follow **Record local usage statistics** and
**Reset counters**; no IP-address or per-visitor history is stored.

### Keyboard shortcuts

Bindings apply in the main player window. Ordinary typing remains available in
text fields; Space/Enter activate focused buttons. Help remains available from
the header even if its binding is disabled.

| Default | Action |
| --- | --- |
| Space | Play / pause |
| Ctrl+. | Stop |
| Ctrl+Right / Ctrl+Left | Next / previous |
| Alt+Right / Alt+Left | Seek forward / back 10 seconds |
| Ctrl+Up / Ctrl+Down | Raise / lower volume |
| Ctrl+M | Mute / restore volume |
| Ctrl+S / Ctrl+R | Toggle shuffle / cycle repeat mode |
| Ctrl+L / Ctrl+D | Like / star the playing song |
| Ctrl+N | New playlist |
| Ctrl+F | Focus search |
| Ctrl+1 / Ctrl+2 | Home / Library |
| Ctrl+3 / Ctrl+4 / Ctrl+5 | Liked / Starred / Up next |
| Ctrl+Alt+Left / Ctrl+Alt+Right | Go back / forward through browsing history |
| Ctrl+Shift+R | Open Library settings for a manual scan |
| Ctrl+, | Settings |
| Shift+? (usually Shift+/) | Open Help menu |
| F1  | Current keyboard shortcut guide |
| Ctrl+Q | Quit |
| Escape | Clear search and return to Library |

In **Settings → Shortcuts**, click a binding and press the desired keys.
Backspace clears a binding; Escape cancels recording. Apply validates conflicts
and saves. Restore defaults changes the draft until applied. An empty binding
disables an action. The Help guide follows saved changes, including JSON edits.

JSON uses GTK-style names such as `"<Control>f"`, `"<Alt>Right"`, and
`"<Shift>question"`. Missing bindings receive defaults; unknown keys are retained.

### Settings and storage

Locations honor `XDG_CONFIG_HOME`, `XDG_DATA_HOME`, and `XDG_CACHE_HOME`:

| Data | Default path |
| --- | --- |
| Preferences | `~/.config/ubuntunes/settings.json` |
| Relay publisher identity and daily budget | `~/.config/ubuntunes/relay-state.json` |
| Pending remote selections and scheduled batches | `~/.local/share/ubuntunes/relay-upload.sqlite3` |
| Library, playlists, queue, counters | `~/.local/share/ubuntunes/library.sqlite3` |
| Artwork/lyrics cache and rotating diagnostic log | `~/.cache/ubuntunes/` |

[settings.example.json](data/settings.example.json) lists supported options.
Settings retain unknown JSON keys and are validated and atomically saved with
owner-only permissions. `~` expands in folder paths; shell expressions and
commands are never evaluated.

Use Dashboard → Edit settings JSON or any text editor. Valid external changes
reload automatically. Invalid JSON is preserved and reported. Saves refuse to
overwrite a conflicting external edit. Use **Reload settings** before applying
a dialog draft if the file changed elsewhere; reloading discards that draft.

`watched_directories` is retained as the compatible JSON name for the folder
list; it does **not** enable watching. Retired `watch_enabled` and
`rescan_seconds` keys are removed when settings are saved. Window and pane sizes
are remembered. Online features start disabled; system appearance uses dark
unless the desktop explicitly requests light.

Launch, play, listening-time, and remote-visit/stream counters stay local. Disable recording or
reset the counters in Dashboard. Diagnostics rotate at 1 MiB with two backups;
logs can contain local filenames and error details.

### Artwork and lyrics

Embedded images are preferred, followed by case-insensitive cover/folder/front
JPG/PNG/JPEG files beside the audio. Lyrics use embedded tags and matching
`.lrc`/`.txt` sidecars, limited to 1 MiB. The reader removes LRC metadata headers
and timestamps for plain reading; synchronized highlighting is not implemented.

Optional artwork uses MusicBrainz and Cover Art Archive; optional lyrics use
LRCLIB. Enable them in Settings → Artwork & lyrics. Artwork needs a contact email
or URL; lyrics identify the app without requiring personal contact details.
API keys are not required. Endpoint URLs are
configurable. Local metadata stays preferred, and cached results remain usable
when lookup is disabled. The lyrics visibility switch hides the entire section.

Lyrics lookup tries the file's exact metadata, common album-version/remaster
label variations, and an album-independent request. If needed, a search fallback
checks the artist, title, recording version and duration before choosing a result.
Existing positive caches remain available; old exact-match misses do not block
the improved lookup. New misses are cached for one hour. Use **Retry lyrics for
current track** in the same Settings page to bypass caches immediately.

When no readable lyrics are available, the whole lyrics section collapses:
no heading, empty space, placeholder, or instrumental message. Automatic lookup
failures go to the diagnostic log and do not put messages in the player.

Only the playing song triggers lookup. Metadata, not audio or local paths, is
sent to providers. Artist/album matching can be imperfect; a tagged MusicBrainz
album ID improves matching. HTTPS requests run on workers, are serialized and
throttled, honor provider backoff, have size/time bounds, and discard stale
results after a track change. Provider failures do not stop playback. Live
provider access depends on network availability and provider policies.

Provider references: [MusicBrainz](https://musicbrainz.org/doc/MusicBrainz_API),
[Cover Art Archive](https://musicbrainz.org/doc/Cover_Art_Archive/API),
[LRCLIB](https://lrclib.net/docs).

### Backups and SQL export

Dashboard → Back up SQLite database creates a consistent backup including WAL
contents. Choose a file separate from the active database. To restore, close
all UbunTunes processes, move the current database and its `-wal`/`-shm`
sidecars aside, and put the backup at the database path.

SQLite is always the live database. The optional MySQL/MariaDB snapshot includes
all eight active application tables, including IDs, favorites, queue, shuffle
history, metadata corrections and local counters. It does not switch the desktop
player to a server. Import into an empty database:

```sh
mariadb -u your_user -p your_database < ubuntunes.sql
```

Exported data includes your local filenames. No server or MySQL Python module
is required to run UbunTunes.

### Python modules

| Module | Responsibility |
| --- | --- |
| `app.py` | Application lifecycle and settings-file reloads |
| `config.py` | JSON validation, XDG locations, and atomic/conflict-aware saving |
| `appearance.py` | Custom palette, typography scaling and theme defaults |
| `columns.py` | Stable song-column widths and order |
| `migration.py` | Non-destructive import of previous settings and SQLite profiles |
| `dialogs.py` | Shared monitor bounds, centering, and dialog lifecycle |
| `filechooser.py` | Owned GTK pickers, multiple-folder selection, and cancellation |
| `database.py` | Compatible SQLite schema, playlists, queue, stats, backups/export |
| `editions.py` | Stable release/folder identities, edition labels, and multi-disc ordering |
| `metadata.py`, `metadata_ui.py` | Persistent library corrections, bulk editing and optional atomic file-tag writes |
| `library.py` | Manual recursive indexing and silent GStreamer metadata discovery |
| `jobs.py` | Worker lifetime, cancellation, stale-result protection |
| `browser.py` | Continuous scroll pages, background collection reads, stale-result protection |
| `navigation.py` | Session back/forward history with filters and collection layouts |
| `player.py` | GStreamer transport and persistent queue logic |
| `shuffle.py` | Session exclusions and recent-play weighted real shuffle |
| `providers.py` | Optional HTTPS artwork/lyrics and caches |
| `lyrics.py` | Readable lyric text, metadata variants and conservative search matching |
| `mpris.py` | Desktop media control over D-Bus |
| `remote.py`, `remote_auth.py`, `remote_web/` | Optional HTTP music streaming, session login, and minimal browser player |
| `transcode.py` | On-demand FFmpeg MP3 copies, shared jobs, cancellation, and size/age cache cleanup |
| `relay.py`, `relay_store.py` | Headless relay API, owner dashboard, replicated catalog and oldest-first rolling uploads |
| `relay_database.py` | Separate catalog, transfer/usage state and import-staging SQLite files, with legacy migration |
| `relay_client.py`, `relay_transport.py`, `relay_protocol.py` | Outbound desktop sync, transfer budgets, HTTPS and catalog validation |
| `relay_sync.py` | Durable selected-song outbox, scheduled passes and local-time sync windows |
| `web_export.py` | Optional independently hostable static player |
| `gtk.py`, `theme.py` | Native widgets, accessibility, and themes |
| `ui.py`, `preferences.py`, `help.py` | Player, settings dashboard, and Help |
| `__main__.py` | Launching and read-only CLI utilities |

SQL values use bound parameters; workers open their own SQLite connections.
GTK widgets stay on the main thread. MPRIS supports transport, metadata, seek,
volume, shuffle/repeat, Raise, and Quit. It does not advertise URI opening or
tracklist editing. Audio playback uses the local files in your library.

</details>
