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
  ROLES, canShare, chipNames, hasRoom, errorKey, sharesUrl, answerUrl, candidatesUrl, matchPeople,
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

function roleSelect() {
  return '<select name="role">' + ROLES.map(r => '<option value="' + r + '">' + escHtml(roleLabel(r)) + '</option>').join('') + '</select>';
}

function inviteButton(disabled) {
  return '<button type="submit" class="btn btn--primary"' + (disabled ? ' disabled' : '') + '>' + escHtml(t('tab.chat.shared.invite')) + '</button>';
}

/** Free text: only when the list of people could not be read (an older server, a network error). */
function inviteForm() {
  const hint = escHtml(t('tab.chat.shared.invite_hint'));
  return '<form class="shared-invite" autocomplete="off">'
    + '<input type="text" name="who" required aria-label="' + hint + '" placeholder="' + hint + '">'
    + roleSelect() + inviteButton(false) + '</form>';
}

/** The rows of the picker: display name + user name; the chosen one is marked. */
function peopleRows(people, query, chosen) {
  const list = matchPeople(people, query);
  if (!list.length) return '<li class="shared-meta">' + escHtml(t('tab.chat.shared.people_no_match')) + '</li>';
  return list.map(x => '<li><button type="button" class="shared-person" role="option" data-person="' + escHtml(x.user_id)
    + '" aria-selected="' + (x.user_id === chosen ? 'true' : 'false') + '">'
    + '<span class="shared-name">' + escHtml(x.name || x.user_id) + '</span>'
    + '<span class="shared-meta">' + escHtml(x.user_id) + '</span></button></li>').join('');
}

/** The picker: a search field filtering as you type, the list of people to tap, the role and the Invite button. */
function invitePicker(people) {
  if (!people.length) return '<p class="shared-meta">' + escHtml(t('tab.chat.shared.people_none')) + '</p>';
  const hint = escHtml(t('tab.chat.shared.people_search'));
  return '<form class="shared-invite shared-picker" autocomplete="off">'
    + '<input type="search" name="q" aria-label="' + hint + '" placeholder="' + hint + '">'
    + '<ul class="shared-people" role="listbox">' + peopleRows(people, '', '') + '</ul>'
    + roleSelect() + inviteButton(true) + '</form>';
}

function sheetHtml(sh, err, people) {
  const owner = sh.role === 'owner';
  let invite = '';
  if (owner) invite = hasRoom(sh) ? (people ? invitePicker(people) : inviteForm()) : '<p class="shared-meta">' + escHtml(t('tab.chat.shared.err.full')) + '</p>';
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
  // the people the owner can invite: a failure (old server, network) leaves the typed-name field instead
  let people = null;
  if (sh.role === 'owner') {
    try { people = (await D.assist(candidatesUrl(project.id))).people || null; } catch { people = null; }
  }
  const bk = D.modal('');
  bk.querySelector('.modal').setAttribute('aria-labelledby', 'shared-h');
  const draw = err => {
    bk.querySelector('.modal').innerHTML = sheetHtml(sh, err, people);
    bk.querySelector('[data-close]').onclick = () => bk.remove();
    const run = async (fn) => {
      try {
        await fn(); sh = await D.assist(sharesUrl(project.id)); onChange(sh);
        if (people) { try { people = (await D.assist(candidatesUrl(project.id))).people || null; } catch { /* keep the list */ } }
        draw('');
      } catch (e) { draw(failText(e)); }
    };
    const form = bk.querySelector('.shared-invite');
    let chosen = '';
    if (form && people) {
      const ul = form.querySelector('.shared-people');
      const go = form.querySelector('button[type=submit]');
      const paint = () => { ul.innerHTML = peopleRows(people, form.q.value, chosen); go.disabled = !chosen; };
      form.q.addEventListener('input', paint);
      ul.addEventListener('click', ev => {
        const b = ev.target.closest('[data-person]');
        if (!b) return;
        chosen = chosen === b.dataset.person ? '' : b.dataset.person;
        paint();
      });
    }
    form?.addEventListener('submit', ev => {
      ev.preventDefault();
      const who = people ? chosen : form.who.value.trim().toLowerCase();
      if (!who) return;
      run(() => D.assist(sharesUrl(project.id), { body: { user_id: who, role: form.role.value } }));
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
