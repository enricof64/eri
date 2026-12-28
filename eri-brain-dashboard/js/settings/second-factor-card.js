// SPDX-License-Identifier: MPL-2.0
/**
 * Impostazioni: the second factor.
 *  - mountSecondFactor(host): the person's own state and the link to /second-factor.html (Profile).
 *  - mountSecondFactorPolicy(host): the administrator's policy (off / administrators / everyone, grace days) (People).
 * Routes live on eri-brain-api, reachable through /api/ (second_factor.py). Nothing here reads or shows a secret.
 */
import { api, errMessage } from '../api.js';
import { escHtml, toast } from '../ui.js';
import { t } from '../i18n.js';
import { sect } from './core.js';
import { actionKey, describeStatus, MAX_GRACE, MODES, needsVerify, normalizePolicy, policyBody, policyErrorKey } from './second-factor-model.js';

const note = text => `<div class="settings-note">${escHtml(text)}</div>`;
const PAGE = '/second-factor.html';

export async function mountSecondFactor(host) {
  if (!host) return;
  let s;
  try {
    s = await api('/v1/auth/2fa', { space: false });
  } catch (e) {
    host.innerHTML = sect(t('tab.sistema.twofa.title'), `<div class="empty settings-err">${escHtml(t('tab.sistema.twofa.error', { message: errMessage(e) }))}</div>`);
    return;
  }
  const d = describeStatus(s);
  host.innerHTML = sect(t('tab.sistema.twofa.title'),
    note(t('tab.sistema.twofa.intro'))
    + `<div class="settings-row settings-row--center"><span class="settings-val" role="status" data-twofa-state="${escHtml(d.tone || 'none')}">${escHtml(t(d.key, d.params))}</span></div>`
    + (s.locked ? note(t('tab.sistema.twofa.locked')) : '')
    + `<div class="settings-row settings-row--center"><a class="btn btn-sm" href="${escHtml(PAGE)}">${escHtml(t(actionKey(s)))}</a></div>`
    + note(t('tab.sistema.twofa.where')));
}

export async function mountSecondFactorPolicy(host) {
  if (!host) return;
  let p;
  try {
    p = normalizePolicy(await api('/v1/admin/auth/2fa-policy', { space: false }));
  } catch (e) {
    host.innerHTML = sect(t('tab.sistema.twofa.policy_title'), `<div class="empty settings-err">${escHtml(t('tab.sistema.twofa.error', { message: errMessage(e) }))}</div>`);
    return;
  }
  const opts = MODES.map(m => '<option value="' + escHtml(m) + '"' + (m === p.mode ? ' selected' : '') + `>${escHtml(t(`tab.sistema.twofa.mode_${m}`))}</option>`).join('');
  const lock = p.pinned ? ' disabled' : '';
  host.innerHTML = sect(t('tab.sistema.twofa.policy_title'),
    note(t('tab.sistema.twofa.policy_intro'))
    + '<div class="settings-row settings-row--center">'
    + `<label class="settings-key settings-key--auto" for="twofa-mode">${escHtml(t('tab.sistema.twofa.mode'))}</label>`
    + '<select id="twofa-mode" class="search-input set-select"' + lock + '>' + opts + '</select></div>'
    + '<div class="settings-row settings-row--center">'
    + `<label class="settings-key settings-key--auto" for="twofa-grace">${escHtml(t('tab.sistema.twofa.grace'))}</label>`
    + `<input id="twofa-grace" class="search-input" style="max-width:80px" type="number" min="0" max="${escHtml(MAX_GRACE)}" step="1" value="${escHtml(p.grace)}"` + lock + '>'
    + `<span class="settings-note">${escHtml(t('tab.sistema.twofa.days'))}</span>`
    + '<button type="button" class="btn btn-sm" data-twofa="save"' + lock + `>${escHtml(t('tab.sistema.twofa.save'))}</button></div>`
    + (p.pinned ? note(t('tab.sistema.twofa.pinned')) : note(t('tab.sistema.twofa.policy_note')))
    + `<div class="settings-note" data-twofa-msg role="status" aria-live="polite"></div>`);
  const msg = host.querySelector('[data-twofa-msg]');
  host.querySelector('[data-twofa="save"]')?.addEventListener('click', async () => {
    const body = policyBody(host.querySelector('#twofa-mode').value, host.querySelector('#twofa-grace').value);
    if (!body) { msg.textContent = t('tab.sistema.twofa.invalid', { max: MAX_GRACE }); return; }
    try {
      await api('/v1/admin/auth/2fa-policy', { method: 'PUT', body, space: false });
      toast(t('tab.sistema.twofa.saved'));
      mountSecondFactorPolicy(host);
    } catch (e) {
      const key = policyErrorKey(e.code);
      msg.textContent = key ? t(key) : errMessage(e);
      if (needsVerify(e.code)) {
        const a = document.createElement('a');
        a.href = PAGE; a.className = 'btn btn-sm'; a.textContent = t('tab.sistema.twofa.verify_link');
        msg.append(' ', a);
      }
    }
  });
}
