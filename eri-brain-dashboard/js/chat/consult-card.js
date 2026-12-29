// SPDX-License-Identifier: MPL-2.0
// The consult card (SPEC §117): one `consult_agent` step drawn as a card — specialist's avatar and name, a status
// line, a short live list of its tool calls, the elapsed time — collapsed to one line, with «Open» for a read-only
// panel (the specialist's reasoning, then every call). Everything comes from the turn's steps (live or stored with
// the message); nothing is kept here beyond the steps of the cards on screen.
import { fmtMs, prettyTool, argsHint } from './steps.js';

// The page's translator (js/i18n.js), set by the timeline renderer: keeps this module free of DOM-bound imports.
let t = (key, p, fallback) => fallback ?? key;
export const useTranslator = fn => { t = fn; };

const RECENT = 4;
const WHY = new Set(['keyword', 'model_choice', 'user_picked']);
const escHtml = v => String(v ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' })[c]);

/** What the card shows for one consult step; `now` in ms (injected for tests). Pure. */
export function consultModel(step, now = Date.now()) {
  const s = step || {};
  const running = s.status === 'running';
  const waiting = String(s.waiting || '').trim();
  // SPEC §154.12: a specialist that asked a question back waits for the person's answer; a resumed consult is «Continued»
  const state = running ? 'running' : s.status === 'error' ? 'failed' : waiting ? 'waiting' : 'done';
  const calls = (Array.isArray(s.sub) ? s.sub : []).filter(x => x && x.name);
  const last = [...calls].reverse().find(x => x.status === 'running') || calls[calls.length - 1];
  const at = Number(s.at);
  const elapsed = running ? (at > 0 ? Math.max(0, now - at) : null) : (Number(s.ms) > 0 ? Number(s.ms) : null);
  const think = String(s.think || '').trim();
  return {
    agent: String(s.agent || '').trim() || '?', state, elapsed, calls, think, waiting, resumed: s.resumed === true, at: running && at > 0 ? at : 0,
    current: last ? [last.name, last.args].filter(Boolean).join(' ') : '',
    currentName: last ? last.name : '', currentArgs: last ? String(last.args || '') : '',
    // the few readable words of the current call («offset=22987», a query, a path), not the raw summary
    currentHint: last ? (last.detail ? String(last.detail) : argsHint(last.args)) : '',
    // what ERI asked the specialist, and why it failed (the step's own error)
    question: argsHint(s.args), error: state === 'failed' ? String(s.error || '').trim() : '',
    failedCalls: calls.filter(x => x.status === 'error').length,
    // the first lines of the finished answer, and why ERI asked this agent (additive step fields; older servers send none)
    answerHead: state === 'done' ? String(s.answer_head || '').trim().slice(0, 300) : '',
    why: WHY.has(s.why) ? s.why : '',
    canOpen: calls.length > 0 || !!think || !!argsHint(s.args),
  };
}

/** The summary of several consults of one turn (asked in parallel): counts per state and the group's own state. Pure. */
export function consultGroupModel(steps, now = Date.now()) {
  const ms = (Array.isArray(steps) ? steps : []).map(x => consultModel(x, now));
  const n = st => ms.filter(m => m.state === st).length;
  const running = n('running'), waiting = n('waiting'), failed = n('failed'), done = n('done');
  const state = running ? 'running' : waiting ? 'waiting' : failed ? 'failed' : 'done';
  return { count: ms.length, running, waiting, failed, done, state, agents: [...new Set(ms.map(m => m.agent))] };
}

// literal keys (the i18n lint finds them): one word per state
const stateWord = st => st === 'running' ? t('tab.chat.steps.consult_state_running') : st === 'waiting' ? t('tab.chat.steps.consult_state_waiting')
  : st === 'failed' ? t('tab.chat.steps.consult_state_failed') : t('tab.chat.steps.consult_state_done');

const whyText = why => why === 'keyword' ? t('tab.chat.steps.consult_why_keyword') : why === 'model_choice' ? t('tab.chat.steps.consult_why_model_choice')
  : why === 'user_picked' ? t('tab.chat.steps.consult_why_user_picked') : '';

const label = name => t(`tab.chat.steps.tool.${name}`, undefined, prettyTool(name));

function callHtml(c) {
  const st = c.status === 'running' ? t('tab.chat.steps.running') : c.status === 'error' ? t('tab.chat.steps.failed') : t('tab.chat.steps.ok');
  const bits = [[label(c.name), c.args].filter(Boolean).join(' '), st, fmtMs(c.ms), c.error].filter(Boolean);
  return `<li class="chat-step-call${c.status === 'error' ? ' chat-step-call--error' : ''}">${escHtml(bits.join(' · '))}</li>`;
}

const known = new Map();        // card key → its step, for the panel; bounded, memory only
let openKey = '';

/** The card of one consult step. `key` is stable per step (the details' open state is kept under it). */
export function consultCardHtml(step, key, { open = false } = {}) {
  const m = consultModel(step);
  known.set(key, step);
  if (known.size > 60) known.delete(known.keys().next().value);
  if (openKey === key) queueMicrotask(refreshPanel);
  if (m.state === 'running') startTicker();
  const title = t(m.state === 'running' ? 'tab.chat.steps.consulting' : 'tab.chat.steps.consulted', { agent: m.agent });
  const status = m.state === 'waiting' ? t('tab.chat.steps.consult_waiting')
    : m.state === 'running' && m.resumed && !m.currentName ? t('tab.chat.steps.consult_continued')
    : m.state === 'running' ? (m.currentName ? [label(m.currentName), m.currentHint].filter(Boolean).join(' · ') : t('tab.chat.steps.consult_working'))
    : [t(m.state === 'failed' ? 'tab.chat.steps.consult_failed' : 'tab.chat.steps.consult_done'), m.error].filter(Boolean).join(': ');
  // «3 calls» (and «1 failed»): how far the specialist got, also once collapsed
  const meta = m.calls.length ? [t('tab.chat.steps.consult_calls_n', { count: m.calls.length, n: m.calls.length }),
    m.failedCalls ? t('tab.chat.steps.consult_failed_n', { count: m.failedCalls, n: m.failedCalls }) : ''].filter(Boolean).join(' · ') : '';
  const el = m.elapsed != null ? fmtMs(m.elapsed) : '';
  const glyph = m.agent.replace(/^ERI\s+/i, '').slice(0, 1).toUpperCase() || '?';
  const recent = m.calls.slice(-RECENT);
  const atAttrHtml = m.at ? ' data-consult-at="' + escHtml(m.at) + '"' : '';
  const recentHtml = recent.map(callHtml).join('');
  return `<details class="chat-consult chat-consult--${escHtml(m.state)}" data-step-key="${escHtml(key)}"${open ? ' open' : ''}>`
    + `<summary><span class="chat-consult-av" aria-hidden="true">${escHtml(glyph)}</span>`
    + `<span class="chat-consult-main"><span class="chat-consult-title">${escHtml(title)}</span>`
    + `<span class="chat-consult-status"${m.state === 'running' ? ' role="status"' : ''}>${escHtml(status)}</span>`
    + (m.state === 'waiting' ? `<span class="chat-consult-question">${escHtml(m.waiting)}</span>`
      : m.question ? `<span class="chat-consult-asked">${escHtml(t('tab.chat.steps.consult_asked', { question: m.question }))}</span>` : '')
    + (m.answerHead ? `<span class="chat-consult-result">${escHtml(m.answerHead)}</span>` : '')
    + (m.why ? `<span class="chat-consult-why">${escHtml(whyText(m.why))}</span>` : '')
    + (meta ? `<span class="chat-consult-meta">${escHtml(meta)}</span>` : '') + '</span>'
    + `<span class="chat-consult-chip chat-consult-chip--${escHtml(m.state)}"><span class="chat-consult-dot" aria-hidden="true"></span>${escHtml(stateWord(m.state))}</span>`
    + `<span class="chat-consult-time"${atAttrHtml}>${escHtml(el)}</span>`
    // the whole turn stops (the server cancels the consult with it): the same action as the composer's stop
    + (m.state === 'running' ? `<button type="button" class="chat-consult-stop" data-consult-stop aria-label="${escHtml(t('tab.chat.steps.consult_stop_label', { agent: m.agent }))}">${escHtml(t('tab.chat.steps.consult_stop'))}</button>` : '')
    + (m.canOpen ? `<button type="button" class="chat-consult-open" data-consult-open="${escHtml(key)}">${escHtml(t('tab.chat.steps.consult_open'))}</button>` : '')
    + '<span class="chat-step-chev" aria-hidden="true">›</span></summary>'
    + (recent.length ? `<ul class="chat-step-calls">${recentHtml}</ul>` : '') + '</details>';
}

/**
 * Several consults asked together: ONE header («3 specialists», with how many work / wait / failed / are done), then
 * each consult's own card. A single consult is just its card. `keyOf(i)` and `openOf(key)` as for the card.
 */
export function consultGroupHtml(steps, keyOf, openOf = () => false) {
  const list = Array.isArray(steps) ? steps : [];
  const cardsHtml = list.map((c, i) => { const k = keyOf(i); return consultCardHtml(c, k, { open: openOf(k) }); }).join('');
  if (list.length < 2) return cardsHtml;
  const g = consultGroupModel(list);
  const bits = [[g.running, 'running'], [g.waiting, 'waiting'], [g.failed, 'failed'], [g.done, 'done']]
    .filter(([n]) => n > 0).map(([n, st]) => n + " " + stateWord(st).toLowerCase());
  const head = t('tab.chat.steps.consult_group', { count: g.count, n: g.count });
  return `<div class="chat-consult-group chat-consult-group--${escHtml(g.state)}" role="group" aria-label="${escHtml(head)}">`
    + `<div class="chat-consult-group-head"><span class="chat-consult-dot" aria-hidden="true"></span><strong>${escHtml(head)}</strong>`
    + `<span class="chat-consult-group-sum">${escHtml(bits.join(' · '))}</span></div>${cardsHtml}</div>`;
}

/** The read-only panel body for a model. */
export function consultPanelHtml(m) {
  const allHtml = m.calls.map(callHtml).join('');
  const callsHtml = m.calls.length
    ? `<h4>${escHtml(t('tab.chat.steps.consult_calls'))}</h4><ul class="chat-step-calls">${allHtml}</ul>` : '';
  return `<header><span class="chat-consult-av" aria-hidden="true">${escHtml(m.agent.replace(/^ERI\s+/i, '').slice(0, 1).toUpperCase() || '?')}</span>`
    + `<strong>${escHtml(m.agent)}</strong><span class="chat-consult-time">${escHtml(m.elapsed != null ? fmtMs(m.elapsed) : '')}</span>`
    + `<button type="button" class="chat-consult-close" data-consult-close aria-label="${escHtml(t('tab.chat.steps.consult_close'))}">×</button></header>`
    + (m.question ? `<h4>${escHtml(t('tab.chat.steps.consult_question'))}</h4><p class="chat-consult-q">${escHtml(m.question)}</p>` : '')
    + (m.why ? `<p class="chat-consult-why">${escHtml(whyText(m.why))}</p>` : '')
    + (m.error ? `<p class="chat-consult-error" role="alert">${escHtml(m.error)}</p>` : '')
    + `<h4>${escHtml(t('tab.chat.steps.consult_thinking'))}</h4>`
    + `<pre class="chat-consult-think">${escHtml(m.think || t('tab.chat.steps.consult_no_thought'))}</pre>${callsHtml}`;
}

function panelEl(create) {
  if (typeof document === 'undefined') return null;
  let el = document.getElementById('chat-consult-panel');
  if (!el && create) {
    el = document.createElement('aside');
    el.id = 'chat-consult-panel';
    el.className = 'chat-consult-panel';
    el.setAttribute('role', 'complementary');
    el.addEventListener('click', e => { if (e.target.closest('[data-consult-close]')) closePanel(); });
    document.addEventListener('keydown', e => { if (e.key === 'Escape' && openKey) closePanel(); });
    document.body.appendChild(el);
  }
  return el;
}

function refreshPanel() {
  const el = panelEl(false);
  const step = known.get(openKey);
  if (!el || !step) return;
  const m = consultModel(step);
  el.setAttribute('aria-label', t('tab.chat.steps.consult_panel', { agent: m.agent }));
  el.innerHTML = consultPanelHtml(m);
}

export function openPanel(key) {
  if (!known.has(key)) return;
  openKey = key;
  panelEl(true)?.classList.add('open');
  refreshPanel();
}

export function closePanel() {
  openKey = '';
  panelEl(false)?.classList.remove('open');
}

let ticker = 0;
function startTicker() {
  if (ticker || typeof document === 'undefined') return;
  ticker = setInterval(() => {
    const els = document.querySelectorAll('[data-consult-at]');
    if (!els.length) { clearInterval(ticker); ticker = 0; return; }
    const now = Date.now();
    els.forEach(e => { e.textContent = fmtMs(Math.max(0, now - Number(e.dataset.consultAt))); });
  }, 1000);
}
