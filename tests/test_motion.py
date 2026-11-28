"""Motion-still pipeline (imager/motion.py) — hermetic, no Flask.

Synthetic clips have KNOWN ground truth (helpers.shaky_clip): a static
textured world, a jittering handheld camera, and a subject moving on its own.
A correct motion still makes the world stand still and leaves the subject
moving. Each clip is ~1-2 s at 320x240 so the tier stays fast.
"""
import io

import av
import numpy as np
import pytest
from helpers import heic, motion_photo, shaky_clip
from PIL import Image

from imager import motion

# ---- measurement helpers -------------------------------------------------------


def decode(blob: bytes) -> list[np.ndarray]:
    with av.open(io.BytesIO(blob)) as c:
        return [f.to_ndarray(format="rgb24") for f in c.decode(video=0)]


def gif_frames(blob: bytes) -> list[np.ndarray]:
    im = Image.open(io.BytesIO(blob))
    out = []
    for i in range(im.n_frames):
        im.seek(i)
        out.append(np.asarray(im.convert("RGB")))
    return out


def background_drift(frames: list[np.ndarray]) -> float:
    """Median over pixels of the mean |frame_t - frame_0| (gray levels).
    The subject covers a small area, so the median measures the background."""
    a = np.stack([f.astype(np.float32).mean(axis=2) for f in frames])
    return float(np.median(np.abs(a - a[0]).mean(axis=0)))


def subject_centroids(frames: list[np.ndarray]) -> list[tuple[float, float]]:
    """Centre of the bright-yellow disc in each frame (the moving subject)."""
    out = []
    for f in frames:
        f = f.astype(int)
        m = (f[..., 0] > 200) & (f[..., 1] > 190) & (f[..., 2] < 110)
        ys, xs = np.nonzero(m)
        out.append((xs.mean(), ys.mean()) if len(xs) > 20 else (np.nan, np.nan))
    return out


@pytest.fixture(scope="module")
def clip():
    return shaky_clip(n=60, period=30)


@pytest.fixture(scope="module")
def still_video(clip):
    return motion.make_motion_still(clip, "video", loop=False)


# ---- the core promise: background locked, subject free ---------------------------

def test_background_is_locked(clip, still_video):
    before = background_drift(decode(clip))
    after = background_drift(decode(still_video.data))
    assert before > 10, "fixture should actually shake"
    assert after < 3.0 and after < before / 6, (before, after)


def test_subject_keeps_moving(still_video):
    cs = np.array(subject_centroids(decode(still_video.data)))
    cs = cs[~np.isnan(cs[:, 0])]
    assert len(cs) > 20
    span = np.ptp(cs, axis=0)
    assert span.max() > 40, f"subject should travel across the frame, moved {span}"


def test_no_black_borders(still_video):
    """The crop keeps only what EVERY warped frame covers: no empty wedges."""
    for f in decode(still_video.data)[::10]:
        edge = np.concatenate([f[0], f[-1], f[:, 0], f[:, -1]]).astype(int)
        assert (edge.sum(axis=1) < 30).mean() < 0.05


def test_output_is_h264_mp4_without_audio():
    src = shaky_clip(n=40, audio=True)
    with av.open(io.BytesIO(src)) as c:
        assert c.streams.audio, "fixture must carry an audio track"
    res = motion.make_motion_still(src, "video", loop=False)
    with av.open(io.BytesIO(res.data)) as c:
        assert not c.streams.audio, "audio must be dropped"
        v = c.streams.video[0]
        assert v.codec_context.name == "h264" and v.codec_context.pix_fmt == "yuv420p"
    assert res.mime == "video/mp4" and res.ext == ".mp4"
    assert res.width % 2 == 0 and res.height % 2 == 0      # yuv420p needs even dims
    assert res.data[4:8] == b"ftyp" and res.data.find(b"moov") < res.data.find(b"mdat"), \
        "faststart: moov must precede mdat so iOS can start playing early"


def test_poster_is_the_first_frame(still_video):
    with Image.open(io.BytesIO(still_video.poster)) as im:
        assert im.format == "JPEG" and im.size == (still_video.width, still_video.height)


def test_never_upscales(still_video):
    assert still_video.width <= 320 and still_video.height <= 240


def test_rotation_metadata_is_honoured():
    """iPhone portrait clips are stored sideways + a display matrix. The
    fixture stores a LANDSCAPE view rotated; honouring the tag restores
    landscape, and the lock still works in display coordinates."""
    src = shaky_clip(n=40, rotation=90)
    with av.open(io.BytesIO(src)) as c:
        cc = c.streams.video[0].codec_context
        assert cc.height > cc.width, "stored sideways"
    res = motion.make_motion_still(src, "video", loop=False)
    assert res.width > res.height
    assert background_drift(decode(res.data)) < 3.0


def test_high_fps_is_halved():
    res = motion.make_motion_still(shaky_clip(n=60, fps=60), "video", loop=False)
    assert res.info["fps"] == 30


def test_phone_lowering_tail_is_trimmed():
    res = motion.make_motion_still(shaky_clip(n=60, lower=8), "video", loop=False)
    a, b = res.info["trim"]
    assert b <= 60 - 6, f"fast sweep at the end should be cut, kept [{a}, {b})"


# ---- loops -------------------------------------------------------------------------

def test_find_loop_recovers_the_period():
    """Pure function: frames repeating every 12 -> the loop is a multiple of 12."""
    rng = np.random.default_rng(1)
    base = rng.integers(0, 255, (12, 16, 16)).astype(np.uint8)
    frames = np.concatenate([base] * 4)
    s, e, cost = motion.find_loop(frames, fps=12)
    assert (e - s) % 12 == 0 and cost < 1e-3


def test_loop_matches_subject_period(clip):
    res = motion.make_motion_still(clip, "video", loop=True)
    assert res.info["loop"] is True
    assert abs(res.info["loop_frames"] - 30) <= 1, res.info
    assert res.info["repeats"] >= 2              # looped MP4s run >= ~4 s


def test_looped_video_seam_is_smooth(clip):
    """Last frame of one repeat -> first frame of the next must differ no more
    than an ordinary frame step (the crossfade hides the seam)."""
    res = motion.make_motion_still(clip, "video", loop=True)
    fs = decode(res.data)
    n = res.info["frames"]
    assert len(fs) == n * res.info["repeats"]
    step = [np.abs(fs[i + 1].astype(int) - fs[i]).mean() for i in range(n - 1)]
    seam = np.abs(fs[n].astype(int) - fs[n - 1]).mean()
    assert seam <= 2.0 * np.median(step) + 1.0, (seam, np.median(step))


def test_unlooped_keeps_the_whole_trimmed_clip(clip, still_video):
    a, b = still_video.info["trim"]
    assert still_video.info["frames"] == b - a and still_video.info["repeats"] == 1


# ---- GIF ----------------------------------------------------------------------------

@pytest.fixture(scope="module")
def gif(clip):
    return motion.make_motion_still(clip, "gif", loop=True)


def test_gif_loops_forever_at_its_frame_rate(gif):
    with Image.open(io.BytesIO(gif.data)) as im:
        assert im.format == "GIF" and im.n_frames == gif.info["frames"] > 5
        assert im.info.get("loop") == 0
        assert im.info.get("duration") == motion.GIF_DELAY_CS * 10
    assert gif.mime == "image/gif" and gif.ext == ".gif"


def test_gif_background_is_bit_identical(gif):
    """Static-pixel hold + global palette + ordered dither: consecutive frames
    may differ only where the subject is."""
    fs = gif_frames(gif.data)
    changed = [(np.abs(fs[i + 1].astype(int) - fs[i]).max(axis=2) > 0).mean()
               for i in range(len(fs) - 1)]
    assert max(changed) < 0.2, changed


def test_gif_stays_within_its_size_cap():
    res = motion.make_motion_still(shaky_clip(w=960, h=720, n=30, shake=12), "gif", loop=False)
    assert max(res.width, res.height) <= motion.GIF_MAX_EDGE


# ---- inputs -----------------------------------------------------------------------

def test_motion_photo_with_xmp_offset(clip):
    blob = motion_photo(clip, xmp=True)
    assert motion.source_video(blob) == clip


def test_motion_photo_without_xmp_is_found_by_scanning(clip):
    assert motion.source_video(motion_photo(clip, xmp=False)) == clip


def test_heic_motion_photo(clip):
    """HEIC Motion Photos (newer Pixels/Samsungs): the image's own ftyp is a
    HEIF brand and must be skipped; the appended MP4's is found."""
    assert motion.source_video(motion_photo(clip, heic_still=True)) == clip


def test_live_photo_still_explains_the_fix():
    """An Apple Live Photo HEIC carries no video (Apple pairs a separate
    .MOV). The error must tell Nick exactly what to do instead."""
    with pytest.raises(motion.MotionError, match="Save as Video"):
        motion.make_motion_still(heic(640, 480), "video")


@pytest.mark.parametrize("blob,needle", [
    (b"", "empty"),
    (b"not a video at all" * 50, "readable video"),
])
def test_garbage_is_a_motion_error(blob, needle):
    with pytest.raises(motion.MotionError, match=needle):
        motion.make_motion_still(blob, "video")


def test_too_long_is_refused():
    with pytest.raises(motion.MotionError, match="under"):
        motion.make_motion_still(shaky_clip(n=34, fps=2), "video")


def test_textureless_scene_is_refused():
    with pytest.raises(motion.MotionError, match="texture"):
        motion.make_motion_still(shaky_clip(n=30, flat=True, subject=False), "video")


def test_bad_output_kind():
    with pytest.raises(motion.MotionError, match="output"):
        motion.make_motion_still(b"x", "webm")


# ---- pure helpers --------------------------------------------------------------------

def test_largest_rect_keeps_aspect_and_stays_inside():
    mask = np.zeros((100, 140), bool)
    mask[10:90, 20:130] = True
    x, y, w, h = motion.largest_rect(mask, 4 / 3)
    assert abs(w / h - 4 / 3) < 0.02
    assert mask[y:y + h, x:x + w].all()
    assert h >= 79                                    # as big as the mask allows


def test_mp4_repeats_are_monotonic_and_decode_cleanly():
    frames = [np.full((64, 96, 3), v, np.uint8) for v in range(0, 250, 25)]
    blob, poster, n = motion.encode_mp4(iter(frames), 10, repeats=3)
    with av.open(io.BytesIO(blob)) as c:
        pts = [f.pts for f in c.decode(video=0)]
    assert n == 10 and len(pts) == 30
    assert all(b > a for a, b in zip(pts, pts[1:], strict=False))


# ---- review regressions ------------------------------------------------------------


def test_60fps_decimation_takes_every_other_frame():
    """60 -> 30 must keep source frames 0, 2, 4, ... — a float tie in the
    sampling rule used to alternate 1- and 3-frame gaps (visible stutter)."""
    clip60 = shaky_clip(n=40, fps=60)
    p = motion.probe(clip60)
    every = list(motion._frames(clip60, p, 160, 120, "gray", fps=60))
    halved = list(motion._frames(clip60, p, 160, 120, "gray"))
    assert p.fps == 30 and len(halved) == len(every[::2])
    for got, want in zip(halved, every[::2], strict=True):
        assert np.array_equal(got, want)


def test_short_clip_is_not_given_a_fake_loop():
    """Too short for a real loop + crossfade: play once, don't repeat a hard cut."""
    res = motion.make_motion_still(shaky_clip(n=24), "video", loop=True)
    assert res.info["loop"] is False and res.info["repeats"] == 1


def test_find_loop_leaves_room_for_the_crossfade():
    rng = np.random.default_rng(3)
    small = rng.integers(0, 255, (40, 8, 8), dtype=np.uint8)
    s, e, _ = motion.find_loop(small, fps=12)
    assert s >= motion._fade_len(12)
    assert motion.find_loop(small[:10], fps=12) is None


def test_low_fps_gif_keeps_real_time():
    res = motion.make_motion_still(shaky_clip(n=20, fps=10), "gif", loop=False)
    im = Image.open(io.BytesIO(res.data))
    im.seek(1)
    assert im.info["duration"] == 100        # 10 fps, not sped up to ~14


def test_subject_filling_the_frame_is_refused():
    """No credible background -> honest error, never an unlocked 'success'."""
    with pytest.raises(motion.MotionError, match="background from the subject"):
        motion.make_motion_still(shaky_clip(n=45, subject_size=0.6), "video", loop=False)


def test_ftyp_flood_is_cheap():
    import time
    blob = b"\xff\xd8" + b"xxxxftyp" * 2_000_000
    t = time.monotonic()
    assert motion.find_embedded_video(blob) is None
    assert time.monotonic() - t < 1.0


def test_too_many_frames_is_refused(monkeypatch):
    monkeypatch.setattr(motion, "MAX_DECODED_FRAMES", 20)
    with pytest.raises(motion.MotionError, match="too many frames"):
        motion.make_motion_still(shaky_clip(n=30), "video")
