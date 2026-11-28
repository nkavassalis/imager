"""Shared helpers for the hermetic + browser tiers."""
import io

from PIL import Image


def make_jpeg(w: int, h: int, color=(201, 42, 31)) -> bytes:
    """A solid-colour JPEG. The colour is deliberately distinctive so a leak
    audit is one grep/pixel-sample away."""
    buf = io.BytesIO()
    Image.new("RGB", (w, h), color).save(buf, "JPEG", quality=95)
    return buf.getvalue()


def landscape(w=1600, h=1200, color=(201, 42, 31)) -> bytes:
    return make_jpeg(w, h, color)


def portrait(w=1200, h=1600, color=(31, 120, 201)) -> bytes:
    return make_jpeg(w, h, color)


def square(size=900, color=(60, 180, 90)) -> bytes:
    return make_jpeg(size, size, color)


def heic(w=1600, h=1200, color=(150, 30, 160)) -> bytes:
    """A real HEIC, written by pillow-heif (the same decoder we ship). This is
    the byte shape the iPhone actually sent when 'unsupported format MPO'
    appeared — Pillow's MPO plugin claims an unregistered HEIF."""
    import io

    import pillow_heif
    pillow_heif.register_heif_opener()
    from PIL import Image
    buf = io.BytesIO()
    Image.new("RGB", (w, h), color).save(buf, "HEIF")
    return buf.getvalue()


# ---- motion-still fixtures -------------------------------------------------
def shaky_clip(w=320, h=240, n=45, fps=30, shake=6.0, subject=True, audio=False,
               period=None, rotation=0, seed=7, container="mp4", lower=0,
               flat=False, subject_size=0.1) -> bytes:
    """A synthetic handheld clip: a textured static WORLD seen through a
    jittering camera (translation + slight rotation), plus a bright disc (the
    subject) moving on its own in world coordinates. `period` makes the subject
    motion periodic (for loop detection). `rotation` writes a display matrix
    like an iPhone portrait clip. `lower` = that many final frames sweep the
    camera away fast (the phone being lowered after a Live Photo). `flat`
    = a textureless world (nothing to track). Returns MP4/MOV bytes (H.264,
    optional AAC)."""
    import io
    import math

    import av
    import cv2
    import numpy as np

    rng = np.random.default_rng(seed)
    W, H = w + 80, h + 80
    # multi-scale texture (photo-like: structure at several scales, not pixel
    # noise — codec-smeared per-pixel noise is a worst case no camera produces)
    world = np.zeros((H, W, 3), np.float32)
    for sigma, amp in ((12, 1.0), (4, 0.6), (1.5, 0.35)):
        layer = cv2.GaussianBlur(rng.normal(0, 1, (H, W, 3)).astype(np.float32), (0, 0), sigma)
        world += amp * layer / (layer.std() + 1e-6)
    world = np.clip(128 + 40 * world, 0, 255).astype(np.uint8)
    if flat:   # a sky / blank wall: a faint gradient, nothing trackable
        world[:] = np.linspace(110, 140, W, dtype=np.float32)[None, :, None].astype(np.uint8)
    if not flat:
        cv2.rectangle(world, (30, 30), (W - 30, H - 30), (255, 255, 255), 2)
    for _ in range(25):  # chunky shapes so the tracker has corners at every scale
        x, y = int(rng.integers(0, W)), int(rng.integers(0, H))
        if not flat:
            cv2.rectangle(world, (x, y), (x + int(rng.integers(8, 30)),
                                          y + int(rng.integers(8, 30))),
                          tuple(int(c) for c in rng.integers(0, 255, 3)), -1)
    buf = io.BytesIO()
    with av.open(buf, "w", format=container) as out:
        vs = out.add_stream("libx264", rate=fps)
        coded_w, coded_h = (h, w) if rotation in (90, 270) else (w, h)
        vs.width, vs.height, vs.pix_fmt = coded_w, coded_h, "yuv420p"
        vs.options = {"crf": "14"}
        if audio:
            aus = out.add_stream("aac", rate=44100)
        walk = np.zeros(3)
        for i in range(n):
            walk = 0.8 * walk + rng.normal(0, 1, 3) * np.array([shake, shake, shake * 0.15])
            dx, dy, ang = walk
            if lower and i >= n - lower:           # sweep away: +~8% of h per frame
                dy += (i - (n - lower) + 1) * h * 0.08
            frame = world.copy()
            if subject:
                t = (i % period) / period if period else i / n
                cx = W / 2 + math.cos(2 * math.pi * t) * w * 0.25
                cy = H / 2 + math.sin(2 * math.pi * t) * h * 0.2
                cv2.circle(frame, (int(cx), int(cy)), max(8, int(h * subject_size)),
                           (250, 240, 40), -1)
            M = cv2.getRotationMatrix2D((W / 2, H / 2), ang, 1.0)
            M[:, 2] += [dx - 40, dy - 40]
            view = cv2.warpAffine(frame, M, (w, h), flags=cv2.INTER_LINEAR,
                                  borderMode=cv2.BORDER_REFLECT)
            if rotation:   # store sideways; the display matrix rotates it back
                view = np.ascontiguousarray(np.rot90(view, -(rotation // 90)))
            vf = av.VideoFrame.from_ndarray(view, format="rgb24")
            for pkt in vs.encode(vf):
                out.mux(pkt)
            if audio:
                samples = 44100 // fps
                af = av.AudioFrame.from_ndarray(
                    np.zeros((1, samples), np.float32), format="fltp", layout="mono")
                af.sample_rate = 44100
                for pkt in aus.encode(af):
                    out.mux(pkt)
        for pkt in vs.encode(None):
            out.mux(pkt)
        if audio:
            for pkt in aus.encode(None):
                out.mux(pkt)
    data = buf.getvalue()
    if rotation:
        data = _set_rotation(data, rotation)
    return data


def _set_rotation(data: bytes, rotation: int) -> bytes:
    """Re-mux with a display-matrix rotation (ffmpeg CLI; PyAV cannot write
    stream side data). Skips the test when ffmpeg is unavailable."""
    import shutil
    import subprocess
    import tempfile

    import pytest
    if not shutil.which("ffmpeg"):
        pytest.skip("ffmpeg CLI needed to write a display matrix")
    with tempfile.TemporaryDirectory() as d:
        src, dst = f"{d}/in.mp4", f"{d}/out.mp4"
        with open(src, "wb") as fh:
            fh.write(data)
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-display_rotation", str(rotation),
                        "-i", src, "-c", "copy", dst], check=True)
        with open(dst, "rb") as fh:
            return fh.read()


def motion_photo(video: bytes, xmp: bool = True, heic_still: bool = False) -> bytes:
    """A Google-style Motion Photo: a still image with the MP4 appended, the
    XMP MicroVideoOffset (bytes from the END) naming where it starts."""
    import io

    from PIL import Image
    buf = io.BytesIO()
    if heic_still:
        return heic(320, 240) + video
    still = Image.new("RGB", (320, 240), (90, 90, 90))
    if xmp:
        packet = (b'<x:xmpmeta xmlns:x="adobe:ns:meta/"><rdf:RDF xmlns:rdf='
                  b'"http://www.w3.org/1999/02/22-rdf-syntax-ns#"><rdf:Description '
                  b'xmlns:GCamera="http://ns.google.com/photos/1.0/camera/" '
                  b'GCamera:MicroVideo="1" GCamera:MicroVideoVersion="1" '
                  b'GCamera:MicroVideoOffset="' + str(len(video)).encode() +
                  b'"/></rdf:RDF></x:xmpmeta>')
        still.save(buf, "JPEG", xmp=packet)
    else:
        still.save(buf, "JPEG")
    return buf.getvalue() + video
