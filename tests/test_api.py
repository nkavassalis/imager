"""API contract + input-hygiene fuzz. Every /api/ failure must be JSON."""
import io

from helpers import landscape, portrait, square
from PIL import Image


def one(name, blob, filename="photo.jpg"):
    return {"file": (io.BytesIO(blob), filename)}


def get_image(client, image_id):
    return client.get(f"/image/{image_id}/file")


# --- health / basics -----------------------------------------------------------

def test_health(client):
    r = client.get("/api/health")
    assert r.status_code == 200 and r.get_json()["ok"] is True


def test_unknown_api_route_is_json_404(client):
    r = client.get("/api/nope")
    assert r.status_code == 404
    assert r.get_json()["error"]


def test_bad_id_is_json_404(client):
    r = client.get("/api/images/abc")
    assert r.status_code == 404 and "application/json" in r.content_type


# --- resize for IG ---------------------------------------------------------

def test_ig_create_and_serve(client, app):
    r = client.post("/api/ig", data={
        "file": (io.BytesIO(landscape(1600, 1200)), "photo.jpg"), "pad": "black"})
    assert r.status_code == 201
    img = r.get_json()["image"]
    assert img["kind"] == "ig" and img["width"] == img["height"] == 1080
    assert img["opts"] == {"pad": "black"}
    f = get_image(client, img["id"])
    assert f.status_code == 200 and f.mimetype == "image/jpeg"
    assert "immutable" in f.headers.get("Cache-Control", "").lower()
    # the file on disk is inside the jail
    from imager import db as dbmod
    c = dbmod.connect(app.config["DB_PATH"])
    row = dbmod.get_image(c, img["id"])
    c.close()
    assert "/" not in row["filename"] and row["filename"].endswith(".jpg")


def test_ig_requires_file(client):
    r = client.post("/api/ig", data={"pad": "black"},
                    content_type="multipart/form-data")
    assert r.status_code == 400 and "file" in r.get_json()["error"]


def test_ig_rejects_non_image(client):
    r = client.post("/api/ig", data=one("file", b"#!/bin/sh\necho pwned"),
                    content_type="multipart/form-data")
    assert r.status_code == 400 and "image" in r.get_json()["error"]


def test_ig_rejects_bad_pad(client):
    r = client.post("/api/ig", data={
        "file": (io.BytesIO(landscape()), "p.jpg"), "pad": "<script>"},
        content_type="multipart/form-data")
    assert r.status_code == 400 and "pad" in r.get_json()["error"]


def test_ig_pad_defaults_to_black(client):
    r = client.post("/api/ig", data=one("file", landscape()),
                    content_type="multipart/form-data")
    assert r.status_code == 201 and r.get_json()["image"]["opts"]["pad"] == "black"


def test_ig_filename_is_ignored(client):
    """Upload filename is display-only metadata; a hostile one must not matter."""
    r = client.post("/api/ig", data=one("file", landscape(), "../../etc/passwd"),
                    content_type="multipart/form-data")
    assert r.status_code == 201


# --- duo / quad --------------------------------------------------------------

def test_duo_create(client):
    r = client.post("/api/duo", data={
        "file1": (io.BytesIO(landscape(1600, 1200)), "a.jpg"),
        "file2": (io.BytesIO(landscape(1600, 1200)), "b.jpg")},
        content_type="multipart/form-data")
    assert r.status_code == 201
    assert r.get_json()["image"]["width"] == 1600      # source res, not 1080
    assert r.get_json()["image"]["height"] == 2400


def test_duo_missing_second_file(client):
    r = client.post("/api/duo", data={
        "file1": (io.BytesIO(landscape()), "a.jpg")},
        content_type="multipart/form-data")
    assert r.status_code == 400 and "file2" in r.get_json()["error"]


def test_quad_landscape(client):
    files = {f"file{i}": (io.BytesIO(landscape(1600, 1200)), f"{i}.jpg") for i in range(1, 5)}
    r = client.post("/api/quad", data=files, content_type="multipart/form-data")
    assert r.status_code == 201
    img = r.get_json()["image"]
    assert img["width"] == 3200 and img["height"] < img["width"]


def test_quad_portrait(client):
    files = {f"file{i}": (io.BytesIO(portrait(1200, 1600)), f"{i}.jpg") for i in range(1, 5)}
    r = client.post("/api/quad", data=files, content_type="multipart/form-data")
    img = r.get_json()["image"]
    assert img["width"] == 2400 and img["height"] > img["width"]


def test_quad_mixed_orientation_is_400(client):
    files = {
        "file1": (io.BytesIO(landscape()), "1.jpg"),
        "file2": (io.BytesIO(landscape()), "2.jpg"),
        "file3": (io.BytesIO(portrait()), "3.jpg"),
        "file4": (io.BytesIO(landscape()), "4.jpg"),
    }
    r = client.post("/api/quad", data=files, content_type="multipart/form-data")
    assert r.status_code == 400 and "orientation" in r.get_json()["error"]


def test_quad_squares_allowed(client):
    files = {
        "file1": (io.BytesIO(landscape()), "1.jpg"),
        "file2": (io.BytesIO(square()), "2.jpg"),
        "file3": (io.BytesIO(landscape()), "3.jpg"),
        "file4": (io.BytesIO(landscape()), "4.jpg"),
    }
    r = client.post("/api/quad", data=files, content_type="multipart/form-data")
    assert r.status_code == 201


def test_quad_missing_file(client):
    files = {f"file{i}": (io.BytesIO(landscape()), f"{i}.jpg") for i in range(1, 4)}
    r = client.post("/api/quad", data=files, content_type="multipart/form-data")
    assert r.status_code == 400 and "file4" in r.get_json()["error"]


def test_garbage_among_four_is_400(client):
    files = {f"file{i}": (io.BytesIO(landscape()), f"{i}.jpg") for i in range(1, 4)}
    files["file4"] = (io.BytesIO(b"garbage" * 100), "4.jpg")
    r = client.post("/api/quad", data=files, content_type="multipart/form-data")
    assert r.status_code == 400 and "photo 4" in r.get_json()["error"]


# --- gallery, delete, share page ------------------------------------------------

def make_one(client):
    r = client.post("/api/ig", data=one("file", landscape()),
                    content_type="multipart/form-data")
    return r.get_json()["image"]


def test_list_and_keyset(client):
    ids = [make_one(client)["id"] for _ in range(3)]
    page = client.get("/api/images?limit=2").get_json()["images"]
    assert [i["id"] for i in page] == list(reversed(ids))[:2]
    page2 = client.get(f"/api/images?limit=2&before={page[-1]['id']}").get_json()["images"]
    assert [i["id"] for i in page2] == [ids[0]]


def test_list_param_validation(client):
    assert client.get("/api/images?limit=abc").status_code == 400
    assert client.get("/api/images?before=xyz").status_code == 400
    assert client.get("/api/images?limit=-5").status_code == 200   # clamped, not an error


def test_delete_removes_row_and_file(client, app):
    img = make_one(client)
    import os

    from imager import db as dbmod
    c = dbmod.connect(app.config["DB_PATH"])
    filename = dbmod.get_image(c, img["id"])["filename"]
    c.close()
    disk = os.path.join(app.config["DATA_DIR"], filename)
    assert os.path.isfile(disk)
    assert client.delete(f"/api/images/{img['id']}").status_code == 200
    assert not os.path.isfile(disk)
    assert client.get(f"/api/images/{img['id']}").status_code == 404
    assert client.delete(f"/api/images/{img['id']}").status_code == 404


def test_share_page_renders_and_404s(client):
    img = make_one(client)
    r = client.get(f"/i/{img['id']}")
    assert r.status_code == 200 and b"share-img" in r.data
    assert client.get("/i/99999").status_code == 404
    assert b"Not found" in client.get("/i/99999").data


def test_file_route_404_for_missing_id(client):
    assert get_image(client, 99999).status_code == 404


def test_index_page_serves(client):
    r = client.get("/")
    assert r.status_code == 200 and b"id=\"bottombar\"" in r.data


# --- id-reuse / cache trap (regression, 2026-11-28) ------------------------------

def test_deleted_id_is_never_reassigned(client):
    """Delete the newest image and create another: it MUST get a fresh id.
    Reusing the id reuses /image/<id>/file — a URL the browser caches forever
    (immutable) — so the user 'creates a new image' and gets the deleted one
    back from cache. This was the launch-day bug."""
    from io import BytesIO
    a = client.post("/api/ig", data=one("file", landscape(1600, 1200, (201, 42, 31))),
                    content_type="multipart/form-data").get_json()["image"]
    assert client.delete(f"/api/images/{a['id']}").status_code == 200
    b = client.post("/api/ig", data=one("file", landscape(1600, 1200, (31, 120, 201))),
                    content_type="multipart/form-data").get_json()["image"]
    assert b["id"] != a["id"], "id was reused — immutable cache URLs now collide"
    body = client.get(b["file_url"]).data
    with Image.open(BytesIO(body)) as im:
        px = im.convert("RGB").getpixel((540, 540))
    assert abs(px[2] - 201) < 10 and abs(px[0] - 31) < 10, "served the OLD cached bytes"


def test_api_accepts_heic_upload(client):
    """The real iPhone sent a HEIC; it must create, not 400 'unsupported format MPO'."""
    import pytest
    pytest.importorskip("pillow_heif", reason="pillow-heif is in requirements.txt")
    from helpers import heic
    r = client.post("/api/ig", data=one("file", heic(1600, 1200), "IMG_0001.heic"),
                    content_type="multipart/form-data")
    assert r.status_code == 201
    assert r.get_json()["image"]["width"] == 1080


# --- motion stills ----------------------------------------------------------------

import pytest  # noqa: E402


@pytest.fixture(scope="module")
def clip():
    from helpers import shaky_clip
    return shaky_clip(n=45, period=22, audio=True)


def make_motion(client, clip, **form):
    data = {"file": (io.BytesIO(clip), "IMG_0042.MOV"), **form}
    return client.post("/api/motion", data=data, content_type="multipart/form-data")


def test_motion_video_create_and_serve(client, clip, app):
    r = make_motion(client, clip, output="video", loop="1")
    assert r.status_code == 201, r.get_json()
    img = r.get_json()["image"]
    assert img["kind"] == "motion" and img["mime"] == "video/mp4" and img["ext"] == ".mp4"
    assert img["opts"]["output"] == "video" and img["opts"]["loop"] is True
    assert img["thumb_url"].endswith("/poster")
    f = client.get(img["file_url"])
    assert f.status_code == 200 and f.mimetype == "video/mp4"
    assert "immutable" in f.headers["Cache-Control"]
    assert f.data[4:8] == b"ftyp"
    p = client.get(img["thumb_url"])
    assert p.status_code == 200 and p.mimetype == "image/jpeg"
    with Image.open(io.BytesIO(p.data)) as im:
        assert im.size == (img["width"], img["height"])


def test_motion_video_supports_range_requests(client, clip):
    """iOS Safari will not play an MP4 from a server that ignores Range."""
    img = make_motion(client, clip).get_json()["image"]
    r = client.get(img["file_url"], headers={"Range": "bytes=0-99"})
    assert r.status_code == 206 and len(r.data) == 100
    assert r.headers["Content-Range"].startswith("bytes 0-99/")


def test_motion_gif(client, clip):
    r = make_motion(client, clip, output="gif", loop="0")
    assert r.status_code == 201, r.get_json()
    img = r.get_json()["image"]
    assert img["mime"] == "image/gif" and img["opts"]["loop"] is False
    f = client.get(img["file_url"])
    assert f.mimetype == "image/gif" and f.data[:6] in (b"GIF89a", b"GIF87a")


def test_motion_defaults_are_looped_video(client, clip):
    img = make_motion(client, clip).get_json()["image"]
    assert img["opts"]["output"] == "video" and img["opts"]["loop"] is True


def test_motion_share_page_plays_video(client, clip):
    img = make_motion(client, clip).get_json()["image"]
    page = client.get(img["url"]).data
    assert b"<video" in page and b"playsinline" in page and b"muted" in page
    assert b'og:video' in page and b"/poster" in page


def test_still_share_page_has_og_image(client):
    img = make_one(client)
    page = client.get(img["url"]).data
    assert b'property="og:image"' in page and b"<video" not in page


def test_motion_delete_removes_clip_and_poster(client, clip, app):
    import os

    from imager import db as dbmod
    img = make_motion(client, clip).get_json()["image"]
    c = dbmod.connect(app.config["DB_PATH"])
    row = dbmod.get_image(c, img["id"])
    c.close()
    files = [os.path.join(app.config["DATA_DIR"], row[k]) for k in ("filename", "poster")]
    assert all(os.path.isfile(f) for f in files)
    assert client.delete(f"/api/images/{img['id']}").status_code == 200
    assert not any(os.path.exists(f) for f in files)


def test_still_has_no_poster_route(client):
    img = make_one(client)
    assert img["thumb_url"] == img["file_url"]
    assert client.get(f"/image/{img['id']}/poster").status_code == 404


@pytest.mark.parametrize("form,needle", [
    ({"output": "webm"}, "output"),
    ({"loop": "maybe"}, "loop"),
])
def test_motion_rejects_bad_options(client, clip, form, needle):
    r = make_motion(client, clip, **form)
    assert r.status_code == 400 and needle in r.get_json()["error"]


def test_motion_requires_file(client):
    r = client.post("/api/motion", data={"output": "gif"}, content_type="multipart/form-data")
    assert r.status_code == 400 and "file" in r.get_json()["error"]


def test_motion_live_photo_still_is_a_helpful_400(client):
    pytest.importorskip("pillow_heif")
    from helpers import heic
    r = client.post("/api/motion", data=one("file", heic(800, 600), "IMG_0001.HEIC"),
                    content_type="multipart/form-data")
    assert r.status_code == 400 and "Save as Video" in r.get_json()["error"]


def test_motion_garbage_is_json_400(client):
    r = client.post("/api/motion", data=one("file", b"\x00garbage" * 500, "x.mov"),
                    content_type="multipart/form-data")
    assert r.status_code == 400 and r.is_json


def test_motion_photo_upload(client, clip):
    from helpers import motion_photo
    r = client.post("/api/motion", data=one("file", motion_photo(clip), "PXL_0001.MP.jpg"),
                    content_type="multipart/form-data")
    assert r.status_code == 201, r.get_json()


def test_gallery_lists_motion_with_poster_thumbs(client, clip):
    make_motion(client, clip, output="gif")
    make_one(client)
    imgs = client.get("/api/images").get_json()["images"]
    kinds = {i["kind"]: i for i in imgs}
    assert kinds["motion"]["thumb_url"].endswith("/poster")
    assert kinds["ig"]["thumb_url"].endswith("/file")


# --- path jail (Invariant 3) ----------------------------------------------------------

@pytest.mark.parametrize("name", [
    "../x.jpg", "a/b.jpg", "a\\b.jpg", ".hidden.jpg", "x.png", "x.mp4.sh",
    "0123456789abcdef0123456789abcdef.jpg.bak", "NOTHEX0123456789abcdef0123456789.jpg",
    "", "0123456789abcdef0123456789abcdef.JPG",
])
def test_safe_image_path_rejects(tmp_path, name):
    from imager.web import _safe_image_path
    with pytest.raises(ValueError):
        _safe_image_path(str(tmp_path), name)


@pytest.mark.parametrize("ext", [".jpg", ".gif", ".mp4"])
def test_safe_image_path_accepts_stored_names(tmp_path, ext):
    from imager.web import _safe_image_path
    p = _safe_image_path(str(tmp_path), "0123456789abcdef0123456789abcdef" + ext)
    assert p.startswith(str(tmp_path.resolve()))


def test_safe_image_path_rejects_symlink_escape(tmp_path):
    import os

    from imager.web import _safe_image_path
    outside = tmp_path / "outside.jpg"
    outside.write_bytes(b"x")
    jail = tmp_path / "jail"
    jail.mkdir()
    os.symlink(outside, jail / ("a" * 32 + ".jpg"))
    with pytest.raises(ValueError):
        _safe_image_path(str(jail), "a" * 32 + ".jpg")


def test_request_cap_fits_four_full_size_stills(app):
    """Regression (0.2.0): the request cap used to equal the 25 MB PER-FILE cap,
    so four big phone photos in one 4x request 413'd before any per-file check."""
    from imager import imageops, motion
    cap = app.config["MAX_CONTENT_LENGTH"]
    assert cap >= 4 * imageops.MAX_INPUT_BYTES
    assert cap >= motion.MAX_MOTION_BYTES


def test_oversized_request_is_json_413(app):
    app.config["MAX_CONTENT_LENGTH"] = 1024
    r = app.test_client().post("/api/ig", data={
        "file": (io.BytesIO(landscape()), "big.jpg")}, content_type="multipart/form-data")
    assert r.status_code == 413 and r.is_json and r.get_json()["error"]


def test_motion_queue_full_is_json_503(monkeypatch, tmp_path):
    from imager import web
    monkeypatch.setattr(web, "MOTION_QUEUE", 0)       # every slot "taken"
    c = web.create_app(str(tmp_path / "q.sqlite"), str(tmp_path / "q")).test_client()
    r = c.post("/api/motion", data=one("file", b"x" * 100, "x.mov"),
               content_type="multipart/form-data")
    assert r.status_code == 503 and r.is_json and "busy" in r.get_json()["error"]


def test_motion_internal_failure_is_json_500_without_details(client, monkeypatch, clip):
    from imager import motion

    def boom(*a, **k):
        raise ValueError("internal detail /some/path")
    monkeypatch.setattr(motion, "make_motion_still", boom)
    r = client.post("/api/motion", data=one("file", clip, "c.mp4"),
                    content_type="multipart/form-data")
    assert r.status_code == 500 and r.is_json
    assert "detail" not in r.get_json()["error"]


def test_motion_accepts_a_raw_body_with_query_options(client, clip):
    """The iOS Shortcut path: the clip IS the body, options in the query."""
    r = client.post("/api/motion?output=gif&loop=0", data=clip,
                    content_type="video/quicktime")
    assert r.status_code == 201, r.get_json()
    j = r.get_json()
    assert j["image"]["mime"] == "image/gif" and j["image"]["opts"]["loop"] is False
    assert j["share_url"].startswith("http://") and j["share_url"].endswith(j["image"]["url"])


def test_motion_raw_body_empty_is_json_400(client):
    r = client.post("/api/motion", data=b"", content_type="video/mp4")
    assert r.status_code == 400 and "file" in r.get_json()["error"]


def test_motion_picker_is_video_only(client):
    import re
    html = client.get("/").get_data(as_text=True)
    m = re.search(r'<input id="motion-file"[^>]*accept="([^"]+)"', html)
    assert m and m.group(1) == "video/*"


def test_shortcut_is_served_and_linked(client, app):
    """The signed Shortcut is checked in; the Motion tab links it."""
    import os

    from imager import web
    assert os.path.isfile(os.path.join(app.static_folder, web.SHORTCUT_FILE))
    html = client.get("/").get_data(as_text=True)
    assert 'id="shortcut-link"' in html and "Imager%20Motion%20Still.shortcut" in html
    r = client.get("/static/shortcut/Imager%20Motion%20Still.shortcut")
    assert r.status_code == 200 and r.data[:4] == b"AEA1"      # Apple signed archive
    r.close()


def test_shortcut_link_hidden_without_the_file(client, monkeypatch):
    from imager import web
    monkeypatch.setattr(web, "SHORTCUT_FILE", "shortcut/missing.shortcut")
    assert 'id="shortcut-link"' not in client.get("/").get_data(as_text=True)


def test_motion_share_url_is_https_behind_the_proxy(client, clip):
    r = client.post("/api/motion?output=gif&loop=0", data=clip, content_type="video/mp4",
                    headers={"X-Forwarded-Proto": "https",
                             "X-Forwarded-Host": "imager.example.net:8443"})
    assert r.status_code == 201
    assert r.get_json()["share_url"].startswith("https://imager.example.net:8443/i/")
