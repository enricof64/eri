// SPDX-License-Identifier: AGPL-3.0-only
/**
 * Shared chat folders in the web chat and the desktop app (SPEC §805) — the DOM part, small pieces that the
 * folder page hooks in: the «Condividi…» entry (`shareMenuEntry`), the «Condivisa con …» chip under the title
 * (`chipHtml`), the dialog with members and roles (`openShareDialog`), the «visible to everyone» banner above
 * the composer (`bannerHtml`) and the invitations list (`mountInvitations`). Every name comes from the server's
 * registry and is escaped on render. Pure logic: shared-folders.js.
 *
 * `configure(deps)` once from the chat page: {assist, t, escHtml, toast, modal, errorText, me}.
 */
import {
  ROLES, canShare, chipNames, hasRoom, errorKey, sharesUrl, answerUrl,
} from './shared-folders.js';

let D = null;
export function configure(deps) { D = deps; }

const escHtml = s => D.escHtml(s);
const t = (k, v) => D.t(k, v);
const failText = e => (e && e.code && e.code.startsWith('shared.') ? t(errorKey(e.code)) : D.errorText(e));

/** The ⋮ menu entry for the folder page; null when sharing does not apply (flag off, not the owner...). */
export function shareMenuEntry(project, enabled, onOpen) {
  if (!canShare(project, enabled)) return null;
  return { label: t('tab.chat.shared.menu'), icon: 'person_add', run: () => onOpen(project) };
}

export function chipHtml(project, names = {}) {
  const list = chipNames(project, names);
  if (!list.length) return '';
  return `<button type="button" class="chat-chip shared-chip" data-shared-open="${escHtml(project.id)}">`
    + `${escHtml(t('tab.chat.shared.chip', { names: list.join(', ') }))}</button>`;
}

/** Above the composer of a chat of a shared folder: it is visible to everyone in the folder. */
export function bannerHtml() {
  return `<div class="shared-banner" role="note">${escHtml(t('tab.chat.shared.banner'))}</div>`;
}

const roleLabel = r => t(r === 'viewer' ? 'tab.chat.shared.role.viewer' : 'tab.chat.shared.role.writer');

function memberButtons(m, owner) {
  const flip = m.role === 'viewer' ? 'writer' : 'viewer';
  const btn = (attr, label) => '<button type="button" class="btn" ' + attr + '="' + escHtml(m.user_id) + '">' + escHtml(label) + '</button>';
  if (owner) return btn('data-shared-role', roleLabel(flip)) + btn('data-shared-remove', t('tab.chat.shared.remove'));
  return m.user_id === D.me ? btn('data-shared-remove', t('tab.chat.shared.leave')) : '';
}

function memberRow(m, owner) {
  const state = (m.status === 'invited' ? t('tab.chat.shared.pending') + ' · ' : '') + roleLabel(m.role);
  return '<li class="shared-row" data-uid="' + escHtml(m.user_id) + '">'
    + '<span class="shared-name">' + escHtml(m.name || m.user_id) + '</span>'
    + '<span class="shared-meta">' + escHtml(state) + '</span>' + memberButtons(m, owner) + '</li>';
}

function inviteForm() {
  const hint = escHtml(t('tab.chat.shared.invite_hint'));
  const opts = ROLES.map(r => '<option value="' + r + '">' + escHtml(roleLabel(r)) + '</option>').join('');
  return '<form class="shared-invite" autocomplete="off">'
    + '<input type="text" name="who" required aria-label="' + hint + '" placeholder="' + hint + '">'
    + '<select name="role">' + opts + '</select>'
    + '<button type="submit" class="btn btn--primary">' + escHtml(t('tab.chat.shared.invite')) + '</button></form>';
}

function sheetHtml(sh, err) {
  const owner = sh.role === 'owner';
  let invite = '';
  if (owner) invite = hasRoom(sh) ? inviteForm() : '<p class="shared-meta">' + escHtml(t('tab.chat.shared.err.full')) + '</p>';
  return '<h2 id="shared-h">' + escHtml(t('tab.chat.shared.title')) + '</h2>'
    + '<p class="shared-meta">' + escHtml(t('tab.chat.shared.intro')) + '</p>'
    + '<p class="shared-owner">' + escHtml(t('tab.chat.shared.owner', { name: sh.owner.name || sh.owner.user_id })) + '</p>'
    + '<ul class="shared-list">' + sh.members.map(m => memberRow(m, owner)).join('') + '</ul>' + invite
    + '<p class="shared-err" role="alert">' + escHtml(err || '') + '</p>'
    + '<div class="chat-form-actions"><button type="button" class="btn" data-close>' + escHtml(t('common.close')) + '</button></div>';
}

/** The members dialog of one folder. `onChange(shares)` after every change (the page refreshes its chip). */
export async function openShareDialog(project, onChange = () => {}) {
  let sh;
  try { sh = await D.assist(sharesUrl(project.id)); } catch (e) { D.toast(failText(e)); return; }
  const bk = D.modal('');
  bk.querySelector('.modal').setAttribute('aria-labelledby', 'shared-h');
  const draw = err => {
    bk.querySelector('.modal').innerHTML = sheetHtml(sh, err);
    bk.querySelector('[data-close]').onclick = () => bk.remove();
    const run = async (fn) => {
      try { await fn(); sh = await D.assist(sharesUrl(project.id)); onChange(sh); draw(''); } catch (e) { draw(failText(e)); }
    };
    bk.querySelector('.shared-invite')?.addEventListener('submit', ev => {
      ev.preventDefault();
      const f = ev.target;
      run(() => D.assist(sharesUrl(project.id), { body: { user_id: f.who.value.trim().toLowerCase(), role: f.role.value } }));
    });
    bk.querySelectorAll('[data-shared-role]').forEach(b => b.onclick = () => {
      const m = sh.members.find(x => x.user_id === b.dataset.sharedRole);
      run(() => D.assist(sharesUrl(project.id, m.user_id), { method: 'PATCH', body: { role: m.role === 'viewer' ? 'writer' : 'viewer' } }));
    });
    bk.querySelectorAll('[data-shared-remove]').forEach(b => b.onclick = () => {
      const uid = b.dataset.sharedRemove;
      run(async () => { await D.assist(sharesUrl(project.id, uid), { method: 'DELETE' }); if (uid === D.me) bk.remove(); });
    });
  };
  draw('');
}

function invitationHtml(i) {
  const who = i.invited_by_name || i.invited_by;
  return '<div class="shared-invitation" data-folder="' + escHtml(i.folder_id) + '">'
    + '<p>' + escHtml(t('tab.chat.shared.invitation', { who, folder: i.folder_name })) + '</p>'
    + '<p class="shared-meta">' + escHtml(t('tab.chat.shared.invitation_role', { role: roleLabel(i.role) })) + '</p>'
    + '<button type="button" class="btn btn--primary" data-shared-accept>' + escHtml(t('tab.chat.shared.accept')) + '</button>'
    + '<button type="button" class="btn" data-shared-decline>' + escHtml(t('tab.chat.shared.decline')) + '</button></div>';
}

/** Pending invitations as cards in `el` (empty = nothing drawn). `onAnswer()` after accept/decline. */
export async function mountInvitations(el, onAnswer = () => {}) {
  let list = [];
  try { list = (await D.assist('/v1/history/shared-invitations')).results || []; } catch { list = []; }
  el.hidden = !list.length;
  el.innerHTML = list.map(invitationHtml).join('');
  el.querySelectorAll('.shared-invitation').forEach(card => {
    const id = card.dataset.folder;
    const answer = verb => async () => {
      try { await D.assist(answerUrl(id, verb), { body: {} }); await mountInvitations(el, onAnswer); onAnswer(); }
      catch (e) { D.toast(failText(e)); }
    };
    card.querySelector('[data-shared-accept]').onclick = answer('accept');
    card.querySelector('[data-shared-decline]').onclick = answer('decline');
  });
}
