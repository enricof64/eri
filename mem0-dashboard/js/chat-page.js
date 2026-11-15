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
import { DASHBOARD_WINDOW, linkTarget, dashboardHref, dashboardOrigin } from './chat-page-model.js';
import { escHtml } from './ui.js';
import { t } from './i18n.js';
// Registers <eri-orb>; a side-effect import, as in app.js.
import './orb.js';
import * as chat from './tabs/chat.js';

const main = document.getElementById('main');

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

document.addEventListener('click', e => {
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

(async () => {
  try {
    await initSpaces(() => mount());
    // The lens is the device's choice (shared with the dashboard, same origin).
    SS.setLens(SS.lensOn(SS.readLens(), false, SS.hasWorkSpaces()));
    renderSpaces();
    await mount();
  } catch (e) {
    console.error('chat page:', e);
    main.innerHTML = `<div class="empty">${escHtml(t('app.boot_failed', { message: e.message }))}</div>`;
  }
})();
