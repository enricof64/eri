// SPDX-License-Identifier: MPL-2.0
/**
 * Impostazioni → Telefono e app → «Voce e parola di attivazione»: which wake word ERI listens for, and one action:
 * erase your voice data (the speaker profile and the wake-word recordings kept on the server). Recording and tuning
 * happen on the phone, where the microphone is.
 */
import { assist } from '../chat/client.js';
import { errMessage } from '../api.js';
import { escHtml, toast } from '../ui.js';
import { t } from '../i18n.js';
import { sect } from './core.js';
import { normalizeWake, wakeStateKey, wasDeleted } from './voice-profile-model.js';

const note = text => `<div class="settings-note">${escHtml(text)}</div>`;

export async function mountVoiceProfile(host) {
  if (!host) return;
  let w;
  try {
    w = normalizeWake(await assist('/v1/me/wake-word', { space: false }));
  } catch (e) {
    host.innerHTML = sect(t('tab.sistema.voiceprof.title'), `<div class="empty settings-err">${escHtml(t('tab.sistema.voiceprof.error', { message: errMessage(e) }))}</div>`);
    return;
  }
  host.innerHTML = sect(t('tab.sistema.voiceprof.title'),
    note(t('tab.sistema.voiceprof.intro'))
    + `<div class="settings-row settings-row--center"><span class="settings-key settings-key--auto">${escHtml(t('tab.sistema.voiceprof.wake'))}</span>`
    + `<span class="settings-val" role="status"><strong>${escHtml(w.label || w.name)}</strong> · ${escHtml(t(wakeStateKey(w)))}</span></div>`
    + note(t('tab.sistema.voiceprof.where'))
    + '<div class="settings-row settings-row--center">'
    + `<button type="button" class="btn btn-sm" data-voice-erase>${escHtml(t('tab.sistema.voiceprof.erase'))}</button></div>`
    + note(t('tab.sistema.voiceprof.erase_note')));
  host.querySelector('[data-voice-erase]').addEventListener('click', async ev => {
    if (!confirm(t('tab.sistema.voiceprof.erase_confirm'))) return;
    ev.currentTarget.disabled = true;
    try {
      const res = await assist('/v1/me/voice-profile', { method: 'DELETE', space: false });
      toast(t(wasDeleted(res) ? 'tab.sistema.voiceprof.erased' : 'tab.sistema.voiceprof.nothing'));
    } catch (e) { toast(errMessage(e)); }
    mountVoiceProfile(host);
  });
}
