"""Remote preferences and password hashing, independent of GTK and HTTP."""
import hashlib
import hmac
import re
import secrets


ITERATIONS = 600_000
REMOTE_DEFAULTS = {
    "remote_enabled": False, "remote_port": 8765,
    "remote_auth_enabled": False, "remote_username": "", "remote_password_hash": "",
    "remote_transcode_mode": "auto", "remote_transcode_cache_mb": 1024,
    "remote_transcode_cache_days": 30,
    "remote_preload_enabled": True, "remote_preload_tracks": 2,
}
HASH_PATTERN = re.compile(r"pbkdf2_sha256\$600000\$[0-9a-f]{32}\$[0-9a-f]{64}")


def hash_password(password):
    if not isinstance(password, str) or not 1 <= len(password) <= 1024:
        raise ValueError("Remote password must contain 1–1024 characters.")
    salt = secrets.token_hex(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), bytes.fromhex(salt), ITERATIONS)
    return f"pbkdf2_sha256${ITERATIONS}${salt}${digest.hex()}"


def verify_password(password, encoded):
    if (not isinstance(password, str) or len(password) > 1024
            or not isinstance(encoded, str) or not HASH_PATTERN.fullmatch(encoded)):
        return False
    _, _, salt, expected = encoded.split("$")
    actual = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), bytes.fromhex(salt), ITERATIONS)
    return hmac.compare_digest(actual.hex(), expected)


def validate_remote(options):
    if options["remote_transcode_mode"] not in ("auto", "mp3", "original"):
        raise ValueError("Remote audio mode must be auto, mp3, or original.")
    if type(options["remote_transcode_cache_mb"]) is not int or not 64 <= options["remote_transcode_cache_mb"] <= 102400:
        raise ValueError("Transcoded cache size must be an integer between 64 and 102400 MiB.")
    if type(options["remote_transcode_cache_days"]) is not int or not 0 <= options["remote_transcode_cache_days"] <= 3650:
        raise ValueError("Transcoded cache age must be between 0 and 3650 days (0 disables age cleanup).")
    for key in ("remote_enabled", "remote_auth_enabled", "remote_preload_enabled"):
        if type(options[key]) is not bool:
            raise ValueError(f"{key} must be true or false.")
    if type(options["remote_preload_tracks"]) is not int or not 1 <= options["remote_preload_tracks"] <= 5:
        raise ValueError("Prepare between 1 and 5 upcoming remote tracks.")
    if type(options["remote_port"]) is not int or not 1024 <= options["remote_port"] <= 65535:
        raise ValueError("Remote port must be an integer between 1024 and 65535.")
    username = options["remote_username"]
    if (not isinstance(username, str) or len(username) > 100 or username != username.strip()
            or any(ord(c) < 32 or ord(c) == 127 for c in username)):
        raise ValueError("Remote username must be a single line of at most 100 characters without surrounding spaces.")
    password = options["remote_password_hash"]
    if not isinstance(password, str) or (password and not HASH_PATTERN.fullmatch(password)):
        raise ValueError("Invalid remote password hash. Set a new password in Settings → Remote.")
    if options["remote_auth_enabled"] and (not username or not password):
        raise ValueError("Enter a username and password before requiring a remote login.")
