# Imager

A small phone-first photo toolkit you run on your own machine and install on your
phone's home screen. Upload a photo, get one of three ready-to-share outputs, and
send it to another app — either through the native share sheet or a plain link
anyone can open. No accounts, no editing UI, nothing leaves your network.

## What it does

- **Resize for IG** — pick a photo and a pad colour (black or white); it comes
  back padded to a 1080×1080 square so Instagram accepts a landscape shot as a
  feed post.
- **2× collage** — pick two photos; they stack vertically at a common width
  (the smaller photo's width — nothing gets upscaled) into one fat-portrait
  image at full source resolution.
- **4× collage** — pick four photos, all landscape or all portrait (mixing is
  rejected with a clear message); they tile into a 2×2 grid — landscape in,
  landscape collage out; portrait in, portrait collage out.
- Every result gets a **gallery entry**, a **share link** (`/i/<id>` — a simple
  page that opens in any app, with a download button), and a **Share** button
  that hands the actual JPEG to the iOS share sheet when installed to the home
  screen (falls back to copying the link).
- Created images are retained on the server. Uploaded originals are not stored.

## Requirements

- Python 3.11+ (Flask + Pillow only at runtime)

## Setup

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/python -m imager         # serves on 0.0.0.0:8124
```

Open `http://<machine>:8124/` from a device on your network/VPN. First run shows
the IG tool with an empty gallery.

## Configuration

| Setting | Default | Meaning |
|---|---|---|
| `--host` | `0.0.0.0` | Bind address. The app has **no auth** — keep it behind your VPN/LAN (deliberate, see AGENTS.md). |
| `--port` | `8124` | HTTP port. |
| `--db` | `data/imager.sqlite` | SQLite database (WAL). |
| `--data-dir` | `data/images` | Where created JPEGs live. Gitignored; treat as personal data. |

No secrets, no `.env` needed.

## Installing on your iPhone

1. With your VPN connected, open the app's URL in Safari.
2. Share → **Add to Home Screen**. It launches as a standalone dark app.
3. In the installed app, **Share** sends the real JPEG to Messages/Mail/etc.;
   in a browser tab it copies the share link instead.

## Deployment

The box has no init: the service runs under `scripts/serve-loop.sh` (respawns
the server in ~3s), kept alive by a cron watchdog + `/etc/profile.d/zz-ensure-imager.sh`
at every login. The server always launches as `python -m imager` (never
`python run.py` — see AGENTS.md). The app has no auth; the WireGuard perimeter
owns access and, for HTTPS installs, serve it through your tunnel's HTTPS.

## Tests

```bash
.venv/bin/pip install -r requirements-dev.txt
.venv/bin/python -m pytest          # hermetic tier
.venv/bin/python -m pytest -m ui    # Playwright + headless Chromium (port 8124 must be free)
```

The ui tier auto-skips when Chromium isn't installed. To install it once:
`.venv/bin/pip install playwright==1.63.0 && .venv/bin/playwright install chromium`.

## Notes for contributors

See `AGENTS.md` for the architecture, invariants, and the decisions that must not
be undone casually (in particular: the plain PWA head, the no-auth perimeter
model, and the orientation rule for the 4× collage).

## License

Proprietary — all rights reserved (personal project) unless Nick says otherwise.
