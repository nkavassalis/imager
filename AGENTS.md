# AGENTS.md — working on Imager

## Project mode: REAL

GitHub-hosted (repo creation pending Nick's go-ahead — nothing has been pushed or
created yet), private, default branch `main`. `gh auth status` must show
`nkavassalis` before any push. Both test tiers + lint + secret scan green before
any push (the pre-push hook runs `scripts/gate.sh`).

## Purpose

A phone-first photo toolkit Nick installs on his iPhone (over WireGuard) as a
home-screen PWA. Upload a photo, run one of three simple edits, get a share link
(and a native share-sheet PNG) to push the result into another app. The one-line
spirit: **the three edits a group chat actually needs, with zero editing UI** —
no crop handles, no filters, no accounts. Everything else (auth, TLS, reachability)
is the perimeter's job.

## Layout

```
run.py                     human-facing shim (calls imager.__main__)
imager/__main__.py         service entrypoint — the service ALWAYS launches as
                           `python -m imager` (argv must never contain run.py;
                           cross-project pattern-kill immunity, see skill)
imager/db.py               ALL SQL. images table, keyset paging on (created_at, id).
imager/imageops.py         All Pillow compositing. Pure functions, no Flask, no disk.
imager/web.py              create_app(db_path, data_dir). Thin routes, hygiene, JSON-only API errors.
imager/templates/index.html   the app shell (plain house head — see Invariant 8)
imager/templates/viewer.html  /i/<id> share page — server-rendered, no JS, opens in any app
imager/static/app.js       one script: tabs, create flows, gallery, share/copy, delegation only
imager/static/style.css    dark-only tokens, rigid shell, bottom sheets
imager/static/manifest.webmanifest + icons (generated)
scripts/make_icons.py      regenerate favicon/apple-touch/manifest icons (Pillow)
scripts/serve-loop.sh      supervised loop (no-init box); honours .no-serve
scripts/gate.sh            the REAL push gate (both tiers + lint + secret scan)
scripts/secret-scan.sh     staged/range secret scan
tests/                     hermetic tier + `-m ui` Playwright tier
data/                      gitignored: sqlite + created JPEGs (real photos — never commit)
imager.log, .no-serve      gitignored: loop log + maintenance flag
```

## How to run

```bash
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt \
    && .venv/bin/pip install -r requirements-dev.txt
.venv/bin/python -m imager         # 0.0.0.0:8124 — LAN/WireGuard reachable by design
.venv/bin/python -m imager --host 127.0.0.1   # loopback-only dev
```

### Serving for real (this box has no init)

The live service runs under `scripts/serve-loop.sh` (loop respawns the server
~3s), re-ensured by cron every 5 min via `/etc/profile.d/zz-ensure-imager.sh`
(which also runs at every login). Installed 2026-11-28. Verify with
`ss -tlnp | grep :8124` (one listener) — **never** `pgrep -f run.py` style
patterns; the ui test tier raises `.no-serve` to take the watchdog down while
it owns the port, and its kill pattern is project-scoped (`imager/scripts/serve-loo[p].sh`)
because a generic one once collateral-killed the filmNotes watchdog. Do not
launch the server bare or with plain nohup — orphaned processes get killed here.

Open `http://<host>:8124/`. First run: empty gallery, three tool tabs.

## How to run the tests

```bash
.venv/bin/python -m pytest              # hermetic tier (default: -m "not ui")
.venv/bin/python -m pytest -m ui        # browser tier; needs port 8124 free
.venv/bin/python -m ruff check .        # lint (also in the gate)
```

Current state: 64 hermetic passing + 1 intentional skip (theme contract —
dark-only app), 10 browser tests passing, ruff clean. Python 3.12 / Flask 3.x /
Chromium (Playwright 1.63.0, chromium-1243 cache).

## Design decisions (and why — don't undo casually)

- **Server-side compositing with Pillow** (not client canvas) — outputs are
  retained server-side with stable share links, which is the product: a URL you
  can send. Client-side editing can't produce that. Pillow is the only runtime
  dep beyond Flask (Nick OK'd, 2026-11-28).
- **Bind `0.0.0.0` by default** — Nick explicitly approved the LAN/WireGuard
  bind on 2026-11-28 ("bind to 0.0.0.0 so the lan can access you"). The app has
  **no auth at all**: anyone who can route to the port can use it and read every
  share link. Widening reachability beyond that (e.g. a public interface) needs
  Nick again. Tests still bind `127.0.0.1` explicitly.
- **Port 8124, not the seeded 8123** — 8123 was occupied by another live service
  on the dev box at seed time (2026-11-28, verified with `ss -ltn`).
- **IG tool = 1:1 1080×1080 letterbox** on black or white. Instagram rejects
  landscape feed posts; padding (not cropping) keeps the whole frame. 4:5 could
  be a future option; it is not built. **1080 is Instagram's number, not a
  house default — the collages deliberately do NOT use it** (Nick, 2026-11-28).
- **2× collage = common width, vertical stack, at SOURCE resolution.** The
  shared width is the MINIMUM of the two source widths: the smaller photo is
  never upscaled, the larger is downscaled only as much as alignment needs
  (two 4032-wide phone shots -> a 4032×6048 fat portrait).
- **4× collage = 2×2 grid, cover-crop to the median aspect** of the four, and
  **all four must share an orientation** (squares are wildcards). Tile width =
  the MINIMUM source width (phone quads -> ~8064×6048). The one bound is
  `MAX_OUTPUT_PIXELS` (100 MP canvas, `_shrink_to_budget`) — a pure
  OOM-insurance guard for pathological inputs, not a quality cap; note
  `size_of` lifts Pillow's 89 MP bomb threshold for OUR outputs while
  `load_image` keeps the tight 60 MP guard for uploads.
- **EXIF orientation is applied on upload** (`ImageOps.exif_transpose`) — iPhone
  photos ship sideways-with-a-tag; skipping this rotates collages invisibly.
  Test: `test_exif_orientation_is_applied`.
- **HEIC/HEIF is a first-class input** via `pillow-heif` (Nick approved as the
  fix for the launch-day report, 2026-11-28). The trap that produced it: iOS
  usually transcodes HEIF→JPEG on `<input type=file>` upload, but not always
  (Files app, some edited shots) — and **without the HEIF opener registered,
  Pillow's MPO plugin claims the HEIF `ftyp` box**, so a plain HEIC opened as
  format `"MPO"` and our whitelist rejected it with a message no one could
  decode ("unsupported format MPO"). `pillow_heif.register_heif_opener()` at
  `imageops` import fixes both the detection and the decode; `"MPO"` is also
  accepted (it is a JPEG-family format). Regression tests write a real HEIC
  with pillow-heif (`helpers.heic`) and push it through the API.
  If HEIF ever stops decoding, check the registration runs BEFORE any
  `Image.open` — import order is the whole ballgame.
- **Outputs are retained forever (for now)** — uploads are never stored, only
  composites. See TODOs for the maintenance sweep.
- **Share link = `/i/<id>` server-rendered page** (not an SPA hash route) so any
  app (Messages, Mail, WhatsApp) gets a real page with a `<img>` + download link,
  with zero JS. The raw JPEG lives at `/image/<id>/file` with immutable caching
  (uuid filename ⇒ bytes never change).
- **Native share only in standalone**, clipboard fallback, off-screen textarea
  fallback, ✗ toast only when even that fails; a cancelled share is silent
  (pwa-home-screen doctrine).
- **No service worker** (launch scope): the app is unreachable when WireGuard is
  down anyway, so offline mode buys nothing. Revisit only if it ever leaves the
  tunnel. `?v=` is a content hash of style.css+app.js computed at import — never
  make it a hand-bumped constant (iOS standalone caches per URL forever).
- **Dark-only UI** — a photo tool needs a neutral dark canvas; there is no theme
  setting, so the data-theme server-render dance is deliberately absent. The
  theme contract test skips and will start enforcing if someone adds a setting.

## Invariants (test-enforced unless noted)

1. **All SQL in `db.py`; all compositing in `imageops.py`.** Routes stay thin.
2. **`/api/*` errors are always JSON, never HTML 500/404** — incl. 413. Fuzzed in
   `test_api.py`.
3. **Uploads never touch disk raw and filenames are never user-derived**: blobs go
   to memory → Pillow → `uuid4.jpg` written by `_save_and_record`; every read goes
   through `_safe_image_path` (rejects `/`, `\`, dotfiles, non-`.jpg`, symlink
   escapes). `test_ig_filename_is_ignored`.
4. **Decompression-bomb guard**: 25 MB bytes cap + `MAX_IMAGE_PIXELS` 60 MP during
   decode.
5. **Keyset paging on `(created_at, id)`**, never OFFSET — `test_keyset_paging_no_gaps_no_overlap`.
6. **Delete = row first, then file**; the returned filename is the GC handoff.
   A crash in between leaves an orphan JPEG (sweep TODO below).
7. **Every id `app.js` reaches for exists in the template; every `data-act`
   (template or dynamic) has a handler** — `test_ui_contract.py`. When it fails,
   wire the thing; never weaken the test.
8. **The head stays plain**: no `viewport-fit=cover`, no `apple-mobile-web-app-*`,
   no `maximum-scale`/`user-scalable` — iOS 27 letterboxing scar, contract-tested
   in `test_pwa_contract.py::test_head_is_deliberately_plain`.
9. **`?v=` is the bundle content hash** (`sha256(style.css+app.js)[:12]`),
   contract-tested.
10. **Icons stay generated**: change `scripts/make_icons.py`, re-run it; never
    hand-edit PNGs. `apple-touch-icon.png` stays 180×180 opaque RGB.
11. **Form controls compute to 16px** (iOS focus-zoom shatters the rigid shell) —
    contract-tested for the file inputs, which are the only controls.
12. **Mixed-orientation 4× is a 400, not a silent fix** (Nick's spec).
13. **Image ids are never reassigned** — `images.id` is `AUTOINCREMENT` and
    `_migrate()` rebuilds legacy tables to enforce it. `/image/<id>/file` is
    served `Cache-Control: immutable`, so a reused id would resurrect a deleted
    image from the browser cache. Launch-day scar (2026-11-28): without
    AUTOINCREMENT SQLite reused the max rowid, and "delete then create" returned
    the deleted photo from cache. Regression: `test_deleted_id_is_never_reassigned`
    + `test_legacy_table_is_migrated_to_autoincrement`. If you ever drop
    AUTOINCREMENT or shorten that cache lifetime without changing the URL,
    these tests fail loudly — do not weaken them.

## Conventions

- New tool? `imageops.py` pure function → one thin route in `web.py` → a panel in
  `index.html` + a `data-act` branch in `app.js` → tests in all four tiers
  (imageops math, API contract, ui contract, browser e2e).
- Keep `imageops.py` importable without Flask (the math tests boot no app).
- Colours live once: `style.css` `:root`, mirrored as named constants in
  `make_icons.py` and `manifest.webmanifest` — change all three together.
- Commits: imperative, terse ("web: return JSON 413 for oversized uploads").

## Model provenance

No model drives tools in this project (no LLM features; build-time agent work
only, under the standard meta-guard). If that changes, fill the provenance table
from the template before granting any tools.

## Known issues / TODOs

- **Maintenance sweep (deferred by design, 2026-11-28)**: outputs accumulate —
  every composite is a permanent JPEG + row. Add a maintenance task (in-process
  scheduler thread per house style) that (a) deletes rows older than N days if
  ever asked, and (b) reconciles `data/images/*.jpg` against the `images` table,
  deleting orphan files (the delete-crash window, Invariant 6). Until then disk
  use grows ~1–8 MB per image (collages are now full source resolution).
  Nobody is paged; it is a home LAN box.
- Gallery has no pull-to-refresh; it refetches on tab entry and after creates.
- 4× collage tile aspect is the median of four — extreme aspect mixes (e.g. one
  21:9 among 4:3s) crop the outliers more than you might like. Deliberate.
- HEIC is decoded via pillow-heif (see design decision); an exotic container
  (HEVC Live-Photo `.mov`, ProRAW `.dng`) still 400s with a format hint.

## Testing limitations / unverified

- **Never exercised on a real iPhone behind WireGuard** — Add-to-Home-Screen,
  the native share sheet with a real PNG (`navigator.share({files})` cannot run
  in headless Chromium), the standalone splash colour, and the dvh/bottom-bar
  behaviour on device. Playwright proves the DOM, not iOS chrome. Nick's manual
  checklist: install from Safari → make an IG square → Share → Messages; check
  no dead strip under the bottom bar; check the /i/ link opens in Messages.
- **Clipboard read-back** is asserted in Chromium with permission grants; iOS
  clipboard behaviour (permission prompt, standalone) is unverified.
- **413 path** is unit-covered via the per-file size guard; a true over-the-wire
  25 MB+ multipart (Flask-level) is not exercised (slow test for little value).
- **Offline behaviour is intentionally nonexistent** (no SW) — nothing to verify.
- The 60 MP / 25 MB guards are tested only by small synthetic images; a real
  48 MP phone photo has not been pushed through (it will pass — same code path).
- **HEIC is tested with a synthetic pillow-heif-written file**, not a camera
  HEIC with real EXIF/rotation/depth attachments. The rotation path
  (`exif_transpose`) is separately tested on JPEG. Nick's retry with the
  original photo is the ground truth.

## Do-not-touch list

- The plain head + its contract test (Invariant 8) — needs Nick's OK to change.
- `meta-guard`-relevant: `run.py` default host (0.0.0.0 is an approved,
  audited exception — widening further, e.g. public, needs Nick's explicit OK).
- `_safe_image_path`, the pixel/byte caps, and the mixed-orientation 400.
- `data/` — real photos. Never commit, never wipe without asking.

## Guardrails in effect

- REAL: pushed to GitHub **private** under the `nkavassalis` org (Nick chose the
  org 2026-11-28; visibility private unless he says otherwise). Gate via
  `.githooks/pre-push` → `scripts/gate.sh` (hermetic + ui + ruff + compileall +
  secret scan). `gh auth status` must show `nkavassalis` before any push.
- No auth in the app by design; the perimeter (WireGuard) owns access. Do not add
  login forms, sessions, or tokens without Nick.
- Public-forever: no secrets, hostnames, IPs, home paths, topology, or live user
  data in any tracked file, ever. Scan `git diff --cached` before committing.
- Screenshots (`tests/screenshots/`) and `data/` are gitignored because they can
  hold real photos.
