// SPDX-License-Identifier: AGPL-3.0-only
/**
 * ERI's browser in the web chat (SPEC §157.6): the chip under the
 * conversation (a live thumbnail of the page ERI is working on) and the live
 * view, where the person watches, takes over (click on the picture, type,
 * keys), logs in to a site themselves and saves that login.
 *
 * What the person types here goes to the browser only: never to ERI, the
 * history or the logs. Handing the browser back tells ERI to read the page
 * again (the server adds that note to the conversation).
 */
import { t } from '../i18n.js';
import { escHtml, modal, toast } from '../ui.js';
import { assist, BASE } from './client.js';
import { cleanSession, screenPath, pointFor, siteOf, hostOf, KEYS } from './browser.js';

const LIVE_MS = 1000;

/** The session a conversation drives (null when none, or no browser here). */
export async function forConversation(cid) {
  try {
    const d = await assist(`/v1/browser/conversations/${encodeURIComponent(cid)}`);
    return cleanSession(d?.session);
  } catch { return null; }
}

/** The chip: thumbnail + title + «Guarda il browser». `ts` refreshes the picture. */
export function chipHtml(session, ts) {
  const s = cleanSession(session);
  if (!s) return '';
  const src = BASE + screenPath(s.id, ts);
  return `<div class="chat-browser" role="group" aria-label="${escHtml(t('tab.chat.browser.label'))}">
    <button type="button" class="chat-browser-thumb" data-browser-live="${escHtml(s.id)}"
      aria-label="${escHtml(t('tab.chat.browser.open'))}"><img src="${escHtml(src)}" alt="" loading="lazy"></button>
    <div class="chat-browser-meta">
      <strong>${escHtml(t('tab.chat.browser.label'))}</strong>
      <small class="chat-muted">${escHtml(s.title || hostOf(s.url))}</small>
      <button type="button" class="btn" data-browser-live="${escHtml(s.id)}">${escHtml(t('tab.chat.browser.open'))}</button>
    </div></div>`;
}

/** The live view of one session, in a modal. */
export function openLive(session) {
  const s = cleanSession(session);
  if (!s) return;
  let mine = false;          // did THIS view take the browser over?
  let url = s.url;
  const keysHtml = KEYS.map(k => `<button type="button" class="btn" data-bv-key="${escHtml(k)}">${escHtml(t(`tab.chat.browser.key.${k}`))}</button>`).join('');
  const bk = modal(`<h2 id="bv-h">${escHtml(t('tab.chat.browser.label'))}</h2>
    <form class="chat-browser-bar" data-bv-nav>
      <input name="url" type="url" value="${escHtml(url)}" aria-label="${escHtml(t('tab.chat.browser.address'))}" autocomplete="off">
      <button type="submit" class="btn">${escHtml(t('tab.chat.browser.go'))}</button>
    </form>
    <div class="chat-browser-live"><img data-bv-img alt="${escHtml(t('tab.chat.browser.picture'))}"></div>
    <form class="chat-browser-bar" data-bv-type>
      <input name="text" type="text" autocomplete="off" aria-label="${escHtml(t('tab.chat.browser.type'))}"
        placeholder="${escHtml(t('tab.chat.browser.type'))}">
      <label class="chat-muted chat-muted--s"><input type="checkbox" data-bv-hide> ${escHtml(t('tab.chat.browser.hide'))}</label>
      <button type="submit" class="btn">${escHtml(t('tab.chat.browser.send'))}</button>
    </form>
    <div class="chat-form-actions chat-browser-keys">${keysHtml}
      <button type="button" class="btn" data-bv-scroll="-650">${escHtml(t('tab.chat.browser.up'))}</button>
      <button type="button" class="btn" data-bv-scroll="650">${escHtml(t('tab.chat.browser.down'))}</button>
      <button type="button" class="btn" data-bv-back>${escHtml(t('tab.chat.browser.back'))}</button>
    </div>
    <p class="chat-muted chat-muted--s" data-bv-state></p>
    <div class="chat-form-actions">
      <button type="button" class="btn" data-bv-control>${escHtml(t('tab.chat.browser.take'))}</button>
      <button type="button" class="btn" data-bv-login>${escHtml(t('tab.chat.browser.save_login'))}</button>
      <button type="button" class="btn" data-bv-close>${escHtml(t('tab.chat.browser.close_browser'))}</button>
      <button type="button" class="btn btn--primary" data-bv-done>${escHtml(t('tab.chat.browser.done'))}</button>
    </div>
    <p class="chat-muted chat-muted--s">${escHtml(t('tab.chat.browser.privacy'))}</p>`);
  bk.querySelector('.modal').setAttribute('aria-labelledby', 'bv-h');
  const img = bk.querySelector('[data-bv-img]');
  const stateEl = bk.querySelector('[data-bv-state]');
  const ctl = bk.querySelector('[data-bv-control]');
  const show = () => {
    stateEl.textContent = mine ? t('tab.chat.browser.state_you') : t('tab.chat.browser.state_eri');
    ctl.textContent = mine ? t('tab.chat.browser.give_back') : t('tab.chat.browser.take');
  };
  show();
  const refresh = () => { img.src = BASE + screenPath(s.id, Date.now()); };
  refresh();
  const timer = setInterval(() => {
    if (!document.body.contains(bk)) { clearInterval(timer); if (mine) control('agent'); return; }
    if (document.visibilityState !== 'hidden') refresh();
  }, LIVE_MS);
  async function control(holder) {
    try {
      await assist(`/v1/browser/sessions/${s.id}/control`, { body: { holder } });
      mine = holder === 'user';
      show();
    } catch (e) { toast(e.message || String(e)); }
  }
  async function send(body) {
    if (!mine) await control('user');
    try {
      const r = await assist(`/v1/browser/sessions/${s.id}/input`, { body });
      if (r?.url) { url = r.url; bk.querySelector('[data-bv-nav] input').value = url; }
      refresh();
    } catch (e) { toast(e.message || String(e)); }
  }
  img.addEventListener('click', ev => {
    const p = pointFor(ev.clientX, ev.clientY, img.getBoundingClientRect());
    if (p) send({ kind: 'click', x: p.x, y: p.y });
  });
  bk.querySelector('[data-bv-nav]').addEventListener('submit', ev => {
    ev.preventDefault();
    const v = ev.target.elements.url.value.trim();
    if (v) send({ kind: 'navigate', text: v });
  });
  bk.querySelector('[data-bv-type]').addEventListener('submit', ev => {
    ev.preventDefault();
    const inp = ev.target.elements.text;
    if (inp.value) { send({ kind: 'type', text: inp.value }); inp.value = ''; }
  });
  bk.querySelector('[data-bv-hide]').addEventListener('change', ev => {
    bk.querySelector('[data-bv-type] input[name=text]').type = ev.target.checked ? 'password' : 'text';
  });
  bk.addEventListener('click', async ev => {
    const x = ev.target.closest('button');
    if (!x) return;
    if (x.dataset.bvKey) send({ kind: 'key', key: x.dataset.bvKey });
    else if (x.dataset.bvScroll) send({ kind: 'scroll', dy: Number(x.dataset.bvScroll) });
    else if (x.hasAttribute('data-bv-back')) send({ kind: 'back' });
    else if (x.hasAttribute('data-bv-control')) control(mine ? 'agent' : 'user');
    else if (x.hasAttribute('data-bv-login')) {
      const site = siteOf(url);
      try {
        const r = await assist(`/v1/browser/sessions/${s.id}/login`, { body: site ? { site } : {} });
        toast(t('tab.chat.browser.login_saved', { site: r?.site || site }));
      } catch (e) { toast(e.message || String(e)); }
    } else if (x.hasAttribute('data-bv-close')) {
      try { await assist(`/v1/browser/sessions/${s.id}`, { method: 'DELETE' }); } catch { /* gone already */ }
      mine = false;
      bk.remove();
    } else if (x.hasAttribute('data-bv-done')) {
      if (mine) await control('agent');
      bk.remove();
    }
  });
}
