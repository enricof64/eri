// SPDX-License-Identifier: AGPL-3.0-only
// «Configure as <person>» banner and session helpers (SPEC 321).
// The truth is on the server (GET /v1/impersonation/status); nothing here is a
// client-side flag. The banner is a labelled landmark with a real button, so it
// is reachable and operable from the keyboard.
import { t } from './i18n.js';
import { api } from './api.js';
import { escHtml } from './ui.js';
import { bannerModel, EXIT_TARGET } from './impersonation-model.js';

let current = { visible: false };

export const impersonating = () => current.visible;
export const impersonatedName = () => current.name || '';

export const sessionStatus = () => api('/v1/impersonation/status', { space: false }).catch(() => ({ active: false }));
export const startSession = (userId, confirm = false) => api('/v1/impersonation/start', { body: { user_id: userId, confirm }, space: false });

/** End the session on the server, then land on the Users page. */
export async function exitSession() {
  try { await api('/v1/impersonation/end', { body: {}, space: false }); } catch { /* the cookie is cleared anyway on the next call */ }
  try {
    localStorage.setItem('sb-set-section', EXIT_TARGET.section);
    localStorage.setItem('sb-tab', EXIT_TARGET.tab);
    localStorage.removeItem('sb-user');
  } catch { /* private mode */ }
  location.assign('/');
}

function render(model) {
  document.getElementById('imp-banner')?.remove();
  if (!model.visible) { delete document.documentElement.dataset.impersonating; return; }
  document.documentElement.dataset.impersonating = '1';
  const bar = document.createElement('div');
  bar.id = 'imp-banner';
  bar.className = 'imp-banner';
  bar.setAttribute('role', 'region');
  bar.setAttribute('aria-label', t('impersonation.banner.label'));
  bar.innerHTML = `<span class="imp-banner-text">${escHtml(t('impersonation.banner.text', { name: model.name }))}</span>
    <button type="button" class="imp-banner-exit" data-action="imp-exit">${escHtml(t('impersonation.banner.exit'))}</button>`;
  bar.querySelector('button').addEventListener('click', exitSession);
  document.body.prepend(bar);
}

/** Ask the server and draw (or remove) the banner. Never throws. */
export async function initImpersonation() {
  current = bannerModel(await sessionStatus());
  if (current.visible) {
    try { localStorage.removeItem('sb-user'); } catch { /* private mode */ }
  }
  render(current);
  return current;
}
