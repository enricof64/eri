// SPDX-License-Identifier: MPL-2.0
/**
 * ERI Files page, "Browse" section (F2): instant filename search, a folder list that only draws the rows on
 * screen, thumbnails fetched a few at a time and dropped when you leave, and a Space-bar preview.
 *
 * Everything that waits on the network is cancellable: leaving a folder aborts its page, its thumbnails and
 * the preview; a newer keystroke aborts the search before it (and a late answer to an old one is ignored).
 * Every interpolation goes through escHtml; labels through t().
 */
import { t } from '../i18n.js';
import { escHtml, mdToHtml, toast } from '../ui.js';
import * as M from './model.js';
import { officeToHtml } from './office.js';
import * as P from './pdf.js';
import { openCreate } from './share.js';
import { openPeople } from './sharing.js';
import { openVersions } from './versions.js';
import { mountLinks } from './links.js';

export function mountBrowse(host, space, opts = {}) {
  const B = {
    stack: opts.start ? [{ id: opts.start.id, name: opts.start.name }] : [{ id: '', name: space }], items: [], next: null, loading: false, sel: -1,
    page: new AbortController(), find: null, findGate: M.makeGate(), pageGate: M.makeGate(), preview: null, dead: false,
    blobs: new Map(), // item id -> object URL of its thumbnail
    failed: new Set(), // item ids whose thumbnail request failed: not asked again
  };
  const thumbs = new M.FetchQueue(M.THUMB_CONCURRENCY, async (u, signal) => {
    const r = await fetch(u, { signal });
    return r.ok ? URL.createObjectURL(await r.blob()) : undefined;
  });
  // PDF thumbnails are made in the browser (vendored pdf.js), ONE at a time: each downloads the file
  const pdfThumbs = new M.FetchQueue(1, (u, signal) => P.pdfThumb(u, signal, M.THUMB_EDGE));

  host.innerHTML = `<div class="ef-browse">
    <div class="ef-find"><input id="ef-find" type="search" autocomplete="off" placeholder="${escHtml(t('tab.files.find_ph'))}" aria-label="${escHtml(t('tab.files.find'))}">
      ${opts.share ? `<button type="button" id="ef-share" title="${escHtml(t('tab.files.link_share_hint'))}">${escHtml(t('tab.files.link_share'))}</button>` : ''}
      ${opts.people ? `<button type="button" id="ef-people" title="${escHtml(t('tab.files.sh_people_hint'))}">${escHtml(t('tab.files.sh_people'))}</button>` : ''}
      <button type="button" id="ef-versions" title="${escHtml(t('tab.files.ver_hint'))}">${escHtml(t('tab.files.ver_button'))}</button></div>
    ${opts.links ? '<div class="ef-fav" id="ef-fav" role="region" aria-label="' + escHtml(t('tab.files.fav_title')) + '"></div><div class="ef-links" id="ef-links" role="region" aria-label="' + escHtml(t('tab.files.ln_title')) + '"></div>' : ''}
    <nav class="ef-crumbs" id="ef-crumbs" aria-label="${escHtml(t('tab.files.path'))}"></nav>
    <div class="ef-scroll" id="ef-scroll" tabindex="0" role="listbox" aria-label="${escHtml(t('tab.files.browse'))}">
      <div class="ef-spacer" id="ef-spacer"></div></div>
    <div class="ef-found" id="ef-found" hidden></div>
    <div class="ef-pv" id="ef-pv" role="dialog" aria-modal="true" aria-label="${escHtml(t('tab.files.preview'))}" hidden></div></div>`;
  const $ = id => host.querySelector(`#${id}`);
  const scroll = $('ef-scroll'), spacer = $('ef-spacer'), crumbs = $('ef-crumbs'), found = $('ef-found'), pv = $('ef-pv');

  const cur = () => B.stack[B.stack.length - 1];

  function drawCrumbs() {
    crumbs.innerHTML = B.stack.map((c, i) => `<button type="button" data-i="${escHtml(String(i))}"${i === B.stack.length - 1 ? ' aria-current="page"' : ''}>${escHtml(c.name)}</button>`).join('<span aria-hidden="true">/</span>');
  }

  // ---- the list: only the rows near the viewport exist in the DOM ----
  function rowHtml(it, i) {
    const k = it.is_dir ? 'dir' : M.previewKind(it.name);
    const leadHtml = k === 'image' || (k === 'pdf' && it.size <= P.THUMB_MAX_BYTES)
      ? `<span class="ef-ico"><img alt="" data-kind="${escHtml(k)}" data-thumb="${escHtml(it.id)}" ${B.blobs.has(it.id) ? `src="${escHtml(B.blobs.get(it.id))}"` : ''}></span>`
      : `<span class="ef-ico ef-ico-${escHtml(k)}" aria-hidden="true">${escHtml(it.is_dir ? '▸' : '·')}</span>`;
    return `<div class="ef-vrow" role="option" aria-selected="${escHtml(String(i === B.sel))}" data-i="${escHtml(String(i))}" style="top:${escHtml(String(i * M.ROW_H))}px;height:${escHtml(String(M.ROW_H))}px">
      ${leadHtml}<span class="ef-name">${escHtml(it.name)}</span><span class="ef-meta">${escHtml(it.is_dir ? '' : M.fmtSize(it.size))}</span></div>`;
  }
  let drawn = new Set();
  function draw() {
    if (B.dead) return;
    const w = M.windowRange({ scrollTop: scroll.scrollTop, viewport: scroll.clientHeight || 480, count: B.items.length });
    spacer.style.height = `${w.total}px`;
    const want = new Set();
    let html = '';
    for (let i = w.start; i < w.end; i++) { want.add(B.items[i].id); html += rowHtml(B.items[i], i); }
    // rows that left the window: their thumbnail requests stop (a queued one never starts)
    for (const id of drawn) if (!want.has(id)) { thumbs.cancel(id); pdfThumbs.cancel(id); }
    drawn = want;
    spacer.innerHTML = html;
    for (const img of spacer.querySelectorAll('img[data-thumb]')) {
      const id = img.dataset.thumb;
      if (!M.thumbWanted(id, B.blobs, B.failed)) continue;
      const q = img.dataset.kind === 'pdf' ? pdfThumbs : thumbs;
      q.enqueue(id, img.dataset.kind === 'pdf' ? M.contentUrl(space, id) : M.thumbUrl(space, id)).then(u => {
        if (!u) { if (!B.dead && drawn.has(id)) B.failed.add(id); return; }   // still on screen and nothing came back: a failure, not a cancel
        if (B.dead) { URL.revokeObjectURL(u); return; }
        B.blobs.set(id, u);
        const el = spacer.querySelector(`img[data-thumb="${CSS.escape(id)}"]`);
        if (el) el.src = u;
      });
    }
    if (B.next && !B.loading && w.end >= B.items.length - 40) loadPage();
  }

  async function loadPage(first = false) {
    if (B.loading || B.dead) return;
    B.loading = true;
    const id = B.pageGate.next();
    const ctrl = B.page;
    try {
      const after = first ? '' : B.next || '';
      const r = await fetch(M.treeUrl(space, cur().id, after, M.PAGE_SIZE), { signal: ctrl.signal });
      if (!r.ok) throw new Error(`HTTP ${r.status}`);
      const j = await r.json();
      if (!B.pageGate.current(id)) return;
      B.items = first ? j.items : B.items.concat(j.items);
      B.next = j.next;
    } catch (e) {
      if (e.name !== 'AbortError') { if (!B.dead) toast(e.message); }
    } finally {
      if (B.pageGate.current(id)) B.loading = false;
    }
    draw();
    if (!B.items.length && !B.next) spacer.innerHTML = `<div class="ef-empty">${escHtml(t('tab.files.empty_dir'))}</div>`;
  }

  function go(stack) {
    // leaving a folder stops everything it was waiting for
    B.page.abort(); thumbs.cancelAll(); pdfThumbs.cancelAll(); B.pageGate.bump(); closePreview();
    B.page = new AbortController();
    B.loading = false; B.stack = stack; B.items = []; B.next = null; B.sel = -1; drawn = new Set();
    for (const u of B.blobs.values()) URL.revokeObjectURL(u);
    B.blobs.clear();
    scroll.scrollTop = 0;
    drawCrumbs();
    loadPage(true);
    linksUi?.refresh();
  }

  // ---- preview ----
  async function openPreview(it, sp = space) {
    closePreview();
    const ctrl = new AbortController();
    B.preview = ctrl;
    pv.hidden = false;
    const offer = opts.officeFor ? opts.officeFor(sp, it.name) : null;
    pv.innerHTML = `<div class="ef-pv-head"><span class="ef-name">${escHtml(it.name)}</span>
      ${offer ? `<button type="button" data-edit>${escHtml(t(offer === 'edit' ? 'tab.files.office_edit' : 'tab.files.office_view'))}</button>` : ''}
      <a href="${escHtml(M.contentUrl(sp, it.id))}" download="${escHtml(it.name)}">${escHtml(t('tab.files.download'))}</a>
      <button type="button" data-close>${escHtml(t('tab.files.close'))}</button></div>
      <div class="ef-pv-body" id="ef-pv-body">${escHtml(t('tab.files.loading'))}</div>`;
    pv.querySelector('[data-close]').focus();
    pv.querySelector('[data-edit]')?.addEventListener('click', ev => openEditor(sp, it, offer === 'edit' ? 'edit' : 'view', ev.currentTarget));
    const body = pv.querySelector('#ef-pv-body');
    try {
      if (M.previewKind(it.name) === 'pdf') { await showPdf(body, M.contentUrl(sp, it.id), ctrl); return; }
      const r = await fetch(M.previewUrl(sp, it.id), { signal: ctrl.signal });
      if (!r.ok) {
        const code = (await r.json().catch(() => ({})))?.error?.code;
        body.textContent = t(code === 'too_large' ? 'tab.files.preview_big' : 'tab.files.preview_none');
        return;
      }
      const kind = r.headers.get('X-Preview-Kind');
      if (kind === 'office') {
        // the server sends structure and text only; every piece of it goes through escHtml in officeToHtml
        const docHtml = officeToHtml(await r.json(), t);
        body.innerHTML = `<div class="ef-doc">${docHtml}</div>`;
      } else if (kind === 'image') {
        const u = URL.createObjectURL(await r.blob());
        body.innerHTML = `<img class="ef-pv-img" alt="${escHtml(it.name)}">`;
        body.querySelector('img').src = u;
        ctrl.signal.addEventListener('abort', () => URL.revokeObjectURL(u));
      } else {
        const text = await r.text();
        const noteHtml = r.headers.get('X-Preview-Truncated') === '1' ? `<p class="ef-note">${escHtml(t('tab.files.preview_cut', { kb: 64 }))}</p>` : '';
        // Markdown goes through the dashboard's escaping renderer; text is a text node, never markup
        const mdHtml = kind === 'markdown' ? mdToHtml(text) : '';
        if (kind === 'markdown') body.innerHTML = `<div class="ef-md">${mdHtml}</div>${noteHtml}`;
        else { const pre = document.createElement('pre'); pre.textContent = text; body.replaceChildren(pre); body.insertAdjacentHTML('beforeend', noteHtml); }
      }
    } catch (e) { if (e.name !== 'AbortError') body.textContent = t('tab.files.unavailable'); }
  }
  /** Asks for an edit session and sends the person to the editor in a new tab. The token goes in a POST form, never in a link. */
  async function openEditor(sp, it, mode, btn) {
    btn.disabled = true;
    try {
      const r = await fetch(M.editSessionUrl(sp, it.id), { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ mode }) });
      if (!r.ok) { toast(t(M.editErrorKey(r.status))); return; }
      const target = M.editorTarget(await r.json());
      if (!target) { toast(t('tab.files.office_err_unavailable')); return; }
      const f = document.createElement('form');
      f.method = target.method; f.action = target.action; f.target = '_blank'; f.rel = 'noopener noreferrer'; f.hidden = true;
      for (const [k, v] of Object.entries(target.fields)) { const i = document.createElement('input'); i.type = 'hidden'; i.name = k; i.value = v; f.appendChild(i); }
      document.body.appendChild(f); f.submit(); f.remove();
    } catch { toast(t('tab.files.office_err_generic')); } finally { btn.disabled = false; }
  }
  /** PDF: page 1 first, previous/next page (buttons and PageUp/PageDown), drawn on a canvas by pdf.js. */
  async function showPdf(body, url, ctrl) {
    const o = await P.openPdf(url, { signal: ctrl.signal });
    if (ctrl.signal.aborted) return;
    if (!o.doc) { body.textContent = t('tab.files.preview_pdf_big'); return; }
    const { doc } = o;
    let n = 1, task = null;
    ctrl.signal.addEventListener('abort', () => { task?.cancel(); doc.loadingTask.destroy().catch(() => {}); });
    body.innerHTML = `<div class="ef-pdfbar"><button type="button" data-pg="-1">${escHtml(t('tab.files.pdf_prev'))}</button>
      <span class="ef-pdfpg"></span><button type="button" data-pg="1">${escHtml(t('tab.files.pdf_next'))}</button></div>
      <canvas class="ef-pdfcv" aria-label="${escHtml(t('tab.files.preview'))}"></canvas>`;
    const cv = body.querySelector('canvas'), label = body.querySelector('.ef-pdfpg');
    const show = async () => {
      task?.cancel();
      label.textContent = t('tab.files.pdf_page', { n, total: doc.numPages });
      try {
        task = await P.drawPage(doc, n, cv, Math.min(body.clientWidth || 800, 1600));
        await task.promise;
      } catch (e) { if (!ctrl.signal.aborted && e?.name !== 'RenderingCancelledException') body.textContent = t('tab.files.pdf_failed'); }
    };
    const go = d => { const m = Math.min(doc.numPages, Math.max(1, n + d)); if (m !== n) { n = m; show(); } };
    body.addEventListener('click', ev => { const d = ev.target.closest?.('[data-pg]')?.dataset.pg; if (d) go(Number(d)); }, { signal: ctrl.signal });
    pv.addEventListener('keydown', ev => {
      if (ev.key === 'PageDown' || ev.key === 'ArrowRight') { go(1); ev.preventDefault(); }
      if (ev.key === 'PageUp' || ev.key === 'ArrowLeft') { go(-1); ev.preventDefault(); }
    }, { signal: ctrl.signal });
    show();
  }
  function closePreview() { B.preview?.abort(); B.preview = null; pv.hidden = true; pv.innerHTML = ''; }

  // ---- instant search by name ----
  let timer = 0;
  function onFind(ev) {
    clearTimeout(timer);
    const q = ev.target.value.trim();
    B.find?.abort();
    B.findGate.bump();
    if (!q) { found.hidden = true; scroll.hidden = false; crumbs.hidden = false; return; }
    timer = setTimeout(async () => {
      const ctrl = new AbortController();
      B.find = ctrl;
      const mine = B.findGate.next();
      try {
        const r = await fetch(M.searchUrl(q, { limit: 50 }), { signal: ctrl.signal });
        if (!r.ok) throw new Error(`HTTP ${r.status}`);
        const items = (await r.json()).items || [];
        if (!B.findGate.current(mine) || B.dead) return; // a newer keystroke has the floor
        scroll.hidden = true; crumbs.hidden = true; found.hidden = false;
        found.innerHTML = items.length
          ? items.map((it, i) => `<button type="button" class="ef-hit" data-h="${escHtml(String(i))}"><span class="ef-name">${escHtml(it.name)}</span><span class="ef-path">${escHtml(`${it.space || ''}/${it.path || ''}`)}</span></button>`).join('')
          : `<div class="ef-empty">${escHtml(t('tab.files.find_none'))}</div>`;
        found.onclick = e => {
          const b = e.target.closest('button[data-h]');
          if (!b) return;
          const it = items[+b.dataset.h];
          if (it.is_dir) return;
          openPreview({ id: it.id, name: it.name }, it.space || space);
        };
      } catch (e) { if (e.name !== 'AbortError' && !B.dead) toast(e.message); }
    }, 120);
  }

  // ---- wiring ----
  $('ef-find').addEventListener('input', onFind);
  // "Share with link": the selected row, else the open folder. Offered only to a person who manages this space (the server decides anyway).
  $('ef-share')?.addEventListener('click', () => {
    const it = B.items[B.sel];
    const target = it ? { id: it.id, name: it.name } : B.stack.length > 1 ? { id: cur().id, name: cur().name } : null;
    if (!target) { toast(t('tab.files.link_pick')); return; }
    openCreate(space, [target]);
  });
  // "Share with people": the selected file or folder, else the open folder, else the whole space. Offered only to the owner of the space (the server decides anyway).
  $('ef-people')?.addEventListener('click', () => {
    const it = B.items[B.sel];
    const target = it ? { id: it.id, name: it.name, kind: it.is_dir ? 'folder' : 'file' } : B.stack.length > 1 ? { id: cur().id, name: cur().name, kind: 'folder' } : { id: '', name: space, kind: 'space' };
    openPeople(space, target, { ownScope: opts.ownScope || '' });
  });
  // "Versions": the selected file's older contents (and, for a person who can write, a restore).
  $('ef-versions')?.addEventListener('click', () => {
    const it = B.items[B.sel];
    if (!it || it.is_dir) { toast(t('tab.files.ver_pick')); return; }
    openVersions(space, { id: it.id, name: it.name }, { canRestore: opts.canRestore === true, onDone: () => go(B.stack) });
  });
  crumbs.addEventListener('click', e => { const b = e.target.closest('button[data-i]'); if (b) go(B.stack.slice(0, +b.dataset.i + 1)); });
  scroll.addEventListener('scroll', () => requestAnimationFrame(draw), { passive: true });
  scroll.addEventListener('click', e => {
    const row = e.target.closest('.ef-vrow');
    if (!row) return;
    B.sel = +row.dataset.i;
    const it = B.items[B.sel];
    if (it?.is_dir) go(B.stack.concat([{ id: it.id, name: it.name }]));
    else draw();
  });
  scroll.addEventListener('dblclick', e => {
    const row = e.target.closest('.ef-vrow');
    const it = row && B.items[+row.dataset.i];
    if (it && !it.is_dir) openPreview(it);
  });
  scroll.addEventListener('keydown', e => {
    const it = B.items[B.sel];
    if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
      e.preventDefault();
      B.sel = Math.max(0, Math.min(B.items.length - 1, B.sel + (e.key === 'ArrowDown' ? 1 : -1)));
      const top = B.sel * M.ROW_H;
      if (top < scroll.scrollTop) scroll.scrollTop = top;
      else if (top + M.ROW_H > scroll.scrollTop + scroll.clientHeight) scroll.scrollTop = top + M.ROW_H - scroll.clientHeight;
      draw();
    } else if (e.key === ' ' && it && !it.is_dir) { e.preventDefault(); openPreview(it); }
    else if (e.key === 'Enter' && it?.is_dir) go(B.stack.concat([{ id: it.id, name: it.name }]));
    else if (e.key === 'Backspace' && B.stack.length > 1) go(B.stack.slice(0, -1));
  });
  pv.addEventListener('click', e => { if (e.target.closest('[data-close]')) { closePreview(); scroll.focus(); } });
  pv.addEventListener('keydown', e => { if (e.key === 'Escape' || e.key === ' ' && e.target.tagName !== 'A') { e.preventDefault(); closePreview(); scroll.focus(); } });

  // folder links and favourites (SPEC 1012): only where the server's switch is on (the page probed it)
  const linksUi = opts.links ? mountLinks(host, { space: opts.links.space, spaces: opts.links.spaces, cur, open: opts.links.open, back: opts.links.back, onBack: opts.links.onBack }) : null;
  drawCrumbs();
  loadPage(true);
  return {
    destroy() {
      linksUi?.destroy();
      B.dead = true; clearTimeout(timer);
      B.page.abort(); B.find?.abort(); closePreview(); thumbs.cancelAll(); pdfThumbs.cancelAll();
      for (const u of B.blobs.values()) URL.revokeObjectURL(u);
      B.blobs.clear();
    },
  };
}
