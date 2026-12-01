// SPDX-License-Identifier: AGPL-3.0-only
// ERI Board — the web renderer (SPEC §778.2): columns side by side on a wide screen, one column at a time
// on a phone, drag between and inside columns, and a menu equivalent for every gesture. The desktop apps
// are this web client. Pure rules live in model.js; this file is DOM and network only.
import { escHtml, icon, toast } from '../ui.js';
import { t, d as fmtDate } from '../i18n.js';
import * as K from './model.js';
import * as W from '../work/api.js';

const POLL_MS = 5000;

/** The person's name for an id (falls back to the id). */
const nameOf = (id, people) => {
  const m = (people || []).find(p => p.user_id === id);
  return (m && (m.display_name || m.user_id)) || id;
};

const PRIO = { urgent: 4, high: 3, medium: 2, low: 1 };

function cardHtml(c, S) {
  const blockers = K.openBlockers(c);
  const exec = K.executorChip(c);
  const due = c.due ? String(c.due).slice(0, 10) : '';
  const late = due && due < new Date().toISOString().slice(0, 10) && c.column !== 'done';
  const prioHtml = PRIO[c.priority] ? `<span class="kb-prio" data-p="${escHtml(c.priority)}" title="${escHtml(t(`work.priority.${c.priority}`))}">${'▲'.repeat(Math.min(3, PRIO[c.priority]))}</span>` : '';
  const kids = c.children && c.children.total ? `<span class="kb-meta">${escHtml(t('kanban.card.children', { done: c.children.done, total: c.children.total }))}</span>` : '';
  const pr = (c.links || []).find(l => l.kind === 'pr');
  const move = S.can.move
    ? `<select class="kb-move" data-kb-move="${escHtml(c.id)}" aria-label="${escHtml(t('kanban.card.move_to'))}">
        <option value="">${escHtml(t('kanban.card.move_to'))}</option>
        ${S.board.columns.map(col => `<option value="${escHtml(col.key)}"${col.key === c.column ? ' disabled' : ''}>${escHtml(col.label)}</option>`).join('')}
      </select>` : '';
  return `<div class="kb-card" role="listitem" tabindex="0" data-kb-card="${escHtml(c.id)}"${S.can.move ? ' draggable="true"' : ''}>
    <div class="kb-card-top"><span class="kb-key">${escHtml(c.ref)}</span>${prioHtml}${exec ? `<span class="kb-chip kb-chip--eri">${escHtml(t(exec.key))}</span>` : ''}</div>
    <div class="kb-title">${escHtml(c.title)}</div>
    <div class="kb-card-foot">
      ${c.assignee ? `<span class="kb-meta">${escHtml(nameOf(c.assignee.id, S.members))}</span>` : ''}
      ${due ? `<span class="kb-meta${late ? ' kb-late' : ''}">${escHtml(fmtDate(new Date(due + 'T12:00:00'), { day: 'numeric', month: 'short' }))}</span>` : ''}
      ${blockers.length ? `<span class="kb-chip kb-chip--block" title="${escHtml(t('kanban.card.blocked_by', { keys: blockers.join(', ') }))}">⛔ ${escHtml(blockers.join(', '))}</span>` : ''}
      ${kids}${pr ? `<span class="kb-chip">PR</span>` : ''}${move}
    </div></div>`;
}

function columnHtml(col, cards, S) {
  const add = S.can.create
    ? `<form class="kb-add" data-kb-add="${escHtml(col.key)}"><input name="title" maxlength="200" autocomplete="off"
        placeholder="${escHtml(t('kanban.add'))}" aria-label="${escHtml(t('kanban.add_to', { column: col.label }))}"></form>` : '';
  return `<section class="kb-col${col.key === S.active ? ' active' : ''}" data-kb-col="${escHtml(col.key)}" aria-label="${escHtml(col.label)}">
    <header class="kb-col-head"><h3>${escHtml(col.label)}</h3><span class="kb-count">${Number(cards.length)}</span></header>
    <div class="kb-list" role="list" data-kb-list="${escHtml(col.key)}">${cards.map(c => cardHtml(c, S)).join('')
      || `<div class="kb-empty">${escHtml(t('kanban.empty'))}</div>`}</div>${add}</section>`;
}

function render(S) {
  const by = K.grouped({ columns: S.board.columns, cardsById: S.cards });
  const vis = S.board.columns.filter(c => !c.archived);
  const arch = S.board.columns.filter(c => c.archived);
  const archN = arch.reduce((n, c) => n + (by[c.key] || []).length, 0);
  const p = K.progress(S.board);
  const visColsHtml = vis.map(c => columnHtml(c, by[c.key] || [], S)).join('');
  S.host.innerHTML = `<div class="kb">
    <div class="kb-bar">
      <div class="kb-progress" role="img" aria-label="${escHtml(t('kanban.progress', { done: p.done, total: p.total }))}">
        <span class="kb-progress-bar"><span style="width:${Number(p.pct)}%"></span></span>
        <span class="kb-meta">${Number(p.done)}/${Number(p.total)}</span></div>
      <label class="kb-mine"><input type="checkbox" data-kb-mine ${S.mine ? 'checked' : ''}> ${escHtml(t('kanban.mine'))}</label>
      <input type="search" class="kb-q" data-kb-q value="${escHtml(S.q)}" placeholder="${escHtml(t('kanban.search'))}" aria-label="${escHtml(t('kanban.search'))}">
      ${S.can.create ? `<button type="button" class="wk-btn wk-btn--primary" data-kb-new>${icon('add', { size: 18 })} ${escHtml(t('kanban.new'))}</button>` : ''}
    </div>
    <div class="kb-strip" role="tablist" aria-label="${escHtml(t('kanban.columns'))}">${vis.map(c =>
      `<button type="button" role="tab" class="kb-chipcol${c.key === S.active ? ' active' : ''}" data-kb-pick="${escHtml(c.key)}"
        aria-selected="${c.key === S.active}">${escHtml(c.label)} <span class="kb-count">${(by[c.key] || []).length}</span></button>`).join('')}</div>
    <div class="kb-cols">${visColsHtml}</div>
    ${arch.length ? `<details class="kb-arch"><summary>${escHtml(t('kanban.archived', { count: archN }))}</summary>
      <div class="kb-cols">${arch.map(c => columnHtml(c, by[c.key] || [], S)).join('')}</div></details>` : ''}
  </div>`;
}

async function load(S, full) {
  const params = { assignee: S.mine ? 'me' : '', q: S.q };
  if (!full && S.rev) params.since = S.rev;
  const d = await W.board(S.sid, S.pid, params);
  if (!d.delta || full) {
    S.board = d; S.cards = Object.fromEntries((d.cards || []).map(c => [c.id, c]));
  } else {
    const r = K.reduceDelta(S.cards, d);
    S.cards = r.cards; S.board = { ...S.board, ...d, columns: d.columns, cards: [] };
    if (r.resync) return load(S, true);
  }
  S.rev = d.rev || S.rev;
  S.can = d.can || {};
  if (!S.board.columns.some(c => c.key === S.active && !c.archived)) S.active = K.firstColumn(S.board, K.grouped({ columns: S.board.columns, cardsById: S.cards }));
}

async function poll(S) {
  if (!S.host.isConnected || S.busy) return;
  try {
    const before = JSON.stringify(Object.keys(S.cards).map(k => [k, S.cards[k].updated]));
    await load(S, false);
    if (JSON.stringify(Object.keys(S.cards).map(k => [k, S.cards[k].updated])) !== before && !S.dragging && !S.typing()) render(S);
  } catch { /* the next poll tries again */ }
}

function schedule(S) {
  clearTimeout(S.timer);
  if (!S.host.isConnected) return;
  S.timer = setTimeout(async () => { if (!document.hidden) await poll(S); schedule(S); }, POLL_MS);
  if (S.timer && S.timer.unref) S.timer.unref();   // Node (tests): a pending poll must not keep the process alive
}

/** Move a card to `status`, just above `before` (null = end). Optimistic; the server decides. */
async function moveTo(S, id, status, before) {
  const card = S.cards[id];
  if (S.busy || !card || (card.column === status && before === id)) return;   // one move at a time
  const column = Object.values(S.cards).filter(c => c.column === status);
  let plan;
  try { plan = K.planMove(column, id, before, null); } catch { return; }
  const snapshot = S.cards;
  S.cards = K.applyLocalMove(S.cards, id, status, plan);
  render(S);
  S.busy = true;
  try {
    await W.moveTicket(S.sid, id, { status, ...(before ? { before } : {}) }, card.column !== status ? card.version : undefined);
  } catch (e) {
    S.cards = snapshot;
    toast(e.status === 409 ? t('kanban.conflict') : (e.code === 'board.rank' ? t('kanban.conflict') : (e.message || t('kanban.err'))));
  } finally { S.busy = false; }
  await load(S, true).catch(() => { /* shown as is */ });
  render(S);
}

function indexAt(list, y, movingId) {
  const els = [...list.querySelectorAll('.kb-card')].filter(el => el.dataset.kbCard !== movingId);
  let i = 0;
  for (const el of els) { const r = el.getBoundingClientRect(); if (y > r.top + r.height / 2) i++; }
  return i;
}

function bind(S) {
  const h = S.host;
  h.onclick = e => {
    const pick = e.target.closest('[data-kb-pick]');
    if (pick) { S.active = pick.dataset.kbPick; return render(S); }
    if (e.target.closest('.kb-move, .kb-add')) return;
    if (e.target.closest('[data-kb-new]')) return S.opts.onNew?.(S.board.project && S.board.project.id);
    const card = e.target.closest('[data-kb-card]');
    if (card) S.opts.onOpen?.(S.cards[card.dataset.kbCard]);
  };
  h.onkeydown = e => {
    const card = e.target.closest && e.target.closest('[data-kb-card]');
    if (card && e.target === card && (e.key === 'Enter' || e.key === ' ')) { e.preventDefault(); S.opts.onOpen?.(S.cards[card.dataset.kbCard]); }
  };
  h.onchange = async e => {
    const mv = e.target.closest('[data-kb-move]');
    if (mv && mv.value) return moveTo(S, mv.dataset.kbMove, mv.value, null);
    if (e.target.matches('[data-kb-mine]')) { S.mine = e.target.checked; await load(S, true); render(S); }
  };
  h.oninput = e => {
    if (!e.target.matches('[data-kb-q]')) return;
    S.q = e.target.value;
    clearTimeout(S.qt);
    S.qt = setTimeout(async () => { await load(S, true); render(S); h.querySelector('[data-kb-q]')?.focus(); }, 300);
  };
  h.onsubmit = async e => {
    const f = e.target.closest('[data-kb-add]');
    if (!f) return;
    e.preventDefault();
    const title = f.elements.title.value.trim();
    if (!title) return;
    f.elements.title.disabled = true;
    try {
      await W.createTicket(S.sid, S.pid, { title, status: f.dataset.kbAdd }, (crypto.randomUUID && crypto.randomUUID()) || String(Date.now()));
      await load(S, true); render(S);
    } catch (err) { toast(err.message || t('kanban.err')); f.elements.title.disabled = false; }
  };
  // drag and drop (wide screens); the «Sposta in…» menu is the equivalent everywhere
  h.ondragstart = e => {
    const c = e.target.closest('[data-kb-card]');
    if (!c) return;
    S.dragging = c.dataset.kbCard;
    e.dataTransfer.effectAllowed = 'move';
    e.dataTransfer.setData('text/plain', S.dragging);
    c.classList.add('dragging');
  };
  h.ondragend = () => { S.dragging = null; h.querySelectorAll('.dragging, .kb-over').forEach(x => x.classList.remove('dragging', 'kb-over')); };
  h.ondragover = e => {
    const l = e.target.closest('[data-kb-list]');
    if (!l || !S.dragging) return;
    e.preventDefault();
    h.querySelectorAll('.kb-over').forEach(x => x.classList.remove('kb-over'));
    l.classList.add('kb-over');
  };
  h.ondrop = e => {
    const l = e.target.closest('[data-kb-list]');
    if (!l || !S.dragging) return;
    e.preventDefault();
    const id = S.dragging;
    const status = l.dataset.kbList;
    const col = Object.values(S.cards).filter(c => c.column === status);
    const { before } = K.neighboursAt(K.displayOrder(col), id, indexAt(l, e.clientY, id));
    S.dragging = null;
    moveTo(S, id, status, before);
  };
}

/**
 * Mounts the board of a work project into `host`. `opts`: {sid, pid, members, onOpen(card), onNew()}.
 * Resolves true when mounted, false when the server has no board (an older one: 503/404) so the
 * caller can show its own view. Polls `since` every 5 s while the page is visible.
 */
export async function mountBoard(host, opts) {
  const S = { host, opts, sid: opts.sid, pid: opts.pid, members: opts.members || [], board: null, cards: {}, rev: '',
    can: {}, active: '', mine: false, q: '', busy: false, dragging: null, timer: 0,
    typing: () => !!host.querySelector('.kb-add input:focus, [data-kb-q]:focus') };
  host.innerHTML = `<div class="wk-loading">${escHtml(t('work.loading'))}</div>`;
  try {
    await load(S, true);
  } catch (e) {
    if (e.status === 503 || e.status === 404 || e.status === 405) return false;
    host.innerHTML = `<div class="wk-empty wk-failed">${escHtml(e.message || t('kanban.err'))}</div>`;
    return true;
  }
  render(S); bind(S); schedule(S);
  document.addEventListener('visibilitychange', () => { if (!document.hidden) poll(S); });
  return true;
}
