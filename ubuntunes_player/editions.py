"""Album identities derived from indexed metadata, without accessing music disks."""
from functools import lru_cache
import hashlib
import json
import os
from pathlib import Path
import re
import unicodedata


DISC_FOLDER = re.compile(r"^(?:cd|dis[ck]|vol(?:ume)?)[\s._-]*(\d{1,3})$", re.IGNORECASE)


def normalized(text):
    return " ".join(unicodedata.normalize("NFKC", text or "").split()).casefold()


def album_artist(credited, performer):
    return credited.strip() if normalized(credited) not in ("", "unknown artist") else (performer or "Unknown artist")


def album_folder(path):
    folder = Path(os.path.normpath(path or ".")).parent
    # A disc subfolder belongs to its enclosing release, not a second album.
    return folder.parent if DISC_FOLDER.fullmatch(folder.name) else folder


def disc_number(path, tagged):
    if tagged and tagged > 0:
        return tagged
    match = DISC_FOLDER.fullmatch(Path(path or ".").parent.name)
    return int(match[1]) if match else 1


@lru_cache(maxsize=32768)
def album_key(path, credited, performer, title, release):
    if release and release.strip():
        identity = ("release", release.strip().casefold())
    else:
        identity = ("folder", normalized(album_artist(credited, performer)),
                    normalized(title), str(album_folder(path)))
    return hashlib.sha256(json.dumps(identity, ensure_ascii=False).encode()).hexdigest()


def edition_label(path, artist, title, release=""):
    folder = album_folder(path)
    label = re.sub(r"^(?:[\[(]\d{4}[\])]|\d{4})\s*[-–—_.]*\s*", "", folder.name)
    label = re.sub(r"^"+re.escape(artist or "")+r"\s*[-–—]\s*", "", label, flags=re.IGNORECASE)
    label = re.sub(r"^"+re.escape(title or "")+r"(?=$|[\s(\[])", "", label, flags=re.IGNORECASE)
    label = re.sub(r"[\])]\s*[\[(]", " · ", label).strip(" ()[]_-")
    label = " ".join(label.split())
    if release and release.strip():
        return " · ".join(part for part in (label, "Release "+release.strip()[:8]) if part)
    return label or str(folder)
