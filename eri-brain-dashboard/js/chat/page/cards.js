// SPDX-License-Identifier: MPL-2.0
/**
 * Cards of the Chat page: agent gallery (SPEC §17.6), question cards (SPEC §22) and timer cards (SPEC §33).
 */
import { t } from '../../i18n.js';
import { escHtml, toast, icon, orb } from '../../ui.js';
import { cleanMailCard } from '../mail-card.js';
import { cleanSecretCard } from '../secret-card.js';
import * as studioUi from '../studio-ui.js';
import { agentGlyph, findAgent, cssColor } from '../agents.js';
import { gallerySections, cardActions, pickTarget, withPrefs, ERI as ERI_CARD } from '../gallery.js';
import { cleanAsk, answerable, answeredBy, AskDraft, answerText } from '../ask.js';
import * as tmr from '../timers.js';
import { ICONS as UI } from '../layout.js';
import { alive, assist, assistantLabel, assistantName, currentAgent, errorText, root, S, store, viewSpace } from './core.js';
import { loadAgents, newChat, openConversation } from './data.js';
import { renderMain } from './main.js';
import { pageHead, renderHead, renderPage, showView } from './render.js';
import { send } from './turns.js';

// ── agents (SPEC §17) ────────────────────────────────────────────────────────
export function agentAvatar(a, cls = '') {
  const color = cssColor(a?.color);
  return `<span class="chat-agent-av ${escHtml(cls)}"${color ? ` style="background:${escHtml(color)}"` : ''}
    aria-hidden="true">${escHtml(agentGlyph(a))}</span>`;
}

function agentBadge(a) {
  return '<span class="chat-agent-badge">' + agentAvatar(a, 'chat-agent-av--s')
    + `<span>${escHtml(a.name)}</span></span>`;
}

export function startersHtml(a) {
  const list = (a?.starters || []).slice(0, 8);
  if (!list.length) return '';
  return `<div class="chat-starters" role="group" aria-label="${escHtml(t('tab.chat.agents.starters'))}">`
    + list.map((x, i) => `<button type="button" class="chat-starter" data-starter="${escHtml(String(i))}">${escHtml(x)}</button>`).join('')
    + '</div>';
}

// ── agent gallery (SPEC §17.6) ──────────────────────────────────────────────
/** The «Agenti» page: search, «Recenti», «Tutti» (the assistant first, then
 * the agents, then «+ Nuovo agente»), «Nascosti» collapsed. */
export function renderGallery(el) {
  const search = el.querySelector('.chat-gal-search');
  const focused = !!search && document.activeElement === search;
  el.innerHTML = pageHead(t('tab.chat.agents.title'), `<button type="button" class="btn btn--primary chat-page-btn" data-gal-new>`
      + UI.plus + `<span>${escHtml(t('tab.chat.agents.new'))}</span></button>`)
    + `<div class="chat-gal-tools">
        <input type="search" class="chat-gal-search" value="${escHtml(S.galQuery)}"
          placeholder="${escHtml(t('tab.chat.gallery.search'))}" aria-label="${escHtml(t('tab.chat.gallery.search'))}">
        <label class="chat-check chat-gal-resume"><input type="checkbox" data-gal-resume${S.galResume ? ' checked' : ''}>
          ${escHtml(t('tab.chat.gallery.resume'))}</label>
      </div>
      <div class="chat-gal-body"></div>`;
  renderGalleryBody(el.querySelector('.chat-gal-body'));
  if (focused) el.querySelector('.chat-gal-search')?.focus();
}

export function renderGalleryBody(body) {
  if (!body) return;
  const sec = gallerySections(S.agents, { query: S.galQuery, userId: S.me?.user_id, assistantName: assistantName() });
  const current = currentAgent()?.id || ERI_CARD;
  const grid = (cards, label) => `<div class="chat-gal-grid" role="list" aria-label="${escHtml(label)}">` + cards.join('') + '</div>';
  const searching = !!S.galQuery.trim();
  const allCards = (sec.eri ? [eriCardHtml(current === ERI_CARD)] : [])
    .concat(sec.all.map(a => agentCardHtml(a, current === a.id, 'a')))
    .concat(searching ? [] : [`<div class="chat-gal-cell" role="listitem"><button type="button" class="chat-gal-card chat-gal-card--new" data-gal-new>
        <span class="chat-gal-av chat-gal-av--new" aria-hidden="true">＋</span>
        <span class="chat-gal-name">${escHtml(t('tab.chat.agents.new'))}</span>
        <span class="chat-gal-desc">${escHtml(t('tab.chat.gallery.new_sub'))}</span></button></div>`]);
  let html = '';
  if (sec.recent.length) {
    html += `<section class="chat-gal-sec"><h3>${escHtml(t('tab.chat.gallery.recent'))}</h3>`
      + grid(sec.recent.map(a => agentCardHtml(a, current === a.id, 'r')), t('tab.chat.gallery.recent')) + '</section>';
  }
  const allTitle = t(searching ? 'tab.chat.group.results' : 'tab.chat.gallery.all');
  html += `<section class="chat-gal-sec"><h3>${escHtml(allTitle)}</h3>`
    + (allCards.length ? grid(allCards, allTitle)
      : `<div class="chat-muted">${escHtml(t('tab.chat.no_results'))}</div>`) + '</section>';
  if (sec.hidden.length) {
    const hidTitle = t('tab.chat.gallery.hidden', { n: String(sec.hidden.length) });
    html += `<details class="chat-gal-sec chat-gal-hidden"${searching ? ' open' : ''}><summary>${escHtml(hidTitle)}</summary>`
      + grid(sec.hidden.map(a => agentCardHtml(a, current === a.id, 'h')), hidTitle) + '</details>';
  }
  body.innerHTML = html;
}

function eriCardHtml(selected) {
  return `<div class="chat-gal-cell" role="listitem"><button type="button" class="chat-gal-card${selected ? ' is-current' : ''}"
      data-gal-pick="${ERI_CARD}"${selected ? ' aria-current="true"' : ''}>
    <span class="chat-gal-av chat-gal-av--eri" aria-hidden="true">${orb(32, { nohalo: true })}</span>
    <span class="chat-gal-name">${escHtml(assistantLabel())}</span>
    <span class="chat-gal-desc">${escHtml(t('tab.chat.model.eri_sub'))}</span></button></div>`;
}

const GAL_ACT = {
  edit: () => t('tab.chat.gallery.act_edit'), duplicate: () => t('tab.chat.gallery.act_duplicate'),
  hide: () => t('tab.chat.gallery.act_hide'), show: () => t('tab.chat.gallery.act_show'),
  delete: () => t('tab.chat.gallery.act_delete'),
};

/** A card; `sec` tells apart the same agent in «Recenti» and «Tutti» (one ⋯ menu open). */
function agentCardHtml(a, selected, sec) {
  const color = cssColor(a.color);
  const menuKey = sec + ':' + a.id;
  const open = S.galMenu === menuKey;
  const menu = open ? `<div class="chat-pop chat-gal-menu" role="menu" aria-label="${escHtml(a.name)}">`
    + cardActions(a).map(k => `<button type="button" role="menuitem"${k === 'delete' ? ' class="chat-gal-danger"' : ''}
        data-gal-do="${escHtml(k)}" data-id="${escHtml(a.id)}">${escHtml(GAL_ACT[k]())}</button>`).join('')
    + '</div>' : '';
  const more = t('tab.chat.gallery.more', { name: a.name });
  return `<div class="chat-gal-cell" role="listitem">
    <button type="button" class="chat-gal-card${selected ? ' is-current' : ''}${a.hidden ? ' is-hidden' : ''}"
      data-gal-pick="${escHtml(a.id)}"${selected ? ' aria-current="true"' : ''}${color ? ` style="--gal-color:${escHtml(color)}"` : ''}>
      <span class="chat-gal-av" aria-hidden="true">${escHtml(agentGlyph(a))}</span>
      <span class="chat-gal-name">${escHtml(a.name)}</span>
      <span class="chat-gal-desc">${escHtml(a.description || agentScopeLabel(a))}</span>
    </button>
    <div class="chat-gal-menu-wrap">
      <button type="button" class="chat-icon chat-gal-more" data-gal-menu="${escHtml(menuKey)}" aria-haspopup="menu"
        aria-expanded="${open}" aria-label="${escHtml(more)}" title="${escHtml(more)}">${icon('more_horiz', { size: 18 })}</button>` + menu + `
    </div></div>`;
}

/** A card tapped: a new chat with that agent (or its last chat, when the
 * person prefers it). */
export function pickFromGallery(id) {
  S.galMenu = null;
  const a = id === ERI_CARD ? null : findAgent(S.agents, id);
  if (id !== ERI_CARD && !a) return;
  const target = pickTarget(a, S.galResume);
  if (target.open) { openConversation(target.open); return; }
  // a work space: the agent's chat goes in the project on screen (no picker)
  if (viewSpace()) newChat(S.projectId, { noProject: true }); else newChat(null);
  S.pendingAgent = target.agentId;
  renderMain(true);
  root.querySelector('.chat-input')?.focus();
  if (a) {
    S.agents = withPrefs(S.agents, a.id, { last_used_at: Date.now() / 1000 });
    assist(`/v1/agents/${encodeURIComponent(a.id)}/used`, { method: 'POST' }).catch(() => {});
  }
}

/** An entry of a card's ⋯ menu. */
export async function galleryAction(kind, id) {
  S.galMenu = null;
  const a = findAgent(S.agents, id);
  if (!a) { renderPage(); return; }
  try {
    if (kind === 'edit') { openStudio(a); return; }
    if (kind === 'hide' || kind === 'show') {
      const saved = await assist(`/v1/agents/${encodeURIComponent(id)}/prefs`,
        { method: 'PUT', body: { hidden: kind === 'hide' } });
      S.agents = withPrefs(S.agents, id, { hidden: !!saved.hidden });
      toast(t(kind === 'hide' ? 'tab.chat.gallery.hidden_done' : 'tab.chat.gallery.shown_done', { name: a.name }));
    } else if (kind === 'duplicate') {
      const copy = await assist(`/v1/agents/${encodeURIComponent(id)}/duplicate`,
        { body: { name: t('tab.chat.gallery.copy_of', { name: a.name }).slice(0, 80) } });
      await loadAgents();
      openStudio(findAgent(S.agents, copy.id) || copy);
      return;
    } else if (kind === 'delete') {
      if (!confirm(t('tab.chat.agents.delete_confirm', { name: a.name }))) { renderPage(); return; }
      await assist(`/v1/agents/${encodeURIComponent(id)}`, { method: 'DELETE' });
      if (S.pendingAgent === id) S.pendingAgent = '';
      await loadAgents();
      renderHead();
    }
  } catch (e) { toast(errorText(e)); }
  if (alive() && S.view === 'agents') renderPage();
}

function agentScopeLabel(a) {
  if (a.source === 'openwebui') return t('tab.chat.agents.imported');
  if (a.visibility === 'everyone') return t('tab.chat.agents.public');
  if (a.shared) return t('tab.chat.shared_of', { owner: a.owner });
  return t('tab.chat.agents.private');
}

/** The Agent Studio's builder (SPEC §17.7) for an agent, or a new one (`null`). */
export function openStudio(a) {
  showView('studio');
  studioUi.openBuilder(a);
}

// ── the email composer card (SPEC §263) ─────────────────────────────────────
/** The empty slot of a message's email card; js/chat/mail-card-ui.js fills it and keeps it alive. */
export function mailCardSlotHtml(m) {
  const ref = cleanMailCard(m.mail_card);
  return ref ? `<div class="mail-card-slot" data-mail-card="${escHtml(ref.id)}" data-nonce="${escHtml(ref.nonce)}"></div>` : '';
}

/** The empty slot of a message's secure setup card (SPEC §838); js/chat/secret-card-ui.js fills it. */
export function secretCardSlotHtml(m) {
  const ref = cleanSecretCard(m.secret_card);
  return ref ? `<div class="secret-card-slot" data-secret-card="${escHtml(ref.id)}" data-nonce="${escHtml(ref.nonce)}"></div>` : '';
}

// ── question cards (SPEC §22) ───────────────────────────────────────────────
/** The card of an assistant message: interactive when it can be answered now. */
export function askCardHtml(m) {
  const ask = cleanAsk(m.ask);
  if (!ask) return '';
  const c = S.current;
  const live = answerable(c?.messages || [], { readOnly: !!c?.conv?.read_only, busy: !!(S.turn && !S.turn.done) });
  if (!live || live.id !== m.id) {
    const done = answeredBy(c?.messages || [], ask.id);
    return `<div class="chat-ask chat-ask--done"><div class="chat-ask-top">` + UI.check
      + `<span>${escHtml(t(done ? 'tab.chat.ask.answered' : 'tab.chat.ask.closed'))}</span></div>`
      + '<ul>' + ask.questions.map(q => `<li>${escHtml(q.question)}</li>`).join('') + '</ul></div>';
  }
  if (S.askHidden.has(ask.id)) {
    return `<div class="chat-ask chat-ask--folded"><span>${escHtml(t('tab.chat.ask.waiting', { n: ask.questions.length }))}</span>
      <button type="button" class="btn" data-act="ask-open">${escHtml(t('tab.chat.ask.answer'))}</button></div>`;
  }
  if (!S.askDraft || S.askDraft.ask.id !== ask.id) S.askDraft = new AskDraft(ask);
  const d = S.askDraft;
  const qi = d.page;
  const q = d.question;
  const type = q.multi ? 'checkbox' : 'radio';
  const opts = q.options.map((o, oi) => `
    <label class="chat-ask-opt${d.picked(qi, o.label) ? ' on' : ''}">
      <input type="${type}" name="ask-${escHtml(String(qi))}" data-ask-opt="${escHtml(String(oi))}"${d.picked(qi, o.label) ? ' checked' : ''}>
      <span class="chat-ask-opt-txt"><strong>${escHtml(o.label)}</strong>${o.description ? `<small>${escHtml(o.description)}</small>` : ''}</span>
    </label>`).join('');
  const other = q.allowOther ? `
    <label class="chat-ask-opt chat-ask-opt--other${d.otherOn[qi] ? ' on' : ''}">
      <input type="${type}" name="ask-${escHtml(String(qi))}" data-ask-other-on="1"${d.otherOn[qi] ? ' checked' : ''}>
      <span class="chat-ask-opt-txt"><strong>${escHtml(t('tab.chat.ask.other'))}</strong>
        <input type="text" class="chat-ask-other" maxlength="500" value="${escHtml(d.other[qi])}"
          placeholder="${escHtml(t('tab.chat.ask.other_hint'))}" aria-label="${escHtml(t('tab.chat.ask.other'))}"></span>
    </label>` : '';
  return `<form class="chat-ask" data-ask="${escHtml(ask.id)}" aria-label="${escHtml(t('tab.chat.ask.label'))}">
    <div class="chat-ask-top"><span class="chat-ask-title">${escHtml(q.title)}</span>
      ${d.total > 1 ? `<span class="chat-ask-pager">${escHtml(String(qi + 1))}/${escHtml(String(d.total))}</span>` : ''}</div>
    <p class="chat-ask-q">${escHtml(q.question)}</p>
    ${q.multi ? `<small class="chat-muted chat-muted--s">${escHtml(t('tab.chat.ask.multi'))}</small>` : ''}
    <div class="chat-ask-opts" role="group">` + opts + other + `</div>
    <div class="chat-form-actions">
      <button type="button" class="btn" data-act="ask-cancel">${escHtml(t('common.cancel'))}</button>
      ${d.isFirst ? '' : `<button type="button" class="btn" data-act="ask-prev">${escHtml(t('tab.chat.ask.back'))}</button>`}
      ${d.isLast ? `<button type="submit" class="btn btn--primary">${escHtml(t('tab.chat.ask.send'))}</button>`
        : `<button type="button" class="btn btn--primary" data-act="ask-next">${escHtml(t('tab.chat.ask.next'))}</button>`}
    </div></form>`;
}

/** Sends the card's answer as the next turn. */
// ── timer cards (SPEC §33) ──────────────────────────────────────────────────

let timerTicker = null;
let timerBook = null;
const TIMER_RUNG_KEY = 'sb-chat-timers-rung';

/** The message's timers, cleaned ONCE (the clock offset is taken on arrival). */
function msgTimers(m) {
  if (!m._timers) m._timers = (m.timers || []).map(x => tmr.cleanTimer(x)).filter(Boolean);
  return m._timers;
}

function allTimers() {
  return (S.current?.messages || []).flatMap(m => (m.role === 'assistant' && m.timers?.length ? msgTimers(m) : []));
}

export function timerCardsHtml(m, readOnly) {
  return msgTimers(m).map(tm => timerCardHtml(tm, readOnly)).join('');
}

function timerCardHtml(tm, readOnly) {
  const now = Date.now();
  const st = tmr.liveState(tm, now);
  const left = tmr.remaining(tm, now);
  const pct = Math.round(tmr.progress(tm, now) * 1000) / 10;
  const btns = tmr.controls(tm, { readOnly, nowMs: now }).map(a => `<button type="button"
      class="btn${a === 'cancel' ? '' : ' btn--primary'}" data-act="timer-${escHtml(a)}">${escHtml(timerWord(a))}</button>`).join('');
  const hint = tm.phone
    ? (st === 'cancelled' ? t('tab.chat.timer.phone_cancelled') : st === 'done' ? '' : t('tab.chat.timer.phone_hint'))
    : '';
  return `<div class="chat-timer chat-timer--${escHtml(st)}" data-timer="${escHtml(tm.id)}" data-state="${escHtml(st)}"
      role="timer" aria-label="${escHtml(t('tab.chat.timer.label') + ': ' + tm.label)}">
    <div class="chat-timer-top"><span class="chat-timer-label">⏱ ${escHtml(tm.label)}</span>
      <span class="chat-timer-state">${escHtml(timerWord(st))}</span></div>
    <div class="chat-timer-left">${escHtml(st === 'done' ? t('tab.chat.timer.done') : tmr.clock(left))}</div>
    <div class="chat-timer-bar"><span style="width:${escHtml(String(pct))}%"></span></div>
    ${tm.note ? `<p class="chat-timer-note">${escHtml(tm.note)}</p>` : ''}
    ${hint ? `<small class="chat-muted chat-muted--s">${escHtml(hint)}</small>` : ''}`
    + (btns ? '<div class="chat-form-actions">' + btns + '</div>' : '') + '</div>';
}

/** The translated word for a timer state or button (literal keys: i18n-lint). */
function timerWord(k) {
  switch (k) {
    case 'running': return t('tab.chat.timer.running');
    case 'paused': return t('tab.chat.timer.paused');
    case 'cancelled': return t('tab.chat.timer.cancelled');
    case 'pause': return t('tab.chat.timer.pause');
    case 'resume': return t('tab.chat.timer.resume');
    case 'add': return t('tab.chat.timer.add');
    case 'cancel': return t('tab.chat.timer.cancel');
    default: return t('tab.chat.timer.done');
  }
}

/** Called after every render: keeps the countdown moving while a timer runs. */
export function syncTimers() {
  const timers = allTimers();
  if (!timerBook) timerBook = new tmr.AlarmBook(tmr.parseRung(store.get(TIMER_RUNG_KEY, '[]')));
  timerBook.observe(timers);
  // ask once for the browser notification, when a timer the browser rings for appears
  if (timers.some(tm => !tm.phone && tmr.liveState(tm) === 'running')
      && typeof Notification !== 'undefined' && Notification.permission === 'default') {
    try { Notification.requestPermission(); } catch { /* old browsers */ }
  }
  if (timerTicker || !tmr.anyRunning(timers)) return;
  timerTicker = setInterval(tickTimers, 1000);
}

function tickTimers() {
  const timers = alive() ? allTimers() : [];
  for (const tm of timers) {
    const el = root.querySelector(`.chat-timer[data-timer="${CSS.escape(tm.id)}"]`);
    if (!el) continue;
    const st = tmr.liveState(tm);
    if (el.dataset.state !== st) { el.outerHTML = timerCardHtml(tm, !!S.current?.conv?.read_only); continue; }
    const left = el.querySelector('.chat-timer-left');
    if (left && st === 'running') left.textContent = tmr.clock(tmr.remaining(tm));
    const bar = el.querySelector('.chat-timer-bar > span');
    if (bar) bar.style.width = `${Math.round(tmr.progress(tm) * 1000) / 10}%`;
  }
  if (timerBook) {
    for (const tm of timerBook.observe(timers)) ringTimer(tm);
    store.set(TIMER_RUNG_KEY, tmr.serializeRung(timerBook.rung));
  }
  if (!tmr.anyRunning(timers)) { clearInterval(timerTicker); timerTicker = null; }
}

/** The end of a timer without a phone behind it: notification + three beeps. */
function ringTimer(tm) {
  const title = '⏰ ' + tm.label;
  const body = [t('tab.chat.timer.ended'), tm.note].filter(Boolean).join(' ');
  toast(title + ' — ' + body);
  try {
    if (typeof Notification !== 'undefined' && Notification.permission === 'granted') {
      new Notification(title, { body, tag: tm.id, requireInteraction: true });
    }
  } catch { /* notifications blocked */ }
  try {
    const Ctx = window.AudioContext || window.webkitAudioContext;
    if (!Ctx) return;
    const ctx = new Ctx();
    [0, 0.45, 0.9].forEach(at => {
      const o = ctx.createOscillator(); const g = ctx.createGain();
      o.type = 'sine'; o.frequency.value = 880;
      g.gain.setValueAtTime(0.0001, ctx.currentTime + at);
      g.gain.exponentialRampToValueAtTime(0.3, ctx.currentTime + at + 0.02);
      g.gain.exponentialRampToValueAtTime(0.0001, ctx.currentTime + at + 0.35);
      o.connect(g).connect(ctx.destination);
      o.start(ctx.currentTime + at); o.stop(ctx.currentTime + at + 0.4);
    });
    setTimeout(() => ctx.close().catch(() => {}), 2000);
  } catch { /* no audio */ }
}

export async function timerAction(el, action) {
  const id = el?.closest('[data-timer]')?.dataset.timer;
  if (!id) return;
  try {
    const raw = await assist(`/v1/timers/${encodeURIComponent(id)}/${action}`,
      { method: 'POST', body: action === 'add' ? { seconds: 60 } : {} });
    const fresh = tmr.cleanTimer(raw);
    for (const m of S.current?.messages || []) {
      if (!m._timers) continue;
      m._timers = m._timers.map(x => (x.id === id && fresh ? fresh : x));
    }
    const card = root.querySelector(`.chat-timer[data-timer="${CSS.escape(id)}"]`);
    if (card && fresh) card.outerHTML = timerCardHtml(fresh, !!S.current?.conv?.read_only);
    syncTimers();
  } catch (e) { toast(errorText(e)); }
}

export function sendAskAnswer() {
  const d = S.askDraft;
  if (!d || (S.turn && !S.turn.done)) return;
  const answer = d.answer();
  S.askDraft = null;
  send(answerText(answer), { askAnswer: answer });
}
