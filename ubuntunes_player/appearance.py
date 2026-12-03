"""Theme colors and typography options shared by JSON settings and GTK styling."""
import re


COLOR_FIELDS = ("background_color", "surface_color", "text_color", "muted_text_color", "accent_color")
APPEARANCE_DEFAULTS = {**{key: "" for key in COLOR_FIELDS}, "font_family": "", "font_size": 10.5}
ACCENTS = {"green": "#85edaf", "purple": "#c3a0ff", "blue": "#86b6ff",
           "pink": "#f69bce", "red": "#ff939a", "orange": "#ffbd85"}
LIGHT_ACCENTS = {"green": "#157541", "purple": "#7540bf", "blue": "#245cba",
                "pink": "#a83278", "red": "#ba3443", "orange": "#a45515"}


def channels(color):
    return tuple(int(color[index:index+2], 16) for index in (1, 3, 5))


def mix(first, second, amount):
    return "#"+"".join(f"{round(a*(1-amount)+b*amount):02x}" for a, b in zip(channels(first), channels(second)))


def palette(options, system_light=False):
    light = options["theme"] == "light" or (options["theme"] == "system" and system_light)
    bg, panel, raised, ink, muted, line = (
        ("#f7f8fa", "#f0f2f5", "#ffffff", "#202832", "#687482", "#e2e7ed") if light else
        ("#000000", "#15191e", "#1e242c", "#edf2f5", "#8e9aa8", "#29323c"))
    if options.get("background_color"):
        bg = options["background_color"]
        r, g, b = channels(bg)
        light = .2126*r+.7152*g+.0722*b > 150
        ink = "#202832" if light else "#edf2f5"
    ink = options.get("text_color") or ink
    if options.get("background_color") or options.get("text_color"):
        panel, raised, muted, line = (mix(bg, ink, amount) for amount in (.035, .075, .62, .17))
    if options.get("surface_color"):
        panel = raised = options["surface_color"]
    muted = options.get("muted_text_color") or muted
    accent = options.get("accent_color") or (LIGHT_ACCENTS if light else ACCENTS)[options["accent"]]
    return dict(bg=bg, panel=panel, raised=raised, ink=ink, muted=muted, line=line, accent=accent, light=light)


def typography(stylesheet, options):
    factor = options.get("font_size", 10.5)/10.5
    stylesheet = re.sub(r"([0-9]+(?:\.[0-9]+)?)pt", lambda match: f"{float(match[1])*factor:g}pt", stylesheet)
    family = options.get("font_family", "")
    if family:
        escaped = family.replace("\\", "\\\\").replace('"', '\\"')
        stylesheet += f'\nwindow, dialog {{ font-family: "{escaped}"; }}\n'
    return stylesheet
