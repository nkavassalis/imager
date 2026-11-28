"""Imager — Flask app factory. Thin routes, no SQL, JSON errors always."""
from __future__ import annotations

import hashlib
import json
import os
import re
import sqlite3
import threading
import uuid

from flask import Flask, Response, jsonify, render_template, request, send_file
from werkzeug.middleware.proxy_fix import ProxyFix

from . import db as dbmod
from . import imageops, motion

APP_NAME = "Imager"
MAX_UPLOAD_BYTES = imageops.MAX_INPUT_BYTES          # per still photo
MAX_MOTION_UPLOAD_BYTES = motion.MAX_MOTION_BYTES     # per motion clip
SHORTCUT_FILE = "shortcut/Imager Motion Still.shortcut"   # signed on a Mac, checked in
MOTION_QUEUE = 3                                      # motion jobs running + waiting
MIME = {".jpg": "image/jpeg", ".gif": "image/gif", ".mp4": "video/mp4"}
KIND_TITLES = {"ig": "IG square", "duo": "2× collage", "quad": "4× collage",
               "motion": "Motion still"}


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
    # Request-level cap = the largest single upload (four 25 MB stills or one
    # 80 MB clip) + multipart slack. Per-file caps are enforced in _uploaded.
    app.config["MAX_CONTENT_LENGTH"] = max(4 * MAX_UPLOAD_BYTES,
                                           MAX_MOTION_UPLOAD_BYTES) + 1024 * 1024
    # Served for real behind a TLS reverse proxy (Caddy): the native share
    # sheet and clipboard only exist in a secure context. Trust ONE hop's
    # X-Forwarded-Proto/-Host so absolute links (share_url, og:*) come out
    # https://<public host>, not http://<backend>. A LAN client that spoofs
    # these only changes the links in its own response.
    app.wsgi_app = ProxyFix(app.wsgi_app, x_proto=1, x_host=1)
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

    def _uploaded(name: str, cap: int = MAX_UPLOAD_BYTES):
        """The uploaded file under `name`, or (None, error_response)."""
        f = request.files.get(name)
        if f is None or not f.filename:
            return None, (jsonify(error=f"{name}: file is required"), 400)
        data = f.read(cap + 1)
        if len(data) > cap:
            return None, (jsonify(error=f"{name}: file too large"), 400)
        return data, None

    def _write(blob: bytes, ext: str) -> str:
        """Store bytes under a fresh server-generated name; return the name."""
        filename = f"{uuid.uuid4().hex}{ext}"
        with open(os.path.join(app.config["DATA_DIR"], filename), "wb") as fh:
            fh.write(blob)
        return filename

    def _save_and_record(kind: str, blob: bytes, width: int, height: int,
                         opts: dict, ext: str = ".jpg",
                         poster: bytes | None = None) -> dict:
        filename = _write(blob, ext)
        poster_name = _write(poster, ".jpg") if poster is not None else None
        c = conn()
        try:
            return dbmod.add_image(c, kind, filename, width, height,
                                   json.dumps(opts, sort_keys=True), poster_name)
        finally:
            c.close()

    def _image_view(row: dict) -> dict:
        ext = os.path.splitext(row["filename"])[1]
        file_url = f"/image/{row['id']}/file"
        return {
            "id": row["id"], "kind": row["kind"], "width": row["width"],
            "height": row["height"], "opts": json.loads(row["opts"]),
            "created_at": row["created_at"],
            "mime": MIME.get(ext, "application/octet-stream"), "ext": ext,
            "url": f"/i/{row['id']}", "file_url": file_url,
            # what an <img> can show: the poster for videos, else the file itself
            "thumb_url": f"/image/{row['id']}/poster" if row.get("poster") else file_url,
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
                               app_version=app.config["APP_VERSION"],
                               shortcut_file=SHORTCUT_FILE,
                               has_shortcut=os.path.isfile(os.path.join(
                                   app.static_folder, SHORTCUT_FILE)))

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
        view = _image_view(row)
        title = KIND_TITLES.get(view["kind"], view["kind"])
        if view["kind"] == "motion":
            title += " (GIF)" if view["ext"] == ".gif" else " (video)"
        return render_template("viewer.html", app=APP_NAME, image=view, title=title,
                               base_url=request.host_url.rstrip("/"),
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

    # One clip at a time: a motion still is seconds of all-core CPU work, and
    # two interleaved would both take twice as long. Others queue behind it —
    # but only a few: past MOTION_QUEUE jobs (running + waiting) the request is
    # turned away BEFORE its body is parsed, so a pile-up can't hold N x 80 MB.
    motion_lock = threading.Lock()
    motion_slots = threading.BoundedSemaphore(MOTION_QUEUE)

    @app.post("/api/motion")
    def make_motion():
        if not motion_slots.acquire(blocking=False):
            return jsonify(error="busy with other clips — try again in a moment"), 503
        try:
            return _make_motion()
        finally:
            motion_slots.release()

    def _motion_upload():
        """The clip: multipart `file` (the app), or the raw request body (the
        iOS Shortcut — 'Get Contents of URL' with a File body). Either way it
        only ever lives in memory."""
        if request.mimetype in ("multipart/form-data", "application/x-www-form-urlencoded"):
            return _uploaded("file", MAX_MOTION_UPLOAD_BYTES)
        data = request.get_data(cache=False)
        if not data:
            return None, (jsonify(error="file: file is required"), 400)
        if len(data) > MAX_MOTION_UPLOAD_BYTES:
            return None, (jsonify(error="file: file too large"), 400)
        return data, None

    def _make_motion():
        # options come from the form (the app) or the query string (the Shortcut)
        form = {**request.args.to_dict(), **request.form.to_dict()}
        output = (form.get("output") or "video").strip().lower()
        if output not in motion.OUTPUTS:
            return jsonify(error="output must be 'video' or 'gif'"), 400
        loop_raw = (form.get("loop") or "1").strip().lower()
        if loop_raw not in ("1", "0", "true", "false", "on", "off"):
            return jsonify(error="loop must be 1 or 0"), 400
        loop = loop_raw in ("1", "true", "on")
        data, err = _motion_upload()
        if err is not None:
            return err
        try:
            with motion_lock:
                res = motion.make_motion_still(data, output=output, loop=loop)
        except motion.MotionError as exc:
            return jsonify(error=str(exc)), 400
        except Exception:            # numeric corner cases in OpenCV/NumPy: no traceback text out
            app.logger.exception("motion still failed")
            return jsonify(error="could not process this clip"), 500
        opts = {"output": output,
                **{k: res.info[k] for k in ("loop", "duration", "frames", "fps", "crop",
                                            "background_points")
                   if k in res.info}}
        row = _save_and_record("motion", res.data, res.width, res.height, opts,
                               ext=res.ext, poster=res.poster)
        view = _image_view(row)
        # absolute share link: a Shortcut has no page origin to resolve "/i/<id>" against
        return jsonify(image=view, share_url=request.host_url.rstrip("/") + view["url"]), 201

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
            filenames = dbmod.delete_image(c, image_id)
        finally:
            c.close()
        if filenames is None:
            return jsonify(error="not found"), 404
        # files have owners: the row is gone, so the files are ours to remove.
        # A crash between the two leaves orphans — the future maintenance
        # sweep (AGENTS.md TODO) reconciles data/images/* against the table.
        for filename in filenames:
            try:
                os.remove(_safe_image_path(app.config["DATA_DIR"], filename))
            except (OSError, ValueError):
                pass
        return jsonify(ok=True), 200

    def _serve(image_id: int, which: str):
        c = conn()
        try:
            row = dbmod.get_image(c, image_id)
        finally:
            c.close()
        filename = row and (row["filename"] if which == "file" else row["poster"])
        if not filename:
            return Response("not found", status=404)
        path = _safe_image_path(app.config["DATA_DIR"], filename)
        if not os.path.isfile(path):
            return Response("missing file", status=410)
        ext = os.path.splitext(filename)[1]
        # conditional=True: Range requests — iOS refuses to play an MP4 whose
        # server ignores Range, so this is load-bearing for video.
        resp = send_file(path, mimetype=MIME[ext], conditional=True,
                         download_name=f"imager-{image_id}{ext}")
        # uuid filename => the bytes never change => cache forever
        resp.headers["Cache-Control"] = "public, max-age=31536000, immutable"
        return resp

    @app.get("/image/<int:image_id>/file")
    def image_file(image_id: int):
        return _serve(image_id, "file")

    @app.get("/image/<int:image_id>/poster")
    def image_poster(image_id: int):
        return _serve(image_id, "poster")

    return app


_STORED_NAME = re.compile(r"[0-9a-f]{32}\.(?:jpg|gif|mp4)")


def _safe_image_path(data_dir: str, filename: str) -> str:
    """Path jail: filenames are server-generated <uuid4-hex>.jpg|.gif|.mp4, but
    never trust that across a DB row — reject anything that isn't exactly
    that shape (no separators, no dotfiles, no other extensions) and anything
    that resolves outside the data dir (symlink escapes)."""
    if not filename or "/" in filename or "\\" in filename or filename.startswith("."):
        raise ValueError("bad filename")
    root = os.path.realpath(data_dir)
    path = os.path.realpath(os.path.join(root, filename))
    if not path.startswith(root + os.sep) or not _STORED_NAME.fullmatch(filename):
        raise ValueError("path escape rejected")
    return path
