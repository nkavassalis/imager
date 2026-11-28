"""Image compositing — Pillow only, pure functions, no SQL, no Flask.

Three tools (see AGENTS.md "Design decisions"):
  resize_for_ig   landscape (any) photo padded on a solid colour to a 1080x1080
                  square — Instagram feed posts reject landscape, so we letterbox.
  collage_two     two photos normalized to the same width, stacked vertically
                  (a "fat portrait": two 4:3 landscapes -> 1080x~1620).
  collage_four    four photos, all the same orientation (no mixed), 2x2 grid,
                  each cover-cropped to a common tile aspect (their median).

Every output is a JPEG byte string, quality JPEG_QUALITY.
"""
from __future__ import annotations

import io

from PIL import Image, ImageOps

try:  # iPhone HEIC/HEIF. Without this, Pillow's MPO plugin claims the HEIF
      # ftyp box and a plain HEIC opens as format "MPO" — the 2026-11-28
      # "unsupported format MPO" report from the real iPhone. Registering the
      # HEIF opener makes Image.open report "HEIF" and decode it properly.
    import pillow_heif
    pillow_heif.register_heif_opener()
except ImportError:  # pragma: no cover - dependency ships in requirements.txt
    pass

MAX_EDGE = 1080                 # canonical output width/height unit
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
    """(width, height) of one of our JPEG outputs — the web layer records these."""
    with Image.open(io.BytesIO(jpeg)) as im:
        return im.size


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
    """Stack two photos vertically at a common width of MAX_EDGE."""
    if len(datas) != 2:
        raise ImageError("exactly two photos are required")
    imgs = [load_image(d, f"photo {i + 1}") for i, d in enumerate(datas)]
    tiles = []
    for img in imgs:
        w, h = img.size
        scale = MAX_EDGE / w
        tiles.append(img.resize((MAX_EDGE, max(1, round(h * scale))), Image.LANCZOS))
    total_h = sum(t.height for t in tiles)
    canvas = Image.new("RGB", (MAX_EDGE, total_h))
    y = 0
    for t in tiles:
        canvas.paste(t, (0, y))
        y += t.height
    return _encode(canvas)


def _orientation(img: Image.Image) -> str:
    w, h = img.size
    return "L" if w > h else ("P" if h > w else "S")


def collage_four(datas: list[bytes]) -> bytes:
    """2x2 collage of four photos. All four must share an orientation (squares
    are compatible with both); landscape in -> landscape out, portrait in ->
    portrait out. Each tile is cover-cropped to the median aspect of the set."""
    if len(datas) != 4:
        raise ImageError("exactly four photos are required")
    imgs = [load_image(d, f"photo {i + 1}") for i, d in enumerate(datas)]
    orients = {_orientation(i) for i in imgs} - {"S"}
    if orients == {"L", "P"}:
        raise ImageError("all four photos must be the same orientation "
                         "(four landscape or four portrait, not mixed)")
    aspects = sorted(i.width / i.height for i in imgs)
    tile_aspect = (aspects[1] + aspects[2]) / 2.0   # median of four
    tile_w = MAX_EDGE // 2
    tile_h = max(1, round(tile_w / tile_aspect))
    canvas = Image.new("RGB", (tile_w * 2, tile_h * 2))
    for idx, img in enumerate(imgs):
        canvas.paste(_cover(img, tile_w, tile_h),
                     ((idx % 2) * tile_w, (idx // 2) * tile_h))
    return _encode(canvas)
