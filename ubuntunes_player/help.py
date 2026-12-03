"""Accessible help and a guide reflecting saved shortcut bindings."""
from .gtk import Gtk, button, clear, margin, no_tooltips, scrolled, text_label
from .shortcuts import ACTIONS, label
from .dialogs import center_dialog

GUIDE = (
    ("Add your music", "Open Settings → Library, add folders, then click Scan library now. Apply only saves preferences. Adding files, launching the player, and editing settings never start scans. A running scan can be cancelled; completed work is kept."),
    ("Find something to play", "Browse Artists, Albums, or Songs, and use the search field to narrow the current view. The back/forward buttons at the top left return to previous views, collections, filters, and layouts without changing playback. Their default shortcuts are Ctrl+Alt+Left/Right. Collections continue loading as you scroll. Click artist or album names in song rows or the details pane to navigate directly. The floating player artist opens the artist, and its track title opens the exact album edition containing the song. Artist names below album covers are clickable too. Names stay plain without underlines. These links clear the search filter. Double-click a song to play its collection from that song. Browsing does not replace the queue."),
    ("Organize your collection", "Use + beside Playlists to create a mix. Right-click tracks to like, star, add to playlists or queue, copy a path or file URL, show in folder, or open the artist or album. Right-click playlists to rename or delete them. In Up next, the track menu can reorder and remove items. Shift+F10 opens the selected song's menu."),
    ("Album editions", "Albums with the same title keep their own editions, identified by a tagged release ID or their album folder. Cards show edition, year, format, and the complete song count. Album-artist tags keep guest performers together. CD1/CD2 and Disc 1/Disc 2 folders stay one album and play in disc order. Album links, Play, Add to queue, and browsing history keep the selected edition. Existing indexed music needs no rescan for this grouping."),
    ("Playback controls", "The floating bar includes play/pause, previous/next, position, and volume. In Real shuffle, Previous retraces songs actually played, including skipped tracks, even after three seconds. Next retraces that history forward before choosing a fresh song. Removed or unavailable tracks are skipped. Real shuffle avoids automatic repeats until the queue is exhausted, remembers a configurable number of recent plays across launches (default 100), and keeps exclusions when settings or the queue change. Enter a recent-song memory count from 1 to 10,000 in Settings → Playback. Apply changes the count without resetting the current round. View or clear the saved log there. Clearing it also clears playback navigation history. With shuffle on, either repeat mode starts complete new rounds after exhaustion. Hover over More for shuffle, repeat, stop, and queue; click More to keep it open. Escape or an outside click dismisses it. Settings can place controls at the top or bottom and keep extra controls inline."),
    ("Edit track metadata", "Right-click one or more songs and choose Edit metadata, or use the button in File details. Correct title, artist, album artist, album, genre, year, track/disc numbers, release ID, or lyrics. For bulk edits, check Set only beside the fields to change. Library corrections update search and grouping immediately and survive rescans; Reset library edits restores the latest indexed source tags. Optional Also write tags saves to supported audio files through Mutagen, preserving audio and other tags. Its default is in Settings → Library. Correct or clear an incorrect release ID when assigning a song to another album."),
    ("Colors, fonts, and columns", "Settings → Appearance includes custom background, surface, text, secondary text and accent colors, plus a font family chooser and point size. Empty colors follow the theme. Apply saves the draft; Reset custom colors and font restores defaults. Resize song columns by dragging edges, or drag headers to reorder them. Their layout saves automatically across browsing and restarts. Wide layouts scroll horizontally. Reset song column layout restores defaults when you Apply."),
    ("Artwork, metadata, and lyrics", "The right column shows the playing file's artwork and audio details. All file tags opens indexed metadata. Embedded images and cover/folder/front images are preferred. Lyrics use embedded tags and matching .lrc/.txt files; The reading view removes LRC headers and timestamps. When no lyrics are available, the entire lyrics section stays hidden. Optional online services are configured in Settings and start disabled. Lyrics use exact metadata, version-label fallbacks and checked search matching; Retry lyrics for current track bypasses cached misses. Artwork requires a contact address, while lyrics do not. Lookup errors stay out of the player."),
    ("Keyboard and accessibility", "Shift+? opens the Help menu and F1 opens this guide by default. Configure bindings in Settings → Shortcuts; select a binding, press keys, then Apply. Backspace disables a binding; Escape cancels capture. Text inputs retain ordinary typing, and focused buttons retain Space/Enter activation. Hover tooltips are disabled; controls have accessible names."),
    ("Settings and backups", "The Dashboard contains local usage counters, JSON editing, SQLite backup, and SQL snapshot export. External valid JSON edits reload automatically. Invalid edits are preserved and reported. A conflicting save is refused; reload settings to review external changes. Usage statistics stay on this computer."),
    ("Remote web player", "Open Settings → Remote, enable the web player, choose a port and Apply. Open web player launches it locally; open a listed network address on another device to stream there. The browser follows your desktop colors and font, with search, existing playlists, artist/album links, transport, seek and volume. Shuffle covers the full collection without repeats until its round finishes. Repeat cycles Off, All and One; both choices are remembered in the browser. Lyrics opens a centered scrolling popup when lyrics are available; close it with × or Escape. Missing lyrics stay hidden. Browser playback is independent of desktop playback. Optionally require a username and password; leave the password empty on later edits to keep it. Changing the login signs out browser sessions. UbunTunes and the music drive must stay available. Settings → Remote includes Automatic, Compatible MP3 and Original audio modes. Install FFmpeg for on-demand compatible MP3 copies; originals stay untouched. Set the cache size and unused-days expiry there, inspect usage or clear generated copies. Phone media controls receive the track title, artist/band, album and artwork where supported, and the browser title follows Artist - Title. The server uses HTTP for a trusted network. Disable Remote and Apply, or quit UbunTunes, to close it."),
    ("Remote library sync", "Deploy the Python relay on your HTTPS server and enter its Remote server URL and desktop upload key in Settings → Remote. Enable remote library sync and Apply. Right-click any song or multi-song selection → Sync to remote server; selections, indexed artwork and local lyrics queue immediately, survive network failures/restarts and respect your upload limits. Open remote web player goes directly to the server’s own UbunTunes web UI with your colors, playlists, shuffle/repeat, lyrics popup and phone media controls. Choose whole-library automatic sync, Automatically sync Liked tracks, or Automatically sync Starred tracks in Remote settings. Favorites switches work independently; both together upload either kind once and use the same schedule and limits. New marks are picked up automatically; removing marks keeps existing remote copies. Set a daily local-time start/end window, including overnight, and an automatic batch interval to spread uploads over time. Equal times allow all day; zero interval allows continuous batches. Manual selections and web playback requests work outside that schedule while sharing its daily quota, speed and maximum file size. Queue whole library sync starts a persistent one-time pass; Pause library sync pauses background work. Convert non-MP3 tracks to 192 kbps MP3 before upload uses FFmpeg on this desktop. Existing MP3 files are unchanged, and temporary upload copies are deleted after success, error or cancellation. Your originals stay untouched; limits count the uploaded copy. Update the relay to receive these MP3 copies without another encode. Seamless web playback prepares 1–5 upcoming songs (default 2). The web Real Shuffle reserves its actual next choices, asks the desktop to upload them early and buffers the next song. Temporary conversion copies and abandoned preload buffers are released. Browser/network conditions can still affect transitions. Protected web players offer Change password with current/new/confirmation fields; changing it signs out sessions, and the option stays hidden when login is disabled. The daily quota resets at midnight UTC. Uncached songs need the desktop and drive available; cached songs can play while they are offline. The remote /admin.html dashboard manages storage, conversion cache and listener credentials using its separate owner key. The relay includes its own player; separate static hosting is optional. See RELAY.md for setup and service/proxy examples."),
    ("Missing files or unsupported audio", "A manual scan marks missing files unavailable and keeps favorites and playlist membership. After mounting the disk at its saved path, Play checks the file again even if it was marked unavailable earlier. This works in Real Shuffle too. A manual scan clears old playback failures and discovers new files. Settings → Library → Check folder access reports the configured paths without scanning songs. If a file manager can see a drive but the player cannot, restart the player after mounting it. Check read permissions for inaccessible files, and install the appropriate GStreamer plugins for unsupported formats. Scans leave audio files untouched. The metadata editor writes file tags only when you select Also write tags."),
)


class Help(Gtk.Dialog):
    def __init__(self, window):
        super().__init__(title="UbunTunes help", transient_for=window, use_header_bar=True)
        # Gtk.Dialog.window is a native struct field, not an application reference.
        self.player_window = window
        self.set_default_size(730, 680)
        self.notebook = Gtk.Notebook()
        self.get_content_area().pack_start(self.notebook, True, True, 0)
        page = margin(Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=16), 24)
        page.pack_start(text_label("Keyboard shortcuts", "title"), False, False, 0)
        page.pack_start(text_label("Current saved bindings · active in the player window", "muted"), False, False, 0)
        page.pack_start(button(text="Configure shortcuts…", action=lambda: window.open_settings("Shortcuts")), False, False, 0)
        self.bindings = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        page.pack_start(self.bindings, False, False, 0)
        self.notebook.append_page(scrolled(page), Gtk.Label(label="Keyboard shortcuts"))
        using = margin(Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=16), 24)
        for title, text in GUIDE:
            using.pack_start(text_label(title, "subtitle"), False, False, 0)
            body = text_label(text, wrap=True)
            body.set_max_width_chars(68)
            using.pack_start(body, False, False, 0)
        self.notebook.append_page(scrolled(using), Gtk.Label(label="Using UbunTunes"))
        self.connect("destroy", self._destroy)
        self.connect("key-press-event", lambda w, e: (self.destroy() or True) if e.keyval == 65307 else False)
        self.update_bindings()
        no_tooltips(self)
        center_dialog(self, window)
        self.show_all()

    def update_bindings(self):
        clear(self.bindings)
        section = ""
        for action in ACTIONS:
            if action.section != section:
                section = action.section
                self.bindings.pack_start(text_label(section.upper(), "eyebrow"), False, False, 8)
            line = Gtk.Box(spacing=24)
            line.pack_start(text_label(action.label), True, True, 0)
            line.pack_end(text_label(label(self.player_window.app.settings.data["shortcuts"][action.id]), "muted"), False, False, 0)
            self.bindings.pack_start(line, False, False, 0)
        no_tooltips(self.bindings)
        self.bindings.show_all()

    def _destroy(self, *_):
        if self.player_window.help_dialog is self:
            self.player_window.help_dialog = None
