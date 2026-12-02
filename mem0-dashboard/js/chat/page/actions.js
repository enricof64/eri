// SPDX-License-Identifier: AGPL-3.0-only
/**
 * Conversation actions (rename, move, delete, export), project forms and folders, and the docked column / drawer.
 */
import { t } from '../../i18n.js';
import { escHtml, toast, toastAction, modal, icon } from '../../ui.js';
import { api } from '../../api.js';
import { personalSpace, spacesEnabled, spaces as allSpaces, spaceById } from '../../space-state.js';
import * as SC from '../space-chat.js';
import * as PP from '../project-picker-model.js';
import { exportName } from '../stream.js';
import * as pf from '../project-folders-ui.js';
import * as codeUi from '../code-ui.js';
import { mergedFolders, addFolder, removeFolder, scopeOf, MAX_FOLDERS } from '../project-folders.js';
import { agentGlyph, pickerAgents } from '../agents.js';
import {
  dockWide, dockValue, menuExpanded, dockShortcutLabel, isDockShortcut, DOCK_KEY, DOCK_MIN_PX,
} from '../layout.js';
import { refreshLists } from './boot.js';
import { alive, assist, assistantName, errorText, projectById, root, S, setChatSpace, viewSpace } from './core.js';
import { loadConversations, loadCounts, loadProjects, newChat } from './data.js';
import { codeView } from './main.js';
import { openProject, renderHead, showView } from './render.js';
import { PROJECT_ICONS, pickIcon, iconForSave } from '../project-look.js';

// ── conversation actions ─────────────────────────────────────────────────────
export async function patchConversation(fields) {
  const c = S.current?.conv;
  if (!c) return;
  try {
    const conv = await assist(`/v1/history/conversations/${encodeURIComponent(c.id)}`,
                              { method: 'PATCH', body: fields, spaceId: PP.projectSpace(c) });
    S.current.conv = conv;
    // the chat now lives in another space: later calls name that one
    if (PP.projectSpace(conv) !== PP.projectSpace(c)) setChatSpace(spaceById(PP.projectSpace(conv)));
    renderHead();
    loadConversations(); loadCounts(); loadProjects();
    return conv;
  } catch (e) { toast(errorText(e)); }
}

export function renameConversation() {
  const c = S.current?.conv;
  if (!c) return;
  const bk = modal(`
    <h2 id="chat-rename-h">${escHtml(t('tab.chat.rename'))}</h2>
    <form class="chat-form" data-form="rename">
      <input name="title" maxlength="200" required value="${escHtml(c.title || '')}"
        aria-labelledby="chat-rename-h">
      <div class="chat-form-actions">
        <button type="button" class="btn" data-close>${escHtml(t('common.cancel'))}</button>
        <button class="btn btn--primary">${escHtml(t('common.save'))}</button>
      </div>
    </form>`);
  bk.querySelector('.modal').setAttribute('aria-labelledby', 'chat-rename-h');
  const input = bk.querySelector('input'); input.focus(); input.select();
  bk.querySelector('[data-close]').onclick = () => bk.remove();
  bk.querySelector('form').onsubmit = e => {
    e.preventDefault();
    const title = input.value.trim();
    bk.remove();
    if (title && title !== c.title) patchConversation({ title });
  };
}

// What the chat had before the last move, for «Undo» (page session only; the next move replaces it).
let lastMove = null;

/** Moves the open chat to `pid` (null = no project), then offers «Undo». */
async function moveTo(pid, name) {
  const before = S.current?.conv;
  if (!before) return;
  const rec = PP.undoRecord(before, before);
  const conv = await patchConversation({ project_id: pid });
  if (!conv) return;
  lastMove = { ...rec, spaceId: PP.projectSpace(conv) };
  const mv = PP.movedToast(pid, name);
  toastAction(t(mv.key, mv.vars), t('tab.chat.move_picker.undo'), undoMove);
}

async function undoMove() {
  const m = lastMove;
  const c = S.current?.conv;
  if (!m || !c || c.id !== m.convId) return;
  lastMove = null;
  await patchConversation({ project_id: m.projectId });
}

const spaceTitle = id => {
  const s = id ? spaceById(id) : personalSpace();
  return (s && s.name) || '';
};

export function moveConversation() {
  const c = S.current?.conv;
  if (!c) return;
  const me = S.me?.user_id;
  const groups = PP.groupProjects(PP.movableProjects(S.projects, c, me), allSpaces());
  const bk = modal(`
    <div class="chat-picker-head">
      <button type="button" class="btn btn--ghost" data-close aria-label="${escHtml(t('common.close'))}">×</button>
      <h2 id="chat-move-h">${escHtml(t('tab.chat.move_picker.title'))}</h2>
    </div>
    <input type="search" class="chat-search" data-picker-q placeholder="${escHtml(t('tab.chat.move_picker.search'))}"
      aria-label="${escHtml(t('tab.chat.move_picker.search'))}">
    <div class="chat-picker-list" data-picker-list role="listbox" aria-labelledby="chat-move-h"></div>`);
  bk.querySelector('.modal').setAttribute('aria-labelledby', 'chat-move-h');
  const list = bk.querySelector('[data-picker-list]');
  const row = (id, icon, name, date, sid) => {
    const cur = !!id && id === c.project_id;
    return `<button type="button" class="chat-picker-row" role="option" aria-selected="${escHtml(String(cur))}" data-pid="${escHtml(id || '')}" data-sid="${escHtml(sid || '')}" data-name="${escHtml(name)}">
      <span class="chat-picker-ico">${escHtml(icon)}</span>
      <span class="chat-picker-txt"><span>${escHtml(name)}</span>${date ? `<small>${escHtml(date)}</small>` : ''}</span>
      ${cur ? '<span class="chat-picker-check" aria-hidden="true">✓</span>' : ''}</button>`;
  };
  const head = g => `<div class="chat-picker-group" role="presentation">${escHtml(g.kind === 'personal'
    ? t('tab.chat.move_picker.group_personal')
    : t('tab.chat.move_picker.group_work', { space: g.name || t('app.space.work') }))}</div>`;
  const paint = () => {
    const q = bk.querySelector('[data-picker-q]').value;
    const gs = PP.filterGroups(groups, q);
    list.innerHTML = (PP.showNone(c, q) ? row('', '📂', t('tab.chat.project.none'), '', '') : '')
      + gs.map(g => head(g) + g.projects.map(p => row(p.id, p.icon || '📁', p.name || '',
        PP.dateLabel(p.updated_at, document.documentElement.lang), g.id)).join('')).join('')
      + (gs.length ? '' : `<p class="chat-muted">${escHtml(t('tab.chat.move_picker.empty'))}</p>`);
  };
  paint();
  bk.querySelector('[data-picker-q]').oninput = paint;
  bk.querySelector('[data-close]').onclick = () => bk.remove();
  const fromSid = PP.projectSpace(c);
  const shared = PP.isSourceShared(c);
  // the destination's other members: unknown (null) when the list cannot be read, which asks for the confirmation
  const othersOf = async sid => {
    if (!sid) return 0;
    try {
      const d = await api(`/v1/spaces/${encodeURIComponent(sid)}/members`, { space: false });
      return PP.otherMembers(d && d.members, me);
    } catch { return null; }
  };
  const confirmBox = (kind, space, go) => {
    list.innerHTML = `<div class="chat-picker-confirm"><p>${escHtml(t(kind === 'leave'
      ? 'tab.chat.move_picker.confirm_leave' : 'tab.chat.move_picker.confirm_enter', { space }))}</p>
      <div class="chat-form-actions"><button type="button" class="btn" data-no>${escHtml(t('common.cancel'))}</button>
      <button type="button" class="btn btn--primary" data-yes>${escHtml(t('tab.chat.move_picker.confirm_yes'))}</button></div></div>`;
    list.querySelector('[data-no]').onclick = paint;
    list.querySelector('[data-yes]').onclick = () => { bk.remove(); go(); };
  };
  list.onclick = async e => {
    const b = e.target.closest('[data-pid]');
    if (!b) return;
    const pid = b.dataset.pid || null;
    const name = b.dataset.name || '';
    if (pid === (c.project_id || null)) { bk.remove(); return; }
    // «No project» of a chat moved across spaces goes back to its origin space: that is the destination
    const toSid = pid ? (b.dataset.sid || '') : (c.origin ? String(c.origin.space_id || '') : fromSid);
    const args = { fromSpaceId: fromSid, toSpaceId: toSid, sourceShared: shared,
      destOtherMembers: toSid === fromSid || !toSid ? 0 : undefined };
    if (args.destOtherMembers === undefined && !(shared && fromSid)) {
      b.disabled = true;
      args.destOtherMembers = await othersOf(toSid);
      b.disabled = false;
    }
    const kind = PP.confirmationKind(args);
    if (!kind) { bk.remove(); moveTo(pid, name); return; }
    confirmBox(kind, spaceTitle(kind === 'leave' ? fromSid : toSid), () => moveTo(pid, name));
  };
  bk.querySelector('[data-picker-q]').focus();
}

export async function deleteConversation() {
  const c = S.current?.conv;
  const code = !!codeView();
  if (!c || !confirm(code ? t('tab.chat.code.delete_confirm')
    : t('tab.chat.delete_confirm', { title: c.title || t('tab.chat.untitled') }))) return;
  try {
    // SPEC §91: a Code conversation — its session (and workspace) goes, the chat to the bin
    if (code) await codeUi.deleteSession();
    await assist(`/v1/history/conversations/${encodeURIComponent(c.id)}`, { method: 'DELETE' });
    toast(t('tab.chat.deleted'));
    // in a work space the empty chat stays in the same project, no picker
    if (viewSpace()) newChat(c.project_id || null, { noProject: true }); else newChat();
    loadConversations(); loadCounts(); loadProjects();
  } catch (e) { toast(errorText(e)); }
}

export async function exportConversation() {
  const c = S.current?.conv;
  if (!c) return;
  try {
    const res = await assist(`/v1/history/conversations/${encodeURIComponent(c.id)}/export?format=markdown`, { raw: true });
    const blob = await res.blob();
    const a = document.createElement('a');
    a.href = URL.createObjectURL(blob);
    a.download = exportName(c.title, c.id);
    document.body.appendChild(a); a.click(); a.remove();
    setTimeout(() => URL.revokeObjectURL(a.href), 2000);
  } catch (e) { toast(errorText(e)); }
}

// ── projects ─────────────────────────────────────────────────────────────────
export function projectForm(p) {
  const editing = !!p;
  const isManaged = editing && p.managed;
  const owners = [S.me.user_id].concat((S.me.scope || []).filter(s => s !== S.me.user_id &&
    S.me.declared_scope && S.me.declared_scope.split('+').includes(s)));
  const ownerOptions = owners.map(o => `<option value="${escHtml(o)}">${escHtml(o)}</option>`).join('');
  const ownerSel = !editing && owners.length > 1
    ? `<label class="chat-field"><span>${escHtml(t('tab.chat.project.owner'))}</span>
         <select name="owner">` + ownerOptions + '</select></label>'
    : '';
  const accent = getComputedStyle(document.documentElement).getPropertyValue('--accent').trim();
  const colorValue = /^#[0-9a-fA-F]{6}$/.test(p?.color || '') ? p.color
    : (/^#[0-9a-fA-F]{6}$/.test(accent) ? accent : '');
  const managedNote = isManaged ? '<small class="chat-muted">' + escHtml(t('tab.chat.project.managed_note')) + '</small>' : '';
  const bk = modal(`
    <h2 id="chat-proj-h">${escHtml(t(editing ? 'tab.chat.project.edit' : 'tab.chat.project.new'))}</h2>
    <form class="chat-form" data-form="project">
      <label class="chat-field"><span>${escHtml(t('tab.chat.project.name'))}</span>
        <input name="name" maxlength="120" required value="${escHtml(p?.name || '')}"${isManaged ? ' readonly' : ''}></label>
      <label class="chat-field"><span>${escHtml(t('tab.chat.project.description'))}</span>
        <input name="description" maxlength="2000" value="${escHtml(p?.description || '')}"></label>
      <label class="chat-field"><span>${escHtml(t('tab.chat.project.instructions'))}</span>
        <textarea name="instructions" rows="6" maxlength="8000"
          placeholder="${escHtml(t('tab.chat.project.instructions_hint'))}">${escHtml(p?.instructions || '')}</textarea></label>
      <div class="chat-field"><span>${escHtml(t('tab.chat.project.icon'))}</span>
        <div class="chat-icon-pick" role="radiogroup" aria-label="${escHtml(t('tab.chat.project.icon'))}">`
        + PROJECT_ICONS.map(i => `<button type="button" role="radio" class="chat-icon-opt" data-icon="${escHtml(i)}"
          aria-checked="${i === (p?.icon || '')}">${escHtml(i)}</button>`).join('')
        + `</div><input type="hidden" name="icon" value="${escHtml(p?.icon || '')}"></div>
      <label class="chat-field chat-field--row"><span>${escHtml(t('tab.chat.project.color'))}</span>
        <input type="color" name="color" value="${escHtml(colorValue)}"${isManaged ? ' disabled' : ''}></label>
      ` + projectAgentField(p) + ownerSel + `
      <label class="chat-field" data-brain-field hidden><span>${escHtml(t('tab.chat.project.brain'))}</span>
        <select name="brain_project"></select>
        <small class="chat-muted chat-muted--s">${escHtml(t('tab.chat.project.brain_hint'))}</small></label>
      <div class="chat-field pf-field" data-pf-field hidden></div>
      ` + managedNote + `
      <div class="chat-form-actions">
        ` + (editing && !isManaged ? `<button type="button" class="btn btn--danger" data-del>${escHtml(t('tab.chat.project.delete'))}</button>` : '') + `
        <span class="chat-grow"></span>
        <button type="button" class="btn" data-close>${escHtml(t('common.cancel'))}</button>
        <button class="btn btn--primary">${escHtml(t('common.save'))}</button>
      </div>
    </form>`);
  bk.querySelector('.modal').setAttribute('aria-labelledby', 'chat-proj-h');
  bk.querySelector('[data-close]').onclick = () => bk.remove();
  bk.querySelector('input[name=name]').focus();
  // icon: a tap picks, a second tap on the same one clears it
  const iconInput = bk.querySelector('input[name=icon]');
  bk.querySelectorAll('.chat-icon-opt').forEach(b => b.onclick = () => {
    iconInput.value = pickIcon(iconInput.value, b.dataset.icon);
    bk.querySelectorAll('.chat-icon-opt').forEach(o => o.setAttribute('aria-checked', String(o.dataset.icon === iconInput.value)));
  });
  const ownerSelect = bk.querySelector('select[name=owner]');
  const brainSel = linkableToProject(p) ? bk.querySelector('select[name=brain_project]') : null;
  if (brainSel) fillBrainProjects(brainSel, p);
  // SPEC §98: a managed folder's folders are its ERI Work project's: shown, not edited
  const folderFieldEl = bk.querySelector('[data-pf-field]');
  const folderField = isManaged ? null : pf.mountFolderField(folderFieldEl, {
    folders: p?.knowledge_folders || [],
    ownerOf: () => (editing ? p.owner : (ownerSelect?.value || S.me.user_id)),
  });
  if (isManaged && (p.knowledge_folders || []).length) {
    folderFieldEl.innerHTML = '<div class="pf-chips">' + p.knowledge_folders.map(f =>
      `<span class="pf-chip">${escHtml(f.path || '')}</span>`).join('') + '</div>';
    folderFieldEl.hidden = false;
  }
  bk.querySelector('[data-del]')?.addEventListener('click', async () => {
    if (!confirm(t('tab.chat.project.delete_confirm', { name: p.name }))) return;
    try {
      await assist(`/v1/history/projects/${encodeURIComponent(p.id)}`, { method: 'DELETE' });
      bk.remove();
      if (S.projectId === p.id) S.projectId = null;
      if (S.viewProject === p.id) showView('projects');
      refreshLists();
    } catch (e) { toast(errorText(e)); }
  });
  bk.querySelector('form').onsubmit = async e => {
    e.preventDefault();
    const f = new FormData(e.target);
    // SPEC §98: name, colour and folders of a managed folder are not sent
    const body = { description: String(f.get('description') || ''),
                   instructions: String(f.get('instructions') || '') };
    if (!isManaged) {
      body.name = String(f.get('name') || '').trim();
      body.color = String(f.get('color') || '') || null;
      // "" clears it on an edit (SPEC §21.8); a new folder simply has none
      body.icon = iconForSave(String(f.get('icon') || ''), editing);
      body.knowledge_folders = folderField.value();
    }
    if (!editing && f.get('owner')) body.owner = String(f.get('owner'));
    // SPEC §22: new chats of the project start with this agent ('' = the assistant)
    body.default_agent_id = String(f.get('default_agent') || '') || null;
    // SPEC §54.3 (M4): the first-class project this personal folder belongs to,
    // so that «Sposta in…» moves its chats with it (SPEC §57)
    if (brainSel && !brainSel.disabled && brainSel.value !== (p.brain_project_id || '')) {
      body.brain_project_id = brainSel.value;
    }
    try {
      const saved = editing
        ? await assist(`/v1/history/projects/${encodeURIComponent(p.id)}`, { method: 'PATCH', body })
        : await assist('/v1/history/projects', { body });
      bk.remove();
      await loadProjects();
      openProject(saved.id);
    } catch (err) { toast(errorText(err)); }
  };
}

/** A personal folder of mine can be linked to one of my projects (spaces on). */
function linkableToProject(p) {
  return !!p && !p.system && !viewSpace() && !SC.projectSpaceId(p) && spacesEnabled() && !!personalSpace()
    && p.owner === S.me?.user_id;
}

async function fillBrainProjects(sel, p) {
  const field = sel.closest('[data-brain-field]');
  let list = [];
  try {
    const d = await api(`/v1/spaces/${encodeURIComponent(personalSpace().id)}/projects`, { space: false });
    list = (d.projects || []).filter(x => x.status !== 'archived');
  } catch { return; }
  if (!list.length || !sel.isConnected) return;
  const cur = p.brain_project_id || '';
  sel.innerHTML = `<option value="">${escHtml(t('tab.chat.project.brain_none'))}</option>`
    + list.map(x => `<option value="${escHtml(x.id)}"${x.id === cur ? ' selected' : ''}>${escHtml(x.name || x.slug)}</option>`).join('');
  field.hidden = false;
}

/** The folders the open chat (or the new one) works with: its project's and its own (SPEC §21.11). */
export function chatFolders() {
  const c = S.current?.conv;
  const p = projectById(c ? c.project_id : S.projectId);
  return c ? mergedFolders(p, c) : mergedFolders(p, null, S.pendingFolders);
}

/** «File» of the open chat (its project's folders and its own), in a dialog. */
export function chatFilesModal() {
  const c = S.current?.conv;
  const folders = chatFolders();
  if (!c || !folders.length) return;
  const bk = modal(`<div class="pf-modal"></div>
    <div class="chat-form-actions"><span class="chat-grow"></span>
      <button type="button" class="btn" data-close>${escHtml(t('common.close'))}</button></div>`);
  bk.querySelector('.modal').classList.add('pf-modal-wide');
  bk.querySelector('[data-close]').onclick = () => bk.remove();
  pf.filesSection(bk.querySelector('.pf-modal'), { id: c.id, knowledge_folders: folders },
                  { scope: scopeOf('conversation', c.id), title: t('tab.chat.pf.chat_files_title') });
}

/** «Collega cartella…» for this chat: a new chat keeps the list until it is created. */
export function linkChatFolder() {
  const c = S.current?.conv;
  if (c?.read_only) return;
  const p = projectById(c ? c.project_id : S.projectId);
  if (chatFolders().length >= MAX_FOLDERS) { toast(t('tab.chat.pf.full')); return; }
  pf.openPicker({
    owner: c?.owner || p?.owner || S.me?.user_id || '',
    title: t('tab.chat.pf.link_chat'),
    onChoose: (path, provider) => {
      if (c) patchConversation({ knowledge_folders: addFolder(c.knowledge_folders, path, provider) });
      else { S.pendingFolders = addFolder(S.pendingFolders, path, provider); renderHead(); }
    },
  });
}

export function unlinkChatFolder(path, provider) {
  const c = S.current?.conv;
  if (c) patchConversation({ knowledge_folders: removeFolder(c.knowledge_folders, path, provider) });
  else { S.pendingFolders = removeFolder(S.pendingFolders, path, provider); renderHead(); }
}

/** The project form's «Default agent» select (self-contained: one field). */
function projectAgentField(p) {
  const cur = p?.default_agent_id || '';
  const opts = [`<option value="">${escHtml(assistantName())}</option>`]
    .concat(pickerAgents(S.agents, S.me?.user_id).map(a =>
      `<option value="${escHtml(a.id)}"${a.id === cur ? ' selected' : ''}>${escHtml(agentGlyph(a) + ' ' + a.name)}</option>`));
  return `<label class="chat-field"><span>${escHtml(t('tab.chat.project.default_agent'))}</span>
      <select name="default_agent">` + opts.join('') + `</select>
      <small class="chat-muted chat-muted--s">${escHtml(t('tab.chat.project.default_agent_hint'))}</small></label>`;
}

// ── drawer (narrow screens) ──────────────────────────────────────────────────
// On a wide screen the column is docked beside the chat (open by default, the choice is kept per device);
// below DOCK_MIN_PX it is a drawer over it, as before. Opening a chat never closes the dock.
export const dockMq = typeof matchMedia === 'function' ? matchMedia(`(min-width: ${DOCK_MIN_PX}px)`) : null;
const wideNow = () => (dockMq ? dockMq.matches : dockWide(typeof innerWidth === 'number' ? innerWidth : 0));
const isMac = () => /mac|iphone|ipad/i.test((typeof navigator !== 'undefined' && navigator.platform) || '');

/** The «menu» button of a header: shows the history column (a drawer, or the dock when it is hidden). */
export function menuButton() {
  const label = `${t('tab.chat.history')} (${dockShortcutLabel(isMac())})`;
  return `<button type="button" class="chat-icon chat-menu" data-act="side-open" aria-controls="chat-side"
      aria-expanded="${escHtml(String(menuExpanded(wideNow(), S.dock, S.sideOpen)))}"
      aria-label="${escHtml(t('tab.chat.history'))}" title="${escHtml(label)}">${icon('menu', { size: 19 })}</button>`;
}

/** Paints the dock/drawer state on the DOM (idempotent). */
export function applyDock() {
  const wide = wideNow();
  const chat = root?.querySelector('.chat');
  if (!chat) return;
  chat.setAttribute('data-dock', S.dock ? 'open' : 'closed');
  const side = chat.querySelector('.chat-side');
  const hidden = wide && !S.dock;
  if (side) { side.inert = hidden; if (hidden) side.setAttribute('aria-hidden', 'true'); else side.removeAttribute('aria-hidden'); }
  const exp = String(menuExpanded(wide, S.dock, S.sideOpen));
  root.querySelectorAll('.chat-menu').forEach(b => b.setAttribute('aria-expanded', exp));
}
function setDock(open, { focus = false } = {}) {
  S.dock = !!open;
  try { localStorage.setItem(DOCK_KEY, dockValue(S.dock)); } catch { /* private mode: lasts the page */ }
  applyDock();
  if (focus) {
    const to = S.dock ? root?.querySelector('.chat-side [data-act="new"]')
      : [...(root?.querySelectorAll('.chat-menu') || [])].find(b => b.offsetParent !== null);
    to?.focus();
  }
}
let dockShortcutHooked = false;
/** ⌘/Ctrl + \ anywhere on the page (the chat has focus only after a click on a control). */
export function hookDockShortcut() {
  if (dockShortcutHooked || typeof document === 'undefined') return;
  dockShortcutHooked = true;
  document.addEventListener('keydown', e => {
    if (!alive() || e.isComposing || !isDockShortcut(e)) return;
    e.preventDefault(); openSide();
  });
}
export function openSide() {
  if (wideNow()) { setDock(!S.dock, { focus: true }); return; }
  S.sideOpen = true; root?.querySelector('.chat')?.setAttribute('data-side', 'open'); applyDock();
}
/** Closes the drawer (narrow); on a wide screen the dock stays: opening a chat must not hide the list. */
export function closeSide() {
  S.sideOpen = false; root?.querySelector('.chat')?.setAttribute('data-side', 'closed'); applyDock();
}
/** The «✕» of the column: collapses the dock on a wide screen, closes the drawer on a narrow one. */
export function dismissSide() { if (wideNow()) setDock(false, { focus: true }); else closeSide(); }
