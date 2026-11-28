# AGENTS.md — working on Imager

## Project mode: REAL

GitHub-hosted at `nkavassalis/imager` (`origin`, pushed through c1ba5c8 on
2026-11-28), default branch `main`. **Check `git remote -v` / `gh repo view`
rather than trusting this line** — it once said "not created yet" long after
the first push. Visibility is **PUBLIC — intentional** (Nick, 2026-11-28). `gh auth status` must show
`nkavassalis` before any push. Both test tiers + lint + secret scan green before
any push (the pre-push hook runs `scripts/gate.sh`).

## Purpose

A phone-first photo toolkit Nick installs on his iPhone (over WireGuard) as a
home-screen PWA. Upload a photo (or a Live Photo's video), run one of four simple
tools, get a share link (and a native share-sheet file) to push the result into
another app. The one-line spirit: **the edits a group chat actually needs, with
zero editing UI** — no crop handles, no filters, no timelines, no accounts.
Everything else (auth, TLS, reachability) is the perimeter's job.

Tools: IG square pad · 2× collage · 4× collage · **motion still** (an open
implementation of Google Research's Motion Stills: lock the background of a
handheld clip, let the subject move, optionally loop, emit MP4 or GIF).

## Layout

```
run.py                     human-facing shim (calls imager.__main__)
imager/__main__.py         service entrypoint — the service ALWAYS launches as
                           `python -m imager` (argv must never contain run.py;
                           cross-project pattern-kill immunity, see skill)
imager/db.py               ALL SQL. images table, keyset paging on (created_at, id).
imager/imageops.py         All still compositing (Pillow). Pure functions, no Flask, no disk.
imager/motion.py           The motion-still pipeline (PyAV + OpenCV + NumPy). Pure
                           functions, no Flask; one private temp file in encode_mp4.
imager/web.py              create_app(db_path, data_dir). Thin routes, hygiene, JSON-only API errors.
imager/templates/index.html   the app shell (plain house head — see Invariant 8)
imager/templates/viewer.html  /i/<id> share page — server-rendered, no JS, plays video, OG tags
imager/static/app.js       one script: tabs, slot previews, create flows, gallery, share/copy
imager/static/style.css    dark-only tokens, rigid shell, tiles, segmented controls, sheets
imager/static/manifest.webmanifest + icons (generated)
scripts/make_icons.py      regenerate favicon/apple-touch/manifest icons (Pillow)
scripts/make_shortcut.py   generate the UNSIGNED iOS Shortcut (stdlib plist)
scripts/sign-shortcut.sh   Mac-only: build + `shortcuts sign` + optional scp back
imager/static/shortcut/    the SIGNED .shortcut (tracked; Motion tab links it if present)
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

Current state: 144 hermetic passing + 1 intentional skip (theme contract —
dark-only app), 15 browser tests passing, ruff clean. Python 3.12 / Flask 3.x /
PyAV 19 / OpenCV 5.1 / Chromium (Playwright 1.63.0, chromium-1243 cache). The
hermetic tier takes ~1 min — most of it is the motion tests encoding real clips.

## Design decisions (and why — don't undo casually)

- **Server-side compositing with Pillow** (not client canvas) — outputs are
  retained server-side with stable share links, which is the product: a URL you
  can send. Client-side editing can't produce that. Stills use only Pillow
  (+ pillow-heif); motion stills add PyAV, NumPy and OpenCV-headless (Nick:
  "install whatever tools / libraries you need", 2026-11-28).
- **Bind `0.0.0.0` by default** — Nick explicitly approved the LAN/WireGuard
  bind on 2026-11-28 ("bind to 0.0.0.0 so the lan can access you"). The app has
  **no auth at all**: anyone who can route to the port can use it and read every
  share link. Widening reachability beyond that (e.g. a public interface) needs
  Nick again. Tests still bind `127.0.0.1` explicitly.
- **Phones reach it over HTTPS via a Caddy reverse proxy** (on another box;
  Nick, 2026-11-28): `navigator.share` and the clipboard need a secure
  context, so Share is dead over plain http. The backend stays plain HTTP on
  :8124. `create_app` wraps `ProxyFix(x_proto=1, x_host=1)` so absolute links
  (`share_url`, `og:*`) are `https://<proxy host>`; test:
  `test_motion_share_url_is_https_behind_the_proxy`. The real proxy hostname
  is **not** in the repo — docs use `imager.example.net:8443`.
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

### Motion stills (motion.py) — 2026-11-28

- **Input is the VIDEO, not the HEIC.** An Apple Live Photo is a HEIC/JPEG
  still + a separate ~3 s HEVC `.MOV`, paired by a content-identifier UUID in
  their metadata; the still contains no motion, and Safari's picker uploads
  only the still. Nick's spec said "use the video embedded in the HEIC" — that
  is true of **Google/Samsung Motion Photos** (MP4 appended to the JPEG/HEIC,
  XMP `MicroVideoOffset`), which `find_embedded_video` extracts, but not of
  iPhones. iPhone path: Photos → Share/••• → **Save as Video** → upload that.
  A plain still yields a 400 whose message says exactly this (`LIVE_PHOTO_HINT`).
- **Algorithm** (module docstring has the step list): coarse chained KLT path
  → trim fast end moves → **direct registration of every frame to the middle
  frame** (LK seeded by the chained prediction, forward-backward checked) →
  per-point IRLS-style background/foreground split on the 80th-percentile
  residual (a subject point disagrees in *some* frames, not all) → one
  homography per frame from background points → largest source-aspect crop
  every frame covers → optional loop → second decode at output res, one
  combined warp per frame, streamed to the encoder.
  Why direct-to-reference instead of chaining: chained frame-to-frame
  homographies drift, and "dead still" is the whole effect — any drift is
  visible as a slow slide.
- **The Motion picker is `accept="video/*"`** (Nick, 2026-11-28): on iPhone
  the likeliest mistake is picking the Live Photo still, so the picker shows
  only videos. The server still extracts Google/Samsung Motion Photos (API /
  Shortcut) and still answers a still with `LIVE_PHOTO_HINT`.
- **iOS Shortcut = the one-tap Live Photo path.** A web page never receives
  the paired video; a Shortcut does (Photos share sheet → Encode Media →
  POST the clip as the raw body to `/api/motion?output=&loop=` → open
  `share_url`, which the motion route returns absolute). `make_shortcut.py`
  writes it; iOS only imports SIGNED shortcuts, so `sign-shortcut.sh` signs
  it on a Mac (`--mode anyone`, iCloud Apple ID, no developer account) and can
  scp it into `imager/static/shortcut/`; the Motion tab links it only when
  the file exists. The server address is an **import question** (asked at
  install), never in the file. The signed file **is checked in** (Nick,
  2026-11-28) after inspection: an AEA1 archive whose signing chain is
  Apple Root G3 → System Integration CA 4 → a leaf whose only subject is an
  opaque hex CN (no name, email or phone; its one private extension is NULL).
  Re-inspect before committing a re-signed file — `people-who-know-me` mode
  embeds contact identity and must never be committed. The leaf cert expires
  2027-12-21 (re-signed 2026-11-28: share-sheet input fix + https prompt); fresh
  installs may be refused after that — re-sign before then.
- **Fully locked, not smoothed.** Motion Stills' look is a *static* virtual
  camera. When the lock needs too much crop (< `GOOD_CROP` edge fraction),
  the shakiest end is trimmed first; below `MIN_CROP` it is an honest 400,
  never a half-stabilized result.
- **Two decode passes** (small gray proxy, then output res) instead of holding
  full-res RGB: a 15 s 4K clip would be gigabytes. Memory is O(proxy) +
  O(crossfade frames). Both passes use the same timestamp sampling, so their
  frame indices line up — keep it that way.
- **Loops**: on stabilized 64 px frames, minimize frame + velocity mismatch
  over (start, end) with a mild preference for longer loops, then crossfade
  the last ~0.25 s into the frames *before* the start. Looped MP4s repeat the
  encoded packets (closed GOP, timestamp-shifted) to ≥ 4 s, because Messages
  and Photos play a video once.
- **Outputs**: MP4 = H.264 High yuv420p, CRF 20, faststart (moov first, so iOS
  starts playing early — this is why encode_mp4 needs a temp file), no audio
  track ever. GIF = 480 px cap, ~14.3 fps (7 cs delay), ONE global palette,
  Bayer ordered dither, static-pixel hold, transparent delta frames — a locked
  background is then bit-identical between frames, so it neither shimmers nor
  costs bytes. MP4s keep source resolution inside the crop (cap 1920); nothing
  upscales.
- **CPU only, no GPU backend.** ~6–8 s for a 3 s 1440×1920 HEVC Live Photo
  on the 6-core dev box, dominated by x264 and LK. A CUDA path would save
  seconds on a seconds-long job; not worth the complexity until clips get
  longer (Nick offered GPU hardware, 2026-11-28 — declined for now).
- **One motion job at a time** (`motion_lock` in web.py): each job saturates
  every core; two interleaved would both take twice as long. At most
  `MOTION_QUEUE` (3) jobs running + waiting; the next gets a JSON 503 *before*
  its body is parsed. Unexpected pipeline exceptions are a generic JSON 500
  (logged, no exception text in the response).
- **Honest failure over a fake success**: fewer than `MIN_BACKGROUND_POINTS`
  surviving background points is a 400 (the "lock" would be a guess); only
  the trimmed frames vote on what is background; a sanity check runs on the
  affine fallback as well as on the homography. A clip too short for a real loop plus
  its crossfade plays once (`loop: false` in opts), never a repeated hard cut.
- **Timing**: source frames are sampled by timestamp bucket
  (`floor(t·fps + 1e-3)`), so 60→30 fps takes exactly every other frame. GIF
  delay is `max(7 cs, 100/fps)`: a slow source is never sped up. Total
  decode work is bounded (`MAX_DECODED_FRAMES`, rate × duration).
- **Posters**: every motion result also stores a JPEG of its first frame
  (`images.poster`), served at `/image/<id>/poster` — gallery thumbs, the
  `<video poster>`, and the share page's `og:image`.
- **Range requests are on** for `/image/<id>/file` (`send_file(conditional=True)`):
  iOS Safari refuses to play an MP4 from a server that ignores Range.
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

1. **All SQL in `db.py`; still compositing in `imageops.py`; all video/motion
   work in `motion.py`.** Routes stay thin.
2. **`/api/*` errors are always JSON, never HTML 500/404** — incl. 413. Fuzzed in
   `test_api.py`.
3. **Uploads never touch disk raw and filenames are never user-derived**: blobs go
   to memory → Pillow / PyAV → `<uuid4-hex>.jpg|.gif|.mp4` written by
   `_save_and_record`; every read goes through `_safe_image_path`, which accepts
   ONLY that exact shape (32 lowercase hex + one of the three extensions) and
   rejects symlink escapes. `test_ig_filename_is_ignored`,
   `test_safe_image_path_*`. (The one temp file in `encode_mp4` holds OUR
   encoded output, never upload bytes.)
4. **Decompression-bomb guard**: stills — 25 MB bytes cap per file +
   `MAX_IMAGE_PIXELS` 60 MP during decode. Clips — 80 MB, ≤ 15 s, ≤ 4096×2304
   per frame, ≤ 30 fps sampled (`motion.py` limits block). The request cap
   (`MAX_CONTENT_LENGTH`) is the largest legitimate request: four stills or one
   clip, + 1 MB multipart slack.
5. **Keyset paging on `(created_at, id)`**, never OFFSET — `test_keyset_paging_no_gaps_no_overlap`.
6. **Delete = row first, then files**; `delete_image` returns every filename the
   row owned (output, then poster) — the GC handoff. A crash in between leaves
   orphans (sweep TODO below).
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
14. **Motion stills drop audio, always** — the output has no audio stream.
    `test_output_is_h264_mp4_without_audio`.
15. **A motion still's background is locked** — on the synthetic ground-truth
    clip the output background drift is < 3 gray levels and < 1/6 of the
    input's, the subject still travels, and there are no empty borders.
    `test_background_is_locked`, `test_subject_keeps_moving`,
    `test_no_black_borders`. If you change the tracker, these are the gate.
16. **A Live Photo still is a helpful 400, not a silent failure** — the error
    names "Save as Video". `test_live_photo_still_explains_the_fix`.

## Conventions

- New tool? `imageops.py` (or `motion.py`) pure function → one thin route in
  `web.py` → a panel + bottom-bar tab in `index.html` + a `data-act` branch in
  `app.js` → tests in all four tiers (math, API contract, ui contract, browser
  e2e).
- Photo pickers are `.slot` tiles: the `<input type=file>` is stretched
  invisibly over the tile (never `display:none` — iOS), and `paintSlot` draws
  the preview. Options are `.seg` segmented controls over real radios.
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
- **Motion jobs run inside the request** (~6–8 s for a Live Photo, serialized
  by `motion_lock`). Fine for one user on a LAN; a long clip queued behind
  another could approach client timeouts. If that ever bites: a job table +
  polling, not a bigger timeout.
- **Motion: subject-dominated frames.** If the moving subject covers most of the
  frame, "background" is ambiguous and the lock may follow the subject
  (synthetic test: subject_size 0.3 still locks; 0.6+ is now refused with
  "couldn't tell the background from the subject" rather than shipped
  unlocked). Motion Stills had the same failure mode.
- **Motion: HDR.** iPhone HDR (10-bit HLG / Dolby Vision) video is converted to
  8-bit RGB without tone mapping — highlights may look flat or clipped.
- 4× collage tile aspect is the median of four — extreme aspect mixes (e.g. one
  21:9 among 4:3s) crop the outliers more than you might like. Deliberate.
- HEIC is decoded via pillow-heif (see design decision); an exotic container
  (HEVC Live-Photo `.mov`, ProRAW `.dng`) still 400s with a format hint.

## Testing limitations / unverified

- **Motion stills have never seen a real Live Photo.** Every motion test uses
  synthetic clips (helpers.shaky_clip: textured world, AR(1) camera jitter +
  roll, a moving disc, optional rotation tag / audio / end sweep), plus one
  local benchmark at real Live Photo shape (1440×1920 HEVC, rotated, AAC).
  Real footage adds motion blur, rolling shutter, parallax (a homography only
  models a planar/distant background), exposure changes and faces. Nick's
  first real "Save as Video" upload is the ground truth; if the background
  wobbles, look at `background_points` / `crop` in the row's opts first.
- **The Shortcut has never been installed or run.** Its plist is Apple's
  private format, built from community reverse-engineering; `test_shortcut.py`
  checks structure only. Unverified: that iOS accepts every key (Encode
  Media's `WFMedia`/`Passthrough`, the File body, the import question), that
  Encode Media yields the Live Photo's video, and that a Shortcut may POST to
  plain-http on the tunnel. If the import or run fails, rebuild the same 12
  actions by hand on the phone and diff its exported plist against ours.
- **"Save as Video" in iOS Photos** is the documented iPhone path; the exact
  menu location varies by iOS version and was not verified on device.
- Real **Google/Samsung Motion Photo** files were not available; extraction is
  tested on synthetic JPEG/HEIC + appended MP4 with and without XMP.
- The MP4 is verified to decode in headless Chromium (`readyState >= 2`);
  playback in iOS Safari, Messages and Photos is unverified on device.

- **ProxyFix is tested with synthetic headers**, not through the real Caddy
  (which runs elsewhere). If links come out `http://`, check that the proxy
  sends `X-Forwarded-Proto`; Caddy's `reverse_proxy` does by default.
- **Never exercised on a real iPhone behind WireGuard** — Add-to-Home-Screen,
  the native share sheet with a real PNG (`navigator.share({files})` cannot run
  in headless Chromium), the standalone splash colour, and the dvh/bottom-bar
  behaviour on device. Playwright proves the DOM, not iOS chrome. Nick's manual
  checklist: install from Safari → make an IG square → Share → Messages; check
  no dead strip under the bottom bar; check the /i/ link opens in Messages.
- **Clipboard read-back** is asserted in Chromium with permission grants; iOS
  clipboard behaviour (permission prompt, standalone) is unverified.
- **413 path**: the Flask-level JSON 413 is exercised by shrinking
  `MAX_CONTENT_LENGTH` in a test (`test_oversized_request_is_json_413`); a
  true 100 MB+ over-the-wire multipart is not (slow test for little value).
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
- `_safe_image_path`, the pixel/byte caps (stills AND clips), and the
  mixed-orientation 400. (2026-11-28: the jail was widened from `.jpg` to
  `.jpg|.gif|.mp4` for motion outputs and simultaneously TIGHTENED to the exact
  uuid-hex shape.)
- `data/` — real photos. Never commit, never wipe without asking.

## Guardrails in effect

- REAL: pushed to GitHub under the `nkavassalis` org (Nick chose the org
  2026-11-28). Visibility **public, intentionally** (Nick
  confirmed 2026-11-28) — the public-forever rule below is literal. Gate via
  `.githooks/pre-push` → `scripts/gate.sh` (hermetic + ui + ruff + compileall +
  secret scan). `gh auth status` must show `nkavassalis` before any push.
- No auth in the app by design; the perimeter (WireGuard) owns access. Do not add
  login forms, sessions, or tokens without Nick.
- Public-forever: no secrets, hostnames, IPs, home paths, topology, or live user
  data in any tracked file, ever. Scan `git diff --cached` before committing.
- Screenshots (`tests/screenshots/`) and `data/` are gitignored because they can
  hold real photos.
