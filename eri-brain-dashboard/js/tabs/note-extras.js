// SPDX-License-Identifier: MPL-2.0
/**
 * Tab Note, the other half: the trash (restore, delete for good, empty), notes shared with me (read only), the export and import of a
 * vault as a .zip, and the sharing of one note. Everything is brain-assist's `/v1/notes/*` (SPEC §74, §784.2b, §1001); this file draws
 * it and the pure rules are in note-extras-model.js. It is drawn into the pane of tab Note and never writes the list itself:
 * `ctx.reload()` asks the tab to read the notes again after a restore or an import.
 */
import { assist } from '../chat/client.js';
import { renderMarkdown } from '../chat/markdown.js';
import { errMessage } from '../api.js';
import { escHtml, toast, spinner, icon } from '../ui.js';
import { t, d } from '../i18n.js';
import * as X from './note-extras-model.js';

const OPT = { space: false };
const msg = e => (e && e.code ? errMessage(e) : (e && e.message) || String(e));
const note = text => '<p class="nx-note">' + escHtml(text) + '</p>';
const btn = (act, label, extra = '', cls = 'btn') => '<button type="button" class="' + cls + '" data-nx="' + act + '"' + extra + '>' + escHtml(label) + '</button>';
const idAttr = id => ' data-id="' + escHtml(id) + '"';
const TABS = ['trash', 'shared', 'vault'];
let tab = 'trash';

/** Draws the three parts into the pane. `ctx`: `{status, reload}`. */
export function mountExtras(pane, ctx) {
  pane.innerHTML = '<div class="nt-head"><button type="button" class="btn nt-back" data-act="back">' + icon('arrow_back', { size: 16 }) + escHtml(t('tab.note.back')) + '</button>'
    + '<div class="nx-tabs" role="tablist" aria-label="' + escHtml(t('tab.note.extras.aria')) + '">'
    + TABS.map(id => '<button type="button" role="tab" class="btn' + (tab === id ? ' btn--primary' : '') + '" data-nx="tab" data-tab="' + id + '" aria-selected="' + (tab === id) + '">'
      + escHtml(t(`tab.note.extras.tab.${id}`)) + '</button>').join('') + '</div></div>'
    + '<div id="nx-body" aria-live="polite"></div>';
  const body = pane.querySelector('#nx-body');
  pane.onclick = ev => {
    const b = ev.target.closest('[data-nx]');
    if (!b || !pane.contains(b)) return;
    if (b.dataset.nx === 'tab') { tab = b.dataset.tab; mountExtras(pane, ctx); }
  };
  if (tab === 'trash') return trashView(body, ctx);
  if (tab === 'shared') return sharedView(body);
  return vaultView(body, ctx);
}

// ── the trash ───────────────────────────────────────────────────────────────────────────
async function trashView(body, ctx) {
  body.innerHTML = spinner();
  let v;
  try { v = X.normalizeTrash(await assist('/v1/notes/trash', OPT)); } catch (e) { body.innerHTML = note(t('tab.note.extras.error', { message: msg(e) })); return; }
  if (!v.available) { body.innerHTML = note(t('tab.note.extras.trash.unavailable')); return; }
  const rows = v.items.map(i => {
    const left = X.daysLeft(i.purgeAfter);
    const meta = [i.category, i.deletedAt ? d(new Date(i.deletedAt * 1000), { dateStyle: 'short' }) : '', left == null ? '' : t('tab.note.extras.trash.left', { n: left }), X.sizeText(i.size)].filter(Boolean).join(' · ');
    return '<div class="nx-row"><div class="nx-row-main"><div class="nx-row-title">' + escHtml(i.title || t('tab.note.untitled')) + '</div><div class="nx-row-meta">' + escHtml(meta) + '</div></div>'
      + '<div class="nx-row-actions">' + btn('restore', t('tab.note.extras.trash.restore'), idAttr(i.id)) + btn('purge', t('tab.note.extras.trash.purge'), idAttr(i.id)) + '</div></div>';
  }).join('');
  body.innerHTML = note(t('tab.note.extras.trash.intro', { days: v.days }))
    + (v.items.length ? '<div class="nx-list">' + rows + '</div><div class="nx-bar">' + btn('empty', t('tab.note.extras.trash.empty_all')) + '</div>'
      : '<div class="empty">' + escHtml(t('tab.note.extras.trash.empty')) + '</div>');
  body.onclick = async ev => {
    const b = ev.target.closest('[data-nx]');
    if (!b) return;
    const act = b.dataset.nx, id = b.dataset.id;
    try {
      if (act === 'restore') { await assist(`/v1/notes/trash/${encodeURIComponent(id)}/restore`, { ...OPT, method: 'POST' }); toast(t('tab.note.extras.trash.restored')); ctx.reload(); }
      else if (act === 'purge') {
        if (!window.confirm(t('tab.note.extras.trash.purge_confirm'))) return;
        await assist(`/v1/notes/trash/${encodeURIComponent(id)}`, { ...OPT, method: 'DELETE' }); toast(t('tab.note.extras.trash.purged'));
      } else if (act === 'empty') {
        if (!window.confirm(t('tab.note.extras.trash.empty_confirm', { n: v.items.length }))) return;
        await assist('/v1/notes/trash', { ...OPT, method: 'DELETE' }); toast(t('tab.note.extras.trash.purged'));
      } else return;
      trashView(body, ctx);
    } catch (e) { toast(t('tab.note.extras.error', { message: msg(e) })); }
  };
}

// ── shared with me ──────────────────────────────────────────────────────────────────────
async function sharedView(body) {
  body.innerHTML = spinner();
  let list;
  try { list = X.normalizeShared(await assist('/v1/notes/shared', OPT)); } catch (e) { body.innerHTML = note(t('tab.note.extras.error', { message: msg(e) })); return; }
  if (!list.length) { body.innerHTML = note(t('tab.note.extras.shared.intro')) + '<div class="empty">' + escHtml(t('tab.note.extras.shared.empty')) + '</div>'; return; }
  const rows = list.map(n => '<button type="button" class="nt-row" data-nx="open-shared"' + idAttr(n.uid) + '><span class="nt-row-title">' + escHtml(X.sharedTitle(n, t('tab.note.untitled'))) + '</span>'
    + '<span class="nt-row-meta">' + escHtml(t('tab.note.extras.shared.from', { owner: n.owner || '—' })) + (n.modified ? ' · ' + escHtml(d(new Date(n.modified * 1000), { dateStyle: 'short' })) : '') + '</span></button>').join('');
  body.innerHTML = note(t('tab.note.extras.shared.intro')) + '<div class="nx-list">' + rows + '</div><div id="nx-shared-open"></div>';
  body.onclick = ev => {
    const b = ev.target.closest('[data-nx="open-shared"]');
    if (!b) return;
    const n = list.find(x => x.uid === b.dataset.id);
    if (!n) return;
    body.querySelector('#nx-shared-open').innerHTML = '<div class="nx-shared-head">' + escHtml(X.sharedTitle(n, t('tab.note.untitled'))) + ' · ' + escHtml(t('tab.note.readonly')) + '</div>'
      + '<div class="chat-md nt-md">' + renderMarkdown(n.content.replace(/\r\n?/g, '\n')) + '</div>';
  };
}

// ── export and import ───────────────────────────────────────────────────────────────────
function vaultView(body, ctx) {
  if (!X.canExport(ctx.status)) { body.innerHTML = note(t('tab.note.extras.vault.not_here')); return; }
  body.innerHTML = '<div class="nx-section"><h3 class="nx-h">' + escHtml(t('tab.note.extras.vault.export')) + '</h3>' + note(t('tab.note.extras.vault.export_intro'))
    + '<div class="nx-bar">' + btn('export', t('tab.note.extras.vault.export_go'), '', 'btn btn--primary') + '</div></div>'
    + '<div class="nx-section"><h3 class="nx-h">' + escHtml(t('tab.note.extras.vault.import')) + '</h3>' + note(t('tab.note.extras.vault.import_intro'))
    + '<div class="nx-bar"><label class="visually-hidden" for="nx-file">' + escHtml(t('tab.note.extras.vault.file')) + '</label><input id="nx-file" type="file" accept=".zip,application/zip">'
    + btn('preview', t('tab.note.extras.vault.preview'), ' disabled') + '</div><div id="nx-report" aria-live="polite"></div></div>';
  const file = body.querySelector('#nx-file'), prev = body.querySelector('[data-nx="preview"]'), rep = body.querySelector('#nx-report');
  file.onchange = () => {
    const bad = X.importProblem(file.files[0]);
    prev.disabled = !file.files[0] || !!bad;
    rep.innerHTML = file.files[0] && bad ? note(t(`tab.note.extras.vault.bad.${bad}`)) : '';
  };
  const report = (r, applied) => {
    const s = X.importSummary(r);
    const lines = [t('tab.note.extras.vault.r_notes', { n: s.notes }), t('tab.note.extras.vault.r_new', { n: applied ? s.created : s.notes - s.already }), t('tab.note.extras.vault.r_there', { n: s.already })];
    if (s.files) lines.push(t('tab.note.extras.vault.r_files', { n: s.files }));
    if (s.skipped + s.filesSkipped) lines.push(t('tab.note.extras.vault.r_skipped', { n: s.skipped + s.filesSkipped }));
    if (s.errors) lines.push(t('tab.note.extras.vault.r_errors', { n: s.errors }));
    rep.innerHTML = '<ul class="nx-report">' + lines.map(l => '<li>' + escHtml(l) + '</li>').join('') + '</ul>'
      + (applied ? note(t('tab.note.extras.vault.done')) : btn('apply', t('tab.note.extras.vault.apply'), '', 'btn btn--primary'));
  };
  body.onclick = async ev => {
    const b = ev.target.closest('[data-nx]');
    if (!b) return;
    const act = b.dataset.nx;
    try {
      if (act === 'export') {
        const res = await assist('/v1/notes/export', { ...OPT, raw: true });
        const url = URL.createObjectURL(await res.blob());
        const a = document.createElement('a');
        a.href = url; a.download = X.exportName(); a.click();
        setTimeout(() => URL.revokeObjectURL(url), 10000);
      } else if (act === 'preview' || act === 'apply') {
        const f = file.files[0];
        if (!f || X.importProblem(f)) return;
        b.disabled = true;
        rep.innerHTML = note(t('tab.note.extras.vault.working'));
        const apply = act === 'apply';
        const r = await assist(`/v1/notes/import?apply=${apply}`, { ...OPT, method: 'POST', body: f });
        report(r, apply);
        if (apply) ctx.reload();
        b.disabled = false;
      }
    } catch (e) { b.disabled = false; rep.innerHTML = note(t('tab.note.extras.error', { message: msg(e) })); }
  };
}

// ── sharing one note (ERI Files store) ──────────────────────────────────────────────────
/** Draws who a note is shared with, and the form to add or remove one, into `el`. */
export async function mountShare(el, noteId) {
  if (!el) return;
  const id = encodeURIComponent(String(noteId));
  const load = async () => {
    el.innerHTML = spinner();
    let v;
    try { v = X.normalizeShares(await assist(`/v1/notes/${id}/shares`, OPT)); } catch (e) { el.innerHTML = note(t('tab.note.extras.error', { message: msg(e) })); return; }
    const rows = v.members.map(m => '<li>' + escHtml(m.member) + ' · ' + escHtml(t(`tab.note.extras.share.role.${m.role}`)) + ' '
      + btn('unshare', t('tab.note.extras.share.stop'), ' data-member="' + escHtml(m.member) + '"') + '</li>').join('');
    const inh = v.inherited.map(m => '<li>' + escHtml(m.member) + ' · ' + escHtml(t(`tab.note.extras.share.role.${m.role}`)) + ' · ' + escHtml(t('tab.note.extras.share.inherited')) + '</li>').join('');
    el.innerHTML = '<div class="nx-section"><h3 class="nx-h">' + escHtml(t('tab.note.extras.share.title')) + '</h3>'
      + (rows || inh ? '<ul class="nx-report">' + rows + inh + '</ul>' : note(t('tab.note.extras.share.none')))
      + '<div class="nx-bar"><label class="visually-hidden" for="nx-member">' + escHtml(t('tab.note.extras.share.who')) + '</label>'
      + '<input id="nx-member" type="text" autocomplete="off" spellcheck="false" maxlength="64" placeholder="' + escHtml(t('tab.note.extras.share.who_ph')) + '">'
      + '<label class="visually-hidden" for="nx-role">' + escHtml(t('tab.note.extras.share.role.label')) + '</label>'
      + '<select id="nx-role"><option value="read">' + escHtml(t('tab.note.extras.share.role.read')) + '</option><option value="write">' + escHtml(t('tab.note.extras.share.role.write')) + '</option></select>'
      + btn('share', t('tab.note.extras.share.add'), '', 'btn btn--primary') + '</div></div>';
  };
  el.onclick = async ev => {
    const b = ev.target.closest('[data-nx]');
    if (!b) return;
    try {
      if (b.dataset.nx === 'share') {
        const member = el.querySelector('#nx-member').value;
        if (!X.memberOk(member)) { toast(t('tab.note.extras.share.bad')); return; }
        await assist(`/v1/notes/${id}/shares`, { ...OPT, method: 'POST', body: X.shareBody(member, el.querySelector('#nx-role').value) });
        toast(t('tab.note.extras.share.done'));
      } else if (b.dataset.nx === 'unshare') {
        await assist(`/v1/notes/${id}/shares/${encodeURIComponent(b.dataset.member)}`, { ...OPT, method: 'DELETE' });
        toast(t('tab.note.extras.share.stopped'));
      } else return;
      load();
    } catch (e) { toast(t('tab.note.extras.error', { message: msg(e) })); }
  };
  await load();
}
