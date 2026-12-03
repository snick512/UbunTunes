# UbunTunes style guide

UbunTunes puts music selection and uninterrupted listening first. Desktop,
browser and relay administration should feel like parts of the same product:
quiet surfaces, clear controls, honest status and user-controlled appearance.

This guide covers visual design, interaction, interface writing and code
conventions. The implementation sources linked below define current values.

## Product identity

- Use **UbunTunes** with this capitalization. Use **Real Shuffle** for the feature
  name and preserve existing labels when referring to specific controls.
- The product line is **Real Shuffle. Real play. Your entire music library.**
- Use the supplied [application icon](data/io.github.ubuntunes.Player.svg). Its
  orange/purple artwork is a brand asset; the interface accent is configurable.
- Keep primary playback actions close to the current track. Put configuration
  in Settings or the relay administration dashboard.
- Make library exploration independent of playback. Browsing, searching or
  opening an artist/album must preserve the active listening queue.

## Color system

The default theme is **Dark**, with a **black background** and **pink accent**.
Light and Follow system remain selectable. Explicit saved color choices take
precedence over theme defaults.

Use [appearance.py](ubuntunes_player/appearance.py) for palette computation,
[theme.py](ubuntunes_player/theme.py) for native styling and
[remote.css](ubuntunes_player/remote_web/remote.css) for browser styling. The web
player receives the desktop palette from the API; its CSS defaults match the
default desktop palette.

| Role | Palette key | Browser variable | Dark default | Light default |
| --- | --- | --- | --- | --- |
| Main background | `bg` | `--bg` | `#000000` | `#f7f8fa` |
| Panel / secondary surface | `panel` | `--panel` | `#15191e` | `#f0f2f5` |
| Raised controls / surfaces | `raised` | `--raised` | `#1e242c` | `#ffffff` |
| Primary text | `ink` | `--ink` | `#edf2f5` | `#202832` |
| Secondary text | `muted` | `--muted` | `#8e9aa8` | `#687482` |
| Dividers / subtle borders | `line` | `--line` | `#29323c` | `#e2e7ed` |
| Default pink accent | `accent` | `--accent` | `#f69bce` | `#a83278` |

All supported accent presets have dark/light variants:

| Preset | Dark | Light |
| --- | --- | --- |
| Green | `#85edaf` | `#157541` |
| Purple | `#c3a0ff` | `#7540bf` |
| Blue | `#86b6ff` | `#245cba` |
| Pink | `#f69bce` | `#a83278` |
| Red | `#ff939a` | `#ba3443` |
| Orange | `#ffbd85` | `#a45515` |

Use the selected accent for primary actions, current/active selections, focus
and restrained hover feedback. Keep large backgrounds and information surfaces
quiet. Native error text uses `#ff9ba9` in dark mode and `#ad263d` in light mode.
Convey errors through text as well as color.

Custom colors use validated `#RRGGBB` settings. An empty setting restores the
selected theme value. Let the shared palette derive surrounding surfaces and
secondary text when background or text changes; keep overrides centralized.

## Typography

The default is the system font at **10.5 pt**, with a configurable **6–32 pt**
base size. Native typography scales relative to 10.5 pt. Browser typography uses
the replicated base size and font family with relative heading/control sizes.

| Role | Current native reference | Browser reference |
| --- | --- | --- |
| Body / controls | 10.5 pt | `--size`, default 10.5 pt |
| Main page title | 24 pt, weight 700 | `h1`, 1.9 rem |
| Section title | 13 pt, weight 600 | Contextual headings; lyrics title 1.3 rem |
| Current track title | 17 pt in details; 10.5 pt in transport | Weight 600 in transport |
| Secondary information | About 9–10 pt | About 0.8–0.9 rem |
| Eyebrow | 8.5 pt with restrained tracking | Keep similarly subordinate |

Use weight, spacing and hierarchy before adding color. Reserve uppercase and
wide tracking for the wordmark or short eyebrow labels. Use tabular numerals for
durations, seek times and changing numeric values where supported. Long titles
wrap in lists/details or ellipsize in compact transport controls.

## Layout and components

### Desktop

- Keep the three-pane structure: navigation/playlists, collections, artwork/details.
  Respect the user's saved pane sizes and song-column layout.
- Use the existing spacing rhythm, commonly 8, 12, 16 and 24 logical pixels,
  with 24-pixel Settings page margins. Reuse local component spacing when extending it.
- Keep the floating transport compact and configurable at the top or bottom.
  Its seek row remains separate from the primary transport controls.
- Use rounded controls and pill-style collection selectors. Existing native
  references include 12-pixel button corners, 16-pixel cards/popovers and
  22–24-pixel transport/primary-control rounding.
- Use subtle borders and selection fills. Primary buttons use accent fill and
  background-colored text; quiet actions blend into their surface.
- Artist and album navigation stays plain and un-underlined, with hover/focus
  feedback. The floating track title opens the exact album edition.
- Preserve the More popup's opaque surface, hover preview and click-to-pin behavior.

### Web player and administration

- Reuse the shared HTML/CSS/JavaScript player for direct desktop serving, relay
  hosting and independent static hosting.
- Use CSS variables for theme colors and typography. Keep the player lightweight
  and usable with ordinary HTML controls and the existing JavaScript modules.
- Let headers, navigation and playback options wrap. The existing narrow layout
  begins at **650 px**; retain reachable transport, search and authentication controls.
- Keep the fixed playback footer clear of content. Preserve bottom content
  padding and mobile safe-area padding.
- Keep tables horizontally scrollable where appropriate. The mobile player can
  hide the secondary album column while retaining track and artist information.
- Administration follows the same palette and form controls, with explicit
  labels, units and descriptions for storage and transfer settings.

### Dialogs and overlays

- Give native dialogs an owning parent, a stable lifetime and centered placement
  hints using [dialogs.py](ubuntunes_player/dialogs.py). Bound their size to the
  monitor workarea. On Wayland, final placement belongs to the compositor.
- Reopening a picker brings the existing picker forward. Cancellation leaves the
  draft unchanged. Destroy owned pickers with their parent.
- Use the shared centered browser dialog treatment for lyrics, connection and
  password forms: panel surface, subtle border, dimmed backdrop and bounded height.
- Keep long lyrics/forms independently scrollable inside the overlay.
- Provide a visible close action, appropriate Escape behavior and focus restoration.
  Use an accessible name for an icon-only × control.

## Interaction and accessibility

- Keep keyboard operation and visible focus states intact. Native and web focus
  treatments use a clear accent outline or border.
- Name icon-only native controls through [gtk.py](ubuntunes_player/gtk.py) helpers.
  Use semantic buttons, associated form labels and appropriate ARIA state on the web.
- Native hover tooltips are intentionally suppressed. Put essential explanations
  in visible labels, inline descriptions or Help; touch users need the same information.
- Preserve normal typing in text inputs and Space/Enter activation on focused
  controls. Existing shortcuts remain configurable and conflict-checked.
- Hide empty or unavailable lyrics and their action. Keep missing artwork
  unobtrusive. Optional provider misses belong in diagnostics rather than repeated
  playback notices.
- Check readability, contrast, focus, disabled states, long names and custom font
  sizes in both light and dark themes. Treat the smallest and largest font sizes
  as supported layouts.

## Interface language and status

Use concise sentence case, concrete action verbs and the user's vocabulary.
Prefer existing labels such as **Apply**, **Scan library now**, **Sync to remote
server**, **Change password** and **Clear transcoded cache**.

Explain an action's effect where the user makes the choice. For example, describe
the daily quota beside its control and explain temporary MP3 copies beside the
conversion switch. Keep implementation details in documentation unless they
help someone make that decision.

Status must follow observed state:

| State | Meaning / appropriate wording |
| --- | --- |
| Waiting | A track has not yet been requested; invite the user to choose Play. |
| Queued | The upload request is queued for the desktop uploader. |
| Assigned | The desktop claimed the job; it has not confirmed preparation or sending. |
| Preparing | The desktop reports that it is reading/preparing the source. |
| Converting | The desktop reports conversion to 192 kbps MP3. |
| Uploading | Bytes are being sent/received; show progress when a total is known. |
| Offline | Uploader polling is absent; explain how to reopen/check Remote library sync. |
| Ready | Audio is available at the server. Browser playback still needs confirmation. |
| Playing | The audio element/backend has actually started playback. |
| Error | State the blocking condition and a useful next action or retry behavior. |

Show concrete quota, file-size, disk, connection or decoder errors when available.
Keep retry messages stable and useful. A reachable web page, replicated catalog
or cached file alone does not establish that music is playing. Missing optional
lyrics are quiet; failed playback needs a visible explanation.

Label storage units precisely: the uploaded-media control uses decimal **GB**,
while internal limits and several controls use binary **MiB**. Use **192 kbps**
for the MP3 conversion preference. Distinguish the uploaded-media budget, the
converted playback cache and temporary desktop upload copies.

## Settings and data conventions

- Put user preferences in the relevant native Settings page and relay operator
  controls in the owner dashboard. Define defaults, validation and persistence
  alongside the control; add supported desktop settings to the example JSON.
- Use SQLite for indexed/searchable collections, queues, history and counters.
  Use JSON for configuration. SQLite remains the live storage engine; optional
  MySQL/MariaDB SQL export is documented separately.
- Keep relay catalog, transfer state and import staging in their designated
  databases. Stream large result sets and directories, bound batches and use
  indexed queries rather than loading a whole catalog for maintenance.
- Preserve IDs, playlists, favorites, listening history and unknown configuration
  keys through compatible changes and migrations.
- Keep opt-in network services and source-file tag writing under explicit controls.
  Applying preferences saves configuration; library scanning remains an explicit action.

## Implementation conventions

Follow nearby code and keep modules focused. The application is Python/GTK;
the web player uses HTML5, CSS and JavaScript; the headless relay uses Python's
standard library. Preserve this working architecture when extending it.

| Area | Convention |
| --- | --- |
| Python | Four-space indentation; `snake_case` functions/variables/modules; `PascalCase` classes; uppercase constants; short module docstrings. |
| JavaScript | Two-space indentation; double-quoted strings; semicolons; `camelCase` functions/variables; existing `globalThis` exports for shared browser modules. |
| HTML/CSS | Semantic markup; descriptive kebab-case IDs/classes; shared CSS variables for palette/typography; responsive wrapping. |
| JSON / SQL | Existing snake-case names; explicit units in setting names and labels; bound SQL values. |
| Documentation | Ordered Markdown headings, blank lines around lists, language-tagged code fences, tables for exact mappings and relative repository links. |

Keep GTK widget work on the main thread and filesystem, network, indexing and
conversion work in cancellable workers. Give workers their own SQLite connections.
Keep GTK imports at the presentation boundary so relay and export commands remain
usable without a graphical stack.

Use context managers and deterministic cleanup for handles, streams, temporary
files and leases. Persist settings atomically and preserve conflicting external
edits. Remove desktop upload conversion copies after every attempt, including
failure/cancellation; protect active playback while pruning server caches.

Escape untrusted GTK markup and use web `textContent` for track metadata. Publish
only whitelisted catalog/appearance fields. Keep passwords hashed, credentials
private, logs free of keys/session grants and browser media grants scoped to media.
Preserve the separation between listener, desktop upload and owner privileges.

## Verification and documentation

- Run `make check` for behavior changes. Use relevant focused tests during development.
- Run `make check-ui` for native presentation changes when a graphical display is
  available. Record unavailable visual/device checks honestly.
- Check browser audio/seek, narrow layouts, keyboard access and mobile permissions
  when changing remote playback. Safari/iPhone and Android presentation still need
  device verification.
- Rebuild independently hosted browser assets with `make export-web` after public
  asset changes. Upgrade/restart desktop and relay together for protocol changes.
- For documentation-only changes, check content, relative links and whitespace;
  runtime regression tests are not required.
- Update [CHANGELOG.md](CHANGELOG.md) for user-visible changes and keep
  [README.md](README.md), [RELAY.md](RELAY.md), [BUILDING.md](BUILDING.md) and
  [TESTING.md](TESTING.md) aligned with implemented behavior.
