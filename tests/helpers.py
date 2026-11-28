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
