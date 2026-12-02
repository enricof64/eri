// SPDX-License-Identifier: AGPL-3.0-only
/**
 * ERI Architect in the Studio (docs/brain-assist/SPEC.md §814): a chat zone where the owner builds agents by
 * talking, and the same zone inside an agent's edit screen to modify that agent. It exists only when
 * `GET /v1/builder/status` says so (the server: flag on, the owner, a web or desktop login); on a 404 the Studio is
 * exactly as before. Mounted through js/chat/studio-panels.js (tab «Architect» + an edit-screen section).
 *
 * Secrets never go through the chat: «Secret» opens a masked input that posts to `/v1/builder/secrets` and puts only
 * `{{secret:name}}` in the message. If a key is pasted anyway the server moves it to the vault and sends back
 * `user_text_redacted`; the bubble then shows the reference. Every change is an approval card with the exact diff
 * (decided with the chat's own endpoint); the last applied change can be undone. Pure logic: architect-model.js.
 * Every server string is escaped.
 */
import { t, lang } from '../i18n.js';
import { escHtml, toast, modal } from '../ui.js';
import { assist as rawAssist, ChatSocket } from './client.js';
import { TurnState, newTurnId } from './stream.js';
import { renderMarkdown } from './markdown.js';
import * as appr from './approvals.js';
import * as M from './architect-model.js';

const enc = encodeURIComponent;
const S = { status: null, secrets: [], changes: [], msgs: [], turn: null, cards: [], conv: null, sock: null, target: null,
  busy: false };
let transport = rawAssist;
let redraw = () => {};
let errorText = e => String((e && e.message) || e);
const assist = (path, opts) => transport(path, opts);
const fail = e => toast(errorText(e));

function configure(c) {
  wireOnce();
  if (c.assist) transport = c.assist;
  if (c.render) redraw = c.render;
  if (c.errorText) errorText = c.errorText;
}

/** Feature detection: the server answers 404 to everybody who may not use it (an app, a non-owner, flag off). */
let probing = null;
function setCaps() {
  probing = probing || probe().finally(() => { probing = null; });
  return probing;
}

async function probe() {
  try { S.status = await assist('/v1/builder/status'); } catch (_) { S.status = null; }
  if (!M.isAvailable(S.status)) S.status = null;
}

const visible = () => M.isAvailable(S.status);

async function load() {
  if (!visible()) return;
  try { S.secrets = (await assist('/v1/builder/secrets')).secrets || []; } catch (_) { S.secrets = []; }
  try { S.changes = (await assist('/v1/builder/changes')).changes || []; } catch (_) { S.changes = []; }
  paint();
}

function reset() { dispose(); }

function dispose() {
  if (S.turn && S.sock) S.sock.send({ type: 'cancel', turn_id: S.turn.turnId });
  if (S.conv) assist(`/v1/history/conversations/${enc(S.conv.id)}`, { method: 'DELETE' }).catch(() => {});
  if (S.sock) S.sock.close();
  Object.assign(S, { sock: null, conv: null, msgs: [], turn: null, cards: [], target: null });
}

// ── rendering ───────────────────────────────────────────────────────────────

function msgsHtml() {
  const rows = S.msgs.map(m => `<div class="st-msg st-msg--${escHtml(m.role)}">`
    + (m.role === 'assistant' ? '<div class="chat-md">' + renderMarkdown(m.text || '') + '</div>' : `<p>${escHtml(m.text)}</p>`)
    + (m.redacted ? `<small class="chat-auto-dim">${escHtml(t('tab.chat.studio.arch.redacted'))}</small>` : '')
    + (m.error ? `<small class="chat-auto-err">${escHtml(m.error)}</small>` : '') + '</div>').join('');
  const live = S.turn ? '<div class="st-msg st-msg--assistant st-msg--live">'
    + (S.turn.text ? '<div class="chat-md">' + renderMarkdown(S.turn.text) + '</div>'
      : `<p class="chat-auto-dim">${escHtml(S.turn.status || t('tab.chat.studio.test.thinking'))}</p>`) + '</div>' : '';
  return rows + live || `<p class="chat-auto-empty">${escHtml(S.target ? t('tab.chat.studio.arch.empty_agent') : t('tab.chat.studio.arch.empty'))}</p>`;
}

const STATE_TEXT = () => ({ pending: t('tab.chat.approval.state.pending'), phone: t('tab.chat.approval.state.phone'),
  expired: t('tab.chat.approval.state.expired'), approved: t('tab.chat.approval.state.approved'), executed: t('tab.chat.approval.state.executed'),
  failed: t('tab.chat.approval.state.failed'), denied: t('tab.chat.approval.state.denied'), cancelled: t('tab.chat.approval.state.cancelled') });
const stateText = (c, now) => STATE_TEXT()[appr.stateKey(c, now)] || '';

function cardsHtml() {
  const now = Date.now() / 1000;
  return S.cards.filter(c => c.status === 'pending' || c.status === 'approved').map(c => {
    const can = appr.actionable(c, now);
    return `<div class="chat-auto-item st-arch-card" data-arch-card="${escHtml(c.id)}">
      <strong>${escHtml(c.title)}</strong>
      <pre class="st-arch-diff">${escHtml(c.body || c.paramsText)}</pre>
      <div class="chat-auto-row">
        ${can ? `<button type="button" class="btn btn--primary" data-arch="approve" data-id="${escHtml(c.id)}">${escHtml(t('tab.chat.studio.arch.approve'))}</button>
        <button type="button" class="btn" data-arch="deny" data-id="${escHtml(c.id)}">${escHtml(t('tab.chat.studio.arch.deny'))}</button>
        <span class="chat-auto-dim">${escHtml(appr.countdown(c, now))}</span>`
        : `<span class="chat-auto-dim">${escHtml(stateText(c, now))}</span>`}
      </div></div>`;
  }).join('');
}

function sideHtml() {
  const rows = M.secretRows(S.secrets).map(s => {
    const meta = s.label + (s.used ? ' · ' + t('tab.chat.studio.arch.used', { n: String(s.used) }) : '');
    return `<li class="chat-auto-item"><div class="chat-auto-row">
      <code>${escHtml(s.ref)}</code><span class="chat-auto-dim">${escHtml(meta)}</span>
      <span class="chat-grow"></span>
      <button type="button" class="btn" data-arch="rotate" data-name="${escHtml(s.name)}">${escHtml(t('tab.chat.studio.arch.rotate'))}</button>
      <button type="button" class="btn" data-arch="delete" data-name="${escHtml(s.name)}">${escHtml(t('tab.chat.studio.arch.delete'))}</button></div></li>`;
  }).join('');
  const last = M.lastUndoable(S.changes);
  const recentHtml = S.changes.slice(0, 5).map(c => `<li class="chat-auto-dim">${escHtml(c.summary + (c.undone ? ' · ' + t('tab.chat.studio.arch.undone') : ''))}</li>`).join('')
    || `<li class="chat-auto-empty">${escHtml(t('tab.chat.studio.arch.no_changes'))}</li>`;
  return `<h3>${escHtml(t('tab.chat.studio.arch.secrets'))}</h3>
    <p class="chat-auto-dim">${escHtml(t('tab.chat.studio.arch.secrets_hint'))}</p>
    ${S.status && S.status.vault === false ? `<p class="chat-auto-note" data-tone="warn">${escHtml(t('tab.chat.studio.arch.err.nokey'))}</p>` : ''}
    <ul class="chat-auto-list">${rows || `<li class="chat-auto-empty">${escHtml(t('tab.chat.studio.arch.no_secrets'))}</li>`}</ul>
    <h3>${escHtml(t('tab.chat.studio.arch.changes'))}</h3>
    <ul class="chat-auto-list">${recentHtml}</ul>
    <button type="button" class="btn" data-arch="undo"${last ? '' : ' disabled'}>${escHtml(t('tab.chat.studio.arch.undo'))}</button>`;
}

function zoneHtml(agent) {
  const title = agent ? t('tab.chat.studio.arch.title_agent', { name: agent.name }) : t('tab.chat.studio.arch.title');
  return `<div class="st-arch" data-arch-root>
    <div class="st-arch-main">
      <div class="st-test-head"><strong>${escHtml(title)}</strong><span class="chat-grow"></span>
        <button type="button" class="btn" data-arch="new"${S.msgs.length ? '' : ' disabled'}>${escHtml(t('tab.chat.studio.test.reset'))}</button></div>
      <p class="chat-auto-dim">${escHtml(t('tab.chat.studio.arch.hint'))}</p>
      <div class="st-test-log" data-arch-log aria-live="polite">${msgsHtml()}</div>
      <div data-arch-cards>${cardsHtml()}</div>
      <form class="st-test-form" data-arch-form>
        <textarea class="st-test-input" rows="2" maxlength="8000" data-arch-input placeholder="${escHtml(t('tab.chat.studio.arch.placeholder'))}"
          aria-label="${escHtml(t('tab.chat.studio.arch.placeholder'))}"${S.turn ? ' disabled' : ''}></textarea>
        <button type="button" class="btn" data-arch="secret">${escHtml(t('tab.chat.studio.arch.secret'))}</button>
        <button class="btn btn--primary"${S.turn ? ' disabled' : ''}>${escHtml(t('tab.chat.studio.test.send'))}</button>
      </form>
    </div>
    <aside class="st-arch-side" data-arch-side>${sideHtml()}</aside></div>`;
}

/** Repaints the zone in place (focus and the typed text survive). */
function paint() {
  for (const root of document.querySelectorAll('[data-arch-root]')) {
    const typed = root.querySelector('[data-arch-input]')?.value || '';
    const agent = S.target;
    const host = root.parentElement;
    if (!host) continue;
    host.innerHTML = zoneHtml(agent);
    const input = host.querySelector('[data-arch-input]');
    if (input) { input.value = typed; if (!S.turn) input.focus(); }
    const log = host.querySelector('[data-arch-log]');
    if (log) log.scrollTop = log.scrollHeight;
  }
}

// ── chat ────────────────────────────────────────────────────────────────────

function socket() {
  if (!S.sock) S.sock = new ChatSocket({ lang, onMessage, onState: () => {} });
  return S.sock;
}

function onMessage(msg) {
  if (msg.type === 'device_action') { S.sock?.send({ type: 'action_result', id: msg.id, ok: false, error: 'unsupported' }); return; }
  if (msg.type === 'user_text_redacted') { S.msgs = M.applyRedaction(S.msgs, msg); paint(); return; }
  if (msg.type === 'approval_request' || msg.type === 'approval_update') {
    S.cards = appr.applyCard(S.cards, msg.approval).filter(appr.pinned);
    if (msg.type === 'approval_update') load();
    paint();
    return;
  }
  if (!S.turn || !S.turn.apply(msg)) return;
  if (S.turn.done) {
    const tr = S.turn;
    S.msgs.push({ role: 'assistant', text: tr.text, error: tr.error && !tr.cancelled ? errorText({ code: tr.error.code, message: tr.error.message }) : '' });
    S.turn = null;
    load();
  }
  paint();
}

async function send(text) {
  if (S.turn || !text.trim() || !S.status || !S.status.agent) return;
  try {
    if (!S.conv) S.conv = await assist('/v1/history/conversations', { body: { title: t('tab.chat.studio.arch.title').slice(0, 200) } });
  } catch (e) { fail(e); return; }
  const turnId = newTurnId();
  const first = S.msgs.length === 0;
  S.turn = new TurnState(turnId);
  S.msgs.push({ role: 'user', text, turnId });
  paint();
  try {
    await socket().sendAll([{ type: 'text', turn_id: turnId, conversation_id: S.conv.id, agent_id: S.status.agent.id,
      text: first ? M.targetNote(S.target, text) : text }]);
  } catch (_) {
    S.msgs.push({ role: 'assistant', text: '', error: errorText({ code: 'ws.closed' }) });
    S.turn = null;
    paint();
  }
}

async function decide(id, decision) {
  const card = S.cards.find(c => c.id === id);
  if (!card || !card.nonce) return;
  try {
    const r = await assist(`/v1/app/approvals/${enc(id)}`, { body: { decision, nonce: card.nonce } });
    S.cards = appr.applyCard(S.cards, { ...r, nonce: null, can_approve: false });
  } catch (e) { fail(e); }
  paint();
}

// ── vault, undo ─────────────────────────────────────────────────────────────

const ERR_TEXT = () => ({ changed: t('tab.chat.studio.arch.err.changed'), nothing: t('tab.chat.studio.arch.err.nothing'),
  nokey: t('tab.chat.studio.arch.err.nokey'), exists: t('tab.chat.studio.arch.err.exists'), surface: t('tab.chat.studio.arch.err.surface'),
  generic: t('tab.chat.studio.arch.err.generic') });
const errMsg = e => ERR_TEXT()[M.errorKey(e && e.code)];

function secretModal(rotate) {
  const bk = modal(`<h2 id="st-s-h">${escHtml(rotate ? t('tab.chat.studio.arch.rotate_title') : t('tab.chat.studio.arch.secret_title'))}</h2>
    <p class="chat-auto-dim">${escHtml(t('tab.chat.studio.arch.secret_hint', { ref: M.refOf('name') }))}</p>
    <form data-secret-form autocomplete="off">
      ${rotate ? '' : `<label>${escHtml(t('tab.chat.studio.arch.secret_label'))}<input name="label" maxlength="60" autocomplete="off"></label>`}
      <label>${escHtml(t('tab.chat.studio.arch.secret_value'))}<input name="value" type="password" autocomplete="new-password" spellcheck="false" required></label>
      <div class="chat-form-actions"><span class="chat-grow"></span>
        <button type="button" class="btn" data-close>${escHtml(t('common.cancel'))}</button>
        <button class="btn btn--primary">${escHtml(t('tab.chat.studio.arch.secret_save'))}</button></div></form>`);
  bk.querySelector('.modal').setAttribute('aria-labelledby', 'st-s-h');
  bk.querySelector('[data-close]').onclick = () => bk.remove();
  return new Promise(resolve => {
    bk.querySelector('[data-secret-form]').onsubmit = e => {
      e.preventDefault();
      const f = e.target;
      const out = { value: f.elements.value.value, label: f.elements.label ? f.elements.label.value : '' };
      f.elements.value.value = '';
      bk.remove();
      resolve(out);
    };
    bk.addEventListener('click', e => { if (e.target === bk) resolve(null); });
    bk.querySelector('[data-close]').addEventListener('click', () => resolve(null));
    bk.querySelector('input[name=value]').focus();
  });
}

async function addSecret() {
  const got = await secretModal(false);
  if (!got || !got.value) return;
  const base = M.secretSlug(got.label) || 'secret';
  const taken = new Set(S.secrets.map(s => s.name));
  let name = base, n = 2;
  while (taken.has(name)) name = `${base.slice(0, 44)}-${n++}`;
  try {
    const r = await assist('/v1/builder/secrets', { body: { name, value: got.value, label: got.label } });
    S.secrets = [...S.secrets, r];
    const input = document.querySelector('[data-arch-input]');
    if (input) input.value = M.insertRef(input.value, M.refOf(r.name), input.selectionStart);
  } catch (e) { toast(errMsg(e)); }
  paint();
}

async function rotateSecret(name) {
  const got = await secretModal(true);
  if (!got || !got.value) return;
  try { await assist(`/v1/builder/secrets/${enc(name)}`, { method: 'PUT', body: { value: got.value } }); toast(t('tab.chat.studio.arch.rotated')); } catch (e) { fail(e); }
  await load();
}

async function deleteSecret(name) {
  if (!confirm(t('tab.chat.studio.arch.delete_confirm', { name }))) return;
  try { await assist(`/v1/builder/secrets/${enc(name)}`, { method: 'DELETE' }); } catch (e) { fail(e); }
  await load();
}

async function undo() {
  if (!confirm(t('tab.chat.studio.arch.undo_confirm'))) return;
  try {
    const r = await assist('/v1/builder/undo', { method: 'POST' });
    toast(t('tab.chat.studio.arch.undone_toast', { what: (r.undone || []).join(', ') }));
  } catch (e) { toast(errMsg(e)); }
  await load();
  try { ctxReload(); } catch (_) { /* the list refreshes on the next visit */ }
}

let ctxReload = () => {};

function onClick(e) {
  const b = e.target.closest('[data-arch]');
  if (!b) return false;
  const a = b.dataset.arch;
  if (a === 'secret') addSecret();
  else if (a === 'rotate') rotateSecret(b.dataset.name);
  else if (a === 'delete') deleteSecret(b.dataset.name);
  else if (a === 'undo') undo();
  else if (a === 'new') { dispose(); paint(); }
  else if ((a === 'approve' || a === 'deny') && e.isTrusted) decide(b.dataset.id, a === 'approve' ? 'approve' : 'deny');
  else if (a === 'restore') sendRestore();
  return true;
}

let wired = false;
/** One delegated listener for every zone on the page (the tab and the edit-screen section). */
function wireOnce() {
  if (wired) return;
  wired = true;
  document.addEventListener('submit', e => {
    if (!e.target.matches || !e.target.matches('[data-arch-form]')) return;
    e.preventDefault();
    const input = e.target.querySelector('[data-arch-input]');
    const text = input.value;
    input.value = '';
    send(text);
  });
  document.addEventListener('keydown', e => {
    if (e.key === 'Enter' && !e.shiftKey && e.target.matches && e.target.matches('[data-arch-input]')) {
      e.preventDefault();
      e.target.closest('[data-arch-form]').requestSubmit();
    }
  });
}

function sendRestore() { send('Restore this agent to its original definition (restore_original).'); }

export const panel = { id: 'architect', labelKey: 'tab.chat.studio.arch.tab', visible, configure, setCaps, load, reset,
  html: () => { const bodyHtml = zoneHtml(null); return `<div class="st-arch-host">${bodyHtml}</div>`; }, onClick };

/** Inside an agent's edit screen: «Modify with Architect» (the same zone, aimed at this agent). */
export const section = {
  id: 'architect', visible, configure, setCaps,
  html: (agent, editable) => (editable ? `<details class="st-arch-section"><summary>${escHtml(t('tab.chat.studio.arch.modify'))}</summary>
      <div class="st-arch-host" data-arch-agent="${escHtml(agent.id)}"></div></details>` : ''),
  mount(el, agent, editable) {
    if (!editable) return;
    const host = el.querySelector('.st-arch-host');
    if (!host) return;
    if (!S.target || S.target.id !== agent.id) { dispose(); S.target = { id: agent.id, name: agent.name }; }
    host.innerHTML = zoneHtml(S.target);
    const restore = M.canRestoreOriginal(agent)
      ? `<button type="button" class="btn" data-arch="restore">${escHtml(t('tab.chat.studio.arch.restore'))}</button>` : '';
    host.querySelector('.st-arch-side')?.insertAdjacentHTML('beforeend', restore);
    el.addEventListener('click', e => { if (onClick(e)) e.stopPropagation(); });
    load();
  },
};

export function setReload(fn) { if (typeof fn === 'function') ctxReload = fn; }
