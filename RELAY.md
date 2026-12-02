# UbunTunes outbound relay

Use the relay when your desktop cannot accept incoming connections, including
behind carrier-grade NAT. The desktop makes outbound HTTPS requests to a Python
server on your chosen domain. Your phone connects to that server. One relay
instance serves one desktop profile; it is not a multi-account hosting platform.

The indexed catalog, album identities, playlists, favorites and desktop colors
replicate first. Browsers can search the entire catalog before audio is uploaded.
Selecting an uncached song queues a desktop upload. The server then prepares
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

Open **Settings → Remote → Outbound relay**:

1. Enter `https://music.example.com` as the **Relay API URL**.
2. Copy `upload_key` from the private server configuration into **Desktop upload
   key**. Keep the owner key on the server/operator side.
3. Enable **outbound relay**, review transfer limits and Apply.
4. Choose **Open relay web player**, then sign in with the listener credentials.

The direct **Remote web player** switch can stay off. Catalog synchronization,
reconnects, browser-demand uploads and server conversion work in the background.
Changes to existing indexed metadata/playlists replicate on the next catalog
refresh; open web players refresh browsing on their next 15-second connection
check. New music must first be added through the existing explicit library scan.

**Sync catalog now** requests an immediate metadata refresh. **Sync all tracks
now** starts a one-time background audio sync. **Keep all tracks synced** also
sends future additions automatically. Both full-sync options honor the same
limits, and requested playback takes priority over queued background transfers.
Disabling persistent full sync pauses its queued background work; transfers
already underway may finish. Disable the relay to stop all desktop transfers.

| Desktop control | Default | Meaning |
| --- | --- | --- |
| Parallel uploads | 1 | Up to 3, also restricted by server slots |
| Combined upload rate | 1,024 KiB/s | Shared across transfers; 0 means unlimited |
| Daily upload budget | 1,024 MiB | Audio, artwork and lyric payloads; 0 means unlimited |
| Maximum single audio upload | 128 MiB | Also restricted by the server file/storage limits |
| Catalog refresh | 60 seconds | 15–3,600 seconds; heartbeat/upload checks run separately |

The daily budget reserves a whole file before uploading it and refunds unsent
bytes after interruption. It persists across application restarts and resets at
midnight **UTC**. An already reserved transfer may finish after that boundary.
Catalog/control requests do not count toward this payload budget. Server network
traffic can be larger because listeners download audio independently. Limited or
unavailable files retain their catalog entries and are retried later.

## Host the web player independently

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

In desktop Settings → Remote, set **Separate web-player URL** to that page. The
Open button includes the selected API URL automatically. Browser users can also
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

FFmpeg runs **on the remote server**, after an original arrives; the desktop does
not pre-convert uploads. The first playback waits for the upload and a complete
MP3 copy. Subsequent requests reuse that copy, which can remain playable even if
the original cache entry was evicted or the desktop is offline. Conversion is
lossy 192 kbit/s MP3; Automatic/Original modes are available for supported native
formats. Original mode cannot play a file the browser cannot decode. Covers and
lyrics are requested separately, with existing online-lyrics consent respected.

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
A different profile cannot silently replace the bound catalog. To use a new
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
  the desktop retries limit failures periodically. Turn off Keep all tracks synced
  before clearing if you do not want those copies uploaded again.

This checkout supplies the server and static player. A domain, hosting, TLS and
running service must be provided by the operator; no public UbunTunes service is
automatically provisioned.
