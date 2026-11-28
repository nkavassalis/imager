"""Imager — all SQL lives in this module. Routes never touch SQL."""
from __future__ import annotations

import os
import sqlite3

SCHEMA = """
CREATE TABLE IF NOT EXISTS images (
  -- AUTOINCREMENT is load-bearing, not tidiness: /image/<id>/file is served
  -- Cache-Control: immutable, so an id must NEVER be reassigned. Without it
  -- SQLite reuses the max rowid after a delete and a "new" image comes back
  -- as the deleted one from the browser cache (launch-day bug, 2026-11-28).
  id         INTEGER PRIMARY KEY AUTOINCREMENT,
  kind       TEXT NOT NULL,                -- 'ig' | 'duo' | 'quad' | 'motion'
  filename   TEXT NOT NULL UNIQUE,         -- server-generated <uuid>.jpg|.gif|.mp4 in the data dir
  width      INTEGER NOT NULL,
  height     INTEGER NOT NULL,
  opts       TEXT NOT NULL DEFAULT '{}',   -- JSON of the options used (pad colour, etc.)
  created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ','now')),
  poster     TEXT                          -- motion only: <uuid>.jpg still for thumbnails
);
CREATE INDEX IF NOT EXISTS idx_images_sort ON images (created_at DESC, id DESC);
"""

_TABLE_SQL = """CREATE TABLE images_v2 (
  id         INTEGER PRIMARY KEY AUTOINCREMENT,
  kind       TEXT NOT NULL,
  filename   TEXT NOT NULL UNIQUE,
  width      INTEGER NOT NULL,
  height     INTEGER NOT NULL,
  opts       TEXT NOT NULL DEFAULT '{}',
  created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ','now'))
)"""

KINDS = ("ig", "duo", "quad", "motion")
_COLS = "id, kind, filename, width, height, opts, created_at, poster"


def connect(path: str) -> sqlite3.Connection:
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    return conn


def init_db(conn: sqlite3.Connection) -> None:
    conn.executescript(SCHEMA)
    _migrate(conn)
    conn.commit()


def _migrate(conn: sqlite3.Connection) -> None:
    """Additive migrations only. New tables land via SCHEMA; this handles
    existing ones, in order:
      1. rebuild once to add AUTOINCREMENT (ids feed immutable cache URLs and
         must never be reassigned) — 2026-11-28;
      2. add the nullable `poster` column (motion stills) — 2026-11-28."""
    row = conn.execute(
        "SELECT sql FROM sqlite_master WHERE type='table' AND name='images'").fetchone()
    if row and "AUTOINCREMENT" not in (row["sql"] or "").upper():
        conn.executescript("BEGIN;"
                           f"{_TABLE_SQL};"
                           "INSERT INTO images_v2 SELECT id, kind, filename, width,"
                           " height, opts, created_at FROM images;"
                           "DROP TABLE images;"
                           "ALTER TABLE images_v2 RENAME TO images;"
                           "COMMIT;")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_images_sort "
                     "ON images (created_at DESC, id DESC)")
    cols = {r["name"] for r in conn.execute("PRAGMA table_info(images)")}
    if "poster" not in cols:
        conn.execute("ALTER TABLE images ADD COLUMN poster TEXT")


def path_of(conn: sqlite3.Connection) -> str:
    rows = conn.execute("PRAGMA database_list").fetchall()
    return rows[0][2] if rows else ":memory:"


def add_image(conn: sqlite3.Connection, kind: str, filename: str,
              width: int, height: int, opts: str, poster: str | None = None) -> dict:
    """opts is a JSON string already serialized by the caller."""
    cur = conn.execute(
        "INSERT INTO images (kind, filename, width, height, opts, poster) "
        "VALUES (?,?,?,?,?,?)",
        (kind, filename, width, height, opts, poster),
    )
    conn.commit()
    return get_image(conn, cur.lastrowid)


def get_image(conn: sqlite3.Connection, image_id: int) -> dict | None:
    row = conn.execute(
        f"SELECT {_COLS} FROM images WHERE id=?",
        (image_id,),
    ).fetchone()
    return dict(row) if row else None


def list_images(conn: sqlite3.Connection, before_id: int | None = None,
                limit: int = 100) -> list[dict]:
    """Keyset paging on (created_at, id) — never OFFSET. `before_id` is the last
    id of the previous page; pass None for the newest page."""
    limit = max(1, min(int(limit), 500))
    if before_id is not None:
        anchor = conn.execute(
            "SELECT created_at, id FROM images WHERE id=?", (before_id,)
        ).fetchone()
        if anchor is None:
            return []
        rows = conn.execute(
            f"SELECT {_COLS} FROM images "
            "WHERE (created_at, id) < (?, ?) "
            "ORDER BY created_at DESC, id DESC LIMIT ?",
            (anchor["created_at"], anchor["id"], limit),
        ).fetchall()
    else:
        rows = conn.execute(
            f"SELECT {_COLS} FROM images "
            "ORDER BY created_at DESC, id DESC LIMIT ?",
            (limit,),
        ).fetchall()
    return [dict(r) for r in rows]


def delete_image(conn: sqlite3.Connection, image_id: int) -> list[str] | None:
    """Delete the row and return the filenames (output, then poster if any)
    whose files the caller must now remove — None if there was no such row.
    Files have owners: the route deletes them; a crash in between leaves
    orphans for the future maintenance sweep (AGENTS.md TODO)."""
    row = conn.execute("SELECT filename, poster FROM images WHERE id=?",
                       (image_id,)).fetchone()
    if row is None:
        return None
    conn.execute("DELETE FROM images WHERE id=?", (image_id,))
    conn.commit()
    return [f for f in (row["filename"], row["poster"]) if f]
