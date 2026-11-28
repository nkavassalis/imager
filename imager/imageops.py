"""Image compositing — Pillow only, pure functions, no SQL, no Flask.

Three still tools (see AGENTS.md "Design decisions"; motion stills live in
motion.py):
  resize_for_ig   any photo padded on a solid colour to a 1080x1080 square —
                  Instagram feed posts reject landscape, so we letterbox.
  collage_two     two photos at a common width (the smaller one's — never
                  upscaled), stacked vertically: two 4032x3024 shots -> 4032x6048.
  collage_four    four photos, all the same orientation (no mixed), 2x2 grid,
                  each cover-cropped to a common tile aspect (their median),
                  tile width = the minimum source width.

Every output is a JPEG byte string, quality JPEG_QUALITY.
"""
from __future__ import annotations

import io
import math

from PIL import Image, ImageOps

try:  # iPhone HEIC/HEIF. Without this, Pillow's MPO plugin claims the HEIF
      # ftyp box and a plain HEIC opens as format "MPO" — the 2026-11-28
      # "unsupported format MPO" report from the real iPhone. Registering the
      # HEIF opener makes Image.open report "HEIF" and decode it properly.
    import pillow_heif
    pillow_heif.register_heif_opener()
except ImportError:  # pragma: no cover - dependency ships in requirements.txt
    pass

MAX_EDGE = 1080                 # IG tool only — Instagram's square post size
MAX_OUTPUT_PIXELS = 100_000_000  # sanity guard for full-resolution collages
JPEG_QUALITY = 90
MAX_INPUT_PIXELS = 60_000_000   # decompression-bomb guard (PIL default is ~89M; ours is tighter)
MAX_INPUT_BYTES = 25 * 1024 * 1024
ACCEPTED_FORMATS = {"JPEG", "PNG", "WEBP", "GIF", "BMP", "TIFF", "HEIF", "MPO"}
PAD_COLORS = {"black": (0, 0, 0), "white": (255, 255, 255)}


class ImageError(ValueError):
    """Bad user input — the web layer turns this into a JSON 400."""


def load_image(data: bytes, label: str = "image") -> Image.Image:
    """Validate + normalize an uploaded blob. Raises ImageError on anything we
    cannot safely turn into an RGB bitmap."""
    if not data:
        raise ImageError(f"{label}: empty upload")
    if len(data) > MAX_INPUT_BYTES:
        raise ImageError(f"{label}: file too large")
    buf = io.BytesIO(data)
    try:
        with Image.open(buf) as probe:
            fmt = (probe.format or "").upper()
            if fmt not in ACCEPTED_FORMATS:
                raise ImageError(
                    f"{label}: unsupported format {fmt or '?'} "
                    "(use JPEG, PNG, WEBP or HEIC)")
            probe.load()
    except ImageError:
        raise
    except Exception as exc:
        raise ImageError(f"{label}: not a readable image ({exc.__class__.__name__})") from None
    old_limit = Image.MAX_IMAGE_PIXELS
    Image.MAX_IMAGE_PIXELS = MAX_INPUT_PIXELS
    try:
        img = Image.open(io.BytesIO(data))
        img.load()
    except Exception as exc:
        raise ImageError(f"{label}: image rejected ({exc.__class__.__name__})") from None
    finally:
        Image.MAX_IMAGE_PIXELS = old_limit
    # iPhone photos carry an EXIF Orientation tag; honour it or rotated shots
    # come out sideways.
    img = ImageOps.exif_transpose(img)
    if img.mode != "RGB":
        img = img.convert("RGB")
    return img


def _encode(img: Image.Image) -> bytes:
    buf = io.BytesIO()
    img.save(buf, "JPEG", quality=JPEG_QUALITY, optimize=True)
    return buf.getvalue()


def size_of(jpeg: bytes) -> tuple[int, int]:
    """(width, height) of one of our JPEG outputs — the web layer records these.
    Our own 100 MP budget canvas exceeds Pillow's default 89 MP bomb warning
    threshold, so the limit is lifted for OUR bytes only (never for uploads —
    load_image keeps the tight guard)."""
    old_limit = Image.MAX_IMAGE_PIXELS
    Image.MAX_IMAGE_PIXELS = None
    try:
        with Image.open(io.BytesIO(jpeg)) as im:
            return im.size
    finally:
        Image.MAX_IMAGE_PIXELS = old_limit


def _fit(img: Image.Image, edge: int) -> Image.Image:
    """Scale so the long edge is `edge` (never upscale beyond that)."""
    w, h = img.size
    scale = edge / max(w, h)
    return img.resize((max(1, round(w * scale)), max(1, round(h * scale))), Image.LANCZOS)


def _cover(img: Image.Image, tw: int, th: int) -> Image.Image:
    """Scale to cover tw x th, then center-crop (the classic 'fill' crop)."""
    w, h = img.size
    scale = max(tw / w, th / h)
    scaled = img.resize((max(1, round(w * scale)), max(1, round(h * scale))), Image.LANCZOS)
    left = (scaled.width - tw) // 2
    top = (scaled.height - th) // 2
    return scaled.crop((left, top, left + tw, top + th))


def resize_for_ig(data: bytes, pad: str = "black") -> bytes:
    """Pad a photo with a solid colour to a 1080x1080 square (Instagram post)."""
    if pad not in PAD_COLORS:
        raise ImageError(f"pad must be one of {sorted(PAD_COLORS)}")
    img = load_image(data, "photo")
    canvas = Image.new("RGB", (MAX_EDGE, MAX_EDGE), PAD_COLORS[pad])
    fitted = _fit(img, MAX_EDGE)
    canvas.paste(fitted, ((MAX_EDGE - fitted.width) // 2, (MAX_EDGE - fitted.height) // 2))
    return _encode(canvas)


def collage_two(datas: list[bytes]) -> bytes:
    """Stack two photos vertically at a common width.

    Source resolution is preserved (Nick, 2026-11-28: the 1080 cap belongs to
    the IG tool, not the collages): the shared width is the MINIMUM of the
    two source widths, so the smaller photo is never upscaled and the larger
    is downscaled only as much as alignment requires."""
    if len(datas) != 2:
        raise ImageError("exactly two photos are required")
    imgs = [load_image(d, f"photo {i + 1}") for i, d in enumerate(datas)]
    target_w = min(i.width for i in imgs)
    target_w = _shrink_to_budget(target_w, lambda w: (w, _stacked_height(imgs, w)))
    tiles = []
    for img in imgs:
        scale = target_w / img.width
        tiles.append(img.resize((target_w, max(1, round(img.height * scale))), Image.LANCZOS))
    canvas = Image.new("RGB", (target_w, sum(t.height for t in tiles)))
    y = 0
    for t in tiles:
        canvas.paste(t, (0, y))
        y += t.height
    return _encode(canvas)


def _stacked_height(imgs: list[Image.Image], w: int) -> int:
    return sum(max(1, round(i.height * w / i.width)) for i in imgs)


def _orientation(img: Image.Image) -> str:
    w, h = img.size
    return "L" if w > h else ("P" if h > w else "S")


def collage_four(datas: list[bytes]) -> bytes:
    """2x2 collage of four photos at source resolution: the tile width is the
    MINIMUM source width (never upscale), tiles are cover-cropped to the
    median aspect of the set. All four must share an orientation (squares
    are wildcards); landscape in -> landscape out, portrait in -> portrait
    out."""
    if len(datas) != 4:
        raise ImageError("exactly four photos are required")
    imgs = [load_image(d, f"photo {i + 1}") for i, d in enumerate(datas)]
    orients = {_orientation(i) for i in imgs} - {"S"}
    if orients == {"L", "P"}:
        raise ImageError("all four photos must be the same orientation "
                         "(four landscape or four portrait, not mixed)")
    aspects = sorted(i.width / i.height for i in imgs)
    tile_aspect = (aspects[1] + aspects[2]) / 2.0   # median of four

    def canvas_for(tile_w: int) -> tuple[int, int]:
        return tile_w * 2, max(2, round(tile_w / tile_aspect)) * 2

    tile_w = min(i.width for i in imgs)
    tile_w = _shrink_to_budget(tile_w, lambda w: canvas_for(w))
    tile_h = max(1, round(tile_w / tile_aspect))
    canvas = Image.new("RGB", canvas_for(tile_w))
    for idx, img in enumerate(imgs):
        canvas.paste(_cover(img, tile_w, tile_h),
                     ((idx % 2) * tile_w, (idx // 2) * tile_h))
    return _encode(canvas)


def _shrink_to_budget(base_w: int, dims) -> int:
    """Full-resolution collages are unbounded by design; this is the one
    sanity guard — shrink the working width until the canvas fits the pixel
    budget (pathological inputs only; phone photos never get close)."""
    w = max(1, base_w)
    total = dims(w)[0] * dims(w)[1]
    if total > MAX_OUTPUT_PIXELS:
        w = max(1, int(w * math.sqrt(MAX_OUTPUT_PIXELS / total)))
    return w
