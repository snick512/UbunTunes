"""Export a static player, containing no Python, library data or upload credentials."""
import argparse
import json
from pathlib import Path
import shutil

from .relay_protocol import api_url


ASSETS = ("index.html", "remote.css", "client-config.js", "connection.js", "playback.js", "remote.js", "admin.html", "admin.js")


def export(destination, api=""):
    api = api_url(api)
    source = Path(__file__).with_name("remote_web")
    destination = Path(destination).resolve()
    if destination == source.resolve() or source.resolve() in destination.parents:
        raise ValueError("Choose an export folder separate from the source assets.")
    destination.mkdir(parents=True, exist_ok=True)
    for name in ASSETS:
        shutil.copy2(source / name, destination / name)
    config = "globalThis.UBUNTUNES_CONFIG = "+json.dumps({"apiUrl": api})+";\n"
    (destination / "client-config.js").write_text(config)
    return destination


def main(argv=None):
    parser = argparse.ArgumentParser(description="Export the independent UbunTunes web player for any static host")
    parser.add_argument("--output", default="build/web-player")
    parser.add_argument("--api-url", default="")
    args = parser.parse_args(argv)
    try:
        print("Exported web player to", export(args.output, args.api_url))
    except (ValueError, OSError) as error:
        parser.exit(1, str(error)+"\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
