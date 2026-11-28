#!/usr/bin/env python3
"""Generate the icon set into imager/static/ (Pillow only).

    .venv/bin/python scripts/make_icons.py

Rules this encodes (learned the hard way — see the pwa-home-screen skill):
  * favicon.png 48px  — transparent + small radius is fine (tab favicon fallback)
  * apple-touch-icon.png 180px — OPAQUE, SQUARE, no alpha, no rounded corners.
    iOS masks the icon itself, so alpha or radius gives a dark halo / double rounding.
  * icon-192.png / icon-512.png — manifest entries, opaque square.
  * favicon.svg is hand-authored and never touched here. Keep the colours below in
    sync with the CSS variables in static/style.css and the manifest.
"""
from pathlib import Path

from PIL import Image, ImageDraw

OUT = Path(__file__).resolve().parent.parent / "imager" / "static"
BG = (20, 19, 18, 255)          # --bg
FG = (127, 199, 159, 255)       # --accent


def icon(size: int, *, transparent: bool, radius: int) -> Image.Image:
    img = Image.new("RGBA" if transparent else "RGB", (size, size))
    d = ImageDraw.Draw(img)
    if transparent and radius:
        d.rounded_rectangle((0, 0, size - 1, size - 1), radius=radius, fill=BG)
    else:
        d.rectangle((0, 0, size - 1, size - 1), fill=BG)
    m = size * 0.17                      # frame inset, mirrors the SVG
    w = max(3, size // 18)
    top, bot = size * 0.235, size * 0.765
    d.rounded_rectangle((m, top, size - m, bot), radius=max(2, size // 18),
                        outline=FG, width=w)
    r = size * 0.067                     # sun
    cx, cy = size * 0.383, size * 0.398
    d.ellipse((cx - r, cy - r, cx + r, cy + r), fill=FG)
    pts = [(0.234, 0.695), (0.4375, 0.4765), (0.586, 0.625),
           (0.695, 0.5155), (0.828, 0.6485)]
    d.line([(int(x * size), int(y * size)) for x, y in pts],
           fill=FG, width=w, joint="curve")
    return img


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    icon(48, transparent=True, radius=10).save(OUT / "favicon.png")
    icon(180, transparent=False, radius=0).save(OUT / "apple-touch-icon.png")
    icon(192, transparent=False, radius=0).save(OUT / "icon-192.png")
    icon(512, transparent=False, radius=0).save(OUT / "icon-512.png")
    print("wrote favicon.png, apple-touch-icon.png, icon-192.png, icon-512.png ->", OUT)


if __name__ == "__main__":
    main()
