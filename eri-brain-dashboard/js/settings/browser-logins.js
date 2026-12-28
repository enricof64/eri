// SPDX-License-Identifier: MPL-2.0
/**
 * Impostazioni → Collegamenti → «Accessi salvati del browser»: the sites where ERI's browser stays signed in for you,
 * with one action: forget a site. The cookies stay on the server (encrypted); this page sees names and dates only.
 */
import { assist } from '../chat/client.js';
import { errMessage } from '../api.js';
import { escHtml, toast } from '../ui.js';
import { t } from '../i18n.js';
import { fmtAgo, sect } from './core.js';
import { isSite, normalizeLogins } from './browser-logins-model.js';

const note = text => `<div class="settings-note">${escHtml(text)}</div>`;

export async function mountBrowserLogins(host) {
  if (!host) return;
  let v;
  try {
    v = normalizeLogins(await assist('/v1/browser/logins', { space: false }));
  } catch (e) {
    // the browser is an optional module: when it is not configured the block is simply not shown
    if (e && (e.status === 503 || e.status === 404)) { host.innerHTML = ''; return; }
    host.innerHTML = sect(t('tab.sistema.logins.title'), `<div class="empty settings-err">${escHtml(t('tab.sistema.logins.error', { message: errMessage(e) }))}</div>`);
    return;
  }
  host.innerHTML = sect(t('tab.sistema.logins.title'),
    note(t('tab.sistema.logins.intro'))
    + (v.enabled ? '' : note(t('tab.sistema.logins.off')))
    + (v.rows.length ? v.rows.map(r => '<div class="settings-row settings-row--center">'
      + `<span class="settings-val"><strong>${escHtml(r.site)}</strong> · ${escHtml(t('tab.sistema.logins.saved', { when: r.savedAt ? fmtAgo(r.savedAt) : t('tab.sistema.never') }))}</span>`
      + `<button type="button" class="btn btn-sm" data-login-forget="${escHtml(r.site)}" aria-label="${escHtml(t('tab.sistema.logins.forget_aria', { site: r.site }))}">${escHtml(t('tab.sistema.logins.forget'))}</button></div>`).join('')
      : note(t('tab.sistema.logins.none')))
    + note(t('tab.sistema.logins.how')));
  host.querySelectorAll('[data-login-forget]').forEach(b => b.addEventListener('click', async () => {
    const site = b.dataset.loginForget;
    if (!isSite(site) || !confirm(t('tab.sistema.logins.forget_confirm', { site }))) return;
    b.disabled = true;
    try {
      await assist('/v1/browser/logins/' + site, { method: 'DELETE', space: false });
      toast(t('tab.sistema.logins.forgotten'));
    } catch (e) { toast(errMessage(e)); }
    mountBrowserLogins(host);
  }));
}
