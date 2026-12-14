"""Loopback image server: grid thumbnails and lightbox images load by URL instead of travelling the JS bridge as base64."""

import http.server
import logging
import secrets
import shutil
import threading
from pathlib import Path
from urllib.parse import quote, unquote, urlsplit

from bridge.core import db

logger = logging.getLogger("hyperbridge")
IMAGE_TYPES = {".webp": "image/webp", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png", ".gif": "image/gif"}
VIDEO_TYPES = {".mp4": "video/mp4", ".m4v": "video/mp4", ".mov": "video/quicktime", ".webm": "video/webm", ".ogv": "video/ogg"}
INCOMING = "incoming"  # assets subfolder holding downloaded videos while the page decodes them
_state: dict = {"server": None, "base": None, "token": None}


def _content_type(relative: str) -> str | None:
    """Return the served type of a relative path: any image, or a video only inside the incoming folder."""
    suffix = Path(relative).suffix.lower()
    if suffix in IMAGE_TYPES:
        return IMAGE_TYPES[suffix]
    parts = Path(relative).parts
    return VIDEO_TYPES.get(suffix) if parts[:2] == ("assets", INCOMING) else None


def _resolve(relative: str) -> Path | None:
    """Return the stored file a relative path names, or None unless it is a served type inside the assets folder."""
    root = (db.data_dir() / "assets").resolve()
    try:
        target = (db.data_dir() / relative).resolve()
    except (OSError, ValueError):
        return None
    if root not in target.parents or _content_type(relative) is None or not target.is_file():
        return None
    return target


class _Handler(http.server.BaseHTTPRequestHandler):
    def log_message(self, *args):  # noqa: D401 - silence per-request logging
        return

    def do_GET(self):  # noqa: N802 - http.server naming
        parts = unquote(urlsplit(self.path).path).lstrip("/").split("/", 1)
        relative = parts[1] if len(parts) == 2 else ""
        target = _resolve(relative) if relative and secrets.compare_digest(parts[0], _state["token"] or "") else None
        if target is None:
            self.send_error(404)
            return
        stat = target.stat()
        etag = f'"{stat.st_mtime_ns:x}-{stat.st_size:x}"'
        if self.headers.get("If-None-Match") == etag:
            self.send_response(304)
            self.send_header("ETag", etag)
            self.end_headers()
            return
        self.send_response(200)
        self.send_header("Content-Type", _content_type(relative))
        self.send_header("Content-Length", str(stat.st_size))
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("ETag", etag)
        self.send_header("Cache-Control", "private, max-age=31536000, immutable")
        self.end_headers()
        with open(target, "rb") as handle:
            shutil.copyfileobj(handle, self.wfile)


def start() -> str | None:
    """Start the loopback server once and return its base URL; None when it cannot bind."""
    if _state["server"]:
        return _state["base"]
    try:
        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    except OSError:
        logger.exception("thumbnail server could not start")
        return None
    server.daemon_threads = True
    _state["token"] = secrets.token_urlsafe(16)
    _state["server"] = server
    _state["base"] = f"http://127.0.0.1:{server.server_address[1]}/{_state['token']}/"
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return _state["base"]


def stop() -> None:
    """Shut the server down (tests and app exit)."""
    server = _state["server"]
    if server:
        server.shutdown()
        server.server_close()
    _state.update(server=None, base=None, token=None)


def url_for(relative: str) -> str | None:
    """Return the URL serving a stored image or incoming video, versioned by its modified time; None when the server is off or the file is missing."""
    base = _state["base"]
    if not base or _content_type(relative) is None:
        return None
    try:
        stamp = (db.data_dir() / relative).stat().st_mtime_ns
    except OSError:
        return None
    return f"{base}{quote(relative)}?v={stamp:x}"
