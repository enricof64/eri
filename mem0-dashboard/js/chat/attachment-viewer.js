// SPDX-License-Identifier: AGPL-3.0-only
/**
 * Attachment viewer — DOM side (SPEC §313): chips and thumbnails of a sent message,
 * the composer's pending files, and the viewer dialog.
 *
 * A native `<dialog>` opened with `showModal()` gives the focus trap, Esc, the inert
 * page behind and the return of focus to the opener. Images: lightbox with zoom
 * (buttons, wheel, double click), pan (drag), swipe/arrows between the message's
 * images. PDFs: the browser's own viewer in an iframe, falling back to a download
 * card. Text/CSV/JSON/Markdown/HTML/SVG: the SOURCE as plain text in a `<pre>`
 * (first 64 KB through a Range request) — nothing user-supplied is ever rendered as
 * HTML. Audio/video: native controls. Anything else: a card with a Download button.
 * Always `textContent`, never `innerHTML`, for names and file contents.
 */
import { t } from '../i18n.js';
import { icon } from '../icons.js';
import { escHtml } from '../ui.js';
import { fmtSize } from './stream.js';
import * as M from './attachment-model.js';

const KIND_ICON = { image: 'image', pdf: 'picture_as_pdf', text: 'description', audio: 'audio_file',
  video: 'video_file', other: 'draft' };

/** The attachments of a message as thumbnails (images with a thumb) and chips (the rest). */
export function attachmentsHtml(list, { pending = false } = {}) {
  if (!list || !list.length) return '';
  return `<div class="chat-atts${pending ? ' chat-atts--pending' : ''}">`
    + list.map((a, i) => itemHtml(a, i, pending)).join('') + '</div>';
}

function itemHtml(a, i, pending) {
  const act = M.openAction(a);
  const name = a.name || '?';
  const sizeHtml = a.size ? ` <small>${escHtml(fmtSize(a.size))}</small>` : '';
  const openAttrsHtml = ` data-att-open="${escHtml(String(i))}" aria-label="${escHtml(t('tab.chat.att.open', { name }))}" title="${escHtml(a.mime || name)}"`;
  if (!pending && a.kind === 'image' && a.thumb && !a.local && act === 'lightbox') {
    const b = M.thumbBox(a);
    return `<button type="button" class="chat-att chat-att--thumb"${openAttrsHtml} style="width:${escHtml(String(b.w))}px;height:${escHtml(String(b.h))}px">
      <img src="${escHtml(M.urlOf(a, { variant: 'thumb' }))}" alt="${escHtml(name)}" loading="lazy" decoding="async"
        width="${escHtml(String(b.w))}" height="${escHtml(String(b.h))}"></button>`;
  }
  // SPEC §894.3: a picked file spins while it is read from its provider, shows an error if it cannot be
  const load = pending ? a.load : '';
  const loadHtml = load === 'reading'
    ? `<span class="chat-att-spin" role="progressbar" aria-label="${escHtml(t('tab.chat.files.reading', { name }))}"></span>`
    : load === 'failed' ? `<span class="chat-att-err" role="img" aria-label="${escHtml(t('tab.chat.files.failed', { name }))}">${icon('error', { size: 15 })}</span>` : '';
  const bodyHtml = `${icon(KIND_ICON[M.kindOf(a)] || 'draft', { size: 15 })} <span class="chat-att-name">${escHtml(name)}</span>${sizeHtml}${loadHtml}`;
  if (pending) {
    const xHtml = `<button type="button" class="chat-att-x" data-file-x="${escHtml(String(i))}"
      aria-label="${escHtml(t('tab.chat.files.remove', { name }))}">${icon('close', { size: 14 })}</button>`;
    return `<span class="chat-att${load === 'failed' ? ' chat-att--failed' : ''}"${load === 'reading' ? ' aria-busy="true"' : ''}><button type="button" class="chat-att-open"${openAttrsHtml}>${bodyHtml}</button>${xHtml}</span>`;
  }
  if (act === 'none') return `<span class="chat-att" title="${escHtml(a.mime || '')}">${bodyHtml}</span>`;
  return `<button type="button" class="chat-att chat-att--open"${openAttrsHtml}>${bodyHtml}</button>`;
}

/** Wire clicks inside `root`: `getList(el)` returns the attachment list of the group the click is in. */
export function bindOpen(root, getList) {
  root.addEventListener('click', ev => {
    const b = ev.target.closest('[data-att-open]');
    if (!b || !root.contains(b)) return;
    const list = getList(b);
    const a = list && list[Number(b.dataset.attOpen)];
    if (!a) return;
    ev.preventDefault();
    openViewer(a, list, b);
  });
}

// ── the dialog ──────────────────────────────────────────────────────────────

let current = null;
// literal keys (the i18n linter cannot see a key built from a template)
const ZOOM_LABEL = { 'zoom-in': () => t('tab.chat.att.zoom_in'), 'zoom-out': () => t('tab.chat.att.zoom_out'),
  'zoom-reset': () => t('tab.chat.att.zoom_reset') };
const NAV_LABEL = { prev: () => t('tab.chat.att.prev'), next: () => t('tab.chat.att.next') };

export function openViewer(a, list, opener) {
  const action = M.openAction(a);
  if (action === 'none') return;
  closeViewer();
  const g = action === 'lightbox' ? M.gallery(list, a) : { items: [a], index: 0 };
  const dlg = document.createElement('dialog');
  dlg.className = 'att-viewer';
  dlg.setAttribute('aria-label', t('tab.chat.att.viewer'));
  const st = { dlg, items: g.items, index: g.index, opener, urls: [], zoom: 1, x: 0, y: 0, abort: null };
  current = st;
  dlg.innerHTML = `<header class="att-bar"><span class="att-title" role="heading" aria-level="2"></span>
      <span class="att-count" aria-live="polite"></span>
      <span class="att-tools"></span>
      <button type="button" class="att-btn" data-att="close" aria-label="${escHtml(t('tab.chat.att.close'))}">${icon('close', { size: 20 })}</button></header>
    <div class="att-stage"></div>`;
  dlg.addEventListener('close', () => cleanup(st));
  dlg.addEventListener('cancel', () => { /* Esc: the dialog closes itself */ });
  dlg.addEventListener('click', ev => {
    if (ev.target === dlg || ev.target.closest('[data-att="close"]')) { dlg.close(); return; }
    const b = ev.target.closest('[data-att]');
    if (!b) return;
    const k = b.dataset.att;
    if (k === 'prev') go(st, -1); else if (k === 'next') go(st, 1);
    else if (k === 'zoom-in') zoom(st, 1.5); else if (k === 'zoom-out') zoom(st, 1 / 1.5);
    else if (k === 'zoom-reset') zoom(st, 0);
  });
  dlg.addEventListener('keydown', ev => {
    // arrows and zoom keys belong to the lightbox; a player or a text pane keeps its own
    if (M.openAction(st.items[st.index]) !== 'lightbox') return;
    if (ev.key === 'ArrowLeft') { go(st, -1); ev.preventDefault(); }
    else if (ev.key === 'ArrowRight') { go(st, 1); ev.preventDefault(); }
    else if (ev.key === '+' || ev.key === '=') zoom(st, 1.5);
    else if (ev.key === '-') zoom(st, 1 / 1.5);
    else if (ev.key === '0') zoom(st, 0);
  });
  document.body.append(dlg);
  if (typeof dlg.showModal === 'function') dlg.showModal(); else dlg.setAttribute('open', '');
  show(st);
  dlg.querySelector('[data-att="close"]').focus();
}

export function closeViewer() { if (current) current.dlg.close?.(); }

function cleanup(st) {
  st.abort?.abort();
  st.urls.forEach(u => URL.revokeObjectURL(u));
  st.dlg.remove();
  if (current === st) current = null;
  // showModal() already returns focus to the opener; this covers a re-rendered one
  if (st.opener && st.opener.isConnected && document.activeElement === document.body) st.opener.focus();
}

function srcOf(st, a, opts) {
  if (a.local) { const u = URL.createObjectURL(a.file); st.urls.push(u); return u; }
  return M.urlOf(a, opts);
}

function go(st, d) {
  const i = M.step(st.index, d, st.items.length);
  if (i !== st.index) { st.index = i; show(st); }
}

function zoom(st, f) {
  const img = st.dlg.querySelector('.att-img');
  if (!img) return;
  st.zoom = f === 0 ? 1 : Math.min(8, Math.max(1, st.zoom * f));
  if (st.zoom === 1) { st.x = 0; st.y = 0; }
  paint(st, img);
}

function paint(st, img) {
  img.style.transform = `translate(${st.x}px, ${st.y}px) scale(${st.zoom})`;
  img.classList.toggle('att-img--zoomed', st.zoom > 1);
}

function show(st) {
  const a = st.items[st.index];
  const dlg = st.dlg;
  st.abort?.abort();
  st.abort = new AbortController();
  st.zoom = 1; st.x = 0; st.y = 0;
  dlg.querySelector('.att-title').textContent = a.name || '?';
  dlg.querySelector('.att-count').textContent = st.items.length > 1 ? `${st.index + 1} / ${st.items.length}` : '';
  const stage = dlg.querySelector('.att-stage');
  stage.className = 'att-stage';
  stage.replaceChildren();
  const tools = dlg.querySelector('.att-tools');
  tools.replaceChildren();
  const act = M.openAction(a);
  const dl = downloadLink(st, a);
  if (act === 'lightbox') { tools.append(...zoomButtons()); imageStage(st, stage, a); }
  else if (act === 'pdf') pdfStage(st, stage, a);
  else if (act === 'text') textStage(st, stage, a);
  else if (act === 'media') mediaStage(st, stage, a);
  else cardStage(stage, a, dl);
  tools.append(dl);
  if (st.items.length > 1) {
    stage.append(navBtn('prev', st.index === 0), navBtn('next', st.index === st.items.length - 1));
  }
}

function zoomButtons() {
  return [['zoom-out', 'zoom_out'], ['zoom-reset', 'zoom_in_map'], ['zoom-in', 'zoom_in']].map(([k, ic]) => {
    const b = document.createElement('button');
    b.type = 'button'; b.className = 'att-btn'; b.dataset.att = k;
    b.setAttribute('aria-label', ZOOM_LABEL[k]());
    b.innerHTML = icon(ic, { size: 20 });
    return b;
  });
}

function navBtn(k, disabled) {
  const b = document.createElement('button');
  b.type = 'button'; b.className = `att-nav att-nav--${k}`; b.dataset.att = k; b.disabled = disabled;
  b.setAttribute('aria-label', NAV_LABEL[k]());
  b.innerHTML = icon(k === 'prev' ? 'chevron_left' : 'chevron_right', { size: 28 });
  return b;
}

function downloadLink(st, a) {
  const l = document.createElement('a');
  l.className = 'att-btn att-btn--text';
  l.download = M.saveName(a.name);
  l.href = srcOf(st, a, { disposition: 'attachment' });
  l.rel = 'noopener';
  l.innerHTML = icon('download', { size: 18 }) + `<span>${escHtml(t('tab.chat.att.download'))}</span>`;
  return l;
}

function imageStage(st, stage, a) {
  stage.classList.add('att-stage--img');
  const img = document.createElement('img');
  img.className = 'att-img';
  img.alt = a.name || '';
  img.draggable = false;
  img.src = srcOf(st, a, {});
  img.addEventListener('error', () => cardStage(stage, a, null, t('tab.chat.att.failed')));
  stage.append(img);
  // wheel + double click zoom, drag pans when zoomed, horizontal swipe changes image
  stage.addEventListener('wheel', ev => { ev.preventDefault(); zoom(st, ev.deltaY < 0 ? 1.2 : 1 / 1.2); }, { passive: false, signal: st.abort.signal });
  stage.addEventListener('dblclick', () => zoom(st, st.zoom > 1 ? 0 : 2), { signal: st.abort.signal });
  // pointers: one = pan (zoomed) or swipe (not zoomed); two = pinch
  const ptrs = new Map();
  let drag = null, pinch0 = 0, zoom0 = 1;
  const dist = () => { const [p, q] = [...ptrs.values()]; return Math.hypot(p.x - q.x, p.y - q.y); };
  stage.addEventListener('pointerdown', ev => {
    if (ev.target.closest('.att-nav')) return;
    ptrs.set(ev.pointerId, { x: ev.clientX, y: ev.clientY });
    stage.setPointerCapture?.(ev.pointerId);
    if (ptrs.size === 2) { pinch0 = dist(); zoom0 = st.zoom; drag = null; }
    else drag = { x: ev.clientX, y: ev.clientY, ox: st.x, oy: st.y };
  }, { signal: st.abort.signal });
  stage.addEventListener('pointermove', ev => {
    if (!ptrs.has(ev.pointerId)) return;
    ptrs.set(ev.pointerId, { x: ev.clientX, y: ev.clientY });
    if (ptrs.size === 2 && pinch0 > 0) {
      st.zoom = Math.min(8, Math.max(1, zoom0 * dist() / pinch0));
      if (st.zoom === 1) { st.x = 0; st.y = 0; }
      paint(st, img);
    } else if (drag && st.zoom > 1) {
      st.x = drag.ox + ev.clientX - drag.x; st.y = drag.oy + ev.clientY - drag.y; paint(st, img);
    }
  }, { signal: st.abort.signal });
  const end = ev => {
    const was = ptrs.size;
    ptrs.delete(ev.pointerId);
    if (was === 1 && drag) {
      const dx = ev.clientX - drag.x, dy = ev.clientY - drag.y;
      if (st.zoom <= 1 && Math.abs(dx) > 50 && Math.abs(dx) > Math.abs(dy) * 1.5) go(st, dx < 0 ? 1 : -1);
    }
    drag = null; pinch0 = 0;
  };
  stage.addEventListener('pointerup', end, { signal: st.abort.signal });
  stage.addEventListener('pointercancel', ev => { ptrs.delete(ev.pointerId); drag = null; pinch0 = 0; }, { signal: st.abort.signal });
}

async function pdfStage(st, stage, a) {
  const f = document.createElement('iframe');
  f.className = 'att-frame';
  f.title = a.name || 'PDF';
  // the browser's own viewer: a PDF is not HTML, nothing of ours runs in it. A server copy comes with
  // `Content-Type: application/pdf` (sniffed from the bytes), nosniff and a CSP of its own. A LOCAL file is
  // a `blob:` frame in OUR origin: it is shown only if its bytes start like a PDF, and re-typed as one, so
  // a file labelled application/pdf that is really HTML is never navigated to.
  if (a.local) {
    let ok = false;
    try { ok = M.looksLikePdf(new Uint8Array(await a.file.slice(0, 1024).arrayBuffer())); } catch { ok = false; }
    if (!ok) { cardStage(stage, a, null, t('tab.chat.att.failed')); return; }
    const u = URL.createObjectURL(new Blob([a.file], { type: 'application/pdf' }));
    st.urls.push(u);
    f.src = u;
  } else f.src = srcOf(st, a, {});
  stage.append(f);
}

async function textStage(st, stage, a) {
  const pre = document.createElement('pre');
  pre.className = 'att-text';
  pre.tabIndex = 0;
  pre.textContent = t('tab.chat.att.loading');
  stage.append(pre);
  try {
    let blob;
    if (a.local) blob = a.file.slice(0, M.TEXT_PREVIEW_BYTES);
    else {
      const r = await fetch(M.urlOf(a, { disposition: 'inline' }), { credentials: 'same-origin',
        headers: { Range: `bytes=0-${M.TEXT_PREVIEW_BYTES - 1}` }, signal: st.abort.signal });
      if (!r.ok) throw new Error(String(r.status));
      blob = await r.blob();
    }
    const total = a.size || blob.size;
    const p = M.previewText(await blob.text(), total);
    pre.textContent = p.text;
    if (p.truncated) {
      const n = document.createElement('p');
      n.className = 'att-note';
      n.textContent = t('tab.chat.att.truncated', { size: fmtSize(M.TEXT_PREVIEW_BYTES) });
      stage.append(n);
    }
  } catch (e) {
    if (e.name === 'AbortError') return;
    pre.replaceWith(cardEl(a, null, t('tab.chat.att.failed')));
  }
}

function mediaStage(st, stage, a) {
  const m = document.createElement(M.kindOf(a) === 'video' ? 'video' : 'audio');
  m.controls = true; m.preload = 'metadata'; m.className = 'att-media';
  m.src = srcOf(st, a, {});
  m.setAttribute('aria-label', a.name || '');
  stage.append(m);
}

function cardEl(a, dl, msg) {
  const c = document.createElement('div');
  c.className = 'att-card';
  c.innerHTML = `${icon(KIND_ICON[M.kindOf(a)] || 'draft', { size: 48 })}<strong class="att-card-name"></strong>
    <span class="att-card-meta"></span><p class="att-card-msg"></p>`;
  c.querySelector('.att-card-name').textContent = a.name || '?';
  c.querySelector('.att-card-meta').textContent = [a.mime, a.size ? fmtSize(a.size) : ''].filter(Boolean).join(' · ');
  c.querySelector('.att-card-msg').textContent = msg || (M.isActive(a.mime) ? t('tab.chat.att.active_note') : '');
  if (dl) c.append(dl.cloneNode(true));
  return c;
}

function cardStage(stage, a, dl, msg) { stage.replaceChildren(cardEl(a, dl, msg)); }
