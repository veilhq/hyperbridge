#!/usr/bin/env python3
"""
Hyperbridge - a local visual library for captured links and screenshots.

Part of the hyper ecosystem (Hypervisor, Hyperagent, HyperEye, Hyperbridge).

Usage:
    pythonw hyperbridge.py
"""

import base64
import json
import re
import shutil
import sys
import threading
import time
from pathlib import Path
from urllib.parse import unquote, urlsplit

import webview

# Paths
APP_DIR = Path(__file__).parent.resolve()
HYPERSPACE_ROOT = APP_DIR.parent
HYPERVISOR_DIR = HYPERSPACE_ROOT / ".hypervisor"
ICON_FILE = APP_DIR / "assets" / "hyperbridge.ico"
WINDOW_TITLE = "Hyperbridge"

sys.path.insert(0, str(HYPERSPACE_ROOT / ".hyperkit" / "python"))
from hyper_logging import setup_logger  # noqa: E402
from window_chrome import apply_window_chrome  # noqa: E402
import run_state  # noqa: E402
from palette import GRADIENT_MAPS, build_palette_oklch, default_palette, resolve_theme_choice  # noqa: E402

logger = setup_logger("hyperbridge")

# Auto-build: regenerate generated_html.py from current source before import
from launch_build import build_or_warn, with_notice  # noqa: E402

_build_notice = build_or_warn(APP_DIR, "Hyperbridge")
from generated_html import HTML  # noqa: E402

HTML = with_notice(HTML, _build_notice)

from bridge.ingest import arena  # noqa: E402
from bridge.ingest import backfill  # noqa: E402
from bridge.core import thumbserver  # noqa: E402
from bridge.ingest import capture  # noqa: E402
from bridge.ingest import discover  # noqa: E402
from bridge.ingest import feed  # noqa: E402
from bridge.ingest import feed_sources  # noqa: E402
from bridge.ingest import similar  # noqa: E402
from bridge.ingest import sources  # noqa: E402
from bridge.ingest import pinterest  # noqa: E402
from bridge.ingest import trail  # noqa: E402
from bridge.ingest import video  # noqa: E402
from bridge.library import boards  # noqa: E402
from bridge.library import colors  # noqa: E402
from bridge.library import creators  # noqa: E402
from bridge.core import db  # noqa: E402
from bridge.core import prefs  # noqa: E402
from bridge.core import storage  # noqa: E402
from bridge.library import library  # noqa: E402
from bridge.ingest import screenshot  # noqa: E402
from bridge.library import sets  # noqa: E402
from bridge.library import swatches  # noqa: E402
from bridge.exchange import sync  # noqa: E402
from bridge.exchange import lan  # noqa: E402
from bridge.exchange import transfer  # noqa: E402

_MIME = {".webp": "image/webp", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png", ".gif": "image/gif"}
_MAX_PAGE = 200
_MAX_BULK = 1000


def _follower(link: str):
    """Pick the follow function for a link: Are.na, Pinterest, or else a Tumblr blog or a site's RSS feed."""
    if arena.target(link):
        return arena.follow
    return pinterest.follow if pinterest.is_pinterest(link) else feed.follow_site


def _fts_query(text: str) -> str:
    """Turn free text into a safe FTS5 prefix query (every word must match)."""
    words = re.findall(r"\w+", text, flags=re.UNICODE)
    return " ".join(f'"{word}"*' for word in words)


_GROUPS = ("color", "year", "source")
_ORDERS = {
    "oldest": "e.created_at ASC, e.id ASC",
    "title": "(e.title = '') ASC, lower(e.title) ASC, e.id DESC",
    "source": "lower(e.domain) ASC, e.created_at DESC, e.id DESC",
}


_COLOR_ORDER = "e.color_rank ASC, e.created_at DESC, e.id DESC"
_YEAR_LABEL = "CASE WHEN e.year_label = '' THEN 'No year' ELSE e.year_label END"
_SOURCE_LABEL = "CASE WHEN COALESCE(e.domain, '') = '' THEN 'No source' ELSE e.domain END"
# Each grouping's section label and section order: color by hue order, year newest first, source by size.
_GROUP_SQL = {
    "color": ("e.color_family", "e.color_family"),
    "year": (_YEAR_LABEL, "e.year_label = '', e.year_label DESC"),
    "source": (_SOURCE_LABEL, f"COUNT(*) OVER (PARTITION BY {_SOURCE_LABEL}) DESC, lower({_SOURCE_LABEL}), {_SOURCE_LABEL}"),
}


GIF_GRID_BYTES = 1024 * 1024


def _thumb_ref(relative: str | None) -> str | None:
    """Return what an img tag loads for a stored thumbnail, or None when it is missing."""
    if not relative:
        return None
    url = thumbserver.url_for(relative)
    if url:
        return url
    path = db.data_dir() / relative
    try:
        raw = path.read_bytes()
    except OSError:
        return None
    mime = _MIME.get(path.suffix.lower(), "application/octet-stream")
    return f"data:{mime};base64,{base64.b64encode(raw).decode('ascii')}"


def _grid_path(row) -> str | None:
    """Pick the file a grid card shows: the thumbnail, unless a small GIF's thumbnail is a still frame."""
    original, thumb = row["original_path"], row["thumb_path"]
    if not (original and original.lower().endswith(".gif") and (row["original_bytes"] or 0) <= GIF_GRID_BYTES):
        return thumb
    if thumb and thumb.lower().endswith(".webp") and capture.has_animation(db.data_dir() / thumb):
        return thumb
    return original


def _with_entry_tiles(conn, images: list) -> list:
    """Fill library images ({type: entry, id}) with what a grid tile shows; entries without a thumbnail are left out."""
    ids = [image["id"] for image in images if image.get("type") == "entry"]
    if not ids:
        return images
    rows = {row["id"]: row for row in conn.execute(
        "SELECT e.id, e.title, e.creator, e.domain, a.path AS thumb_path, a.width, a.height,"
        " o.path AS original_path, o.bytes AS original_bytes"
        " FROM entries e LEFT JOIN assets a ON a.entry_id = e.id AND a.kind = 'thumbnail' AND a.position = 0"
        " LEFT JOIN assets o ON o.entry_id = e.id AND o.kind = 'original' AND o.position = 0"
        f" WHERE e.id IN ({', '.join('?' * len(ids))})", ids)}
    tiles = []
    for image in images:
        if image.get("type") != "entry":
            tiles.append(image)
            continue
        row = rows.get(image["id"])
        thumb = _thumb_ref(_grid_path(row)) if row else None
        if thumb:
            tiles.append({"type": "entry", "id": row["id"], "title": row["title"], "creator": row["creator"] or row["domain"],
                          "thumb": thumb, "width": row["width"], "height": row["height"]})
    return tiles


DEFAULTS_SLOT ='<script type="application/json" id="hb-defaults">{}</script>'


def with_defaults(html: str) -> str:
    """Fill the shell's defaults slot with this machine's view defaults so the UI starts from them."""
    payload = json.dumps(prefs.view_defaults()).replace("</", "<\\/")
    return html.replace(DEFAULTS_SLOT, DEFAULTS_SLOT.replace("{}", payload), 1)


class HyperbridgeAPI:
    """PyWebView JS bridge for Hyperbridge."""

    def get_accent(self) -> dict:
        """Return the palette derived from Hypervisor's accent, preset, and palette mode."""
        prefs_file = HYPERVISOR_DIR / "preferences.json"
        try:
            data = json.loads(prefs_file.read_text(encoding="utf-8"))
            theme_mode, gradient_map = resolve_theme_choice(data)
            if theme_mode == "preset" and gradient_map:
                preset = GRADIENT_MAPS.get(gradient_map) or data.get("userGradientMaps", {}).get(gradient_map)
                if preset:
                    return {key: preset[key] for key in ("accent", "warm", "cool", "comp")}
            accent = data.get("hypervisor-accent") or default_palette()["accent"]
            mode = data.get("hypervisor-palette-mode", "split")
            return build_palette_oklch(accent, mode)
        except Exception:
            palette = default_palette()
            palette.pop("semantics")
            return palette

    def get_stats(self) -> dict:
        """Return library totals, including how many entries are in no set; a fresh connection per call keeps threads independent."""
        conn = db.connect()
        try:
            entries = conn.execute("SELECT COUNT(*) FROM entries").fetchone()[0]
            unsorted = conn.execute(
                "SELECT COUNT(*) FROM entries e WHERE NOT EXISTS (SELECT 1 FROM set_entries se WHERE se.entry_id = e.id)").fetchone()[0]
        finally:
            conn.close()
        return {"entries": entries, "unsorted": unsorted}

    def get_storage(self) -> dict:
        """Return how much disk the library uses, by kind, and the machine's storage preferences."""
        conn = db.connect()
        try:
            usage = storage.usage(conn)
        finally:
            conn.close()
        return {**usage, "downscale": prefs.get("downscale_originals"), "edge": capture.DOWNSCALE_EDGE}

    def set_downscale(self, on: bool) -> dict:
        """Turn shrinking of very large new images on or off for this machine."""
        return {"downscale": prefs.set("downscale_originals", bool(on))["downscale_originals"]}

    def get_defaults(self) -> dict:
        """Return the view defaults each launch starts from on this machine."""
        return prefs.view_defaults()

    def set_default(self, key: str, value) -> dict:
        """Store one view default for the next launch; returns them all, or an error for a bad key or value."""
        if key not in prefs.VIEW_DEFAULTS:
            return {"ok": False, "error": "Unknown setting."}
        try:
            prefs.set(key, value)
        except ValueError as exc:
            return {"ok": False, "error": str(exc)}
        return {"ok": True, "defaults": prefs.view_defaults()}

    def list_entries(self, query: str = "", offset: int = 0, limit: int = 60, set_id: int | None = None,
                     group: str = "", tag: str = "", color: str = "", order: str = "", known: list | None = None,
                     seed: int = 0, unsorted: bool = False) -> dict:
        """Return a page of entries, newest first unless order is color, oldest, title, source or random; filtered by text, set, tag and color, and optionally grouped.

        known lists entry ids whose thumbnails the caller already holds; those entries come back with keep set and no thumb.
        seed fixes the random order so every page of one shuffle agrees. A set includes its subsets' entries.
        unsorted keeps only entries in no set or, with a set, the set's own entries that are in none of its subsets.
        """
        offset = max(0, int(offset or 0))
        limit = min(_MAX_PAGE, max(1, int(limit or 60)))
        group = group if group in _GROUPS else ""
        color = color if re.fullmatch(r"#[0-9a-fA-F]{6}", color or "") else ""
        kept = {int(item) for item in known or [] if str(item).isdigit()}
        match = _fts_query(query or "")
        clauses, params = [], []
        if match:
            clauses.append("e.id IN (SELECT rowid FROM entries_fts WHERE entries_fts MATCH ?)")
            params.append(match)
        if set_id and unsorted:
            clauses.append("e.id IN (SELECT entry_id FROM set_entries WHERE set_id = ?)"
                           " AND e.id NOT IN (SELECT se.entry_id FROM set_entries se JOIN sets s ON s.id = se.set_id WHERE s.parent_id = ?)")
            params += [int(set_id), int(set_id)]
        elif set_id:
            clauses.append(f"e.id IN (SELECT entry_id FROM set_entries WHERE set_id IN {sets.FAMILY})")
            params.append(int(set_id))
        elif unsorted:
            clauses.append("NOT EXISTS (SELECT 1 FROM set_entries se WHERE se.entry_id = e.id)")
        if tag:
            clauses.append(
                "e.id IN (SELECT et.entry_id FROM entry_tags et JOIN tags t ON t.id = et.tag_id WHERE t.name = ?)"
            )
            params.append(str(tag))
        if color:
            clauses.append("hb_swatch_near(e.swatches, ?)")
            params.append(color)
        where = "WHERE " + " AND ".join(clauses) if clauses else ""
        label, section = _GROUP_SQL.get(group, ("''", ""))
        if order == "random":
            ordering = f"hb_shuffle(e.id, {int(seed or 0)}), e.id"
        else:
            ordering = _COLOR_ORDER if order == "color" else _ORDERS.get(order, "e.created_at DESC, e.id DESC")
        # The page is picked from entries alone, then only its rows join their thumbnail and original.
        pick = f"SELECT e.id, {label} AS grp FROM entries e {where} ORDER BY {section + ', ' if section else ''}{ordering} LIMIT ? OFFSET ?"
        conn = db.connect()
        try:
            total = conn.execute(f"SELECT COUNT(*) FROM entries e {where}", params).fetchone()[0]
            picked = conn.execute(pick, [*params, limit, offset]).fetchall()
            ids = [row["id"] for row in picked]
            details = {row["id"]: row for row in conn.execute(
                "SELECT e.id, e.title, e.domain, e.state, e.year, e.creator, e.publisher, e.type,"
                " a.path AS thumb_path, a.width, a.height, o.path AS original_path, o.bytes AS original_bytes"
                " FROM entries e LEFT JOIN assets a ON a.entry_id = e.id AND a.kind = 'thumbnail' AND a.position = 0"
                " LEFT JOIN assets o ON o.entry_id = e.id AND o.kind = 'original' AND o.position = 0"
                f" WHERE e.id IN ({', '.join('?' * len(ids))})", ids).fetchall()} if ids else {}
            span = conn.execute(
                f"SELECT MIN(e.year_label), MAX(e.year_label) FROM entries e {where}{' AND' if where else ' WHERE'} e.year_label != ''",
                params).fetchone() if set_id or unsorted else None
        finally:
            conn.close()
        entries = []
        for item in picked:
            row = details.get(item["id"])
            if row is None:
                continue
            keep = row["id"] in kept and bool(_grid_path(row))
            entries.append({
                "id": row["id"], "title": row["title"], "domain": row["domain"],
                "state": row["state"], "thumb": None if keep else _thumb_ref(_grid_path(row)), "keep": keep,
                "width": row["width"], "height": row["height"],
                "group": swatches.family_name(item["grp"]) if group == "color" else item["grp"],
                "caption": [row[name] for name in ("creator", "publisher", "type", "year") if row[name]],
            })
        return {
            "entries": entries, "total": total,
            "years": list(span) if span and span[0] else [],
        }

    def recapture_entries(self, entry_ids: list) -> int:
        """Fetch the images of saved link entries again at full size; returns how many were queued."""
        conn = db.connect()
        try:
            return capture.requeue(conn, list(entry_ids or [])[:_MAX_BULK])
        finally:
            conn.close()

    def failed_count(self) -> int:
        """Return how many entries failed to capture."""
        conn = db.connect()
        try:
            return conn.execute("SELECT COUNT(*) FROM entries WHERE state = 'failed'").fetchone()[0]
        finally:
            conn.close()

    def retry_failed(self) -> int:
        """Capture every failed link entry again; returns how many were queued."""
        conn = db.connect()
        try:
            return capture.retry_failed(conn)
        except Exception as err:
            logger.warning("retry_failed failed: %s", err)
            return 0
        finally:
            conn.close()

    def get_entry(self, entry_id: int) -> dict | None:
        """Return one entry's fields, assets, tags and sets for the lightbox."""
        return library.get_entry(int(entry_id))

    def get_asset(self, asset_id: int) -> str | None:
        """Return a stored asset image as a data URI."""
        return library.get_asset_uri(int(asset_id))

    def update_entry(self, entry_id: int, fields: dict) -> dict | None:
        """Save edited fields; edited fields are recorded as manual."""
        try:
            return library.update_entry(int(entry_id), fields if isinstance(fields, dict) else {})
        except Exception as err:
            logger.warning("update_entry failed: %s", err)
            return None

    def discard_entry(self, entry_id: int) -> bool:
        """Delete an entry and its files."""
        try:
            return library.discard_entry(int(entry_id))
        except Exception as err:
            logger.warning("discard_entry failed: %s", err)
            return False

    def discard_entries(self, entry_ids: list) -> list:
        """Delete entries and their files in one transaction; returns the ids deleted."""
        try:
            return library.discard_entries([int(item) for item in list(entry_ids or [])[:_MAX_BULK]])
        except Exception as err:
            logger.warning("discard_entries failed: %s", err)
            return []

    def discover_images(self, url: str) -> dict:
        """List the usable images on a pasted page for adding to a set."""
        try:
            conn = db.connect()
            try:
                result = discover.discover(conn, (url or "").strip())
            finally:
                conn.close()
        except ValueError:
            return {"ok": False, "error": "Not a web link."}
        except Exception as err:
            logger.warning("discover_images failed: %s", err)
            return {"ok": False, "error": "Could not read that page."}
        return {"ok": True, **result}

    def add_discovered(self, urls: list, page_url: str, set_id: int | None = None, details: dict | None = None) -> dict:
        """Capture the chosen image URLs, crediting the page (or each image's own details), and place them in a set."""
        try:
            conn = db.connect()
            try:
                result = discover.add_candidates(conn, list(urls or [])[:_MAX_BULK], str(page_url or ""), set_id,
                                           details if isinstance(details, dict) else None)
            finally:
                conn.close()
        except Exception as err:
            logger.warning("add_discovered failed: %s", err)
            return {"ok": False, "error": "Could not add those images."}
        return {"ok": True, **result}

    def list_feed_sources(self) -> list:
        """Return the outside services Hyperbridge can or cannot follow."""
        return feed_sources.list_sources()

    def _feed_call(self, name, action, fallback):
        """Run a feed action on its own connection, returning the fallback on failure."""
        try:
            conn = db.connect()
            try:
                return action(conn)
            finally:
                conn.close()
        except Exception as err:
            logger.warning("%s failed: %s", name, err)
            return fallback

    def refresh_feed(self, replace: bool = False) -> dict:
        """Pull new images from the followed sources into the discovery feed, replacing the unseen ones when asked."""
        result = self._feed_call("refresh_feed", lambda conn: feed.refresh(conn, replace=bool(replace)), None)
        return {"ok": False, "error": "Could not refresh the feed."} if result is None else {"ok": True, **result}

    def list_feed(self, offset: int = 0, limit: int = 60, show_flagged: bool = False) -> dict:
        """Return unseen discovery feed items, how many were held back for AI labels, and whether a refresh is due."""
        return self._feed_call("list_feed", lambda conn: feed.list_items(conn, offset, limit, bool(show_flagged)),
                               {"items": [], "total": 0, "flagged": 0, "stale": False})

    def list_similar(self, set_id: int, offset: int = 0, limit: int = 60, show_flagged: bool = False) -> dict:
        """Return unseen feed items ranked by likeness to a set, with the set's leading terms and the AI-labeled count."""
        return self._feed_call("list_similar",
                               lambda conn: similar.list_items(conn, int(set_id), offset, limit, bool(show_flagged)),
                               {"items": [], "total": 0, "flagged": 0, "stale": False, "terms": []})

    def refresh_similar(self, set_id: int) -> dict:
        """Pull new feed images, favoring the followed sources closest to a set."""
        result = self._feed_call("refresh_similar", lambda conn: similar.refresh(conn, int(set_id)), None)
        return {"ok": False, "error": "Could not refresh the feed."} if result is None else {"ok": True, **result}

    def refresh_latest(self) -> dict:
        """Read the newest posts of the next batch of dated followed sources into the feed."""
        result = self._feed_call("refresh_latest", feed.refresh_latest, None)
        return {"ok": False, "error": "Could not check your sources."} if result is None else {"ok": True, **result}

    def list_latest(self, offset: int = 0, limit: int = 60, show_flagged: bool = False, since: str | None = None) -> dict:
        """Return unseen images from dated sources, newest posted first, each marked fresh when new since the given visit."""
        return self._feed_call("list_latest", lambda conn: feed.list_latest(conn, offset, limit, bool(show_flagged), since),
                               {"items": [], "total": 0, "flagged": 0, "stale": False})

    def latest_status(self) -> dict:
        """Return how many Latest images are new since the last visit."""
        return self._feed_call("latest_status", feed.latest_status, {"fresh": 0})

    def mark_latest_seen(self) -> str:
        """Record a Latest visit and return the one before it."""
        return self._feed_call("mark_latest_seen", feed.mark_latest_seen, "")

    def dismiss_feed(self, ids: list) -> int:
        """Hide feed items the Operator does not want."""
        return self._feed_call("dismiss_feed", lambda conn: feed.dismiss(conn, list(ids or [])[:_MAX_BULK]), 0)

    def accept_feed(self, ids: list, set_id: int | None = None) -> dict:
        """Save the chosen feed items to the library and optionally place them in a set."""
        result = self._feed_call("accept_feed", lambda conn: feed.accept(conn, list(ids or [])[:_MAX_BULK], set_id), None)
        return {"ok": False, "error": "Could not save those images."} if result is None else {"ok": True, **result}

    def list_followed(self) -> list:
        """Return the Are.na channels and users followed for the discovery feed."""
        return self._feed_call("list_followed", arena.list_followed, [])

    def follow_source(self, url: str) -> dict:
        """Follow an Are.na channel or user link, a Pinterest board, a Tumblr blog, or a site's RSS feed for the discovery feed."""
        try:
            conn = db.connect()
            try:
                item = _follower(str(url or "").strip())(conn, str(url or ""), capture.default_fetcher())
                sources.settle_followed(conn)
                return {"ok": True, "item": item}
            finally:
                conn.close()
        except ValueError as err:
            return {"ok": False, "error": str(err)}
        except Exception as err:
            logger.warning("follow_source failed: %s", err)
            return {"ok": False, "error": "Could not follow that link."}

    def next_follow_offer(self) -> dict | None:
        """Return the one suggested source Discover should offer to follow, {url, label, keeps}, or None."""
        if prefs.get("discover_new_sources") == "off":
            return None
        return self._feed_call("next_follow_offer", lambda conn: sources.next_offer(
            conn, prefs.get("discover_offer_keeps"), prefs.get("discover_drop_skips")), None)

    def answer_follow_offer(self, url: str, yes: bool) -> dict:
        """Follow an offered source on yes, or turn it down for good on no."""
        try:
            conn = db.connect()
            try:
                def follow(conn, link):
                    return _follower(link)(conn, link, capture.default_fetcher())
                return dict(sources.answer(conn, str(url or ""), bool(yes), follow), ok=True)
            finally:
                conn.close()
        except ValueError as err:
            return {"ok": False, "error": str(err)}
        except Exception as err:
            logger.warning("answer_follow_offer failed: %s", err)
            return {"ok": False, "error": "Could not follow that source."}

    def unfollow_source(self, source_id: int) -> bool:
        """Stop following a source."""
        return self._feed_call("unfollow_source", lambda conn: arena.unfollow(conn, source_id), False)

    def trail_hops(self, ref: dict) -> dict:
        """Return the places an image ({entry} or {feed} id) leads to from the library and stored fields, with no requests."""
        return self._feed_call("trail_hops", lambda conn: trail.hops(conn, dict(ref or {}), capture.default_fetcher()),
                               {"hops": []})

    def trail_check(self, ref: dict, trail_id: str) -> dict:
        """Check an image's unchecked places on other sites, one paced request each, within the trail's budget."""
        return self._feed_call("trail_check", lambda conn: trail.check(conn, dict(ref or {}), str(trail_id),
                                                                       capture.default_fetcher()), {"hops": [], "left": 0})

    def trail_images(self, place: dict, trail_id: str, more: bool = False) -> dict:
        """Return a place's images for a trail step, reading its next page when more is set."""
        def read(conn):
            result = trail.images(conn, dict(place or {}), str(trail_id), capture.default_fetcher(), bool(more))
            result["images"] = _with_entry_tiles(conn, result["images"])
            return result
        return self._feed_call("trail_images", read, {"images": [], "more": False, "count": 0, "state": "failed", "places": []})

    def trail_save(self, feed_ids: list, set_id: int | None = None) -> dict:
        """Keep trail images in the library, optionally placing them in a set."""
        ids = list(feed_ids if isinstance(feed_ids, (list, tuple)) else [feed_ids])[:_MAX_BULK]
        result = self._feed_call("trail_save", lambda conn: trail.save(conn, ids, set_id), None)
        return {"ok": False, "error": "Could not keep those images."} if result is None else {"ok": True, **result}

    def confirm_creator(self, name: str, url: str, creator_id: int | None = None) -> dict:
        """Link a profile link to a creator (made from the name when new) after the Operator says they are the same person."""
        result = self._feed_call("confirm_creator", lambda conn: creators.confirm(
            conn, str(name or ""), str(url or ""), int(creator_id) if creator_id else None), None)
        return {"ok": False, "error": "Could not link that creator."} if result is None else {"ok": True, "creator": result}

    def reject_creator(self, name: str, url: str) -> bool:
        """Remember that a profile link is not the named creator so it is not suggested again."""
        return self._feed_call("reject_creator", lambda conn: creators.reject(conn, str(name or ""), str(url or "")), False)

    def toggle_fullscreen(self) -> bool:
        """Switch the window between fullscreen and windowed; returns whether it is now fullscreen."""
        try:
            webview.windows[0].toggle_fullscreen()
            return True
        except Exception as err:
            logger.warning("toggle_fullscreen failed: %s", err)
            return False

    def list_tags(self) -> list:
        """Return every tag with its entry count."""
        return library.list_tags()

    def add_tags(self, entry_ids: list, tags) -> int:
        """Add tags to the given entries and return how many entries were tagged."""
        try:
            return library.add_tags(list(entry_ids or [])[:_MAX_BULK], tags)
        except Exception as err:
            logger.warning("add_tags failed: %s", err)
            return 0

    def remove_tags(self, entry_ids: list, name: str) -> int:
        """Take one tag off the given entries and return how many lost it."""
        try:
            return library.remove_tags(list(entry_ids or [])[:_MAX_BULK], name)
        except Exception as err:
            logger.warning("remove_tags failed: %s", err)
            return 0

    def create_tag(self, name: str) -> dict:
        """Add a term to the tag vocabulary."""
        try:
            return library.create_tag(name)
        except Exception as err:
            logger.warning("create_tag failed: %s", err)
            return {"ok": False, "error": "Could not add the tag."}

    def tag_counts(self, entry_ids: list) -> dict:
        """Return how many of the given entries carry each tag."""
        try:
            return library.tag_counts(list(entry_ids or [])[:_MAX_BULK])
        except Exception as err:
            logger.warning("tag_counts failed: %s", err)
            return {}

    def rename_tag(self, old: str, new: str) -> dict:
        """Rename a tag everywhere, merging it into another tag when the new name already exists."""
        try:
            return library.rename_tag(old, new)
        except Exception as err:
            logger.warning("rename_tag failed: %s", err)
            return {"ok": False, "error": "Could not rename the tag."}

    def delete_tag(self, name: str) -> int:
        """Remove a tag from every entry and return how many entries had it."""
        try:
            return library.delete_tag(name)
        except Exception as err:
            logger.warning("delete_tag failed: %s", err)
            return 0

    def tidy_tags(self, apply: bool = False) -> dict:
        """Preview, or with apply carry out, deleting number-only tags and merging plurals into their singulars."""
        try:
            return library.tidy_tags(bool(apply))
        except Exception as err:
            logger.warning("tidy_tags failed: %s", err)
            return {"numbers": [], "merges": [], "error": "Could not tidy tags."}

    def delete_single_use_tags(self) -> int:
        """Remove every tag only one entry carries and return how many tags were removed."""
        try:
            return library.delete_single_use_tags()
        except Exception as err:
            logger.warning("delete_single_use_tags failed: %s", err)
            return 0

    def list_sets(self) -> list:
        """Return every set with its count, pin, last-change time, cover image and palette."""
        result = sets.list_sets()
        for item in result:
            item["cover"] = _thumb_ref(item.pop("cover_path"))
        return result

    def pin_set(self, set_id: int, pinned: bool) -> bool:
        """Pin or unpin a set as a tab."""
        return sets.set_pinned(int(set_id), bool(pinned))

    def create_set(self, name: str, description: str = "", tags=None, parent_id: int | None = None) -> dict:
        """Create a set, with optional tags for Find similar, or a subset of the top-level set parent_id."""
        return sets.create_set(name, description, tags, int(parent_id) if parent_id else None)

    def rename_set(self, set_id: int, name: str, description: str | None = None, tags=None) -> dict:
        """Rename a set and optionally replace its description and tags."""
        return sets.rename_set(int(set_id), name, description, tags)

    def set_cover(self, set_id: int, entry_id: int | None = None) -> bool:
        """Make an entry in the set its cover; with no entry the newest image is the cover again."""
        return sets.set_cover(int(set_id), int(entry_id) if entry_id else None)

    def delete_set(self, set_id: int) -> bool:
        """Delete a set; its entries stay in the library."""
        return sets.delete_set(int(set_id))

    def place_entry(self, entry_id: int, set_id: int) -> bool:
        """Place an entry in a set."""
        return sets.place(int(entry_id), int(set_id))

    def remove_entry(self, entry_id: int, set_id: int) -> bool:
        """Take an entry out of a set."""
        return sets.remove(int(entry_id), int(set_id))

    def place_entries(self, entry_ids: list, set_id: int) -> int:
        """Place entries in a set in one transaction and return how many are in it."""
        try:
            return sets.place_many([int(item) for item in list(entry_ids or [])[:_MAX_BULK]], int(set_id))
        except Exception as err:
            logger.warning("place_entries failed: %s", err)
            return 0

    def move_entries(self, entry_ids: list, set_id: int) -> int:
        """Sort entries into a subset, or back to its parent's unsorted pile, and return how many are in it."""
        try:
            return sets.move_many([int(item) for item in list(entry_ids or [])[:_MAX_BULK]], int(set_id))
        except Exception as err:
            logger.warning("move_entries failed: %s", err)
            return 0

    def remove_entries(self, entry_ids: list, set_id: int) -> int:
        """Take entries out of a set and its subsets in one transaction and return how many were removed."""
        try:
            return sets.remove_many([int(item) for item in list(entry_ids or [])[:_MAX_BULK]], int(set_id))
        except Exception as err:
            logger.warning("remove_entries failed: %s", err)
            return 0

    def list_boards(self) -> list:
        """Return every scratch board, most recently touched first."""
        return boards.list_boards()

    def create_board(self, name: str = "") -> dict:
        """Create an empty scratch board."""
        return boards.create_board(name)

    def get_board(self, board_id: int) -> dict | None:
        """Return a board's document plus the grid tiles and palettes of the library images on it."""
        board = boards.get_board(int(board_id))
        if board is not None:
            board["tiles"] = self.board_tiles(boards.entry_ids(board["doc"]))
        return board

    def board_tiles(self, entry_ids: list) -> list:
        """Return a tile (thumbnail, size, title, palette) for each entry id that still exists."""
        ids = [int(item) for item in list(entry_ids or [])[:_MAX_BULK] if str(item).isdigit()]
        if not ids:
            return []
        conn = db.connect()
        try:
            tiles = _with_entry_tiles(conn, [{"type": "entry", "id": item} for item in ids])
            palettes = {row["id"]: swatches.parse(row["swatches"]) for row in conn.execute(
                f"SELECT id, swatches FROM entries WHERE id IN ({', '.join('?' * len(ids))})", ids)}
        finally:
            conn.close()
        for tile in tiles:
            tile["swatches"] = palettes.get(tile["id"], [])
        return tiles

    def save_board(self, board_id: int, doc) -> dict:
        """Replace a board's JSON Canvas document."""
        try:
            return boards.save_board(int(board_id), doc)
        except Exception as err:
            logger.warning("save_board failed: %s", err)
            return {"ok": False, "error": "That board could not be saved."}

    def add_to_board(self, board_id: int, entry_ids: list) -> dict:
        """Place library images on a board below what is already there."""
        try:
            return boards.add_entries(int(board_id), self.board_tiles(entry_ids))
        except Exception as err:
            logger.warning("add_to_board failed: %s", err)
            return {"ok": False, "error": "Could not add to that board."}

    def rename_board(self, board_id: int, name: str) -> dict:
        """Rename a scratch board."""
        return boards.rename_board(int(board_id), name)

    def delete_board(self, board_id: int) -> bool:
        """Clear a scratch board; its images stay in the library."""
        return boards.delete_board(int(board_id))

    def promote_board(self, board_id: int, name: str, order: list | None = None) -> dict:
        """Turn a board's images into a set in the given reading order, then delete the board."""
        try:
            ids = [int(item) for item in list(order or [])[:_MAX_BULK] if str(item).isdigit()]
            return boards.promote_board(int(board_id), name, ids)
        except Exception as err:
            logger.warning("promote_board failed: %s", err)
            return {"ok": False, "error": "Could not promote that board."}

    def list_colors(self) -> list:
        """Return every saved color, newest first, each with the thumbnail tile of its source image when it has one."""
        saved = colors.list_colors()
        tiles = {tile["id"]: tile for tile in self.board_tiles([item["entry_id"] for item in saved if item["entry_id"]])}
        for item in saved:
            tile = tiles.get(item["entry_id"])
            item["source"] = {"title": tile.get("title") or "Untitled", "thumb": tile.get("thumb")} if tile else None
        return saved

    def save_color(self, hex_value: str, name: str = "", entry_id: int | None = None) -> dict:
        """Save a hex color, optionally named and linked to the library image it came from."""
        try:
            return colors.save_color(hex_value, name, int(entry_id) if str(entry_id).isdigit() else None)
        except Exception as err:
            logger.warning("save_color failed: %s", err)
            return {"ok": False, "error": "Could not save that color."}

    def rename_color(self, color_id: int, name: str) -> dict:
        """Set or clear a saved color's name."""
        return colors.rename_color(int(color_id), name)

    def delete_color(self, color_id: int) -> bool:
        """Delete a saved color."""
        return colors.delete_color(int(color_id))

    def save_asset(self, asset_id: int) -> str:
        """Ask where to save one asset and copy it there; returns saved, cancelled or failed."""
        found = library.asset_file(int(asset_id))
        if found is None:
            return "failed"
        source, name = found
        try:
            chosen = webview.windows[0].create_file_dialog(
                webview.SAVE_DIALOG, save_filename=name
            )
            if not chosen:
                return "cancelled"
            dest = chosen if isinstance(chosen, str) else chosen[0]
            shutil.copyfile(source, dest)
            return "saved"
        except Exception as err:
            logger.warning("save_asset failed: %s", err)
            return "failed"

    def save_entry_assets(self, entry_id: int) -> dict:
        """Ask for a folder and copy every asset of an entry into it."""
        files = library.entry_files(int(entry_id))
        if not files:
            return {"status": "failed", "count": 0}
        try:
            chosen = webview.windows[0].create_file_dialog(webview.FOLDER_DIALOG)
            if not chosen:
                return {"status": "cancelled", "count": 0}
            folder = chosen if isinstance(chosen, str) else chosen[0]
            return {"status": "saved", "count": library.copy_files(files, folder)}
        except Exception as err:
            logger.warning("save_entry_assets failed: %s", err)
            return {"status": "failed", "count": 0}

    def save_entries_assets(self, entry_ids: list) -> dict:
        """Ask for a folder and copy every asset of the given entries into it."""
        try:
            files = library.entries_files(entry_ids or [])
            if not files:
                return {"status": "failed", "count": 0}
            chosen = webview.windows[0].create_file_dialog(webview.FOLDER_DIALOG)
            if not chosen:
                return {"status": "cancelled", "count": 0}
            folder = chosen if isinstance(chosen, str) else chosen[0]
            return {"status": "saved", "count": library.copy_files(files, folder)}
        except Exception as err:
            logger.warning("save_entries_assets failed: %s", err)
            return {"status": "failed", "count": 0}

    def export_library(self) -> dict:
        """Ask where to save and write the whole library as one zip; returns status and counts."""
        try:
            name = f"hyperbridge-library-{time.strftime('%Y%m%d')}.zip"
            chosen = webview.windows[0].create_file_dialog(
                webview.SAVE_DIALOG, save_filename=name, file_types=("Hyperbridge library (*.zip)",)
            )
            if not chosen:
                return {"status": "cancelled"}
            dest = chosen if isinstance(chosen, str) else chosen[0]
            conn = db.connect()
            try:
                return {"status": "saved", **transfer.export_library(conn, dest)}
            finally:
                conn.close()
        except Exception as err:
            logger.warning("export_library failed: %s", err)
            return {"status": "failed", "error": "Could not export the library."}

    def import_library(self) -> dict:
        """Ask for a library zip and merge it in; entries already present are skipped."""
        try:
            chosen = webview.windows[0].create_file_dialog(
                webview.OPEN_DIALOG, file_types=("Hyperbridge library (*.zip)",)
            )
            if not chosen:
                return {"status": "cancelled"}
            source = chosen if isinstance(chosen, str) else chosen[0]
            conn = db.connect()
            try:
                return {"status": "imported", **transfer.import_library(conn, source)}
            finally:
                conn.close()
        except transfer.TransferError as err:
            return {"status": "failed", "error": str(err)}
        except Exception as err:
            logger.warning("import_library failed: %s", err)
            return {"status": "failed", "error": "Could not import that library."}

    def start_share(self) -> dict:
        """Open a short-lived read-only share on the local network; returns its address, code and lifetime."""
        try:
            current = getattr(self, "_share", None)
            if current is not None:
                current.stop()
            self._share = lan.Share()
            return {"status": "sharing", "address": self._share.address, "addresses": self._share.addresses,
                    "code": self._share.code,
                    "seconds": lan.SHARE_SECONDS}
        except Exception as err:
            logger.warning("start_share failed: %s", err)
            return {"status": "failed", "error": "Could not start sharing."}

    def stop_share(self) -> dict:
        """Close the share if one is open."""
        current = getattr(self, "_share", None)
        if current is not None:
            current.stop()
            self._share = None
        return {"status": "stopped"}

    def fetch_from_share(self, address: str, code: str) -> dict:
        """Fetch the entries this library lacks from another machine that is sharing."""
        try:
            conn = db.connect()
            try:
                return {"status": "imported", **lan.fetch(conn, address, code)}
            finally:
                conn.close()
        except (lan.LanError, transfer.TransferError) as err:
            return {"status": "failed", "error": str(err)}
        except Exception as err:
            logger.warning("fetch_from_share failed: %s", err)
            return {"status": "failed", "error": "Could not fetch from that machine."}

    def _sync(self):
        machines = getattr(self, "sync", None)
        if machines is None:
            raise lan.LanError("Sync is not running.")
        return machines

    def sync_busy(self) -> dict:
        """Whether this machine is syncing now, as the initiator or as the machine being read from."""
        machines = getattr(self, "sync", None)
        arrivals = dict(machines.arrivals) if machines else {"added": 0, "changed": 0, "source": ""}
        return {"status": "ok", "syncing": bool(machines and machines.syncing()), "arrivals": arrivals}

    def sync_status(self) -> dict:
        """This machine, its pairing window and the machines found on the network."""
        try:
            return {"status": "ok", **self._sync().status()}
        except Exception as err:
            logger.warning("sync_status failed: %s", err)
            return {"status": "failed", "error": "Sync is not available."}

    def start_pairing(self) -> dict:
        """Open a pairing window and return its code."""
        try:
            return {"status": "ok", **self._sync().start_pairing()}
        except Exception as err:
            logger.warning("start_pairing failed: %s", err)
            return {"status": "failed", "error": "Could not open pairing."}

    def stop_pairing(self) -> dict:
        """Close the pairing window."""
        try:
            self._sync().stop_pairing()
            return {"status": "ok"}
        except Exception as err:
            logger.warning("stop_pairing failed: %s", err)
            return {"status": "failed", "error": "Could not close pairing."}

    def pair_with(self, machine_id: str, code: str) -> dict:
        """Pair with a machine that is showing a pairing code."""
        try:
            return {"status": "ok", **self._sync().pair(str(machine_id), code)}
        except lan.LanError as err:
            return {"status": "failed", "error": str(err)}
        except Exception as err:
            logger.warning("pair_with failed: %s", err)
            return {"status": "failed", "error": "Could not pair with that machine."}

    def sync_with(self, machine_id: str) -> dict:
        """Pull a paired machine's new entries and ask it to pull ours."""
        try:
            return {"status": "ok", **self._sync().sync_with(str(machine_id))}
        except (lan.LanError, transfer.TransferError) as err:
            return {"status": "failed", "error": str(err)}
        except Exception as err:
            logger.warning("sync_with failed: %s", err)
            return {"status": "failed", "error": "Could not sync with that machine."}

    def new_phone_token(self) -> dict:
        """Create (or replace) the phone capture token and return it once."""
        try:
            return {"status": "ok", "token": self._sync().store.new_phone_token()}
        except Exception as err:
            logger.warning("new_phone_token failed: %s", err)
            return {"status": "failed", "error": "Could not create the phone token."}

    def clear_phone_token(self) -> dict:
        """Turn phone capture off by forgetting the token."""
        try:
            self._sync().store.clear_phone_token()
            return {"status": "ok"}
        except Exception as err:
            logger.warning("clear_phone_token failed: %s", err)
            return {"status": "failed", "error": "Could not turn phone capture off."}

    def new_browser_token(self) -> dict:
        """Create (or replace) the browser bookmarklet token and return it once, with the port it sends to."""
        try:
            sync_state = self._sync()
            return {"status": "ok", "token": sync_state.store.new_token("browser"), "port": sync_state.port}
        except Exception as err:
            logger.warning("new_browser_token failed: %s", err)
            return {"status": "failed", "error": "Could not create the bookmarklet."}

    def clear_browser_token(self) -> dict:
        """Turn browser capture off by forgetting the bookmarklet token."""
        try:
            self._sync().store.clear_token("browser")
            return {"status": "ok"}
        except Exception as err:
            logger.warning("clear_browser_token failed: %s", err)
            return {"status": "failed", "error": "Could not turn browser capture off."}

    def unpair(self, machine_id: str) -> dict:
        """Forget a paired machine on this side."""
        try:
            self._sync().store.remove(str(machine_id))
            return {"status": "ok"}
        except Exception as err:
            logger.warning("unpair failed: %s", err)
            return {"status": "failed", "error": "Could not unpair."}

    def add_image_data(self, data: str, name: str = "") -> dict:
        """Create an entry from a pasted image sent as base64 text."""
        try:
            body = base64.b64decode(str(data or "").split(",", 1)[-1], validate=False)
            return self._store_image_bytes(body, name)
        except Exception as err:
            logger.warning("add_image_data failed: %s", err)
            return {"ok": False, "error": "Could not add that image."}

    def _store_image_bytes(self, body: bytes, name: str) -> dict:
        if len(body) > capture.MAX_FILE_BYTES:
            return {"ok": False, "error": "That image is too large."}
        conn = db.connect()
        try:
            result = capture.add_image(conn, body, name)
        except capture.CaptureError:
            return {"ok": False, "error": "That is not a usable image."}
        finally:
            conn.close()
        return {"ok": True, "entry_id": result["entry_id"]}

    def begin_video(self, name: str = "") -> dict:
        """Open a clip for a dropped or pasted video the page is decoding into frames."""
        return {"ok": True, "clip_id": video.begin(name)}

    def fetch_video(self, url: str) -> dict:
        """Download a video link and open a clip for it; returns the clip id and the URL the page decodes from."""
        link = str(url or "").strip()
        try:
            relative = video.fetch_to_incoming(link)
        except Exception as err:  # noqa: BLE001 - any fetch failure is reported to the page
            logger.info("fetch_video failed: %s", err)
            return {"ok": False, "error": capture.failure_reason(capture.error_text(err)) or "Could not download that video."}
        address = thumbserver.url_for(relative)
        if not address:
            (db.data_dir() / relative).unlink(missing_ok=True)
            return {"ok": False, "error": "Could not open that video."}
        name = unquote(urlsplit(link).path.rsplit("/", 1)[-1])
        return {"ok": True, "clip_id": video.begin(name, link, relative), "url": address}

    def add_video_frames(self, clip_id: str, frames: list) -> dict:
        """Add a batch of frames (base64 image data) to an open clip."""
        try:
            bodies = [base64.b64decode(str(item or "").split(",", 1)[-1], validate=False) for item in frames or []]
            return {"ok": True, "frames": video.add_frames(str(clip_id), bodies)}
        except Exception as err:  # noqa: BLE001 - the page cancels the clip on any failure
            logger.info("add_video_frames failed: %s", err)
            video.cancel(str(clip_id))
            return {"ok": False, "error": "The video is too long or too large to save."}

    def finish_video(self, clip_id: str, durations: list) -> dict:
        """Encode an open clip as an animated webp entry."""
        conn = db.connect()
        try:
            result = video.finish(conn, str(clip_id), [int(value) for value in durations or []])
            return {"ok": True, "entry_id": result["entry_id"]}
        except Exception as err:  # noqa: BLE001 - any failure is reported to the page
            logger.warning("finish_video failed: %s", err)
            return {"ok": False, "error": "Could not save that video."}
        finally:
            conn.close()

    def cancel_video(self, clip_id: str) -> dict:
        """Close an open clip without saving it."""
        video.cancel(str(clip_id))
        return {"ok": True}

    def add_image_paths(self, paths: list) -> dict:
        """Create an entry for each image file path; non-images are skipped and counted, and videos are left to the page."""
        added = skipped = 0
        conn = db.connect()
        try:
            for path in paths or []:
                if video.video_suffix(path):
                    continue
                try:
                    capture.add_image_file(conn, path)
                    added += 1
                except Exception as err:  # noqa: BLE001 - one bad file does not stop the batch
                    logger.info("image drop skipped: %s", err)
                    skipped += 1
        finally:
            conn.close()
        return {"ok": added > 0, "added": added, "skipped": skipped}

    def add_link(self, url: str) -> dict:
        """Capture a link: create a pending entry and queue its capture job."""
        try:
            conn = db.connect()
            try:
                result = capture.add_link(conn, (url or "").strip())
            finally:
                conn.close()
        except ValueError:
            return {"ok": False, "error": "Not a web link."}
        except Exception as err:
            logger.warning("add_link failed: %s", err)
            return {"ok": False, "error": "Could not capture that link."}
        return {"ok": True, "entry_id": result["entry_id"], "already_captured": result["already_captured"]}


def _start_theme_watcher(window, api):
    """Poll Hypervisor's preferences.json and re-sync the accent when it changes."""
    prefs_file = HYPERVISOR_DIR / "preferences.json"
    last_mtime = prefs_file.stat().st_mtime if prefs_file.exists() else 0

    def _watch():
        nonlocal last_mtime
        while True:
            time.sleep(2)
            try:
                if not prefs_file.exists():
                    continue
                mtime = prefs_file.stat().st_mtime
                if mtime != last_mtime:
                    last_mtime = mtime
                    payload = (
                        json.dumps(api.get_accent())
                        .replace("\\", "\\\\")
                        .replace("`", "\`")
                        .replace("${", "\${")
                    )
                    window.evaluate_js(
                        f"if(window.applyAccent)window.applyAccent(JSON.parse(`{payload}`))"
                    )
            except Exception:
                pass

    threading.Thread(target=_watch, daemon=True).start()


def _run_backfills():
    """Repair and fill in saved entries in one background pass: local fixes first, then outside lookups."""
    conn = db.connect()
    try:
        backfill.run_all(conn, settle=5)
    finally:
        conn.close()


def _watch_drops(window, api):
    """Turn files dropped on the window into entries and tell the page how many landed."""
    from webview.dom import DOMEventHandler

    def on_drop(event):
        files = (event.get("dataTransfer") or {}).get("files") or []
        paths = [item.get("pywebviewFullPath") for item in files if item.get("pywebviewFullPath")]
        if not paths:
            return
        result = api.add_image_paths(paths)
        window.evaluate_js(
            "document.dispatchEvent(new CustomEvent('hyperbridge:dropped', {detail: %s}))" % json.dumps(result)
        )

    window.dom.document.events.dragover += DOMEventHandler(lambda event: None, True, True)
    window.dom.document.events.drop += DOMEventHandler(on_drop, True, True)


def main():
    logger.info("hyperbridge starting")
    run_state.set_app_id("hyperbridge")
    conn = db.init_library()
    conn.close()
    capture.Worker(screenshotter=screenshot.capture_page).start()
    thumbserver.start()
    video.clear_incoming()
    threading.Thread(target=_run_backfills, daemon=True).start()

    api = HyperbridgeAPI()
    try:
        api.sync = sync.Sync(port=sync.INBOX_PORT)
    except Exception:  # noqa: BLE001 - the library works without sync
        logger.exception("sync failed to start")
    icon_path = str(ICON_FILE) if ICON_FILE.exists() else None

    window = webview.create_window(
        WINDOW_TITLE,
        html=with_defaults(HTML),
        js_api=api,
        width=1200,
        height=800,
        min_size=(720, 480),
        maximized=True,
        background_color="#000000",
    )
    run_state.register("hyperbridge", window, logger)

    def on_start():
        time.sleep(0.5)
        apply_window_chrome(WINDOW_TITLE, ICON_FILE, logger)
        _start_theme_watcher(window, api)
        try:
            _watch_drops(window, api)
        except Exception:  # noqa: BLE001 - paste and link capture still work without drop support
            logger.exception("drop handler failed to register")
        logger.info("hyperbridge ready")

    webview.start(on_start, icon=icon_path, debug=False)
    if getattr(api, "sync", None):
        api.sync.stop()
    logger.info("hyperbridge shutdown")


if __name__ == "__main__":
    main()
