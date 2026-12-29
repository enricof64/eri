// SPDX-License-Identifier: MPL-2.0
/**
 * Impostazioni → Sicurezza → Arresto di emergenza degli agenti non presidiati: one switch that keeps every scheduled or triggered
 * agent run from starting (`GET/PUT /v1/app/settings/unattended-stop`, owner only). Turning it ON works from any signed-in owner
 * client; turning it OFF needs the owner's own client, so a refusal comes back as a message, never as a silent no-op.
 */
import { assist } from '../chat/client.js';
import { errMessage } from '../api.js';
import { escHtml, toast } from '../ui.js';
import { t, d } from '../i18n.js';

export const view = raw => {
  const r = raw && typeof raw === 'object' ? raw : {};
  return { active: r.active === true, since: Number(r.since) > 0 ? Number(r.since) : 0 };
};

export async function renderUnattendedStop(body) {
  let v;
  try {
    v = view(await assist('/v1/app/settings/unattended-stop', { space: false }));
  } catch (e) {
    body.innerHTML = '<div class="empty settings-err">' + escHtml(t('tab.sistema.unattended.error', { message: errMessage(e) })) + '</div>';
    return;
  }
  body.innerHTML = '<div class="settings-section"><div class="settings-title">' + escHtml(t('tab.sistema.unattended.title')) + '</div>'
    + '<div class="settings-note">' + escHtml(t('tab.sistema.unattended.intro')) + '</div>'
    + '<div class="settings-row" role="status"><strong>' + escHtml(t(v.active ? 'tab.sistema.unattended.state_on' : 'tab.sistema.unattended.state_off')) + '</strong>'
    + (v.active && v.since ? ' <span class="settings-note">' + escHtml(t('tab.sistema.unattended.since', { when: d(new Date(v.since * 1000)) })) + '</span>' : '') + '</div>'
    + '<div class="settings-row"><button type="button" class="sb-btn' + (v.active ? '' : ' primary') + '" data-unattended-toggle>'
    + escHtml(t(v.active ? 'tab.sistema.unattended.resume' : 'tab.sistema.unattended.stop')) + '</button></div></div>';
  body.querySelector('[data-unattended-toggle]').addEventListener('click', async () => {
    try {
      await assist('/v1/app/settings/unattended-stop', { method: 'PUT', body: { active: !v.active }, space: false });
      toast(t(v.active ? 'tab.sistema.unattended.resumed' : 'tab.sistema.unattended.stopped'));
    } catch (e) {
      toast(/not_allowed|forbidden/.test(String(e && (e.code || e.message))) ? t('tab.sistema.unattended.refused') : errMessage(e));
    }
    renderUnattendedStop(body);
  });
}
