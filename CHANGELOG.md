# Changelog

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
