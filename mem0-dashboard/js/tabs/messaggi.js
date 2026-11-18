/**
 * Tab Messaggi — the SMS an ERI Messaggi app copied from its own phone to the server (SPEC §360.7):
 * the conversations that exist on the phone, per signed-in person, next to the other chats.
 * Endpoints: GET /v1/phone-sms/conversations, GET /v1/phone-sms/conversations/{key}/messages,
 *            GET /v1/phone-sms/search, DELETE /v1/phone-sms/conversations/{key}, DELETE /v1/phone-sms.
 * Read-only apart from the deletes (right to erasure): the dashboard never sends an SMS.
 * Every string from the server goes through escHtml.
 */
import { api } from '../api.js';
import { escHtml, toast, empty, spinner } from '../ui.js';
import { t } from '../i18n.js';

let root;
let convs = [];
let openKey = null;

function when(ms) {
  return new Date(ms).toLocaleString(undefined, { dateStyle: 'short', timeStyle: 'short' });
}

function convRow(c) {
  const name = c.address || c.key;
  return `<button class="sms-conv${c.key === openKey ? ' active' : ''}" data-key="${escHtml(c.key)}">
    <b>${escHtml(name)}</b><span class="sms-when">${escHtml(when(c.last_ts_ms))}</span>
    <span class="sms-last">${escHtml(c.last_body)}</span></button>`;
}

function bubbleHtml(m) {
  return `<div class="sms-msg ${m.direction === 'out' ? 'out' : 'in'}"><div>${escHtml(m.body)}</div>
    <small>${escHtml(when(m.ts_ms))}</small></div>`;
}

function render() {
  const listHtml = convs.length ? convs.map(convRow).join('') : empty(t('tab.messaggi.empty'));
  root.innerHTML = `
    <div class="sms-bar"><input id="sms-q" type="search" placeholder="${escHtml(t('tab.messaggi.search'))}">
      <button id="sms-del-all" class="btn danger">${escHtml(t('tab.messaggi.erase_everything'))}</button></div>
    <div class="sms-cols"><div id="sms-list" class="sms-list">${listHtml}</div>
      <div id="sms-thread" class="sms-thread">${empty(t('tab.messaggi.pick'))}</div></div>`;
  root.querySelector('#sms-list').onclick = (e) => {
    const b = e.target.closest('.sms-conv');
    if (b) openConv(b.dataset.key);
  };
  root.querySelector('#sms-q').onchange = (e) => search(e.target.value);
  root.querySelector('#sms-del-all').onclick = async () => {
    if (!window.confirm(t('tab.messaggi.confirm_everything'))) return;
    await api('/v1/phone-sms', { method: 'DELETE', space: false });
    toast(t('tab.messaggi.deleted'));
    await load();
  };
}

async function openConv(key) {
  openKey = key;
  const box = root.querySelector('#sms-thread');
  box.innerHTML = spinner();
  const r = await api(`/v1/phone-sms/conversations/${encodeURIComponent(key)}/messages?limit=300`, { space: false });
  const threadHtml = (r.messages || []).map(bubbleHtml).join('');
  box.innerHTML = `<div class="sms-thread-head"><button id="sms-del-one" class="btn">${escHtml(t('tab.messaggi.erase_thread'))}</button></div>
    ${threadHtml}`;
  box.querySelector('#sms-del-one').onclick = async () => {
    if (!window.confirm(t('tab.messaggi.confirm_thread'))) return;
    await api(`/v1/phone-sms/conversations/${encodeURIComponent(key)}`, { method: 'DELETE', space: false });
    openKey = null;
    await load();
  };
  root.querySelectorAll('.sms-conv').forEach((b) => b.classList.toggle('active', b.dataset.key === key));
}

async function search(q) {
  if (q.trim().length < 2) return load();
  const r = await api(`/v1/phone-sms/search?q=${encodeURIComponent(q.trim())}`, { space: false });
  const hitsHtml = (r.results || []).map((m) => {
    const msgHtml = bubbleHtml(m);
    return `<div class="sms-hit" data-key="${escHtml(m.key)}"><b>${escHtml(m.address || m.key)}</b> ${msgHtml}</div>`;
  }).join('');
  root.querySelector('#sms-thread').innerHTML = hitsHtml || empty(t('tab.messaggi.no_hits'));
}

async function load() {
  const r = await api('/v1/phone-sms/conversations', { space: false });
  convs = r.conversations || [];
  render();
  if (openKey) openConv(openKey);
}

export async function init(el) {
  root = el;
  root.innerHTML = spinner();
  try { await load(); } catch (e) { root.innerHTML = empty(t('tab.messaggi.unavailable')); }
}

export function refresh() { if (root) load().catch(() => {}); }
