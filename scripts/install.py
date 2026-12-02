#!/usr/bin/env python3
"""Install a relocatable Python application without pip or a compiler."""
import argparse
from pathlib import Path
import shutil


APP_ID = "io.github.ubuntunes.Player"
PACKAGE = "ubuntunes_player"


def remove_legacy_install(target):
    """Retire only known application code; profiles and audio are untouched."""
    legacy = target / "share/neon-music"
    shutil.rmtree(legacy / "neon_music", ignore_errors=True)
    for name in ("yt-dlp", "yt-dlp_linux"):
        (legacy / name).unlink(missing_ok=True)
    for path in (target / "bin/neon-music",
                 target / "share/applications/io.github.neon_music.Player.desktop",
                 target / "share/icons/hicolor/scalable/apps/io.github.neon_music.Player.svg"):
        path.unlink(missing_ok=True)


def main():
    parser = argparse.ArgumentParser(description="Install UbunTunes")
    parser.add_argument("--prefix", default="/usr/local")
    parser.add_argument("--destdir", default="")
    parser.add_argument("--uninstall", action="store_true")
    parser.add_argument("--clean", action="store_true")
    args = parser.parse_args()
    source = Path(__file__).resolve().parent.parent
    if args.clean:
        shutil.rmtree(source / "build", ignore_errors=True)
        for folder in (source, source / PACKAGE, source / "tests", source / "scripts"):
            shutil.rmtree(folder / "__pycache__", ignore_errors=True)
        return
    prefix = Path(args.prefix).expanduser()
    if not prefix.is_absolute():
        parser.error("--prefix must be absolute")
    target = Path(args.destdir) / prefix.relative_to("/") if args.destdir else prefix
    package = target / "share/ubuntunes" / PACKAGE
    files = {
        source / "ubuntunes": target / "bin/ubuntunes",
        source / "ubuntunes-relay": target / "bin/ubuntunes-relay",
        source / f"data/{APP_ID}.desktop": target / f"share/applications/{APP_ID}.desktop",
        source / f"data/{APP_ID}.svg": target / f"share/icons/hicolor/scalable/apps/{APP_ID}.svg",
    }
    if args.uninstall:
        shutil.rmtree(package, ignore_errors=True)
        for destination in files.values():
            destination.unlink(missing_ok=True)
        return
    # Replacing the managed package also removes retired modules on upgrades.
    shutil.rmtree(package, ignore_errors=True)
    package.mkdir(parents=True, exist_ok=True)
    for module in (source / PACKAGE).glob("*.py"):
        shutil.copy2(module, package / module.name)
    shutil.copytree(source / PACKAGE / "remote_web", package / "remote_web")
    for src, destination in files.items():
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, destination)
        destination.chmod(0o755 if src.name in ("ubuntunes", "ubuntunes-relay") else 0o644)
    remove_legacy_install(target)
    print(f"Installed UbunTunes in {target}. Add {prefix / 'bin'} to PATH if necessary.")


if __name__ == "__main__":
    main()
