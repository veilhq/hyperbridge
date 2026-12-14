"""Video saving: the page decodes a video into still frames, and this module assembles them into one animated webp entry."""

import io
import secrets
import threading
from pathlib import Path

from bridge.core import db
from bridge.ingest import capture

VIDEO_SUFFIXES = {".mp4", ".webm", ".mov", ".m4v", ".ogv"}
MAX_FRAMES = 300
MAX_EDGE = 1280
PIXEL_BUDGET = 48_000_000  # total frame pixels held for one clip before it is encoded
MAX_OPEN = 3
INCOMING = "assets/incoming"

_clips: dict = {}
_guard = threading.Lock()


class Clip:
    """The decoded frames of one video, kept in order until they are encoded."""

    def __init__(self, name: str = "", source_url: str = "", incoming: str = ""):
        self.name = name
        self.source_url = source_url
        self.incoming = incoming
        self.frames = []
        self.pixels = 0

    def add(self, body: bytes) -> None:
        """Decode one still frame and keep it; raises CaptureError past the frame, size or pixel limits."""
        from PIL import Image

        if len(self.frames) >= MAX_FRAMES:
            raise capture.CaptureError("The video has too many frames")
        try:
            with Image.open(io.BytesIO(body)) as image:
                width, height = image.size
                if max(width, height) > MAX_EDGE or min(width, height) < 1:
                    raise capture.CaptureError(f"Frame size {width}x{height} is out of range")
                frame = image.convert("RGB")
        except capture.CaptureError:
            raise
        except Exception as error:  # noqa: BLE001 - Pillow raises many types for bad data
            raise capture.CaptureError(f"Frame is not a usable image: {error}") from error
        if self.frames and frame.size != self.frames[0].size:
            raise capture.CaptureError("Frames differ in size")
        if self.pixels + width * height > PIXEL_BUDGET:
            raise capture.CaptureError("The video is too long to hold at this size")
        self.pixels += width * height
        self.frames.append(frame)

    def encode(self, durations) -> bytes:
        """Return the frames as one looping animated webp, each shown for its duration in milliseconds."""
        if not self.frames:
            raise capture.CaptureError("The video gave no frames")
        if len(durations) != len(self.frames):
            raise capture.CaptureError("Frame durations do not match the frames")
        delays = [max(20, int(value)) for value in durations]
        first, *rest = self.frames
        out = io.BytesIO()
        first.save(out, "WEBP", save_all=True, append_images=rest, duration=delays, loop=0, quality=85, method=4)
        return out.getvalue()


def begin(name: str = "", source_url: str = "", incoming: str = "") -> str:
    """Open a clip and return its id; the oldest open clip is dropped when too many are open."""
    clip_id = secrets.token_hex(8)
    with _guard:
        while len(_clips) >= MAX_OPEN:
            _discard(_clips.pop(next(iter(_clips))))
        _clips[clip_id] = Clip(str(name or "")[:200], str(source_url or ""), str(incoming or ""))
    return clip_id


def add_frames(clip_id: str, bodies) -> int:
    """Add decoded frames to an open clip and return how many it holds; raises CaptureError when the clip is unknown."""
    with _guard:
        clip = _clips.get(clip_id)
    if clip is None:
        raise capture.CaptureError("That video is no longer open")
    for body in bodies:
        clip.add(body)
    return len(clip.frames)


def finish(conn, clip_id: str, durations) -> dict:
    """Encode an open clip, save it as a library entry and close the clip; returns {entry_id}."""
    with _guard:
        clip = _clips.pop(clip_id, None)
    if clip is None:
        raise capture.CaptureError("That video is no longer open")
    try:
        result = capture.add_image(conn, clip.encode(durations), clip.name)
        if clip.source_url:
            conn.execute(
                "UPDATE entries SET source_url = ?, domain = ? WHERE id = ?",
                (clip.source_url, capture.source_domain(clip.source_url), result["entry_id"]),
            )
        return result
    finally:
        _discard(clip)


def cancel(clip_id: str) -> None:
    """Close an open clip without saving it."""
    with _guard:
        clip = _clips.pop(clip_id, None)
    if clip is not None:
        _discard(clip)


def _discard(clip: Clip) -> None:
    clip.frames = []
    if clip.incoming:
        (db.data_dir() / clip.incoming).unlink(missing_ok=True)


def video_suffix(url_or_name: str) -> str:
    """Return the video file suffix a path or URL ends with, or "" when it does not name a video."""
    from urllib.parse import urlsplit

    suffix = Path(urlsplit(str(url_or_name or "")).path).suffix.lower()
    return suffix if suffix in VIDEO_SUFFIXES else ""


def fetch_to_incoming(url: str, fetcher=None) -> str:
    """Download a video link into the incoming folder and return its data-relative path; raises CaptureError."""
    response = capture.fetch_media(fetcher or capture.default_fetcher(), url)
    suffix = video_suffix(getattr(response, "final_url", "") or url) or video_suffix(url)
    if not capture.is_video(response) and not suffix:
        raise capture.CaptureError("That link is not a video")
    relative = f"{INCOMING}/{secrets.token_hex(8)}{suffix or '.mp4'}"
    target = db.data_dir() / relative
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(response.body)
    return relative


def clear_incoming() -> None:
    """Delete downloaded videos left behind by a clip that never finished."""
    folder = db.data_dir() / INCOMING
    if folder.is_dir():
        for item in folder.iterdir():
            item.unlink(missing_ok=True)
