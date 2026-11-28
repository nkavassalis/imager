"""Imager — all SQL lives in this module. Routes never touch SQL."""
from __future__ import annotations

import os
import sqlite3

SCHEMA = """
CREATE TABLE IF NOT EXISTS images (
  id         INTEGER PRIMARY KEY,
  kind       TEXT NOT NULL,                -- 'ig' | 'duo' | 'quad'
  filename   TEXT NOT NULL UNIQUE,         -- server-generated uuid.jpg inside the data dir
  width      INTEGER NOT NULL,
  height     INTEGER NOT NULL,
  opts       TEXT NOT NULL DEFAULT '{}',   -- JSON of the options used (pad colour, etc.)
  created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ','now'))
);
CREATE INDEX IF NOT EXISTS idx_images_sort ON images (created_at DESC, id DESC);
"""

KINDS = ("ig", "duo", "quad")


def connect(path: str) -> sqlite3.Connection:
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    return conn


def init_db(conn: sqlite3.Connection) -> None:
    conn.executescript(SCHEMA)
    conn.commit()


def path_of(conn: sqlite3.Connection) -> str:
    rows = conn.execute("PRAGMA database_list").fetchall()
    return rows[0][2] if rows else ":memory:"


def add_image(conn: sqlite3.Connection, kind: str, filename: str,
              width: int, height: int, opts: str) -> dict:
    """opts is a JSON string already serialized by the caller."""
    cur = conn.execute(
        "INSERT INTO images (kind, filename, width, height, opts) VALUES (?,?,?,?,?)",
        (kind, filename, width, height, opts),
    )
    conn.commit()
    return get_image(conn, cur.lastrowid)


def get_image(conn: sqlite3.Connection, image_id: int) -> dict | None:
    row = conn.execute(
        "SELECT id, kind, filename, width, height, opts, created_at "
        "FROM images WHERE id=?",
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
            "SELECT id, kind, filename, width, height, opts, created_at FROM images "
            "WHERE (created_at, id) < (?, ?) "
            "ORDER BY created_at DESC, id DESC LIMIT ?",
            (anchor["created_at"], anchor["id"], limit),
        ).fetchall()
    else:
        rows = conn.execute(
            "SELECT id, kind, filename, width, height, opts, created_at FROM images "
            "ORDER BY created_at DESC, id DESC LIMIT ?",
            (limit,),
        ).fetchall()
    return [dict(r) for r in rows]


def delete_image(conn: sqlite3.Connection, image_id: int) -> str | None:
    """Delete the row and return the filename whose file the caller must now
    remove (files have owners: the route deletes the file; a crash in between
    leaves an orphan for the future maintenance sweep — see AGENTS.md TODO)."""
    row = conn.execute("SELECT filename FROM images WHERE id=?", (image_id,)).fetchone()
    if row is None:
        return None
    conn.execute("DELETE FROM images WHERE id=?", (image_id,))
    conn.commit()
    return row["filename"]
