// SPDX-License-Identifier: MPL-2.0
/**
 * Impostazioni → Telefono e app → «La mia posizione»: the consent to share your location with the household
 * (current position, past days, and the notice when ERI shows it), and the last times someone asked.
 * Default is off for everybody. The log shows who asked and the result, never a place.
 */
import { assist } from '../chat/client.js';
import { errMessage } from '../api.js';
import { escHtml, toast } from '../ui.js';
import { t } from '../i18n.js';
import { fmtAgo, sect } from './core.js';
import { normalizeSharing, outcomeKind, sharingPatch } from './location-sharing-model.js';

const note = text => `<div class="settings-note">${escHtml(text)}</div>`;
const check = (field, label, on, disabled = false) => '<div class="settings-row settings-row--center"><label class="set-inline-label">'
  + '<input type="checkbox" data-locshare="' + escHtml(field) + '"' + (on ? ' checked' : '') + (disabled ? ' disabled' : '') + '> '
  + escHtml(label) + '</label></div>';

function lookupsHtml(v) {
  if (!v.lookups.length) return note(t('tab.sistema.locshare.no_lookups'));
  return '<ul class="settings-note">' + v.lookups.map(l => '<li>'
    + escHtml(t('tab.sistema.locshare.lookup', { who: l.who || t('tab.sistema.locshare.someone'),
      when: l.when ? fmtAgo(l.when) : t('tab.sistema.never'), result: t(`tab.sistema.locshare.result_${outcomeKind(l.outcome)}`) })) + '</li>').join('') + '</ul>';
}

export async function mountLocationSharing(host) {
  if (!host) return;
  let v;
  try {
    v = normalizeSharing(await assist('/v1/app/location/sharing', { space: false }));
  } catch (e) {
    host.innerHTML = sect(t('tab.sistema.locshare.title'), `<div class="empty settings-err">${escHtml(t('tab.sistema.locshare.error', { message: errMessage(e) }))}</div>`);
    return;
  }
  host.innerHTML = sect(t('tab.sistema.locshare.title'),
    note(t('tab.sistema.locshare.intro'))
    + check('share', t('tab.sistema.locshare.share'), v.share)
    + check('history', t('tab.sistema.locshare.history'), v.history, !v.share)
    + note(t('tab.sistema.locshare.history_note'))
    + check('notify', t('tab.sistema.locshare.notify'), v.notify)
    + (v.dawarich === false ? note(t('tab.sistema.locshare.no_source')) : '')
    + `<div class="settings-row"><span class="settings-key settings-key--auto">${escHtml(t('tab.sistema.locshare.recent'))}</span></div>`
    + lookupsHtml(v));
  host.querySelectorAll('[data-locshare]').forEach(el => el.addEventListener('change', async () => {
    const body = sharingPatch(el.dataset.locshare, el.checked);
    if (!body) return;
    try {
      await assist('/v1/app/location/sharing', { method: 'PUT', body, space: false });
      toast(t('tab.sistema.locshare.saved'));
    } catch (e) { toast(errMessage(e)); }
    mountLocationSharing(host);          // the server's view, also after a refusal
  }));
}
