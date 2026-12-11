"""Sets: named groups of entries. Placing an entry in a set never copies or moves its files.

A top-level set may hold subsets one level deep; a parent's entries include its subsets' entries.
"""

import json
import sqlite3
from datetime import datetime

from bridge.core import db
from bridge.library import swatches

MAX_NAME = 100
MAX_DESCRIPTION = 200
PALETTE_SIZE = 5
MAX_TAGS = 12
MAX_TAG = 60
# Ids of a set and its subsets; takes the set id as its one parameter.
FAMILY = "(SELECT id FROM sets WHERE ? IN (id, parent_id))"


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _clean(name) -> str:
    return " ".join(str(name or "").split())[:MAX_NAME]


def _clean_description(text) -> str:
    return " ".join(str(text or "").split())[:MAX_DESCRIPTION]


def clean_tags(value) -> list[str]:
    """Return a set's tags from a list or a comma-separated string: trimmed, deduplicated ignoring case, capped."""
    items = value.split(",") if isinstance(value, str) else list(value or [])
    found, seen = [], set()
    for item in items:
        tag = " ".join(str(item or "").split())[:MAX_TAG]
        if tag and tag.lower() not in seen:
            seen.add(tag.lower())
            found.append(tag)
    return found[:MAX_TAGS]


def parse_tags(text) -> list[str]:
    """Read a set's stored tags column; anything unreadable counts as no tags."""
    try:
        return clean_tags(json.loads(text or "[]"))
    except (ValueError, TypeError):
        return []


def _row(conn, set_id: int) -> dict | None:
    row = conn.execute(
        "SELECT s.id, s.name, s.description, s.tags, s.pinned, s.parent_id,"
        f" (SELECT COUNT(DISTINCT se.entry_id) FROM set_entries se WHERE se.set_id IN {FAMILY}) AS count"
        " FROM sets s WHERE s.id = ?", (set_id, set_id)
    ).fetchone()
    return dict(row, tags=parse_tags(row["tags"])) if row else None


def _palette(rows) -> list[str]:
    """Pick up to PALETTE_SIZE colors: the lead swatch of each newest entry, topped up from the newest entry's own."""
    colors: list[str] = []
    for row in rows:
        values = swatches.parse(row["swatches"])
        if values and values[0] not in colors:
            colors.append(values[0])
    if rows and len(colors) < PALETTE_SIZE:
        for value in swatches.parse(rows[0]["swatches"]):
            if value not in colors:
                colors.append(value)
    return colors[:PALETTE_SIZE]


def list_sets() -> list[dict]:
    """Return every set, ordered by name, with its parent, entry count, unsorted count, pin, last-change time, cover and palette.

    A parent's count, cover and palette cover its subsets too; unsorted counts its entries in none of its subsets.
    The cover is the chosen entry while it is still in the set with a thumbnail, else the newest placed image.
    """
    conn = db.connect()
    try:
        rows = conn.execute(
            "SELECT s.id, s.name, s.description, s.tags, s.pinned, s.updated_at, s.cover_uid, s.parent_id,"
            " COUNT(DISTINCT se.entry_id) AS count, MAX(se.placed_at) AS placed_at,"
            " (SELECT COUNT(*) FROM set_entries own WHERE own.set_id = s.id AND own.entry_id NOT IN"
            "  (SELECT sub.entry_id FROM set_entries sub JOIN sets child ON child.id = sub.set_id WHERE child.parent_id = s.id)) AS unsorted"
            " FROM sets s LEFT JOIN set_entries se ON se.set_id IN (SELECT id FROM sets member WHERE s.id IN (member.id, member.parent_id))"
            " GROUP BY s.id ORDER BY s.name COLLATE NOCASE"
        ).fetchall()
        result = []
        for row in rows:
            newest = conn.execute(
                "SELECT e.swatches, a.path AS thumb_path FROM set_entries se JOIN entries e ON e.id = se.entry_id"
                " LEFT JOIN assets a ON a.entry_id = e.id AND a.kind = 'thumbnail' AND a.position = 0"
                f" WHERE se.set_id IN {FAMILY} ORDER BY se.placed_at DESC, e.id DESC LIMIT ?", (row["id"], PALETTE_SIZE)
            ).fetchall()
            chosen = conn.execute(
                "SELECT e.id, a.path AS thumb_path FROM set_entries se JOIN entries e ON e.id = se.entry_id"
                " JOIN assets a ON a.entry_id = e.id AND a.kind = 'thumbnail' AND a.position = 0"
                f" WHERE se.set_id IN {FAMILY} AND e.uid = ? LIMIT 1", (row["id"], row["cover_uid"])
            ).fetchone() if row["cover_uid"] else None
            cover = chosen["thumb_path"] if chosen else next((item["thumb_path"] for item in newest if item["thumb_path"]), None)
            result.append({
                "id": row["id"], "name": row["name"], "description": row["description"], "tags": parse_tags(row["tags"]), "count": row["count"],
                "parent_id": row["parent_id"], "unsorted": row["unsorted"],
                "pinned": bool(row["pinned"]), "updated": max(row["updated_at"] or "", row["placed_at"] or ""),
                "cover_path": cover, "cover_entry_id": chosen["id"] if chosen else None, "palette": _palette(newest),
            })
        return result
    finally:
        conn.close()


def create_set(name, description="", tags=None, parent_id=None) -> dict:
    """Create a set, or a subset of the top-level set parent_id; returns {"ok": True, "set": {...}} or {"ok": False, "error": "..."}."""
    name = _clean(name)
    if not name:
        return {"ok": False, "error": "Name the set."}
    conn = db.connect()
    try:
        if parent_id is not None:
            parent = _row(conn, parent_id)
            if parent is None:
                return {"ok": False, "error": "Set not found."}
            if parent["parent_id"] is not None:
                return {"ok": False, "error": "A subset cannot hold subsets."}
        try:
            cursor = conn.execute(
                "INSERT INTO sets (name, description, tags, parent_id, created_at) VALUES (?, ?, ?, ?, ?)",
                (name, _clean_description(description), json.dumps(clean_tags(tags)), parent_id, _now()),
            )
        except sqlite3.IntegrityError:
            return {"ok": False, "error": "That set exists."}
        return {"ok": True, "set": _row(conn, cursor.lastrowid)}
    finally:
        conn.close()


def rename_set(set_id: int, name, description=None, tags=None) -> dict:
    """Rename a set and, when given, replace its description and tags; same result shape as create_set."""
    name = _clean(name)
    if not name:
        return {"ok": False, "error": "Name the set."}
    conn = db.connect()
    try:
        if _row(conn, set_id) is None:
            return {"ok": False, "error": "Set not found."}
        try:
            if description is None:
                conn.execute("UPDATE sets SET name = ?, updated_at = ? WHERE id = ?", (name, _now(), set_id))
            else:
                conn.execute(
                    "UPDATE sets SET name = ?, description = ?, updated_at = ? WHERE id = ?",
                    (name, _clean_description(description), _now(), set_id),
                )
            if tags is not None:
                conn.execute("UPDATE sets SET tags = ?, updated_at = ? WHERE id = ?", (json.dumps(clean_tags(tags)), _now(), set_id))
        except sqlite3.IntegrityError:
            return {"ok": False, "error": "That set exists."}
        return {"ok": True, "set": _row(conn, set_id)}
    finally:
        conn.close()


def set_pinned(set_id: int, pinned: bool) -> bool:
    """Pin or unpin a set as a tab on this machine. Returns False when the set is missing."""
    conn = db.connect()
    try:
        return conn.execute("UPDATE sets SET pinned = ? WHERE id = ?", (1 if pinned else 0, set_id)).rowcount > 0
    finally:
        conn.close()


def set_cover(set_id: int, entry_id: int | None) -> bool:
    """Make an entry in the set its cover, or with no entry go back to the newest image; False when either is missing."""
    conn = db.connect()
    try:
        if _row(conn, set_id) is None:
            return False
        uid = ""
        if entry_id:
            found = conn.execute(
                f"SELECT e.uid FROM set_entries se JOIN entries e ON e.id = se.entry_id WHERE se.set_id IN {FAMILY} AND se.entry_id = ?",
                (set_id, int(entry_id))).fetchone()
            if found is None:
                return False
            uid = found["uid"]
        conn.execute("UPDATE sets SET cover_uid = ?, updated_at = ? WHERE id = ?", (uid, _now(), set_id))
        return True
    finally:
        conn.close()


def delete_set(set_id: int) -> bool:
    """Delete a set, noting the deletion for sync; its entries stay in the library. Returns False when the set is missing."""
    conn = db.connect()
    try:
        row = conn.execute("SELECT uid FROM sets WHERE id = ?", (set_id,)).fetchone()
        if row is None:
            return False
        conn.execute("DELETE FROM sets WHERE id = ?", (set_id,))
        conn.execute("INSERT OR REPLACE INTO set_deletions (uid, deleted_at) VALUES (?, ?)", (row["uid"], _now()))
        return True
    finally:
        conn.close()


def _in_transaction(conn, work):
    """Run work(conn) inside one write transaction and return its result."""
    conn.execute("BEGIN IMMEDIATE")
    try:
        result = work(conn)
        conn.execute("COMMIT")
        return result
    except Exception:
        conn.execute("ROLLBACK")
        raise


def _place(conn, entry_ids, set_id: int) -> int:
    """Place existing entries in a set and return how many are in it now; touches entries that were newly placed."""
    count, stamp = 0, _now()
    for entry_id in entry_ids:
        if not conn.execute("SELECT 1 FROM entries WHERE id = ?", (entry_id,)).fetchone():
            continue
        count += 1
        added = conn.execute(
            "INSERT OR IGNORE INTO set_entries (set_id, entry_id, placed_at) VALUES (?, ?, ?)", (set_id, entry_id, stamp)).rowcount
        if added:
            conn.execute("UPDATE entries SET updated_at = ? WHERE id = ?", (stamp, entry_id))
    return count


def _remove(conn, entry_ids, set_ids) -> int:
    """Take entries out of the given sets and return how many entries left at least one; touches those entries."""
    count, stamp = 0, _now()
    marks = ", ".join("?" * len(set_ids))
    for entry_id in entry_ids:
        if conn.execute(f"DELETE FROM set_entries WHERE entry_id = ? AND set_id IN ({marks})", (entry_id, *set_ids)).rowcount:
            count += 1
            conn.execute("UPDATE entries SET updated_at = ? WHERE id = ?", (stamp, entry_id))
    return count


def _family_ids(conn, set_id: int) -> list[int]:
    return [row["id"] for row in conn.execute(f"SELECT id FROM sets WHERE id IN {FAMILY}", (set_id,))]


def _write(work):
    conn = db.connect()
    try:
        return _in_transaction(conn, work)
    finally:
        conn.close()


def place_many(entry_ids, set_id: int) -> int:
    """Place entries in a set in one transaction; placing twice is a no-op. Returns how many are in the set now, 0 when the set is missing."""
    return _write(lambda conn: _place(conn, entry_ids, set_id) if _row(conn, set_id) else 0)


def remove_many(entry_ids, set_id: int) -> int:
    """Take entries out of a set and its subsets in one transaction; the entries stay in the library. Returns how many were removed."""
    return _write(lambda conn: _remove(conn, entry_ids, _family_ids(conn, set_id)))


def move_many(entry_ids, set_id: int) -> int:
    """Sort entries within one family: out of the parent and its other subsets, into set_id (a subset, or the parent to unsort them).

    Returns how many are in set_id now, 0 when the set is missing.
    """
    def work(conn):
        target = _row(conn, set_id)
        if target is None:
            return 0
        others = [item for item in _family_ids(conn, target["parent_id"] or set_id) if item != set_id]
        if others:
            _remove(conn, entry_ids, others)
        return _place(conn, entry_ids, set_id)

    return _write(work)


def place(entry_id: int, set_id: int) -> bool:
    """Place an entry in a set; placing twice is a no-op. False when either is missing."""
    return place_many([entry_id], set_id) == 1


def remove(entry_id: int, set_id: int) -> bool:
    """Take an entry out of a set; the entry stays in the library."""
    return remove_many([entry_id], set_id) == 1
