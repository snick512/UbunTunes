"""Quiet lyrics display and conservative matching of local track metadata."""
import math
import re
import unicodedata
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit


EMPTY_TEXT = frozenset(("instrumental", "[instrumental]", "(instrumental)", "no lyrics found", "no lyrics available", "lyrics not found"))


def display_lyrics(value):
    if not isinstance(value, str):
        return ""
    value = value.strip("\ufeff \t\r\n")
    if value.casefold().rstrip(".! ") in EMPTY_TEXT:
        return ""
    lines = []
    for line in value.splitlines():
        if re.fullmatch(r"\s*\[(?:ar|al|ti|by|offset|length|re|ve):.*\]\s*", line, re.IGNORECASE):
            continue
        line = re.sub(r"^(?:\s*\[\d{1,3}:\d{2}(?:[.:]\d+)?\])+", "", line)
        line = re.sub(r"<\d{1,3}:\d{2}(?:[.:]\d+)?>", "", line)
        lines.append(line.rstrip())
    text = "\n".join(lines).strip()
    words = re.sub(r"\[[^\]]*\]", "", text)
    if not any(character.isalnum() for character in words) or text.casefold().rstrip(".! ") in EMPTY_TEXT:
        return ""
    return text


def record_lyrics(record):
    if not isinstance(record, dict) or record.get("instrumental") is True:
        return ""
    return display_lyrics(record.get("plainLyrics")) or display_lyrics(record.get("syncedLyrics"))


def normalized(value):
    if not isinstance(value, str):
        return ""
    return "".join(character for character in unicodedata.normalize("NFKC", value or "").casefold() if character.isalnum())


def clean_version(value, *, album=False):
    value = (value or "").strip()
    while match := re.search(r"\s*[\[(]([^\])]+)[\])]\s*$|\s+[-–—]\s+(.+)$", value):
        label = (match[1] or match[2]).strip().casefold()
        generic = label in ("album version", "clean album version", "explicit album version", "clean version", "explicit version")
        generic = generic or bool(re.fullmatch(r"(?:\d{4}\s+)?(?:re)?master(?:ed)?(?:\s+(?:version|\d{4}))?", label))
        if album:
            generic = generic or label in ("deluxe", "deluxe edition", "expanded edition", "special edition", "explicit", "clean")
        if not generic:
            break
        value = value[:match.start()].strip()
    return value


def clean_artist(artist):
    if not isinstance(artist, str):
        return ""
    return re.split(r"\s+(?:feat\.?|ft\.?|featuring)\s+|\s*\((?:feat\.?|ft\.?)\s+", artist, maxsplit=1, flags=re.IGNORECASE)[0].strip()


def primary_artist(track):
    artist = track.artist.strip()
    if normalized(artist) in ("", "unknownartist"):
        artist = track.album_artist.strip()
    if normalized(artist) in ("", "unknownartist", "variousartists"):
        return ""
    return clean_artist(artist)


def lookup_queries(track):
    artist = primary_artist(track)
    if not artist or not track.title.strip():
        return []
    raw = {"artist_name": track.artist.strip() if normalized(track.artist) not in ("", "unknownartist") else artist,
           "track_name": track.title.strip()}
    if normalized(track.album) not in ("", "unknownalbum"):
        raw["album_name"] = track.album.strip()
    if 1000 <= track.duration_ms <= 3600*1000:
        raw["duration"] = round(track.duration_ms/1000, 3)
    clean = {**raw, "artist_name": artist, "track_name": clean_version(track.title)}
    if "album_name" in clean:
        clean["album_name"] = clean_version(track.album, album=True)
    relaxed = {key: value for key, value in clean.items() if key != "album_name"}
    result = []
    for query in (raw, clean, relaxed):
        if query not in result:
            result.append(query)
    return result


def query_url(endpoint, parameters):
    parsed = urlsplit(endpoint)
    values = dict(parse_qsl(parsed.query, keep_blank_values=True))
    values.update(parameters)
    return urlunsplit((parsed.scheme, parsed.netloc, parsed.path, urlencode(values), ""))


def search_endpoint(endpoint):
    parsed = urlsplit(endpoint)
    path = parsed.path.rstrip("/")
    if not path.endswith("/get"):
        return None
    return urlunsplit((parsed.scheme, parsed.netloc, path[:-4]+"/search", parsed.query, ""))


def best_record(track, records):
    if not isinstance(records, list):
        return None
    artist, title = normalized(primary_artist(track)), normalized(clean_version(track.title))
    album = normalized(clean_version(track.album, album=True))
    duration = track.duration_ms/1000
    candidates = []
    for record in records[:20]:
        if not isinstance(record, dict):
            continue
        if not record_lyrics(record) and record.get("instrumental") is not True:
            continue
        if normalized(clean_artist(record.get("artistName"))) != artist:
            continue
        if normalized(clean_version(str(record.get("trackName") or record.get("name") or ""))) != title:
            continue
        album_match = album not in ("", "unknownalbum") and normalized(clean_version(str(record.get("albumName") or ""), album=True)) == album
        difference = 0
        if duration > 0:
            length = record.get("duration")
            if type(length) not in (float, int) or not math.isfinite(length) or length <= 0:
                continue
            difference = abs(length-duration)
            if difference > max(3, min(8, duration*.02)):
                continue
        score = 100-difference+5*album_match+3*(normalized(record.get("trackName") or "") == normalized(track.title))
        score += bool(record_lyrics(record))
        candidates.append((score, record))
    return max(candidates, key=lambda candidate: candidate[0])[1] if candidates else None
