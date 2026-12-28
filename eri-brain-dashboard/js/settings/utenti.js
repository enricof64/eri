// SPDX-License-Identifier: MPL-2.0
/** Impostazioni → Utenti: the user registry (create, groups, persona, admin, deactivate) and the per-user service editor. */
import { api, errMessage } from '../api.js';
import { escHtml, modal, spinner, toast } from '../ui.js';
import { loadUsers, state } from '../app.js';
import { t } from '../i18n.js';
import { S, getMe, sect } from './core.js';
import { renderConnectorForms } from './connector-forms.js';

// ── 3. Utenti (administration) ───────────────────────────────────────────────
export async function renderUtenti(body) {
  body.innerHTML = `
    ${sect(t('tab.sistema.users.title'), `
      <div id="users-admin-list">${spinner()}</div>
      <div class="set-form-row">
        <input class="search-input set-w-id" id="nu-id" type="text" placeholder="user_id"
               aria-label="user_id">
        <input class="search-input set-w-name" id="nu-name" type="text"
               placeholder="${escHtml(t('tab.sistema.users.display_name'))}"
               aria-label="${escHtml(t('tab.sistema.users.display_name'))}">
        <select class="search-input set-w-kind" id="nu-kind"
                aria-label="${escHtml(t('tab.sistema.users.kind_aria'))}">
          <option value="human">${escHtml(t('user.kind.human'))}</option>
          <option value="shared">${escHtml(t('user.kind.shared'))}</option>
          <option value="agent">${escHtml(t('user.kind.agent'))}</option>
        </select>
        <input class="search-input set-w-mail" id="nu-email" type="text"
               placeholder="${escHtml(t('tab.sistema.users.oidc_email'))}"
               aria-label="${escHtml(t('tab.sistema.users.oidc_email'))}">
        <label class="set-inline-label">
          <input type="checkbox" id="nu-admin"> ${escHtml(t('tab.sistema.users.admin'))}
        </label>
        <button class="btn btn-primary btn-sm" data-action="create-user">${escHtml(t('tab.sistema.users.create'))}</button>
      </div>
      <div class="settings-note">${escHtml(t('tab.sistema.users.note'))}</div>`)}

    ${sect(t('tab.sistema.other_links.title'), `
      <div class="set-form-row set-form-row--top">
        <label class="settings-dim" for="svc-user">${escHtml(t('tab.sistema.col.user'))}</label>
        <select class="search-input set-w-user" id="svc-user"></select>
      </div>
      <div id="svc-list">${spinner()}</div>`)}

    <div class="settings-note">${escHtml(t('tab.sistema.shared_svc.moved'))}</div>
    <div data-second-factor-policy></div>`;

  // the second-factor policy (off / administrators / everyone): drawn on its own, a slow call never delays the list
  import('./second-factor-card.js').then(m => m.mountSecondFactorPolicy(body.querySelector('[data-second-factor-policy]'))).catch(() => {});
  await loadUsersAdmin();
  await initServiceEditor();
}

async function initServiceEditor() {
  const sel = S.root?.querySelector('#svc-user');
  if (!sel) return;
  // We do not lean on state.users: if the registry has not been loaded yet that
  // list is empty, the picker is left without a value and the list spins on nothing.
  let users = [];
  try {
    users = (await api('/v1/users/?active=true')).results || [];
  } catch {
    users = state.users || [];
  }
  // Another person's modules are reached only through «Configura come» (recorded session).
  const selfId = (await getMe()).user_id;
  // the person herself and the assistant agents (not people: nobody to configure as)
  users = users.filter(u => u.user_id === selfId || u.kind === 'agent');
  const list = S.root?.querySelector('#svc-list');
  if (!users.length) {
    sel.innerHTML = `<option value="">${escHtml(t('tab.sistema.users.none'))}</option>`;
    if (list) list.innerHTML = `<div class="settings-note">${escHtml(t('tab.sistema.users.registry_down'))}</div>`;
    return;
  }
  sel.innerHTML = users.map(u =>
    `<option value="${escHtml(u.user_id)}">${escHtml(u.user_id)} — ${escHtml(u.display_name)}</option>`).join('');
  const self = (await getMe()).user_id;
  sel.value = users.some(u => u.user_id === self) ? self : users[0].user_id;   // opens on the signed-in person
  sel.addEventListener('change', () => renderConnectorForms(sel.value, list));
  await renderConnectorForms(sel.value, list);
}

// ── Users admin ──────────────────────────────────────────────────────────────
async function loadUsersAdmin() {
  const el = S.root?.querySelector('#users-admin-list');
  if (!el) return;
  try {
    const d = await api('/v1/users/');
    const all = d.results || [];
    const sharedIds = all.filter(u => u.kind === 'shared' && u.active).map(u => u.user_id);

    el.innerHTML = all.map(u => {
      const icon = u.kind === 'agent' ? '🤖 ' : u.kind === 'shared' ? '⚭ ' : '';
      const membStr = u.memberships?.length
        ? `<span class="settings-dim"> · ${escHtml(t('tab.sistema.users.groups', { list: u.memberships.join(', ') }))}</span>` : '';
      const emailStr = u.emails?.length
        ? `<span class="settings-dim"> · ${escHtml(u.emails.join(', '))}</span>` : '';
      const svcStr = u.services?.length
        ? `<span class="settings-dim"> · ${escHtml(t('tab.sistema.users.services', { list: u.services.join(', ') }))}</span>` : '';

      // data-current / data-shared carry JSON: escHtml to survive the attribute
      const grpBtn = u.kind !== 'shared'
        ? `<button class="btn btn-sm" data-action="edit-groups"
              data-uid="${escHtml(u.user_id)}"
              data-current="${escHtml(JSON.stringify(u.memberships || []))}"
              data-shared="${escHtml(JSON.stringify(sharedIds))}">${escHtml(t('tab.sistema.users.groups_btn'))}</button>`
        : '';
      const personaBtn = `<button class="btn btn-sm" data-action="edit-persona"
          data-uid="${escHtml(u.user_id)}">${escHtml(t('tab.sistema.users.persona_btn'))}</button>`;
      const adminBtn = u.kind === 'human'
        ? `<button class="btn btn-sm" data-action="toggle-admin"
              data-uid="${escHtml(u.user_id)}" data-to="${u.is_admin ? '0' : '1'}"
              title="${escHtml(t(u.is_admin ? 'tab.sistema.users.revoke_admin_hint' : 'tab.sistema.users.make_admin_hint'))}"
              >${escHtml(t(u.is_admin ? 'tab.sistema.users.revoke_admin' : 'tab.sistema.users.make_admin'))}</button>`
        : '';
      const statusBtn = u.active && !u.is_primary
        ? `<button class="btn btn-sm btn-danger" data-action="deactivate-user"
              data-uid="${escHtml(u.user_id)}">${escHtml(t('tab.sistema.users.deactivate'))}</button>`
        : (!u.active
          ? `<button class="btn btn-sm" data-action="reactivate-user"
                data-uid="${escHtml(u.user_id)}">${escHtml(t('tab.sistema.users.reactivate'))}</button>`
          : '');

      // 26px avatar + mono id, as the spec asks for the USER table. The initial is
      // of the display name, not of the id: it is the one recognised at a glance. The
      // `kind` glyph stays next to the id because it tells a person from a group or an
      // agent, which is the information this row exists for.
      return `<div class="settings-row settings-row--center${u.active ? '' : ' usr-off'}">
        <span class="settings-key settings-key--auto usr-head">
          <span class="usr-avatar" aria-hidden="true">${escHtml(String(u.display_name || u.user_id).slice(0, 1))}</span>
          <span class="usr-id">${escHtml(icon)}${escHtml(u.user_id)}${u.is_primary ? ' ★' : ''}</span>
        </span>
        <span class="settings-val">
          ${escHtml(u.display_name)}
          <span class="settings-cyan">[${escHtml(t(`user.kind.${u.kind}`, null, u.kind))}]</span>
          ${u.is_admin ? `<span class="settings-warn"> ⚿ ${escHtml(t('tab.sistema.users.admin_badge'))}</span>` : ''}
          ${membStr}${emailStr}${svcStr}
        </span>
        <span class="usr-actions">${grpBtn}${personaBtn}${adminBtn}${statusBtn}</span>
      </div>`;
    }).join('');
  } catch (e) {
    el.innerHTML = `<div class="settings-err">
      ${escHtml(t('tab.sistema.users.registry_error', { message: String(e) }))}</div>`;
  }
}

export async function createRegistryUser() {
  const uid = S.root.querySelector('#nu-id')?.value.trim().toLowerCase();
  const name = S.root.querySelector('#nu-name')?.value.trim();
  const kind = S.root.querySelector('#nu-kind')?.value;
  const email = S.root.querySelector('#nu-email')?.value.trim();
  const isAdmin = !!S.root.querySelector('#nu-admin')?.checked;
  if (!uid || !name) { toast(t('tab.sistema.users.id_name_required')); return; }
  const sharedIds = state.users.filter(u => u.kind === 'shared').map(u => u.user_id);
  const body = {
    user_id: uid, display_name: name, kind,
    emails: email ? [email] : [],
    is_admin: isAdmin,
    memberships: kind === 'human' ? sharedIds.slice(0, 1) : [],
  };
  try {
    await api('/v1/users/', { body });
    toast(t('tab.sistema.users.created', { user: uid }));
    ['#nu-id', '#nu-name', '#nu-email'].forEach(sel => {
      const el = S.root.querySelector(sel); if (el) el.value = '';
    });
    const ad = S.root.querySelector('#nu-admin'); if (ad) ad.checked = false;
    await loadUsers();
    await loadUsersAdmin();
  } catch (e) { toast(t('tab.sistema.error', { message: errMessage(e) })); }
}

export async function openEditGroupsModal(uid, currentRaw, sharedRaw) {
  let current, sharedIds;
  try { current = JSON.parse(currentRaw); } catch { current = []; }
  try { sharedIds = JSON.parse(sharedRaw); } catch { sharedIds = []; }
  if (!sharedIds.length) { toast(t('tab.sistema.users.no_shared_groups')); return; }

  const checks = sharedIds.map(gid => {
    const on = current.includes(gid);
    return `
    <label class="set-inline-label set-check-row">
      <input type="checkbox" name="grp" value="${escHtml(gid)}" ${on ? 'checked' : ''}>
      <span>${escHtml(gid)}</span>
    </label>`;
  }).join('');

  const bk = modal(`
    <h2 id="edit-groups-title" style="margin-bottom:var(--s-4)">${escHtml(t('tab.sistema.users.groups_of', { user: uid }))}</h2>
    <div style="margin-bottom:var(--s-4)">${checks}</div>
    <div style="display:flex;gap:var(--s-2);justify-content:flex-end">
      <button class="btn" data-action="modal-cancel">${escHtml(t('common.cancel'))}</button>
      <button class="btn btn--primary" data-action="modal-save-groups">${escHtml(t('common.save'))}</button>
    </div>`);
  bk.querySelector('.modal').setAttribute('aria-labelledby', 'edit-groups-title');

  bk.addEventListener('click', async e => {
    if (e.target.closest('[data-action="modal-cancel"]')) { bk.remove(); return; }
    if (e.target.closest('[data-action="modal-save-groups"]')) {
      const memberships = [...bk.querySelectorAll('input[name="grp"]:checked')].map(cb => cb.value);
      try {
        await api(`/v1/users/${uid}`, { method: 'PATCH', body: { memberships } });
        toast(t('tab.sistema.users.groups_saved'));
        bk.remove();
        await loadUsers();
        await loadUsersAdmin();
      } catch (err) { toast(t('tab.sistema.error', { message: errMessage(err) })); }
    }
  });
}

export async function openEditPersonaModal(uid) {
  let currentPersona = '';
  try {
    const d = await api('/v1/users/');
    currentPersona = (d.results || []).find(x => x.user_id === uid)?.persona_prompt || '';
  } catch {}

  const bk = modal(`
    <h2 id="edit-persona-title" style="margin-bottom:var(--s-4)">${escHtml(t('tab.sistema.persona.title', { user: uid }))}</h2>
    <p class="settings-note">${escHtml(t('tab.sistema.persona.note'))}</p>
    <textarea id="persona-textarea" rows="6"
              style="width:100%;resize:vertical;margin-bottom:var(--s-4)"
              aria-label="${escHtml(t('tab.sistema.persona.aria'))}">${escHtml(currentPersona)}</textarea>
    <div style="display:flex;gap:var(--s-2);justify-content:flex-end">
      <button class="btn" data-action="modal-cancel">${escHtml(t('common.cancel'))}</button>
      <button class="btn btn--primary" data-action="modal-save-persona">${escHtml(t('common.save'))}</button>
    </div>`);
  bk.querySelector('.modal').setAttribute('aria-labelledby', 'edit-persona-title');
  setTimeout(() => bk.querySelector('#persona-textarea')?.focus(), 50);

  bk.addEventListener('click', async e => {
    if (e.target.closest('[data-action="modal-cancel"]')) { bk.remove(); return; }
    if (e.target.closest('[data-action="modal-save-persona"]')) {
      const persona_prompt = bk.querySelector('#persona-textarea')?.value.trim() || null;
      try {
        await api(`/v1/users/${uid}`, { method: 'PATCH', body: { persona_prompt } });
        toast(t('tab.sistema.persona.saved'));
        bk.remove();
        await loadUsersAdmin();
      } catch (err) { toast(t('tab.sistema.error', { message: errMessage(err) })); }
    }
  });
}

export async function toggleAdmin(uid, to) {
  try {
    await api(`/v1/users/${uid}`, { method: 'PATCH', body: { is_admin: to } });
    toast(t(to ? 'tab.sistema.users.now_admin' : 'tab.sistema.users.no_longer_admin', { user: uid }));
    await loadUsersAdmin();
  } catch (e) { toast(t('tab.sistema.error', { message: errMessage(e) })); }
}

export async function deactivateUser(uid) {
  if (!confirm(t('tab.sistema.users.confirm_deactivate', { user: uid }))) return;
  try {
    await api(`/v1/users/${uid}`, { method: 'DELETE' });
    toast(t('tab.sistema.users.deactivated', { user: uid }));
    await loadUsers();
    await loadUsersAdmin();
  } catch (e) { toast(t('tab.sistema.error', { message: errMessage(e) })); }
}

export async function reactivateUser(uid) {
  try {
    await api(`/v1/users/${uid}`, { method: 'PATCH', body: { active: true } });
    toast(t('tab.sistema.users.reactivated', { user: uid }));
    await loadUsers();
    await loadUsersAdmin();
  } catch (e) { toast(t('tab.sistema.error', { message: errMessage(e) })); }
}
