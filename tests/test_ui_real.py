"""Browser tier (Playwright + headless Chromium) — the gate for any UI change.

Boots the REAL app as a subprocess against a throwaway DB + throwaway data dir
and drives a real browser: computed styles, element geometry, console errors,
dialogs, file uploads.

Run:  .venv/bin/python -m pytest -m ui
Auto-skips when Playwright/Chromium is missing (exit 0 + SKIP), so CI-less boxes
never fail on it — but a REAL project must have it green before a push.

House rules baked in below — do not remove:
  * assert the port is free instead of assuming (live services share this box)
  * the server subprocess binds LOOPBACK and both stateful paths are tmp_path
  * wait on rendered content, not hash changes
  * wait for hidden overlays with state="hidden", never a [hidden] selector
  * assert page.errors == [] on every screen
  * assert no horizontal overflow at 390px (mobile is first-class, and rigid)
  * screenshots go to tests/screenshots/ (gitignored — they can hold live data)
"""
import io
import re
import socket
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

import pytest

try:
    from playwright.sync_api import sync_playwright
    HAVE_PW = True
except ImportError:
    HAVE_PW = False

pytestmark = [pytest.mark.ui, pytest.mark.skipif(not HAVE_PW, reason="playwright not installed")]

ROOT = Path(__file__).resolve().parents[1]
NO_SERVE = ROOT / ".no-serve"


@pytest.fixture(scope="module", autouse=True)
def maintenance_flag():
    """The watchdog owns the port (long-running-services skill): raise the
    .no-serve flag, take down loop+server if any, run the suite, then restore.
    Module scope — per-test flag churn races the loop's restart path.
    Kill by exact listener pid / bracketed argv match, never pkill -f."""
    NO_SERVE.write_text("ui test tier\n")
    # stop THE IMAGER loop only — the pattern is project-scoped and bracketed
    # (a bare /serve-loo[p].sh/ would kill filmNotes' watchdog too; observed
    # 2026-11-28). Never pkill -f.
    subprocess.run(
        f"ps -eo pid=,args= | awk '/{ROOT.name}[/]scripts[/]serve-loo[p][.]sh/ {{print $1}}'"
        " | xargs -r kill",
        shell=True, check=False)
    for _ in range(20):                       # stop a listening server if any
        out = subprocess.run("ss -ltnp 2>/dev/null | grep ':8124 '",
                             shell=True, capture_output=True, text=True).stdout
        if not out:
            break
        for pid in set(re.findall(r"pid=(\d+)", out)):
            subprocess.run(["kill", pid], check=False)
        time.sleep(0.5)
    yield
    NO_SERVE.unlink(missing_ok=True)
    # absolute path so the profile.d bootstrap's pgrep recognises this loop
    # and does not double-launch a second one
    subprocess.run(f"setsid nohup {ROOT}/scripts/serve-loop.sh >/dev/null 2>&1 &",
                   shell=True, cwd=ROOT, check=False)

SHOTS = Path(__file__).resolve().parent / "screenshots"
PORT = 8124                                   # run.py default; 8123 belongs to another service
BASE = f"http://127.0.0.1:{PORT}"
DESKTOP = {"width": 1280, "height": 800}
MOBILE = {"width": 390, "height": 844}
WAIT_MS = 6000                                # 3s flakes under tier load; house convention


def _make_jpeg(path: Path, w: int, h: int, color=(201, 42, 31)) -> Path:
    from PIL import Image
    Image.new("RGB", (w, h), color).save(path, "JPEG", quality=95)
    return path


@pytest.fixture()
def server(tmp_path):
    with socket.socket() as s:
        s.settimeout(0.2)
        assert s.connect_ex(("127.0.0.1", PORT)) != 0, \
            f"port {PORT} is busy — stop the other service, don't kill it"
    SHOTS.mkdir(exist_ok=True)
    proc = subprocess.Popen(
        [sys.executable, "run.py", "--host", "127.0.0.1", "--port", str(PORT),
         "--db", str(tmp_path / "ui.sqlite"), "--data-dir", str(tmp_path / "images")],
        cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    for _ in range(100):
        try:
            urllib.request.urlopen(f"{BASE}/api/health", timeout=0.5)
            break
        except Exception:
            time.sleep(0.2)
    else:
        proc.terminate()
        pytest.fail("server did not come up: " + (proc.stdout.read().decode()[-2000:]))
    yield BASE
    proc.terminate()
    try:
        proc.wait(timeout=5)
    except subprocess.TimeoutExpired:
        proc.kill()


@pytest.fixture()
def page(server, request):
    with sync_playwright() as p:
        browser = p.chromium.launch()
        ctx = browser.new_context(
            viewport=request.param if hasattr(request, "param") else DESKTOP,
            permissions=["clipboard-read", "clipboard-write"])
        pg = ctx.new_page()
        errors = []
        pg.on("pageerror", lambda e: errors.append(str(e)))
        pg.on("console", lambda m: errors.append(m.text) if m.type == "error" else None)
        pg.console_messages = errors
        yield pg
        browser.close()


def open_app(page):
    page.goto(BASE + "/", wait_until="networkidle")


def click_tab(page, tab):
    page.click(f'#bottombar [data-tab="{tab}"]')


def wait_toast(page, want_sub):
    page.wait_for_selector("#toast", state="visible", timeout=WAIT_MS)
    page.wait_for_function(
        "sub => document.querySelector('#toast').textContent.includes(sub)",
        arg=want_sub, timeout=WAIT_MS)


# --- shell invariants ----------------------------------------------------------

def test_no_console_errors_and_no_h_scroll_on_mobile(page):
    open_app(page)
    page.set_viewport_size(MOBILE)
    page.wait_for_timeout(300)
    assert page.console_messages == [], page.console_messages
    width = page.evaluate("document.documentElement.scrollWidth")
    assert width <= 390, f"horizontal overflow at 390px: {width}"


def test_rigid_shell_page_never_scrolls(page):
    open_app(page)
    page.set_viewport_size(MOBILE)
    page.wait_for_timeout(300)
    assert page.evaluate("document.body.scrollHeight") <= page.evaluate("window.innerHeight") + 1


def test_tabs_switch_panels(page):
    open_app(page)
    page.set_viewport_size(MOBILE)
    assert page.is_visible("#panel-ig")
    click_tab(page, "quad")
    assert page.is_visible("#panel-quad") and page.is_hidden("#panel-ig")
    click_tab(page, "gallery")
    assert page.is_visible("#panel-gallery")
    page.wait_for_selector("#gallery-empty", state="visible", timeout=WAIT_MS)
    assert page.is_visible("#gallery-empty"), "fresh gallery must show its empty state"


# --- the three tools -------------------------------------------------------------

def test_ig_flow_end_to_end(page, tmp_path):
    open_app(page)
    page.set_viewport_size(MOBILE)
    jpg = _make_jpeg(tmp_path / "land.jpg", 1600, 1200)
    page.set_input_files("#ig-file", str(jpg))
    page.check('input[name="pad"][value="white"]')
    page.click("#ig-go")
    page.wait_for_selector("#result", state="visible", timeout=WAIT_MS)
    assert "1080×1080" in page.inner_text("#result-meta")
    src = page.get_attribute("#result-img", "src")
    assert src.endswith("/file") and "/image/" in src
    # the produced file is a real 1080 square with white padding
    from PIL import Image
    url = src if src.startswith("http") else BASE + src
    with urllib.request.urlopen(url) as r:
        blob = r.read()
    img = Image.open(io.BytesIO(blob))
    assert img.size == (1080, 1080)
    assert img.getpixel((5, 5)) == (255, 255, 255)
    # and it shows up in the gallery
    click_tab(page, "gallery")
    page.wait_for_selector("#gallery .thumb", state="visible", timeout=WAIT_MS)


def test_duo_flow_end_to_end(page, tmp_path):
    open_app(page)
    click_tab(page, "duo")
    a = _make_jpeg(tmp_path / "a.jpg", 1600, 1200, (201, 42, 31))
    b = _make_jpeg(tmp_path / "b.jpg", 1600, 1200, (31, 120, 201))
    page.set_input_files("#duo-file1", str(a))
    page.set_input_files("#duo-file2", str(b))
    page.click("#duo-go")
    page.wait_for_selector("#result", state="visible", timeout=WAIT_MS)
    assert "1600×2400" in page.inner_text("#result-meta")


def test_quad_mixed_orientation_shows_error(page, tmp_path):
    open_app(page)
    click_tab(page, "quad")
    for i in (1, 2, 3):
        page.set_input_files(f"#quad-file{i}",
                             str(_make_jpeg(tmp_path / f"l{i}.jpg", 1600, 1200)))
    page.set_input_files("#quad-file4", str(_make_jpeg(tmp_path / "p.jpg", 1200, 1600)))
    page.click("#quad-go")
    wait_toast(page, "orientation")
    assert page.is_hidden("#result")


def test_missing_file_guard(page):
    open_app(page)
    page.click("#ig-go")
    wait_toast(page, "Pick a photo")


# --- gallery, viewer, share, delete ------------------------------------------------

def test_copy_link_and_share_page(page, tmp_path):
    open_app(page)
    jpg = _make_jpeg(tmp_path / "x.jpg", 1600, 1200)
    page.set_input_files("#ig-file", str(jpg))
    page.click("#ig-go")
    page.wait_for_selector("#result", state="visible", timeout=WAIT_MS)
    page.click("#result-copy")
    page.wait_for_function(
        "() => document.querySelector('#toast').textContent.includes('copied')",
        timeout=WAIT_MS)
    clip = page.evaluate("() => navigator.clipboard.readText()")
    assert clip.startswith(BASE + "/i/")
    # the share link renders the image standalone (no app chrome needed)
    page.goto(clip, wait_until="networkidle")
    assert page.is_visible(".share-img")
    shot = SHOTS / "share_page.png"
    page.screenshot(path=str(shot))
    assert shot.exists()


def test_viewer_open_and_delete(page, tmp_path):
    open_app(page)
    jpg = _make_jpeg(tmp_path / "y.jpg", 1600, 1200)
    page.set_input_files("#ig-file", str(jpg))
    page.click("#ig-go")
    page.wait_for_selector("#result", state="visible", timeout=WAIT_MS)
    click_tab(page, "gallery")
    page.wait_for_selector("#gallery .thumb", state="visible", timeout=WAIT_MS)
    page.click("#gallery .thumb")
    page.wait_for_selector("#viewer-overlay", state="visible", timeout=WAIT_MS)
    page.click('[data-act="viewer-delete"]')
    page.wait_for_selector("#confirm-overlay", state="visible", timeout=WAIT_MS)
    page.click('[data-act="confirm-yes"]')
    page.wait_for_selector("#viewer-overlay", state="hidden", timeout=WAIT_MS)
    page.wait_for_selector("#gallery-empty", state="visible", timeout=WAIT_MS)
    # deleted server-side too, not just in the DOM
    import json
    with urllib.request.urlopen(BASE + "/api/images") as r:
        assert json.loads(r.read())["images"] == []


def test_viewer_closes_on_veil_click(page, tmp_path):
    open_app(page)
    jpg = _make_jpeg(tmp_path / "z.jpg", 1600, 1200)
    page.set_input_files("#ig-file", str(jpg))
    page.click("#ig-go")
    page.wait_for_selector("#result", state="visible", timeout=WAIT_MS)
    click_tab(page, "gallery")
    page.wait_for_selector("#gallery .thumb", state="visible", timeout=WAIT_MS)
    page.click("#gallery .thumb")
    page.wait_for_selector("#viewer-overlay", state="visible", timeout=WAIT_MS)
    page.click("#viewer-overlay", position={"x": 5, "y": 5})     # the veil, not the sheet
    page.wait_for_selector("#viewer-overlay", state="hidden", timeout=WAIT_MS)


# --- motion stills ----------------------------------------------------------------

MOTION_WAIT_MS = 30000           # a clip is seconds of CPU work, not milliseconds


def _clip_file(tmp_path: Path) -> Path:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from helpers import shaky_clip
    p = tmp_path / "IMG_0042.mp4"
    p.write_bytes(shaky_clip(n=45, period=22, audio=True))
    return p


def test_motion_video_flow(page, tmp_path):
    open_app(page)
    page.set_viewport_size(MOBILE)
    click_tab(page, "motion")
    assert page.is_visible("#panel-motion")
    page.set_input_files("#motion-file", str(_clip_file(tmp_path)))
    page.wait_for_selector("#panel-motion .slot.filled", timeout=WAIT_MS)
    page.click("#motion-go")
    page.wait_for_selector("#result", state="visible", timeout=MOTION_WAIT_MS)
    assert page.is_visible("#result-video") and page.is_hidden("#result-img")
    src = page.get_attribute("#result-video", "src")
    assert src.endswith("/file")
    # the browser really decodes it (not just a tag with a URL)
    page.wait_for_function(
        "() => document.querySelector('#result-video').readyState >= 2", timeout=WAIT_MS)
    assert "MP4" in page.inner_text("#result-meta")
    page.screenshot(path=str(SHOTS / "motion_result_mobile.png"))
    # gallery thumb is the poster, badged
    click_tab(page, "gallery")
    page.wait_for_selector("#gallery .thumb .badge.motion", timeout=WAIT_MS)
    assert page.get_attribute("#gallery .thumb img", "src").endswith("/poster")
    page.click("#gallery .thumb")
    page.wait_for_selector("#viewer-overlay", state="visible", timeout=WAIT_MS)
    assert page.is_visible("#viewer-video")
    page.screenshot(path=str(SHOTS / "motion_viewer_mobile.png"))
    page.click('[data-act="viewer-close"]')
    page.wait_for_selector("#viewer-overlay", state="hidden", timeout=WAIT_MS)
    assert page.console_messages == [], page.console_messages


def test_motion_gif_flow(page, tmp_path):
    open_app(page)
    click_tab(page, "motion")
    page.set_input_files("#motion-file", str(_clip_file(tmp_path)))
    page.check('input[name="motion-output"][value="gif"]')
    page.check('input[name="motion-loop"][value="0"]')
    page.click("#motion-go")
    page.wait_for_selector("#result", state="visible", timeout=MOTION_WAIT_MS)
    assert page.is_visible("#result-img") and page.is_hidden("#result-video")
    page.wait_for_function(
        "() => document.querySelector('#result-img').naturalWidth > 0", timeout=WAIT_MS)
    assert "GIF" in page.inner_text("#result-meta")
    # share page plays it with zero JS
    page.goto(BASE + page.get_attribute("#result-open", "href"), wait_until="networkidle")
    assert page.is_visible("img.share-img")


def test_motion_live_photo_still_explains(page, tmp_path):
    open_app(page)
    click_tab(page, "motion")
    page.set_input_files("#motion-file", str(_make_jpeg(tmp_path / "live.jpg", 800, 600)))
    page.click("#motion-go")
    wait_toast(page, "Save as Video")
    assert page.is_hidden("#result")
    assert page.is_hidden("#motion-status"), "busy status must clear on failure"


def test_slot_shows_preview_of_the_pick(page, tmp_path):
    open_app(page)
    page.set_viewport_size(MOBILE)
    page.set_input_files("#ig-file", str(_make_jpeg(tmp_path / "pick.jpg", 1600, 1200)))
    page.wait_for_selector("#panel-ig .slot.filled img.slot-preview", timeout=WAIT_MS)
    assert "pick.jpg" in page.inner_text("#panel-ig .slot-name")


def test_every_tab_fits_mobile(page):
    """Five tabs + segmented controls + tiles: still no horizontal overflow."""
    open_app(page)
    page.set_viewport_size(MOBILE)
    for tab in ("ig", "duo", "quad", "motion", "gallery"):
        click_tab(page, tab)
        page.wait_for_timeout(250)
        width = page.evaluate("document.documentElement.scrollWidth")
        assert width <= 390, f"{tab}: horizontal overflow {width}"
        page.screenshot(path=str(SHOTS / f"tab_{tab}_mobile.png"))
    assert page.console_messages == [], page.console_messages
