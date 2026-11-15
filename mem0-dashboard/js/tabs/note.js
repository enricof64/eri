/**
 * Tab Note — ERI's own notes (SPEC §214): the same notes ERI Note syncs, which
 * live in the person's Nextcloud Notes and reach the web through brain-assist
 * (`/assist/v1/notes`, SPEC §24.2). NOT the wiki (that is SiYuan, tab Wiki).
 *
 * Write rules are the app's (SPEC §24.3), so a note edited on the phone is never
 * clobbered: every save is `PUT` with the etag the edit started from; a 412
 * is read again from the server — same text = adopt it, otherwise the server's
 * version stays and the person's text becomes a new «(conflitto …)» note.
 * Delete re-reads the note first and refuses if it changed. `modified` is never
 * sent (the server stamps the write).
 *
 * Notes belong to the signed-in person (their own Nextcloud connector), so the
 * header's user switch is hidden here (shell-model OWN_IDENTITY_TABS) and no
 * space header is sent. Search filters the loaded list: the server has no notes
 * search.
 */
import { assist } from '../chat/client.js';
import { renderMarkdown } from '../chat/markdown.js';
import { errMessage } from '../api.js';
import { escHtml, toast, spinner, icon } from '../ui.js';
import * as NM from './note-model.js';
import { t, d } from '../i18n.js';

const OPT = { space: false };
const msg = e => (e && e.code ? errMessage(e) : (e && e.message) || String(e));

let root;
let notes = [];
let status = null;
let selId = null;
let mode = 'view';        // 'view' | 'edit' | 'new'
let query = '';
let busy = false;

const byId = id => notes.find(n => String(n.id) === String(id));
const sel = () => byId(selId);

export async function init(el) {
  root = el;
  notes = []; status = null; selId = null; mode = 'view'; query = ''; busy = false;
  el.innerHTML = `<div class="empty">${spinner()}</div>`;
  el.onclick = handleClick;
  el.oninput = e => { if (e.target.id === 'nt-q') { query = e.target.value; renderList(); } };
  el.onkeydown = e => {
    if ((e.metaKey || e.ctrlKey) && e.key === 'Enter' && e.target.id === 'nt-text') { e.preventDefault(); save(); }
  };
  try {
    status = await assist('/v1/notes/status', OPT);
    if (status?.configured) notes = NM.sortNotes((await assist('/v1/notes', OPT))?.notes || []);
  } catch (e) {
    el.innerHTML = `<div class="empty">${escHtml(t('tab.note.load_error', { message: msg(e) }))}</div>`;
    return;
  }
  render();
}

/** Open the composer (the home page's «Nota»). */
export function openComposer() {
  if (!root || !status?.configured) return;
  selId = null; mode = 'new';
  render();
}

function render() {
  const why = NM.statusReason(status);
  if (why) {
    root.innerHTML = `<div class="empty">${escHtml(t(`tab.note.${why}`))}</div>`;
    return;
  }
  root.innerHTML = `
    <section class="nt-page${selId || mode === 'new' ? ' nt-open' : ''}" aria-label="${escHtml(t('tab.note.region'))}">
      <div class="nt-side">
        <div class="nt-tools">
          <label class="visually-hidden" for="nt-q">${escHtml(t('tab.note.search_label'))}</label>
          <input id="nt-q" type="search" autocomplete="off" placeholder="${escHtml(t('tab.note.search'))}" value="${escHtml(query)}">
          <button type="button" class="btn btn--primary" data-act="new">${icon('edit_note', { size: 16 })}${escHtml(t('tab.note.new'))}</button>
        </div>
        <div id="nt-list"></div>
      </div>
      <article class="nt-pane" id="nt-pane"></article>
    </section>`;
  renderList();
  renderPane();
}

function monthLabel(g) { return d(new Date(g.year, g.month, 1), { month: 'long', year: 'numeric' }); }

function rowsHtml(g) {
  return g.notes.map(n => `
        <button type="button" class="nt-row${String(n.id) === String(selId) ? ' active' : ''}" data-act="open" data-id="${escHtml(String(n.id))}">
          <span class="nt-row-title">${n.favorite ? '★ ' : ''}${escHtml(NM.noteTitle(n, t('tab.note.untitled')))}</span>
          <span class="nt-row-meta">${escHtml(d(new Date(n.modified * 1000), { dateStyle: 'short' }))}${n.category ? ' · ' + escHtml(n.category) : ''}</span>
          <span class="nt-row-snip">${escHtml(NM.snippet(n))}</span>
        </button>`).join('');
}

function renderList() {
  const el = root.querySelector('#nt-list');
  if (!el) return;
  const shown = NM.filterNotes(notes, query);
  if (!shown.length) {
    el.innerHTML = `<div class="empty">${escHtml(t(query.trim() ? 'tab.note.empty_search' : 'tab.note.empty'))}</div>`;
    return;
  }
  el.innerHTML = NM.groupNotes(shown).map(g => {
    const groupHtml = rowsHtml(g);
    return `
    <div class="nt-group">
      <div class="nt-group-head">${escHtml(g.kind === 'week' ? t('tab.note.group_week') : monthLabel(g))}</div>
      ${groupHtml}
    </div>`;
  }).join('');
}

function renderPane() {
  const el = root.querySelector('#nt-pane');
  if (!el) return;
  const backHtml = `<button type="button" class="btn nt-back" data-act="back">${icon('arrow_back', { size: 16 })}${escHtml(t('tab.note.back'))}</button>`;
  if (mode === 'new' || mode === 'edit') {
    const n = mode === 'edit' ? sel() : null;
    el.innerHTML = `
      <div class="nt-head">${backHtml}</div>
      <label class="visually-hidden" for="nt-text">${escHtml(t('tab.note.text_label'))}</label>
      <textarea id="nt-text" class="nt-text" placeholder="${escHtml(t('tab.note.placeholder'))}">${escHtml(n ? n.content : '')}</textarea>
      <div class="nt-actions">
        <button type="button" class="btn" data-act="cancel">${escHtml(t('common.cancel'))}</button>
        <button type="button" class="btn btn--primary" data-act="save" id="nt-save">${escHtml(t('common.save'))}</button>
      </div>`;
    el.querySelector('#nt-text').focus();
    return;
  }
  const n = sel();
  if (!n) { el.innerHTML = `<div class="empty nt-none">${escHtml(t('tab.note.pick'))}</div>`; return; }
  const { md, images } = NM.extractImages(n.content);
  let bodyHtml = renderMarkdown(md);
  images.forEach((im, i) => {
    bodyHtml = bodyHtml.replace(`{{NOTE-IMG-${i}}}`,
      `<img class="nt-img" loading="lazy" alt="${escHtml(im.alt)}" src="${escHtml(NM.attachmentUrl(n.id, im.path))}">`);
  });
  const can = NM.canEdit(n);
  const actionsHtml = can ? `<span class="nt-head-actions">
        <button type="button" class="btn" data-act="edit">${escHtml(t('tab.note.edit'))}</button>
        <button type="button" class="btn nt-del" data-act="delete">${escHtml(t('tab.note.delete'))}</button></span>` : '';
  el.innerHTML = `
    <div class="nt-head">${backHtml}
      <span class="nt-meta">${escHtml(d(new Date(n.modified * 1000)))}${n.category ? ' · ' + escHtml(n.category) : ''}${can ? '' : ' · ' + escHtml(t('tab.note.readonly'))}</span>
      ${actionsHtml}
    </div>
    <div class="chat-md nt-md">${bodyHtml}</div>`;
}

async function handleClick(e) {
  const b = e.target.closest('[data-act]');
  if (!b || busy) return;
  const act = b.dataset.act;
  if (act === 'open') return open(b.dataset.id);
  if (act === 'new') { selId = null; mode = 'new'; return render(); }
  if (act === 'back' || act === 'cancel') {
    if (act === 'cancel' && mode === 'edit') { mode = 'view'; return renderPane(); }
    selId = null; mode = 'view'; return render();
  }
  if (act === 'edit') { await refreshSel(); mode = 'edit'; return renderPane(); }
  if (act === 'save') return save();
  if (act === 'delete') return remove();
}

/** The note as the server has it now (its etag is what an edit must start from). */
async function fetchOne(id) {
  return assist(`/v1/notes/${encodeURIComponent(String(id))}`, OPT);
}
function put(n) {
  const i = notes.findIndex(x => String(x.id) === String(n.id));
  if (i >= 0) notes[i] = n; else notes.push(n);
  notes = NM.sortNotes(notes);
}
async function refreshSel() {
  try { const n = await fetchOne(selId); if (n) put(n); } catch { /* the loaded copy will do; a stale etag ends in a 412, handled */ }
}

async function open(id) {
  selId = id; mode = 'view';
  render();
  await refreshSel();
  if (String(selId) === String(id) && mode === 'view') { renderList(); renderPane(); }
}

async function save() {
  const text = root.querySelector('#nt-text')?.value ?? '';
  if (!NM.hasText(text)) return;
  const creating = mode === 'new';
  busy = true;
  root.querySelector('#nt-save')?.setAttribute('disabled', '');
  try {
    if (creating) {
      const n = await assist('/v1/notes', { ...OPT, body: NM.createBody(text) });
      put(n); selId = n.id; mode = 'view';
      toast(t('tab.note.created'));
    } else {
      await saveEdit(sel(), text);
    }
  } catch (e) {
    toast(t('tab.note.save_error', { message: msg(e) }));
    root.querySelector('#nt-save')?.removeAttribute('disabled');
    busy = false;
    return;
  }
  busy = false;
  render();
}

/** An edit: PUT with the etag it started from; 412 and 404 follow the app's rules (SPEC §24.3). */
async function saveEdit(cur, text, retried = false) {
  const base = cur.content;
  try {
    const n = await assist(`/v1/notes/${encodeURIComponent(String(cur.id))}`,
      { ...OPT, method: 'PUT', body: NM.updateBody(text, cur.etag) });
    put(n); mode = 'view';
    toast(t('tab.note.saved'));
  } catch (e) {
    if (e.status === 404) {   // deleted elsewhere while edited here: the text is created again
      notes = notes.filter(n => String(n.id) !== String(cur.id));
      const n = await assist('/v1/notes', { ...OPT, body: NM.createBody(text) });
      put(n); selId = n.id; mode = 'view';
      toast(t('tab.note.restored'));
      return;
    }
    if (e.status !== 412) throw e;
    const server = await fetchOne(cur.id);
    const r = NM.resolveConflict(text, base, server);
    put(r.note);
    if (r.action === 'adopt') { mode = 'view'; toast(t('tab.note.saved')); return; }
    if (r.action === 'retry' && !retried) return saveEdit({ ...r.note, content: base }, text, true);
    mode = 'view';
    const when = d(new Date(), { day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit' });
    const copy = await assist('/v1/notes', { ...OPT,
      body: NM.createBody(NM.conflictCopy(text, t('tab.note.conflict_suffix', { when }))) });
    put(copy); selId = copy.id;
    toast(t('tab.note.conflict_kept'));
  }
}

async function remove() {
  const cur = sel();
  if (!cur || !window.confirm(t('tab.note.delete_confirm', { title: NM.noteTitle(cur, t('tab.note.untitled')) }))) return;
  busy = true;
  try {
    const fresh = await fetchOne(cur.id);
    if (fresh.etag !== cur.etag) {   // changed elsewhere since it was loaded: show it, do not delete
      put(fresh); toast(t('tab.note.changed_elsewhere')); busy = false; return render();
    }
    await assist(`/v1/notes/${encodeURIComponent(String(cur.id))}`, { ...OPT, method: 'DELETE' });
    notes = notes.filter(n => String(n.id) !== String(cur.id));
    selId = null; mode = 'view';
    toast(t('tab.note.deleted'));
  } catch (e) {
    toast(t('tab.note.save_error', { message: msg(e) }));
  }
  busy = false;
  render();
}
