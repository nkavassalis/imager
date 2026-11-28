"""Imager — Flask app factory. Thin routes, no SQL, JSON errors always."""
from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import uuid

from flask import Flask, Response, jsonify, render_template, request, send_file

from . import db as dbmod
from . import imageops

APP_NAME = "Imager"
MAX_UPLOAD_BYTES = imageops.MAX_INPUT_BYTES


def _bundle_version(static_dir: str) -> str:
    """Content hash of the JS+CSS bundle — iOS standalone caches assets per URL
    essentially forever, so ?v= MUST change exactly when the bytes change."""
    h = hashlib.sha256()
    for name in ("style.css", "app.js"):
        with open(os.path.join(static_dir, name), "rb") as fh:
            h.update(fh.read())
    return h.hexdigest()[:12]


def create_app(db_path: str, data_dir: str) -> Flask:
    app = Flask(__name__)
    app.config["DB_PATH"] = db_path
    app.config["DATA_DIR"] = data_dir
    app.config["MAX_CONTENT_LENGTH"] = MAX_UPLOAD_BYTES
    os.makedirs(data_dir, exist_ok=True)
    app.config["APP_VERSION"] = _bundle_version(app.static_folder)

    def conn() -> sqlite3.Connection:
        # one connection per request/thread; never share across threads
        return dbmod.connect(app.config["DB_PATH"])

    dbmod.init_db(conn())

    # ---- input hygiene ---------------------------------------------------
    def _body() -> dict | None:
        data = request.get_json(silent=True)
        return data if isinstance(data, dict) else None

    def _int(data: dict, key: str, *, lo: int, hi: int) -> int | None:
        v = data.get(key)
        if isinstance(v, bool) or not isinstance(v, int):
            return None
        return v if lo <= v <= hi else None

    def _uploaded(name: str):
        """The uploaded file under `name`, or (None, error_response)."""
        f = request.files.get(name)
        if f is None or not f.filename:
            return None, (jsonify(error=f"{name}: file is required"), 400)
        data = f.read(MAX_UPLOAD_BYTES + 1)
        if len(data) > MAX_UPLOAD_BYTES:
            return None, (jsonify(error=f"{name}: file too large"), 400)
        return data, None

    def _save_and_record(kind: str, jpeg: bytes, width: int, height: int,
                         opts: dict) -> dict:
        filename = f"{uuid.uuid4().hex}.jpg"
        with open(os.path.join(app.config["DATA_DIR"], filename), "wb") as fh:
            fh.write(jpeg)
        c = conn()
        try:
            return dbmod.add_image(c, kind, filename, width, height,
                                   json.dumps(opts, sort_keys=True))
        finally:
            c.close()

    def _image_view(row: dict) -> dict:
        return {
            "id": row["id"], "kind": row["kind"], "width": row["width"],
            "height": row["height"], "opts": json.loads(row["opts"]),
            "created_at": row["created_at"],
            "url": f"/i/{row['id']}", "file_url": f"/image/{row['id']}/file",
        }

    # JSON, never an HTML 500, under /api/
    @app.errorhandler(Exception)
    def _api_error(e):
        if request.path.startswith("/api/"):
            code = getattr(e, "code", 500)
            code = code if isinstance(code, int) and 400 <= code < 600 else 500
            return jsonify(error=str(getattr(e, "description", e) or "error")), code
        raise e

    @app.errorhandler(413)
    def _too_large(e):
        if request.path.startswith("/api/"):
            return jsonify(error="upload too large"), 413
        return Response("too large", status=413)

    # ---- pages ------------------------------------------------------------
    @app.route("/")
    def index():
        return render_template("index.html", app=APP_NAME,
                               app_version=app.config["APP_VERSION"])

    @app.route("/i/<int:image_id>")
    def viewer(image_id: int):
        c = conn()
        try:
            row = dbmod.get_image(c, image_id)
        finally:
            c.close()
        if row is None:
            return render_template("viewer.html", app=APP_NAME, image=None,
                                   app_version=app.config["APP_VERSION"]), 404
        return render_template("viewer.html", app=APP_NAME, image=_image_view(row),
                               app_version=app.config["APP_VERSION"])

    # ---- api --------------------------------------------------------------
    @app.get("/api/health")
    def health():
        return jsonify(ok=True, version=app.config["APP_VERSION"])

    def _make(kind: str, fields: list[str], extra: dict | None = None):
        """Shared create path: read uploads, composite, store, record."""
        datas, errors = [], []
        for name in fields:
            data, err = _uploaded(name)
            if err is not None:
                errors.append(err[0].get_json()["error"])
            else:
                datas.append(data)
        if errors:
            return jsonify(error="; ".join(errors)), 400
        try:
            if kind == "ig":
                jpeg = imageops.resize_for_ig(datas[0], (extra or {}).get("pad", "black"))
            elif kind == "duo":
                jpeg = imageops.collage_two(datas)
            else:
                jpeg = imageops.collage_four(datas)
        except imageops.ImageError as exc:
            return jsonify(error=str(exc)), 400
        width, height = imageops.size_of(jpeg)
        row = _save_and_record(kind, jpeg, width, height, extra or {})
        return jsonify(image=_image_view(row)), 201

    @app.post("/api/ig")
    def make_ig():
        data = request.form.to_dict()
        pad = (data.get("pad") or "black").strip().lower()
        if pad not in imageops.PAD_COLORS:
            return jsonify(error="pad must be 'black' or 'white'"), 400
        return _make("ig", ["file"], {"pad": pad})

    @app.post("/api/duo")
    def make_duo():
        return _make("duo", ["file1", "file2"])

    @app.post("/api/quad")
    def make_quad():
        return _make("quad", ["file1", "file2", "file3", "file4"])

    @app.get("/api/images")
    def images_list():
        limit = request.args.get("limit", "100")
        try:
            limit_i = max(1, min(int(limit), 500))
        except ValueError:
            return jsonify(error="limit must be an integer"), 400
        before = request.args.get("before")
        before_i = None
        if before is not None:
            try:
                before_i = int(before)
            except ValueError:
                return jsonify(error="before must be an integer"), 400
        c = conn()
        try:
            rows = dbmod.list_images(c, before_id=before_i, limit=limit_i)
        finally:
            c.close()
        return jsonify(images=[_image_view(r) for r in rows])

    @app.get("/api/images/<int:image_id>")
    def images_get(image_id: int):
        c = conn()
        try:
            row = dbmod.get_image(c, image_id)
        finally:
            c.close()
        return (jsonify(image=_image_view(row)), 200) if row else (jsonify(error="not found"), 404)

    @app.delete("/api/images/<int:image_id>")
    def images_delete(image_id: int):
        c = conn()
        try:
            filename = dbmod.delete_image(c, image_id)
        finally:
            c.close()
        if filename is None:
            return jsonify(error="not found"), 404
        # files have owners: the row is gone, so the file is ours to remove.
        # A crash between the two leaves an orphan — the future maintenance
        # sweep (AGENTS.md TODO) reconciles data/*.jpg against the table.
        try:
            os.remove(_safe_image_path(app.config["DATA_DIR"], filename))
        except OSError:
            pass
        return jsonify(ok=True), 200

    @app.get("/image/<int:image_id>/file")
    def image_file(image_id: int):
        c = conn()
        try:
            row = dbmod.get_image(c, image_id)
        finally:
            c.close()
        if row is None:
            if request.path.startswith("/api/"):
                return jsonify(error="not found"), 404
            return Response("not found", status=404)
        path = _safe_image_path(app.config["DATA_DIR"], row["filename"])
        if not os.path.isfile(path):
            return Response("missing file", status=410)
        resp = send_file(path, mimetype="image/jpeg",
                         download_name=f"imager-{image_id}.jpg")
        # uuid filename => the bytes never change => cache forever
        resp.headers["Cache-Control"] = "public, max-age=31536000, immutable"
        return resp

    return app


def _safe_image_path(data_dir: str, filename: str) -> str:
    """Path jail: filenames are server-generated uuid.jpg, but never trust that
    across a DB row — reject anything that isn't a bare uuid.jpg and anything
    that resolves outside the data dir."""
    if not filename or "/" in filename or "\\" in filename or filename.startswith("."):
        raise ValueError("bad filename")
    root = os.path.realpath(data_dir)
    path = os.path.realpath(os.path.join(root, filename))
    if not path.startswith(root + os.sep) or not filename.endswith(".jpg"):
        raise ValueError("path escape rejected")
    return path
