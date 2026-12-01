// SPDX-License-Identifier: AGPL-3.0-only
/**
 * Impostazioni → I miei collegamenti → «Collega GitHub» (SPEC §88).
 *
 * The install's GitHub App, through which ERI Code pushes its session branch
 * and opens the draft PR (installation tokens, one hour, one repository).
 * Administrators only: brain-assist answers 403/404 to anyone else (or when
 * GITHUB_APP_ENABLED is off) and the block is not drawn.
 *
 * Creating the App is GitHub's manifest flow: the server builds the manifest,
 * this page posts it to GitHub in a form (the CSP's form-action allows GitHub
 * only for this), GitHub sends the browser back here with `?code=&state=` and
 * the server exchanges the code. The App's key never reaches the browser.
 */
import { escHtml, toast } from '../ui.js';
import { t } from '../i18n.js';
import { assist } from '../chat/client.js';
import { STATE_KEY, appState, pendingPermissions, returnParams, cleanUrl, redirectUrl }
  from './github-app-model.js';

const errText = e => (e && (e.message || e.code)) || '';
const API = '/v1/code/github-app';

function saved() {
  try { return sessionStorage.getItem(STATE_KEY) || ''; } catch { return ''; }
}

function remember(state) {
  try {
    if (state) sessionStorage.setItem(STATE_KEY, state); else sessionStorage.removeItem(STATE_KEY);
  } catch { /* private window: the return is then not recognised, the setup can be repeated */ }
}

/** GitHub sent the browser back after creating the App: finish the setup once. */
async function finishReturn() {
  const ret = returnParams(location.search, saved());
  if (!ret) return;
  remember('');
  history.replaceState(null, '', cleanUrl(location.href));
  try {
    await assist(`${API}/convert`, { body: ret, space: false });
    toast(t('tab.sistema.ghapp.created'));
  } catch (err) {
    toast(t('tab.sistema.ghapp.error', { message: errText(err) }));
  }
}

function link(url, label) {
  return url ? `<a class="btn btn-sm" href="${escHtml(url)}" target="_blank" rel="noopener noreferrer">${escHtml(label)}</a>` : '';
}

export async function renderGithubApp(el) {
  if (!el) return;
  await finishReturn();
  let st;
  try {
    st = await assist(API, { space: false });
  } catch {
    el.innerHTML = '';            // not an administrator, or the App support is off
    return;
  }
  const s = appState(st);
  const perm = pendingPermissions(st);
  const app = st.app || {};
  const insts = (st.installations || []).map(i => `
      <div class="set-form-row">
        <span><b>${escHtml(i.account || '?')}</b> · ${escHtml(i.repository_selection === 'all'
          ? t('tab.sistema.ghapp.repos_all') : t('tab.sistema.ghapp.repos_n', { n: i.repos ?? '?' }))}</span>`
    + link(i.html_url, i.permissions_ok === false ? t('tab.sistema.ghapp.accept') : t('tab.sistema.ghapp.manage'))
    + '</div>').join('');
  el.innerHTML = `
    <div class="settings-section">
      <div class="settings-title">${escHtml(t('tab.sistema.ghapp.title'))}</div>
      <p class="settings-note">${escHtml(t('tab.sistema.ghapp.intro'))}</p>
      <div class="settings-row" style="display:block">
        <div class="settings-strong">${escHtml(t(s.key, s.params))}${app.slug ? ` · ${escHtml(app.slug)}` : ''}</div>
        ${perm.app ? `<div class="settings-note">${escHtml(t('tab.sistema.ghapp.perm_app'))}</div>` : ''}
        ${perm.installs.length ? `<div class="settings-note">${escHtml(t('tab.sistema.ghapp.perm_install'))}</div>` : ''}
        ${st.error ? `<div class="settings-note">${escHtml(t('tab.sistema.ghapp.unreachable', { code: st.error }))}</div>` : ''}
        <div data-ghapp-insts></div>
        <div class="set-form-row" data-ghapp-actions></div>
      </div>
    </div>`;
  // markup built (and escaped) above: appended, not interpolated
  el.querySelector('[data-ghapp-insts]').innerHTML = insts;
  const actions = el.querySelector('[data-ghapp-actions]');
  if (s.step === 'none') {
    actions.innerHTML = `
        <input class="search-input" name="org" type="text" maxlength="39" spellcheck="false"
               placeholder="${escHtml(t('tab.sistema.ghapp.org'))}" aria-label="${escHtml(t('tab.sistema.ghapp.org'))}">
        <button class="btn btn-primary btn-sm" data-ghapp="create">${escHtml(t('tab.sistema.ghapp.create'))}</button>`;
  } else {
    actions.innerHTML = link(app.install_url, t('tab.sistema.ghapp.repos'))
      + (perm.app ? link(app.permissions_url, t('tab.sistema.ghapp.update_perm')) : '')
      + `<button class="btn btn-sm" data-ghapp="refresh">${escHtml(t('tab.sistema.ghapp.refresh'))}</button>`;
  }

  el.onclick = async e => {
    const b = e.target.closest('[data-ghapp]');
    if (!b) return;
    b.disabled = true;
    try {
      if (b.dataset.ghapp === 'create') {
        const org = ((el.querySelector('[name="org"]') || {}).value || '').trim();
        const d = await assist(`${API}/manifest`, { body: { redirect_url: redirectUrl(location), org }, space: false });
        remember(d.state);
        postManifest(d.post_url, d.manifest);
        return;
      }
      await renderGithubApp(el);
    } catch (err) {
      toast(t('tab.sistema.ghapp.error', { message: errText(err) }));
    } finally {
      b.disabled = false;
    }
  };
}

/** GitHub's manifest flow: a form with one field, `manifest`, posted to `postUrl`. */
function postManifest(postUrl, manifest) {
  const f = document.createElement('form');
  f.method = 'post';
  f.action = postUrl;
  const i = document.createElement('input');
  i.type = 'hidden';
  i.name = 'manifest';
  i.value = JSON.stringify(manifest);
  f.appendChild(i);
  document.body.appendChild(f);
  f.submit();
}
