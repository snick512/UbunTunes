"""Python entry point; CLI help and version do not require a display."""
import argparse
import json
import sys

from . import APP_NAME, __version__
from .config import Paths


def main(argv=None):
    parser = argparse.ArgumentParser(prog="ubuntunes", description=f"{APP_NAME}: a native Python music player for Linux / Wayland.")
    parser.add_argument("--version", action="version", version=f"{APP_NAME} {__version__} (Python)")
    parser.add_argument("--check-deps", action="store_true", help="check native Python bindings and playback plugins without opening a window")
    parser.add_argument("--print-paths", action="store_true", help="show settings, database, and cache locations")
    parser.add_argument("files", nargs="*", help="offer these files' folders in Library settings; scanning remains manual")
    options = parser.parse_args(argv)
    if options.print_paths:
        print(json.dumps({key: str(value) for key, value in vars(Paths.xdg()).items()}, indent=2))
        return 0
    try:
        from .gtk import Gtk
        from .library import gst_modules
        Gst = gst_modules()
        if options.check_deps:
            missing = [name for name in ("playbin", "fakesink", "autoaudiosink") if Gst.ElementFactory.find(name) is None]
            if missing:
                raise RuntimeError("Missing GStreamer plugins: " + ", ".join(missing))
            print(f"Python {sys.version.split()[0]} · GTK {Gtk.MAJOR_VERSION}.{Gtk.MINOR_VERSION}.{Gtk.MICRO_VERSION} · {Gst.version_string()}")
            return 0
        if not Gtk.init_check()[0]:
            print("UbunTunes needs a graphical session. Run it from your Wayland desktop.", file=sys.stderr)
            return 1
        from .app import Application
        return Application().run(["ubuntunes", *options.files])
    except (ImportError, ValueError, RuntimeError) as error:
        print(f"UbunTunes: {error}\nSee BUILDING.md for Python GTK / GStreamer dependencies.", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
