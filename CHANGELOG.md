# Changelog

## 0.1.3 — 2026-11-28

- **Collages are no longer capped at 1080** (Nick: the cap belongs to the IG
  tool only). 2× stacks at the minimum source width; 4× tiles at it too —
  phone-resolution pairs/quads come out at 4032–8064 px wide. Nothing is
  upscaled; a 100 MP canvas guard bounds the worst case.

## 0.1.2 — 2026-11-28

- **HEIC/HEIF uploads work** (real-iPhone report: "unsupported format MPO").
  iOS sometimes uploads the raw HEIF; without a HEIF opener Pillow's MPO
  plugin claims the container and the whitelist rejected it. `pillow-heif` is
  now a runtime dep and registered at import; HEIC + MPO accepted, regression
  tests write real HEIC bytes.
- iPhone ergonomics (Nick): taller bottom tab bar (labels lifted off the
  home-indicator swipe zone) and taller primary buttons.

## 0.1.1 — 2026-11-28

- **Fix: deleting then creating an image returned the deleted one.** SQLite
  reused the max rowid, so the new image got the deleted id — and
  `/image/<id>/file` is cached `immutable`, so the browser served the dead
  bytes. `images.id` is now `AUTOINCREMENT` (with an in-place migration for
  existing dbs); ids are never reassigned. Regression-tested at db and API
  tiers.
- Service topology: `python -m imager` + `scripts/serve-loop.sh` + profile.d
  bootstrap + cron watchdog (see AGENTS.md); ui tier now hands the port over
  via `.no-serve` and only ever kills its own project's loop.

## 0.1.0 — 2026-11-28

Initial release.

- Three tools: **Resize for IG** (1080×1080 letterbox on black or white),
  **2× collage** (two photos stacked at common width), **4× collage** (2×2
  grid; all-landscape or all-portrait enforced, cover-cropped to median aspect).
- Server-side Pillow compositing; EXIF orientation honoured; decompression-bomb
  and upload-size guards.
- Retained gallery with keyset paging, viewer sheet, delete; share links at
  `/i/<id>` (server-rendered) + immutable `/image/<id>/file`.
- PWA: plain house head (iOS 27 scar), manifest, generated opaque icons,
  rigid dark shell, native share sheet in standalone with clipboard fallback.
- Tests: 56 hermetic + 10 Playwright browser tests, ruff clean; gate + secret
  scan wired into pre-push.
- Deferred by design: maintenance/GC sweep for retained images (AGENTS.md TODOs).
