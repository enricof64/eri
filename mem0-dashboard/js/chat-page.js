// SPDX-License-Identifier: AGPL-3.0-only
/**
 * Entry of the standalone chat page (chat.html, SPEC §202).
 *
 * Mounts the SAME tab module as the dashboard's Chat tab (js/tabs/chat.js:
 * ERI Chat and ERI Code views included), without the dashboard shell and,
 * above all, WITHOUT js/app.js: that module boots the whole dashboard the
 * moment it is imported (tests/chat-page.test.mjs keeps it out of the import
 * closure). What app.js did for the chat tab, in the three things the chat
 * needs: translations, the person's spaces («Modalità Lavoro»), and the few
 * document-level actions. Auth is the dashboard's: same origin, same cookie.
 */
import { applyStatic } from './i18n.js';
import * as SS from './space-state.js';
import { initSpaces, toggleWorkMode, render as renderSpaces } from './spaces.js';
import { DASHBOARD_WINDOW, linkTarget, dashboardHref, dashboardOrigin, APPS, appHref } from './chat-page-model.js';
import { escHtml } from './ui.js';
import { t } from './i18n.js';
// Registers <eri-orb>; a side-effect import, as in app.js.
import './orb.js';
import * as chat from './tabs/chat.js';
import * as webpush from './webpush.js';

const main = document.getElementById('main');

// SPEC §560: the desktop app's quick bar (`?quick=bar`, marked by js/quick-boot.js). Everything else about the page is the same chat.
if (document.documentElement.getAttribute('data-quick') === 'bar') import('./chat-quick.js').then(m => m.init()).catch(() => {});

function mount() {
  main.innerHTML = '';
  const container = document.createElement('div');
  container.className = 'tab-enter';
  main.appendChild(container);
  return chat.init(container);
}

// ticket-ui.js «open this session»: show the chat again (see openSession there).
globalThis.ERI_CHAT_PAGE = { show: () => mount() };

function openDashboard(href = '/') {
  const dash = dashboardOrigin(location.origin);
  window.open(dash === location.origin ? href : dash + href, DASHBOARD_WINDOW);
}

// Light / dark, as in the dashboard (same storage key `sb-theme`, same attribute; theme-boot.js sets the first value).
function currentTheme() {
  return document.documentElement.dataset.theme === 'light' ? 'light' : 'dark';
}
function renderThemeToggle() {
  const btn = document.getElementById('theme-toggle');
  if (!btn) return;
  const light = currentTheme() === 'light';
  btn.innerHTML = `<span class="ms" aria-hidden="true">${light ? 'dark_mode' : 'light_mode'}</span>`;
  const label = t(light ? 'app.theme_light' : 'app.theme_dark');
  btn.setAttribute('aria-label', label);
  btn.title = label;
  btn.setAttribute('aria-pressed', String(light));
}
function applyTheme(theme) {
  document.documentElement.dataset.theme = theme;
  try { localStorage.setItem('sb-theme', theme); } catch { /* theme-boot.js: private mode */ }
  document.querySelectorAll('meta[name="theme-color"]').forEach(meta =>
    meta.setAttribute('content', theme === 'light' ? '#F7F7F5' : '#0C0D0F'));
  renderThemeToggle();
}

// «apps»: a small menu of three links (a real <a target=…>, so the desktop shell can route each to its app).
function renderApps() {
  const menu = document.getElementById('apps-menu');
  if (!menu) return;
  const names = { brain: t('chatpage.app_brain'), note: t('chatpage.app_note'), task: t('chatpage.app_task') };
  menu.innerHTML = APPS.map(a =>
    `<a href="${escHtml(appHref(a, location.origin))}" target="${escHtml(a.win)}" rel="noopener">` +
    `<span class="ms" aria-hidden="true">${escHtml(a.icon)}</span><span>${escHtml(names[a.id])}</span></a>`).join('');
}
function toggleApps(open) {
  const menu = document.getElementById('apps-menu'), btn = document.getElementById('apps-btn');
  if (!menu || !btn) return;
  const want = open ?? menu.hidden;
  menu.hidden = !want;
  btn.setAttribute('aria-expanded', String(want));
  if (want) menu.querySelector('a')?.focus();
}
// «notifications»: the card of js/webpush.js in a small panel. The permission prompt only ever
// comes from the button inside it (a click), never from opening the page or this panel.
function toggleWebPush(open) {
  const panel = document.getElementById('webpush-panel'), btn = document.getElementById('webpush-btn');
  if (!panel || !btn) return;
  const want = open ?? panel.hidden;
  panel.hidden = !want;
  btn.setAttribute('aria-expanded', String(want));
  if (want) webpush.renderCard(panel);
}
document.addEventListener('keydown', e => {
  if (e.key === 'Escape' && !document.getElementById('webpush-panel')?.hidden) { toggleWebPush(false); document.getElementById('webpush-btn')?.focus(); }
});
document.addEventListener('keydown', e => {
  if (e.key === 'Escape' && !document.getElementById('apps-menu')?.hidden) { toggleApps(false); document.getElementById('apps-btn')?.focus(); }
});

document.addEventListener('click', e => {
  if (e.target.closest('[data-action="webpush-toggle"]')) { toggleApps(false); return toggleWebPush(); }
  if (!e.target.closest('#webpush-panel')) toggleWebPush(false);
  if (e.target.closest('[data-action="apps-toggle"]')) return toggleApps();
  toggleApps(false); // anywhere else, or a link inside the menu (it navigates by itself): close
  if (e.target.closest('[data-action="theme-toggle"]')) return applyTheme(currentTheme() === 'light' ? 'dark' : 'light');
  if (e.target.closest('[data-action="open-dashboard"]')) return openDashboard('/');
  if (e.target.closest('[data-action="work-mode"]')) return toggleWorkMode();
  // A link into the dashboard shell opens the dashboard window, not this one.
  const a = e.target.closest('a[href]');
  if (a && linkTarget({ href: a.getAttribute('href'), target: a.target, download: a.hasAttribute('download') },
    location.origin) === 'dashboard') {
    e.preventDefault();
    openDashboard(dashboardHref(a.getAttribute('href'), location.origin));
  }
});

applyStatic();
import('./impersonation.js').then(m => m.initImpersonation().then(s => {
  // the assistant would answer as the administrator under her banner: not offered
  if (s.visible) document.querySelector('main, #chat-root, body')?.insertAdjacentHTML('afterbegin',
    `<p class="settings-note" role="status">${escHtml(t('impersonation.chat_unavailable', { name: s.name }))}</p>`);
})).catch(() => {});
renderApps();
renderThemeToggle();
webpush.syncQuietly();     // silent upkeep for a device that already turned it on; never prompts

(async () => {
  try {
    await initSpaces(() => mount());
    // The lens is the device's choice (shared with the dashboard, same origin).
    SS.setLens(SS.lensOn(SS.readLens(), false, SS.hasWorkSpaces()));
    renderSpaces();
    await mount();
    renderThemeToggle();    // the labels need the translations
  } catch (e) {
    console.error('chat page:', e);
    main.innerHTML = `<div class="empty">${escHtml(t('app.boot_failed', { message: e.message }))}</div>`;
  }
})();
