# UbunTunes remote library sync

Use the relay when your desktop cannot accept incoming connections, including
behind carrier-grade NAT. The desktop makes outbound HTTPS requests to a Python
server on your chosen domain. That server hosts its **own web player** at its
root URL, using the same HTML/CSS/JavaScript player as desktop Remote: your colors,
library, playlists, shuffle/repeat, lyrics popup, artwork and phone media controls.
One relay instance serves one desktop profile.

The indexed catalog, album identities, playlists, favorites and desktop colors
replicate first. Browsers can search the entire catalog before audio is uploaded.
Right-click songs on the desktop to sync them immediately, or schedule library
uploads over time. Selecting an uncached song in the web player can also request
a desktop upload. The server then prepares
compatible audio and serves it to the browser, including byte-range seeking.
Cached audio plays without the desktop; uncached songs need UbunTunes open and
the source drive connected. Interrupted connections reconnect automatically.

## Start the remote server

On the **remote machine**, copy `ubuntunes_player/` from this checkout and use
Python 3.10 or newer. GTK, GStreamer, Node.js and third-party Python packages are
not needed by the relay. Install FFmpeg with `libmp3lame` for browser conversion:

```sh
sudo apt install python3 ffmpeg
python3 -m ubuntunes_player.relay --init \
  --config /path/to/private/relay.json \
  --public-url https://music.example.com
python3 -m ubuntunes_player.relay --config /path/to/private/relay.json
```

Initialization prompts for the browser password and creates an owner-only JSON
configuration. The initial browser username is `listener`. The private file also
contains two different random credentials:

| Credential | Used by |
| --- | --- |
| `upload_key` | Desktop Settings → Remote; publishes metadata and files |
| `admin_key` | The relay's `/admin.html` dashboard; manages limits and cache |
| Listener username/password | Browser music player; read-only library and playback |

The relay listens on `127.0.0.1:8770` by default. Put it behind a reverse proxy
with a valid HTTPS certificate for `music.example.com`. The **remote server**
needs a reachable HTTPS endpoint; the **desktop** needs only outbound HTTPS.
Non-loopback desktop uploads require HTTPS. Plain HTTP loopback URLs are supported
for development. Use the final API URL directly; upload credentials are never
forwarded through redirects.

Examples are in [deploy/ubuntunes-relay.service](deploy/ubuntunes-relay.service)
and [deploy/nginx-relay.conf](deploy/nginx-relay.conf). They assume the package
is in `/opt/ubuntunes`, a dedicated `ubuntunes` service account, and a private
configuration at `/var/lib/ubuntunes-relay/relay.json`. Create the account/data
directory, initialize the configuration as that account, install a certificate,
and replace the example domain/certificate paths before enabling the service.
The service must own its data directory and config file. Keep both outside
public/static web roots. The Python listener itself does not terminate TLS.

## Connect the desktop once

Open **Settings → Remote → Remote library sync**:

1. Enter `https://music.example.com` as the **Remote server URL**.
2. Copy `upload_key` from the private server configuration into **Desktop upload
   key**. Keep the owner key on the server/operator side.
3. Enable **remote library sync**, review the daily quota and upload limits, and Apply.
4. Choose **Open remote web player**, then sign in with the listener credentials.

The Open button goes straight to `https://music.example.com/`. A second web host,
static export, API selection or CORS configuration is not needed for this setup.
Upgrade the desktop and remote Python package together to use manual sync.

The direct **Remote web player** switch can stay off. Catalog synchronization,
reconnects, browser-demand uploads and server conversion work in the background.
Changes to existing indexed metadata/playlists replicate on the next catalog
refresh; open web players refresh browsing on their next 15-second connection
check. New music must first be added through the existing explicit library scan.

## Sync selected songs at any time

In the desktop song list, right-click a song and choose **Sync to remote server**.
For multiple songs, select them with Ctrl/Shift, then use the same action. It is
also available from the keyboard context menu (Menu or Shift+F10).

Selections queue immediately, even outside the automatic sync window. They
include the original audio, indexed artwork and local lyrics when present. The
existing catalog supplies titles, artists, albums and playlists. Already uploaded
copies are reused. Pending selections survive network failures and desktop
restarts in a private SQLite outbox, scoped to the selected server. Once accepted,
the remote server keeps the request until the desktop uploads it successfully.
Changing servers does not send the old server's pending selections to the new one.

The daily quota, upload speed, file-size and server storage limits still apply to
manual uploads. A deferred selection retries automatically when allowed; choosing
Sync again requests an immediate retry without bypassing those limits. The
desktop status confirms how many songs were queued. Settings shows connection
status, current transfers and today's reserved/sent upload usage.

## Space-saving MP3 uploads

In Settings → Remote, enable **Convert non-MP3 tracks to 192 kbps MP3 before
upload** to prepare compatible copies on the desktop before sending audio. The
option starts off. It applies to manual selections, scheduled/full-library sync,
Liked/Starred sync and browser-requested uploads. Existing MP3 files, including
those at other bitrates, are sent unchanged.

Install FFmpeg with `libmp3lame` on the **desktop**, and update the remote Python
package with the desktop. Each non-MP3 upload uses a temporary 192 kbit/s,
44.1 kHz stereo MP3. The temporary copy is removed after the upload attempt,
including successful uploads, connection failures, encoding errors and
cancellation. No persistent upload-conversion cache is kept. Desktop originals,
metadata edits and the independent web-playback cache are preserved.

The daily quota, speed cap and maximum single upload apply to the converted
bytes, so a large original can fit within a smaller upload limit. A copy that
exceeds that limit is discarded without being sent. If conversion is unavailable
or fails, the desktop reports the problem and retries later; it does not send
the original instead. MP3 conversion is lossy, and an already compressed source
may not become smaller at 192 kbit/s.

The relay stores the uploaded copy as MP3 and serves it directly, including
seeking, without creating another converted copy or requiring its own FFmpeg
for that track. Titles, artists, album editions, artwork and lyrics still use
the replicated catalog. Existing remote copies are reused; enabling/disabling
this option applies to future uploads. To replace older remote originals, clear
their uploaded copies from the relay dashboard and sync again within your limits.

## Schedule library uploads over time

Enable **Sync the library automatically, including new tracks** to copy the
library gradually and keep future indexed additions synced. Alternatively,
**Queue whole library sync** requests one complete pass; that request persists
across desktop restarts and ends when all audio copies are present remotely.

To sync favorites automatically, enable **Automatically sync Liked tracks**,
**Automatically sync Starred tracks**, or both in Settings → Remote. Each switch
starts off. Leave whole-library sync off to limit automatic uploads to the chosen
favorites. Enabling both includes songs with either mark, and a song marked both
ways uploads once. Whole-library sync and a queued whole-library pass still
include all songs.

Existing favorites are picked up when enabled, and new Like/Star changes wake
catalog synchronization automatically. Favorites use the same daily window,
batch interval, daily quota, upload speed, file-size and server storage limits.
Disabling a switch or removing the last qualifying mark stops its queued
automatic uploads after the catalog refresh; transfers already underway may
finish. Existing remote copies remain available. Manual selections and playback
requests continue to work. Upgrade the remote server with the desktop for these
options; an older relay reports that it needs an update.

Set **Use a daily time window for library sync**, then enter local 24-hour start
and end times. `22:00`–`06:00` permits overnight syncing. The start is included
and the end excluded; equal times allow all day. Turn the window off for any time.
The window uses the desktop's local clock, including its daylight-saving changes.

Set **Automatic batch interval** to space the starts of background batches, such
as one batch every 30 minutes. A batch uses the configured free upload slots;
**0** allows continuous background uploading. The next-batch time survives
restarts. Changing the schedule applies the new choices immediately. Combine
this interval and window with a daily quota to spread a larger library across
several days; there is no guaranteed completion date when limits or availability
prevent uploads.

Manual selections and web playback requests take priority and work outside the
window and interval. Catalog updates and reconnects continue at all times.
Transfers already underway may finish after the window closes. Disable automatic
sync to pause its queued background work. A one-time whole-library pass also
uses the window/interval; **Pause library sync** pauses that pass, whole-library
sync and both favorites switches together. Disable remote library sync to stop
all desktop transfers.

**Sync catalog now** requests only an immediate metadata refresh. New files still
require the existing explicit desktop library scan before they can sync.

| Desktop control | Default | Meaning |
| --- | --- | --- |
| Parallel uploads | 1 | Up to 3, also restricted by server slots |
| Combined upload rate | 1,024 KiB/s | Shared across transfers; 0 means unlimited |
| Daily upload quota | 1,024 MiB | Audio, artwork and lyric payloads; 0 means unlimited |
| Maximum single audio upload | 128 MiB | Also restricted by the server file/storage limits |
| Convert non-MP3 before upload | Off | Temporary 192 kbit/s MP3 on the desktop; existing MP3 unchanged |
| Daily sync window | Off | Applies to background library sync; local HH:MM |
| Automatic batch interval | 0 minutes | Continuous by default; up to 1,440 minutes between batch starts |
| Catalog refresh | 60 seconds | 15–3,600 seconds; heartbeat/upload checks run separately |

The daily budget reserves a whole file before uploading it and refunds unsent
bytes after interruption. It persists across application restarts and resets at
midnight **UTC**. An already reserved transfer may finish after that boundary.
Catalog/control requests do not count toward this payload budget. Server network
traffic can be larger because listeners download audio independently. Limited or
unavailable files retain their catalog entries and are retried later.

## Optional independent web hosting

The remote server already serves its own player; this is an advanced alternative.

Export only public browser assets:

```sh
python3 -m ubuntunes_player.web_export \
  --output build/web-player \
  --api-url https://music.example.com
```

Upload the contents of `build/web-player/` to any static HTTPS host, for example
`https://player.example.com`. Relative asset links also support a subdirectory.
The export contains no desktop profile, catalog, Python code or private keys.
`make export-web` exports with a same-server API default.

In the relay's **admin dashboard**, add the exact browser origin
`https://player.example.com` to **Allowed web origins** (one per line). An origin
is only scheme, hostname and optional port, without a path; wildcards are not
accepted. You can also supply `--web-origin https://player.example.com` during
initialization. The backend handles CORS and authentication; the static host needs
no database or special server code.

Visit the exported page directly. Browser users can
choose **Connection**, enter another API URL, and sign into that server. A public
`?api=https%3A%2F%2Fmusic.example.com` page parameter overrides the default, and
`client-config.js` supplies a deployment default. API URLs must omit credentials,
query strings and fragments. An HTTPS page requires an HTTPS API.

Leave the API field blank to use `/api` on the page's own server. The same static
player can connect to an accessible desktop API instead: set its public URL and
the independent player's allowed origin under the desktop's Remote settings.
For local development an HTTP page can reach a desktop LAN HTTP URL; a publicly
hosted HTTPS player needs an HTTPS reverse proxy to that desktop API.

## Server dashboard and storage

Open `https://music.example.com/admin.html`, or the exported `admin.html`, and
enter the separate `admin_key`. The dashboard configures uploaded-media storage,
unused-days expiry, maximum file size, upload slots, catalog limits, stream wait,
converted cache size/expiry, audio mode, allowed origins and listener login. It
also displays usage/catalog/upload counts and can clear idle uploaded copies or
generated audio. The owner key is kept in page memory and is not saved in browser
storage. Changing listener credentials revokes existing listener sessions.

| Server setting | Default |
| --- | --- |
| Uploaded originals/artwork | 10,240 MiB; no age expiry |
| Maximum audio upload | 128 MiB |
| Concurrent uploads | 2 |
| Catalog | 250,000 tracks; 128 MiB of catalog records |
| Lyrics storage | 128 MiB, controlled by the catalog size setting |
| Browser wait per uncached request | 180 seconds, then automatic browser retry |
| Audio mode | Compatible MP3, generated on request |
| Converted cache | 1,024 MiB; expire after 30 unused days |

Source and converted caches have separate limits. Requested audio can evict the
least recently used idle originals/artwork. Full-library sync stops admitting
new copies when storage is full, preserving previously uploaded copies; increase
storage or clear copies to continue. Full sync does not make finite storage
unlimited. The catalog stays complete after eviction. Active streams/conversions
pin their files, and conversions are shared and limited to two workers. Restart
cleanup removes abandoned upload parts; normal maintenance prunes expired copies.

When desktop MP3 uploads are disabled, FFmpeg runs **on the remote server** after
an original arrives. The first compatible playback waits for the upload and a
complete MP3 copy. Subsequent requests reuse that copy, which can remain playable even if
the original cache entry was evicted or the desktop is offline. Conversion is
lossy 192 kbit/s MP3; Automatic/Original modes are available for supported native
formats. Original mode cannot play a file the browser cannot decode. Covers and
lyrics are requested separately, with existing online-lyrics consent respected.
Already-MP3 uploads are served directly in either playback mode.

Listener logins use short-lived sessions stored in tab session storage and
memory. Cross-origin API calls use explicit bearer credentials, without relying
on third-party cookies. Audio/artwork URLs carry a separate media-only grant;
it cannot read catalog/admin/upload APIs and is revoked with its parent session.
Avoid logging those URL query strings; the proxy example disables access logs.
Static hosts must allow connections/media to the chosen API in any CSP they add.

The server's SQLite catalog, queues and usage counters live in `data_dir` alongside
managed media/cache folders. The JSON configuration remains the authority for
settings; bind/public URL and key rotation require a server restart. Back up the
private config and data directory while stopped (or use a consistent SQLite
backup). On the desktop, preserve `relay-state.json` beside `settings.json` along
with the library database: it contains the stable publisher identity and budget.
Also preserve `relay-upload.sqlite3` beside the desktop library database: it holds
pending selections and the next scheduled batch/one-time pass. A different profile
cannot silently replace the bound catalog. To use a new
profile, provision a separate empty relay/data directory and new credentials.

## Troubleshooting

- **Catalog visible, song waiting:** keep the desktop and source drive available;
  inspect relay status in Settings for size/daily limits. The browser retries a
  queued/offline upload automatically, including deferred upload errors. Tap Play
  to retry a conversion error or restore browser audio permission.
- **Cannot reach the API:** check its final HTTPS URL, certificate and proxy, then
  the exact web origin. The desktop retries connection failures automatically.
- **File changed:** scan its source on the desktop so the next catalog revision
  matches the uploaded bytes. Local paths are never included in the public catalog.
- **Missing compatible audio:** install FFmpeg with `libmp3lame` on the relay and
  restart it or save its audio settings to redetect the encoder.
- **Large/slow upload fails at the proxy:** align its body limit with the server
  maximum and allow long request/read timeouts; disable upload request buffering.
- **Storage full during full sync:** increase the source cap or clear idle copies;
  the desktop retries limit failures periodically. Use Pause library sync before
  clearing if you do not want background sync to upload those copies again.

This checkout supplies the server and static player. A domain, hosting, TLS and
running service must be provided by the operator; no public UbunTunes service is
automatically provisioned.
