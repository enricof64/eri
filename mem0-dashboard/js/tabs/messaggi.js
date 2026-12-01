// SPDX-License-Identifier: AGPL-3.0-only
/**
 * Tab Messaggi — the SMS an ERI Messaggi app copied from its own phone to the server (SPEC §360.7):
 * the conversations that exist on the phone, per signed-in person, next to the other chats.
 * Endpoints: GET /v1/phone-sms/conversations, GET /v1/phone-sms/conversations/{key}/messages,
 *            GET /v1/phone-sms/search, DELETE /v1/phone-sms/conversations/{key}, DELETE /v1/phone-sms.
 * Reading is from the server copy. Replying (SPEC 440, primary profile only) goes through brain-assist
 * POST /v1/messaging/send into the Google Messages bridge, after an explicit confirmation; the box is
 * hidden for short codes / sender names and when the server says it is not available.
 * Every string from the server goes through escHtml.
 */
import { api } from '../api.js';
import { escHtml, toast, empty, spinner } from '../ui.js';
import { t } from '../i18n.js';
import { assist } from '../chat/client.js';
import { canReply, newClientId, sendErrorKey } from './messaggi-model.js';

let root;
let convs = [];
let openKey = null;
let sendCap = null;     // GET /v1/messaging/send-status, fetched once per page load
let pendingId = '';    // client id of the message being composed: a retry reuses it (no double send)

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
  const same = openKey === key;
  openKey = key;
  if (!same) pendingId = '';
  const box = root.querySelector('#sms-thread');
  const draft = (same && box.querySelector('#sms-text')) ? box.querySelector('#sms-text').value : '';
  box.innerHTML = spinner();
  const r = await api(`/v1/phone-sms/conversations/${encodeURIComponent(key)}/messages?limit=300`, { space: false });
  const threadHtml = (r.messages || []).map(bubbleHtml).join('');
  if (sendCap === null) sendCap = await assist('/v1/messaging/send-status', { space: false }).catch(() => ({ available: false }));
  const composer = canReply(key, sendCap) ? composerEl(sendCap) : null;
  box.innerHTML = `<div class="sms-thread-head"><button id="sms-del-one" class="btn">${escHtml(t('tab.messaggi.erase_thread'))}</button></div>
    ${threadHtml}`;
  if (composer) { box.appendChild(composer); wireComposer(box, key, draft); }
  box.querySelector('#sms-del-one').onclick = async () => {
    if (!window.confirm(t('tab.messaggi.confirm_thread'))) return;
    await api(`/v1/phone-sms/conversations/${encodeURIComponent(key)}`, { method: 'DELETE', space: false });
    openKey = null;
    await load();
  };
  root.querySelectorAll('.sms-conv').forEach((b) => b.classList.toggle('active', b.dataset.key === key));
}

function composerEl(cap) {
  const el = document.createElement('div');
  el.className = 'sms-reply';
  el.innerHTML = `<p class="sms-warn" hidden></p>
    <textarea id="sms-text" rows="3" maxlength="1000" placeholder="${escHtml(t('tab.messaggi.reply_placeholder'))}"></textarea>
    <div class="sms-reply-row"><button id="sms-send" class="btn primary">${escHtml(t('tab.messaggi.send'))}</button>
      <span id="sms-status" class="sms-status" role="status"></span></div>
    <small>${escHtml(t('tab.messaggi.phone_on_note'))}</small>`;
  if (cap.bridge === 'disconnected') {
    const w = el.querySelector('.sms-warn');
    w.textContent = t('tab.messaggi.err.bridge_disconnected');
    w.hidden = false;
  }
  return el;
}

function wireComposer(box, key, draft) {
  const ta = box.querySelector('#sms-text');
  if (draft) ta.value = draft;
  const btn = box.querySelector('#sms-send');
  const status = box.querySelector('#sms-status');
  const who = (convs.find((c) => c.key === key) || {}).address || key;
  ta.oninput = () => { pendingId = ''; status.textContent = ''; };
  btn.onclick = async () => {
    const text = ta.value.trim();
    if (!text) return;
    if (!window.confirm(t('tab.messaggi.confirm_send', { to: who, text }))) return;
    if (!pendingId) pendingId = newClientId();
    btn.disabled = true; ta.disabled = true;
    status.textContent = t('tab.messaggi.sending');
    try {
      await assist('/v1/messaging/send', { method: 'POST', space: false,
        body: { conv_key: key, text, client_id: pendingId, confirm: true } });
      pendingId = '';
      ta.value = '';
      status.textContent = t('tab.messaggi.sent');
      toast(t('tab.messaggi.sent'));
    } catch (e) {
      // keep pendingId: pressing Send again retries the SAME message (the server sends it once)
      status.textContent = t(sendErrorKey(e && e.code));
    } finally { btn.disabled = false; ta.disabled = false; }
  };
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
