// SPDX-License-Identifier: MPL-2.0
/**
 * Impostazioni → Telefono e app → «Computer con ERI Desktop»: the computers the person signed the desktop app in on,
 * with the one action that matters: revoke. The server answers only to a dashboard login (desktop.login_required).
 */
import { assist } from '../chat/client.js';
import { errMessage } from '../api.js';
import { escHtml, toast } from '../ui.js';
import { t } from '../i18n.js';
import { fmtAgo, sect } from './core.js';
import { isDeviceId, MAX_DEVICES, normalizeDevices } from './desktop-devices-model.js';

const note = text => `<div class="settings-note">${escHtml(text)}</div>`;

function rowHtml(d) {
  const state = d.online ? t('tab.sistema.desktops.online') : t('tab.sistema.desktops.offline');
  const seen = d.lastSeen ? t('tab.sistema.desktops.seen', { when: fmtAgo(d.lastSeen) }) : t('tab.sistema.desktops.never_seen');
  return '<div class="settings-row settings-row--center">'
    + `<span class="settings-val"><strong>${escHtml(d.name || t('tab.sistema.desktops.unnamed'))}</strong> · ${escHtml(state)} · ${escHtml(seen)}</span>`
    + `<button type="button" class="btn btn-sm" data-desktop-revoke="${escHtml(d.id)}" data-name="${escHtml(d.name)}"`
    + ` aria-label="${escHtml(t('tab.sistema.desktops.revoke_aria', { name: d.name || t('tab.sistema.desktops.unnamed') }))}">${escHtml(t('tab.sistema.desktops.revoke'))}</button></div>`;
}

export async function mountDesktopDevices(host) {
  if (!host) return;
  let v;
  try {
    v = normalizeDevices(await assist('/v1/desktop/devices', { space: false }));
  } catch (e) {
    host.innerHTML = sect(t('tab.sistema.desktops.title'), `<div class="empty settings-err">${escHtml(t('tab.sistema.desktops.error', { message: errMessage(e) }))}</div>`);
    return;
  }
  host.innerHTML = sect(t('tab.sistema.desktops.title'),
    note(t('tab.sistema.desktops.intro'))
    + (v.enabled ? '' : note(t('tab.sistema.desktops.off_on_server')))
    + (v.devices.length ? v.devices.map(rowHtml).join('') : note(t('tab.sistema.desktops.none')))
    + note(t('tab.sistema.desktops.limit', { max: MAX_DEVICES })));
  host.querySelectorAll('[data-desktop-revoke]').forEach(b => b.addEventListener('click', async () => {
    const id = b.dataset.desktopRevoke;
    if (!isDeviceId(id) || !confirm(t('tab.sistema.desktops.revoke_confirm', { name: b.dataset.name || t('tab.sistema.desktops.unnamed') }))) return;
    b.disabled = true;
    try {
      await assist('/v1/desktop/devices/' + id, { method: 'DELETE', space: false });
      toast(t('tab.sistema.desktops.revoked'));
    } catch (e) { toast(errMessage(e)); }
    mountDesktopDevices(host);
  }));
}
