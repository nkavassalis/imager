"""The compositing math itself — pure Pillow, no Flask, no disk."""
import io

import pytest
from helpers import landscape, make_jpeg, portrait, square
from PIL import Image

from imager import imageops


def size_of(jpeg: bytes):
    import PIL.Image
    old = PIL.Image.MAX_IMAGE_PIXELS
    PIL.Image.MAX_IMAGE_PIXELS = None      # our own budget canvas can exceed the default
    try:
        with Image.open(io.BytesIO(jpeg)) as im:
            return im.size
    finally:
        PIL.Image.MAX_IMAGE_PIXELS = old


def near(px, want, tol=4):
    return all(abs(a - b) <= tol for a, b in zip(px, want, strict=True))


# --- load_image ---------------------------------------------------------------

def pixel(jpeg: bytes, xy):
    with Image.open(io.BytesIO(jpeg)) as im:
        return im.getpixel(xy)


def test_rejects_garbage_and_empty():
    with pytest.raises(imageops.ImageError):
        imageops.load_image(b"not an image at all")
    with pytest.raises(imageops.ImageError):
        imageops.load_image(b"")


def test_exif_orientation_is_applied():
    """A 1600x1200 JPEG tagged Orientation=6 (rotate 90 CW) must come back
    portrait — iPhone photos rely on this or rotated shots come out sideways."""
    ex = Image.Exif()
    ex[274] = 6
    buf = io.BytesIO()
    Image.new("RGB", (1600, 1200), (10, 20, 30)).save(buf, "JPEG", exif=ex.tobytes())
    img = imageops.load_image(buf.getvalue(), "photo")
    assert img.size == (1200, 1600)


# --- resize_for_ig --------------------------------------------------------------

def test_ig_square_with_black_pad():
    out = imageops.resize_for_ig(landscape(1600, 1200), "black")
    assert size_of(out) == (1080, 1080)
    assert pixel(out, (5, 5)) == (0, 0, 0)              # letterbox corner
    assert near(pixel(out, (540, 540)), (201, 42, 31))  # centre is the photo


def test_ig_square_with_white_pad():
    out = imageops.resize_for_ig(landscape(1600, 1200), "white")
    assert pixel(out, (5, 5)) == (255, 255, 255)


def test_ig_rejects_bad_pad():
    with pytest.raises(imageops.ImageError):
        imageops.resize_for_ig(landscape(), "plaid")


def test_ig_accepts_portrait_input_too():
    out = imageops.resize_for_ig(portrait(), "black")
    assert size_of(out) == (1080, 1080)
    assert pixel(out, (5, 540)) == (0, 0, 0)            # side bars


def test_heic_uploads_decode():
    """Regression (2026-11-28, real iPhone): an unregistered HEIC opens via
    Pillow's MPO plugin as format 'MPO' and got rejected. pillow-heif must be
    registered so HEIC is a first-class input."""
    import pytest
    pytest.importorskip("pillow_heif", reason="pillow-heif is in requirements.txt")
    from helpers import heic
    data = heic(1600, 1200)
    img = imageops.load_image(data, "photo")
    assert img.size == (1600, 1200) and img.mode == "RGB"
    out = imageops.resize_for_ig(data, "black")
    assert size_of(out) == (1080, 1080)


# --- collage_two ---------------------------------------------------------------

def test_duo_stack_dimensions():
    """Collages keep SOURCE resolution (Nick 2026-11-28): common width is the
    minimum input width, no 1080 cap."""
    out = imageops.collage_two([landscape(1600, 1200), landscape(1600, 1200)])
    assert size_of(out) == (1600, 2400)                 # fat portrait, full res


def test_duo_phone_resolution():
    out = imageops.collage_two([landscape(4032, 3024), landscape(4032, 3024)])
    assert size_of(out) == (4032, 6048)


def test_duo_mixed_widths_share_min_width_never_upscale():
    out = imageops.collage_two([landscape(4000, 3000), landscape(800, 600)])
    assert size_of(out) == (800, 1200)                  # downscaled to the SMALLER


def test_duo_requires_exactly_two():
    with pytest.raises(imageops.ImageError):
        imageops.collage_two([landscape()])
    with pytest.raises(imageops.ImageError):
        imageops.collage_two([landscape()] * 3)


# --- collage_four ---------------------------------------------------------------

def test_quad_landscape_in_landscape_out():
    out = imageops.collage_four([landscape(1600, 1200)] * 4)
    w, h = size_of(out)
    assert (w, h) == (3200, 2400)                       # full-res landscape collage


def test_quad_portrait_in_portrait_out():
    out = imageops.collage_four([portrait(1200, 1600)] * 4)
    w, h = size_of(out)
    assert (w, h) == (2400, 3200)                       # full-res portrait collage


def test_quad_phone_resolution():
    out = imageops.collage_four([landscape(4032, 3024)] * 4)
    assert size_of(out) == (8064, 6048)


def test_quad_mixed_resolutions_use_min_tile_width():
    datas = [landscape(4032, 3024)] * 3 + [landscape(2016, 1512)]
    out = imageops.collage_four(datas)
    assert size_of(out)[0] == 4032                      # tile width = min*2


def test_quad_rejects_mixed_orientation():
    datas = [landscape(), landscape(), portrait(), portrait()]
    with pytest.raises(imageops.ImageError, match="orientation"):
        imageops.collage_four(datas)


def test_quad_squares_are_compatible_with_both():
    datas = [landscape(), square(), landscape(), square()]
    w, h = size_of(imageops.collage_four(datas))
    assert w > h                                        # non-squares decide


def test_quad_output_pixel_budget():
    """Pathological huge inputs are shrunk to the 100 MP canvas budget."""
    datas = [make_jpeg(7000, 5000, (90, 90, 90))] * 4   # 35 MP each, under the decode cap
    w, h = size_of(imageops.collage_four(datas))
    assert w * h <= imageops.MAX_OUTPUT_PIXELS * 1.01   # rounding slack


def test_quad_requires_four():
    with pytest.raises(imageops.ImageError):
        imageops.collage_four([landscape()] * 3)


def test_quad_covers_tiles_no_black_gaps():
    """Every pixel of a 2x2 collage is photo content (cover-crop), never a gap."""
    datas = [make_jpeg(1600, 900, (40, 40, 40)), make_jpeg(1600, 900, (60, 60, 60)),
             make_jpeg(1600, 900, (80, 80, 80)), make_jpeg(1600, 900, (100, 100, 100))]
    out = imageops.collage_four(datas)
    with Image.open(io.BytesIO(out)) as im:
        extrema = im.convert("L").getextrema()          # (min, max) over every pixel
    assert extrema[0] > 0                               # no pure-black padding
