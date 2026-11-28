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
