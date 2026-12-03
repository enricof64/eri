// SPDX-License-Identifier: AGPL-3.0-only
/**
 * Tab Messaggi — conversations like the phone app: a list (avatar, colour, channel, last message, search) and a
 * thread (bubbles, day separators, reply box). Source today: the SMS an ERI Messaggi app copied from its own phone
 * to the server (SPEC §360.7); WhatsApp and the other channels live in the phone app's Matrix session and have no
 * route the web may call yet, so they are listed as unavailable, never faked (docs: web-messages plan).
 * Endpoints: GET /v1/phone-sms/conversations, GET /v1/phone-sms/conversations/{key}/messages,
 *            GET /v1/phone-sms/search, DELETE /v1/phone-sms/conversations/{key}, DELETE /v1/phone-sms.
 * Replying (SPEC 440, primary profile only) goes through brain-assist POST /v1/messaging/send into the Google
 * Messages bridge, after an explicit confirmation. Quote / voice / attachments: disabled with the reason.
 * Every string from the server goes through escHtml; message text and media are never logged or stored in the browser.
 */
import { api } from '../api.js';
import { escHtml, toast, empty, spinner, icon } from '../ui.js';
import { t } from '../i18n.js';
import { assist } from '../chat/client.js';
import {
  CHANNELS, channelCaps, channelOf, displayName, dayKey, filterConversations, groupThread, hitsToConversations,
  hueSlot, initials, linkify, newClientId, sendErrorKey, sortConversations,
} from './messaggi-model.js';

const CHAN_LABEL = { sms: 'tab.messaggi.channel.sms', whatsapp: 'tab.messaggi.channel.whatsapp', matrix: 'tab.messaggi.channel.matrix', instagram: 'tab.messaggi.channel.instagram' };
const CAP_LABEL = { quote: 'tab.messaggi.cap.quote', attach: 'tab.messaggi.cap.attach', voice: 'tab.messaggi.cap.voice',
  no_source: 'tab.messaggi.cap.no_source', send_off: 'tab.messaggi.cap.send_off', not_replyable: 'tab.messaggi.cap.not_replyable' };

let root;
let convs = [];
let openKey = null;
let query = '';
let sendCap = null;     // GET /v1/messaging/send-status, fetched once per page load
let pendingId = '';    // client id of the message being composed: a retry reuses it (no double send)
let keyHandler = null;
let backToMx = null;   // set when a homeserver is configured: a menu item returns to the all-channels view
let showNote = false;   // no Matrix homeserver configured: say so above the list

const timeFmt = ms => new Date(ms).toLocaleTimeString(undefined, { hour: '2-digit', minute: '2-digit' });
const dateFmt = ms => new Date(ms).toLocaleDateString(undefined, { weekday: 'long', day: 'numeric', month: 'long' });
function when(ms) {
  const same = dayKey(ms) === dayKey(Date.now());
  return same ? timeFmt(ms) : new Date(ms).toLocaleDateString(undefined, { day: 'numeric', month: 'short' });
}

function avatarHtml(c, size = '') {
  const ini = initials(c);
  const innerHtml = ini ? escHtml(ini) : icon('person', { fill: true });
  const ch = CHANNELS[channelOf(c)];
  const hueHtml = escHtml(hueSlot(c.key));
  return `<span class="msg-av msg-hue-${hueHtml}${escHtml(size)}">${innerHtml}<span class="msg-chan msg-chan-${escHtml(ch.id)}" title="${escHtml(t(CHAN_LABEL[ch.id]))}">${icon(ch.icon, { size: 12 })}</span></span>`;
}

function convRow(c) {
  const me = c.last_direction === 'out' ? t('tab.messaggi.you') + ' ' : '';
  const body = `${me}${c.last_body || ''}`;
  const avHtml = avatarHtml(c);
  return `<button type="button" class="sms-conv${c.key === openKey ? ' active' : ''}" data-key="${escHtml(c.key)}" aria-current="${c.key === openKey ? 'true' : 'false'}">
    ${avHtml}
    <span class="msg-conv-main"><span class="msg-conv-top"><b>${escHtml(displayName(c))}</b><span class="sms-when">${escHtml(c.last_ts_ms ? when(c.last_ts_ms) : '')}</span></span>
    <span class="sms-last">${escHtml(body)}</span></span></button>`;
}

function textHtml(body) {
  return linkify(body).map(p => (p.t === 'link'
    ? `<a href="${escHtml(p.href)}" target="_blank" rel="noopener noreferrer nofollow">${escHtml(p.v)}</a>`
    : escHtml(p.v))).join('');
}

function bubbleHtml(m) {
  const dir = m.direction === 'out' ? 'out' : 'in';
  const mmsHtml = m.is_mms ? `<span class="msg-mms">${icon('image', { size: 14 })}${escHtml(t('tab.messaggi.mms'))}</span>` : '';
  const timeHtml = m.last ? `<small>${escHtml(timeFmt(m.ts_ms))}</small>` : '';
  const textBodyHtml = textHtml(m.body);
  return `<div class="sms-msg ${escHtml(dir)}${m.first ? ' first' : ''}${m.last ? ' last' : ''}">${mmsHtml}<div class="msg-text">${textBodyHtml}</div>${timeHtml}</div>`;
}

function threadHtml(messages) {
  return groupThread(messages).map(d => {
    const itemsHtml = d.items.map(bubbleHtml).join('');
    return `<div class="msg-day"><span>${escHtml(dateFmt(d.ts_ms))}</span></div>${itemsHtml}`;
  }).join('');
}

function channelsHtml() {
  const rowsHtml = Object.values(CHANNELS).map(ch => {
    const state = ch.live ? t('tab.messaggi.channel_on') : t('tab.messaggi.channel_off');
    return `<li class="msg-ch${ch.live ? ' on' : ''}"><span class="msg-chan msg-chan-${escHtml(ch.id)}">${icon(ch.icon, { size: 14 })}</span><b>${escHtml(t(CHAN_LABEL[ch.id]))}</b><span>${escHtml(state)}</span></li>`;
  }).join('');
  return `<details class="msg-channels"><summary>${escHtml(t('tab.messaggi.channels'))}</summary><ul>${rowsHtml}</ul><p>${escHtml(t('tab.messaggi.channels_note'))}</p></details>`;
}

function render() {
  const shown = sortConversations(filterConversations(convs, query));
  const listHtml = shown.length ? shown.map(convRow).join('') : empty(t(convs.length ? 'tab.messaggi.no_hits' : 'tab.messaggi.empty'));
  const sideHtml = `<aside class="msg-side" aria-label="${escHtml(t('nav.tab.messaggi'))}">
      <div class="sms-bar"><input id="sms-q" type="search" value="${escHtml(query)}" placeholder="${escHtml(t('tab.messaggi.search'))}" aria-label="${escHtml(t('tab.messaggi.search'))}">
        <span class="msg-menu-wrap"><button type="button" id="msg-menu-btn" class="btn msg-icon-btn" aria-haspopup="true" aria-expanded="false" aria-label="${escHtml(t('tab.messaggi.menu'))}">${icon('more_vert', { size: 20 })}</button>
          <div id="msg-menu" class="msg-menu" hidden>${backToMx ? `<button type="button" id="mx-back" class="msg-menu-item">${escHtml(t('tab.messaggi.mx.use_matrix'))}</button>` : ''}<button type="button" id="sms-del-all" class="msg-menu-item danger">${escHtml(t('tab.messaggi.erase_everything'))}</button></div></span></div>
      ${channelsHtml()}
      <div id="sms-list" class="sms-list">${listHtml}</div></aside>`;
  const mainHtml = `<section id="sms-thread" class="sms-thread msg-main" aria-live="polite">${empty(t('tab.messaggi.pick'))}</section>`;
  const noteHtml = showNote ? `<p class="msg-note msg-mx-note">${escHtml(t('tab.messaggi.mx.off_note'))}</p>` : '';
  root.innerHTML = `${noteHtml}<div class="msg-app${openKey ? ' msg-app--thread' : ''}">${sideHtml}${mainHtml}</div>`;
  wireShell();
}

function wireShell() {
  root.querySelector('#sms-list').onclick = (e) => {
    const b = e.target.closest('.sms-conv');
    if (b) openConv(b.dataset.key);
  };
  const q = root.querySelector('#sms-q');
  q.oninput = () => { query = q.value; refreshList(); };
  q.onkeydown = (e) => { if (e.key === 'Enter') { e.preventDefault(); search(q.value); } };
  const menu = root.querySelector('#msg-menu');
  const mb = root.querySelector('#msg-menu-btn');
  mb.onclick = () => { menu.hidden = !menu.hidden; mb.setAttribute('aria-expanded', String(!menu.hidden)); };
  const mxb = root.querySelector('#mx-back');
  if (mxb) mxb.onclick = () => backToMx();
  root.querySelector('#sms-del-all').onclick = async () => {
    menu.hidden = true;
    if (!window.confirm(t('tab.messaggi.confirm_everything'))) return;
    await api('/v1/phone-sms', { method: 'DELETE', space: false });
    toast(t('tab.messaggi.deleted'));
    openKey = null;
    await load();
  };
}

function refreshList() {
  const shown = sortConversations(filterConversations(convs, query));
  root.querySelector('#sms-list').innerHTML = shown.length ? shown.map(convRow).join('') : empty(t('tab.messaggi.no_hits'));
}

function headHtml(c) {
  const avHtml = avatarHtml(c, ' msg-av--sm');
  return `<div class="msg-head"><button type="button" id="msg-back" class="btn msg-icon-btn msg-back" aria-label="${escHtml(t('tab.messaggi.back'))}">${icon('arrow_back', { size: 20 })}</button>
    ${avHtml}<span class="msg-head-name"><b>${escHtml(displayName(c))}</b><small>${escHtml(t(CHAN_LABEL[channelOf(c)]))}</small></span>
    <button type="button" id="sms-del-one" class="btn msg-icon-btn" title="${escHtml(t('tab.messaggi.erase_thread'))}" aria-label="${escHtml(t('tab.messaggi.erase_thread'))}">${icon('delete', { size: 20 })}</button></div>`;
}

function composerHtml(caps) {
  const disHtml = (ic, key) => `<button type="button" class="btn msg-icon-btn" disabled title="${escHtml(t(CAP_LABEL[key]))}" aria-label="${escHtml(t(CAP_LABEL[key]))}">${icon(ic, { size: 20 })}</button>`;
  const quoteHtml = disHtml('format_quote', 'quote');
  const attachHtml = disHtml('attach_file', 'attach');
  const voiceHtml = disHtml('mic', 'voice');
  const toolsHtml = `<div class="msg-tools">${quoteHtml}${attachHtml}${voiceHtml}</div>`;
  if (!caps.send) {
    return `<div class="sms-reply msg-composer"><p class="msg-note">${escHtml(t(CAP_LABEL[caps.reason] || CAP_LABEL.send_off))}</p></div>`;
  }
  return `<div class="sms-reply msg-composer"><p class="sms-warn" hidden></p>
    <div class="msg-compose-row">${toolsHtml}<textarea id="sms-text" rows="2" maxlength="1000" placeholder="${escHtml(t('tab.messaggi.reply_placeholder'))}" aria-label="${escHtml(t('tab.messaggi.reply_placeholder'))}"></textarea>
    <button type="button" id="sms-send" class="btn primary msg-send" aria-label="${escHtml(t('tab.messaggi.send'))}">${icon('send', { size: 20 })}</button></div>
    <div class="sms-reply-row"><span id="sms-status" class="sms-status" role="status"></span><small>${escHtml(t('tab.messaggi.soon_note'))}</small></div>
    <small>${escHtml(t('tab.messaggi.phone_on_note'))}</small></div>`;
}

async function openConv(key) {
  const same = openKey === key;
  openKey = key;
  if (!same) pendingId = '';
  const app = root.querySelector('.msg-app');
  if (app) app.classList.add('msg-app--thread');
  const box = root.querySelector('#sms-thread');
  const draftEl = box.querySelector('#sms-text');
  const draft = same && draftEl ? draftEl.value : '';
  box.innerHTML = spinner();
  const c = convs.find(x => x.key === key) || { key, address: key, channel: 'sms' };
  const r = await api(`/v1/phone-sms/conversations/${encodeURIComponent(key)}/messages?limit=300`, { space: false });
  if (openKey !== key) return;
  if (sendCap === null) sendCap = await assist('/v1/messaging/send-status', { space: false }).catch(() => ({ available: false }));
  const caps = channelCaps(c, sendCap);
  const bodyHtml = (r.messages || []).length ? threadHtml(r.messages) : empty(t('tab.messaggi.empty_thread'));
  const headerHtml = headHtml(c);
  const composeHtml = composerHtml(caps);
  box.innerHTML = `${headerHtml}<div class="msg-body" id="msg-body">${bodyHtml}</div>${composeHtml}`;
  const body = box.querySelector('#msg-body');
  body.scrollTop = body.scrollHeight;
  if (caps.send) wireComposer(box, key, draft, c);
  box.querySelector('#msg-back').onclick = closeThread;
  box.querySelector('#sms-del-one').onclick = async () => {
    if (!window.confirm(t('tab.messaggi.confirm_thread'))) return;
    await api(`/v1/phone-sms/conversations/${encodeURIComponent(key)}`, { method: 'DELETE', space: false });
    openKey = null;
    await load();
  };
  root.querySelectorAll('.sms-conv').forEach((b) => {
    const on = b.dataset.key === key;
    b.classList.toggle('active', on);
    b.setAttribute('aria-current', String(on));
  });
}

function closeThread() {
  openKey = null;
  const app = root.querySelector('.msg-app');
  if (app) app.classList.remove('msg-app--thread');
  root.querySelector('#sms-thread').innerHTML = empty(t('tab.messaggi.pick'));
  root.querySelectorAll('.sms-conv').forEach(b => { b.classList.remove('active'); b.setAttribute('aria-current', 'false'); });
}

function wireComposer(box, key, draft, c) {
  const ta = box.querySelector('#sms-text');
  if (draft) ta.value = draft;
  const btn = box.querySelector('#sms-send');
  const status = box.querySelector('#sms-status');
  if (sendCap && sendCap.bridge === 'disconnected') {
    const w = box.querySelector('.sms-warn');
    w.textContent = t('tab.messaggi.err.bridge_disconnected');
    w.hidden = false;
  }
  ta.oninput = () => { pendingId = ''; status.textContent = ''; };
  ta.onkeydown = (e) => { if (e.key === 'Enter' && (e.ctrlKey || e.metaKey)) { e.preventDefault(); btn.click(); } };
  btn.onclick = async () => {
    const text = ta.value.trim();
    if (!text) return;
    if (!window.confirm(t('tab.messaggi.confirm_send', { to: displayName(c), text }))) return;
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
  if (q.trim().length < 2) return;
  const r = await api(`/v1/phone-sms/search?q=${encodeURIComponent(q.trim())}`, { space: false });
  const hits = hitsToConversations(r.results || []);
  const hitsHtml = hits.map(h => { const avHtml = avatarHtml(h); return `<button type="button" class="sms-hit sms-conv" data-key="${escHtml(h.key)}">${avHtml}<span class="msg-conv-main"><span class="msg-conv-top"><b>${escHtml(displayName(h))}</b><span class="sms-when">${escHtml(when(h.last_ts_ms))}</span></span><span class="sms-last">${escHtml(h.last_body)}</span></span></button>`; }).join('');
  const box = root.querySelector('#sms-thread');
  const backHtml = `<div class="msg-head"><button type="button" id="msg-back" class="btn msg-icon-btn msg-back" aria-label="${escHtml(t('tab.messaggi.back'))}">${icon('arrow_back', { size: 20 })}</button></div>`;
  box.innerHTML = `${backHtml}${hitsHtml ? `<div class="msg-hits">${hitsHtml}</div>` : empty(t('tab.messaggi.no_hits'))}`;
  box.querySelector('#msg-back').onclick = closeThread;
  box.querySelectorAll('.sms-hit').forEach(b => { b.onclick = () => openConv(b.dataset.key); });
  root.querySelector('.msg-app').classList.add('msg-app--thread');
}

async function load() {
  const r = await api('/v1/phone-sms/conversations', { space: false });
  convs = (r.conversations || []).map(c => ({ ...c, channel: 'sms' }));
  render();
  if (openKey) openConv(openKey);
}

export async function init(el, opts = {}) {
  root = el;
  showNote = !!opts.note;
  backToMx = opts.back || null;
  root.innerHTML = spinner();
  if (keyHandler) document.removeEventListener('keydown', keyHandler);
  keyHandler = (e) => {
    if (!root || !root.isConnected || !root.querySelector('.msg-app')) return;
    const typing = /^(INPUT|TEXTAREA|SELECT)$/.test((e.target && e.target.tagName) || '');
    if (e.key === '/' && !typing && !e.ctrlKey && !e.metaKey) { e.preventDefault(); root.querySelector('#sms-q').focus(); }
    if (e.key === 'Escape' && !typing && root.contains(e.target) && openKey) closeThread();
  };
  document.addEventListener('keydown', keyHandler);
  try { await load(); } catch (e) { root.innerHTML = empty(t('tab.messaggi.unavailable')); }
}

export function refresh() { if (root) load().catch(() => {}); }
