// SPDX-License-Identifier: AGPL-3.0-only
/** Impostazioni → Gestisci utente: an administrator configures somebody's modules «as her» (recorded session). */
import { api } from '../api.js';
import { escHtml, toast } from '../ui.js';
import { state } from '../app.js';
import { t } from '../i18n.js';
import { sessionStatus, startSession } from '../impersonation.js';
import { HARD_LIMIT_KEYS } from '../impersonation-model.js';
import { defaultTarget, enterableUsers, needsConfirm, sharedSpaces } from '../tabs/gestisci-model.js';
import { getMe, sect } from './core.js';
import { renderAudit, renderConnectorForms } from './connector-forms.js';

// ── Manage user (tab next to «Accessi»: js/tabs/gestisci.js) ────────────────
// An administrator picks a person and sees/edits her linked modules «as her»;
// below, the log of what administrators did on her profile. Whoever does not
// administer sees only their own log. The rules are the server's (mem0-api:
// self_or_admin + brain_admin_audit), here only the view.
export async function renderGestisci(body) {
  const who = await getMe();
  if (!who.is_admin) {
    body.innerHTML = `
      ${sect(t('tab.gestisci.my_audit_title'), `
        <p class="settings-note">${escHtml(t('tab.gestisci.my_audit_note'))}</p>
        <div id="mg-audit"></div>`)}
      <div class="settings-note">${escHtml(t('tab.gestisci.admin_only'))}</div>`;
    await renderAudit(body.querySelector('#mg-audit'), who.user_id);
    return;
  }
  let users = [];
  try {
    users = (await api('/v1/users/?active=true')).results || [];
  } catch { users = state.users || []; }
  // Opens on the signed-in person and loads ONLY her own forms: another
  // person's configuration is read after an explicit «Configure as» (audited).
  manageTarget = defaultTarget(who);
  const others = enterableUsers(users, who);
  const shared = sharedSpaces(users);
  body.innerHTML = `
    ${sect(t('tab.gestisci.title'), `
      <p class="settings-note">${escHtml(t('tab.gestisci.note'))}</p>
      <div class="set-form-row set-form-row--top"><span class="settings-dim">${escHtml(t('tab.gestisci.configuring_self', { user: who.display_name || who.user_id }))}</span></div>
      ${others.length || shared.length ? `<ul class="settings-list" aria-label="${escHtml(t('tab.gestisci.people'))}">${others.map(u => `
        <li class="settings-row"><span class="settings-key">${escHtml(u.display_name || u.user_id)} <span class="settings-dim">(${escHtml(u.user_id)})</span></span>
        <button type="button" class="btn" data-action="mg-enter" data-user="${escHtml(u.user_id)}" data-admin="${needsConfirm(u) ? '1' : ''}">${escHtml(t('tab.gestisci.enter_as', { user: u.display_name || u.user_id }))}</button></li>`).join('')}${shared.map(u => `
        <li class="settings-row"><span class="settings-key">${escHtml(t('tab.gestisci.shared_row', { name: u.display_name || u.user_id }))}</span>
        <button type="button" class="btn" data-action="mg-shared" data-user="${escHtml(u.user_id)}">${escHtml(t('tab.gestisci.configure_shared'))}</button></li>`).join('')}</ul>` : ''}
      <div id="mg-connectors"></div>`)}` + sect(t('tab.gestisci.audit_title'), '<div id="mg-audit"></div>');
  await drawManage(body, manageTarget);
}

export async function drawManage(body, uid) {
  manageTarget = uid;
  await Promise.all([renderConnectorForms(uid, body.querySelector('#mg-connectors')),
    renderAudit(body.querySelector('#mg-audit'), uid)]);
}

// «Configure as <person>» (SPEC 321): the explicit act that opens a recorded,
// time-limited session on somebody else's profile. The hard limits are read
// first, in plain language; the server enforces them whatever this page does.
export async function enterAs(uid, isAdminTarget) {
  const u = (state.users || []).find(x => x.user_id === uid);
  const name = u?.display_name || uid;
  const limits = HARD_LIMIT_KEYS.map(k => '• ' + t(`tab.gestisci.limits.${k}`)).join('\n');
  const intro = t(isAdminTarget ? 'tab.gestisci.enter_confirm_admin' : 'tab.gestisci.enter_confirm', { user: name });
  if (!confirm(`${intro}\n\n${t('tab.gestisci.limits_title')}\n${limits}\n\n${t('tab.gestisci.limits_sit')}`)) return;
  try {
    await startSession(uid, isAdminTarget);
  } catch (e) {
    toast(t('tab.gestisci.start_failed', { message: e.message }));
    return;
  }
  // The cookie must really be there (a Secure cookie is dropped on plain http): ask the server.
  const st = await sessionStatus();
  if (!st.active) { toast(t('tab.gestisci.start_failed', { message: t('tab.gestisci.no_cookie') })); return; }
  try { localStorage.setItem('sb-tab', 'sistema'); localStorage.setItem('sb-set-section', 'collegamenti'); localStorage.removeItem('sb-user'); } catch { /* private mode */ }
  location.assign('/');
}

let manageTarget = '';
