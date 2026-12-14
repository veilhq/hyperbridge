"""Tests for assembling page-decoded video frames into an animated webp entry."""

import io
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from bridge.core import db  # noqa: E402
from bridge.ingest import capture  # noqa: E402
from bridge.ingest import video  # noqa: E402
from tests.core.test_db import LibraryCase  # noqa: E402
from tests.ingest.test_capture import FakeFetcher, reply  # noqa: E402


def frame(color="red", size=(64, 36)) -> bytes:
    from PIL import Image

    buffer = io.BytesIO()
    Image.new("RGB", size, color).save(buffer, "JPEG")
    return buffer.getvalue()


class ClipTests(LibraryCase):
    def setUp(self):
        super().setUp()
        self.addCleanup(video._clips.clear)

    def test_frames_become_one_looping_animated_webp_entry(self):
        from PIL import Image

        clip_id = video.begin("beach-loop.mp4")
        self.assertEqual(video.add_frames(clip_id, [frame("red"), frame("green"), frame("blue")]), 3)
        result = video.finish(self.conn, clip_id, [83, 84, 83])
        entry = self.conn.execute("SELECT title, type FROM entries WHERE id = ?", (result["entry_id"],)).fetchone()
        self.assertEqual((entry["title"], entry["type"]), ("beach loop", "image/webp"))
        row = self.conn.execute(
            "SELECT path, frames, duration_ms FROM assets WHERE entry_id = ? AND kind = 'original'", (result["entry_id"],)).fetchone()
        self.assertEqual((row["frames"], row["duration_ms"]), (3, 250))
        with Image.open(db.data_dir() / row["path"]) as stored:
            self.assertEqual((stored.format, stored.size, stored.is_animated), ("WEBP", (64, 36), True))
        self.assertNotIn(clip_id, video._clips)

    def test_frames_of_another_size_or_past_the_limits_are_refused(self):
        clip_id = video.begin()
        video.add_frames(clip_id, [frame()])
        with self.assertRaises(capture.CaptureError):
            video.add_frames(clip_id, [frame(size=(32, 18))])
        with self.assertRaises(capture.CaptureError):
            video.add_frames(video.begin(), [frame(size=(video.MAX_EDGE + 1, 10))])
        original = video.PIXEL_BUDGET
        video.PIXEL_BUDGET = 64 * 36 * 2
        self.addCleanup(setattr, video, "PIXEL_BUDGET", original)
        budget_id = video.begin()
        video.add_frames(budget_id, [frame(), frame()])
        with self.assertRaises(capture.CaptureError):
            video.add_frames(budget_id, [frame()])

    def test_durations_must_match_the_frames(self):
        clip_id = video.begin()
        video.add_frames(clip_id, [frame(), frame("blue")])
        with self.assertRaises(capture.CaptureError):
            video.finish(self.conn, clip_id, [100])
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM entries").fetchone()[0], 0)

    def test_unknown_clips_are_refused_and_old_clips_are_dropped(self):
        with self.assertRaises(capture.CaptureError):
            video.add_frames("missing", [frame()])
        first = video.begin()
        for _ in range(video.MAX_OPEN):
            video.begin()
        self.assertNotIn(first, video._clips)
        self.assertEqual(len(video._clips), video.MAX_OPEN)


class VideoLinkTests(LibraryCase):
    def setUp(self):
        super().setUp()
        self.addCleanup(video._clips.clear)

    def test_a_downloaded_link_keeps_its_source_and_its_file_is_removed_after_saving(self):
        url = "https://cdn.example.com/media/wave.mp4"
        relative = video.fetch_to_incoming(url, FakeFetcher({url: reply(url, b"fake-mp4", "video/mp4")}))
        self.assertTrue(relative.startswith(video.INCOMING + "/") and relative.endswith(".mp4"))
        self.assertEqual((db.data_dir() / relative).read_bytes(), b"fake-mp4")
        clip_id = video.begin("wave.mp4", url, relative)
        video.add_frames(clip_id, [frame()])
        result = video.finish(self.conn, clip_id, [100])
        entry = self.conn.execute("SELECT source_url, domain FROM entries WHERE id = ?", (result["entry_id"],)).fetchone()
        self.assertEqual((entry["source_url"], entry["domain"]), (url, "cdn.example.com"))
        self.assertFalse((db.data_dir() / relative).exists())

    def test_a_canceled_clip_removes_its_download(self):
        url = "https://example.com/clip.webm"
        relative = video.fetch_to_incoming(url, FakeFetcher({url: reply(url, b"fake", "application/octet-stream")}))
        video.cancel(video.begin("clip.webm", url, relative))
        self.assertFalse((db.data_dir() / relative).exists())

    def test_a_link_that_is_not_a_video_is_refused(self):
        url = "https://example.com/page"
        with self.assertRaises(capture.CaptureError):
            video.fetch_to_incoming(url, FakeFetcher({url: reply(url, b"<html></html>", "text/html")}))

    def test_downloads_use_the_media_limits_and_leftovers_are_cleared(self):
        url = "https://example.com/clip.mov"
        seen = {}

        def fetcher(target, **kwargs):
            seen.update(kwargs)
            return reply(target, b"mov", "video/quicktime")

        relative = video.fetch_to_incoming(url, fetcher)
        self.assertEqual(seen, {"max_bytes": capture.MAX_FILE_BYTES, "timeout": capture.MEDIA_TIMEOUT})
        video.clear_incoming()
        self.assertFalse((db.data_dir() / relative).exists())

    def test_video_suffix_reads_paths_and_links(self):
        self.assertEqual(video.video_suffix(r"C:\clips\Wave.MP4"), ".mp4")
        self.assertEqual(video.video_suffix("https://example.com/a.webm?x=1"), ".webm")
        self.assertEqual(video.video_suffix("https://example.com/a.gif"), "")
