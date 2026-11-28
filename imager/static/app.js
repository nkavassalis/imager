// Imager — one script, no build step, no framework.
// House rules: delegation via data-act (never ids) for rendered content; every
// id this file reaches for must exist in index.html (test_ui_contract enforces);
// no innerHTML at all — textContent only.
'use strict';

const $ = (sel) => document.querySelector(sel);

const PANELS = { ig: '#panel-ig', duo: '#panel-duo', quad: '#panel-quad', gallery: '#panel-gallery' };
let currentImage = null;      // last created image (result panel)
let viewerImage = null;       // image shown in the viewer overlay
let pendingDelete = null;     // id awaiting confirmation
let galleryLoaded = false;
let galleryCursor = null;     // id of the last fetched item (keyset)

async function api(path, opts = {}) {
  const res = await fetch(path, opts);
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(data.error || res.status);
  return data;
}

let toastTimer = 0;
function toast(msg) {
  const el = $('#toast');
  el.textContent = msg;
  el.hidden = false;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => { el.hidden = true; }, 2600);
}

function isStandalone() {
  return matchMedia('(display-mode: standalone)').matches || !!navigator.standalone;
}

// --- tabs -------------------------------------------------------------------
function showTab(tab) {
  for (const [name, sel] of Object.entries(PANELS)) $(sel).hidden = name !== tab;
  $('#result').hidden = true;
  for (const b of document.querySelectorAll('#bottombar .tab'))
    b.classList.toggle('active', b.dataset.tab === tab);
  if (tab === 'gallery' && !galleryLoaded) refreshGallery();
}

// --- creating ----------------------------------------------------------------
function pickedFile(sel) {
  const input = $(sel);
  return input.files && input.files[0] ? input.files[0] : null;
}

async function create(endpoint, files, extra, btnSel) {
  const btn = $(btnSel);
  const label = btn.textContent;
  btn.disabled = true;
  btn.textContent = '…';
  const fd = new FormData();
  for (const [name, file] of files) fd.append(name, file);
  for (const [k, v] of Object.entries(extra || {})) fd.append(k, v);
  try {
    const data = await api(endpoint, { method: 'POST', body: fd });
    currentImage = data.image;
    showResult();
    if (galleryLoaded) refreshGallery();
  } catch (e) {
    toast('✗ ' + e.message);
  } finally {
    btn.disabled = false;
    btn.textContent = label;
  }
}

function showResult() {
  if (!currentImage) return;
  for (const sel of Object.values(PANELS)) $(sel).hidden = true;
  const r = $('#result');
  r.hidden = false;
  const titles = { ig: 'IG square', duo: '2× collage', quad: '4× collage' };
  $('#result-title').textContent = titles[currentImage.kind] || 'Done';
  $('#result-img').src = currentImage.file_url;
  $('#result-meta').textContent = `${currentImage.width}×${currentImage.height} · ${currentImage.created_at}`;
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
      const file = new File([blob], `imager-${img.id}.jpg`, { type: 'image/jpeg' });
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
  const q = galleryCursor ? `?before=${galleryCursor}&limit=60` : '?limit=60';
  const imgs = (await api('/api/images' + q)).images;
  const grid = $('#gallery');
  for (const img of imgs) {
    const card = document.createElement('button');
    card.className = 'thumb';
    card.dataset.act = 'open';
    card.dataset.id = String(img.id);
    const im = document.createElement('img');
    im.src = img.file_url;
    im.alt = `${img.kind} collage`;
    im.loading = 'lazy';
    card.appendChild(im);
    grid.appendChild(card);
    galleryCursor = img.id;
  }
  $('#gallery-empty').hidden = grid.childElementCount > 0;
  $('#gallery-more').hidden = imgs.length < 60;
}

function openViewer(img) {
  viewerImage = img;
  $('#viewer-img').src = img.file_url;
  $('#viewer-meta').textContent = `${img.kind} · ${img.width}×${img.height} · ${img.created_at}`;
  $('#viewer-overlay').hidden = false;
}

async function doDelete(id) {
  try {
    await api('/api/images/' + id, { method: 'DELETE' });
    toast('Deleted');
  } catch (e) { toast('✗ ' + e.message); }
  $('#viewer-overlay').hidden = true;
  $('#confirm-overlay').hidden = true;
  if (currentImage && currentImage.id === id) { currentImage = null; $('#result').hidden = true; }
  viewerImage = null;
  if (galleryLoaded) refreshGallery();
}

// --- wiring (event delegation only) ----------------------------------------------
$('#bottombar').addEventListener('click', (ev) => {
  const btn = ev.target.closest('[data-act]');
  if (!btn) return;
  const act = btn.dataset.act;
  if (act === 'tab') showTab(btn.dataset.tab);
});

$('#view').addEventListener('click', async (ev) => {
  const btn = ev.target.closest('[data-act]');
  if (!btn) return;
  const act = btn.dataset.act;
  if (act === 'make-ig') {
    const f = pickedFile('#ig-file');
    if (!f) return toast('Pick a photo first');
    const pad = (document.querySelector('input[name="pad"]:checked') || {}).value || 'black';
    await create('/api/ig', [['file', f]], { pad }, '#ig-go');
    $('#ig-file').value = '';
  } else if (act === 'make-duo') {
    const f1 = pickedFile('#duo-file1'), f2 = pickedFile('#duo-file2');
    if (!f1 || !f2) return toast('Pick both photos first');
    await create('/api/duo', [['file1', f1], ['file2', f2]], null, '#duo-go');
    $('#duo-file1').value = ''; $('#duo-file2').value = '';
  } else if (act === 'make-quad') {
    const fs = ['#quad-file1', '#quad-file2', '#quad-file3', '#quad-file4'].map(pickedFile);
    if (fs.some((f) => !f)) return toast('Pick all four photos first');
    await create('/api/quad', fs.map((f, i) => ['file' + (i + 1), f]), null, '#quad-go');
    ['#quad-file1', '#quad-file2', '#quad-file3', '#quad-file4'].forEach((s) => { $(s).value = ''; });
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
    if (ev.target === $('#viewer-overlay')) $('#viewer-overlay').hidden = true;
    return;
  }
  const act = btn.dataset.act;
  if (act === 'viewer-share') await shareImage(viewerImage);
  else if (act === 'viewer-copy') { if (viewerImage) await copyText(shareUrl(viewerImage)); }
  else if (act === 'viewer-delete') {
    if (!viewerImage) return;
    pendingDelete = viewerImage.id;
    $('#confirm-text').textContent = 'Delete this image? This cannot be undone.';
    $('#confirm-overlay').hidden = false;
  } else if (act === 'viewer-close') {
    viewerImage = null;
    $('#viewer-overlay').hidden = true;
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
