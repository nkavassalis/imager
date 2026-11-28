# Imager

A small phone-first photo toolkit you run on your own machine and install on your
phone's home screen. Pick a photo (or a Live Photo's video), get a ready-to-share
result, and send it to another app — through the native share sheet or a plain
link anyone can open. No accounts, no editing UI, nothing leaves your network.

## What it does

- **Square for Instagram** — pick a photo and a pad colour (black or white); it
  comes back padded to a 1080×1080 square so Instagram accepts a landscape shot
  as a feed post. Nothing is cropped.
- **2× collage** — two photos stacked vertically at a common width (the smaller
  photo's width — nothing gets upscaled), at full source resolution.
- **4× collage** — four photos, all landscape or all portrait (mixing is
  rejected with a clear message), tiled 2×2: landscape in, landscape out.
- **Motion still** — an open implementation of the idea behind Google
  Research's [Motion Stills](https://research.google/blog/motion-stills-create-beautiful-gifs-from-live-photos/):
  give it a Live Photo's video and it **locks the background dead still while
  the subject keeps moving**, optionally finds a **seamless loop**, and returns
  an **MP4** or a **GIF**. Audio is always dropped. See
  [How motion stills work](#how-motion-stills-work).
- Every result gets a **gallery entry**, a **share link** (`/i/<id>` — a simple
  page that opens in any app, plays videos inline, and unfurls into a preview
  card in Messages), and a **Share** button that hands the actual file to the
  iOS share sheet when installed to the home screen (falls back to copying the
  link).
- Results are retained on the server. Uploaded originals are never stored.

### Using a Live Photo (iPhone)

An iPhone Live Photo is **two files**: the still (HEIC/JPEG) and a separate
~3 s video, paired by an ID in their metadata. The still contains no motion,
and Safari's photo picker uploads only the still. So give Imager the video:

1. In Photos, open the Live Photo.
2. Tap **Share** (or the **•••** menu) → **Save as Video**.
3. In Imager's Motion tab, choose that video.

The Motion picker shows videos only, for exactly this reason.

**One-tap alternative: the iOS Shortcut.** A Shortcut *can* read a Live
Photo's video, so with it installed you share a Live Photo straight from
Photos → **Imager Motion Still**, choose Video or GIF, and the share page
opens. iOS only installs signed Shortcuts, and signing needs a Mac:

```bash
# on the Mac (macOS 12+, signed in to iCloud — no developer account needed),
# with scripts/make_shortcut.py + scripts/sign-shortcut.sh copied over:
scripts/sign-shortcut.sh user@server:path/to/imager   # sign, then copy to the server
```

The Motion tab then shows an "Imager Shortcut" link; installing asks once
for Imager's address. **Google and Samsung "Motion Photos"** embed the MP4
inside the image file; the API and the Shortcut extract it.

## How motion stills work

All of it is in `imager/motion.py` (pure functions, bytes in → bytes out):

1. **Decode** the clip into a small grayscale *tracking proxy* (480 px long
   edge), honouring the rotation tag iPhones write on portrait clips.
2. **Coarse camera path** — frame-to-frame KLT corner tracking + RANSAC
   homographies. Used to cut the fast "phone being raised/lowered" moves at
   the ends of a Live Photo, and to seed step 3.
3. **Lock to a reference frame** — corners found on the middle frame are
   tracked directly into *every* frame (no drift from chaining), with a
   forward-backward check. Points whose motion disagrees with the camera
   model in many frames belong to the **subject** and are iteratively
   dropped; the surviving **background** points give one homography per frame.
4. **Crop** to the largest rectangle (source aspect) that every warped frame
   covers — no black wedges. If that would be too small, the shakiest end is
   trimmed first; if it's still too small, you get an honest error.
5. **Loop** (optional) — on the stabilized frames, find the (start, end) pair
   whose frames *and* motion match best, then crossfade the tail into the
   frames just before the start so the seam disappears. Looped MP4s repeat the
   loop to ≥ 4 s (apps that play a video once still show it looping).
6. **Render** — decode again at output resolution and warp each frame with one
   combined matrix straight into the encoder. MP4 = H.264 High, yuv420p,
   faststart, no audio. GIF = one global palette + ordered dithering + a
   static-pixel hold + transparent delta frames, so a locked background is
   stored once and doesn't shimmer.

A 3 s 1440×1920 HEVC Live Photo takes about 6–8 s on a 6-core CPU; no GPU is
needed. Outputs never upscale: MP4s keep the crop's source resolution (capped
at 1920 px), GIFs are capped at 480 px.

**Limits.** Clips up to 15 s and 80 MB. The background must have some texture:
a blank wall or sky has nothing to track, and you get an error. If the
subject fills most of the frame, the "background" becomes ambiguous: you get
an error rather than a half-locked result. Clips too short for a real loop
play once.

## Requirements

- Python 3.11+
- Runtime: Flask, Pillow + pillow-heif (stills), PyAV + NumPy +
  OpenCV-headless (motion stills). PyAV's wheels bundle FFmpeg (with x264), so
  no system FFmpeg is needed.

## Setup

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/python -m imager         # serves on 0.0.0.0:8124
```

Open `http://<machine>:8124/` from a device on your network/VPN. First run shows
the Square tool with an empty gallery.

### Serve it over HTTPS (needed for Share)

iOS only exposes the share sheet and clipboard to a page in a **secure
context**, so over plain `http://` the Share and Copy buttons don't work.
Put a TLS reverse proxy in front; we use [Caddy](https://caddyserver.com/):

```caddyfile
imager.example.net:8443 {
    reverse_proxy <machine>:8124
}
```

Use the HTTPS URL everywhere on the phone: Add to Home Screen, and the
address the Shortcut asks for at install. The app trusts one proxy hop's
`X-Forwarded-Proto`/`X-Forwarded-Host` (Werkzeug `ProxyFix`), so share
links and preview cards come out as `https://<your host>`.

## Configuration

| Setting | Default | Meaning |
|---|---|---|
| `--host` | `0.0.0.0` | Bind address. The app has **no auth** — keep it behind your VPN/LAN (deliberate, see AGENTS.md). |
| `--port` | `8124` | HTTP port. |
| `--db` | `data/imager.sqlite` | SQLite database (WAL). |
| `--data-dir` | `data/images` | Where results (JPEG/GIF/MP4 + posters) live. Gitignored; treat as personal data. |

No secrets, no `.env` needed.

## Installing on your iPhone

1. With your VPN connected, open the app's **HTTPS** URL (the proxy's, see
   above) in Safari. Over plain http the app loads but Share can't.
2. Share → **Add to Home Screen**. It launches as a standalone dark app.
3. In the installed app, **Share** sends the real file (JPEG, GIF or MP4) to
   Messages/Mail/Photos; in a browser tab it copies the share link instead.

## API

All endpoints are JSON; every `/api/*` error is a JSON `{"error": ...}`.

| Method | Path | Body | Result |
|---|---|---|---|
| POST | `/api/ig` | multipart `file`, `pad=black\|white` | `201 {image}` |
| POST | `/api/duo` | multipart `file1`, `file2` | `201 {image}` |
| POST | `/api/quad` | multipart `file1`…`file4` | `201 {image}` |
| POST | `/api/motion` | multipart `file`, `output=video\|gif`, `loop=1\|0` — or the clip as the raw body with those in the query | `201 {image, share_url}` |
| GET | `/api/images?limit=&before=` | — | newest first, keyset-paged |
| GET / DELETE | `/api/images/<id>` | — | one image / delete it |
| GET | `/image/<id>/file` | — | the result (immutable cache, Range-capable) |
| GET | `/image/<id>/poster` | — | motion results only: a JPEG still |
| GET | `/i/<id>` | — | the share page |

## Deployment

The box has no init: the service runs under `scripts/serve-loop.sh` (respawns
the server in ~3s), kept alive by a cron watchdog + `/etc/profile.d/zz-ensure-imager.sh`
at every login. The server always launches as `python -m imager` (never
`python run.py` — see AGENTS.md). The app has no auth; the WireGuard perimeter
owns access. Phones use it through the HTTPS reverse proxy (Caddy) — the
backend port stays plain HTTP on the LAN.

## Tests

```bash
.venv/bin/pip install -r requirements-dev.txt
.venv/bin/python -m pytest          # hermetic tier (incl. the motion pipeline on synthetic clips)
.venv/bin/python -m pytest -m ui    # Playwright + headless Chromium (port 8124 must be free)
scripts/gate.sh                     # everything the pre-push hook runs
```

The motion tests synthesize handheld clips with **known ground truth** (a
static textured world, a jittering camera, a subject moving on its own) and
assert that the output background is still, the subject still moves, loops
match the subject's period, and the seam is smooth.

The ui tier auto-skips when Chromium isn't installed. To install it once:
`.venv/bin/pip install playwright==1.63.0 && .venv/bin/playwright install chromium`.

## Notes for contributors

See `AGENTS.md` for the architecture, invariants, and the decisions that must not
be undone casually (in particular: the plain PWA head, the no-auth perimeter
model, the orientation rule for the 4× collage, and the motion pipeline's
design).

## License

Proprietary — all rights reserved (personal project) unless Nick says otherwise.
