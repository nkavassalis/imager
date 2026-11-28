"""Motion stills — an open implementation of the idea behind Google Research's
Motion Stills (2016): take a ~3 s handheld clip (a Live Photo), lock the
BACKGROUND perfectly still while the subject keeps moving, optionally find a
seamless loop, and emit a GIF or an H.264 MP4. Audio is always dropped.

Pure functions, no Flask: bytes in, bytes out (like imageops.py). The only
disk touch is one private temp file inside encode_mp4 (see there).

Pipeline (each step is a small function below; AGENTS.md has the "why"):

  1. source       bytes -> video bytes. A video passes through; a Google /
                  Samsung Motion Photo (JPEG/HEIC with an MP4 appended) has its
                  MP4 extracted; an Apple Live Photo still has NO video in it
                  (Apple pairs a separate .MOV) -> MotionError with the fix.
  2. proxy decode every frame to a small grayscale "tracking proxy"
                  (TRACK_EDGE long edge), display-oriented, fps-capped.
  3. chain        frame-to-frame KLT + RANSAC homographies: a coarse camera
                  path, used to trim the "phone being raised/lowered" ends and
                  to seed step 4.
  4. lock         drift-free registration of EVERY frame directly to one
                  reference frame (the middle one): points detected on the
                  reference are tracked into each frame with LK seeded by the
                  chained prediction, then iteratively reweighted — a point
                  whose motion disagrees with the camera model in many frames
                  is the subject, not the background, and is dropped. The
                  surviving points define one homography per frame.
  5. crop         the largest source-aspect rectangle that every warped frame
                  covers (mask intersection + summed-area table). Too small a
                  crop -> trim more of the shakiest end, then give up honestly.
  6. loop         (optional) on the stabilized proxy frames pick the (start,
                  end) pair whose frames AND velocities match best, then
                  crossfade the tail into the frames before the start so the
                  seam disappears.
  7. render       decode again at output resolution, warp each frame with
                  (crop . scale . homography) in one warpPerspective, stream
                  into the encoder. Memory stays O(crossfade) frames, never
                  O(clip) at full resolution.

The GIF encoder uses ONE global palette and position-fixed (Bayer) dithering:
with a locked background, background pixels are then bit-identical frame to
frame, so Pillow's delta-frame writer only stores the moving subject — no
dither shimmer, much smaller files.
"""
from __future__ import annotations

import io
import math
import os
import re
import tempfile
from collections.abc import Iterator
from dataclasses import dataclass, field

import av
import cv2
import numpy as np
from PIL import Image

# Side-effect import: registers the HEIF opener, so a Live Photo HEIC sniffs
# as an image in source_video() (import order matters — see imageops).
from . import imageops  # noqa: F401

# ---- limits ----------------------------------------------------------------
MAX_MOTION_BYTES = 80 * 1024 * 1024   # a 3 s Live Photo .MOV is ~3-8 MB; leave room
MAX_SECONDS = 15.0                    # this is a Live-Photo-length tool, not an editor
MAX_SOURCE_PIXELS = 4096 * 2304       # per frame (4K-ish); bigger is a decoder-bomb risk
MIN_SECONDS = 0.6                     # after trimming; shorter is not a motion still
TRACK_EDGE = 480                      # long edge of the tracking proxy
FPS_CAP = 30                          # 60 fps sources are halved
VIDEO_MAX_EDGE = 1920                 # MP4 output long edge cap (source res otherwise)
GIF_MAX_EDGE = 480                    # GIFs balloon fast; Motion Stills shipped ~this size
GIF_DELAY_CS = 7                      # GIF delays are centiseconds -> ~14.3 fps
GIF_HOLD_THRESHOLD = 10               # 0-255: smaller changes count as "background noise"
VIDEO_CRF = 20
LOOP_MIN_VIDEO_SECONDS = 4.0          # a looped MP4 repeats its loop to at least this
LOOP_MAX_REPEATS = 4
MIN_CROP = 0.5                        # below this edge fraction the lock is refused
GOOD_CROP = 0.72                      # below this we first try trimming shaky ends
OUTPUTS = ("video", "gif")
MIN_BACKGROUND_POINTS = 12           # fewer -> the "lock" is a guess; refuse it
MAX_DECODED_FRAMES = 1200             # total decode work bound (≈ 15 s at 80 fps in)
FTYP_SCAN_LIMIT = 64                  # Motion Photo fallback scan: ftyp matches tried

_IMAGE_BRANDS = {b"heic", b"heix", b"heim", b"heis", b"hevc", b"hevx", b"mif1",
                 b"msf1", b"avif", b"avis", b"jpeg", b"jpgs"}


class MotionError(ValueError):
    """Bad user input — the web layer turns this into a JSON 400."""


LIVE_PHOTO_HINT = (
    "this is a still photo with no video inside. iPhone keeps a Live Photo's "
    "motion in a separate video: in Photos open it, tap Share (or the ••• menu) "
    "→ Save as Video, then pick that video here")


@dataclass
class MotionResult:
    data: bytes                 # the GIF or MP4
    mime: str                   # image/gif | video/mp4
    ext: str                    # .gif | .mp4
    width: int
    height: int
    poster: bytes               # JPEG of the first output frame
    info: dict = field(default_factory=dict)   # what was done (recorded in opts)


# ---- 1. source ----------------------------------------------------------------
def _box_at(data: bytes, pos: int) -> tuple[int, bytes] | None:
    """(size, brand) if an ISO-BMFF 'ftyp' box header sits at pos."""
    if pos < 0 or pos + 12 > len(data) or data[pos + 4:pos + 8] != b"ftyp":
        return None
    size = int.from_bytes(data[pos:pos + 4], "big")
    if not 16 <= size <= 256:
        return None
    return size, data[pos + 8:pos + 12]


def is_video_container(data: bytes) -> bool:
    if data[:4] == b"\x1a\x45\xdf\xa3":                    # Matroska / WebM
        return True
    if data[:4] == b"RIFF" and data[8:12] == b"AVI ":
        return True
    box = _box_at(data, 0)
    return box is not None and box[1] not in _IMAGE_BRANDS


def find_embedded_video(data: bytes) -> bytes | None:
    """The MP4 appended to a Motion Photo (Google 'MicroVideo'/'MotionPhoto'
    XMP, Samsung 'MotionPhoto_Data'), or None. The XMP offset (bytes from the
    END of the file) is tried first; otherwise scan for a second ftyp box
    whose brand is a video brand. Plain Live Photo stills return None."""
    m = re.search(rb'MicroVideoOffset="?(\d+)', data[:256 * 1024])
    if m:
        off = len(data) - int(m.group(1))
        if _box_at(data, off) is not None:
            return data[off:]
    for i, m in enumerate(re.finditer(rb"ftyp", data)):
        if i >= FTYP_SCAN_LIMIT:      # a file stuffed with "ftyp" must not cost seconds
            break
        pos = m.start() - 4
        if pos <= 0:
            continue
        box = _box_at(data, pos)
        if box and box[1] not in _IMAGE_BRANDS:
            return data[pos:]
    return None


def source_video(data: bytes) -> bytes:
    """Upload bytes -> the video bytes to process (or MotionError)."""
    if not data:
        raise MotionError("empty upload")
    if len(data) > MAX_MOTION_BYTES:
        raise MotionError("file too large")
    if is_video_container(data):
        return data
    embedded = find_embedded_video(data)
    if embedded is not None:
        return embedded
    try:                                   # header-only sniff (Image.open is lazy)
        with Image.open(io.BytesIO(data)):
            pass
    except Exception:
        return data        # unknown container — let the demuxer have a go
    raise MotionError(LIVE_PHOTO_HINT)


# ---- 2. decoding ----------------------------------------------------------------
@dataclass
class _Probe:
    width: int          # display-oriented
    height: int
    rotation: int       # degrees CCW, multiple of 90
    fps: float          # output fps (capped)
    step: int           # keep every step-th decoded frame
    duration: float


def _open(video: bytes):
    try:
        return av.open(io.BytesIO(video), mode="r")
    except Exception as exc:
        raise MotionError(f"not a readable video ({exc.__class__.__name__})") from None


def probe(video: bytes) -> _Probe:
    c = _open(video)
    try:
        if not c.streams.video:
            raise MotionError("no video track found")
        s = c.streams.video[0]
        cw, ch = s.codec_context.width, s.codec_context.height
        if not cw or not ch:
            raise MotionError("video has no frame size")
        if cw * ch > MAX_SOURCE_PIXELS:
            raise MotionError(f"video frames too large ({cw}x{ch})")
        rate = float(s.average_rate or s.guessed_rate or 30)
        rate = rate if 1 <= rate <= 240 else 30.0
        duration = (float(s.duration * s.time_base) if s.duration
                    else (c.duration or 0) / 1_000_000)
        if rate * duration > MAX_DECODED_FRAMES:      # every frame is decoded, twice
            raise MotionError("clip has too many frames — use a normal-speed clip")
        if duration > MAX_SECONDS + 0.5:
            raise MotionError(f"clip is {duration:.1f}s — keep it under "
                              f"{MAX_SECONDS:.0f}s (this is for Live-Photo-length clips)")
        try:
            first = next(c.decode(s))
        except Exception:
            raise MotionError("video track could not be decoded") from None
        rot = int(round(getattr(first, "rotation", 0) or 0)) % 360
        rot = rot if rot in (0, 90, 180, 270) else 0
    finally:
        c.close()
    w, h = (ch, cw) if rot in (90, 270) else (cw, ch)
    step = max(1, math.ceil(rate / FPS_CAP - 1e-6))
    return _Probe(w, h, rot, rate / step, step, duration)


def _frames(video: bytes, p: _Probe, w: int, h: int, fmt: str,
            fps: float | None = None) -> Iterator[np.ndarray]:
    """Display-oriented frames at (w, h). Sampled to `fps` (default p.fps) by
    timestamp so variable-frame-rate phone clips keep real timing."""
    target = fps or p.fps
    sw, sh = (h, w) if p.rotation in (90, 270) else (w, h)   # coded orientation
    k = p.rotation // 90
    c = _open(video)
    try:
        s = c.streams.video[0]
        s.thread_type = "AUTO"
        t0, n_out, n_in, last = None, 0, 0, -1
        for frame in c.decode(s):
            n_in += 1
            if n_in > MAX_DECODED_FRAMES:
                break
            t = float(frame.pts * frame.time_base) if frame.pts is not None else n_in / target
            t0 = t if t0 is None else t0
            if t - t0 > MAX_SECONDS + 0.5:
                break
            # One output frame per 1/target bucket. floor + epsilon: exact
            # 2:1 decimation (60 -> 30) must not flip-flop on float ties.
            bucket = math.floor((t - t0) * target + 1e-3)
            if bucket <= last:
                continue
            last = bucket
            arr = frame.reformat(width=sw, height=sh, format=fmt,
                                 interpolation="AREA").to_ndarray()
            if k:
                arr = np.ascontiguousarray(np.rot90(arr, k))
            n_out += 1
            yield arr
    except av.FFmpegError:
        if not n_out:
            raise MotionError("video track could not be decoded") from None
    finally:
        c.close()


def _proxy_size(w: int, h: int, edge: int) -> tuple[int, int]:
    s = min(1.0, edge / max(w, h))
    return max(16, round(w * s)), max(16, round(h * s))


# ---- 3. coarse chained path ---------------------------------------------------
_LK = {"winSize": (21, 21), "maxLevel": 3,
       "criteria": (cv2.TERM_CRITERIA_EPS | cv2.TERM_CRITERIA_COUNT, 30, 0.01)}


MIN_CORNER_EIGEN = 1e-5   # absolute corner floor: flat-scene noise ~7e-7, real texture ~1e-3


def _features(gray: np.ndarray, n: int) -> np.ndarray | None:
    """Up to n well-spread corners. goodFeaturesToTrack's quality level is
    RELATIVE to the strongest corner, so on a featureless frame (sky, wall)
    it happily returns codec noise; the absolute floor below rejects those."""
    short = min(gray.shape)
    pts = cv2.goodFeaturesToTrack(gray, maxCorners=n, qualityLevel=0.005,
                                  minDistance=max(4, short // 40), blockSize=7)
    if pts is None:
        return None
    pts = pts.reshape(-1, 2).astype(np.float32)
    eig = cv2.cornerMinEigenVal(gray, blockSize=7)
    xi = np.clip(pts[:, 0].round().astype(int), 0, gray.shape[1] - 1)
    yi = np.clip(pts[:, 1].round().astype(int), 0, gray.shape[0] - 1)
    pts = pts[eig[yi, xi] > MIN_CORNER_EIGEN]
    return pts if len(pts) else None


def _track(g0, g1, p0, guess=None):
    """LK p0 (in g0) -> g1 with a forward-backward check. Returns (p1, ok)."""
    flags = 0
    if guess is not None:
        flags = cv2.OPTFLOW_USE_INITIAL_FLOW
        p1 = guess.astype(np.float32).copy()
    else:
        p1 = None
    p1, st, _ = cv2.calcOpticalFlowPyrLK(g0, g1, p0.reshape(-1, 1, 2), p1 if p1 is None
                                         else p1.reshape(-1, 1, 2), flags=flags, **_LK)
    pb, st2, _ = cv2.calcOpticalFlowPyrLK(g1, g0, p1, None, **_LK)
    p1 = p1.reshape(-1, 2)
    fb = np.linalg.norm(pb.reshape(-1, 2) - p0, axis=1)
    ok = (st.ravel() == 1) & (st2.ravel() == 1) & (fb < 1.0)
    return p1, ok


def _fit(src: np.ndarray, dst: np.ndarray, thresh: float = 2.0):
    """Robust src->dst homography (3x3) or None. Falls back to a similarity
    transform when the homography is unstable (few points / near-degenerate)."""
    if len(src) >= 8:
        H, mask = cv2.findHomography(src, dst, cv2.RANSAC, thresh, maxIters=2000,
                                     confidence=0.995)
        if H is not None and _sane(H) and mask is not None and mask.sum() >= 8:
            return H, mask.ravel().astype(bool)
    if len(src) >= 3:
        A, mask = cv2.estimateAffinePartial2D(src, dst, method=cv2.RANSAC,
                                              ransacReprojThreshold=thresh)
        if A is not None:
            A = np.vstack([A, [0, 0, 1]])
            if _sane(A):
                return A, mask.ravel().astype(bool)
    return None, None


def _sane(H: np.ndarray) -> bool:
    """Reject homographies that fold, flip or wildly rescale the frame."""
    if not np.all(np.isfinite(H)) or abs(H[2, 2]) < 1e-9:
        return False
    H = H / H[2, 2]
    det = np.linalg.det(H[:2, :2])
    return 0.5 < det < 2.0 and abs(H[2, 0]) < 2e-3 and abs(H[2, 1]) < 2e-3


def chain_path(grays: list[np.ndarray]) -> list[np.ndarray]:
    """G[t] maps frame-0 coordinates to frame-t coordinates (coarse; drifts)."""
    G = [np.eye(3)]
    for t in range(1, len(grays)):
        h = None
        p0 = _features(grays[t - 1], 400)
        if p0 is not None and len(p0) >= 8:
            p1, ok = _track(grays[t - 1], grays[t], p0)
            h, _ = _fit(p0[ok], p1[ok])
        G.append((h if h is not None else np.eye(3)) @ G[-1])
    return G


def _corner_motion(H: np.ndarray, w: int, h: int) -> float:
    """Mean corner displacement (px) of H applied to the frame rectangle."""
    c = np.float32([[0, 0], [w, 0], [w, h], [0, h]]).reshape(-1, 1, 2)
    return float(np.linalg.norm(cv2.perspectiveTransform(c, H) - c, axis=2).mean())


def trim_ends(G: list[np.ndarray], w: int, h: int, fps: float) -> tuple[int, int]:
    """[a, b) without the fast camera moves at the ends (raising / lowering
    the phone around a Live Photo). Only contiguous end runs are cut."""
    n = len(G)
    if n < 3:
        return 0, n
    step = [0.0] + [_corner_motion(G[t] @ np.linalg.inv(G[t - 1]), w, h) for t in range(1, n)]
    med = float(np.median(step[1:]))
    limit = max(3.0 * med, 0.02 * math.hypot(w, h))
    min_len = max(3, round(MIN_SECONDS * fps))
    a, b = 0, n
    while b - a > min_len and step[b - 1] > limit:
        b -= 1
    while b - a > min_len and step[a + 1] > limit:
        a += 1
    return a, b


# ---- 4. drift-free lock to a reference frame -------------------------------------
def lock_to_reference(grays: list[np.ndarray], G: list[np.ndarray], ref: int,
                      a: int = 0, b: int | None = None,
                      iters: int = 3) -> tuple[list[np.ndarray], dict]:
    """H[t] maps REFERENCE coordinates to frame-t coordinates, fitted only to
    points classified as background. Only frames [a, b) are tracked and vote
    (trimmed ends must not decide what is background); outside the range H
    is the coarse path. Returns (H list, stats); MotionError when too few
    background points survive for the lock to mean anything."""
    n = len(grays)
    b = n if b is None else b
    span = range(a, b)
    pts = _features(grays[ref], 800)
    if pts is None or len(pts) < 12:
        raise MotionError("not enough texture to track (try a scene with more detail)")
    N = len(pts)
    obs = np.zeros((n, N, 2), np.float32)
    valid = np.zeros((n, N), bool)
    Gr_inv = np.linalg.inv(G[ref])
    for t in span:
        if t == ref:
            obs[t], valid[t] = pts, True
            continue
        guess = cv2.perspectiveTransform(pts.reshape(-1, 1, 2), G[t] @ Gr_inv).reshape(-1, 2)
        obs[t], valid[t] = _track(grays[ref], grays[t], pts, guess)

    # Points that vanish in many frames are usually occluded by the subject.
    seen = valid[a:b].mean(axis=0) >= 0.6
    bg = seen.copy()
    H = [G[t] @ Gr_inv for t in range(n)]
    for _ in range(iters):
        resid = np.full((n, N), np.inf, np.float32)
        for t in span:
            use = valid[t] & bg
            Ht, _ = _fit(pts[use], obs[t][use], thresh=1.5) if use.sum() >= 4 else (None, None)
            if Ht is None:        # lean on the coarse path rather than fail outright
                Ht = G[t] @ Gr_inv
            H[t] = Ht
            proj = cv2.perspectiveTransform(pts.reshape(-1, 1, 2), Ht).reshape(-1, 2)
            r = np.linalg.norm(proj - obs[t], axis=1)
            resid[t, valid[t]] = r[valid[t]]
        # A subject point disagrees with the camera in SOME frames (a hand that
        # waves half the time) -> score on a high percentile, not the median.
        masked = np.where(np.isfinite(resid[a:b]), resid[a:b], np.nan)
        with np.errstate(all="ignore"):
            score = np.nanpercentile(masked, 80, axis=0)
        score = np.nan_to_num(score, nan=np.inf)
        base = float(np.median(score[bg])) if bg.any() else 1.0
        new_bg = (score < max(1.5, 3.0 * base)) & seen
        if new_bg.sum() < MIN_BACKGROUND_POINTS:
            break
        if np.array_equal(new_bg, bg):
            break
        bg = new_bg
    if bg.sum() < MIN_BACKGROUND_POINTS:
        raise MotionError("couldn't tell the background from the subject — the "
                          "subject may fill too much of the frame")
    return H, {"points": int(N), "background_points": int(bg.sum())}


# ---- 5. crop -------------------------------------------------------------------
def _coverage(H: list[np.ndarray], w: int, h: int) -> list[np.ndarray]:
    """Per frame: boolean mask (reference coords) of pixels that frame covers."""
    ones = np.ones((h, w), np.uint8)
    return [cv2.warpPerspective(ones, np.linalg.inv(Ht), (w, h), flags=cv2.INTER_NEAREST,
                                borderValue=0).astype(bool) for Ht in H]


def largest_rect(mask: np.ndarray, aspect: float) -> tuple[int, int, int, int] | None:
    """Largest (x, y, w, h) with w/h == aspect fully inside mask, nearest the
    centre among equals. Binary search on size + summed-area table."""
    mh, mw = mask.shape
    sat = np.zeros((mh + 1, mw + 1), np.int64)
    sat[1:, 1:] = mask.astype(np.int64).cumsum(0).cumsum(1)

    def place(rh: int):
        rw = int(rh * aspect)
        if rw < 1 or rw > mw or rh > mh:
            return None
        win = sat[rh:, rw:] - sat[:-rh, rw:] - sat[rh:, :-rw] + sat[:-rh, :-rw]
        ys, xs = np.nonzero(win == rw * rh)
        if not len(ys):
            return None
        d = (xs + rw / 2 - mw / 2) ** 2 + (ys + rh / 2 - mh / 2) ** 2
        i = int(np.argmin(d))
        return int(xs[i]), int(ys[i]), rw, rh

    lo, hi, best = 1, mh, None
    while lo <= hi:
        mid = (lo + hi) // 2
        r = place(mid)
        if r:
            best, lo = r, mid + 1
        else:
            hi = mid - 1
    return best


def crop_for(H, w, h, a, b, ref, fps):
    """Crop rect for frames [a, b), trimming the shakiest end while the crop is
    poor. Returns (a, b, rect, edge_fraction)."""
    cover = _coverage(H, w, h)
    min_len = max(3, round(MIN_SECONDS * fps))

    def rect(a_, b_):
        m = np.logical_and.reduce(cover[a_:b_])
        m = cv2.erode(m.astype(np.uint8), np.ones((3, 3), np.uint8)).astype(bool)
        r = largest_rect(m, w / h)
        return r, (r[3] / h if r else 0.0)

    r, frac = rect(a, b)
    while frac < GOOD_CROP and b - a > min_len:
        da = _corner_motion(H[a], w, h) if a < ref else -1
        db = _corner_motion(H[b - 1], w, h) if b - 1 > ref else -1
        if da < 0 and db < 0:
            break
        if da >= db:
            a += 1
        else:
            b -= 1
        r, frac = rect(a, b)
    if r is None or frac < MIN_CROP:
        raise MotionError("too much camera movement to lock the background "
                          "(hold steadier, or try a shorter clip)")
    return a, b, r, frac


# ---- 6. loop ---------------------------------------------------------------------
def find_loop(small: np.ndarray, fps: float, min_seconds: float = 1.0):
    """Best (start, end) on stabilized small frames: frames [start, end) play,
    and `end` should look (and move) like `start`. Returns (start, end, cost)
    with cost a normalized mismatch (0 = perfect), or None when the clip is
    too short to hold a loop plus the crossfade frames before its start."""
    n = len(small)
    X = small.reshape(n, -1).astype(np.float32) / 255.0
    sq = (X * X).sum(1)
    D = np.sqrt(np.maximum(sq[:, None] + sq[None, :] - 2 * X @ X.T, 0) / X.shape[1])
    fade = _fade_len(fps)
    min_len = max(4, round(min_seconds * fps), int(0.4 * n))
    best = None
    scale = float(np.median(D[np.triu_indices(n, 1)])) + 1e-6
    for s in range(fade, n - min_len):      # the crossfade needs `fade` frames before s
        for e in range(s + min_len, n - 1):
            cost = D[s, e] + 0.5 * (D[s - 1, e - 1] + D[s + 1, e + 1])
            score = cost / scale - 0.15 * (e - s) / n     # prefer longer loops a little
            if best is None or score < best[0]:
                best = (score, s, e, cost / 2.0)
    if best is None:
        return None
    _, s, e, cost = best
    return s, e, float(cost)


def _fade_len(fps: float) -> int:
    return int(min(10, max(2, round(0.25 * fps))))


# ---- 7. render -------------------------------------------------------------------
def _warp_matrix(Ht: np.ndarray, proxy_scale: float, work_scale: float,
                 rect: tuple[int, int, int, int], out_w: int, out_h: int) -> np.ndarray:
    """Matrix taking WORK-resolution frame-t pixels to output pixels:
    work -> proxy (scale) -> reference (H^-1) -> crop -> output."""
    x, y, rw, rh = rect
    to_proxy = np.diag([proxy_scale / work_scale, proxy_scale / work_scale, 1.0])
    crop = np.array([[out_w / rw, 0, -x * out_w / rw],
                     [0, out_h / rh, -y * out_h / rh],
                     [0, 0, 1]], dtype=np.float64)
    return crop @ np.linalg.inv(Ht) @ to_proxy


def _even(v: int) -> int:
    return max(2, v - (v % 2))


def make_motion_still(data: bytes, output: str = "video", loop: bool = True) -> MotionResult:
    """The whole pipeline. Raises MotionError on anything the user can fix."""
    if output not in OUTPUTS:
        raise MotionError(f"output must be one of {list(OUTPUTS)}")
    video = source_video(data)
    p = probe(video)
    pw, ph = _proxy_size(p.width, p.height, TRACK_EDGE)
    grays = list(_frames(video, p, pw, ph, "gray"))
    if len(grays) < max(3, round(MIN_SECONDS * p.fps)):
        raise MotionError("clip is too short")

    G = chain_path(grays)
    a, b = trim_ends(G, pw, ph, p.fps)
    ref = (a + b) // 2
    H_all, stats = lock_to_reference(grays, G, ref, a, b)
    a, b, rect, frac = crop_for(H_all, pw, ph, a, b, ref, p.fps)

    # GIF: ~14 fps, but never faster than the source (a 10 fps clip must not
    # play at 1.4x). Delays are whole centiseconds.
    gif_delay = max(GIF_DELAY_CS, round(100.0 / p.fps))
    out_fps = p.fps if output == "video" else 100.0 / gif_delay
    # Frame indices (into the proxy timeline) that will be rendered.
    sel = _resample(a, b, p.fps, out_fps)

    found = find_loop(_stabilized_small(grays, H_all, rect, sel), out_fps) if loop else None
    if found is not None:
        s, e, cost = found
        fade = _fade_len(out_fps)
        play = list(range(s, e))
        loop_info = {"loop": True, "loop_frames": len(play), "loop_cost": round(cost, 4),
                     "fade_frames": fade}
    else:            # not asked for, or too short to loop honestly: play it once
        loop = False
        s, e, fade = 0, len(sel), 0
        play = list(range(len(sel)))
        loop_info = {"loop": False}

    # Output size: source pixels inside the crop (never upscale), capped per format.
    proxy_scale = pw / p.width
    crop_src_long = max(rect[2], rect[3]) / proxy_scale
    cap = VIDEO_MAX_EDGE if output == "video" else GIF_MAX_EDGE
    out_long = min(cap, crop_src_long)
    out_w = _even(round(out_long * rect[2] / max(rect[2], rect[3])))
    out_h = _even(round(out_long * rect[3] / max(rect[2], rect[3])))
    # Decode at the resolution where the crop is ~1:1 with the output, so the
    # warp never minifies (no aliasing) and swscale's AREA filter does the shrink.
    work_scale = min(1.0, (out_long / crop_src_long) * 1.15)
    ww, wh = _even(round(p.width * work_scale)), _even(round(p.height * work_scale))
    work_scale = ww / p.width

    needed = set(play) | set(range(s - fade, s))          # played + crossfade sources
    mats = {i: _warp_matrix(H_all[sel[i]], proxy_scale, work_scale, rect, out_w, out_h)
            for i in needed}
    frames = _render(video, p, ww, wh, sel, mats, out_w, out_h)
    seq = _assemble(frames, play, s, fade)

    info = {"output": output, "fps": round(out_fps, 3), "trim": [a, b],
            "crop": round(frac, 3), **stats, **loop_info}
    if output == "gif":
        data_out, poster, n_frames = encode_gif(seq, gif_delay)
        mime, ext = "image/gif", ".gif"
        repeats = 1
    else:
        repeats = 1
        if loop:
            loop_secs = len(play) / out_fps
            repeats = max(1, min(LOOP_MAX_REPEATS, math.ceil(LOOP_MIN_VIDEO_SECONDS / loop_secs)))
        data_out, poster, n_frames = encode_mp4(seq, out_fps, repeats=repeats)
        mime, ext = "video/mp4", ".mp4"
    info.update(frames=n_frames, duration=round(n_frames * repeats / out_fps, 2),
                repeats=repeats)
    return MotionResult(data_out, mime, ext, out_w, out_h, poster, info)


def _resample(a: int, b: int, src_fps: float, out_fps: float) -> list[int]:
    """Proxy-timeline indices in [a, b) sampled at out_fps (<= src_fps)."""
    if out_fps >= src_fps - 1e-6:
        return list(range(a, b))
    n = max(2, int((b - a) * out_fps / src_fps))
    return sorted({min(b - 1, a + round(i * src_fps / out_fps)) for i in range(n)})


def _stabilized_small(grays, H, rect, sel, edge: int = 64) -> np.ndarray:
    x, y, rw, rh = rect
    sw = max(8, round(edge * rw / max(rw, rh)))
    sh = max(8, round(edge * rh / max(rw, rh)))
    out = []
    crop = np.array([[sw / rw, 0, -x * sw / rw], [0, sh / rh, -y * sh / rh], [0, 0, 1]])
    for t in sel:
        # blur first: the loop test should compare shapes, not sensor noise
        g = cv2.GaussianBlur(grays[t], (0, 0), 1.5)
        out.append(cv2.warpPerspective(g, crop @ np.linalg.inv(H[t]), (sw, sh),
                                       flags=cv2.INTER_AREA, borderMode=cv2.BORDER_REPLICATE))
    return np.stack(out)


def _render(video, p, ww, wh, sel, mats, out_w, out_h):
    """Yields (index_into_sel, RGB frame) for every selected frame, in order.
    Decoding uses the same sampling as the proxy pass so indices line up."""
    wanted = {t: i for i, t in enumerate(sel) if i in mats}
    last = max(wanted) if wanted else -1
    for t, arr in enumerate(_frames(video, p, ww, wh, "rgb24")):
        if t > last:
            break
        i = wanted.get(t)
        if i is None:
            continue
        yield i, cv2.warpPerspective(arr, mats[i], (out_w, out_h), flags=cv2.INTER_LINEAR,
                                     borderMode=cv2.BORDER_REPLICATE)


def _assemble(frames, play: list[int], s: int, fade: int) -> Iterator[np.ndarray]:
    """Stream the played frames; the last `fade` frames are blended with the
    frames just BEFORE the loop start, so the end flows into frame `s`.
    Only the fade frames are buffered."""
    e = play[-1] + 1 if play else 0
    pre = {}                         # frames s-fade .. s-1, held for the blend
    tail_start = e - fade
    for i, f in frames:
        if fade and s - fade <= i < s:
            pre[i] = f
        if i < (play[0] if play else 0) or i >= e:
            continue
        if fade and i >= tail_start:
            j = i - tail_start                              # 0..fade-1
            alpha = (j + 1) / (fade + 1)
            src = pre.get(s - fade + j)
            if src is not None:
                f = cv2.addWeighted(f, 1 - alpha, src, alpha, 0)
        yield f


def encode_mp4(frames: Iterator[np.ndarray], fps: float, repeats: int = 1):
    """H.264 yuv420p MP4, faststart, no audio track. `repeats` > 1 muxes the
    same encoded packets again with shifted timestamps (closed GOP, so each
    repeat starts on an IDR frame): a looped clip then lasts long enough to
    read as a loop in apps that play a video once. Returns
    (bytes, poster_jpeg, frames_per_repeat)."""
    rate = _rate(fps)
    # faststart (moov before mdat: playback starts before the download ends)
    # is a second muxer pass that REOPENS the output by name — so this one
    # encoder writes to a private temp file instead of a BytesIO.
    with tempfile.TemporaryDirectory(prefix="imager-mp4-") as tmp:
        path = os.path.join(tmp, "out.mp4")
        poster, n = _mux_mp4(frames, rate, repeats, path)
        with open(path, "rb") as fh:
            return fh.read(), poster, n


def _mux_mp4(frames, rate, repeats, path):
    packets, poster, n, st = [], None, 0, None
    with av.open(path, "w", format="mp4", options={"movflags": "+faststart"}) as out:
        for f in frames:
            if st is None:
                st = out.add_stream("libx264", rate=rate)
                st.width, st.height = f.shape[1], f.shape[0]
                st.pix_fmt = "yuv420p"
                st.codec_context.time_base = 1 / rate
                st.options = {"crf": str(VIDEO_CRF), "preset": "fast",
                              "profile": "high", "open-gop": "0"}
                poster = _jpeg(f)
            vf = av.VideoFrame.from_ndarray(f, format="rgb24")
            vf.pts = n
            vf.time_base = 1 / rate
            n += 1
            packets.extend(st.encode(vf))
        if st is None:
            raise MotionError("nothing to encode")
        packets.extend(st.encode(None))
        seconds = n / rate                     # one repeat, exactly
        for r in range(repeats):
            for pk in packets:
                if r == 0:
                    out.mux(pk)                # may rebase pk's timestamps in place
                    continue
                tb = pk.time_base
                shift = round(r * seconds / tb)
                q = av.Packet(bytes(pk))
                q.stream = st
                q.time_base = tb
                q.pts = None if pk.pts is None else pk.pts + shift
                q.dts = None if pk.dts is None else pk.dts + shift
                q.duration = pk.duration
                q.is_keyframe = pk.is_keyframe
                out.mux(q)
    return poster, n


def _rate(fps: float):
    from fractions import Fraction
    return Fraction(fps).limit_denominator(1001)


_BAYER8 = (np.array([[0, 32, 8, 40, 2, 34, 10, 42], [48, 16, 56, 24, 50, 18, 58, 26],
                     [12, 44, 4, 36, 14, 46, 6, 38], [60, 28, 52, 20, 62, 30, 54, 22],
                     [3, 35, 11, 43, 1, 33, 9, 41], [51, 19, 59, 27, 49, 17, 57, 25],
                     [15, 47, 7, 39, 13, 45, 5, 37], [63, 31, 55, 23, 61, 29, 53, 21]],
                    np.float32) + 0.5) / 64.0 - 0.5


def encode_gif(frames: Iterator[np.ndarray], delay_cs: int):
    """Looping GIF tuned for a locked background. Returns
    (bytes, poster_jpeg, n_frames).

    * ONE global palette (255 colours from a mosaic of sampled frames) +
      position-fixed Bayer dithering: identical pixels always dither to
      identical indices, so nothing shimmers frame to frame.
    * Static-pixel hold: a pixel only updates when it changes by more than
      GIF_HOLD_THRESHOLD, so the background's interpolation/codec wobble
      is frozen bit-identical.
    * Transparent deltas: after frame 0, every unchanged pixel is written as
      the reserved transparent index (disposal 1 = keep the previous frame),
      so LZW stores the background as long runs of one symbol and the file
      carries little more than the moving subject.
    Frames are buffered as 1-byte palette indices, never as RGB."""
    frames = list(frames)
    if not frames:
        raise MotionError("nothing to encode")
    poster = _jpeg(frames[0])
    sample = frames[:: max(1, len(frames) // 12)]
    mosaic = Image.fromarray(np.concatenate([f[::2, ::2] for f in sample], axis=0))
    pal_img = mosaic.quantize(colors=255, method=Image.Quantize.MEDIANCUT,
                              dither=Image.Dither.NONE)
    pal = np.array(pal_img.getpalette()[: 255 * 3], np.float32).reshape(-1, 3)
    pal = np.vstack([pal, np.zeros((255 - len(pal), 3), np.float32)])[:255]
    lut = _palette_lut(pal)
    h, w = frames[0].shape[:2]
    thr = np.tile(_BAYER8, (h // 8 + 1, w // 8 + 1))[:h, :w, None] * 10.0
    flat_pal = pal.astype(np.uint8).ravel().tolist() + [0, 0, 0]      # 255 = transparent
    kernel = np.ones((3, 3), np.uint8)
    held, prev_idx, pimgs = None, None, []
    for f in frames:
        f = f.astype(np.int16)
        if held is None:
            held = f.copy()
        else:
            moved = (np.abs(f - held).max(axis=2) > GIF_HOLD_THRESHOLD).astype(np.uint8)
            moved = cv2.dilate(moved, kernel).astype(bool)
            held[moved] = f[moved]
        q = np.clip(held.astype(np.float32) + thr, 0, 255).astype(np.uint16) >> 3
        idx = lut[(q[..., 0] << 10) | (q[..., 1] << 5) | q[..., 2]]
        out = idx.copy()
        if prev_idx is not None:
            out[idx == prev_idx] = _GIF_CLEAR
        prev_idx = idx
        im = Image.fromarray(out, mode="P")
        im.putpalette(flat_pal)
        im.info["transparency"] = _GIF_CLEAR
        pimgs.append(im)
    del frames
    buf = io.BytesIO()
    pimgs[0].save(buf, "GIF", save_all=True, append_images=pimgs[1:], loop=0,
                  duration=delay_cs * 10, disposal=1, optimize=False,
                  transparency=_GIF_CLEAR)
    return buf.getvalue(), poster, len(pimgs)


_GIF_CLEAR = 255


def _palette_lut(pal: np.ndarray) -> np.ndarray:
    """32^3 LUT: RGB>>3 -> nearest palette index (never the transparent one)."""
    g = np.arange(32, dtype=np.float32) * 8 + 4
    cube = np.stack(np.meshgrid(g, g, g, indexing="ij"), -1).reshape(-1, 3)
    lut = np.empty(len(cube), np.uint8)
    for i in range(0, len(cube), 4096):
        d = ((cube[i:i + 4096, None, :] - pal[None]) ** 2).sum(-1)
        lut[i:i + 4096] = d.argmin(1)
    return lut


def _jpeg(rgb: np.ndarray) -> bytes:
    buf = io.BytesIO()
    Image.fromarray(rgb).save(buf, "JPEG", quality=88)
    return buf.getvalue()
