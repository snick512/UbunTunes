"""Display-independent shortcut validation shared by settings and the UI."""
from dataclasses import dataclass
import re


@dataclass(frozen=True)
class Action:
    id: str
    label: str
    default: str
    section: str


ACTIONS = tuple(Action(*row) for row in (
    ("play_pause", "Play / pause", "space", "Playback"),
    ("stop", "Stop", "<Control>period", "Playback"),
    ("next", "Next track", "<Control>Right", "Playback"),
    ("previous", "Previous track", "<Control>Left", "Playback"),
    ("seek_back", "Seek back 10 seconds", "<Alt>Left", "Playback"),
    ("seek_forward", "Seek forward 10 seconds", "<Alt>Right", "Playback"),
    ("shuffle", "Toggle shuffle", "<Control>s", "Playback"),
    ("repeat", "Change repeat mode", "<Control>r", "Playback"),
    ("volume_up", "Raise volume", "<Control>Up", "Sound"),
    ("volume_down", "Lower volume", "<Control>Down", "Sound"),
    ("mute", "Mute / restore volume", "<Control>m", "Sound"),
    ("like", "Like the playing track", "<Control>l", "Your music"),
    ("star", "Star the playing track", "<Control>d", "Your music"),
    ("new_playlist", "New playlist", "<Control>n", "Your music"),
    ("search", "Focus search", "<Control>f", "Navigation"),
    ("home", "Home", "<Control>1", "Navigation"),
    ("library", "Library", "<Control>2", "Navigation"),
    ("liked", "Liked songs", "<Control>3", "Navigation"),
    ("starred", "Starred songs", "<Control>4", "Navigation"),
    ("queue", "Up next", "<Control>5", "Navigation"),
    ("history_back", "Go back", "<Control><Alt>Left", "Navigation"),
    ("history_forward", "Go forward", "<Control><Alt>Right", "Navigation"),
    ("back", "Return to Library", "Escape", "Navigation"),
    ("rescan", "Open Library settings", "<Control><Shift>r", "Application"),
    ("settings", "Settings", "<Control>comma", "Application"),
    ("help_menu", "Open Help menu", "<Shift>question", "Application"),
    ("shortcut_guide", "Keyboard shortcut guide", "F1", "Application"),
    ("quit", "Quit", "<Control>q", "Application"),
))
DEFAULTS = {a.id: a.default for a in ACTIONS}
MODIFIERS = {"control": "Control", "ctrl": "Control", "primary": "Control",
             "alt": "Alt", "mod1": "Alt", "shift": "Shift", "super": "Super"}
MODIFIER_KEYS = frozenset((
    "Shift_L Shift_R Control_L Control_R Alt_L Alt_R Super_L Super_R Meta_L Meta_R "
    "Hyper_L Hyper_R Caps_Lock Num_Lock Shift_Lock ISO_Level3_Shift ISO_Level5_Shift Mode_switch"
).split())
PUNCTUATION = dict(zip(" .,/?;:'\"[]{}-_=+\\|!@#$%^&*()`~<>:",
    ("space period comma slash question semicolon colon apostrophe quotedbl "
     "bracketleft bracketright braceleft braceright minus underscore equal plus "
     "backslash bar exclam at numbersign dollar percent asciicircum ampersand "
     "asterisk parenleft parenright grave asciitilde less greater colon").split()))
NAMED = {x.casefold(): x for x in (
    "Left Right Up Down Home End Page_Up Page_Down Insert Delete BackSpace Tab "
    "Return Escape space KP_Enter KP_Add KP_Subtract KP_Multiply KP_Divide "
    "KP_Decimal Menu Print Pause Scroll_Lock Caps_Lock Num_Lock").split()}
NAMED.update({x.casefold(): x for x in PUNCTUATION.values()})
NAMED.update({f"f{i}": f"F{i}" for i in range(1, 36)})
NAMED.update({f"kp_{i}": f"KP_{i}" for i in range(10)})


def parse(binding):
    if not isinstance(binding, str):
        raise ValueError("Shortcuts must be strings.")
    if not binding:
        return None
    mods = set()
    remaining = binding
    while remaining.startswith("<"):
        match = re.match(r"<([^>]+)>", remaining)
        if not match or match[1].lower() not in MODIFIERS:
            raise ValueError(f"Unknown shortcut modifier: {binding}")
        mods.add(MODIFIERS[match[1].lower()])
        remaining = remaining[len(match[0]):]
    key = remaining
    if len(key) == 1:
        key = PUNCTUATION.get(key, key.lower())
    else:
        key = NAMED.get(key.casefold(), key)
    if key in MODIFIER_KEYS:
        raise ValueError(f"A modifier alone cannot be a shortcut: {key}")
    if not key or any(c in key for c in "<> "):
        raise ValueError(f"Invalid shortcut: {binding}")
    if len(key) > 1 and key not in NAMED.values():
        # Validate less common GDK key names without opening a display.
        try:
            import gi
            gi.require_version("Gdk", "3.0")
            from gi.repository import Gdk
            valid = Gdk.keyval_from_name(key) not in (0, 0xffffff)
        except (ImportError, ValueError):
            valid = False
        if not valid or key.startswith(("Shift_", "Control_", "Alt_", "Super_", "Meta_", "Hyper_")):
            raise ValueError(f"Invalid shortcut key: {remaining}")
    if key == "slash" and "Shift" in mods:
        key = "question"
    if key == "question":
        mods.discard("Shift")
    return frozenset(mods), key


def encode(parsed):
    if parsed is None:
        return ""
    mods, key = parsed
    return "".join(f"<{m}>" for m in ("Control", "Alt", "Shift", "Super") if m in mods) + key


def label(binding):
    parsed = parse(binding)
    if parsed is None:
        return "Disabled"
    mods, key = parsed
    names = {"space": "Space", "period": ".", "comma": ",", "question": "Shift+?",
             "slash": "/", "Escape": "Esc", "BackSpace": "Backspace"}
    return "+".join([m.replace("Control", "Ctrl") for m in ("Control", "Alt", "Shift", "Super") if m in mods]
                    + [names.get(key, key.upper() if len(key) == 1 else key.replace("_", " "))])


def validate(bindings):
    seen = {}
    for action in ACTIONS:
        parsed = parse(bindings.get(action.id, action.default))
        if parsed is not None:
            if parsed in seen:
                raise ValueError(f"{action.label} and {seen[parsed]} use the same shortcut.")
            seen[parsed] = action.label


def from_event(event):
    """Use translated keyvals, retaining Shift for letters and normalizing ?."""
    import gi
    gi.require_version("Gdk", "3.0")
    from gi.repository import Gdk
    name = Gdk.keyval_name(event.keyval) or ""
    if name in MODIFIER_KEYS:
        return None
    mods = {m for m, bit in (("Control", Gdk.ModifierType.CONTROL_MASK),
            ("Alt", Gdk.ModifierType.MOD1_MASK), ("Shift", Gdk.ModifierType.SHIFT_MASK),
            ("Super", Gdk.ModifierType.SUPER_MASK)) if event.state & bit}
    if name == "ISO_Left_Tab":
        name = "Tab"
        mods.add("Shift")
    # Shift is already encoded in punctuation such as !, ?, +; letters retain it.
    if name in PUNCTUATION.values() and name not in ("space", "slash"):
        mods.discard("Shift")
    try:
        return parse(encode((mods, name)))
    except ValueError:
        return None
