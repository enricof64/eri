// SPDX-License-Identifier: MPL-2.0
/**
 * Impostazioni → I miei collegamenti → «GitHub» (SPEC §89). For every person.
 *
 * «Connetti GitHub» sends the browser to GitHub's sign-in for the install's
 * App; GitHub sends it back to the dashboard with `?code=&state=gh1.…`. The
 * boot (github-return.js) moves those into sessionStorage, cleans the address
 * bar and opens this section; this card then finishes it with the person's
 * own session. With no installation yet the server answers `next` and the
 * card goes on to GitHub's «Install» page (all or some repositories); GitHub's
 * Setup redirect (`?installation_id=&setup_action=`) comes back here too and
 * the card re-reads the installations. No token ever reaches the browser.
 */
import { escHtml, toast } from '../ui.js';
import { t } from '../i18n.js';
import { assist } from '../chat/client.js';
import { RETURN_KEY, cardState, installLabel, connectMethod, safeAvatar } from './github-connect-model.js';
import { openGithubConnectDialog } from './github-connect-dialog.js';

const API = '/v1/github';
const errText = e => (e && (e.message || e.code)) || '';

function takeReturn() {
  try {
    const v = sessionStorage.getItem(RETURN_KEY);
    sessionStorage.removeItem(RETURN_KEY);
    return v ? JSON.parse(v) : null;
  } catch { return null; }
}

/** Finish what GitHub sent back; true when the browser is leaving for GitHub again. */
async function finishReturn() {
  const ret = takeReturn();
  if (!ret) return false;
  try {
    if (ret.kind === 'callback') {
      const d = await assist(`${API}/callback`, { body: { code: ret.code, state: ret.state }, space: false });
      if (d && d.next) { location.href = d.next; return true; }       // pick the repositories
      toast(t('tab.sistema.github.connected', { login: (d && d.login) || '' }));
    } else {
      await assist(`${API}/sync`, { method: 'POST', space: false });
      toast(t('tab.sistema.github.synced'));
    }
  } catch (err) {
    toast(t('tab.sistema.github.error', { message: errText(err) }));
  }
  return false;
}

const link = (url, label, primary = false) => url
  ? `<a class="btn btn-sm${primary ? ' btn-primary' : ''}" href="${escHtml(url)}" target="_blank" rel="noopener noreferrer">${escHtml(label)}</a>`
  : '';

export async function renderGithubConnect(el) {
  if (!el) return;
  if (await finishReturn()) return;
  let st;
  try {
    st = await assist(API, { space: false });
  } catch {
    el.innerHTML = '';            // no assist here, or a profile that cannot connect
    return;
  }
  const s = cardState(st);
  if (s.step === 'off') { el.innerHTML = ''; return; }
  const insts = (st.installations || []).map(i => {
    const l = installLabel(i);
    return `<div class="set-form-row"><span><b>${escHtml(l.account)}</b> · ${escHtml(t(l.key))}</span>`
      + link(i.manage_url, t('tab.sistema.github.manage')) + '</div>';
  }).join('');
  let actions = '';
  if (s.step === 'none' || s.step === 'broken') {
    actions = st.can_connect
      ? `<button class="btn btn-primary btn-sm" data-gh="connect">${escHtml(t(s.step === 'broken'
        ? 'tab.sistema.github.reconnect' : 'tab.sistema.github.connect'))}</button>`
      : `<div class="settings-note">${escHtml(t('tab.sistema.github.web_only'))}</div>`;
  } else {
    actions = link(st.install_url, t(s.step === 'no_repos' ? 'tab.sistema.github.pick_repos'
      : 'tab.sistema.github.add_account'), s.step === 'no_repos')
      + `<button class="btn btn-sm" data-gh="sync">${escHtml(t('tab.sistema.github.refresh'))}</button>`
      + `<button class="btn btn-sm" data-gh="disconnect">${escHtml(t('tab.sistema.github.disconnect'))}</button>`;
  }
  el.innerHTML = `
    <div class="settings-section">
      <div class="settings-title">${escHtml(t('tab.sistema.github.title'))}</div>
      <p class="settings-note">${escHtml(t('tab.sistema.github.intro'))}</p>
      <div class="settings-row" style="display:block">
        ${safeAvatar(st.avatar_url) ? `<img src="${escHtml(st.avatar_url)}" alt="" width="28" height="28" style="border-radius:50%;vertical-align:middle;margin-right:8px" referrerpolicy="no-referrer">` : ''}<span class="settings-strong">${escHtml(t(s.key, s.params))}</span>
        ${st.error ? `<div class="settings-note">${escHtml(t('tab.sistema.github.unreachable'))}</div>` : ''}
        <div data-gh-insts></div>
        <div class="set-form-row" data-gh-actions></div>
      </div>
    </div>`;
  // markup built (and escaped) above: appended, not interpolated
  el.querySelector('[data-gh-insts]').innerHTML = insts;
  el.querySelector('[data-gh-actions]').innerHTML = actions;

  el.onclick = async e => {
    const b = e.target.closest('[data-gh]');
    if (!b) return;
    const act = b.dataset.gh;
    if (act === 'disconnect' && !confirm(t('tab.sistema.github.disconnect_confirm'))) return;
    b.disabled = true;
    try {
      if (act === 'connect' && connectMethod(st) === 'device') {      // SPEC §996: code + github.com/login/device
        await openGithubConnectDialog(() => renderGithubConnect(el));
        return;
      }
      if (act === 'connect') {
        const d = await assist(`${API}/connect`, { method: 'POST', space: false });
        location.href = d.url;                          // GitHub's sign-in, then back here
        return;
      }
      if (act === 'disconnect') {
        const d = await assist(API, { method: 'DELETE', space: false });
        toast(t('tab.sistema.github.disconnected'));
        if (d && d.revoked === false && d.revoke_url) {            // no client secret here: GitHub's own page revokes
          toast(t('tab.sistema.github.revoke_hint'));
        }
      } else {
        await assist(`${API}/sync`, { method: 'POST', space: false });
      }
      await renderGithubConnect(el);
    } catch (err) {
      toast(t('tab.sistema.github.error', { message: errText(err) }));
    } finally {
      if (b.isConnected) b.disabled = false;
    }
  };
}
