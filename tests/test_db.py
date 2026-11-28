from imager import db


def test_add_get_roundtrip(conn):
    row = db.add_image(conn, "ig", "abc123.jpg", 1080, 1080, '{"pad": "black"}')
    assert row["id"] > 0 and row["kind"] == "ig" and row["width"] == 1080
    assert db.get_image(conn, row["id"])["filename"] == "abc123.jpg"
    assert db.get_image(conn, 99999) is None


def test_list_newest_first(conn):
    ids = [db.add_image(conn, "duo", f"{i}.jpg", 1080, 1620, "{}")["id"] for i in range(3)]
    listed = db.list_images(conn)
    assert [r["id"] for r in listed] == list(reversed(ids))


def test_keyset_paging_no_gaps_no_overlap(conn):
    ids = [db.add_image(conn, "quad", f"{i}.jpg", 1080, 1080, "{}")["id"] for i in range(5)]
    page1 = db.list_images(conn, limit=2)
    page2 = db.list_images(conn, before_id=page1[-1]["id"], limit=2)
    page3 = db.list_images(conn, before_id=page2[-1]["id"], limit=2)
    seen = [r["id"] for r in page1 + page2 + page3]
    assert seen == list(reversed(ids))            # exact, no dupes, no skips
    assert db.list_images(conn, before_id=99999) == []


def test_limit_is_clamped(conn):
    for i in range(3):
        db.add_image(conn, "ig", f"{i}.jpg", 10, 10, "{}")
    assert len(db.list_images(conn, limit=0)) == 1       # clamped up to 1
    assert len(db.list_images(conn, limit=99999)) == 3   # clamped to 500, only 3 exist


def test_delete_returns_filenames_once(conn):
    row = db.add_image(conn, "ig", "del.jpg", 10, 10, "{}")
    assert db.delete_image(conn, row["id"]) == ["del.jpg"]
    assert db.delete_image(conn, row["id"]) is None     # second delete: nothing


def test_delete_hands_back_the_poster_too(conn):
    """Motion outputs own two files (clip + poster); both are the GC handoff."""
    row = db.add_image(conn, "motion", "clip.mp4", 10, 10, "{}", poster="still.jpg")
    assert row["poster"] == "still.jpg"
    assert db.delete_image(conn, row["id"]) == ["clip.mp4", "still.jpg"]


def test_poster_column_is_added_to_existing_dbs(conn):
    """A db from before motion stills has no poster column; init adds it."""
    conn.executescript("DROP TABLE images; DROP INDEX IF EXISTS idx_images_sort;"
                       "CREATE TABLE images (id INTEGER PRIMARY KEY AUTOINCREMENT,"
                       " kind TEXT NOT NULL, filename TEXT NOT NULL UNIQUE,"
                       " width INTEGER NOT NULL, height INTEGER NOT NULL,"
                       " opts TEXT NOT NULL DEFAULT '{}', created_at TEXT NOT NULL"
                       " DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ','now')));"
                       "INSERT INTO images (kind, filename, width, height)"
                       " VALUES ('ig', 'old.jpg', 10, 10);")
    from imager.db import init_db
    init_db(conn)
    assert db.get_image(conn, 1)["poster"] is None
    assert db.add_image(conn, "motion", "m.gif", 4, 4, "{}", poster="p.jpg")["poster"] == "p.jpg"


def test_legacy_table_is_migrated_to_autoincrement(conn):
    """A db created before the AUTOINCREMENT fix must be rebuilt in place:
    rows survive, and the next insert gets a fresh id, not the reused max."""
    legacy = conn.execute("SELECT sql FROM sqlite_master WHERE name='images'").fetchone()
    assert "AUTOINCREMENT" in legacy["sql"].upper()          # fresh dbs via SCHEMA
    # simulate a legacy db: drop and recreate without AUTOINCREMENT, seed a row
    conn.executescript("DROP TABLE images; DROP INDEX IF EXISTS idx_images_sort;"
                       "CREATE TABLE images (id INTEGER PRIMARY KEY, kind TEXT NOT NULL,"
                       " filename TEXT NOT NULL UNIQUE, width INTEGER NOT NULL,"
                       " height INTEGER NOT NULL, opts TEXT NOT NULL DEFAULT '{}',"
                       " created_at TEXT NOT NULL);"
                       "INSERT INTO images (id, kind, filename, width, height, created_at)"
                       " VALUES (7, 'ig', 'old.jpg', 1080, 1080, '2026-01-01T00:00:00Z');")
    from imager.db import init_db
    init_db(conn)                                             # runs _migrate
    row = db.get_image(conn, 7)
    assert row and row["filename"] == "old.jpg"               # data survived
    new = db.add_image(conn, "ig", "new.jpg", 1080, 1080, "{}")
    assert new["id"] > 7                                      # no reuse of 7
