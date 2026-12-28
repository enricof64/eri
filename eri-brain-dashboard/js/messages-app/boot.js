// SPDX-License-Identifier: MPL-2.0
/**
 * Entry of messages.html. Mounts the SAME view as the dashboard's Messages tab (js/tabs/messaggi.js: the Matrix view when a
 * homeserver is configured, the SMS copy otherwise) inside a small shell: a bar (title, link back to the dashboard, theme),
 * the route in the URL hash (#/room/<id>, #/call/<id>), j / k to move through the conversations, `?` for the shortcuts.
 * It never imports js/app.js (that module boots the whole dashboard); tests/messages-app.test.mjs keeps it out of the closure.
 */
import { applyStatic, t } from '../i18n.js';
import { escHtml } from '../ui.js';
import * as messaggi from '../tabs/messaggi.js';
import * as video from '../tabs/messaggi-video.js';
import { parseRoute, routeHash, dashboardOriginFor, stepIndex, shortcutFor, SHORTCUTS } from './model.js';

const bar = document.getElementById('mg-bar');
const main = document.getElementById('mg-main');
let route = parseRoute(location.hash);
let listHost = null;

// j / k off switch (WCAG 2.1.4): one look word in this browser, nothing else is stored.
const KEYS = 'eri.messages.keys';
function singleKeys() { try { return globalThis.localStorage.getItem(KEYS) !== 'off'; } catch { return true; } }
function setSingleKeys(on) { try { if (on) globalThis.localStorage.removeItem(KEYS); else globalThis.localStorage.setItem(KEYS, 'off'); } catch { /* private mode: per-load choice */ } }

function theme() { return document.documentElement.dataset.theme === 'light' ? 'light' : 'dark'; }
function setTheme(v) {
  document.documentElement.dataset.theme = v;
  try { localStorage.setItem('sb-theme', v); } catch { /* private mode: theme-boot.js falls back to the system */ }
  document.querySelectorAll('meta[name="theme-color"]').forEach(m => m.setAttribute('content', v === 'light' ? '#F7F7F5' : '#0C0D0F'));
  renderBar();
}

function renderBar() {
  const dash = dashboardOriginFor(location.origin) + '/';
  const light = theme() === 'light';
  bar.innerHTML = `<h1 class="mg-title">${escHtml(t('messagesapp.title'))}</h1>
    <nav class="mg-nav" aria-label="${escHtml(t('messagesapp.nav'))}">
      <a class="btn" href="${escHtml(dash)}" target="eri-dashboard" rel="noopener">${escHtml(t('messagesapp.dashboard'))}</a>
      <button type="button" class="btn" data-act="help" aria-haspopup="dialog">${escHtml(t('messagesapp.shortcuts'))}</button>
      <button type="button" class="btn" data-act="theme" aria-pressed="${escHtml(String(light))}" aria-label="${escHtml(t(light ? 'app.theme_light' : 'app.theme_dark'))}">${escHtml(light ? '☾' : '☀')}</button>
    </nav>`;
}

function help() {
  if (document.querySelector('dialog.mg-help')) return;
  const d = document.createElement('dialog');
  d.className = 'mg-help';
  d.setAttribute('aria-label', t('messagesapp.shortcuts'));
  d.innerHTML = `<h2>${escHtml(t('messagesapp.shortcuts'))}</h2><dl></dl>
    <label class="mg-keys"><input type="checkbox" id="mg-keys"> <span>${escHtml(t('messagesapp.keys_on'))}</span></label>
    <form method="dialog"><button class="btn primary">${escHtml(t('messagesapp.close'))}</button></form>`;
  const dl = d.querySelector('dl');
  for (const [k, key] of SHORTCUTS) {   // text nodes, never markup
    const dt = document.createElement('dt'); const kbd = document.createElement('kbd'); kbd.textContent = k; dt.appendChild(kbd);
    const dd = document.createElement('dd'); dd.textContent = t(key);
    dl.append(dt, dd);
  }
  const box = d.querySelector('#mg-keys');
  box.checked = singleKeys();
  box.onchange = () => setSingleKeys(box.checked);
  d.onclose = () => d.remove();
  document.body.appendChild(d);
  d.showModal();
}

function callView() {
  // a video call of this server (`#/call/vc_...`): its status, the waiting room and the end button; any other id is a room: the placeholder
  if (/^vc_[0-9a-f]{20}$/.test(route.id || '')) {
    main.innerHTML = `<section class="mg-call"><h2>${escHtml(t('messagesapp.call_title'))}</h2><div id="mg-vcall"></div>
      <p><a class="btn" href="#/">${escHtml(t('messagesapp.back_to_list'))}</a></p></section>`;
    listHost = null;
    video.showCall(main.querySelector('#mg-vcall'), route.id);
    return;
  }
  main.innerHTML = `<section class="mg-call"><h2>${escHtml(t('messagesapp.call_title'))}</h2>
    <p>${escHtml(t('messagesapp.call_soon'))}</p>
    <p><a class="btn" href="${escHtml(routeHash({ name: 'room', id: route.id }))}">${escHtml(t('messagesapp.back_to_room'))}</a>
    <a class="btn" href="#/">${escHtml(t('messagesapp.back_to_list'))}</a></p></section>`;
  listHost = null;
}

async function mountList() {
  main.innerHTML = '<div class="mg-list"></div>';
  listHost = main.firstElementChild;
  // `dedicated`: no «open in its own window» link on the page that IS the own window
  await messaggi.init(listHost, {
    dedicated: true,
    initialRoom: route.name === 'room' ? route.id : '',
    onRoom: id => { const want = id ? routeHash({ name: 'room', id }) : '#/'; if (location.hash !== want) { history.replaceState(null, '', want); route = parseRoute(location.hash); } },
  });
}

async function show() {
  if (route.name === 'call') return callView();
  if (listHost && listHost.isConnected) { if (route.name === 'room') messaggi.showRoom(route.id); else messaggi.showRoom(''); return; }
  return mountList();
}

function typingIn(el) { return !!el && (/^(INPUT|TEXTAREA|SELECT)$/.test(el.tagName) || el.isContentEditable); }

document.addEventListener('keydown', e => {
  const act = shortcutFor(e, typingIn(e.target) || !!document.querySelector('dialog[open]'), singleKeys());
  if (!act) return;
  if (act === 'help') { e.preventDefault(); return help(); }
  const rows = [...main.querySelectorAll('.sms-conv')];
  if (!rows.length) return;
  const cur = rows.findIndex(r => r.getAttribute('aria-current') === 'true');
  const next = stepIndex(cur, rows.length, act === 'next' ? 1 : -1);
  if (next >= 0 && next !== cur) { e.preventDefault(); rows[next].click(); rows[next].scrollIntoView({ block: 'nearest' }); }
});
bar.addEventListener('click', e => {
  const b = e.target.closest('[data-act]');
  if (!b) return;
  if (b.dataset.act === 'help') help();
  if (b.dataset.act === 'theme') setTheme(theme() === 'light' ? 'dark' : 'light');
});
window.addEventListener('hashchange', () => { route = parseRoute(location.hash); show(); });

applyStatic();
renderBar();
show().catch(e => { console.error('messages page:', e); main.innerHTML = `<div class="empty">${escHtml(t('app.boot_failed', { message: e.message }))}</div>`; });
