// SPDX-License-Identifier: MPL-2.0
/**
 * ERI Files page (files.html): the list, the search, the review queue and the deadlines of one space.
 * No dashboard shell. Every interpolation goes through escHtml; labels through t().
 */
import { applyStatic, t } from '../i18n.js';
import { escHtml, toast } from '../ui.js';
import * as M from './model.js';
import { mountBrowse } from './browse.js';
import { mountServer } from './server.js';
import { mountLinks, probe as probeLinks } from './share.js';
import { mountOrganisation, probe as probeOrganisation } from './organisation.js';
import { mountTidy } from './filing.js';
import { mountSharing } from './sharing.js';
import { mountAdmin, probe as probeAdmin } from './admin.js';
import { reprocessUrl } from './admin-model.js';
import { probe as probeFolderLinks } from './links.js';
import * as L from './links-model.js';
import * as SM from './sharing-model.js';

const main = document.getElementById('main');
const S = { spaces: [], space: '', section: 'archive', q: '', items: [], busy: false, browse: null, server: null, links: null, org: null, tidy: null, sharing: null, start: null, admin: null, adminOn: false, hostro: false, shareOn: false, orgOn: false, editOffice: false, linksOn: false, back: null };
const today = () => new Date().toISOString().slice(0, 10);

async function call(path, opts = {}) {
  const r = await fetch(path, { ...opts, headers: { ...(opts.body ? { 'Content-Type': 'application/json' } : {}), ...(opts.headers || {}) } });
  if (!r.ok) {
    let msg = `HTTP ${r.status}`;
    try { const j = await r.json(); msg = j?.error?.message || msg; } catch { /* not JSON */ }
    const e = new Error(msg); e.status = r.status; throw e;
  }
  return r.status === 204 ? null : r.json();
}

function shell() {
  main.innerHTML = `<div class="ef">
    <div class="ef-head"><h1>${escHtml(t('tab.files.title'))}</h1>
      <select id="ef-space" aria-label="${escHtml(t('tab.files.space'))}"></select>
      <div class="ef-tabs" id="ef-tabs"></div></div>
    <div class="ef-bar" id="ef-bar"></div>
    <div id="ef-body" aria-live="polite"></div>
    <p class="ef-note">${escHtml(t('tab.files.note'))}</p></div>`;
  const tabs = document.getElementById('ef-tabs');
  tabs.innerHTML = M.sectionsFor(S.hostro, S.shareOn, S.orgOn, S.orgOn, S.adminOn).map(id => `<button type="button" data-s="${escHtml(id)}" aria-pressed="${S.section === id}">${escHtml(t(`tab.files.${id}`))}</button>`).join('');
  tabs.onclick = e => { const b = e.target.closest('button[data-s]'); if (b) { S.section = b.dataset.s; S.back = null; shell(); fillSpaces(); load(); } };
}

/** "Open" on a shared entry: its space, and its folder as the place to start from. */
function openShared(space, start, from = null) {
  S.back = from ? { space: S.space, folder: from } : null;   // a linked folder remembers the project it was opened from
  S.space = space; S.start = start; S.section = 'browse';
  shell(); fillSpaces(); load();
}

/** "Back to project": the project folder a linked folder was opened from. */
function goBack() {
  const b = S.back;
  if (!b) return;
  S.back = null;
  S.space = b.space; S.start = b.folder; S.section = 'browse';
  shell(); fillSpaces(); load();
}

/** A folder-only grant has no space root to list: show the folders that were shared, each one opens as its own start. */
async function mountSharedRoots(body, sp) {
  const r = await fetch(SM.SHARED_URL).then(x => (x.ok ? x.json() : null), () => null);
  const roots = L.sharedFolders(SM.readShared(r), sp.name);
  if (!roots.length) return false;
  const h = L.isProjects(sp) ? `${t('tab.files.projects_shared')}: ${t('tab.files.projects_shared_note')}` : t('tab.files.sh_with_me');
  body.innerHTML = `<div class="ef-links"><p class="ef-meta">${escHtml(h)}</p><ul class="ef-links-list">${roots.map((x, i) => `<li class="ef-link"><button type="button" class="ef-link-open" data-r="${escHtml(String(i))}"><span class="ef-ico" aria-hidden="true">▸</span><span class="ef-name">${escHtml(x.name)}</span></button></li>`).join('')}</ul></div>`;
  body.onclick = e => { const b = e.target.closest('button[data-r]'); if (b) { const x = roots[+b.dataset.r]; openShared(sp.name, { id: x.item, name: x.name }); } };
  return true;
}

function fillSpaces() {
  const sel = document.getElementById('ef-space');
  if (!sel) return;
  sel.innerHTML = (S.linksOn ? L.orderSpaces(S.spaces) : S.spaces).map(s => `<option value="${escHtml(s.name)}"${s.name === S.space ? ' selected' : ''}>${escHtml(s.name)}</option>`).join('');
  sel.onchange = () => { S.space = sel.value; S.back = null; load(); };
}

function bar() {
  const el = document.getElementById('ef-bar');
  if (S.section !== 'archive') { el.innerHTML = ''; return; }
  el.innerHTML = `<input id="ef-q" type="search" value="${escHtml(S.q)}" placeholder="${escHtml(t('tab.files.search_ph'))}" aria-label="${escHtml(t('tab.files.search'))}">
    <button type="button" id="ef-go">${escHtml(t('tab.files.search'))}</button>`;
  const go = () => { S.q = document.getElementById('ef-q').value.trim(); load(); };
  document.getElementById('ef-go').onclick = go;
  document.getElementById('ef-q').onkeydown = e => { if (e.key === 'Enter') go(); };
}

function chip(status) {
  return status ? `<span class="ef-chip" data-status="${escHtml(status)}">${escHtml(t(`tab.files.status_${status}`, null, status))}</span>` : '';
}

function rowHtml(r, review, canWrite) {
  const meta = [r.type, r.correspondent, r.date, M.fmtSize(r.size)].filter(Boolean).map(escHtml).join(' · ');
  const tags = r.tags.map(x => `<span class="ef-chip">${escHtml(x)}</span>`).join(' ');
  const edit = review ? `<div class="ef-edit" data-id="${escHtml(r.id)}">
      <input data-f="doc_type" value="${escHtml(r.type)}" placeholder="${escHtml(t('tab.files.type'))}" aria-label="${escHtml(t('tab.files.type'))}">
      <input data-f="correspondent" value="${escHtml(r.correspondent)}" placeholder="${escHtml(t('tab.files.correspondent'))}" aria-label="${escHtml(t('tab.files.correspondent'))}">
      <button type="button" data-act="approve">${escHtml(t('tab.files.approve'))}</button></div>` : '';
  const reprocessHtml = canWrite ? `<div class="ef-acts"><button type="button" data-act="reprocess" data-id="${escHtml(r.id)}">${escHtml(t('tab.files.reprocess'))}</button></div>` : '';
  const statusHtml = chip(r.status);
  const tagsHtml = tags;
  const metaHtml = meta;
  const editHtml = edit;
  return `<li class="ef-row"><div class="ef-row-main"><span class="ef-name">${escHtml(r.title || r.name)}</span>${statusHtml} ${tagsHtml}</div>
    <div class="ef-path">${escHtml(r.path)}</div><div class="ef-meta">${metaHtml}</div>${editHtml}${reprocessHtml}</li>`;
}

function render() {
  const body = document.getElementById('ef-body');
  if (!body) return;
  if (S.section === 'deadlines') {
    const listHtml = S.items.map(d => `<li class="ef-row"><div class="ef-row-main">
          <span class="ef-due-${escHtml(M.dueClass(d.due, today()))}">${escHtml(d.due)}</span> <span class="ef-name">${escHtml(d.name || '')}</span>
          <span class="ef-chip">${escHtml(d.kind || '')}</span>
          <button type="button" data-done="${escHtml(String(d.id))}">${escHtml(t('tab.files.done'))}</button></div>
          <div class="ef-path">${escHtml(d.path || '')}</div></li>`).join('');
    body.innerHTML = S.items.length
      ? `<ul class="ef-list">${listHtml}</ul>`
      : `<div class="ef-empty">${escHtml(t('tab.files.empty_deadlines'))}</div>`;
    body.onclick = async e => {
      const b = e.target.closest('button[data-done]');
      if (!b) return;
      try { await call(M.url(S.space, `deadlines/${encodeURIComponent(b.dataset.done)}`), { method: 'PATCH', body: JSON.stringify({ done: true }) }); load(); } catch (x) { toast(x.message); }
    };
    return;
  }
  if (S.section === 'trash') {
    const listHtml = S.items.map(x => `<li class="ef-row"><div class="ef-row-main"><span class="ef-name">${escHtml(x.path)}</span>
          <span class="ef-meta">${escHtml(M.fmtSize(x.size))}</span>
          <button type="button" data-restore="${escHtml(String(x.id))}">${escHtml(t('tab.files.restore'))}</button></div></li>`).join('');
    body.innerHTML = S.items.length
      ? `<ul class="ef-list">${listHtml}</ul>`
      : `<div class="ef-empty">${escHtml(t('tab.files.empty_trash'))}</div>`;
    body.onclick = async e => {
      const b = e.target.closest('button[data-restore]');
      if (!b) return;
      try { await call(M.url(S.space, `trash/${encodeURIComponent(b.dataset.restore)}/restore`), { method: 'POST' }); toast(t('tab.files.restored')); load(); } catch (x) { toast(x.message); }
    };
    return;
  }
  const review = S.section === 'review';
  const rows = S.items.map(M.rowOf);
  const canWrite = S.spaces.find(x => x.name === S.space)?.writable === true;
  const rowsHtml = rows.map(r => rowHtml(r, review, canWrite)).join('');
  body.innerHTML = rows.length ? `<ul class="ef-list">${rowsHtml}</ul>`
    : `<div class="ef-empty">${escHtml(t(review ? 'tab.files.empty_review' : 'tab.files.empty'))}</div>`;
  body.onclick = async e => {
    const rp = e.target.closest('button[data-act="reprocess"]');
    if (rp) {
      rp.disabled = true;
      // 202 with no body: the document goes back to the start of the pipeline
      try {
        const r = await fetch(reprocessUrl(S.space, rp.dataset.id), { method: 'POST' });
        if (!r.ok) { rp.disabled = false; toast(t(r.status === 403 ? 'tab.files.denied' : 'tab.files.unavailable')); return; }
        toast(t('tab.files.reprocess_queued'));
      } catch { rp.disabled = false; toast(t('tab.files.unavailable')); }
      return;
    }
    const b = e.target.closest('button[data-act="approve"]');
    if (!b) return;
    const box = b.closest('.ef-edit');
    const row = rows.find(r => r.id === box.dataset.id);
    const after = {};
    box.querySelectorAll('input[data-f]').forEach(i => { after[i.dataset.f] = i.value; });
    const ch = M.changedFields({ doc_type: row.type, correspondent: row.correspondent }, after);
    try {
      // approving without a change confirms what the model said: same values, now `source=person`
      await call(M.url(S.space, `docs/${encodeURIComponent(box.dataset.id)}`), { method: 'PATCH', body: JSON.stringify(Object.keys(ch).length ? ch : { doc_type: row.type, correspondent: row.correspondent }) });
      toast(t('tab.files.saved'));
      load();
    } catch (x) { toast(x.message); }
  };
}

async function load() {
  if (!S.space) return;
  // leaving the browser (another section or space) stops its requests
  S.browse?.destroy(); S.browse = null;
  S.server?.destroy(); S.server = null;
  S.links?.destroy(); S.links = null;
  S.org?.destroy(); S.org = null;
  S.tidy?.destroy(); S.tidy = null;
  S.sharing?.destroy(); S.sharing = null;
  S.admin?.destroy(); S.admin = null;
  bar();
  const body = document.getElementById('ef-body');
  if (S.section === 'server') { body.onclick = null; body.innerHTML = ''; S.server = mountServer(body); return; }
  if (S.section === 'admin') { body.onclick = null; body.innerHTML = ''; S.admin = mountAdmin(body, S.spaces.find(x => x.name === S.space)); return; }
  if (S.section === 'tidy') { body.onclick = null; body.innerHTML = ''; S.tidy = mountTidy(body); return; }
  if (S.section === 'organisation') { body.onclick = null; body.innerHTML = ''; S.org = mountOrganisation(body, S.space); return; }
  if (S.section === 'shared') { body.onclick = null; body.innerHTML = ''; S.sharing = mountSharing(body, { spaces: S.spaces, onOpen: openShared }); return; }
  if (S.section === 'links') { body.onclick = null; body.innerHTML = ''; S.links = mountLinks(body); return; }
  if (S.section === 'browse') {
    body.onclick = null; body.innerHTML = '';
    // "Share with link" needs the server's switch and `manage` on the space (an editor would get 403, so it is not offered)
    const sp = S.spaces.find(x => x.name === S.space);
    const start = S.start; S.start = null;   // a shared place opens once; the next visit starts at the root
    if (!start && sp && L.folderOnly(sp) && await mountSharedRoots(body, sp)) return;
    const links = S.linksOn && sp ? { space: sp, spaces: S.spaces, open: openShared, back: S.back, onBack: goBack } : null;
    S.browse = mountBrowse(body, S.space, { start, links, canRestore: sp?.writable === true, people: sp?.manage === true, ownScope: sp?.scope || '', share: S.shareOn && sp?.manage === true, officeFor: (space, name) => M.editOffer(S.editOffice, S.spaces.find(x => x.name === space), name) });
    return;
  }
  body.innerHTML = `<div class="ef-empty">${escHtml(t('tab.files.loading'))}</div>`;
  try {
    if (S.section === 'deadlines') S.items = (await call(M.url(S.space, 'deadlines', { days: 90 }))).deadlines;
    else if (S.section === 'trash') S.items = (await call(M.url(S.space, 'trash'))).trash;
    else if (S.section === 'review') S.items = (await call(M.url(S.space, 'docs', { status: 'review', limit: 100 }))).items;
    else if (S.q) S.items = (await call(M.url(S.space, 'docs', { q: S.q, limit: 100 }))).items;
    else S.items = (await call(M.url(S.space, 'docs', { limit: 100 }))).items;
    render();
  } catch (x) {
    body.innerHTML = `<div class="ef-empty">${escHtml(x.status === 401 || x.status === 403 ? t('tab.files.denied') : t('tab.files.unavailable'))}</div>`;
  }
}

async function start() {
  applyStatic();
  // the Server section appears only where the owner's read-only helper answers (it says nothing without credentials)
  S.shareOn = await probeLinks();
  S.linksOn = await probeFolderLinks();
  S.orgOn = await probeOrganisation();
  S.adminOn = await probeAdmin();
  S.hostro = await fetch(`${M.HOSTRO}/health`).then(r => r.ok && r.headers.get('content-type')?.includes('text/plain'), () => false);
  shell();
  try {
    const sp = await call(`${M.BASE}/spaces`);
    S.spaces = sp.spaces;
    S.editOffice = sp.capabilities?.edit_office === true; // the server's editor is switched on
    S.space = S.spaces[0]?.name || '';
  } catch (x) {
    document.getElementById('ef-body').innerHTML = `<div class="ef-empty">${escHtml(x.status === 401 || x.status === 403 ? t('tab.files.denied') : t('tab.files.unavailable'))}</div>`;
    return;
  }
  if (!S.space) { document.getElementById('ef-body').innerHTML = `<div class="ef-empty">${escHtml(t('tab.files.no_space'))}</div>`; return; }
  fillSpaces();
  load();
}

start();
