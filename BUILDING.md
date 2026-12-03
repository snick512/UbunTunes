# Running and installing the Python player

UbunTunes is written in Python. **There is no C compilation step.** Python 3.10 or
newer and system GTK 3 / GStreamer bindings are required. Use your distribution's
Python so it can find its packaged PyGObject bindings.

## Debian / Ubuntu

```sh
sudo apt update
sudo apt install python3 python3-gi python3-gst-1.0 \
  gir1.2-gtk-3.0 gir1.2-gstreamer-1.0 \
  gstreamer1.0-plugins-base gstreamer1.0-plugins-good
```

For additional formats, install available codec packages:

```sh
sudo apt install gstreamer1.0-plugins-bad gstreamer1.0-plugins-ugly gstreamer1.0-libav
```

## Fedora

```sh
sudo dnf install python3 python3-gobject gtk3 gstreamer1 \
  gstreamer1-plugins-base gstreamer1-plugins-good
```

Additional codecs depend on the repositories enabled on your distribution.

## Arch Linux

```sh
sudo pacman -S python python-gobject gtk3 gstreamer \
  gst-plugins-base gst-plugins-good gst-libav
```

Optional format support can require `gst-plugins-bad` and `gst-plugins-ugly`.

## Run from this directory

Close an older running copy before launching UbunTunes.

```sh
python3 -m ubuntunes_player --check-deps
./ubuntunes
```

Alternatively:

```sh
python3 -m ubuntunes_player
```

GTK chooses the desktop backend. To explicitly select Wayland:

```sh
GDK_BACKEND=wayland ./ubuntunes
```

A working Wayland desktop and audio service are required for actual playback.
The dependency check does not open a window or audio device. `--version`,
`--help`, and `--print-paths` do not require GTK or a display.

On first launch, use **Settings → Library → Add folder → Scan library now**.
Apply only saves settings. On first launch, UbunTunes imports missing settings
and the SQLite library from the old `neon-music` XDG locations. Existing
UbunTunes profiles take precedence. The original files and audio are preserved;
see README.md for the new storage paths and migration behavior.

## Optional audio-tag writing

Library metadata editing works with the standard dependencies above. To enable
the editor's **Also write tags to the audio files** option, install Mutagen using
your distribution's package:

```sh
# Debian / Ubuntu
sudo apt install python3-mutagen

# Fedora
sudo dnf install python3-mutagen

# Arch Linux
sudo pacman -S python-mutagen
```

The optional Python packaging extra is `.[tags]` when installing in a virtual
environment with system GI bindings. No audio transcoder or compiler is needed
for tag writing. Library corrections remain available without this package.
See the [Mutagen documentation](https://mutagen.readthedocs.io/en/latest/) for
the underlying tag library.

## Optional remote audio conversion

The web player can serve original audio with just the normal player dependencies.
To convert formats that a browser cannot decode, install FFmpeg with the
`libmp3lame` encoder on the UbunTunes computer:

```sh
# Debian / Ubuntu
sudo apt install ffmpeg

# Fedora (package/repository availability depends on your enabled repositories)
sudo dnf install ffmpeg

# Arch Linux
sudo pacman -S ffmpeg
```

Check the encoder with `ffmpeg -hide_banner -h encoder=libmp3lame`. Restart
UbunTunes after installation, or Apply Settings → Remote to detect it. Choose
Automatic, Compatible MP3, or Original audio there, and set the converted cache
size/expiry or clear it. No Node.js, HLS JavaScript library, FFprobe runtime
dependency, or external web server is needed. Tests use FFprobe to verify
generated codec, duration, channels and sample rate when available. Originals
are preserved; only requested tracks are converted.

References: [FFmpeg documentation](https://ffmpeg.org/ffmpeg.html),
[MP3 encoder options](https://ffmpeg.org/ffmpeg-codecs.html#libmp3lame).

## Headless relay and independent web hosting

The remote relay runs with **Python 3.10+ and optional FFmpeg**. It does not need
GTK/GStreamer or extra Python packages. Run it on a remote host with HTTPS access;
the desktop connects out to it and does not need an open incoming port:

```sh
python3 -m ubuntunes_player.relay --init --config /private/path/relay.json \
  --public-url https://music.example.com
python3 -m ubuntunes_player.relay --config /private/path/relay.json
```

The installed `ubuntunes-relay` launcher supports the same arguments. The relay
already hosts its own UbunTunes web player at its public URL. Connect it in
Settings → Remote, then right-click desktop songs → Sync to remote server.
Configure daily time windows, batch intervals, quota and upload limits there for
gradual library uploads. Upgrade the remote package alongside the desktop for
manual-queue API support.

Settings → Remote can also convert non-MP3 uploads to **192 kbps MP3** before
sending them. That option needs FFmpeg with `libmp3lame` on the desktop; the
relay then serves those MP3 uploads directly. Temporary upload copies are
deleted after every attempt. The desktop's originals and web-playback cache
are preserved. Upgrade both desktop and relay for this upload format support.

For an optional separate static host, export the browser player:

```sh
python3 -m ubuntunes_player.web_export --output build/web-player \
  --api-url https://music.example.com
```

Python packaging also installs `ubuntunes-export-web`; `make export-web` exports
with a same-server default. Configure the static host's exact origin in the relay
admin page, then connect the desktop under Settings → Remote. See
[RELAY.md](RELAY.md) for credentials, service/proxy examples and all limits.

## Optional local installation

Remote web playback uses Python's standard library and the bundled HTML/CSS/JS.
No PHP, Node.js, npm packages, extra Python packages, or separate web server are
required. Enable it and configure its port/login in Settings → Remote. The
installer and Python package include its browser assets. See README.md for
network access and browser audio-format limitations.

Make is optional for running. To install a launcher, Python modules, desktop
entry, and icon for your account:

```sh
make install PREFIX="$HOME/.local"
```

Ensure `~/.local/bin` is in `PATH`, then run `ubuntunes` or use the application
launcher. You can install without make using:

```sh
python3 scripts/install.py --prefix "$HOME/.local"
```

This installs the Python source, desktop/relay launchers, desktop entry, and UbunTunes icon.
It compiles no native program and installs no system-wide packages. When
upgrading in the same prefix, it removes the old Neon Music launcher, desktop
entry, icon, application modules, and bundled downloader while preserving
profile databases and music. For a system installation, use an appropriate writable
prefix and privileges yourself. `DESTDIR` supports packaging/staging.

```sh
make uninstall PREFIX="$HOME/.local"
```

Uninstall removes application code, launcher, and icon; user settings, music,
and database remain.

`make` checks dependencies and creates the optional `build/ubuntunes` Python
launcher. Running directly from the checkout is sufficient; no compilation is
required. Reinstall an existing standalone installation after source changes.

## Development checks

```sh
make check
make check-ui
```

The first command checks Python syntax and runs core/native integration tests
using temporary settings/databases and a silent audio sink. No live user data
is scanned. FFmpeg, when installed, enables the tagged FLAC discovery test.

The second command needs display access and opens an isolated test window. If
there is no usable graphical session it reports that UI testing could not run.
See [TESTING.md](TESTING.md) for coverage and manual acceptance steps.

If you use a virtual environment, create it with `python3 -m venv
--system-site-packages .venv` so system GI bindings remain visible. Installing
PyGObject from pip is not needed. The optional `pyproject.toml` entry point is
provided for Python packaging; desktop/icon installation is handled by the
installer above.
