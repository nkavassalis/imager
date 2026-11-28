# Changelog

## 0.2.1 — 2026-11-28

- The signed **Imager Motion Still** Shortcut is checked in and served at
  `/static/shortcut/`; the Motion tab links it.
- Fix: the Shortcut didn't appear in the Photos share sheet — it accepted
  only WFPhotoMediaContentItem; it now takes Images + Media
  (WFImageContentItem, WFAVAssetContentItem). Re-signed.
- Behind a TLS proxy (Caddy) absolute links are now `https://`: the app
  trusts one hop of `X-Forwarded-Proto`/`-Host`. Docs: Share needs HTTPS.
  The Shortcut's address prompt defaults to `https://`.

## 0.2.0 — 2026-11-28

- **Motion stills** — new tool, an open implementation of Google Research's
  Motion Stills: upload a Live Photo's video (iPhone: Photos → Save as Video)
  or a Google/Samsung Motion Photo, and get the clip back with the background
  locked dead still while the subject moves. Optional seamless loop
  (frame+velocity matched, crossfaded seam). Output **MP4** (H.264, faststart,
  no audio; loops repeated to ≥ 4 s) or **GIF** (global palette, ordered
  dither, static-pixel hold, transparent deltas). `POST /api/motion`.
  Uploading a bare Live Photo still explains how to get the video.
- Motion results store a JPEG poster (`images.poster`, additive migration),
  served at `/image/<id>/poster`; files are served with Range support (iOS
  video playback needs it); delete removes every file a row owns.
- Path jail accepts `.jpg|.gif|.mp4` and is now strict about the exact
  `<uuid-hex>.<ext>` shape.
- **Fix: the request cap was 25 MB total**, so a 4× collage of four large
  phone photos could 413 even though each was under the 25 MB per-file cap.
  The request cap now covers four stills or one 80 MB clip.
- **UI refresh**: photo pickers are tappable tiles with live previews laid out
  like the result (stacked for 2×, a 2×2 grid for 4×); segmented controls;
  icon tab bar with a frosted background; larger type; result card with
  Share / Copy / Open / Make another; gallery badges; video-aware viewer
  sheet. Share pages play video inline and carry Open Graph tags so links
  unfurl in Messages. Every iOS scar (plain head, rigid shell, 16 px controls)
  is unchanged and still contract-tested.
- Hardening from review: 60 fps clips decimate evenly (no 1/3-frame
  stutter); clips too short to loop play once instead of repeating a hard
  cut; low-fps clips keep real time as GIFs; a subject-filled frame is an
  honest 400, not an unlocked result; bounded Motion Photo scan and decode
  work; motion queue capped (JSON 503 when busy); unexpected failures are a
  generic JSON 500.
- The Motion picker now shows **videos only** (picking the Live Photo still
  was the common mistake).
- **iOS Shortcut** for one-tap Live Photos from the share sheet:
  `scripts/make_shortcut.py` generates it, `scripts/sign-shortcut.sh` signs it
  on a Mac and can copy it to the server, where the Motion tab links it.
  `/api/motion` also accepts the clip as the raw request body with options in
  the query string, and returns an absolute `share_url`.
- New runtime deps: PyAV, NumPy, OpenCV-headless.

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
