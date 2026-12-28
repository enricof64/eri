// SPDX-License-Identifier: MPL-2.0
/**
 * Impostazioni → Notifiche → «Come ti avvisa ERI»: which channel carries each kind of notification (phone push,
 * WhatsApp, both), and the morning briefing. Same preferences the apps edit (brain-assist notify.py).
 */
import { assist } from '../chat/client.js';
import { errMessage } from '../api.js';
import { escHtml, toast } from '../ui.js';
import { t, has } from '../i18n.js';
import { sect } from './core.js';
import { briefingTimePatch, categoryPatch, channelProblem, CHANNELS, normalizePrefs } from './notify-prefs-model.js';

const note = text => `<div class="settings-note">${escHtml(text)}</div>`;
const label = (kind, id) => (has(`tab.sistema.notify.${kind}.${id}`) ? t(`tab.sistema.notify.${kind}.${id}`) : id);

function rowHtml(c, p) {
  const opts = CHANNELS.map(ch => '<option value="' + escHtml(ch) + '"' + (ch === c.channel ? ' selected' : '') + '>'
    + escHtml(label('channel', ch)) + '</option>').join('');
  const prob = channelProblem(c.channel, p);
  return '<div class="settings-row settings-row--center">'
    + `<label class="settings-key settings-key--auto" for="notify-${escHtml(c.id)}">${escHtml(label('cat', c.id))}</label>`
    + `<select id="notify-${escHtml(c.id)}" class="search-input set-select" data-notify-cat="${escHtml(c.id)}">` + opts + '</select></div>'
    + `<div class="settings-note">${escHtml(label('cat_hint', c.id))}`
    + (prob ? ' ' + escHtml(t(`tab.sistema.notify.problem_${prob}`)) : '') + '</div>';
}

export async function mountNotifyPrefs(host) {
  if (!host) return;
  let p;
  try {
    p = normalizePrefs(await assist('/v1/app/notify/prefs', { space: false }));
  } catch (e) {
    host.innerHTML = sect(t('tab.sistema.notify.title'), `<div class="empty settings-err">${escHtml(t('tab.sistema.notify.error', { message: errMessage(e) }))}</div>`);
    return;
  }
  const known = p.categories.map(c => c.id);
  const dev = p.devices;
  host.innerHTML = sect(t('tab.sistema.notify.title'),
    note(t('tab.sistema.notify.intro'))
    + note(t('tab.sistema.notify.devices', { phones: dev.phones, browsers: dev.browsers, iphones: dev.iphones })
      + (dev.stale ? ' ' + t('tab.sistema.notify.stale', { n: dev.stale }) : '')
      + ' ' + t(p.whatsapp ? 'tab.sistema.notify.wa_on' : 'tab.sistema.notify.wa_off'))
    + p.categories.map(c => rowHtml(c, p)).join('')
    + '<div class="settings-row settings-row--center"><label class="set-inline-label">'
    + '<input type="checkbox" data-notify-brief' + (p.briefingEnabled !== false ? ' checked' : '') + '> '
    + escHtml(t('tab.sistema.notify.briefing')) + '</label></div>'
    + '<div class="settings-row settings-row--center">'
    + `<label class="settings-key settings-key--auto" for="notify-time">${escHtml(t('tab.sistema.notify.briefing_time'))}</label>`
    + `<input id="notify-time" class="search-input" style="max-width:120px" type="time" data-notify-time value="${escHtml(p.briefingTime)}"></div>`
    + note(t('tab.sistema.notify.note')));
  const save = async body => {
    try {
      await assist('/v1/app/notify/prefs', { method: 'PUT', body, space: false });
      toast(t('tab.sistema.notify.saved'));
    } catch (e) { toast(errMessage(e)); }
    mountNotifyPrefs(host);          // the server's view, also after a refusal
  };
  host.querySelectorAll('[data-notify-cat]').forEach(el => el.addEventListener('change', () => {
    const body = categoryPatch(el.dataset.notifyCat, el.value, known);
    if (body) save(body);
  }));
  host.querySelector('[data-notify-brief]').addEventListener('change', ev => save({ briefing_enabled: ev.target.checked }));
  host.querySelector('[data-notify-time]').addEventListener('change', ev => {
    const body = briefingTimePatch(ev.target.value);
    if (body) save(body); else toast(t('tab.sistema.notify.bad_time'));
  });
}
