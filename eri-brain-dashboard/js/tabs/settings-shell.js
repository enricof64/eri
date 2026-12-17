// SPDX-License-Identifier: MPL-2.0
/**
 * Settings v2 shell (design doc §3): a list of pages and, per page, condensed cards. One line each when collapsed
 * (title, short description, state); tapping a card expands it and runs the LEGACY renderer of tabs/sistema.js into
 * its body, so every old section keeps working exactly as it did. Phone: list → page → back, sticky header, targets
 * of at least 48 px. Web: two columns. Admin pages have their own purple header and badge.
 * Pure rules (which pages, which cards, where an old link lands) live in settings-pages-model.js.
 */
import { api, errMessage } from '../api.js';
import { escHtml, toast, spinner } from '../ui.js';
import { t } from '../i18n.js';
import { isLinked } from '../welcome-model.js';
import * as Caps from '../capabilities.js';
import * as P from './settings-pages-model.js';

let env = null;                 // {root, host, me, spacesOn, renderLegacyInto, focusService, reload}
const st = { page: null, open: new Set(), loaded: new Set(), query: '', notice: '', info: {} };

const wide = () => typeof matchMedia === 'function' && matchMedia('(min-width: 900px)').matches;
const has = key => { const v = t(key); return v && v !== key; };
const pages = () => P.visiblePages(env.me, env.spacesOn, Caps.modules());
const pageTitle = id => t(`settings2.page.${id}.title`);
// `keywords` (optional, translated): the names of what lives INSIDE a card, so «Gmail» finds Connections
const keywordsOf = id => has(`settings2.card.${id}.keywords`) ? t(`settings2.card.${id}.keywords`) : '';

function pillHtml(card) {
  const s = P.cardSummary(card.id, st.info);
  if (!s) return '';
  return `<span class="s2-pill ${escHtml(s.tone || '')}">${escHtml(t(s.key, s.params))}</span>`;
}

function cardHtml(card) {
  const open = st.open.has(card.id);
  const slotHtml = pillHtml(card);
  const helpHtml = has(`settings2.card.${card.id}.help`)
    ? `<button type="button" class="s2-q" data-s2="help" data-card="${escHtml(card.id)}" aria-label="${escHtml(t('settings2.help'))}">?</button>` : '';
  return `<div class="s2-card" data-card="${escHtml(card.id)}" data-legacy="${escHtml(card.legacy || '')}">
    <div class="s2-card-row">
      <button type="button" class="s2-card-h" data-s2="toggle" data-card="${escHtml(card.id)}" aria-expanded="${String(open)}" aria-controls="s2b-${escHtml(card.id)}">
        <span class="s2-t">${escHtml(t(`settings2.card.${card.id}.title`))}<span class="s2-sub">${escHtml(t(`settings2.card.${card.id}.sub`))}</span></span>
        <span class="s2-pill-slot">${slotHtml}</span><span class="s2-chev" aria-hidden="true"></span>
      </button>${helpHtml}
    </div>
    <div class="s2-help" hidden role="note"></div>
    <div class="s2-body" id="s2b-${escHtml(card.id)}"${open ? '' : ' hidden'}></div>
  </div>`;
}

function navHtml() {
  const all = pages();
  const group = (area, label) => {
    const list = all.filter(p => p.area === area);
    if (!list.length) return '';
    const itemsHtml = list.map(p => `<button type="button" class="s2-item${st.page === p.id ? ' on' : ''}" data-s2="page" data-page="${escHtml(p.id)}" aria-current="${st.page === p.id}">
      <span class="s2-t">${escHtml(pageTitle(p.id))}<span class="s2-sub">${escHtml(t(`settings2.page.${p.id}.sub`))}</span></span><span class="s2-chev s2-chev--r" aria-hidden="true"></span></button>`).join('');
    return `<div class="s2-grp${area === 'admin' ? ' admin' : ''}">${escHtml(label)}</div>${itemsHtml}`;
  };
  return group('me', t('settings2.area.me')) + group('admin', t('settings2.area.admin'));
}

function resultsHtml() {
  const rows = [];
  for (const p of pages()) for (const c of p.cards) {
    const title = t(`settings2.card.${c.id}.title`);
    if (P.matches(st.query, title, t(`settings2.card.${c.id}.sub`), pageTitle(p.id), keywordsOf(c.id))) {
      rows.push(`<button type="button" class="s2-item" data-s2="result" data-page="${escHtml(p.id)}" data-card="${escHtml(c.id)}">
        <span class="s2-t">${escHtml(title)}<span class="s2-sub">${escHtml(pageTitle(p.id))}</span></span></button>`);
    }
  }
  return rows.length ? rows.join('') : `<div class="s2-empty">${escHtml(t('settings2.search.none'))}</div>`;
}

function pageHtml() {
  const p = pages().find(x => x.id === st.page);
  if (!p) return '';
  const adm = p.area === 'admin';
  const noticeHtml = st.notice ? `<div class="s2-notice" role="status"><span>${escHtml(t(`settings2.notice.${st.notice}`))}</span>
    <button type="button" class="s2-x" data-s2="dismiss" aria-label="${escHtml(t('settings2.dismiss'))}">×</button></div>` : '';
  const cardsHtml = p.cards.map(cardHtml).join('');
  const badgeHtml = adm ? `<span class="s2-badge">${escHtml(t('settings2.badge.admin'))}</span>` : '';
  return `<header class="s2-head${adm ? ' admin' : ''}"><button type="button" class="s2-back" data-s2="back" aria-label="${escHtml(t('settings2.back'))}"><span class="s2-chev s2-chev--l" aria-hidden="true"></span></button>
    <h2 class="s2-h">${escHtml(pageTitle(p.id))}</h2>${badgeHtml}</header>
    <div class="s2-cards">${noticeHtml}${cardsHtml}</div>`;
}

function draw() {
  const { host } = env;
  if (!st.page && wide()) st.page = pages()[0]?.id || null;
  host.querySelector('#s2')?.classList.toggle('has-page', !!st.page);
  host.querySelector('#s2-nav').innerHTML = st.query ? resultsHtml() : navHtml();
  host.querySelector('#s2-page').innerHTML = pageHtml();
  for (const id of [...st.open]) fillCard(id);
}

async function fillCard(id) {
  const c = pages().flatMap(p => p.cards).find(x => x.id === id);
  const body = env.host.querySelector(`#s2b-${CSS.escape(id)}`);
  if (!c || !body || st.loaded.has(id) && body.childElementCount) return;
  st.loaded.add(id);
  body.innerHTML = spinner();
  try {
    if (c.kind === 'intro') drawIntro(body);
    else if (c.kind === 'onboarding-reset') await drawReset(body);
    else await env.renderLegacyInto(c.legacy, body);
  } catch (e) {
    body.innerHTML = `<div class="empty settings-err">${escHtml(t('tab.sistema.load_error', { message: e.message }))}</div>`;
  }
}

function drawIntro(body) {
  body.innerHTML = `<div class="s2-actions">
    <button type="button" class="btn btn--primary s2-btn" data-s2="intro" data-step="intro">${escHtml(t('settings2.intro.redo'))}</button>
    <button type="button" class="btn s2-btn" data-s2="intro" data-step="memories">${escHtml(t('settings2.intro.import'))}</button></div>`;
}

async function drawReset(body) {
  const d = await api('/v1/users/', { space: false }).catch(() => null);
  const people = ((d && d.results) || []).filter(u => u && u.kind === 'human' && u.user_id !== env.me.user_id);
  const rowsHtml = people.map(u => `<div class="s2-row"><span>${escHtml(u.display_name || u.user_id)}</span>
    <button type="button" class="btn s2-btn" data-s2="reset" data-user="${escHtml(u.user_id)}">${escHtml(t('settings2.reset.do'))}</button></div>`).join('');
  body.innerHTML = rowsHtml || `<div class="s2-empty">${escHtml(t('settings2.reset.none'))}</div>`;
}

/** Open a page and expand a card (a link, a search result, an old `set-section` button). */
async function openCard(pageId, cardId, { focus, step } = {}) {
  st.page = pageId;
  if (cardId) st.open.add(cardId);
  st.query = '';
  const q = env.host.querySelector('#s2-q');
  if (q) q.value = '';
  draw();
  try { localStorage.setItem('sb-set-page', pageId); } catch { /* private window */ }
  if (!cardId) return;
  await fillCard(cardId);
  const el = env.host.querySelector(`.s2-card[data-card="${CSS.escape(cardId)}"]`);
  if (focus) env.focusService(focus);
  else el?.scrollIntoView({ block: 'center' });
  if (el) { el.classList.add('s2-flash'); setTimeout(() => el.classList.remove('s2-flash'), 1500); }
  if (step) openFlow(step);
}

async function openFlow(step) {
  try { (await import('../onboarding.js')).openOnboarding(null, { force: true, step }); } catch { toast(t('onboarding.error')); }
}

/** An old section id (buttons inside legacy cards still emit `set-section`): lands on its card. */
export async function openLegacy(section, focus) {
  if (!env) return;
  const l = P.locate(section, focus, env.me, env.spacesOn, Caps.modules());
  if (l.notice) st.notice = l.notice;
  await openCard(l.page, l.card, { focus, step: l.step });
}

/** After a legacy handler saved something: draw the open cards again from the server. */
export async function rerenderOpen() {
  if (!env) return;
  st.loaded.clear();
  for (const id of [...st.open]) {
    const b = env.host.querySelector(`#s2b-${CSS.escape(id)}`);
    if (b) b.innerHTML = '';
    await fillCard(id);
  }
}

async function onClick(e) {
  const b = e.target.closest('[data-s2]');
  if (!b || !env.host.contains(b)) return;
  const a = b.dataset.s2;
  if (a === 'page') { st.notice = ''; await openCard(b.dataset.page, null); }
  else if (a === 'result') await openCard(b.dataset.page, b.dataset.card);
  else if (a === 'back') { st.page = null; draw(); }
  else if (a === 'toggle') {
    const id = b.dataset.card;
    const open = !st.open.has(id);
    open ? st.open.add(id) : st.open.delete(id);
    b.setAttribute('aria-expanded', String(open));
    const body = env.host.querySelector(`#s2b-${CSS.escape(id)}`);
    body.hidden = !open;
    if (open) fillCard(id);
  } else if (a === 'help') {
    const box = b.closest('.s2-card').querySelector('.s2-help');
    box.textContent = t(`settings2.card.${b.dataset.card}.help`);
    box.hidden = !box.hidden;
  } else if (a === 'dismiss') { st.notice = ''; draw(); }
  else if (a === 'intro') openFlow(b.dataset.step);
  else if (a === 'reset') {
    b.disabled = true;
    try { await api(`/v1/users/${encodeURIComponent(b.dataset.user)}/onboarding/reset`, { method: 'POST', body: {}, space: false }); toast(t('settings2.reset.done')); }
    catch (err) { toast(errMessage(err)); b.disabled = false; }
  } else if (a === 'v1') { try { localStorage.setItem(P.V2_KEY, '0'); } catch { /* private window */ } env.reload(); }
}

function onInput(e) {
  if (e.target.id !== 's2-q') return;
  st.query = e.target.value;
  env.host.querySelector('#s2-nav').innerHTML = st.query ? resultsHtml() : navHtml();
}

async function loadInfo() {
  const [onb, svc] = await Promise.all([
    api('/v1/me/onboarding', { space: false }).catch(() => null),
    api(`/v1/users/${encodeURIComponent(env.me.user_id)}/services`, { space: false }).catch(() => null),
  ]);
  st.info.onboarding = onb;
  const map = svc && svc.services;
  if (map && typeof map === 'object') st.info.linked = Object.values(map).filter(isLinked).length;
  st.info.theme = document.documentElement.dataset.theme || '';
  for (const c of env.host.querySelectorAll('.s2-card')) {
    const card = pages().flatMap(p => p.cards).find(x => x.id === c.dataset.card);
    const slot = c.querySelector('.s2-pill-slot');
    if (card && slot) slot.innerHTML = pillHtml(card);
  }
}

/** Mount the shell into `host` (an element inside the settings root). `env` brings what only sistema.js owns. */
export async function mountShell(host, e) {
  env = { ...e, host };
  st.open = new Set(); st.loaded = new Set(); st.page = null; st.query = ''; st.notice = '';
  host.innerHTML = `<section class="s2" id="s2" aria-label="${escHtml(t('tab.sistema.title'))}">
    <aside class="s2-list"><div class="s2-search"><input type="search" id="s2-q" class="search-input" placeholder="${escHtml(t('settings2.search.ph'))}" aria-label="${escHtml(t('settings2.search.ph'))}"></div>
      <div id="s2-nav" class="s2-nav"></div>
      <button type="button" class="s2-old" data-s2="v1">${escHtml(t('settings2.old_layout'))}</button></aside>
    <div class="s2-page" id="s2-page"></div></section>`;
  host.addEventListener('click', onClick);
  host.addEventListener('input', onInput);
  let notice = '';
  try { notice = sessionStorage.getItem('sb-set-notice') || ''; sessionStorage.removeItem('sb-set-notice'); } catch { /* private window */ }
  // `sb-set-section` is a deep link (or the old layout's last section): it opens its card. `sb-set-page` is the last page.
  let section = '';
  try { section = localStorage.getItem('sb-set-section') || ''; localStorage.removeItem('sb-set-section'); } catch { /* private window */ }
  let focus = '';
  try { focus = sessionStorage.getItem('sb-set-focus') || ''; sessionStorage.removeItem('sb-set-focus'); } catch { /* private window */ }
  let last = '';
  try { last = localStorage.getItem('sb-set-page') || ''; } catch { /* private window */ }
  draw();
  loadInfo().catch(() => {});
  if (section) {
    const l = P.locate(section, focus, env.me, env.spacesOn, Caps.modules());
    st.notice = notice === 'unknown' ? 'unknown' : (l.notice || notice);
    await openCard(l.page, l.card, { focus, step: l.step });
  } else if (last && pages().some(p => p.id === last)) {
    await openCard(last, null);
  }
}
