// SPDX-License-Identifier: AGPL-3.0-only
/**
 * A ticket's detail (a side drawer) and the «Nuovo ticket» dialog, shared by
 * the project page and the Ticket section (SPEC §58, §61.2, §69.3).
 *
 * Edits send only the changed fields with the version read (a concurrent
 * change answers 409: the drawer says so and reloads); a status change goes
 * through `transition`. Comments, attachments (upload, download, delete) and
 * deletion follow the `can` flags the server returned for this person.
 * Titles, bodies and comments are shown as text, never as HTML.
 *
 * Attachments (SPEC §84): images get a thumbnail and open full size; files are
 * added with the button, by pasting a screenshot or by dropping them on the
 * drawer — on the ticket, or on the comment being written when its field has
 * the focus (or when the person may comment but not edit).
 *
 * ERI (SPEC §85): «Prepara un piano» (first) and «Fai lavorare ERI» start an
 * ERI Code session on the ticket (also: ERI in «Assegnato a», which prepares a
 * plan); then the drawer says what ERI is doing, opens its session and, with a
 * proposed plan, runs it («Esegui il piano»). Moving the ticket to a «done»
 * status on a project with a repository offers to link its PR («Chiudi con PR»).
 */
import { escHtml, icon, toast } from '../ui.js';
import { t } from '../i18n.js';
import { renderMarkdown } from '../chat/markdown.js';
import * as M from './model.js';
import * as W from './api.js';
import { badge, dot, errText, who, ago, statusName } from './ui.js';

let drawer = null;
let lastFocus = null;
/** Blob URLs of the thumbnails shown, revoked when the drawer closes. */
let blobs = [];

function mdLabels() { return { copy: t('common.copy') }; }

function revokeBlobs() {
  for (const u of blobs) URL.revokeObjectURL(u);
  blobs = [];
}

function close() {
  if (!drawer) return;
  closeViewer();
  revokeBlobs();
  drawer.remove();
  drawer = null;
  document.removeEventListener('keydown', onKey);
  if (lastFocus && lastFocus.isConnected) lastFocus.focus();
}

function onKey(e) {
  if (e.key === 'Escape' && viewer) { e.preventDefault(); closeViewer(); return; }
  if (e.key === 'Escape') { e.preventDefault(); close(); }
  if (e.key === 'Tab' && drawer) {
    const f = [...drawer.querySelectorAll('button, input, select, textarea, a[href]')].filter(x => !x.disabled && x.offsetParent);
    if (!f.length) return;
    if (e.shiftKey && document.activeElement === f[0]) { e.preventDefault(); f[f.length - 1].focus(); }
    else if (!e.shiftKey && document.activeElement === f[f.length - 1]) { e.preventDefault(); f[0].focus(); }
  }
}

const opt = (v, text, sel) => `<option value="${escHtml(v)}"${sel ? ' selected' : ''}>${escHtml(text)}</option>`;

function field(label, controlHtml) {
  return `<label class="wk-field"><span class="wk-field-label">${escHtml(label)}</span>${controlHtml}</label>`;
}

/**
 * Body field with write/preview toggle for editable mode, rendered view for read-only.
 * If editable and body is non-empty, defaults to preview mode.
 */
function bodyField(label, body, ro) {
  // a <div>, not a <label>: a click on the caption must not press the first tab button
  const hasCont = `<div class="wk-field"><span class="wk-field-label">${escHtml(label)}</span>`;
  if (ro) {
    return hasCont + `<div class="wk-md wk-body-view">${renderMarkdown(body, mdLabels())}</div>`
      + `<textarea name="body" hidden>${escHtml(body)}</textarea></div>`;
  }
  const nonEmpty = body.trim().length > 0;
  return hasCont + `<div class="wk-md-tabs" role="tablist">`
    + `<button type="button" class="wk-btn wk-btn--ghost" data-md-tab="write" aria-pressed="${nonEmpty ? 'false' : 'true'}">${escHtml(t('work.md.write'))}</button>`
    + `<button type="button" class="wk-btn wk-btn--ghost" data-md-tab="preview" aria-pressed="${nonEmpty ? 'true' : 'false'}">${escHtml(t('work.md.preview'))}</button>`
    + `</div><textarea name="body" rows="6" ${nonEmpty ? 'hidden' : ''}>${escHtml(body)}</textarea>`
    + `<div class="wk-md wk-md-preview" data-md-preview ${nonEmpty ? '' : 'hidden'}>${renderMarkdown(body, mdLabels())}</div></div>`;
}

function people(members, current, withEri = false) {
  const rows = [opt('', t('work.ticket.unassigned'), !current)];
  // SPEC §85: ERI next to the people, when it may work on the ticket
  if (withEri || M.isEri(current)) rows.push(opt(M.ERI, 'ERI', M.isEri(current)));
  for (const m of members || []) rows.push(opt(m.user_id, m.display_name || m.user_id, m.user_id === current));
  if (current && !M.isEri(current) && !(members || []).some(m => m.user_id === current)) rows.push(opt(current, current, true));
  return rows.join('');
}

/** SPEC §778.3: «Istruzioni per l'agente» — empty means the description is used. Older server: no field. */
function promptHtml(tk, ro) {
  if (!('agent_prompt' in tk)) return '';
  return `<section class="wk-sub"><h3 class="wk-sub-title">${escHtml(t('kanban.agent.title'))}</h3>
    <div class="wk-field"><span class="wk-field-label">${escHtml(t('kanban.agent.prompt'))}</span>
      <textarea name="agent_prompt" form="wk-edit-form" rows="3" maxlength="8000" ${ro ? 'readonly' : ''}
        placeholder="${escHtml(t('kanban.agent.prompt_hint'))}">${escHtml(tk.agent_prompt || '')}</textarea></div></section>`;
}

/** ERI's part of the drawer (SPEC §85); empty with an older server. */
function eriHtml(view) {
  if (!view) return '';
  const btnHtml = (act, label, primary, off) => '<button type="button" class="wk-btn' + (primary ? ' wk-btn--primary' : '')
    + '" data-act="' + escHtml(act) + '"' + (off ? ' disabled' : '') + '>' + escHtml(label) + '</button>';
  let bodyHtml;
  if (view.state === 'start' || view.state === 'off') {
    const off = view.state === 'off';
    const text = off ? t(`work.eri.reason.${view.reason}`, null, t('work.eri.reason.unavailable')) : t('work.eri.hint');
    bodyHtml = '<p class="wk-meta">' + escHtml(text) + '</p><div class="wk-actions">'
      + btnHtml('eri-plan', t('work.eri.plan'), true, off) + btnHtml('eri-work', t('work.eri.work'), false, off) + '</div>';
  } else {
    const runHtml = view.canExecute ? btnHtml('eri-execute', t('work.eri.execute'), true, false) : '';
    const openHtml = view.sessionId ? '<button type="button" class="wk-btn' + (view.canExecute ? '' : ' wk-btn--primary')
      + '" data-act="eri-open" data-session="' + escHtml(view.sessionId) + '">' + escHtml(t('work.eri.open')) + '</button>' : '';
    bodyHtml = '<p class="wk-eri-state">' + dot(view.state === 'idle' ? '' : 'lilac') + ' '
      + escHtml(t(`work.eri.state.${view.state}`)) + '</p><div class="wk-actions">' + runHtml + openHtml + '</div>';
  }
  return `<section class="wk-sub wk-eri"><h3 class="wk-sub-title">ERI</h3>${bodyHtml}</section>`;
}

/** Starts ERI; an open blocker (409 board.blocked_by) asks for the deliberate second tap (SPEC §778.4). */
async function startAsking(sid, ref, plan) {
  try {
    return await W.startEri(sid, ref, plan);
  } catch (e) {
    if (e.code !== 'board.blocked_by') throw e;
    if (!confirm(t('kanban.agent.blocked_confirm', { keys: String(e.message || '').replace(/^blocked by\s*/, '').replace(/\s*—.*$/, '') }))) throw e;
    return W.startEri(sid, ref, plan, true);
  }
}

/**
 * Opens a ticket. `ctx`: {sid, ref, members, projects, onChange}. `onChange`
 * runs after any write, so the list behind refreshes.
 */
export async function openTicket(ctx) {
  close();
  lastFocus = document.activeElement;
  drawer = document.createElement('div');
  drawer.className = 'wk-drawer-backdrop';
  drawer.innerHTML = `<aside class="wk-drawer" role="dialog" aria-modal="true" aria-label="${escHtml(t('work.ticket.detail'))}">
    <div class="wk-loading" aria-live="polite">${escHtml(t('work.loading'))}</div></aside>`;
  drawer.addEventListener('click', e => { if (e.target === drawer) close(); });
  document.body.appendChild(drawer);
  document.addEventListener('keydown', onKey);
  await render(ctx);
}

async function render(ctx) {
  const box = drawer && drawer.querySelector('.wk-drawer');
  if (!box) return;
  let tk, wf, eri;
  try {
    tk = await W.ticket(ctx.sid, ctx.ref);
    [wf, eri] = await Promise.all([W.workflow(ctx.sid, tk.project_id).catch(() => null),
      W.eri(ctx.sid, tk.id).catch(() => null)]);
  } catch (e) {
    box.innerHTML = head(ctx, null) + `<div class="wk-empty">${escHtml(errText(e))}</div>`;
    return;
  }
  if (!drawer) return;
  revokeBlobs();
  const can = tk.can || {};
  const pr = (ctx.projects || []).find(p => p.id === tk.project_id);
  const statuses = wf && wf.length ? wf : M.DEFAULT_WORKFLOW;
  const ro = !can.edit;
  const statusSel = `<select name="status" ${ro ? 'disabled' : ''}>` + statuses.map(s =>
    opt(s.id, statusName(s.id, wf), s.id === tk.status)).join('') + '</select>';
  const ext = tk.trust && tk.trust !== 'member';
  const attHtml = attachmentsHtml(tk, can);
  const linkHtml = linksHtml(tk);
  const commentHtml = commentsHtml(tk, can, ctx);
  const promptPartHtml = promptHtml(tk, ro);
  const eriPartHtml = eriHtml(M.eriView(eri, M.isOpen(tk)));
  box.innerHTML = head(ctx, tk, pr) + `
    <form class="wk-ticket-form" id="wk-edit-form" data-form="edit">
      ${field(t('work.ticket.title'), `<input name="title" maxlength="200" value="${escHtml(tk.title || '')}" ${ro ? 'readonly' : ''} required>`)}
      ${ext ? `<p class="wk-note">${escHtml(t('work.ticket.external_note', { who: (tk.reporter_external || '').replace(/^[a-z]+:/, '') }))}</p>` : ''}
      <div class="wk-grid2">
        ${field(t('work.ticket.status'), statusSel)}
        ${field(t('work.ticket.assignee'), `<select name="assignee" ${ro ? 'disabled' : ''}>${people(ctx.members, tk.assignee, !!(eri && eri.available))}</select>`)}
        ${field(t('work.ticket.priority'), `<select name="priority" ${ro ? 'disabled' : ''}>` + M.PRIORITIES.map(p =>
          opt(p, t(`work.priority.${p}`), p === tk.priority)).join('') + '</select>')}
        ${field(t('work.ticket.type'), `<select name="type" ${ro ? 'disabled' : ''}>` + M.TYPES.map(p =>
          opt(p, t(`work.type.${p}`), p === tk.type)).join('') + '</select>')}
        ${field(t('work.ticket.due'), `<input type="date" name="due" value="${escHtml(tk.due ? String(tk.due).slice(0, 10) : '')}" ${ro ? 'readonly' : ''}>`)}
        ${field(t('work.ticket.labels'), `<input name="labels" value="${escHtml((tk.labels || []).join(', '))}" ${ro ? 'readonly' : ''}
          placeholder="${escHtml(t('work.ticket.labels_hint'))}">`)}
      </div>
      ${bodyField(t('work.ticket.body'), tk.body || '', ro)}
      ${ro ? `<p class="wk-note">${escHtml(t('work.ticket.read_only'))}</p>` : `<div class="wk-actions">
        <button type="submit" class="wk-btn wk-btn--primary">${escHtml(t('work.save'))}</button></div>`}
    </form>
    ${promptPartHtml}
    ${eriPartHtml}
    ${attHtml}
    ${linkHtml}
    ${commentHtml}
    <div class="wk-drop-hint" aria-hidden="true">${icon('upload', { size: 22 })} ${escHtml(t('work.att.drop'))}</div>
    ${can.delete ? `<div class="wk-actions wk-actions--danger"><button type="button" class="wk-btn wk-btn--danger" data-act="delete">
      ${icon('delete', { size: 17 })} ${escHtml(t('work.ticket.delete'))}</button></div>` : ''}`;
  bind(box, ctx, tk, wf, eri);
  box.querySelector('input[name="title"]')?.focus();
}

function head(ctx, tk, pr) {
  return `<header class="wk-drawer-head">
    <div class="wk-drawer-id">${tk ? `${dot(M.categoryTone(tk.status_category))}<span class="wk-mono">${escHtml(tk.key)}</span>
      ${pr ? `<span class="wk-meta">${escHtml(pr.name)}</span>` : ''}` : ''}</div>
    <button type="button" class="icon-btn" data-act="close" aria-label="${escHtml(t('work.close'))}">${icon('close', { size: 18 })}</button>
  </header>`;
}

/** Thumbnails for images, a row for any other file. */
function attListHtml(list, canDelete) {
  const imgs = list.filter(M.isImage);
  const files = list.filter(a => !M.isImage(a));
  const del = a => (canDelete(a) ? `<button type="button" class="wk-btn wk-btn--ghost" data-act="att-delete" data-att="${escHtml(a.id)}"
        aria-label="${escHtml(t('work.att.delete_named', { name: a.name || a.id }))}">${icon('delete', { size: 16 })}</button>` : '');
  const thumbs = imgs.length ? `<div class="wk-thumbs">` + imgs.map(a => `<div class="wk-thumb-wrap">
      <button type="button" class="wk-thumb" data-act="view" data-att="${escHtml(a.id)}"
        aria-label="${escHtml(t('work.att.view_named', { name: a.name || a.id }))}"><img alt="" data-thumb="${escHtml(a.id)}"></button>
      ${canDelete(a) ? `<button type="button" class="wk-thumb-del" data-act="att-delete" data-att="${escHtml(a.id)}"
        aria-label="${escHtml(t('work.att.delete_named', { name: a.name || a.id }))}">${icon('close', { size: 14 })}</button>` : ''}
    </div>`).join('') + '</div>' : '';
  const rows = files.map(a => { const delHtml = del(a); return `<div class="wk-att">
      ${icon('attach_file', { size: 17 })}<span class="wk-att-name">${escHtml(a.name || a.id)}</span>
      <span class="wk-meta">${escHtml(sizeText(a.size))}</span>
      <button type="button" class="wk-btn wk-btn--ghost" data-act="download" data-att="${escHtml(a.id)}">${escHtml(t('work.att.download'))}</button>
      ${delHtml}
    </div>`; }).join('');
  return thumbs + rows;
}

function attachmentsHtml(tk, can) {
  const { own } = M.splitAttachments(tk);
  const list = attListHtml(own, () => !!can.edit);
  const upHtml = can.edit ? `<label class="wk-btn wk-btn--ghost wk-upload">${icon('upload', { size: 17 })} ${escHtml(t('work.att.upload'))}
      <input type="file" multiple data-act="upload" class="visually-hidden"></label>
      <p class="wk-meta">${escHtml(t('work.att.paste_hint'))}</p>` : '';
  if (!list && !upHtml) return '';
  return `<section class="wk-sub"><h3 class="wk-sub-title">${escHtml(t('work.att.title'))}
    ${own.length ? `<span class="wk-meta">${escHtml(String(own.length))}</span>` : ''}</h3>${list}${upHtml}</section>`;
}

function linksHtml(tk) {
  const links = tk.links || [];
  if (!links.length) return '';
  return `<section class="wk-sub"><h3 class="wk-sub-title">${escHtml(t('work.ticket.links'))}</h3>` + links.map(l => {
    const safe = /^https:\/\//.test(String(l.ref || ''));
    const label = `${t(`work.link.${l.kind}`, null, l.kind)} · ${l.ref}`;
    return `<div class="wk-link">${icon('link', { size: 16 })}` + (safe
      ? `<a href="${escHtml(l.ref)}" target="_blank" rel="noopener noreferrer">${escHtml(label)}</a>`
      : `<span>${escHtml(label)}</span>`) + '</div>';
  }).join('') + '</section>';
}

function commentsHtml(tk, can, ctx) {
  const { byComment } = M.splitAttachments(tk);
  const rows = (tk.comments || []).map(c => {
    const ext = c.trust && c.trust !== 'member';
    const author = M.isEri(c.author) ? 'ERI'
      : c.author_external ? String(c.author_external).replace(/^[a-z]+:/, '') : who(c.author, ctx.members);
    const filesHtml = attListHtml(byComment[c.id] || [], () => !!(c.mine || can.delete));
    return `<article class="wk-comment">
      <header class="wk-comment-head"><b>${escHtml(author)}</b>${ext ? badge(t('work.ticket.external'), '') : ''}
        <span class="wk-meta">${escHtml(ago(c.created_at))}</span>
        ${c.mine ? `<button type="button" class="wk-btn wk-btn--ghost" data-act="comment-delete" data-cid="${escHtml(c.id)}"
          aria-label="${escHtml(t('work.comment.delete'))}">${icon('delete', { size: 15 })}</button>` : ''}</header>
      <div class="wk-comment-body wk-md">${renderMarkdown(c.body || '', mdLabels())}</div>
      ${filesHtml}</article>`;
  }).join('');
  const add = can.comment ? `<form class="wk-comment-add" data-form="comment">
      <label class="visually-hidden" for="wk-new-comment">${escHtml(t('work.comment.add'))}</label>
      <textarea id="wk-new-comment" name="comment" rows="3" placeholder="${escHtml(t('work.comment.placeholder'))}" required></textarea>
      <div class="wk-pending" data-pending="comment" aria-live="polite"></div>
      <div class="wk-actions">
        <label class="wk-btn wk-btn--ghost wk-upload" title="${escHtml(t('work.att.attach_comment'))}">${icon('attach_file', { size: 17 })}
          <span class="visually-hidden">${escHtml(t('work.att.attach_comment'))}</span>
          <input type="file" multiple data-act="comment-files" class="visually-hidden"></label>
        <button type="submit" class="wk-btn wk-btn--primary" disabled>${escHtml(t('work.comment.send'))}</button></div>
    </form>` : '';
  return `<section class="wk-sub"><h3 class="wk-sub-title">${escHtml(t('work.comment.title'))}
    <span class="wk-meta">${escHtml(String((tk.comments || []).length))}</span></h3>${rows || `<div class="wk-empty">${escHtml(t('work.comment.none'))}</div>`}${add}</section>`;
}

const sizeText = n => (n >= 1048576 ? `${(n / 1048576).toFixed(1)} MB` : n >= 1024 ? `${Math.round(n / 1024)} KB` : `${n || 0} B`);

/** Sends files one by one; says which were too big; true when any arrived. */
async function sendFiles(sid, ref, files, commentId) {
  const { ok, tooBig } = M.checkFiles(files);
  if (tooBig.length) toast(t('work.att.too_big', { name: tooBig[0].name || '', max: sizeText(M.MAX_FILE_BYTES) }));
  let sent = 0;
  for (const f of ok) {
    try { await W.uploadAttachment(sid, ref, f, commentId); sent += 1; } catch (err) { toast(errText(err)); }
  }
  if (sent) toast(sent === 1 ? t('work.att.uploaded') : t('work.att.uploaded_n', { n: sent }));
  return sent > 0;
}

/** Files of a paste or a drop; a pasted screenshot without a name gets one. */
function filesOf(dt) {
  const out = [];
  for (const f of (dt && dt.files) || []) {
    out.push(f.name ? f : new File([f], M.pastedName(f.type), { type: f.type }));
  }
  return out;
}

function loadThumbs(box, sid) {
  for (const img of box.querySelectorAll('img[data-thumb]')) {
    W.attachmentImageUrl(sid, img.dataset.thumb).then(u => {
      if (!drawer || !img.isConnected) { URL.revokeObjectURL(u); return; }
      blobs.push(u);
      img.src = u;
    }).catch(() => { img.closest('.wk-thumb')?.classList.add('wk-thumb--broken'); });
  }
}

let viewer = null;

function closeViewer() {
  if (!viewer) return;
  viewer.remove();
  viewer = null;
}

/** The image full size over everything; Esc, the button or a click closes it. */
function openViewer(src, name) {
  closeViewer();
  viewer = document.createElement('div');
  viewer.className = 'wk-viewer';
  viewer.setAttribute('role', 'dialog');
  viewer.setAttribute('aria-modal', 'true');
  viewer.setAttribute('aria-label', name || '');
  viewer.innerHTML = `<img alt="${escHtml(name || '')}"><button type="button" class="icon-btn wk-viewer-close"
    aria-label="${escHtml(t('work.close'))}">${icon('close', { size: 20 })}</button>`;
  viewer.querySelector('img').src = src;
  viewer.addEventListener('click', closeViewer);
  document.body.appendChild(viewer);
  viewer.querySelector('button').focus();
}

/** The drawer's box outlives a re-render: its listeners go with the render. */
let bound = null;

/** The session in the web chat's «Code», in the ticket's space (the drawer closes). */
async function openSession(id, sid) {
  const m = await import('../tabs/chat.js');
  m.openLater?.({ code: id, space: sid || '' });
  // The standalone chat page (chat.html, SPEC §202) has no dashboard shell to
  // switch: it shows the chat itself, and must never load app.js (its boot code).
  const { showTab } = globalThis.ERI_CHAT_PAGE ? { showTab: () => globalThis.ERI_CHAT_PAGE.show() } : await import('../app.js');
  close();
  showTab('chat');
}

function bind(box, ctx, tk, wf, eri) {
  bound?.abort();
  bound = new AbortController();
  const sig = { signal: bound.signal };
  const changed = async () => { await render(ctx); ctx.onChange?.(); };
  const can = tk.can || {};
  const pending = [];
  const cform = box.querySelector('[data-form="comment"]');
  const showPending = () => {
    const el = box.querySelector('[data-pending="comment"]');
    if (!el) return;
    el.innerHTML = pending.map((f, i) => `<span class="wk-chip">${icon('attach_file', { size: 14 })}${escHtml(f.name)}
      <button type="button" data-act="unpend" data-i="${Number(i)}" aria-label="${escHtml(t('work.att.remove_named', { name: f.name }))}">${icon('close', { size: 13 })}</button></span>`).join('');
  };
  const syncSend = () => {
    const btn = cform && cform.querySelector('button[type="submit"]');
    if (btn) btn.disabled = !cform.elements.comment.value.trim();
  };
  cform?.elements.comment.addEventListener('input', syncSend);
  const pend = files => {
    const { ok, tooBig } = M.checkFiles(files);
    if (tooBig.length) toast(t('work.att.too_big', { name: tooBig[0].name || '', max: sizeText(M.MAX_FILE_BYTES) }));
    pending.push(...ok);
    showPending();
  };
  // a paste or a drop: on the comment being written, else on the ticket
  const route = async files => {
    if (!files.length) return;
    const toComment = cform && (cform.contains(document.activeElement) || !can.edit);
    if (toComment) return pend(files);
    if (!can.edit) return;
    if (await sendFiles(ctx.sid, tk.id, files)) await changed();
  };
  box.addEventListener('paste', e => {
    const files = filesOf(e.clipboardData);
    if (!files.length) return;
    e.preventDefault();
    route(files);
  }, sig);
  box.addEventListener('dragover', e => {
    if (![...(e.dataTransfer?.types || [])].includes('Files')) return;
    e.preventDefault();
    box.classList.add('wk-drawer--drop');
  }, sig);
  box.addEventListener('dragleave', e => { if (!box.contains(e.relatedTarget)) box.classList.remove('wk-drawer--drop'); }, sig);
  box.addEventListener('drop', e => {
    box.classList.remove('wk-drawer--drop');
    const files = filesOf(e.dataTransfer);
    if (!files.length) return;
    e.preventDefault();
    route(files);
  }, sig);
  loadThumbs(box, ctx.sid);
  box.addEventListener('click', async e => {
    const copy = e.target.closest('[data-action="copy-code"]');
    if (copy) {
      const code = copy.closest('.md-code')?.querySelector('code')?.textContent || '';
      try { await navigator.clipboard.writeText(code); toast(t('common.copied')); } catch { /* no clipboard: nothing to do */ }
      return;
    }
    const tab = e.target.closest('[data-md-tab]');
    if (tab) {
      const mode = tab.dataset.mdTab;
      const form = tab.closest('[data-form="edit"]');
      if (!form) return;
      const textarea = form.querySelector('textarea[name="body"]');
      const preview = form.querySelector('[data-md-preview]');
      const tabs = form.querySelectorAll('[data-md-tab]');
      if (mode === 'write') {
        textarea.hidden = false;
        preview.hidden = true;
        tabs.forEach(t => t.setAttribute('aria-pressed', t.dataset.mdTab === 'write'));
      } else {
        preview.innerHTML = renderMarkdown(textarea.value, mdLabels());
        textarea.hidden = true;
        preview.hidden = false;
        tabs.forEach(t => t.setAttribute('aria-pressed', t.dataset.mdTab === 'preview'));
      }
      return;
    }
    const b = e.target.closest('[data-act]');
    if (!b) return;
    const act = b.dataset.act;
    if (act === 'close') return close();
    if (act === 'unpend') { pending.splice(Number(b.dataset.i), 1); showPending(); return; }
    if (act === 'view') {
      const img = b.querySelector('img');
      const a = (tk.attachments || []).find(x => x.id === b.dataset.att);
      if (img && img.src) openViewer(img.src, a && a.name);
      else if (a) await W.downloadAttachment(ctx.sid, a).catch(err => toast(errText(err)));
      return;
    }
    if (act === 'eri-open') return openSession(b.dataset.session, ctx.sid);
    try {
      if (act === 'eri-plan' || act === 'eri-work') {
        b.disabled = true;
        await startAsking(ctx.sid, tk.id, act === 'eri-plan');
        toast(t(act === 'eri-plan' ? 'work.eri.plan_started' : 'work.eri.work_started'));
        await changed();
      } else if (act === 'eri-execute') {
        b.disabled = true;
        await W.executePlan(ctx.sid, tk.id);
        toast(t('work.eri.executed'));
        await changed();
      } else if (act === 'download') {
        const a = (tk.attachments || []).find(x => x.id === b.dataset.att);
        if (a) await W.downloadAttachment(ctx.sid, a);
      } else if (act === 'att-delete') {
        if (!confirm(t('work.att.delete_confirm'))) return;
        await W.deleteAttachment(ctx.sid, b.dataset.att);
        await changed();
      } else if (act === 'comment-delete') {
        if (!confirm(t('work.comment.delete_confirm'))) return;
        await W.deleteComment(ctx.sid, tk.id, b.dataset.cid);
        await changed();
      } else if (act === 'delete') {
        if (!confirm(t('work.ticket.delete_confirm', { key: tk.key }))) return;
        await W.deleteTicket(ctx.sid, tk.id);
        toast(t('work.ticket.deleted', { key: tk.key }));
        close();
        ctx.onChange?.();
      }
    } catch (err) { toast(errText(err)); }
  }, sig);
  box.addEventListener('change', async e => {
    const act = e.target.dataset.act;
    if ((act !== 'upload' && act !== 'comment-files') || !e.target.files || !e.target.files.length) return;
    const files = [...e.target.files];
    e.target.value = '';
    if (act === 'comment-files') return pend(files);
    if (await sendFiles(ctx.sid, tk.id, files)) await changed();
  }, sig);
  box.querySelector('[data-form="edit"]')?.addEventListener('submit', async e => {
    e.preventDefault();
    const f = e.target;
    const btn = f.querySelector('button[type="submit"]');
    if (btn) btn.disabled = true;
    try {
      const after = { ...(f.elements.agent_prompt ? { agent_prompt: f.elements.agent_prompt.value } : {}), title: f.elements.title.value.trim(), body: f.elements.body.value, type: f.elements.type.value, priority: f.elements.priority.value,
        assignee: f.elements.assignee.value || null, due: f.elements.due.value || null, labels: M.parseLabels(f.elements.labels.value) };
      // SPEC §85: ERI is not set by an edit — choosing it starts its plan
      const toEri = M.isEri(after.assignee) && !M.isEri(tk.assignee);
      if (M.isEri(after.assignee)) delete after.assignee;
      const status = f.elements.status.value;
      const target = (wf && wf.length ? wf : M.DEFAULT_WORKFLOW).find(s => s.id === status);
      let pr = '';
      if (status !== tk.status && target && target.category === 'done' && eri && eri.repo && M.isOpen(tk)) {
        const repo = [eri.repo.owner, eri.repo.repo].filter(Boolean).join('/') || eri.repo.url || '';
        const typed = prompt(t('work.eri.close_pr_prompt', { repo }), eri.pr || '');
        if (typed === null) return;
        pr = typed.trim() ? M.prInput(typed) : '';
        if (pr === null) { toast(t('work.eri.close_pr_bad')); return; }
      }
      const patch = M.ticketPatch(tk, after);
      let cur = tk;
      if (Object.keys(patch).length) cur = await W.patchTicket(ctx.sid, tk.id, patch);
      if (toEri) await startAsking(ctx.sid, tk.id, true);
      if (status !== tk.status) {
        if (pr) await W.closeWithPr(ctx.sid, tk.id, pr, status);
        else await W.transition(ctx.sid, tk.id, status, toEri ? undefined : cur.version);
      }
      toast(t('work.saved'));
      await changed();
    } catch (err) {
      if (err.status === 409) { toast(t('work.ticket.conflict')); await render(ctx); }
      else toast(errText(err));
    } finally { if (btn && btn.isConnected) btn.disabled = false; }
  });
  cform?.addEventListener('submit', async e => {
    e.preventDefault();
    const text = e.target.elements.comment.value.trim();
    if (!text) return;
    const btn = e.target.querySelector('button[type="submit"]');
    btn.disabled = true;
    try {
      const c = await W.comment(ctx.sid, tk.id, text);
      if (pending.length && c && c.id) await sendFiles(ctx.sid, tk.id, pending.splice(0), c.id);
      await changed();
    } catch (err) { toast(errText(err)); syncSend(); }
  });
}

// ── «Nuovo ticket» ──────────────────────────────────────────────────────────

const uuid = () => (crypto.randomUUID ? crypto.randomUUID() : `${Date.now()}-${Math.random().toString(16).slice(2)}`);

// ── the draft (ticket #46): closing the dialog by mistake loses nothing ─────
// Kept on every change under `M.draftKey(user, sid, projectId)`, wrapped in
// try/catch (private mode, a full quota): losing the draft is never worse
// than today, it just stops being better.

function currentUser() {
  try { return localStorage.getItem('sb-user') || ''; } catch { return ''; }
}

function loadDraft(key) {
  try { return M.parseDraft(localStorage.getItem(key)); } catch { return null; }
}

function saveDraft(key, draft) {
  try {
    if (M.draftIsBlank(draft)) localStorage.removeItem(key);
    else localStorage.setItem(key, JSON.stringify(draft));
  } catch { /* private mode or full quota: the draft just doesn't survive */ }
}

function clearDraft(key) {
  try { localStorage.removeItem(key); } catch { /* ignore */ }
}

/**
 * The create dialog. `ctx`: {sid, projects, projectId?, members, onCreated}.
 * «Pubblica su GitHub» appears for a project with a tracker (SPEC §69.3:
 * `export: true`, which the server honours when the tracker is set to «ask»).
 *
 * Ticket #46: the form is saved as a draft on every change (not just on a
 * clean «Crea»), so the system back, an outside tap or the ✕ never lose what
 * was typed; reopening the same slot (person × space × project) offers
 * «Riprendi la bozza» or «Nuovo» instead of silently discarding or restoring.
 */
export function newTicket(ctx) {
  close();
  lastFocus = document.activeElement;
  const usable = (ctx.projects || []).filter(p => p.status !== 'archived');
  const fixed = ctx.projectId && usable.find(p => p.id === ctx.projectId);
  const dkey = M.draftKey(currentUser(), ctx.sid, fixed ? fixed.id : null);
  const draft = loadDraft(dkey);
  const key = uuid();
  drawer = document.createElement('div');
  drawer.className = 'wk-drawer-backdrop';
  drawer.innerHTML = `<aside class="wk-drawer" role="dialog" aria-modal="true" aria-labelledby="wk-new-title">
    <header class="wk-drawer-head"><h2 id="wk-new-title" class="wk-drawer-title">${escHtml(t('work.ticket.new'))}</h2>
      <button type="button" class="icon-btn" data-act="close" aria-label="${escHtml(t('work.close'))}">${icon('close', { size: 18 })}</button></header>
    <form class="wk-ticket-form" data-form="new">
      ${draft ? `<div class="wk-draft-banner" data-draft-banner>
        <span>${escHtml(t('work.ticket.draft_found'))}</span>
        <div class="wk-draft-banner-actions">
          <button type="button" data-act="draft-resume" class="wk-btn wk-btn--primary">${escHtml(t('work.ticket.draft_resume'))}</button>
          <button type="button" data-act="draft-discard" class="wk-btn wk-btn--ghost">${escHtml(t('work.ticket.draft_discard'))}</button>
        </div></div>` : ''}
      ${fixed ? `<p class="wk-meta">${escHtml(fixed.name)}</p><input type="hidden" name="project" value="${escHtml(fixed.id)}">`
        : field(t('work.ticket.project'), '<select name="project" required>' + usable.map(p => opt(p.id, p.name, false)).join('') + '</select>')}
      ${field(t('work.ticket.title'), '<input name="title" maxlength="200" required>')}
      <div class="wk-grid2">
        ${field(t('work.ticket.type'), '<select name="type">' + M.TYPES.map(p => opt(p, t(`work.type.${p}`), p === 'task')).join('') + '</select>')}
        ${field(t('work.ticket.priority'), '<select name="priority">' + M.PRIORITIES.map(p => opt(p, t(`work.priority.${p}`), p === 'none')).join('') + '</select>')}
        ${field(t('work.ticket.assignee'), `<select name="assignee">${people(ctx.members, '')}</select>`)}
        ${field(t('work.ticket.due'), '<input type="date" name="due">')}
      </div>
      ${field(t('work.ticket.labels'), `<input name="labels" placeholder="${escHtml(t('work.ticket.labels_hint'))}">`)}
      ${field(t('work.ticket.body'), '<textarea name="body" rows="5"></textarea>')}
      <div class="wk-field"><span class="wk-field-label">${escHtml(t('work.att.title'))}</span>
        <div class="wk-pending" data-pending="new" aria-live="polite"></div>
        <label class="wk-btn wk-btn--ghost wk-upload">${icon('upload', { size: 17 })} ${escHtml(t('work.att.upload'))}
          <input type="file" multiple data-act="new-files" class="visually-hidden"></label>
        <p class="wk-meta">${escHtml(t('work.att.paste_hint'))}</p></div>
      <label class="wk-check" data-export hidden><input type="checkbox" name="export"> ${escHtml(t('work.ticket.export'))}</label>
      <div class="wk-actions"><button type="submit" class="wk-btn wk-btn--primary">${escHtml(t('work.ticket.create'))}</button></div>
    </form></aside>`;
  document.body.appendChild(drawer);
  document.addEventListener('keydown', onKey);
  const form = drawer.querySelector('form');
  const syncExport = () => {
    const p = usable.find(x => x.id === form.elements.project.value);
    const box = drawer.querySelector('[data-export]');
    box.hidden = !(p && M.trackers(p).length);
  };
  syncExport();
  form.elements.project.addEventListener('change', syncExport);
  // the draft: persisted on every change, offered back (never auto-applied) on open
  const persistDraft = () => saveDraft(dkey, {
    project: form.elements.project.value,
    title: form.elements.title.value,
    body: form.elements.body.value,
    type: form.elements.type.value,
    priority: form.elements.priority.value,
    assignee: form.elements.assignee.value,
    due: form.elements.due.value,
    labels: form.elements.labels.value,
  });
  form.addEventListener('input', persistDraft);
  form.addEventListener('change', persistDraft);
  const applyDraft = d => {
    if (!fixed && d.project && usable.some(p => p.id === d.project)) form.elements.project.value = d.project;
    form.elements.title.value = d.title;
    form.elements.body.value = d.body;
    if (M.TYPES.includes(d.type)) form.elements.type.value = d.type;
    if (M.PRIORITIES.includes(d.priority)) form.elements.priority.value = d.priority;
    if (d.assignee) form.elements.assignee.value = d.assignee;
    if (d.due) form.elements.due.value = d.due;
    form.elements.labels.value = d.labels;
    syncExport();
  };
  const files = [];
  const showFiles = () => {
    drawer.querySelector('[data-pending="new"]').innerHTML = files.map((f, i) => `<span class="wk-chip">${icon('attach_file', { size: 14 })}${escHtml(f.name)}
      <button type="button" data-act="unpend" data-i="${Number(i)}" aria-label="${escHtml(t('work.att.remove_named', { name: f.name }))}">${icon('close', { size: 13 })}</button></span>`).join('');
  };
  const add = list => {
    const { ok, tooBig } = M.checkFiles(list);
    if (tooBig.length) toast(t('work.att.too_big', { name: tooBig[0].name || '', max: sizeText(M.MAX_FILE_BYTES) }));
    files.push(...ok);
    showFiles();
  };
  form.addEventListener('change', e => {
    if (e.target.dataset.act !== 'new-files' || !e.target.files) return;
    add([...e.target.files]);
    e.target.value = '';
  });
  const box = drawer.querySelector('.wk-drawer');
  box.addEventListener('paste', e => {
    const list = filesOf(e.clipboardData);
    if (!list.length) return;
    e.preventDefault();
    add(list);
  });
  box.addEventListener('dragover', e => {
    if (![...(e.dataTransfer?.types || [])].includes('Files')) return;
    e.preventDefault();
    box.classList.add('wk-drawer--drop');
  });
  box.addEventListener('dragleave', e => { if (!box.contains(e.relatedTarget)) box.classList.remove('wk-drawer--drop'); });
  box.addEventListener('drop', e => {
    box.classList.remove('wk-drawer--drop');
    const list = filesOf(e.dataTransfer);
    if (!list.length) return;
    e.preventDefault();
    add(list);
  });
  drawer.addEventListener('click', e => {
    const un = e.target.closest('[data-act="unpend"]');
    if (un) { files.splice(Number(un.dataset.i), 1); showFiles(); return; }
    if (e.target.closest('[data-act="draft-resume"]')) {
      applyDraft(draft);
      drawer.querySelector('[data-draft-banner]')?.remove();
      return;
    }
    if (e.target.closest('[data-act="draft-discard"]')) {
      clearDraft(dkey);
      drawer.querySelector('[data-draft-banner]')?.remove();
      return;
    }
    if (e.target === drawer || e.target.closest('[data-act="close"]')) close();
  });
  form.addEventListener('submit', async e => {
    e.preventDefault();
    const btn = form.querySelector('button[type="submit"]');
    btn.disabled = true;
    const body = { title: form.elements.title.value.trim(), type: form.elements.type.value, priority: form.elements.priority.value,
      body: form.elements.body.value, labels: M.parseLabels(form.elements.labels.value) };
    if (form.elements.assignee.value) body.assignee = form.elements.assignee.value;
    if (form.elements.due.value) body.due = form.elements.due.value;
    if (!drawer.querySelector('[data-export]').hidden && form.elements.export.checked) body.export = true;
    try {
      const tk = await W.createTicket(ctx.sid, form.elements.project.value, body, `web-${key}`);
      toast(t('work.ticket.created', { key: tk.key }));
      clearDraft(dkey);
      // the ticket exists: its files follow (a refused one is said, the ticket stays)
      if (files.length) await sendFiles(ctx.sid, tk.id, files.splice(0));
      close();
      ctx.onCreated?.(tk);
    } catch (err) {
      toast(errText(err));
      btn.disabled = false;
    }
  });
  form.elements.title.focus();
}
