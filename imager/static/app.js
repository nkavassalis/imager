// Imager — one script, no build step, no framework.
// House rules: delegation via data-act (never ids) for rendered content; every
// id this file reaches for must exist in index.html (test_ui_contract enforces);
// no innerHTML at all — textContent only.
'use strict';

const $ = (sel) => document.querySelector(sel);

const PANELS = {
  ig: '#panel-ig', duo: '#panel-duo', quad: '#panel-quad',
  motion: '#panel-motion', gallery: '#panel-gallery',
};
const TITLES = { ig: 'IG square', duo: '2× collage', quad: '4× collage', motion: 'Motion still' };
const BADGES = { ig: 'IG', duo: '2×', quad: '4×' };
const QUAD = ['#quad-file1', '#quad-file2', '#quad-file3', '#quad-file4'];
const PAGE = 60;

let currentTab = 'ig';
let currentImage = null;      // last created image (result panel)
let viewerImage = null;       // image shown in the viewer overlay
let pendingDelete = null;     // id awaiting confirmation
let galleryLoaded = false;
let galleryCursor = null;     // id of the last fetched item (keyset)

async function api(path, opts = {}) {
  const res = await fetch(path, opts);
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(data.error || `HTTP ${res.status}`);
  return data;
}

let toastTimer = 0;
function toast(msg, ms = 2600) {
  const el = $('#toast');
  el.textContent = msg;
  el.hidden = false;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => { el.hidden = true; }, ms);
}

function isStandalone() {
  return matchMedia('(display-mode: standalone)').matches || !!navigator.standalone;
}

const isVideo = (img) => (img.mime || '').startsWith('video/');

function describe(img) {
  const parts = [`${img.width}×${img.height}`];
  if (img.kind === 'motion') {
    parts.push(img.ext === '.gif' ? 'GIF' : 'MP4');
    if (img.opts && img.opts.duration) parts.push(`${img.opts.duration}s`);
    if (img.opts && img.opts.loop) parts.push('loop');
  }
  parts.push(new Date(img.created_at).toLocaleString());
  return parts.join(' · ');
}

// Put an image/video record into an <img>+<video> pair (result + viewer).
function showMedia(imgSel, vidSel, img) {
  const im = $(imgSel), vid = $(vidSel);
  if (isVideo(img)) {
    im.hidden = true;
    im.removeAttribute('src');
    vid.poster = img.thumb_url;
    vid.src = img.file_url;
    vid.hidden = false;
    vid.play().catch(() => {});                // autoplay may be refused; poster shows
  } else {
    vid.pause();
    vid.removeAttribute('src');
    vid.hidden = true;
    im.src = img.file_url;
    im.hidden = false;
  }
}

function stopMedia(vidSel) {
  const vid = $(vidSel);
  vid.pause();
  vid.removeAttribute('src');
  vid.load();
}

// --- tabs -------------------------------------------------------------------
function showTab(tab) {
  currentTab = tab;
  for (const [name, sel] of Object.entries(PANELS)) $(sel).hidden = name !== tab;
  $('#result').hidden = true;
  stopMedia('#result-video');
  for (const b of document.querySelectorAll('#bottombar .tab'))
    b.classList.toggle('active', b.dataset.tab === tab);
  $('#view').scrollTop = 0;
  if (tab === 'gallery') refreshGallery();     // refetch on entry (no pull-to-refresh)
}

// --- photo slots (preview of the picked file) ---------------------------------
function paintSlot(input) {
  const slot = input.closest('.slot');
  if (!slot) return;
  for (const el of slot.querySelectorAll('.slot-preview, .slot-name')) {
    if (el.dataset.url) URL.revokeObjectURL(el.dataset.url);
    el.remove();
  }
  const file = input.files && input.files[0];
  slot.classList.toggle('filled', !!file);
  if (!file) return;
  const url = URL.createObjectURL(file);
  const video = (file.type || '').startsWith('video/');
  const media = document.createElement(video ? 'video' : 'img');
  media.className = 'slot-preview';
  media.dataset.url = url;
  if (video) { media.muted = true; media.playsInline = true; media.preload = 'metadata'; }
  // HEIC previews only render in Safari; elsewhere keep the name chip only
  media.addEventListener('error', () => media.remove(), { once: true });
  media.src = video ? url + '#t=0.1' : url;
  slot.appendChild(media);
  const name = document.createElement('span');
  name.className = 'slot-name';
  name.textContent = file.name || (video ? 'video' : 'photo');
  slot.appendChild(name);
}

function clearSlots(sels) {
  for (const s of sels) {
    const input = $(s);
    input.value = '';
    paintSlot(input);
  }
}

// --- creating ----------------------------------------------------------------
function pickedFile(sel) {
  const input = $(sel);
  return input.files && input.files[0] ? input.files[0] : null;
}

function choice(name, fallback) {
  const el = document.querySelector(`input[name="${name}"]:checked`);
  return el ? el.value : fallback;
}

async function create(endpoint, files, extra, btnSel, busyLabel) {
  const btn = $(btnSel);
  const label = btn.textContent;
  btn.disabled = true;
  btn.classList.add('busy');
  btn.textContent = busyLabel || 'Working…';
  const fd = new FormData();
  for (const [name, file] of files) fd.append(name, file);
  for (const [k, v] of Object.entries(extra || {})) fd.append(k, v);
  try {
    const data = await api(endpoint, { method: 'POST', body: fd });
    currentImage = data.image;
    showResult();
    if (galleryLoaded) refreshGallery();
    return true;
  } catch (e) {
    toast('✗ ' + e.message, 5000);
    return false;
  } finally {
    btn.disabled = false;
    btn.classList.remove('busy');
    btn.textContent = label;
  }
}

function showResult() {
  if (!currentImage) return;
  for (const sel of Object.values(PANELS)) $(sel).hidden = true;
  $('#result').hidden = false;
  $('#result-title').textContent = TITLES[currentImage.kind] || 'Done';
  showMedia('#result-img', '#result-video', currentImage);
  $('#result-meta').textContent = describe(currentImage);
  $('#result-open').href = currentImage.url;
  $('#view').scrollTop = 0;
}

// --- share / copy -------------------------------------------------------------
function shareUrl(img) { return location.origin + img.url; }

async function copyText(text) {
  try {
    await navigator.clipboard.writeText(text);
    toast('Link copied');
    return true;
  } catch (e) {
    // off-screen textarea fallback (iOS webview without clipboard permission)
    const ta = document.createElement('textarea');
    ta.value = text;
    ta.style.position = 'fixed';
    ta.style.opacity = '0';
    document.body.appendChild(ta);
    ta.select();
    let ok = false;
    try { ok = document.execCommand('copy'); } catch (e2) { ok = false; }
    ta.remove();
    toast(ok ? 'Link copied' : '✗ copy failed');
    return ok;
  }
}

async function shareImage(img) {
  if (!img) return;
  const url = shareUrl(img);
  if (isStandalone()) {
    try {
      const blob = await (await fetch(img.file_url)).blob();
      const file = new File([blob], `imager-${img.id}${img.ext || '.jpg'}`,
                            { type: img.mime || 'image/jpeg' });
      if (navigator.canShare && navigator.canShare({ files: [file] })) {
        await navigator.share({ files: [file], title: 'Imager' });
        return;                                  // a cancelled share is not a failure
      }
    } catch (e) {
      if (e && e.name === 'AbortError') return;
      // fall through to the link
    }
  }
  await copyText(url);
}

// --- gallery -------------------------------------------------------------------
async function refreshGallery() {
  galleryLoaded = true;
  galleryCursor = null;
  $('#gallery').textContent = '';
  await appendGallery();
}

async function appendGallery() {
  const q = galleryCursor ? `?before=${galleryCursor}&limit=${PAGE}` : `?limit=${PAGE}`;
  let imgs;
  try {
    imgs = (await api('/api/images' + q)).images;
  } catch (e) {
    toast('✗ ' + e.message);
    return;
  }
  const grid = $('#gallery');
  for (const img of imgs) {
    const card = document.createElement('button');
    card.className = 'thumb';
    card.dataset.act = 'open';
    card.dataset.id = String(img.id);
    const im = document.createElement('img');
    im.src = img.thumb_url;
    im.alt = `${TITLES[img.kind] || img.kind}`;
    im.loading = 'lazy';
    card.appendChild(im);
    const badge = document.createElement('span');
    badge.className = img.kind === 'motion' ? 'badge motion' : 'badge';
    badge.textContent = img.kind === 'motion' ? (img.ext === '.gif' ? 'GIF' : '▶ MP4')
                                              : (BADGES[img.kind] || img.kind);
    card.appendChild(badge);
    grid.appendChild(card);
    galleryCursor = img.id;
  }
  $('#gallery-empty').hidden = grid.childElementCount > 0;
  $('#gallery-more').hidden = imgs.length < PAGE;
}

function openViewer(img) {
  viewerImage = img;
  showMedia('#viewer-img', '#viewer-video', img);
  $('#viewer-meta').textContent = `${TITLES[img.kind] || img.kind} · ${describe(img)}`;
  $('#viewer-overlay').hidden = false;
}

function closeViewer() {
  viewerImage = null;
  stopMedia('#viewer-video');
  $('#viewer-overlay').hidden = true;
}

async function doDelete(id) {
  try {
    await api('/api/images/' + id, { method: 'DELETE' });
    toast('Deleted');
  } catch (e) { toast('✗ ' + e.message); }
  closeViewer();
  $('#confirm-overlay').hidden = true;
  if (currentImage && currentImage.id === id) {
    currentImage = null;
    $('#result').hidden = true;
    stopMedia('#result-video');
  }
  if (galleryLoaded) refreshGallery();
}

// --- wiring (event delegation only) ----------------------------------------------
$('#bottombar').addEventListener('click', (ev) => {
  const btn = ev.target.closest('[data-act]');
  if (!btn) return;
  const act = btn.dataset.act;
  if (act === 'tab') showTab(btn.dataset.tab);
});

$('#view').addEventListener('change', (ev) => {
  if (ev.target.matches('.slot input[type="file"]')) paintSlot(ev.target);
});

$('#view').addEventListener('click', async (ev) => {
  const btn = ev.target.closest('[data-act]');
  if (!btn) return;
  const act = btn.dataset.act;
  if (act === 'make-ig') {
    const f = pickedFile('#ig-file');
    if (!f) return toast('Pick a photo first');
    if (await create('/api/ig', [['file', f]], { pad: choice('pad', 'black') }, '#ig-go'))
      clearSlots(['#ig-file']);
  } else if (act === 'make-duo') {
    const f1 = pickedFile('#duo-file1'), f2 = pickedFile('#duo-file2');
    if (!f1 || !f2) return toast('Pick both photos first');
    if (await create('/api/duo', [['file1', f1], ['file2', f2]], null, '#duo-go'))
      clearSlots(['#duo-file1', '#duo-file2']);
  } else if (act === 'make-quad') {
    const fs = QUAD.map(pickedFile);
    if (fs.some((f) => !f)) return toast('Pick all four photos first');
    if (await create('/api/quad', fs.map((f, i) => ['file' + (i + 1), f]), null, '#quad-go'))
      clearSlots(QUAD);
  } else if (act === 'make-motion') {
    const f = pickedFile('#motion-file');
    if (!f) return toast('Pick a video first');
    $('#motion-status').hidden = false;
    const ok = await create('/api/motion', [['file', f]],
      { output: choice('motion-output', 'video'), loop: choice('motion-loop', '1') },
      '#motion-go', 'Stabilizing…');
    $('#motion-status').hidden = true;
    if (ok) clearSlots(['#motion-file']);
  } else if (act === 'make-another') {
    showTab(currentTab);
  } else if (act === 'gallery-more') {
    await appendGallery();
  } else if (act === 'share') {
    await shareImage(currentImage);
  } else if (act === 'copy-link') {
    if (currentImage) await copyText(shareUrl(currentImage));
  }
});

$('#gallery').addEventListener('click', async (ev) => {
  const btn = ev.target.closest('[data-act]');
  if (!btn) return;
  const act = btn.dataset.act;
  if (act === 'open') {
    try {
      const img = (await api('/api/images/' + btn.dataset.id)).image;
      openViewer(img);
    } catch (e) { toast('✗ ' + e.message); }
  }
});

$('#viewer-overlay').addEventListener('click', async (ev) => {
  const btn = ev.target.closest('[data-act]');
  if (!btn) {
    if (ev.target === $('#viewer-overlay')) closeViewer();
    return;
  }
  const act = btn.dataset.act;
  if (act === 'viewer-share') await shareImage(viewerImage);
  else if (act === 'viewer-copy') { if (viewerImage) await copyText(shareUrl(viewerImage)); }
  else if (act === 'viewer-delete') {
    if (!viewerImage) return;
    pendingDelete = viewerImage.id;
    $('#confirm-text').textContent = 'Delete this for good? Its share link stops working.';
    $('#confirm-overlay').hidden = false;
  } else if (act === 'viewer-close') {
    closeViewer();
  }
});

$('#confirm-overlay').addEventListener('click', async (ev) => {
  const btn = ev.target.closest('[data-act]');
  if (btn && btn.dataset.act === 'confirm-yes') {
    if (pendingDelete !== null) await doDelete(pendingDelete);
    pendingDelete = null;
    return;
  }
  if ((btn && btn.dataset.act === 'confirm-no') || ev.target === $('#confirm-overlay')) {
    pendingDelete = null;
    $('#confirm-overlay').hidden = true;
  }
});

// initial state: the IG tool is the landing tab (also paints the active underline)
showTab('ig');
