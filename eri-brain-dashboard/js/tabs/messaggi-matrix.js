// SPDX-License-Identifier: MPL-2.0
/**
 * Messaggi, Matrix view: every channel the phone app shows (WhatsApp, SMS/RCS, Instagram, native rooms), read and
 * answered through the person's OWN Matrix account on the configured homeserver (SPEC 833). The browser talks to the
 * homeserver directly (CORS is a host step: docs/operate/web-messages.md); the dashboard only hands it the origin.
 *
 * Privacy: the access token lives in sessionStorage (this tab only), the password nowhere, message text and media
 * only in memory (object URLs are revoked on sign-out). No logging. Every server string goes through escHtml; links
 * are http/https only; media is shown only when its leading bytes match a known container. Encrypted rooms are not
 * decrypted here: they say "open on your phone".
 */
import { escHtml, toast, empty, spinner, icon } from '../ui.js';
import { t, d as fmtDate } from '../i18n.js';
import {
  MatrixClient, MatrixError, mediaContent, msgtypeForMime, newTxnId, pickVoiceMime, textContent, voiceFilename, checkUploadSize,
} from '../matrix/client.js';
import {
  addLocalEcho, applyMessagesPage, applySync, dropLocal, listModel, newState, removeEvent, retryLocal, roomAvatar, roomName,
  settleLocal, sniffMedia, viewMessages, channelOfRoom,
} from '../matrix/store.js';
import { clearSession, returnUrl, saveSession, sessionFor, takeLoginToken } from '../matrix/session.js';
import { CHANNELS, groupThread, hueSlot, initials, linkify } from './messaggi-model.js';

const CHAN_LABEL = { sms: 'tab.messaggi.channel.sms', whatsapp: 'tab.messaggi.channel.whatsapp', matrix: 'tab.messaggi.channel.matrix', instagram: 'tab.messaggi.channel.instagram' };
const KIND_LABEL = { image: 'tab.messaggi.mx.kind.image', voice: 'tab.messaggi.mx.kind.voice', audio: 'tab.messaggi.mx.kind.audio', video: 'tab.messaggi.mx.kind.video',
  file: 'tab.messaggi.mx.kind.file', encrypted: 'tab.messaggi.mx.kind.encrypted', other: 'tab.messaggi.mx.kind.file' };
const IMG_OK = ['image/png', 'image/jpeg', 'image/gif', 'image/webp'];
const AV_OK = ['audio/ogg', 'video/webm', 'video/mp4', 'audio/mpeg'];
const MAX_VOICE_MS = 10 * 60 * 1000;

let root = null; let opts = {}; let client = null; let st = null; let session = null;
let filter = 'all'; let query = ''; let openId = null; let replyTo = null; let pending = null;   // pending = {file, progress}
let running = false; let gen = 0; let rec = null; let renderTimer = 0; let lastReceipt = new Map(); let keyHandler = null;
const urls = new Map();   // mxc(+variant) -> object URL ; revoked on stop
const loading = new Set();
let uploadCap = null;

const timeFmt = ms => fmtDate(ms, { hour: '2-digit', minute: '2-digit' });
const dateFmt = ms => fmtDate(ms, { weekday: 'long', day: 'numeric', month: 'long' });
const whenFmt = ms => (new Date(ms).toDateString() === new Date().toDateString() ? timeFmt(ms) : fmtDate(ms, { day: 'numeric', month: 'short' }));
const clock = ms => { const s = Math.floor(ms / 1000); return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, '0')}`; };

export function stop() {
  running = false; gen++;
  if (rec) cancelRecording();
  for (const u of urls.values()) { try { URL.revokeObjectURL(u); } catch { /* ignore */ } }
  urls.clear(); loading.clear();
  if (keyHandler) { document.removeEventListener('keydown', keyHandler); keyHandler = null; }
}

export async function init(el, o) {
  stop();
  root = el; opts = o; filter = 'all'; query = ''; openId = null; replyTo = null; pending = null; uploadCap = null;
  if (document.documentElement.dataset.impersonating !== undefined) { root.innerHTML = `<p class="msg-note">${escHtml(t('tab.messaggi.mx.impersonating'))}</p>`; return; }
  client = new MatrixClient({ homeserver: o.homeserver });
  const loginToken = takeLoginToken();   // back from single sign-on: clean the address bar first, whatever happens next
  session = sessionFor(client.base);
  if (!session && loginToken) return tokenLogin(loginToken);
  if (!session) return loginView();
  client.setToken(session.token);
  start(session);
}

export function refresh() { /* the sync loop keeps it fresh */ }

/** Open (or, with '', close) a conversation from outside (the Messages page's deep links). False while the list is not loaded or the room is unknown. */
export function showRoom(id) {
  if (!st || !root || !root.querySelector('.msg-app')) return false;
  if (!id) { if (openId) closeThread(); return true; }
  if (openId === id) return true;
  if (!st.rooms.get(id)) return false;
  openRoom(id); return true;
}

// ── sign in: single sign-on through the homeserver (m.login.sso, then m.login.token) or the password (m.login.password); nothing is stored but the token ──
function enterSession(r) {
  session = { homeserver: client.base, userId: r.userId, deviceId: r.deviceId, token: r.token };
  saveSession(session);
  start(session);
}
function loginErr(err) {
  return err instanceof MatrixError && err.status === 403 ? 'tab.messaggi.mx.err.login_denied' : err instanceof MatrixError && err.status === 429 ? 'tab.messaggi.mx.err.login_rate'
    : err instanceof MatrixError && err.status === 0 ? 'tab.messaggi.mx.err.network' : 'tab.messaggi.mx.err.login_failed';
}
async function tokenLogin(loginToken) {
  root.innerHTML = `${spinner()}<p class="msg-note">${escHtml(t('tab.messaggi.mx.sso_finishing'))}</p>`;
  try { enterSession(await client.loginWithToken(loginToken)); } catch (err) { loginView(err instanceof MatrixError && err.status === 403 ? 'tab.messaggi.mx.err.sso_failed' : loginErr(err)); }
}
async function loginView(errKey = '') {
  const my = gen;
  const draw = (flows) => {
    const errHtml = errKey ? `<p class="sms-warn" role="alert">${escHtml(t(errKey))}</p>` : '';
    const ssoHtml = flows.sso ? `<div class="msg-login-sso">${flows.providers.length > 1
      ? flows.providers.map(p => `<button class="btn primary" type="button" data-idp="${escHtml(p.id)}">${escHtml(t('tab.messaggi.mx.sso_with', { name: p.name }))}</button>`).join('')
      : `<button class="btn primary" type="button" data-idp="${escHtml(flows.providers[0] ? flows.providers[0].id : '')}">${escHtml(t('tab.messaggi.mx.sso_signin'))}</button>`}</div>` : '';
    const passHtml = `<label>${escHtml(t('tab.messaggi.mx.username'))}<input id="mx-user" name="username" autocomplete="username" required maxlength="255"></label>
    <label>${escHtml(t('tab.messaggi.mx.password'))}<input id="mx-pass" name="password" type="password" autocomplete="current-password" required maxlength="1024"></label>
    <button class="btn${flows.sso ? '' : ' primary'}" type="submit">${escHtml(t('tab.messaggi.mx.signin'))}</button>`;
    root.innerHTML = `<form id="mx-login" class="msg-login" autocomplete="on">
    <h3>${escHtml(t('tab.messaggi.mx.login_title'))}</h3>
    <p>${escHtml(t(flows.sso ? 'tab.messaggi.mx.login_intro_sso' : 'tab.messaggi.mx.login_intro'))}</p>
    <p class="msg-hs"><small>${escHtml(client.base || '')}</small></p>
    ${errHtml}${ssoHtml}
    ${flows.sso ? `<p class="msg-login-or"><small>${escHtml(t('tab.messaggi.mx.password_instead'))}</small></p>` : ''}
    ${flows.password === false ? '' : passHtml}
    <div class="msg-login-row"><button class="btn" type="button" id="mx-sms">${escHtml(t('tab.messaggi.mx.use_sms'))}</button></div>
    <small>${escHtml(t('tab.messaggi.mx.session_note'))}</small></form>`;
    root.querySelector('#mx-sms').onclick = () => opts.useSms();
    for (const b of root.querySelectorAll('[data-idp]')) b.onclick = () => { globalThis.location.assign(client.ssoRedirectUrl(returnUrl(), b.dataset.idp)); };
    const form = root.querySelector('#mx-login');
    form.onsubmit = async (e) => {
      e.preventDefault();
      const u = root.querySelector('#mx-user'); const p = root.querySelector('#mx-pass');
      if (!u || !p) return;
      const btn = root.querySelector('button[type=submit]'); btn.disabled = true;
      try { const r = await client.login(u.value.trim(), p.value); p.value = ''; enterSession(r); } catch (err) { p.value = ''; loginView(loginErr(err)); }
    };
  };
  draw({ password: true, sso: false, providers: [] });   // the password form at once; the sign-on button joins when the homeserver answers
  const flows = await client.loginFlows();
  if (my === gen && root.querySelector('#mx-login') && (flows.sso || flows.password === false) && !(root.querySelector('#mx-user') || {}).value && !(root.querySelector('#mx-pass') || {}).value) draw(flows);
}

async function signOut() {
  const c = client; stop();
  try { await c.logout(); } catch { /* the token is dropped anyway */ }
  clearSession(); st = null; session = null; client = new MatrixClient({ homeserver: opts.homeserver });
  loginView();
}

// ── sync loop ──
async function start(s) {
  const my = ++gen; running = true;
  st = newState(s.userId);
  root.innerHTML = `${spinner()}<p class="msg-note">${escHtml(t('tab.messaggi.mx.syncing'))}</p>`;
  keyHandler = onKey; document.addEventListener('keydown', keyHandler);
  let first = true; let wait = 1000;
  while (running && my === gen) {
    if (!root.isConnected) { stop(); return; }
    try {
      const resp = await client.sync({ since: st.since || undefined, timeoutMs: first ? 0 : 25000 });
      if (my !== gen) return;
      applySync(st, resp); wait = 1000;
      if (first) { first = false; buildShell(); if (opts.initialRoom && st.rooms.get(opts.initialRoom)) openRoom(opts.initialRoom); } else scheduleRender();
    } catch (e) {
      if (my !== gen) return;
      if (e instanceof MatrixError && e.status === 401) { clearSession(); stop(); client = new MatrixClient({ homeserver: opts.homeserver }); return loginView('tab.messaggi.mx.err.expired'); }
      if (first && !(e instanceof MatrixError && e.status === 429)) { root.innerHTML = `<p class="msg-note">${escHtml(t('tab.messaggi.mx.err.sync'))}</p><button class="btn" id="mx-retry">${escHtml(t('tab.messaggi.mx.retry'))}</button>`; root.querySelector('#mx-retry').onclick = () => start(s); running = false; return; }
      const d = e instanceof MatrixError && e.retryAfterMs ? e.retryAfterMs : wait;
      wait = Math.min(wait * 2, 30000);
      await new Promise(r => setTimeout(r, d));
    }
  }
}

function scheduleRender() { if (renderTimer) return; renderTimer = setTimeout(() => { renderTimer = 0; refreshList(); if (openId) refreshThread(); }, 150); }

// ── blobs (avatars, images, audio): authenticated fetch -> object URL, only when the bytes match a known container ──
async function blobUrl(mxc, thumb, allowed) {
  const k = `${mxc}|${thumb ? 't' : 'f'}`;
  if (urls.has(k)) return urls.get(k);
  if (loading.has(k)) return '';
  loading.add(k);
  try {
    const b = await client.mediaBlob(mxc, { thumb });
    const head = new Uint8Array(await b.slice(0, 16).arrayBuffer());
    const mime = sniffMedia(head);
    if (!mime || !allowed.includes(mime)) return '';
    const u = URL.createObjectURL(new Blob([b], { type: mime }));
    urls.set(k, u); return u;
  } catch { return ''; } finally { loading.delete(k); }
}
async function hydrate(scope) {
  const imgs = [...scope.querySelectorAll('img[data-mxc]:not([src])')].slice(0, 40);
  let i = 0;
  const worker = async () => {
    while (i < imgs.length) {
      const el = imgs[i++]; const mxc = el.dataset.mxc;
      const u = await blobUrl(mxc, el.dataset.thumb === '1' ? { w: Number(el.dataset.w) || 96, h: Number(el.dataset.w) || 96 } : null, IMG_OK);
      if (u && el.isConnected) { el.src = u; el.classList.add('ready'); }
    }
  };
  await Promise.all([worker(), worker(), worker(), worker()]);
}

// ── rendering ──
function avatarHtml(name, key, mxc, ch, size = '') {
  const ini = initials({ address: name });
  const innerHtml = ini ? escHtml(ini) : icon('person', { fill: true });
  const imgHtml = mxc ? `<img class="msg-av-img" alt="" data-mxc="${escHtml(mxc)}" data-thumb="1" data-w="96">` : '';
  const def = CHANNELS[ch] || CHANNELS.matrix;
  return `<span class="msg-av msg-hue-${escHtml(hueSlot(key))}${escHtml(size)}">${innerHtml}${imgHtml}<span class="msg-chan msg-chan-${escHtml(def.id)}" title="${escHtml(t(CHAN_LABEL[def.id]))}">${icon(def.icon, { size: 12 })}</span></span>`;
}
function previewText(row) {
  if (row.last_kind === 'text' || row.last_kind === 'notice') return row.last_body;
  return t(KIND_LABEL[row.last_kind] || KIND_LABEL.file);
}
function rowHtml(r) {
  const avHtml = avatarHtml(r.name, r.id, r.avatar, r.channel);
  const me = r.last_direction === 'out' ? `${t('tab.messaggi.you')} ` : '';
  const unreadHtml = r.unread ? `<span class="msg-unread${r.highlight ? ' hl' : ''}" aria-label="${escHtml(t('tab.messaggi.mx.unread', { n: r.unread }))}">${escHtml(r.unread > 99 ? '99+' : r.unread)}</span>` : '';
  const lockHtml = r.encrypted ? icon('lock', { size: 12 }) : '';
  return `<button type="button" class="sms-conv${r.id === openId ? ' active' : ''}" data-id="${escHtml(r.id)}" aria-current="${r.id === openId ? 'true' : 'false'}">${avHtml}
    <span class="msg-conv-main"><span class="msg-conv-top"><b>${escHtml(r.name || '…')}</b><span class="sms-when">${escHtml(r.last_ts_ms ? whenFmt(r.last_ts_ms) : '')}</span></span>
    <span class="msg-conv-bottom"><span class="sms-last">${lockHtml}${escHtml(me + previewText(r))}</span>${unreadHtml}</span></span></button>`;
}
function chipsHtml(counts) {
  const ids = ['all', ...Object.keys(CHANNELS)];
  return ids.filter(id => id === 'all' || counts[id]).map(id => {
    const label = id === 'all' ? t('tab.messaggi.mx.filter_all') : t(CHAN_LABEL[id]);
    return `<button type="button" class="msg-chip${filter === id ? ' on' : ''}" data-ch="${escHtml(id)}">${escHtml(label)} <small>${escHtml(counts[id] || 0)}</small></button>`;
  }).join('');
}

function buildShell() {
  const m = listModel(st, { channel: filter, q: query });
  const chipsRowHtml = chipsHtml(m.counts);
  const sideHtml = `<aside class="msg-side">
    <div class="sms-bar"><input id="sms-q" type="search" value="${escHtml(query)}" placeholder="${escHtml(t('tab.messaggi.search'))}" aria-label="${escHtml(t('tab.messaggi.search'))}">
      <span class="msg-menu-wrap"><button type="button" id="msg-menu-btn" class="btn msg-icon-btn" aria-haspopup="true" aria-expanded="false" aria-label="${escHtml(t('tab.messaggi.menu'))}">${icon('more_vert', { size: 20 })}</button>
        <div id="msg-menu" class="msg-menu" hidden><button type="button" id="mx-sms" class="msg-menu-item">${escHtml(t('tab.messaggi.mx.use_sms'))}</button>
          <button type="button" id="mx-out" class="msg-menu-item danger">${escHtml(t('tab.messaggi.mx.signout'))}</button></div></span></div>
    <div id="msg-chips" class="msg-chips">${chipsRowHtml}</div>
    <div id="sms-list" class="sms-list"></div></aside>`;
  root.innerHTML = `<div class="msg-app${openId ? ' msg-app--thread' : ''}">${sideHtml}<section id="sms-thread" class="sms-thread msg-main" aria-live="polite">${empty(t('tab.messaggi.pick'))}</section></div>`;
  const q = root.querySelector('#sms-q');
  q.oninput = () => { query = q.value; refreshList(); };
  const menu = root.querySelector('#msg-menu'); const mb = root.querySelector('#msg-menu-btn');
  mb.onclick = () => { menu.hidden = !menu.hidden; mb.setAttribute('aria-expanded', String(!menu.hidden)); };
  root.querySelector('#mx-sms').onclick = () => opts.useSms();
  root.querySelector('#mx-out').onclick = () => { menu.hidden = true; signOut(); };
  root.querySelector('#msg-chips').onclick = (e) => { const b = e.target.closest('[data-ch]'); if (b) { filter = b.dataset.ch; refreshList(); } };
  root.querySelector('#sms-list').onclick = (e) => { const b = e.target.closest('.sms-conv'); if (b) openRoom(b.dataset.id); };
  refreshList();
}

function refreshList() {
  if (!st || !root.querySelector('#sms-list')) return;
  const m = listModel(st, { channel: filter, q: query });
  const list = root.querySelector('#sms-list');
  const rowsHtml = m.rows.length ? m.rows.map(rowHtml).join('') : empty(t('tab.messaggi.mx.no_rooms'));
  list.innerHTML = rowsHtml;
  root.querySelector('#msg-chips').innerHTML = chipsHtml(m.counts);
  hydrate(list);
}

// ── thread ──
function textHtml(body) {
  return linkify(body).map(p => (p.t === 'link' ? `<a href="${escHtml(p.href)}" target="_blank" rel="noopener noreferrer nofollow">${escHtml(p.v)}</a>` : escHtml(p.v))).join('');
}
function stateHtml(m) {
  if (m.direction !== 'out') return '';
  if (m.status === 'sending') return `<span class="msg-state" title="${escHtml(t('tab.messaggi.sending'))}">${icon('schedule', { size: 12 })}</span>`;
  if (m.status === 'failed') return `<button type="button" class="msg-state fail" data-act="retry" data-txn="${escHtml(m.txn)}">${icon('error', { size: 12 })} ${escHtml(t('tab.messaggi.mx.retry'))}</button>`;
  return `<span class="msg-state${m.read ? ' read' : ''}" title="${escHtml(t(m.read ? 'tab.messaggi.mx.read' : 'tab.messaggi.mx.sent_state'))}">${icon('check', { size: 12 })}${m.read ? icon('check', { size: 12 }) : ''}</span>`;
}
function mediaHtml(m) {
  const keyHtml = escHtml(m.id);
  if (m.kind === 'encrypted') return `<div class="msg-enc">${icon('lock', { size: 14 })} ${escHtml(t('tab.messaggi.mx.enc_msg'))}</div>`;
  if (m.kind === 'image') {
    const src = m.thumbMxc || m.mxc;
    return m.mxc ? `<button type="button" class="msg-img" data-act="view" data-id="${keyHtml}"><img alt="${escHtml(m.filename)}" data-mxc="${escHtml(src)}" data-thumb="1" data-w="320"></button>` : `<div class="msg-file">${icon('image', { size: 16 })} ${escHtml(m.filename)}</div>`;
  }
  if (m.kind === 'voice' || m.kind === 'audio' || m.kind === 'video') {
    const durHtml = m.durationMs ? ` ${escHtml(clock(m.durationMs))}` : '';
    return `<div class="msg-av-play" data-id="${keyHtml}" data-kind="${escHtml(m.kind)}"><button type="button" class="btn msg-icon-btn" data-act="play" data-id="${keyHtml}" aria-label="${escHtml(t('tab.messaggi.mx.play'))}">${icon('play_arrow', { size: 22 })}</button><span>${escHtml(t(KIND_LABEL[m.kind]))}${durHtml}</span></div>`;
  }
  if (m.kind === 'file' || m.kind === 'other') {
    return `<button type="button" class="msg-file" data-act="download" data-id="${keyHtml}">${icon('download', { size: 16 })} <span>${escHtml(m.filename || t('tab.messaggi.mx.kind.file'))}</span>${m.size ? ` <small>${escHtml(Math.max(1, Math.round(m.size / 1024)))} KB</small>` : ''}</button>`;
  }
  return '';
}
function replyHtml(m) {
  if (!m.reply) return '';
  const body = m.reply.text in KIND_LABEL ? t(KIND_LABEL[m.reply.text]) : m.reply.text;
  return `<div class="msg-quote"><b>${escHtml(m.reply.sender)}</b><span>${escHtml(body)}</span></div>`;
}
function bubbleHtml(m, group) {
  const dir = m.direction === 'out' ? 'out' : 'in';
  const whoHtml = group && dir === 'in' && m.first ? `<b class="msg-who msg-hue-t${escHtml(hueSlot(m.sender))}">${escHtml(m.senderName)}</b>` : '';
  const quoteHtml = replyHtml(m);
  const mediaBlockHtml = mediaHtml(m);
  const bodyTextHtml = textHtml(m.body);
  const textBodyHtml = m.body && (m.kind === 'text' || m.kind === 'notice' || (m.body !== m.filename && m.kind !== 'encrypted')) ? `<div class="msg-text${m.kind === 'notice' ? ' notice' : ''}">${bodyTextHtml}</div>` : '';
  const editedHtml = m.edited ? `<small class="msg-edited">${escHtml(t('tab.messaggi.mx.edited'))}</small>` : '';
  const stHtml = stateHtml(m);
  const timeHtml = m.last ? `<small>${escHtml(timeFmt(m.ts_ms))}</small>` : '';
  return `<div class="sms-msg ${escHtml(dir)}${m.first ? ' first' : ''}${m.last ? ' last' : ''}" data-id="${escHtml(m.id)}" tabindex="0"><button type="button" class="msg-more" data-act="menu" data-id="${escHtml(m.id)}" aria-label="${escHtml(t('tab.messaggi.mx.msg_menu'))}">${icon('more_vert', { size: 16 })}</button>${whoHtml}${quoteHtml}${mediaBlockHtml}${textBodyHtml}<span class="msg-foot">${editedHtml}${timeHtml}${stHtml}</span></div>`;
}
function threadBodyHtml(r, msgs) {
  const group = r.members.size > 2;
  const olderHtml = r.prevBatch ? `<div class="msg-older"><button type="button" class="btn" data-act="older">${escHtml(t('tab.messaggi.mx.load_older'))}</button></div>` : '';
  const days = groupThread(msgs).map(d => { const itemsHtml = d.items.map(m => bubbleHtml(m, group)).join(''); return `<div class="msg-day"><span>${escHtml(dateFmt(d.ts_ms))}</span></div>${itemsHtml}`; }).join('');
  return `${olderHtml}${days || empty(t('tab.messaggi.empty_thread'))}`;
}
function headHtml(r) {
  const name = roomName(r, st.userId); const ch = channelOfRoom(r);
  const avHtml = avatarHtml(name, r.id, roomAvatar(r, st.userId), ch, ' msg-av--sm');
  return `<div class="msg-head"><button type="button" id="msg-back" class="btn msg-icon-btn msg-back" aria-label="${escHtml(t('tab.messaggi.back'))}">${icon('arrow_back', { size: 20 })}</button>${avHtml}<span class="msg-head-name"><b>${escHtml(name)}</b><small>${escHtml(t(CHAN_LABEL[ch]))}</small></span></div>`;
}
function composerHtml(r) {
  if (r.encrypted) return `<div class="sms-reply msg-composer"><p class="msg-note">${icon('lock', { size: 14 })} ${escHtml(t('tab.messaggi.mx.enc_note'))}</p></div>`;
  return `<div class="sms-reply msg-composer" id="mx-composer"><div id="mx-ctx"></div>
    <div class="msg-compose-row"><button type="button" class="btn msg-icon-btn" id="mx-attach" aria-label="${escHtml(t('tab.messaggi.mx.attach'))}" title="${escHtml(t('tab.messaggi.mx.attach'))}">${icon('attach_file', { size: 20 })}</button>
      <input type="file" id="mx-file" hidden>
      <textarea id="sms-text" rows="1" maxlength="8000" placeholder="${escHtml(t('tab.messaggi.mx.placeholder'))}" aria-label="${escHtml(t('tab.messaggi.mx.placeholder'))}"></textarea>
      <button type="button" class="btn msg-icon-btn" id="mx-mic" aria-label="${escHtml(t('tab.messaggi.mx.voice'))}" title="${escHtml(t('tab.messaggi.mx.voice'))}">${icon('mic', { size: 20 })}</button>
      <button type="button" id="sms-send" class="btn primary msg-send" aria-label="${escHtml(t('tab.messaggi.send'))}">${icon('send', { size: 20 })}</button></div>
    <div class="sms-reply-row"><span id="sms-status" class="sms-status" role="status"></span><small>${escHtml(t('tab.messaggi.mx.keys_note'))}</small></div></div>`;
}

async function openRoom(id) {
  openId = id; replyTo = null; pending = null;
  const r = st.rooms.get(id); if (!r) { openId = null; return; }
  if (opts.onRoom) opts.onRoom(id);
  root.querySelector('.msg-app').classList.add('msg-app--thread');
  const box = root.querySelector('#sms-thread');
  const headerHtml = headHtml(r); const composeHtml = composerHtml(r);
  box.innerHTML = `${headerHtml}<div class="msg-body" id="msg-body"></div>${composeHtml}`;
  box.querySelector('#msg-back').onclick = closeThread;
  wireThread(box, r);
  refreshThread(true);
  root.querySelectorAll('.sms-conv').forEach(b => { const on = b.dataset.id === id; b.classList.toggle('active', on); b.setAttribute('aria-current', String(on)); });
}
function closeThread() {
  openId = null; replyTo = null;
  if (opts.onRoom) opts.onRoom('');
  root.querySelector('.msg-app').classList.remove('msg-app--thread');
  root.querySelector('#sms-thread').innerHTML = empty(t('tab.messaggi.pick'));
  refreshList();
}

function refreshThread(scrollEnd) {
  const r = st.rooms.get(openId); const body = root.querySelector('#msg-body');
  if (!r || !body) return;
  const nearEnd = scrollEnd || body.scrollHeight - body.scrollTop - body.clientHeight < 120;
  const msgs = viewMessages(r, st.userId);
  body.innerHTML = threadBodyHtml(r, msgs);
  if (nearEnd) body.scrollTop = body.scrollHeight;
  hydrate(body);
  sendReceipt(r, msgs);
}

function sendReceipt(r, msgs) {
  if (document.visibilityState === 'hidden') return;
  const last = [...msgs].reverse().find(m => !m.txn && m.eventId && !m.eventId.startsWith('~'));
  if (!last || lastReceipt.get(r.id) === last.eventId) return;
  lastReceipt.set(r.id, last.eventId); r.notif = 0; r.markedUnread = false;
  client.readReceipt(r.id, last.eventId).catch(() => lastReceipt.delete(r.id));
}

function setStatus(key, vars) { const s = root.querySelector('#sms-status'); if (s) s.textContent = key ? t(key, vars) : ''; }
function ctxBar() {
  const c = root.querySelector('#mx-ctx'); if (!c) return;
  const r = st.rooms.get(openId);
  const quoteHtml = replyTo ? `<div class="msg-ctx">${icon('format_quote', { size: 16 })}<span><b>${escHtml(replyTo.sender)}</b> ${escHtml(replyTo.text in KIND_LABEL ? t(KIND_LABEL[replyTo.text]) : replyTo.text)}</span><button type="button" class="btn msg-icon-btn" data-act="unquote" aria-label="${escHtml(t('tab.messaggi.mx.quote_cancel'))}">${icon('close', { size: 16 })}</button></div>` : '';
  const fileHtml = pending ? `<div class="msg-ctx">${icon('attach_file', { size: 16 })}<span>${escHtml(pending.file.name)} <small>${escHtml(Math.max(1, Math.round(pending.file.size / 1024)))} KB</small></span><progress max="1" value="${escHtml(pending.progress || 0)}"${pending.busy ? '' : ' hidden'}></progress><button type="button" class="btn msg-icon-btn" data-act="unfile" aria-label="${escHtml(t('tab.messaggi.mx.attach_remove'))}">${icon('close', { size: 16 })}</button></div>` : '';
  c.innerHTML = `${quoteHtml}${fileHtml}`;
  c.onclick = (e) => { const b = e.target.closest('[data-act]'); if (!b) return; if (b.dataset.act === 'unquote') { replyTo = null; ctxBar(); } if (b.dataset.act === 'unfile' && !(pending && pending.busy)) { pending = null; ctxBar(); } };
  void r;
}

function wireThread(box, r) {
  const ta = box.querySelector('#sms-text');
  box.querySelector('#msg-body').onclick = (e) => onBodyClick(e, r);
  box.querySelector('#msg-body').oncontextmenu = (e) => { const m = e.target.closest('.sms-msg'); if (m) { e.preventDefault(); showMenu(m.dataset.id, e.clientX, e.clientY); } };
  let press = 0;
  box.querySelector('#msg-body').ontouchstart = (e) => { const m = e.target.closest('.sms-msg'); if (!m) return; const tc = e.touches[0]; press = setTimeout(() => showMenu(m.dataset.id, tc.clientX, tc.clientY), 500); };
  box.querySelector('#msg-body').ontouchend = box.querySelector('#msg-body').ontouchmove = () => clearTimeout(press);
  if (!ta) return;
  const grow = () => { ta.style.height = 'auto'; ta.style.height = `${Math.min(ta.scrollHeight, 140)}px`; };
  ta.oninput = grow;
  ta.onkeydown = (e) => { if (e.key === 'Enter' && !e.shiftKey && !e.isComposing) { e.preventDefault(); submit(); } };
  ta.onpaste = (e) => { const f = e.clipboardData && e.clipboardData.files && e.clipboardData.files[0]; if (f) { e.preventDefault(); pickFile(f); } };
  box.querySelector('#sms-send').onclick = submit;
  const fi = box.querySelector('#mx-file');
  box.querySelector('#mx-attach').onclick = () => fi.click();
  fi.onchange = () => { if (fi.files[0]) pickFile(fi.files[0]); fi.value = ''; };
  box.querySelector('#mx-mic').onclick = toggleRecording;
  box.ondragover = (e) => { if (e.dataTransfer && [...(e.dataTransfer.types || [])].includes('Files')) { e.preventDefault(); box.classList.add('drop'); } };
  box.ondragleave = () => box.classList.remove('drop');
  box.ondrop = (e) => { e.preventDefault(); box.classList.remove('drop'); const f = e.dataTransfer && e.dataTransfer.files && e.dataTransfer.files[0]; if (f) pickFile(f); };
}

async function pickFile(file) {
  if (uploadCap === null) uploadCap = (await client.uploadLimit().catch(() => null)) || 0;
  if (!checkUploadSize(file.size, uploadCap)) { setStatus('tab.messaggi.mx.err.too_big', { max: Math.round(uploadCap / 1048576) }); return; }
  if (!file.size) return;
  pending = { file, progress: 0, busy: false }; setStatus(''); ctxBar();
}

function echoAndSend(roomId, content, txn) {
  addLocalEcho(st, roomId, content, txn);
  if (openId === roomId) refreshThread(true);
  return doSend(roomId, content, txn);
}
async function doSend(roomId, content, txn) {
  try {
    const r = await client.send(roomId, content, txn);
    settleLocal(st, roomId, txn, r.event_id);
  } catch (e) {
    if (e instanceof MatrixError && e.status === 429 && e.retryAfterMs && e.retryAfterMs < 10000) { await new Promise(res => setTimeout(res, e.retryAfterMs)); return doSend(roomId, content, txn); }
    settleLocal(st, roomId, txn, null);
  }
  if (openId === roomId) refreshThread(true);
}

async function submit() {
  const ta = root.querySelector('#sms-text'); const roomId = openId; if (!ta || !roomId) return;
  const text = ta.value.trim();
  const q = replyTo ? replyTo.id : '';
  if (pending && !pending.busy) {
    const p = pending; p.busy = true; ctxBar(); setStatus('tab.messaggi.mx.uploading');
    try {
      const mime = p.file.type || 'application/octet-stream';
      const mxc = await client.upload(p.file, p.file.name, mime, { onProgress: x => { p.progress = x; const el = root.querySelector('#mx-ctx progress'); if (el) el.value = x; } });
      const content = mediaContent({ msgtype: msgtypeForMime(mime), mxc, filename: p.file.name, mime, size: p.file.size, replyTo: q });
      if (text) await client.send(roomId, textContent(text), newTxnId());   // caption as its own message (what bridges relay reliably)
      pending = null; replyTo = null; ta.value = ''; ctxBar(); setStatus('');
      await echoAndSend(roomId, content, newTxnId());
    } catch (e) { p.busy = false; ctxBar(); setStatus(e instanceof MatrixError && e.status === 413 ? 'tab.messaggi.mx.err.too_big_server' : 'tab.messaggi.mx.err.upload'); }
    return;
  }
  if (!text) return;
  ta.value = ''; ta.style.height = 'auto'; replyTo = null; ctxBar();
  await echoAndSend(roomId, textContent(text, q), newTxnId());
}

// ── voice message (MediaRecorder; ogg/opus preferred: what mautrix-whatsapp fully supports) ──
async function toggleRecording() {
  if (rec) return finishRecording(true);
  if (!navigator.mediaDevices || typeof MediaRecorder === 'undefined') return setStatus('tab.messaggi.mx.err.no_recorder');
  const mime = pickVoiceMime(m => MediaRecorder.isTypeSupported(m));
  let stream;
  try { stream = await navigator.mediaDevices.getUserMedia({ audio: true }); } catch { return setStatus('tab.messaggi.mx.err.mic_denied'); }
  const mr = mime ? new MediaRecorder(stream, { mimeType: mime }) : new MediaRecorder(stream);
  rec = { mr, stream, chunks: [], started: Date.now(), mime: mr.mimeType || mime || 'audio/webm', roomId: openId, replyTo: replyTo ? replyTo.id : '', cancelled: false, timer: 0 };
  mr.ondataavailable = e => { if (e.data && e.data.size) rec.chunks.push(e.data); };
  mr.onstop = onRecorded;
  mr.start();
  rec.timer = setInterval(() => { const ms = Date.now() - rec.started; const b = root.querySelector('#mx-mic'); if (b) b.innerHTML = `${icon('stop', { size: 20 })}<small>${escHtml(clock(ms))}</small>`; if (ms > MAX_VOICE_MS) finishRecording(true); }, 250);
  const c = root.querySelector('#mx-ctx');
  if (c) { c.innerHTML = `<div class="msg-ctx rec"><span class="msg-rec-dot"></span><span>${escHtml(t('tab.messaggi.mx.recording'))}</span><button type="button" class="btn" id="mx-rec-cancel">${escHtml(t('tab.messaggi.mx.voice_cancel'))}</button></div>`; c.querySelector('#mx-rec-cancel').onclick = cancelRecording; }
}
function endRecordingUi() { if (rec) { clearInterval(rec.timer); rec.stream.getTracks().forEach(x => x.stop()); } const b = root && root.querySelector('#mx-mic'); if (b) b.innerHTML = icon('mic', { size: 20 }); if (root && root.querySelector('#mx-ctx')) ctxBar(); }
function finishRecording() { if (rec && rec.mr.state !== 'inactive') rec.mr.stop(); }
function cancelRecording() { if (!rec) return; rec.cancelled = true; if (rec.mr.state !== 'inactive') rec.mr.stop(); else { endRecordingUi(); rec = null; } }
async function onRecorded() {
  const r = rec; endRecordingUi(); rec = null;
  if (!r || r.cancelled || !r.chunks.length) return;
  const durationMs = Date.now() - r.started;
  const blob = new Blob(r.chunks, { type: r.mime });
  if (durationMs < 500) return;
  try {
    if (uploadCap === null) uploadCap = (await client.uploadLimit().catch(() => null)) || 0;
    if (!checkUploadSize(blob.size, uploadCap)) return setStatus('tab.messaggi.mx.err.too_big', { max: Math.round(uploadCap / 1048576) });
    setStatus('tab.messaggi.mx.uploading');
    const mxc = await client.upload(blob, voiceFilename(r.mime), r.mime);
    const content = mediaContent({ msgtype: 'm.audio', mxc, filename: voiceFilename(r.mime), mime: r.mime, size: blob.size, durationMs, voice: true, replyTo: r.replyTo });
    replyTo = null; setStatus('');
    await echoAndSend(r.roomId, content, newTxnId());
  } catch { setStatus('tab.messaggi.mx.err.upload'); }
}

// ── per-message actions ──
function msgOf(id) { const r = st.rooms.get(openId); return r ? viewMessages(r, st.userId).find(m => m.id === id) : null; }
function closeMenu() { const m = root.querySelector('.msg-ctxmenu'); if (m) m.remove(); }
function showMenu(id, x, y) {
  closeMenu();
  const m = msgOf(id); const r = st.rooms.get(openId); if (!m || !r) return;
  const items = [];
  if (!r.encrypted && m.status === 'sent' && m.kind !== 'encrypted') items.push(['reply', 'tab.messaggi.mx.reply']);
  if (m.body && m.kind !== 'encrypted') items.push(['copy', 'tab.messaggi.mx.copy']);
  if (m.status === 'failed') { items.push(['retry', 'tab.messaggi.mx.retry']); items.push(['discard', 'tab.messaggi.mx.discard']); }
  if (m.direction === 'out' && m.status === 'sent') items.push(['delete', 'tab.messaggi.mx.delete']);
  if (!items.length) return;
  const menu = document.createElement('div'); menu.className = 'msg-ctxmenu'; menu.setAttribute('role', 'menu');
  const labels = { reply: t('tab.messaggi.mx.reply'), copy: t('tab.messaggi.mx.copy'), retry: t('tab.messaggi.mx.retry'), discard: t('tab.messaggi.mx.discard'), delete: t('tab.messaggi.mx.delete') };
  menu.innerHTML = items.map(([a]) => `<button type="button" role="menuitem" class="msg-menu-item${a === 'delete' ? ' danger' : ''}" data-a="${escHtml(a)}">${escHtml(labels[a])}</button>`).join('');
  const box = root.querySelector('.msg-app').getBoundingClientRect();
  menu.style.left = `${Math.max(4, Math.min(x - box.left, box.width - 180))}px`; menu.style.top = `${Math.max(4, y - box.top)}px`;
  menu.onclick = (e) => { const b = e.target.closest('[data-a]'); if (!b) return; closeMenu(); action(b.dataset.a, m); };
  root.querySelector('.msg-app').appendChild(menu);
  const first = menu.querySelector('button'); if (first) first.focus();
}
async function action(a, m) {
  const roomId = openId;
  if (a === 'reply') { replyTo = { id: m.id, sender: m.senderName, text: m.kind === 'text' || m.kind === 'notice' ? m.body.slice(0, 90) : m.kind }; ctxBar(); const ta = root.querySelector('#sms-text'); if (ta) ta.focus(); }
  if (a === 'copy') { try { await navigator.clipboard.writeText(m.body); toast(t('tab.messaggi.mx.copied')); } catch { /* clipboard blocked */ } }
  if (a === 'retry') { const c = retryLocal(st, roomId, m.txn); if (c) { refreshThread(true); doSend(roomId, c, m.txn); } }
  if (a === 'discard') { dropLocal(st, roomId, m.txn); refreshThread(); }
  if (a === 'delete') {
    if (!window.confirm(t('tab.messaggi.mx.confirm_delete'))) return;
    try { await client.redact(roomId, m.id, newTxnId()); removeEvent(st, roomId, m.id); refreshThread(); } catch { toast(t('tab.messaggi.mx.err.delete')); }
  }
}

async function onBodyClick(e, r) {
  const b = e.target.closest('[data-act]'); if (!b) return;
  const act = b.dataset.act;
  if (act === 'menu') { const rc = b.getBoundingClientRect(); return showMenu(b.dataset.id, rc.left, rc.bottom); }
  if (act === 'retry') { const c = retryLocal(st, r.id, b.dataset.txn); if (c) { refreshThread(true); doSend(r.id, c, b.dataset.txn); } return; }
  if (act === 'older') {
    b.disabled = true;
    try { const page = await client.messages(r.id, r.prevBatch); applyMessagesPage(st, r.id, page); } catch { toast(t('tab.messaggi.mx.err.network')); }
    const body = root.querySelector('#msg-body'); const h = body.scrollHeight; refreshThread(); body.scrollTop = body.scrollHeight - h; return;
  }
  const m = msgOf(b.dataset.id); if (!m || !m.mxc) return;
  if (act === 'view') { const u = await blobUrl(m.mxc, null, IMG_OK); if (u) openLightbox(u, m.filename); else toast(t('tab.messaggi.mx.err.media')); }
  if (act === 'play') {
    const host = b.closest('.msg-av-play'); if (host.querySelector('audio,video')) return;
    const u = await blobUrl(m.mxc, null, AV_OK); if (!u) return toast(t('tab.messaggi.mx.err.media'));
    const el = document.createElement(m.kind === 'video' ? 'video' : 'audio'); el.controls = true; el.src = u; el.preload = 'auto';
    if (m.kind === 'video') el.className = 'msg-video';
    host.replaceChildren(el); el.play().catch(() => {});
  }
  if (act === 'download') {
    try {
      const blob = await client.mediaBlob(m.mxc);
      const u = URL.createObjectURL(new Blob([blob], { type: 'application/octet-stream' }));   // never rendered: always a download
      const a = document.createElement('a'); a.href = u; a.download = (m.filename || 'file').replace(/[\\/:*?"<>|\x00-\x1f]/g, '_').slice(0, 120); a.rel = 'noopener'; document.body.appendChild(a); a.click(); a.remove();
      setTimeout(() => URL.revokeObjectURL(u), 10000);
    } catch { toast(t('tab.messaggi.mx.err.media')); }
  }
}

function openLightbox(url, name) {
  const d = document.createElement('dialog'); d.className = 'msg-lightbox';
  const img = document.createElement('img'); img.src = url; img.alt = name || '';   // an <img> never runs script, even for a mislabeled file
  const x = document.createElement('button'); x.type = 'button'; x.className = 'btn'; x.textContent = t('tab.messaggi.mx.close');
  x.onclick = () => d.close(); d.onclose = () => d.remove(); d.append(img, x);
  document.body.appendChild(d); d.showModal();
}

function onKey(e) {
  if (!root || !root.isConnected) return;
  const typing = /^(INPUT|TEXTAREA|SELECT)$/.test((e.target && e.target.tagName) || '');
  if (e.key === '/' && !typing && !e.ctrlKey && !e.metaKey) { const q = root.querySelector('#sms-q'); if (q) { e.preventDefault(); q.focus(); } }
  if (e.key === 'Escape') { if (root.querySelector('.msg-ctxmenu')) return closeMenu(); if (rec) return cancelRecording(); if (replyTo) { replyTo = null; return ctxBar(); } if (!typing && openId && root.contains(e.target)) closeThread(); }
}
