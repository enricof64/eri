// SPDX-License-Identifier: MPL-2.0
/**
 * Ticket — every ticket of the work space the person can read (SPEC §58.3):
 * «Miei» (assigned to me), «Tutti» (one project or all), «Board» (by status
 * category across projects, since each project may have its own workflow).
 * A row opens the ticket's drawer (js/work/ticket-ui.js); «Nuovo ticket» asks
 * for the project.
 *
 * Across every work space of the person (SPEC §131: no active space): each
 * space is read and the rows merged; every row keeps its space (`_sid`), and
 * opening or creating a ticket names that space.
 */
import { escHtml, icon, toast } from '../ui.js';
import { t } from '../i18n.js';
import { workSpaces } from '../space-state.js';
import * as M from '../work/model.js';
import * as W from '../work/api.js';
import { empty, loading, failed, ticketRow, chips, note, dot, who } from '../work/ui.js';
import { openTicket, newTicket } from '../work/ticket-ui.js';
import { loadChips, chipHtml, chipTarget, openBoard } from '../work/handoff-chip.js';

const KEY = 'sb-work-tickets';
let root = null;
// `projects`: every space's, each with `_sid`; `members`: per space id.
let S = { sids: [], view: 'mine', scope: 'open', project: '', q: '', projects: [], members: {}, chips: {}, held: {} };
const projectsOf = sid => S.projects.filter(p => p._sid === sid);
const membersOf = sid => S.members[sid] || [];

function load() { try { return JSON.parse(localStorage.getItem(KEY) || '{}'); } catch { return {}; } }
function save() { try { localStorage.setItem(KEY, JSON.stringify({ view: S.view, scope: S.scope, project: S.project })); } catch { /* ok */ } }

export async function init(el) {
  root = el;
  const saved = load();
  S.view = ['mine', 'all', 'board', 'quarantine'].includes(saved.view) ? saved.view : 'mine';
  S.scope = saved.scope === 'all' ? 'all' : 'open';
  S.project = saved.project || '';
  root.onclick = onClick;
  root.onkeydown = e => { const k = chipTarget(e); if (k) { e.preventDefault(); openBoard(k); } };
  root.onchange = e => { if (e.target.name === 'tproject') { S.project = e.target.value; save(); list(); } };
  root.oninput = e => { if (e.target.name === 'tq') { S.q = e.target.value; clearTimeout(root._qt); root._qt = setTimeout(list, 300); } };
  await refresh();
}

export async function refresh() {
  const all = workSpaces();
  if (!root || !all.length) return;
  S.sids = all.map(s => s.id);
  root.innerHTML = `<div class="wk-page">${loading()}</div>`;
  const per = await Promise.all(all.map(s => Promise.all([W.projects(s.id).catch(() => []), W.members(s.id).catch(() => [])])));
  if (!root.isConnected) return;
  S.projects = per.flatMap(([projects], i) => projects.map(p => ({ ...p, _sid: S.sids[i] })));
  S.members = Object.fromEntries(per.map(([, members], i) => [S.sids[i], members]));
  S.chips = await loadChips(S.sids).catch(() => ({}));    // SPEC §434: {} unless the hand-off record is on
  await loadHeld();
  if (!root.isConnected) return;
  if (S.project && !S.projects.some(p => p.id === S.project)) S.project = '';
  root.innerHTML = `<div class="wk-page">
    <header class="wk-hero wk-hero--row">
      <div><div class="wk-kicker">${escHtml(t('tab.ticket.kicker'))}</div><h1 class="wk-hero-title">${escHtml(t('tab.ticket.title'))}</h1></div>
      <button type="button" class="wk-btn wk-btn--primary" data-act="new">${icon('add', { size: 18 })} ${escHtml(t('work.ticket.new'))}</button>
    </header>
    <div class="wk-toolbar" data-toolbar></div>
    <div data-list>${loading()}</div>
  </div>`;
  toolbar();
  await list();
}

/** What waits in quarantine, per space: `{count, tickets, comments}` (a space where it is unavailable counts 0). */
async function loadHeld() {
  const got = await Promise.all(S.sids.map(sid => W.quarantine(sid).catch(() => null)));
  S.held = Object.fromEntries(S.sids.map((sid, i) => [sid, got[i] || { count: 0, tickets: [], comments: [] }]));
  if (S.view === 'quarantine' && !heldCount()) S.view = 'mine';
}
const heldCount = () => Object.values(S.held).reduce((n, h) => n + (h.count || 0), 0);

function heldHtml() {
  const cards = [];
  for (const sid of S.sids) {
    const h = S.held[sid] || {};
    for (const x of h.tickets || []) {
      cards.push(`<div class="wk-card" data-held="${escHtml(x.id)}" data-sid="${escHtml(sid)}">
        <div class="wk-mono wk-meta">${escHtml(x.key)} · ${escHtml(t('tab.ticket.quarantine.by', { author: x.reporter_external || '' }))}</div>
        <h3>${escHtml(x.title || '')}</h3>
        <p class="wk-meta" style="white-space:pre-wrap">${escHtml(String(x.body || '').slice(0, 600))}</p>
        ${(x.comments || []).map(c => `<p class="wk-meta">${escHtml(c.author_external || '')}: ${escHtml(String(c.body || '').slice(0, 300))}</p>`).join('')}
        ${heldButtonsHtml()}</div>`);
    }
    for (const c of h.comments || []) {
      cards.push(`<div class="wk-card" data-held="${escHtml(c.id)}" data-sid="${escHtml(sid)}">
        <div class="wk-mono wk-meta">${escHtml(t('tab.ticket.quarantine.comment_on', { key: c.ticket_key }))} · ${escHtml(t('tab.ticket.quarantine.by', { author: c.author_external || '' }))}</div>
        <p class="wk-meta" style="white-space:pre-wrap">${escHtml(String(c.body || '').slice(0, 600))}</p>
        ${heldButtonsHtml()}</div>`);
    }
  }
  return note(t('tab.ticket.quarantine.hint')) + (cards.join('') || empty(t('tab.ticket.quarantine.none')));
}
const heldButtonsHtml = () => `<div class="wk-actions">
  <button type="button" class="wk-btn wk-btn--primary" data-held-act="approve">${escHtml(t('tab.ticket.quarantine.approve'))}</button>
  <button type="button" class="wk-btn" data-held-act="dismiss">${escHtml(t('tab.ticket.quarantine.dismiss'))}</button></div>`;

async function decideHeld(btn) {
  const card = btn.closest('[data-held]');
  const act = btn.dataset.heldAct;
  btn.disabled = true;
  try {
    await W.quarantineDecide(card.dataset.sid, card.dataset.held, act);
    toast(t(act === 'approve' ? 'tab.ticket.quarantine.approved' : 'tab.ticket.quarantine.dismissed'));
    await loadHeld();
    toolbar();
    await list();
  } catch (e) { btn.disabled = false; toast(e.message || String(e)); }
}

function toolbar() {
  const el = root.querySelector('[data-toolbar]');
  if (!el) return;
  const views = [['mine', t('tab.ticket.mine')], ['all', t('tab.ticket.all')], ['board', t('work.view.board')]]
    .concat(heldCount() ? [['quarantine', `${t('tab.ticket.quarantined')} (${heldCount()})`]] : []);
  const projOptsHtml = [`<option value="">${escHtml(t('tab.ticket.all_projects'))}</option>`]
    .concat(S.projects.filter(p => p.status !== 'archived').map(p =>
      `<option value="${escHtml(p.id)}"${p.id === S.project ? ' selected' : ''}>${escHtml(p.name)}</option>`)).join('');
  el.innerHTML = `<div class="wk-seg" role="tablist" aria-label="${escHtml(t('work.view.label'))}">` + views.map(([v, l]) =>
      `<button type="button" role="tab" class="wk-seg-item${v === S.view ? ' active' : ''}" data-tview="${escHtml(v)}" aria-selected="${v === S.view}">${escHtml(l)}</button>`).join('') + '</div>'
    + (S.view === 'board' || S.view === 'quarantine' ? '' : chips('tscope', [['open', t('tab.progetti.tickets_open')], ['all', t('tab.progetti.tickets_all')]], S.scope, t('tab.progetti.tickets_scope')))
    + `<label class="wk-select"><span class="visually-hidden">${escHtml(t('work.ticket.project'))}</span><select name="tproject">${projOptsHtml}</select></label>`
    + `<label class="wk-search">${icon('search', { size: 17 })}<span class="visually-hidden">${escHtml(t('tab.ticket.search'))}</span>
        <input name="tq" type="search" value="${escHtml(S.q)}" placeholder="${escHtml(t('tab.ticket.search'))}"></label>`;
}

async function list() {
  const el = root && root.querySelector('[data-list]');
  if (!el) return;
  if (S.view === 'quarantine') { el.innerHTML = heldHtml(); return; }
  const params = { limit: 200 };
  if (S.view === 'mine') params.assignee = 'me';
  if (S.view === 'board' || S.scope === 'open') params.open = 'true';
  if (S.project) params.project = S.project;
  if (S.q.trim()) params.q = S.q.trim();
  // One project: only its space. Otherwise every space, merged.
  const own = S.project ? (S.projects.find(p => p.id === S.project) || {})._sid : '';
  const sids = own ? [own] : S.sids;
  const got = await Promise.all(sids.map(sid => W.tickets(sid, params)
    .then(d => ({ sid, d })).catch(e => ({ sid, e }))));
  if (!root.isConnected) return;
  if (got.every(g => g.e)) { el.innerHTML = failed(got[0].e, t('tab.ticket.title')); return; }
  const d = { tickets: got.flatMap(g => (g.d && g.d.tickets || []).map(x => ({ ...x, _sid: g.sid }))),
    next_cursor: got.some(g => g.d && g.d.next_cursor) };
  const rows = d.tickets;
  const pname = id => (S.projects.find(p => p.id === id) || {}).name || '';
  if (!rows.length) {
    el.innerHTML = empty(t(S.view === 'mine' ? 'tab.ticket.none_mine' : 'tab.ticket.none'))
      + (S.view === 'mine' ? note(t('tab.ticket.task_hint')) : '');
    return;
  }
  if (S.view === 'board') {
    // Across projects: one column per category (each project may name its
    // statuses differently).
    const cols = M.OPEN_CATEGORIES.map(c => ({ id: c, category: c, items: rows.filter(x => x.status_category === c) }));
    el.innerHTML = '<div class="wk-board">' + cols.map(c => `<section class="wk-col-board" aria-label="${escHtml(t(`work.cat.${c.id}`))}">
        <header class="wk-col-head">${dot(M.categoryTone(c.category))}<h3>${escHtml(t(`work.cat.${c.id}`))}</h3><span class="wk-meta">${escHtml(String(c.items.length))}</span></header>
        ${c.items.map(x => `<button type="button" class="wk-bcard" data-ticket="${escHtml(x.id)}" data-sid="${escHtml(x._sid)}">
          <span class="wk-mono wk-meta">${escHtml(x.key)} · ${escHtml(pname(x.project_id))}</span>
          <span class="wk-bcard-title">${escHtml(x.title || '')}</span>
          ${x.assignee ? `<span class="wk-meta">${escHtml(who(x.assignee, membersOf(x._sid)))}</span>` : ''}</button>`).join('')
          || `<div class="wk-empty wk-empty--small">${escHtml(t('work.board.empty'))}</div>`}</section>`).join('') + '</div>';
  } else {
    const sorted = S.view === 'mine' ? M.sortTickets(rows) : rows;
    el.innerHTML = '<div class="wk-card wk-card--list"><div class="wk-list">'
      + sorted.map(x => ticketRow(x, { project: pname(x.project_id), showProject: !S.project, sid: x._sid, chipHtml: chipHtml(S.chips, x._sid, x.id) })).join('') + '</div></div>'
      + (d.next_cursor ? note(t('tab.progetti.tickets_more')) : '')
      + (S.view === 'mine' ? note(t('tab.ticket.task_hint')) : '');
  }
}

function onClick(e) {
  const bk = chipTarget(e);
  if (bk) return openBoard(bk);
  const hb = e.target.closest('[data-held-act]');
  if (hb) return decideHeld(hb);
  const v = e.target.closest('[data-tview]');
  if (v) { S.view = v.dataset.tview; save(); toolbar(); return list(); }
  const sc = e.target.closest('[data-tscope]');
  if (sc) { S.scope = sc.dataset.tscope; save(); toolbar(); return list(); }
  const tk = e.target.closest('[data-ticket]');
  if (tk) {
    const sid = tk.dataset.sid;
    return openTicket({ sid, ref: tk.dataset.ticket, members: membersOf(sid), projects: projectsOf(sid), onChange: list });
  }
  if (e.target.closest('[data-act="new"]')) {
    // The space of the new ticket: the filtered project's, or the only one.
    const sid = S.project ? (S.projects.find(p => p.id === S.project) || {})._sid
      : S.sids.length === 1 ? S.sids[0] : '';
    if (!sid) { toast(t('tab.ticket.pick_project')); return; }
    return newTicket({ sid, projects: projectsOf(sid), projectId: S.project, members: membersOf(sid), onCreated: list });
  }
}
