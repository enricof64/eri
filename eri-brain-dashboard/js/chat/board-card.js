// SPDX-License-Identifier: MPL-2.0
// The chat board card (SPEC §915.7): the cards of a multi-question message as one block in the chat — number, title,
// state (text, never colour alone), executor, elapsed time, a one-line result — with «Stop all» and «Stop» per card.
// Everything comes from the server's compact snapshot (`public_board`, live in `conversation_updated` reason
// `board_update`, or `GET /v1/app/tasks-bg/{id}` when a chat is reopened); the only state kept here is the
// last snapshot per board and which boards the person opened or closed by hand.
import { fmtMs } from './steps.js';

// The page's translator (js/i18n.js), set by the message renderer: keeps this module free of DOM-bound imports.
let t = (key, p, fallback) => fallback ?? key;
export const useTranslator = fn => { t = fn; };

const escHtml = v => String(v ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' })[c]);

const LIVE_BOARD = new Set(['planning', 'running', 'synthesizing']);
const OPEN_CARD = new Set(['todo', 'doing']);
const OUTCOME_STATES = new Set(['done', 'failed', 'denied', 'expired', 'cancelled']);

/** The snapshot with the higher `rev` (events can arrive out of order, and a reload can be older than an event). */
export function newer(prev, next) {
  if (!next || typeof next !== 'object' || !Array.isArray(next.cards)) return prev || null;
  if (!prev) return next;
  return Number(next.rev || 0) >= Number(prev.rev || 0) ? next : prev;
}

/**
 * What the card shows. `at` = when the snapshot arrived (ms), `now` the clock (injected for tests): a running
 * card's elapsed time is the server's `elapsed_s` plus the time since the snapshot came. `pending` = ids of the
 * approval cards the person still has to answer in this chat; `outcomes` = approval id → how it ended (`done`,
 * `failed`, `denied`, `expired`, `cancelled`), from the chat's own `approval_outcome` entries. Pure.
 */
export function boardModel(snap, now = Date.now(), { at = now, pending = [], outcomes = {} } = {}) {
  const b = snap || {};
  const live = LIVE_BOARD.has(b.state);
  const cards = (Array.isArray(b.cards) ? b.cards : []).map(c => {
    const doing = c.state === 'doing';
    const running = doing && !c.waiting;
    const base = Math.max(0, Number(c.elapsed_s) || 0) * 1000;
    const elapsed = running ? base + Math.max(0, now - at) : (base > 0 ? base : null);
    const ids = Array.isArray(c.approvals) ? c.approvals.filter(Boolean) : [];
    const ended = ids.map(id => outcomes[id]).find(Boolean);
    const approval = !ids.length ? '' : ids.some(id => pending.includes(id)) ? 'pending' : (OUTCOME_STATES.has(ended) ? ended : 'unknown');
    const err = c.error && typeof c.error === 'object' ? { code: String(c.error.code || 'failed'), text: String(c.error.text || '') } : null;
    return {
      id: String(c.id), n: Number(c.n) || 0, title: String(c.title || ''), state: String(c.state || 'todo'),
      view: doing && c.waiting ? 'waiting' : String(c.state || 'todo'),
      agent: c.executor && c.executor.kind === 'agent' ? String(c.executor.agent || '') : '',
      elapsed, ticking: running, short: String(c.result_short || '').trim(), error: err, approval,
      canStop: live && b.state !== 'synthesizing' && OPEN_CARD.has(c.state),
    };
  });
  const running = cards.filter(c => c.state === 'doing' && c.view !== 'waiting').length;
  const failed = cards.filter(c => c.state === 'blocked').length;
  return {
    id: String(b.id || ''), rev: Number(b.rev) || 0, state: String(b.state || 'running'), live,
    done: Number(b.done) || cards.filter(c => c.state === 'done').length, total: Number(b.total) || cards.length,
    running, failed, limit: Number(b.limits && b.limits.parallel) || 0, cards,
    canStopAll: live && b.state !== 'synthesizing', canStart: b.state === 'planning',
    ticking: cards.some(c => c.ticking),
  };
}

const byHand = new Map();     // board id → true/false: opened or closed by the person; memory only

/** Open while the board works, one line once it ended; the person's own choice wins. */
export function isOpen(m) { return byHand.has(m.id) ? byHand.get(m.id) : m.live; }
export function toggleOpen(m) { byHand.set(m.id, !isOpen(m)); }

const stateLabel = view => t(`tab.chat.chatboard.card_${view}`);
const errLabel = code => t(`tab.chat.chatboard.err_${code}`, undefined, code);

function cardHtml(c, m) {
  const whoHtml = c.agent ? `<span class="chat-board-who">${escHtml(c.agent)}</span>` : '';
  const atAttr = c.ticking ? ' data-board-at="' + escHtml(Date.now() - c.elapsed) + '"' : '';
  const time = c.elapsed != null ? '<span class="chat-board-time"' + atAttr + '>' + escHtml(fmtMs(c.elapsed)) + '</span>' : '';
  const line = c.error ? `${errLabel(c.error.code)}${c.error.text ? ' · ' + c.error.text : ''}` : c.short;
  const approvalHtml = c.approval
    ? `<span class="chat-board-approval chat-board-approval--${escHtml(c.approval)}">${escHtml(t(`tab.chat.chatboard.approval_${c.approval}`))}</span>` : '';
  const stop = c.canStop
    ? `<button type="button" class="chat-board-stop" data-board-stop-card="${escHtml(c.id)}" data-board="${escHtml(m.id)}"`
      + ` aria-label="${escHtml(t('tab.chat.chatboard.stop_card', { title: c.title }))}">${escHtml(t('tab.chat.chatboard.stop'))}</button>` : '';
  return `<li class="chat-board-card chat-board-card--${escHtml(c.view)}" data-card="${escHtml(c.id)}">`
    + `<span class="chat-board-n" aria-hidden="true">${Number(c.n)}</span>`
    + `<span class="chat-board-main"><span class="chat-board-title">${escHtml(c.title)}</span>`
    + `<span class="chat-board-meta"><span class="chat-board-state">${escHtml(stateLabel(c.view))}</span>${whoHtml}${approvalHtml}</span>`
    + (line ? `<span class="chat-board-short${c.error ? ' chat-board-short--error' : ''}">${escHtml(line)}</span>` : '') + '</span>'
    + time + stop + '</li>';
}

/** The headline: «3 of 5 cards · 2 running», or the one-line summary of a finished board. */
export function headline(m) {
  if (m.state === 'planning') return t('tab.chat.chatboard.planned', { n: m.total });
  if (m.state === 'synthesizing') return t('tab.chat.chatboard.synthesizing');
  const base = t('tab.chat.chatboard.progress', { done: m.done, total: m.total });
  if (m.live) return m.running ? `${base} · ${t('tab.chat.chatboard.running', { n: m.running })}` : base;
  const tail = m.state === 'stopped' ? t('tab.chat.chatboard.stopped') : m.failed ? t('tab.chat.chatboard.failed', { n: m.failed }) : '';
  return tail ? `${base} · ${tail}` : base;
}

/** The whole card; `snap` null renders nothing (the caller shows the stored text instead). */
export function boardCardHtml(snap, { at = Date.now(), pending = [], outcomes = {} } = {}) {
  if (!snap) return '';
  const m = boardModel(snap, Date.now(), { at, pending, outcomes });
  if (m.ticking) startTicker();
  const open = isOpen(m);
  const head = `<div class="chat-board-head"><button type="button" class="chat-board-toggle" data-board-toggle="${escHtml(m.id)}" aria-expanded="${String(open)}">`
    + `<span class="chat-board-name">${escHtml(t('tab.chat.chatboard.title'))}</span>`
    + `<span class="chat-board-line" aria-live="polite">${escHtml(headline(m))}</span>`
    + '<span class="chat-step-chev" aria-hidden="true">›</span></button>'
    + (m.canStart ? `<button type="button" class="chat-board-start" data-board-start="${escHtml(m.id)}">${escHtml(t('tab.chat.chatboard.start_now'))}</button>` : '')
    + (m.canStopAll ? `<button type="button" class="chat-board-stop-all" data-board-stop="${escHtml(m.id)}">${escHtml(t('tab.chat.chatboard.stop_all'))}</button>` : '')
    + '</div>';
  const rowsHtml = m.cards.map(c => cardHtml(c, m)).join('');
  return `<section class="chat-board chat-board--${escHtml(m.state)}" data-board-id="${escHtml(m.id)}" role="group" aria-label="${escHtml(t('tab.chat.chatboard.title'))}">`
    + head + (open ? `<ol class="chat-board-cards">${rowsHtml}</ol>` : '') + '</section>';
}

let ticker = 0;
function startTicker() {
  if (ticker || typeof document === 'undefined') return;
  ticker = setInterval(() => {
    const els = document.querySelectorAll('[data-board-at]');
    if (!els.length) { clearInterval(ticker); ticker = 0; return; }
    const now = Date.now();
    els.forEach(e => { e.textContent = fmtMs(Math.max(0, now - Number(e.dataset.boardAt))); });
  }, 1000);
}
